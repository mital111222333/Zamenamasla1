"""
«Главная» (вариант A «Светлый 3D»): короткая сводка точки одним запросом.

Что отдаём и кому:
- выручка за сегодня и сравнение со вчера — только владельцу/филиалу
  (сотруднику выручка закрыта так же, как /api/stats);
- сколько товаров заканчивается — только если склад включён и это не сотрудник;
- прибыль и закупочные цены здесь НЕ отдаём никому (главная — для всех ролей);
- клиенты, долги, очередь, кому пора на замену, последние замены — всем,
  кто и так видит эти разделы.
"""
from flask import g, jsonify

import database as db
from webapp import app, login_required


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
    """Выручка по дням за последние 7 дней (сегодня — последний столбик)."""
    from datetime import datetime, timedelta
    days = [(datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6, -1, -1)]
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.change_date AS d, COALESCE(SUM(oc.cost), 0) AS t
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.cost IS NOT NULL AND oc.change_date >= ?
            GROUP BY oc.change_date
        """, (shop_id, days[0])).fetchall()
    got = {r["d"]: r["t"] or 0 for r in rows}
    return [{"d": d, "t": got.get(d, 0)} for d in days]


@app.route("/api/home")
@login_required
def api_home():
    sid = g.shop_id
    shop = db.get_shop(sid) or {}
    out = {"ok": True, "employee": bool(g.is_employee)}

    rev = db.get_revenue_stats(sid)
    today = rev.get("today") or {}
    out["cars_today"] = today.get("count") or 0
    if not g.is_employee:
        y = (rev.get("yesterday") or {}).get("total") or 0
        t = today.get("total") or 0
        out["revenue_today"] = t
        out["revenue_yesterday"] = y
        out["pct"] = round((t - y) * 100.0 / y, 1) if y else None
        out["week"] = _week(sid)
        mon = rev.get("month") or {}
        out["avg_today"] = round(t / out["cars_today"]) if out["cars_today"] else 0
        out["month_total"] = mon.get("total") or 0

    due = db.base_due(sid)
    counts = due.get("counts") or {}
    out["clients"] = due.get("clients") or 0
    out["due_now"] = (counts.get("today") or 0) + (counts.get("overdue") or 0)

    debts = db.get_debts_overview(sid)
    out["debts_total"] = debts.get("total_remaining") or 0
    out["debts_count"] = debts.get("count") or 0

    if shop.get("warehouse_enabled") and not g.is_employee:
        s = (db.get_warehouse_overview(sid).get("summary") or {})
        out["stock_low"] = (s.get("low_count") or 0) + (s.get("out_count") or 0)

    q = db.queue_list(sid)
    waiting = [r for r in q if r.get("status") == "wait"]
    out["queue"] = len([r for r in q if r.get("status") in ("wait", "work")])
    out["queue_next"] = ({"plate": waiting[0].get("plate"), "car": waiting[0].get("car_label") or waiting[0].get("what") or ""}
                         if waiting else None)

    out["recent"] = _recent(sid)
    if g.is_employee:
        for r in out["recent"]:
            r.pop("cost", None)
    return jsonify(out)
