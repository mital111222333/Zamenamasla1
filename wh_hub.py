"""
Склад: «Обзор» всей сети, приёмка перемещений («Принял»), ревизия,
списание и полный журнал движения (кто, когда, что).

Права (проверяются в wh_routes.py):
- обзор сети, суммы в деньгах, применение ревизии, списание — только
  владелец главной / самостоятельной точки (не филиал, не сотрудник);
- приёмку подтверждает точка-получатель (её аккаунт или её сотрудник);
- считать товар при ревизии может любой на точке, а исправить остатки по
  итогам — только владелец.

Схема таблиц — в database._migrate_wh_hub (всё в init_db).
"""
import json
import math
from datetime import datetime, timedelta

import database as db
from database import _serialized, get_conn

RECEIPT_REASONS = ("short", "extra", "damaged", "other")
WRITEOFF_REASONS = ("spill", "defect", "expired", "own_use", "other")
REVISION_OLD_DAYS = 30        # ревизии не было дольше — напоминание в «Требует внимания»
JOURNAL_MAX_DAYS = 90
JOURNAL_LIMIT = 400


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _utc_to_local(s):
    """created_at в старых таблицах склада пишется SQLite-ом в UTC."""
    if not s:
        return None
    try:
        dt = datetime.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    off = datetime.now().astimezone().utcoffset() or timedelta(0)
    return (dt + off).strftime("%Y-%m-%d %H:%M:%S")


def _shop_name(shop) -> str:
    return (shop or {}).get("shop_name") or (shop or {}).get("username") or ""


def _round_qty(q, unit=None):
    q = float(q or 0)
    return round(q, 3)


def _head_price_map(head_id: int) -> dict:
    return {db._norm_product_key(p): p.get("purchase_price") for p in db.list_products(head_id)
            if p.get("purchase_price") is not None}


def _buy_price(product, head_prices=None):
    buy = (product or {}).get("purchase_price")
    if buy is None and head_prices:
        buy = head_prices.get(db._norm_product_key(product))
    return buy


def network_ids(shop_id: int) -> list:
    shop = db.get_shop(shop_id) or {}
    head = shop.get("parent_shop_id") if shop.get("role") == "branch" else shop_id
    return [s["id"] for s in db.network_shops(head)] if head else [shop_id]


def head_of(shop_id: int) -> int:
    shop = db.get_shop(shop_id) or {}
    return shop.get("parent_shop_id") if shop.get("role") == "branch" and shop.get("parent_shop_id") else shop_id


def can_manage(head_id: int, shop_id: int) -> bool:
    """Главная точка управляет своим складом и складами своих филиалов."""
    return shop_id == head_id or db.is_branch_of(shop_id, head_id)


# ======================= Приёмка перемещений =======================

def _receipt_lines(conn, rid: int, show_money: bool, head_prices=None) -> list:
    rows = conn.execute("""
        SELECT t.id, t.quantity, t.recv_qty, t.recv_note, p.name, p.unit, p.category, p.purchase_price, p.id AS pid
        FROM stock_transfers t JOIN products p ON p.id = t.to_product_id
        WHERE t.receipt_id=? ORDER BY t.id
    """, (rid,)).fetchall()
    out = []
    for r in rows:
        line = {"transfer_id": r["id"], "name": r["name"], "unit": r["unit"], "category": r["category"],
                "qty": _round_qty(r["quantity"]),
                "recv_qty": None if r["recv_qty"] is None else _round_qty(r["recv_qty"]),
                "note": r["recv_note"] or ""}
        if show_money:
            buy = _buy_price(dict(r), head_prices)
            line["buy"] = buy
        out.append(line)
    return out


def _receipt_dict(conn, r, show_money=False, head_prices=None, names=None) -> dict:
    names = names or {}
    lines = _receipt_lines(conn, r["id"], show_money, head_prices)
    diff_value = 0
    for ln in lines:
        if ln["recv_qty"] is not None and show_money and ln.get("buy") is not None:
            diff_value += (ln["recv_qty"] - ln["qty"]) * ln["buy"]
    return {"id": r["id"], "status": r["status"], "from_id": r["from_shop_id"], "to_id": r["to_shop_id"],
            "from_name": names.get(r["from_shop_id"]) or _shop_name(db.get_shop(r["from_shop_id"])),
            "to_name": names.get(r["to_shop_id"]) or _shop_name(db.get_shop(r["to_shop_id"])),
            "created_at": r["created_at"], "created_by": r["created_by"],
            "accepted_at": r["accepted_at"], "accepted_by": r["accepted_by"],
            "accepted_account": r["accepted_account"], "note": r["note"] or "",
            "lines": lines, "positions": len(lines),
            "diff_value": round(diff_value) if show_money else None}


