"""
Новый «Склад» одним экраном: каждый товар и все точки в одной строке, суммы
по каждому месту, готовые перемещения между точками, заявки филиалов.

Суммы считаются по тем же правилам, что database.stock_value_breakdown:
минусовой остаток = 0, магазин — часть остатка главной, филиал без своей цены
закупки берёт цену главной. Права — в wh_routes.py: филиал видит только свой
склад и без денег. Схема таблиц — в database._migrate_wh_hub.
"""
import json
import math
from datetime import datetime, timedelta

import database as db
import wh_hub
from database import _serialized, get_conn

PLAN_MIN_DAYS = 7          # рейс ради товара меньше чем на неделю продаж не предлагаем
REQUEST_MAX_LINES = 300


# ------------------------------ Товары ------------------------------

def _sales_money(shop_id: int, days: int = 30) -> dict:
    """{product_id: {"rev": выручка, "profit": прибыль}} — по ценам, которые
    записаны в самих продажах (не по сегодняшним)."""
    since = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    with get_conn() as conn:
        rows = conn.execute("""SELECT oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                               WHERE c.shop_id=? AND oc.change_date >= ? AND oc.items_json IS NOT NULL""",
                            (shop_id, since)).fetchall()
    out = {}
    for r in rows:
        try:
            items = json.loads(r["items_json"]) or []
        except (TypeError, ValueError):
            continue
        for it in items:
            if not isinstance(it, dict) or not it.get("product_id"):
                continue
            e = out.setdefault(it["product_id"], {"rev": 0, "profit": 0})
            total = it.get("total") or 0
            e["rev"] += total
            if it.get("cost_price") is not None and it.get("qty") is not None:
                e["profit"] += total - it["qty"] * it["cost_price"]
    return out


def _state(p: dict) -> str:
    """out — кончился и его покупали; none — нет в наличии и не покупали;
    low — продаётся, и хватит меньше чем на неделю; dead — месяц без продаж; ok."""
    if p["status"] == "out":
        return "out" if p["per_day"] else "none"
    if p["status"] == "low" and p["per_day"]:   # мало, но никто не покупает — это не «заканчивается»
        return "low"
    if (p["stock_qty"] or 0) <= 0:
        return "none"
    return "dead" if p["dead"] else "ok"


def _cell(p, qty, buy, money, state) -> dict:
    qty = max(qty or 0, 0)
    return {"id": p["id"], "q": round(qty, 3), "v": round(qty * buy) if buy is not None else None,
            "buy": buy, "sell": p.get("sell_price"), "pd": p["per_day"], "dl": p["days_left"], "st": state,
            "ls": p.get("last_sale"), "sold": p["sold_30d"], "profit": round(money.get("profit", 0)),
            "rev": round(money.get("rev", 0)), "ro": p["reorder_qty"]}


def _row_keys(products):
    """(ключ строки, товар). Два товара точки с одинаковым типом и названием —
    две строки, чтобы ни один остаток не потерялся в сумме."""
    seen = {}
    for p in products:
        k = db._norm_product_key(p)
        n = seen[k] = seen.get(k, -1) + 1
        yield (*k, n), p


def _strip_money(cell: dict) -> dict:
    return {k: v for k, v in cell.items() if k not in ("v", "buy", "profit", "rev")}


def _location(kind, sid, name, cells_units, value=None) -> dict:
    """Итоги одного места: позиций, литров, штук, кончается, лежит."""
    loc = {"key": {"main": "m", "store": "s"}.get(kind) or f"b{sid}", "kind": kind, "id": sid, "name": name,
           "items": 0, "l": 0, "pc": 0, "low": 0, "out": 0, "none": 0, "dead": 0, "dead_v": 0, "profit": 0, "rev": 0}
    for c, unit in cells_units:
        if c["q"] > 0:
            loc["items"] += 1
            loc["l" if unit == "l" else "pc"] += c["q"]
        if c["st"] in ("low", "out", "none", "dead"):
            loc[c["st"]] += 1
        if c["st"] == "dead":
            loc["dead_v"] += c.get("v") or 0
        loc["profit"] += c.get("profit") or 0
        loc["rev"] += c.get("rev") or 0
    loc["l"], loc["pc"] = round(loc["l"], 1), round(loc["pc"], 1)
    if value:
        loc.update({k: value[k] for k in ("value", "retail", "margin", "missing")})
    return loc


