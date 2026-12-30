"""
«Главная» с настраиваемыми виджетами.

Каждый виджет — id из WIDGETS. Сервер сам решает, какие виджеты доступны
этой роли (владелец главной точки / филиал / сотрудник), и отдаёт данные
только для доступных. Правила те же, что в разделах:
- выручка, средний чек, отчёты, расходы, курс — не сотруднику;
- прибыль и поставщики — только главной (самостоятельной) точке, не филиалу
  и не сотруднику; закупочных цен нет нигде;
- склад — только при включённом складе и не сотруднику;
- сотрудник видит свою кассу, но не чужие деньги.

Раскладка хранится на сервере: у точки и у каждого сотрудника своя.
"""
from datetime import datetime, timedelta

from flask import g, jsonify, request, session

import database as db
import features
import winback
from webapp import app, login_required


# порядок = порядок в списке «+ Виджет»
WIDGETS = ("returned", "rev", "branches", "clients", "due", "queue", "debts", "stock", "month", "profit", "newrep", "avg",
           "dayclose", "usedoil", "cash", "team", "suppliers", "expenses", "topoils", "brands", "lost", "course",
           "rate", "recent")
# самое нужное — первым: на компьютере всё это помещается на один экран без прокрутки
DEFAULT_OWNER = ["returned", "rev", "due", "queue", "debts", "clients", "branches", "stock", "month", "profit", "dayclose", "brands", "recent"]
DEFAULT_EMPLOYEE = ["rev", "due", "queue", "debts", "cash", "team", "usedoil", "recent"]


def _ctx():
    shop = db.get_shop(g.shop_id) or {}
    emp, branch = bool(g.is_employee), bool(g.is_branch)
    staff = (not emp) and bool(db.list_shop_employees(g.shop_id))
    nets = [] if (emp or branch) else db.get_branches(g.shop_id)
    return {"shop": shop, "emp": emp, "branch": branch, "staff": staff, "nets": nets,
            "wh": bool(shop.get("warehouse_enabled")),
            "winback": (not emp) and features.enabled(winback.FEATURE, shop)}


def _available(c) -> list:
    emp, branch, wh = c["emp"], c["branch"], c["wh"]
    rules = {
        "stock": wh and not emp,
        "month": not emp, "avg": not emp, "expenses": not emp, "rate": not emp,
        "profit": not emp and not branch,
        "suppliers": wh and not emp and not branch,
        "cash": emp or c["staff"],
        "team": emp or c["staff"],
        "topoils": wh,
        "branches": bool(c.get("nets")),
        "returned": bool(c.get("winback")),
    }
    return [w for w in WIDGETS if rules.get(w, True)]


def _owner_key() -> str:
    if g.is_employee:
        return f"{g.shop_id}:e{g.employee_id or 0}"
    return f"{g.shop_id}:o"


# метка в сохранённой раскладке: виджет «OilBook вернул» уже предлагали —
# если владелец его убрал, сам он больше не появится
_RET_MARK = "!returned"


def _layout(avail) -> list:
    saved = db.get_home_layout(_owner_key())
    if saved is not None and "returned" in avail and "returned" not in saved and _RET_MARK not in saved:
        # новая функция у точки, которая уже настроила «Главную»: ставим первым один раз
        saved = ["returned"] + list(saved) + [_RET_MARK]
        db.set_home_layout(_owner_key(), saved)
    base = saved if saved is not None else (DEFAULT_EMPLOYEE if g.is_employee else DEFAULT_OWNER)
    seen, out = set(), []
    for w in base:
        if w in avail and w not in seen:
            seen.add(w)
            out.append(w)
    return out