def pending_receipts(shop_id: int) -> list:
    """Что пришло на эту точку и ещё не принято (без денег — видят все на точке)."""
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM stock_receipts WHERE to_shop_id=? AND status='pending' ORDER BY id",
                            (shop_id,)).fetchall()
        return [_receipt_dict(conn, r) for r in rows]


def get_receipt(rid: int):
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM stock_receipts WHERE id=?", (rid,)).fetchone()
    return dict(r) if r else None


def receipt_view(rid: int, show_money: bool):
    r = get_receipt(rid)
    if not r:
        return None
    hp = _head_price_map(r["parent_shop_id"]) if show_money else None
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM stock_receipts WHERE id=?", (rid,)).fetchone()
        return _receipt_dict(conn, row, show_money, hp)


def network_receipts(head_id: int, days: int = 30) -> list:
    """Все приёмки сети за период — для владельца (с суммой расхождения)."""
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    hp = _head_price_map(head_id)
    names = {s["id"]: s["name"] for s in db.network_shops(head_id)}
    with get_conn() as conn:
        rows = conn.execute("""SELECT * FROM stock_receipts WHERE parent_shop_id=?
                               AND (status='pending' OR created_at >= ?) ORDER BY id DESC LIMIT 200""",
                            (head_id, since)).fetchall()
        return [_receipt_dict(conn, r, True, hp, names) for r in rows]


@_serialized
def accept_receipt(rid: int, shop_id: int, lines: list, accepted_by: str, account: str = None,
                   emp_id=None, note: str = None) -> dict:
    """«Принял». По каждой строке — сколько пришло по факту. Если не совпало —
    остаток получателя исправляется на разницу и в журнал пишется, кто,
    когда и что именно не так. Принять можно один раз."""
    accepted_by = " ".join(str(accepted_by or "").split())[:60]
    if not accepted_by:
        return {"ok": False, "error": "who"}
    note = (str(note or "").strip())[:300] or None
    given = {}
    for ln in lines or []:
        try:
            tid = int(ln["transfer_id"])
            q = float(ln["qty"])
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": "bad_request"}
        if not math.isfinite(q) or q < 0:
            return {"ok": False, "error": "bad_qty"}
        lnote = (str(ln.get("note") or "").strip())[:200] or None
        given[tid] = (q, lnote)
    now = _now()
    today = now[:10]
    with get_conn() as conn:
        try:
            r = conn.execute("SELECT * FROM stock_receipts WHERE id=?", (rid,)).fetchone()
            if not r or r["to_shop_id"] != shop_id:
                return {"ok": False, "error": "not_found"}
            if r["status"] != "pending":
                return {"ok": False, "error": "already"}
            trs = conn.execute("SELECT * FROM stock_transfers WHERE receipt_id=?", (rid,)).fetchall()
            diff_any = False
            for t in trs:
                q, lnote = given.get(t["id"], (t["quantity"], None))
                delta = q - t["quantity"]
                if abs(delta) > 1e-9 or lnote:
                    diff_any = True
                conn.execute("UPDATE stock_transfers SET recv_qty=?, recv_note=? WHERE id=?", (q, lnote, t["id"]))
                if abs(delta) > 1e-9:
                    p = conn.execute("SELECT stock_qty FROM products WHERE id=?", (t["to_product_id"],)).fetchone()
                    old = (p["stock_qty"] if p else 0) or 0
                    new = old + delta
                    conn.execute("UPDATE products SET stock_qty=? WHERE id=?", (new, t["to_product_id"]))
                    conn.execute("""
                        INSERT INTO stock_adjustments (shop_id, product_id, old_qty, new_qty, reason, adjust_date,
                                                       actor, kind, ref_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'receipt', ?)
                    """, (shop_id, t["to_product_id"], old, new, (lnote or "")[:200] or None, today,
                          accepted_by, rid))
            status = "diff" if (diff_any or note) else "ok"
            conn.execute("""UPDATE stock_receipts SET status=?, accepted_at=?, accepted_by=?, accepted_account=?,
                            accepted_emp_id=?, note=? WHERE id=? AND status='pending'""",
                         (status, now, accepted_by, (account or "")[:80] or None, emp_id, note, rid))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {"ok": True, "status": status}


# ============================ Ревизия ============================

def _rev_row(conn, shop_id: int, rid: int = None):
    if rid:
        return conn.execute("SELECT * FROM stock_revisions WHERE id=? AND shop_id=?", (rid, shop_id)).fetchone()
    return conn.execute("""SELECT * FROM stock_revisions WHERE shop_id=? AND status IN ('open', 'submitted')
                           ORDER BY id DESC LIMIT 1""", (shop_id,)).fetchone()