def network(head_id: int) -> dict:
    """Всё для «Склада» владельца: места с суммами, товары по всем точкам,
    готовые перемещения, заявки, приёмки, ревизии, общий заказ."""
    head = db.get_shop(head_id) or {}
    store_on = db._store_on_shop(head)
    branches = [b for b, _ in db._network_branches(head_id)]
    values = db.stock_value_breakdown(head_id)
    ov = {sid: db.get_warehouse_overview(sid)["products"] for sid in [head_id] + [b["id"] for b in branches]}
    hub = wh_hub.hub(head_id, ov=ov, values=values)
    hp = wh_hub._head_price_map(head_id)

    rows = {}
    cells_by_loc = {}

    def put(key, p, loc_key, cell):
        r = rows.setdefault(key, {"n": p["name"], "c": p["category"], "u": p["unit"], "sup": None, "cells": {}})
        r["cells"][loc_key] = cell
        cells_by_loc.setdefault(loc_key, []).append((cell, p["unit"]))
        return r

    sales = _sales_money(head_id)
    for key, p in _row_keys(ov[head_id]):
        money = sales.get(p["id"], {})
        main_q, shop_q = db._split_head_qty(p, store_on)
        state = _state(p)
        if main_q <= 0 and state == "dead":
            state = "none"        # лежит не здесь, а в магазине
        put(key, p, "m", _cell(p, main_q, p.get("purchase_price"), money, state))["sup"] = p.get("supplier_id")
        if store_on:
            # продажи и прибыль — у точки в целом, поэтому магазин их не повторяет
            need = p["store_status"] != "ok" and bool(p["per_day"])
            c = _cell(p, shop_q, p.get("purchase_price"), {}, ("low" if shop_q > 0 else "out") if need
                      else ("none" if shop_q <= 0 else "dead" if p["dead"] else "ok"))
            c.update(dl=p["store_days_left"], sug=p["store_suggest"] if need else 0, sold=0)
            put(key, p, "s", c)
    for b in branches:
        sales = _sales_money(b["id"])
        for key, p in _row_keys(ov[b["id"]]):
            put(key, p, f"b{b['id']}", _cell(p, p["stock_qty"], wh_hub._buy_price(p, hp),
                                             sales.get(p["id"], {}), _state(p)))

    val = {(l["kind"], l["id"]): l for l in values["locations"]}
    extra = {(l["kind"], l["id"]): l for l in hub["locations"]}
    on = {b["id"]: bool(b.get("warehouse_enabled")) for b in branches}
    places = [("main", head_id, wh_hub._shop_name(head))]
    if store_on:
        places.append(("store", head_id, wh_hub._shop_name(head)))
    places += [("branch", b["id"], wh_hub._shop_name(b)) for b in branches]
    locations = []
    for kind, sid, name in places:
        key = {"main": "m", "store": "s"}.get(kind) or f"b{sid}"
        loc = _location(kind, sid, name, cells_by_loc.get(key, []), val.get((kind, sid)))
        x = extra.get((kind, sid), {})
        loc.update(revision=x.get("revision"), pending=x.get("pending"), on=on.get(sid, True))
        locations.append(loc)

    requests = open_requests(head_id)
    moves = _plan(head_id, ov, [b for b in branches if on[b["id"]]], store_on, requests, hp,
                  {sid: name for kind, sid, name in places if kind != "store"})
    goods = sorted(rows.values(), key=lambda r: (r["c"], r["n"].upper()))
    return {"ok": True, "role": "owner", "head": head_id, "locations": locations, "goods": goods,
            "total": values["total"], "store_on": store_on, "has_branches": bool(branches),
            "supply": _supply(head_id, ov, [b for b in branches if on[b["id"]]], store_on),
            "moves": moves, "requests": requests, "order": hub["order"], "order_n": hub["order_n"],
            "diffs": hub["diffs"], "revisions_submitted": hub["revisions_submitted"],
            "revisions_due": hub["revisions_due"]}