def _recent(shop_id: int, limit: int = 4) -> list:
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.id, oc.cost, oc.created_at, oc.service_type, c.plate_number, c.car_brand, c.car_model
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND c.plate_number<>?
            ORDER BY oc.created_at DESC, oc.id DESC LIMIT ?
        """, (shop_id, db.WALKIN_PLATE, limit)).fetchall()
    return [{"plate": r["plate_number"], "car": " ".join(x for x in (r["car_brand"], r["car_model"]) if x),
             "at": r["created_at"], "cost": r["cost"] or 0} for r in rows]


def _week(shop_id: int) -> list:
    """Выручка и машины по дням за последние 7 дней (сегодня — последний)."""
    days = [(datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6, -1, -1)]
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.change_date AS d, COALESCE(SUM(oc.cost), 0) AS t,
                   SUM(CASE WHEN COALESCE(oc.service_type, '') <> 'used_oil' AND c.plate_number <> ? THEN 1 ELSE 0 END) AS n
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ?
            GROUP BY oc.change_date
        """, (db.WALKIN_PLATE, shop_id, days[0])).fetchall()
    got = {r["d"]: (r["t"] or 0, r["n"] or 0) for r in rows}
    return [{"d": d, "t": got.get(d, (0, 0))[0], "n": got.get(d, (0, 0))[1]} for d in days]


def _top_products(shop_id: int, limit: int = 3) -> list:
    """Что больше всего продали за 30 дней — по товарам склада (название
    товара, а не категория). Только количество, без цен и закупки."""
    import json
    d_from = (datetime.now() - timedelta(days=29)).strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.items_json IS NOT NULL
        """, (shop_id, d_from)).fetchall()
    tot = {}
    for r in rows:
        try:
            items = json.loads(r["items_json"]) or []
        except (TypeError, ValueError):
            continue
        for it in items:
            if not isinstance(it, dict) or not it.get("product_id") or not it.get("brand") or it.get("bonus"):
                continue
            k = str(it["brand"]).strip()
            unit = it.get("unit") or ("l" if str(it.get("key") or "").startswith("fluid_") else "pc")
            cur = tot.setdefault(k, {"name": k, "qty": 0.0, "unit": unit})
            try:
                cur["qty"] += float(it.get("qty") or 0)
            except (TypeError, ValueError):
                pass
    top = sorted(tot.values(), key=lambda x: -x["qty"])[:limit]
    for x in top:
        x["qty"] = round(x["qty"], 1) if x["qty"] % 1 else int(x["qty"])
    return top


_JOIN_2ND = {"OIL", "FILTER", "LUBE", "LUBRICANTS", "MOTOR"}


def _maker(name: str):
    """Производитель из названия товара: «Mitanol 5W-30» → Mitanol,
    «Liman OIL 10W-40» → Liman OIL, «ECO FILTER Spark» → ECO FILTER.
    Общие названия на кириллице («Воздушный фильтр») — без бренда."""
    t = str(name or "").split()
    if not t or any("а" <= ch.lower() <= "я" or ch.lower() == "ё" for ch in t[0]):
        return None
    if len(t) > 1 and t[1].isalpha() and (t[1].upper() in _JOIN_2ND or (t[0].isupper() and t[1].isupper())):
        return f"{t[0]} {t[1]}"
    return t[0]


def _top_brands(shop_id: int, limit: int = 4) -> list:
    """Какие бренды продаются лучше всего за 30 дней: доля в продажах товаров."""
    import json
    d_from = (datetime.now() - timedelta(days=29)).strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.items_json IS NOT NULL
        """, (shop_id, d_from)).fetchall()
    tot, all_sum = {}, 0.0
    for r in rows:
        try:
            items = json.loads(r["items_json"]) or []
        except (TypeError, ValueError):
            continue
        for it in items:
            if not isinstance(it, dict) or not it.get("brand"):
                continue
            mk = _maker(it["brand"])
            try:
                money = float(it.get("total") or 0)
            except (TypeError, ValueError):
                money = 0.0
            all_sum += money
            if not mk:
                continue
            cur = tot.setdefault(mk, {"name": mk, "sum": 0.0, "n": 0})
            cur["sum"] += money
            cur["n"] += 1
    top = sorted(tot.values(), key=lambda x: -x["sum"])[:limit]
    return [{"name": x["name"], "pct": round(x["sum"] * 100 / all_sum) if all_sum else 0, "n": x["n"]} for x in top]


def _split(c) -> dict:
    return {"new": (c or {}).get("new") or 0, "returning": (c or {}).get("returning") or 0}