def revision_state(shop_id: int, show_money: bool, head_prices=None, show_system: bool = True) -> dict:
    """Текущая (открытая или сданная) ревизия точки + все товары для подсчёта."""
    products = db.list_products(shop_id)
    with get_conn() as conn:
        r = _rev_row(conn, shop_id)
        last = conn.execute("""SELECT id, done_at, done_by, shortage_value, surplus_value, shortage_n, surplus_n
                               FROM stock_revisions WHERE shop_id=? AND status='done' ORDER BY id DESC LIMIT 1""",
                            (shop_id,)).fetchone()
        lines = {}
        if r:
            for ln in conn.execute("SELECT * FROM stock_revision_lines WHERE revision_id=?", (r["id"],)).fetchall():
                lines[ln["product_id"]] = dict(ln)
    items = []
    short_v = surplus_v = 0
    short_n = surplus_n = 0
    for p in products:
        ln = lines.get(p["id"])
        it = {"product_id": p["id"], "name": p["name"], "unit": p["unit"], "category": p["category"],
              "counted": None, "counted_by": None}
        if show_system:
            it["system"] = _round_qty(p.get("stock_qty"))
        if ln:
            it["counted"] = _round_qty(ln["counted_qty"])
            it["counted_by"] = ln["counted_by"]
            if show_system:
                d = ln["counted_qty"] - ln["system_qty"]
                it["diff"] = _round_qty(d)
                it["system"] = _round_qty(ln["system_qty"])
                if show_money:
                    buy = _buy_price(p, head_prices)
                    if buy is not None and abs(d) > 1e-9:
                        it["diff_value"] = round(d * buy)
                        if d < 0:
                            short_v += -d * buy
                        else:
                            surplus_v += d * buy
                if d < -1e-9:
                    short_n += 1
                elif d > 1e-9:
                    surplus_n += 1
        items.append(it)
    out = {"revision": None, "items": items,
           "last": dict(last) if last else None}
    if r:
        out["revision"] = {"id": r["id"], "status": r["status"], "started_at": r["started_at"],
                           "started_by": r["started_by"], "submitted_at": r["submitted_at"],
                           "submitted_by": r["submitted_by"], "counted": len(lines), "total": len(products)}
        if show_system:
            out["revision"].update({"shortage_n": short_n, "surplus_n": surplus_n})
        if show_money:
            out["revision"].update({"shortage_value": round(short_v), "surplus_value": round(surplus_v)})
    if not show_money and out["last"]:
        out["last"].pop("shortage_value", None)
        out["last"].pop("surplus_value", None)
    return out


@_serialized
def revision_start(shop_id: int, actor: str) -> dict:
    with get_conn() as conn:
        r = _rev_row(conn, shop_id)
        if r:
            return {"ok": True, "id": r["id"]}
        cur = conn.execute("INSERT INTO stock_revisions (shop_id, status, started_at, started_by) VALUES (?, 'open', ?, ?)",
                           (shop_id, _now(), actor))
        conn.commit()
        return {"ok": True, "id": cur.lastrowid}


@_serialized
def revision_count(shop_id: int, rid: int, product_id: int, qty, actor: str) -> dict:
    """Записать, сколько товара насчитали. В момент подсчёта запоминается и
    остаток в системе — так продажи во время ревизии не дают ложной недостачи."""
    try:
        qty = None if qty in (None, "") else float(qty)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_qty"}
    if qty is not None and (not math.isfinite(qty) or qty < 0 or qty > 1e7):
        return {"ok": False, "error": "bad_qty"}
    with get_conn() as conn:
        r = _rev_row(conn, shop_id, rid)
        if not r or r["status"] != "open":
            return {"ok": False, "error": "not_open"}
        p = conn.execute("SELECT stock_qty FROM products WHERE id=? AND shop_id=? AND is_active=1",
                         (product_id, shop_id)).fetchone()
        if not p:
            return {"ok": False, "error": "no_product"}
        if qty is None:
            conn.execute("DELETE FROM stock_revision_lines WHERE revision_id=? AND product_id=?", (rid, product_id))
        else:
            conn.execute("""
                INSERT INTO stock_revision_lines (revision_id, product_id, system_qty, counted_qty, counted_at, counted_by)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(revision_id, product_id) DO UPDATE SET system_qty=excluded.system_qty,
                    counted_qty=excluded.counted_qty, counted_at=excluded.counted_at, counted_by=excluded.counted_by
            """, (rid, product_id, p["stock_qty"] or 0, qty, _now(), actor))
        conn.commit()
    return {"ok": True}