def own(shop_id: int) -> dict:
    """«Склад» филиала: только свои товары, без закупки, сумм и прибыли."""
    shop = db.get_shop(shop_id) or {}
    rows, cells = [], []
    for _, p in _row_keys(db.get_warehouse_overview(shop_id)["products"]):
        c = _strip_money(_cell(p, p["stock_qty"], None, {}, _state(p)))
        cells.append((c, p["unit"]))
        rows.append({"n": p["name"], "c": p["category"], "u": p["unit"], "cells": {"m": c}})
    loc = _location("main", shop_id, wh_hub._shop_name(shop), cells)
    for k in ("dead_v", "profit", "rev"):
        loc.pop(k)
    rows.sort(key=lambda r: (r["c"], r["n"].upper()))
    return {"ok": True, "role": "branch", "head": shop_id, "locations": [loc], "goods": rows,
            "store_on": False, "has_branches": False, "requests": my_requests(shop_id), "moves": []}


# ------------------------ Готовые перемещения ------------------------

def _plan(head_id, ov, branches, store_on, requests, hp, names) -> list:
    """Кому чего не хватает и откуда это взять, чтобы дающий сам не остался
    без товара: запас дающего на месяц не трогаем. Сначала бронируем под
    заявки филиалов (и подсказываем в них, откуда везти), затем закрываем
    самые срочные нехватки. Берём с главной, а если там лишнего нет — у точки,
    где лишнего больше всего."""
    ids = [head_id] + [b["id"] for b in branches]
    spare, src = {}, {}
    for sid in ids:
        for p in ov[sid]:
            k = db._norm_product_key(p)
            if (sid, k) in src:
                continue          # второй товар с тем же названием в план не берём
            src[(sid, k)] = p
            # новый товар филиала, который ещё не продавался, — не «лишний»
            if sid == head_id or p["per_day"] or p["dead"]:
                spare[(sid, k)] = db.spare_qty(p, store_on and sid == head_id)

    def donor(k, to_id):
        best = max((s for s in ids if s != to_id and spare.get((s, k), 0) >= 1),
                   key=lambda s: (s == head_id, spare[(s, k)]), default=None)
        return best

    asked = set()
    for rq in requests:
        for ln in rq["lines"]:
            k = db._norm_product_key(ln)
            asked.add((rq["shop_id"], k))
            s = donor(k, rq["shop_id"])
            if s is None:         # лишнего нет ни у кого — покажем, у кого он вообще есть
                s = max((i for i in ids if i != rq["shop_id"] and (i, k) in src
                         and (src[(i, k)]["stock_qty"] or 0) > 0),
                        key=lambda i: (i == head_id, src[(i, k)]["stock_qty"]), default=None)
                give = 0
            else:
                give = math.floor(min(ln["qty"], spare[(s, k)]))
                spare[(s, k)] -= give
            ln.update({"from_id": s, "from": names.get(s), "give": give,
                       "from_pid": src[(s, k)]["id"] if s is not None else None,
                       "from_qty": wh_hub._round_qty(src[(s, k)]["stock_qty"]) if s is not None else 0})

    needs = []
    for sid in ids:
        for p in ov[sid]:
            k = db._norm_product_key(p)
            if p["per_day"] and p["status"] in ("out", "low") and p["reorder_qty"] > 0 \
                    and (sid, k) not in asked and src[(sid, k)] is p:
                needs.append((p["days_left"] or 0, -p["per_day"], sid, k, p))
    needs.sort(key=lambda n: n[:4])
    routes = {}
    for _, _, sid, k, p in needs:
        s = donor(k, sid)
        if s is None:
            continue
        give = math.floor(min(p["reorder_qty"], spare[(s, k)]))
        if give < 1 or give < min(p["reorder_qty"], p["per_day"] * PLAN_MIN_DAYS):
            continue
        spare[(s, k)] -= give
        d = src[(s, k)]
        buy = wh_hub._buy_price(d, hp)
        routes.setdefault((s, sid), []).append({
            "name": p["name"], "unit": p["unit"], "product_id": d["id"], "qty": give,
            "from_qty": wh_hub._round_qty(d["stock_qty"]), "to_qty": wh_hub._round_qty(max(p["stock_qty"] or 0, 0)),
            "days_left": p["days_left"], "buy": buy})
    out = [{"from_id": a, "to_id": b, "from": names.get(a, ""), "to": names.get(b, ""), "lines": lines,
            "value": round(sum(ln["qty"] * (ln["buy"] or 0) for ln in lines))} for (a, b), lines in routes.items()]
    out.sort(key=lambda m: (m["from_id"] != head_id, m["to"]))
    return out