def _data(w: str, c: dict, cache: dict):
    sid, emp = g.shop_id, c["emp"]
    today = datetime.now().strftime("%Y-%m-%d")
    month_start = datetime.now().strftime("%Y-%m-01")

    def rev():
        if "rev" not in cache:
            cache["rev"] = db.get_revenue_stats(sid)
        return cache["rev"]

    def due():
        if "due" not in cache:
            cache["due"] = db.base_due(sid)
        return cache["due"]

    if w == "returned":
        import returned_routes
        return returned_routes.home_widget(c["shop"], c["branch"])
    if w == "rev":
        r = rev()
        t = r.get("today") or {}
        yd, wk, mo = r.get("yesterday") or {}, r.get("week") or {}, r.get("month") or {}
        out = {"cars": t.get("count") or 0, **_split(t.get("clients")),
               "y_cars": yd.get("count") or 0, "wk_cars": wk.get("count") or 0, "mo_cars": mo.get("count") or 0, "sales": t.get("sales") or 0}
        if not emp:
            y = yd.get("total") or 0
            tot = t.get("total") or 0
            out.update({"total": tot, "avg": t.get("avg") or 0,
                        "pct": round((tot - y) * 100.0 / y, 1) if y else None,
                        # как заплатили сегодня: наличные / карта / в долг
                        "cash": t.get("cash") or 0, "card": t.get("card") or 0, "debt": t.get("debt_out") or 0,
                        "y_total": y, "wk_total": wk.get("total") or 0, "mo_total": mo.get("total") or 0,
                        "mo_avg": mo.get("avg") or 0, "day": datetime.now().day,
                        "plan": (c["shop"].get("month_plan") or 0) if not c["branch"] else 0,
                        "week": _week(sid)})
        else:
            out["week"] = [{"d": x["d"], "n": x["n"]} for x in _week(sid)]
        return out
    if w == "branches":
        out = []
        for b in [c["shop"]] + list(c["nets"]):
            t = (db.get_revenue_stats(b["id"]).get("today") or {})
            out.append({"name": b.get("shop_name") or b.get("username"), "total": t.get("total") or 0,
                        "cars": t.get("count") or 0, "head": b["id"] == sid})
        return {"rows": out}
    if w == "clients":
        m = rev().get("month") or {}
        return {"total": due().get("clients") or 0, "new_month": _split(m.get("clients"))["new"]}
    if w == "due":
        cn = due().get("counts") or {}
        return {"now": (cn.get("today") or 0) + (cn.get("overdue") or 0), "overdue": cn.get("overdue") or 0,
                "tomorrow": cn.get("tomorrow") or 0, "week": cn.get("week") or 0}
    if w == "lost":
        return {"n": (due().get("counts") or {}).get("lost") or 0}
    if w == "queue":
        q = db.queue_list(sid)
        waiting = [r for r in q if r.get("status") == "wait"]
        return {"n": len([r for r in q if r.get("status") in ("wait", "work")]),
                "work": len([r for r in q if r.get("status") == "work"]),
                "next": waiting[0].get("plate") if waiting else None}
    if w == "debts":
        d = db.get_debts_overview(sid)
        return {"total": d.get("total_remaining") or 0, "overdue": d.get("overdue_remaining") or 0,
                "n": d.get("count") or 0}
    if w == "stock":
        s = (db.get_warehouse_overview(sid).get("summary") or {})
        low, out, dead = s.get("low_count") or 0, s.get("out_count") or 0, s.get("dead_count") or 0
        n = s.get("product_count") or 0
        # стоимость склада: главной — по закупке, филиалу — по цене продажи (закупку филиал не видит)
        value = (s.get("retail_value") if c["branch"] else s.get("stock_value")) or 0
        from webapp import _effective_usd_rate
        rate = _effective_usd_rate(c["shop"])
        return {"low": low, "out": out, "dead": dead, "ok": max(0, n - low - out - dead), "total": n,
                "usd": round(value / float(rate)) if rate else None, "uzs": None if rate else round(value),
                "by": "retail" if c["branch"] else "cost"}
    if w == "month":
        m = rev().get("month") or {}
        return {"total": m.get("total") or 0, "cars": m.get("count") or 0}
    if w == "avg":
        r = rev()
        return {"today": (r.get("today") or {}).get("avg") or 0, "month": (r.get("month") or {}).get("avg") or 0}
    if w == "newrep":
        r = rev()
        return {"today": _split((r.get("today") or {}).get("clients")),
                "week": _split((r.get("week") or {}).get("clients")),
                "month": _split((r.get("month") or {}).get("clients"))}
    if w == "profit":
        return {"month": db.get_profit_range(sid, month_start, today)}
    if w == "dayclose":
        done = db.get_day_closing(sid, today)
        out = {"closed": bool(done)}
        if not emp:
            out["expected"] = db.day_close_summary(sid, today).get("expected") or 0
        return out
    if w == "usedoil":
        u = db.used_oil_overview(sid, full=False, employee_id=g.employee_id)
        return {"balance": u.get("balance") or 0, "today": (u.get("today") or {}).get("collected") or 0}
    if w == "cash":
        if emp:
            if not g.employee_id:
                return None
            return {"mine": True, "balance": db.get_employee_cash(sid, g.employee_id).get("balance") or 0}
        lst = db.list_staff_cash(sid)
        return {"mine": False, "balance": sum(max(0, x.get("balance") or 0) for x in lst),
                "n": sum(1 for x in lst if (x.get("balance") or 0) > 0)}
    if w == "team":
        res = db.team_overview(sid, db.team_current_period(), with_money=False,
                               only_employee=g.employee_id if emp else None)
        board = [r for r in (res.get("board") or []) if r.get("place")]
        top = [{"name": r["name"], "services": r["services"], "place": r["place"]} for r in board[:3]]
        out = {"top": top}
        if emp:
            me = next((r for r in res.get("board") or [] if r["id"] == g.employee_id), None)
            out["me"] = {"place": me.get("place"), "services": me.get("services")} if me else None
        return out
    if w == "suppliers":
        t = db.supplier_totals(db.list_suppliers(sid))
        return {"owe": t["owe"], "overdue": t["overdue"], "overdue_n": t["overdue_count"]}
    if w == "expenses":
        rows = db.get_expenses(sid, month_start, today)
        by = {}
        for e in rows:
            by[e.get("category") or ""] = by.get(e.get("category") or "", 0) + (e.get("amount") or 0)
        top = max(by.items(), key=lambda kv: kv[1])[0] if by else None
        return {"total": sum(by.values()), "top": top}
    if w == "topoils":
        return {"items": _top_products(sid)}
    if w == "brands":
        return {"items": _top_brands(sid)}
    if w == "course":
        from webapp import _course_max, _course_user_key
        prog = db.course_progress(sid, _course_user_key())
        total = _course_max()
        return {"done": sum(1 for n in range(1, total + 1) if (prog.get(n) or {}).get("passed")), "total": total}
    if w == "rate":
        from webapp import _effective_usd_rate
        return {"rate": _effective_usd_rate(c["shop"])}
    if w == "recent":
        rows = _recent(sid)
        if emp:
            for r in rows:
                r.pop("cost", None)
        return {"rows": rows}
    return None