@_serialized
def revision_submit(shop_id: int, rid: int, actor: str) -> dict:
    with get_conn() as conn:
        r = _rev_row(conn, shop_id, rid)
        if not r or r["status"] != "open":
            return {"ok": False, "error": "not_open"}
        n = conn.execute("SELECT COUNT(*) FROM stock_revision_lines WHERE revision_id=?", (rid,)).fetchone()[0]
        if not n:
            return {"ok": False, "error": "empty"}
        conn.execute("UPDATE stock_revisions SET status='submitted', submitted_at=?, submitted_by=? WHERE id=?",
                     (_now(), actor, rid))
        conn.commit()
    return {"ok": True}


@_serialized
def revision_reopen(shop_id: int, rid: int) -> dict:
    with get_conn() as conn:
        r = _rev_row(conn, shop_id, rid)
        if not r or r["status"] != "submitted":
            return {"ok": False, "error": "not_submitted"}
        conn.execute("UPDATE stock_revisions SET status='open' WHERE id=?", (rid,))
        conn.commit()
    return {"ok": True}


@_serialized
def revision_cancel(shop_id: int, rid: int) -> dict:
    with get_conn() as conn:
        r = _rev_row(conn, shop_id, rid)
        if not r or r["status"] not in ("open", "submitted"):
            return {"ok": False, "error": "not_open"}
        conn.execute("UPDATE stock_revisions SET status='cancelled', done_at=? WHERE id=?", (_now(), rid))
        conn.commit()
    return {"ok": True}


@_serialized
def revision_apply(shop_id: int, rid: int, actor: str, head_prices=None) -> dict:
    """Исправить остатки по ревизии: остаток += (насчитали − было в системе в
    момент подсчёта). Каждая разница — строка в журнале «Ревизия №N»."""
    today = datetime.now().strftime("%Y-%m-%d")
    short_v = surplus_v = 0
    short_n = surplus_n = 0
    with get_conn() as conn:
        try:
            r = _rev_row(conn, shop_id, rid)
            if not r or r["status"] not in ("open", "submitted"):
                return {"ok": False, "error": "not_open"}
            lines = conn.execute("SELECT * FROM stock_revision_lines WHERE revision_id=?", (rid,)).fetchall()
            if not lines:
                return {"ok": False, "error": "empty"}
            for ln in lines:
                d = ln["counted_qty"] - ln["system_qty"]
                if abs(d) < 1e-9:
                    continue
                p = conn.execute("SELECT * FROM products WHERE id=? AND shop_id=?",
                                 (ln["product_id"], shop_id)).fetchone()
                if not p:
                    continue
                old = p["stock_qty"] or 0
                new = max(0.0, old + d)
                conn.execute("UPDATE products SET stock_qty=? WHERE id=?", (new, p["id"]))
                conn.execute("""
                    INSERT INTO stock_adjustments (shop_id, product_id, old_qty, new_qty, reason, adjust_date,
                                                   actor, kind, ref_id)
                    VALUES (?, ?, ?, ?, NULL, ?, ?, 'revision', ?)
                """, (shop_id, p["id"], old, new, today, actor, rid))
                buy = _buy_price(dict(p), head_prices)
                if d < 0:
                    short_n += 1
                    short_v += (-d) * (buy or 0)
                else:
                    surplus_n += 1
                    surplus_v += d * (buy or 0)
            conn.execute("""UPDATE stock_revisions SET status='done', done_at=?, done_by=?, shortage_value=?,
                            surplus_value=?, shortage_n=?, surplus_n=?, counted_n=? WHERE id=?""",
                         (_now(), actor, round(short_v), round(surplus_v), short_n, surplus_n, len(lines), rid))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {"ok": True, "shortage_value": round(short_v), "surplus_value": round(surplus_v),
            "shortage_n": short_n, "surplus_n": surplus_n}


def active_revision(shop_id: int):
    """Открытая / сданная ревизия точки — для плашки «Идёт ревизия»."""
    with get_conn() as conn:
        r = _rev_row(conn, shop_id)
        if not r:
            return None
        counted = conn.execute("SELECT COUNT(*) FROM stock_revision_lines WHERE revision_id=?", (r["id"],)).fetchone()[0]
        total = conn.execute("SELECT COUNT(*) FROM products WHERE shop_id=? AND is_active=1", (shop_id,)).fetchone()[0]
    return {"id": r["id"], "status": r["status"], "counted": counted, "total": total}