def _supply(head_id, ov, branches, store_on) -> dict:
    """«Нужно привезти» для карточек филиалов: чем пополнить филиал с основного
    склада, чтобы ему хватило на месяц. Запас самой главной на месяц не трогаем,
    а если на всех не хватает — первым получает тот, у кого кончится раньше.
    short — филиалу срочно нужно, но лишнего на основном складе нет."""
    src, spare = {}, {}
    for p in ov[head_id]:
        k = db._norm_product_key(p)
        if k not in src:
            src[k], spare[k] = p, db.spare_qty(p, store_on)
    needs = []
    for b in branches:
        seen = set()
        for p in ov[b["id"]]:
            k = db._norm_product_key(p)
            if k in seen:
                continue
            seen.add(k)
            # рейс ради товара меньше чем на неделю продаж не предлагаем
            if p["per_day"] and p["reorder_qty"] > 0 and (p["status"] in ("out", "low")
                                                          or p["reorder_qty"] >= p["per_day"] * PLAN_MIN_DAYS):
                needs.append((p["days_left"] or 0, -p["per_day"], b["id"], k, p))
    needs.sort(key=lambda n: n[:4])
    out = {b["id"]: {"lines": [], "short": []} for b in branches}
    for _, _, bid, k, p in needs:
        give = math.floor(min(p["reorder_qty"], spare.get(k, 0)))
        urgent = p["status"] in ("out", "low")
        if give < 1 or (not urgent and give < p["per_day"] * PLAN_MIN_DAYS):
            if urgent:
                out[bid]["short"].append({"name": p["name"], "days_left": p["days_left"] or 0})
            continue
        spare[k] -= give
        d = src[k]
        out[bid]["lines"].append({
            "product_id": d["id"], "name": p["name"], "unit": p["unit"], "qty": give,
            "have": round(db._split_head_qty(d, store_on)[0], 3), "to_qty": wh_hub._round_qty(max(p["stock_qty"] or 0, 0)),
            "days_left": p["days_left"] or 0, "status": p["status"]})
    return out


# -------------------------- Заявки филиалов --------------------------

def _requests(where: str, args: tuple) -> list:
    with get_conn() as conn:
        rqs = [dict(r) for r in conn.execute(f"SELECT * FROM stock_requests WHERE {where}", args).fetchall()]
        for r in rqs:
            r["lines"] = [dict(ln) for ln in conn.execute(
                "SELECT id, product_id, category, name, unit, qty, sent_qty FROM stock_request_lines "
                "WHERE request_id=? ORDER BY id", (r["id"],)).fetchall()]
    names = {}
    for r in rqs:
        sid = r["shop_id"]
        if sid not in names:
            names[sid] = wh_hub._shop_name(db.get_shop(sid))
        r["shop"] = names[sid]
    return rqs


def open_requests(head_id: int) -> list:
    return _requests("parent_shop_id=? AND status='new' ORDER BY id", (head_id,))


def my_requests(shop_id: int) -> list:
    return _requests("shop_id=? ORDER BY id DESC LIMIT 5", (shop_id,))