@app.route("/api/home")
@login_required
def api_home():
    c = _ctx()
    avail = _available(c)
    layout = _layout(avail)
    cache, data = {}, {}
    for w in layout:
        try:
            data[w] = _data(w, c, cache)
        except Exception as e:  # один сломанный виджет не должен ронять всю главную
            app.logger.warning(f"home widget {w}: {e}")
            data[w] = None
    return jsonify({"ok": True, "employee": c["emp"], "branch": c["branch"],
                    "available": avail, "layout": layout, "data": data})


@app.route("/api/home/layout", methods=["POST"])
@login_required
def api_home_layout():
    body = request.get_json(silent=True) or {}
    avail = _available(_ctx())
    ids = body.get("layout")
    if body.get("reset"):
        with db.get_conn() as conn:
            conn.execute("DELETE FROM home_layouts WHERE owner_key=?", (_owner_key(),))
            conn.commit()
        return jsonify({"ok": True, "layout": _layout(avail)})
    if not isinstance(ids, list) or len(ids) > len(WIDGETS):
        return jsonify({"ok": False, "error": "bad layout"}), 400
    clean = []
    for w in ids:
        if isinstance(w, str) and w in avail and w not in clean:
            clean.append(w)
    saved = clean + ([_RET_MARK] if "returned" in avail else [])
    db.set_home_layout(_owner_key(), saved)
    return jsonify({"ok": True, "layout": clean})