def last_revisions(shop_ids: list) -> dict:
    if not shop_ids:
        return {}
    with get_conn() as conn:
        rows = conn.execute(f"""
            SELECT r.* FROM stock_revisions r WHERE r.shop_id IN ({','.join('?' * len(shop_ids))})
              AND r.status IN ('done', 'submitted', 'open')
            ORDER BY r.id DESC
        """, shop_ids).fetchall()
    out = {}
    for r in rows:
        e = out.setdefault(r["shop_id"], {"done": None, "active": None})
        if r["status"] == "done" and not e["done"]:
            e["done"] = dict(r)
        if r["status"] in ("open", "submitted") and not e["active"]:
            e["active"] = dict(r)
    return out


# ============================ Списание ============================

@_serialized
def write_off(shop_id: int, product_id: int, qty, reason: str, note: str, actor: str,
              head_prices=None, expense_shop_id: int = None, expense_category: str = None,
              expense_name: str = None) -> dict:
    """Списание (пролили, брак, просрочка, на свою машину…): остаток −qty,
    строка в журнале с причиной, а стоимость по цене закупки — в расходы."""
    try:
        qty = float(qty)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_qty"}
    if not math.isfinite(qty) or qty <= 0:
        return {"ok": False, "error": "bad_qty"}
    if reason not in WRITEOFF_REASONS:
        return {"ok": False, "error": "bad_reason"}
    note = (str(note or "").strip())[:150]
    p = db.get_product(product_id, shop_id)
    if not p:
        return {"ok": False, "error": "no_product"}
    old = p.get("stock_qty") or 0
    if qty > old + 1e-9:
        return {"ok": False, "error": "not_enough", "available": _round_qty(old)}
    new = max(0.0, old - qty)
    buy = _buy_price(p, head_prices)
    amount = round(qty * buy) if buy else 0
    today = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        try:
            conn.execute("UPDATE products SET stock_qty=? WHERE id=?", (new, product_id))
            cur = conn.execute("""
                INSERT INTO stock_adjustments (shop_id, product_id, old_qty, new_qty, reason, adjust_date, actor, kind)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'writeoff')
            """, (shop_id, product_id, old, new, (reason + (":" + note if note else ""))[:200], today, actor))
            adj_id = cur.lastrowid
            if amount > 0 and expense_shop_id:
                conn.execute("""
                    INSERT INTO expense_entries (shop_id, recurring_expense_id, category, name, amount, expense_date, non_cash)
                    VALUES (?, NULL, ?, ?, ?, ?, 1)
                """, (expense_shop_id, (expense_category or "")[:60], (expense_name or "")[:120], amount, today))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {"ok": True, "amount": amount, "id": adj_id}


# ============================ Журнал ============================

def _emp_names(shop_id: int) -> dict:
    with get_conn() as conn:
        rows = conn.execute("SELECT id, full_name, username FROM shop_users WHERE shop_id=?", (shop_id,)).fetchall()
    return {r["id"]: (r["full_name"] or r["username"]) for r in rows}