@_serialized
def save_request(shop_id: int, lines: list, note=None, who: str = "") -> dict:
    """Филиал просит товар. Открытая заявка у филиала одна: новая отправка
    переписывает её (передумали — поправили количество и отправили снова)."""
    shop = db.get_shop(shop_id) or {}
    head_id = shop.get("parent_shop_id")
    if shop.get("role") != "branch" or not head_id:
        return {"ok": False, "error": "forbidden"}
    products = {p["id"]: p for p in db.list_products(shop_id)}
    want = {}
    for ln in lines if isinstance(lines, list) else []:
        try:
            pid, q = int(ln["product_id"]), round(float(ln["qty"]), 3)
        except (KeyError, TypeError, ValueError, OverflowError):
            return {"ok": False, "error": "bad_request"}
        if not math.isfinite(q) or q > 1_000_000:
            return {"ok": False, "error": "bad_qty"}
        if q <= 0:
            continue
        if pid not in products:
            return {"ok": False, "error": "no_product"}
        want[pid] = q
    note = str(note or "").strip()[:200] or None
    if not want and not note:
        return {"ok": False, "error": "empty_request"}
    if len(want) > REQUEST_MAX_LINES:
        return {"ok": False, "error": "bad_request"}
    now = wh_hub._now()
    with get_conn() as conn:
        try:
            row = conn.execute("SELECT id FROM stock_requests WHERE shop_id=? AND status='new'", (shop_id,)).fetchone()
            if row:
                rid = row["id"]
                conn.execute("UPDATE stock_requests SET note=?, created_at=?, created_by=? WHERE id=?",
                             (note, now, who, rid))
                conn.execute("DELETE FROM stock_request_lines WHERE request_id=?", (rid,))
            else:
                rid = conn.execute("""INSERT INTO stock_requests (shop_id, parent_shop_id, status, note, created_at, created_by)
                                      VALUES (?, ?, 'new', ?, ?, ?)""", (shop_id, head_id, note, now, who)).lastrowid
            for pid, q in want.items():
                p = products[pid]
                conn.execute("""INSERT INTO stock_request_lines (request_id, shop_id, product_id, category, name, unit, qty)
                                VALUES (?, ?, ?, ?, ?, ?, ?)""", (rid, shop_id, pid, p["category"], p["name"], p["unit"], q))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {"ok": True, "id": rid, "lines": len(want)}


@_serialized
def close_request(rid: int, status: str, who: str, shop_id: int = None, head_id: int = None) -> dict:
    """Филиал отменяет свою заявку (shop_id) или владелец её закрывает (head_id)."""
    col, val = ("shop_id", shop_id) if shop_id is not None else ("parent_shop_id", head_id)
    with get_conn() as conn:
        cur = conn.execute(f"""UPDATE stock_requests SET status=?, closed_at=?, closed_by=?
                               WHERE id=? AND {col}=? AND status='new'""", (status, wh_hub._now(), who, rid, val))
        conn.commit()
    return {"ok": True} if cur.rowcount == 1 else {"ok": False, "error": "request_closed"}


# ------------------- Заказ поставщикам из списка -------------------

@_serialized
def draft_orders(shop_id: int, lines: list) -> dict:
    """Отмеченные товары с исправленным количеством → черновики заказов, по
    одному на каждого поставщика. Кому из филиалов сколько — по потребности,
    но не больше заказанного."""
    products = {p["id"]: p for p in db.list_products(shop_id)}
    want = {}
    for ln in lines if isinstance(lines, list) else []:
        try:
            pid, q = int(ln["product_id"]), round(float(ln["qty"]), 3)
        except (KeyError, TypeError, ValueError, OverflowError):
            return {"ok": False, "error": "bad_request"}
        if not math.isfinite(q):
            return {"ok": False, "error": "bad_qty"}
        if q <= 0:
            continue
        if pid not in products:
            return {"ok": False, "error": "no_product"}
        want[pid] = q
    if not want:
        return {"ok": False, "error": "empty"}
    groups = {}
    for pid, q in want.items():
        groups.setdefault(products[pid].get("supplier_id") or None, {})[pid] = q
    ids = []
    for sup, qs in groups.items():
        if sup and not db.get_supplier(shop_id, sup):
            sup = None
        need = {ln["product_id"]: ln["alloc"] for ln in db.suggest_order(shop_id, sup)["lines"]}
        rows = []
        for pid, q in qs.items():
            left, alloc = q, {}
            for sid, n in (need.get(pid) or {}).items():
                give = min(n, left)
                if give > 0:
                    alloc[sid] = give
                    left -= give
            rows.append({"product_id": pid, "qty": q, "alloc": alloc})
        res = db.save_order(shop_id, sup, rows)
        if not res.get("ok"):
            return {**res, "ids": ids}
        ids.append(res["id"])
    return {"ok": True, "ids": ids}