def journal(shop_id: int, days: int = 14, show_money: bool = False, head_prices=None, product_id: int = None) -> list:
    """Каждое изменение остатка точки за период: продажа, бонус, приход,
    перемещение (с приёмкой), перенос в магазин, ручная правка, ревизия,
    списание, расхождение при приёмке — когда, кто, сколько.
    product_id — история одного товара (тогда смотрим глубже, без обрезки
    по последним JOURNAL_LIMIT записям всей точки)."""
    limit = JOURNAL_LIMIT if product_id is None else 20000
    days = max(1, min(int(days or 14), JOURNAL_MAX_DAYS))
    since = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    prod = {p["id"]: p for p in db.list_products(shop_id, active_only=False)}
    names = {}
    ev = []

    def money(pid, qty):
        if not show_money:
            return None
        p = prod.get(pid)
        buy = _buy_price(p, head_prices) if p else None
        return round(abs(qty) * buy) if buy else None

    with get_conn() as conn:
        for r in conn.execute("""
            SELECT r.*, o.number AS order_number FROM stock_restocks r
            LEFT JOIN supplier_orders o ON o.id = r.order_id
            WHERE r.shop_id=? AND r.restock_date >= ? ORDER BY r.id DESC LIMIT ?
        """, (shop_id, since, limit)).fetchall():
            ts = _utc_to_local(r["created_at"]) or (r["restock_date"] + " 00:00:00")
            e = {"type": "restock", "ts": ts, "pid": r["product_id"], "qty": _round_qty(r["quantity"]),
                 "actor": r["actor"], "order": r["order_number"]}
            if show_money and r["purchase_price"] is not None:
                e["value"] = round(r["quantity"] * r["purchase_price"])
            ev.append(e)

        for r in conn.execute("""
            SELECT t.*, rc.status AS rstatus, rc.accepted_by, rc.accepted_at, rc.id AS rid
            FROM stock_transfers t LEFT JOIN stock_receipts rc ON rc.id = t.receipt_id
            WHERE (t.from_shop_id=? OR t.to_shop_id=?) AND t.transfer_date >= ?
            ORDER BY t.id DESC LIMIT ?
        """, (shop_id, shop_id, since, limit)).fetchall():
            out_ = r["from_shop_id"] == shop_id
            other = r["to_shop_id"] if out_ else r["from_shop_id"]
            if other not in names:
                names[other] = _shop_name(db.get_shop(other))
            pid = r["from_product_id"] if out_ else r["to_product_id"]
            ts = _utc_to_local(r["created_at"]) or (r["transfer_date"] + " 00:00:00")
            e = {"type": "transfer_out" if out_ else "transfer_in", "ts": ts, "pid": pid,
                 "qty": _round_qty(-r["quantity"] if out_ else r["quantity"]), "actor": r["actor"],
                 "other": names[other], "receipt": r["rid"], "rstatus": r["rstatus"],
                 "accepted_by": r["accepted_by"], "accepted_at": r["accepted_at"],
                 "recv_qty": None if r["recv_qty"] is None else _round_qty(r["recv_qty"]),
                 "recv_note": r["recv_note"]}
            if out_ and pid not in prod:
                p = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
                if p:
                    prod[pid] = dict(p)
            e["value"] = money(pid, r["quantity"])
            ev.append(e)

        for r in conn.execute("""
            SELECT * FROM stock_adjustments WHERE shop_id=? AND adjust_date >= ? ORDER BY id DESC LIMIT ?
        """, (shop_id, since, limit)).fetchall():
            kind = r["kind"] or "manual"
            d = (r["new_qty"] or 0) - (r["old_qty"] or 0)
            ts = _utc_to_local(r["created_at"]) or (r["adjust_date"] + " 00:00:00")
            reason, note = r["reason"] or "", ""
            if kind == "writeoff" and ":" in reason:
                reason, note = reason.split(":", 1)
            e = {"type": kind, "ts": ts, "pid": r["product_id"], "qty": _round_qty(d), "actor": r["actor"],
                 "old": _round_qty(r["old_qty"]), "new": _round_qty(r["new_qty"]),
                 "reason": reason, "note": note, "ref": r["ref_id"]}
            e["value"] = money(r["product_id"], d)
            ev.append(e)

        for r in conn.execute("""
            SELECT * FROM store_moves WHERE shop_id=? AND move_date >= ? ORDER BY id DESC LIMIT ?
        """, (shop_id, since, limit)).fetchall():
            ts = _utc_to_local(r["created_at"]) or (r["move_date"] + " 00:00:00")
            ev.append({"type": "to_store" if r["quantity"] > 0 else "from_store", "ts": ts, "pid": r["product_id"],
                       "qty": _round_qty(abs(r["quantity"])), "actor": r["actor"]})

        rows = conn.execute("""
            SELECT oc.id, oc.change_date, oc.created_at, oc.items_json, oc.employee_id, oc.master_id, c.plate_number
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.items_json IS NOT NULL AND oc.items_json <> ''
            ORDER BY oc.id DESC LIMIT ?
        """, (shop_id, since, limit)).fetchall()
    emps = _emp_names(shop_id) if rows else {}
    for r in rows:
        try:
            items = json.loads(r["items_json"]) or []
        except (TypeError, ValueError):
            continue
        who = emps.get(r["master_id"]) or emps.get(r["employee_id"])
        ts = r["created_at"] or (r["change_date"] + " 00:00:00")
        plate = r["plate_number"] or ""
        if plate == db.WALKIN_PLATE or plate.startswith("#"):
            plate = ""
        for it in items:
            if not isinstance(it, dict) or not it.get("product_id"):
                continue
            try:
                q = float(it.get("qty") or 0)
            except (TypeError, ValueError):
                continue
            if not q:
                continue
            pid = it["product_id"]
            bonus = bool(it.get("bonus"))
            e = {"type": "bonus" if bonus else "sale", "ts": ts, "pid": pid, "qty": _round_qty(-q),
                 "actor": who, "plate": plate, "change_id": r["id"]}
            if show_money:
                cp = it.get("cost_price")
                e["value"] = round(q * cp) if cp is not None else money(pid, q)
            ev.append(e)

    if product_id is not None:
        ev = [e for e in ev if e["pid"] == product_id]
    for e in ev:
        p = prod.get(e["pid"])
        if not p:
            with get_conn() as conn:
                row = conn.execute("SELECT * FROM products WHERE id=?", (e["pid"],)).fetchone()
            p = dict(row) if row else {"name": "—", "unit": "pc", "category": "other"}
            prod[e["pid"]] = p
        e["name"] = p.get("name")
        e["unit"] = p.get("unit")
        e["category"] = p.get("category")
        if not show_money:
            e.pop("value", None)
    ev.sort(key=lambda x: x["ts"] or "", reverse=True)
    return ev[:JOURNAL_LIMIT]


# ============================ Обзор сети ============================

def _health(products: list) -> dict:
    n = len(products)
    out = sum(1 for p in products if p["status"] == "out")
    # «мало» — только у товара, который покупают; без продаж — отдельно
    low = sum(1 for p in products if p["status"] == "low" and not p["dead"])
    dead = sum(1 for p in products if p["status"] != "out" and p["dead"])
    ok = n - out - low - dead
    return {"n": n, "ok": ok, "low": low, "out": out, "dead": dead,
            "pct": round(ok / n * 100) if n else 100}


def hub(head_id: int, ov: dict = None, values: dict = None) -> dict:
    """Всё для вкладки «Обзор» владельца: деньги по местам, здоровье каждого
    склада, что требует внимания (заканчивается, можно перекинуть, лежит без
    продаж, без цены, приёмки, ревизии) и общий заказ на всю сеть.
    ov / values — уже посчитанные остатки и суммы (чтобы не считать дважды)."""
    head = db.get_shop(head_id) or {}
    store_on = db._store_on_shop(head)
    values = values or db.stock_value_breakdown(head_id)
    hp = _head_price_map(head_id)
    branches = [b for b, _ in db._network_branches(head_id)]
    shops = [(head_id, _shop_name(head), True)] + [(b["id"], _shop_name(b), False) for b in branches]
    ov = ov or {sid: db.get_warehouse_overview(sid)["products"] for sid, _, _ in shops}
    revs = last_revisions([sid for sid, _, _ in shops])
    now = datetime.now()

    def rev_info(sid):
        e = revs.get(sid) or {}
        done, active = e.get("done"), e.get("active")
        days = None
        if done and done.get("done_at"):
            try:
                days = (now - datetime.strptime(done["done_at"][:19], "%Y-%m-%d %H:%M:%S")).days
            except ValueError:
                days = None
        return {"days": days, "shortage_value": (done or {}).get("shortage_value"),
                "active": ({"id": active["id"], "status": active["status"]} if active else None)}

    with get_conn() as conn:
        pend = conn.execute("""SELECT to_shop_id, COUNT(*) n, MIN(created_at) first FROM stock_receipts
                               WHERE parent_shop_id=? AND status='pending' GROUP BY to_shop_id""",
                            (head_id,)).fetchall()
        since = (now - timedelta(days=14)).strftime("%Y-%m-%d")
        diffs = conn.execute("""SELECT * FROM stock_receipts WHERE parent_shop_id=? AND status='diff'
                                AND accepted_at >= ? ORDER BY id DESC LIMIT 10""", (head_id, since)).fetchall()
        names = {sid: nm for sid, nm, _ in shops}
        diff_list = [_receipt_dict(conn, r, True, hp, names) for r in diffs]
    pending = {r["to_shop_id"]: {"n": r["n"], "first": r["first"]} for r in pend}

    # места: основной / магазин / филиалы
    loc_val = {(l["kind"], l["id"]): l for l in values["locations"]}
    locations = []
    hp_list = ov[head_id]
    locations.append({"kind": "main", "id": head_id, "name": names[head_id],
                      "value": loc_val.get(("main", head_id), {}).get("value", 0),
                      "health": _health(hp_list),
                      "revision": rev_info(head_id), "pending": pending.get(head_id)})
    if store_on:
        st = [dict(p, status=p["store_status"], dead=False) for p in hp_list if (p.get("shop_qty") or 0) > 0
              or p["store_status"] != "ok"]
        locations.append({"kind": "store", "id": head_id, "name": names[head_id],
                          "value": loc_val.get(("store", head_id), {}).get("value", 0),
                          "health": _health(st),
                          "suggest": sum(1 for p in hp_list if p.get("store_suggest") and p["store_status"] != "ok")})
    for b in branches:
        locations.append({"kind": "branch", "id": b["id"], "name": names[b["id"]],
                          "value": loc_val.get(("branch", b["id"]), {}).get("value", 0),
                          "health": _health(ov[b["id"]]),
                          "revision": rev_info(b["id"]), "pending": pending.get(b["id"])})

    # заканчивается — по всей сети
    urgent = []
    for sid, nm, is_head in shops:
        for p in ov[sid]:
            if p["status"] in ("out", "low") and (p["per_day"] or p["status"] == "out"):
                urgent.append({"shop_id": sid, "shop": nm, "is_head": is_head, "product_id": p["id"],
                               "name": p["name"], "unit": p["unit"], "qty": _round_qty(p["stock_qty"]),
                               "days_left": p["days_left"], "status": p["status"], "per_day": p["per_day"]})
    urgent.sort(key=lambda u: (0 if u["status"] == "out" else 1, u["days_left"] if u["days_left"] is not None else 999))

    # можно перекинуть: с основного склада главной (то, что лишнее сверх её
    # собственной потребности) — филиалам, у которых заканчивается
    head_by_key = {db._norm_product_key(p): p for p in hp_list}
    spare = {}
    for k, p in head_by_key.items():
        spare[k] = db.spare_qty(p, store_on)
    moves = []
    for b in branches:
        lines = []
        for p in ov[b["id"]]:
            if not p["per_day"] or p["status"] not in ("out", "low"):
                continue
            k = db._norm_product_key(p)
            need = p["reorder_qty"] or 0
            give = min(need, spare.get(k, 0))
            if p["unit"] != "l":
                give = math.floor(give)
            if give <= 0:
                continue
            spare[k] -= give
            lines.append({"name": p["name"], "unit": p["unit"], "qty": _round_qty(give), "days_left": p["days_left"]})
        if lines:
            moves.append({"to_id": b["id"], "to": names[b["id"]], "lines": lines})

    # лежит без продаж
    dead_v, dead_n = 0, 0
    dead_top = []
    for sid, nm, _ in shops:
        for p in ov[sid]:
            if p["dead"]:
                buy = _buy_price(p, hp)
                v = (p["stock_qty"] or 0) * (buy or 0)
                dead_v += v
                dead_n += 1
                dead_top.append({"shop": nm, "name": p["name"], "qty": _round_qty(p["stock_qty"]),
                                 "unit": p["unit"], "value": round(v)})
    dead_top.sort(key=lambda d: -d["value"])

    # общий заказ на всю сеть: скорость продаж всей сети × 30 дней − весь остаток сети
    agg = {}
    for sid, _, _ in shops:
        for p in ov[sid]:
            k = db._norm_product_key(p)
            a = agg.setdefault(k, {"name": p["name"], "unit": p["unit"], "category": p["category"],
                                   "per_day": 0.0, "stock": 0.0, "supplier_id": None, "product_id": None})
            a["per_day"] += p["per_day"] or 0
            a["stock"] += max(p["stock_qty"] or 0, 0)
            if sid == head_id:
                a["supplier_id"] = p.get("supplier_id")
                a["product_id"] = p["id"]
    order = []
    for a in agg.values():
        if not a["per_day"]:
            continue
        need = a["per_day"] * db.WH_COVER_DAYS - a["stock"]
        if need <= 0:
            continue
        need = math.ceil(need)
        order.append({**a, "per_day": round(a["per_day"], 2), "stock": _round_qty(a["stock"]), "qty": need,
                      "days_left": round(a["stock"] / a["per_day"]) if a["per_day"] else None})
    order.sort(key=lambda o: o["days_left"] if o["days_left"] is not None else 999)

    revisions_due = []
    submitted = []
    for loc in locations:
        r = loc.get("revision")
        if not r:
            continue
        if r["active"] and r["active"]["status"] == "submitted":
            submitted.append({"shop_id": loc["id"], "name": loc["name"], "id": r["active"]["id"]})
        elif not r["active"] and (r["days"] is None or r["days"] >= REVISION_OLD_DAYS):
            revisions_due.append({"shop_id": loc["id"], "name": loc["name"], "days": r["days"]})

    return {"ok": True, "values": values, "locations": locations, "store_on": store_on,
            "has_branches": bool(branches),
            "urgent": urgent[:30], "urgent_n": len(urgent),
            "moves": moves, "store_suggest": next((l.get("suggest") for l in locations if l["kind"] == "store"), 0),
            "dead": {"n": dead_n, "value": round(dead_v), "top": dead_top[:10]},
            "missing_price": values["total"].get("missing", 0),
            "pending": [{"shop_id": k, "name": names.get(k, ""), **v} for k, v in pending.items()],
            "diffs": diff_list,
            "revisions_due": revisions_due, "revisions_submitted": submitted,
            "order": order[:60], "order_n": len(order)}
