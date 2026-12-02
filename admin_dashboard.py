"""Дашборд админ-панели платформы: все главные цифры OilBook одним запросом.

Что здесь есть — только то, что админу можно видеть по соглашению с точками
(docs/foydalanish_shartlari_uz.md, разделы 5.2–5.3):
- данные аккаунтов: точки, филиалы, статус подписки, оплаты подписки
  (это доход самой платформы), дата последней активности;
- заявки на регистрацию и откуда они пришли (реклама, UTM);
- общая активность сети — только количество, без денег и без названий,
  и только если в цифре участвуют не меньше db.ADMIN_MIN_SHOPS точек.

Выручки, клиентов, цен и продаж отдельных точек здесь нет и быть не должно
(за этим следит tests/test_admin_dashboard.py)."""
from datetime import datetime, timedelta

import database as db

PERIODS = (7, 30, 90, 365)


def _day(s):
    return (s or "")[:10]


def _series(f, days, counts):
    """Ряд [день, число] для графика; для длинного периода — суммы по неделям."""
    if days <= 92:
        return [[(f + timedelta(days=i)).strftime("%Y-%m-%d"),
                 counts.get((f + timedelta(days=i)).strftime("%Y-%m-%d"), 0)] for i in range(days)]
    out = []
    for w in range(0, days, 7):
        start = f + timedelta(days=w)
        n = sum(counts.get((start + timedelta(days=k)).strftime("%Y-%m-%d"), 0) for k in range(min(7, days - w)))
        out.append([start.strftime("%Y-%m-%d"), n])
    return out


def _delta(cur, prev):
    if not prev:
        return None
    return round((cur - prev) * 100.0 / prev, 1)


def build(days: int = 30) -> dict:
    days = days if days in PERIODS else 30
    today = db._today()
    f = today - timedelta(days=days - 1)
    pf, pt = f - timedelta(days=days), f - timedelta(days=1)
    fs, ts, pfs, pts = (d.strftime("%Y-%m-%d") for d in (f, today, pf, pt))

    inc = db.get_income_overview(fs, ts)
    settings = db.get_platform_settings()

    with db.get_conn() as conn:
        heads = db._inc_heads(conn, settings)
        all_points = [dict(r) for r in conn.execute(
            "SELECT id, role, parent_shop_id, shop_name, username, is_active, created_at "
            "FROM shops WHERE role IN ('shop', 'branch')").fetchall()]
        last_act = {r["shop_id"]: r["d"] for r in conn.execute(
            "SELECT c.shop_id, MAX(substr(oc.change_date, 1, 10)) AS d FROM oil_changes oc "
            "JOIN cars c ON c.id = oc.car_id WHERE substr(oc.change_date, 1, 10) <= ? GROUP BY c.shop_id",
            (ts,)).fetchall()}
        # активность по дням: сколько РАЗНЫХ точек работало в программе
        act_rows = conn.execute(
            "SELECT substr(oc.change_date, 1, 10) AS d, c.shop_id AS s, COUNT(*) AS n "
            "FROM oil_changes oc JOIN cars c ON c.id = oc.car_id "
            "WHERE substr(oc.change_date, 1, 10) BETWEEN ? AND ? GROUP BY d, s", (pfs, ts)).fetchall()
        reg_cols = {r["name"] for r in conn.execute("PRAGMA table_info(registration_requests)").fetchall()}
        extra = ", ".join(c if c in reg_cols else f"NULL AS {c}" for c in ("utm_source", "utm_campaign"))
        regs = [dict(r) for r in conn.execute(
            f"SELECT id, status, shop_name, city, created_at, shop_id, {extra} "
            "FROM registration_requests WHERE substr(created_at, 1, 10) >= ? ORDER BY id DESC", (pfs,)).fetchall()]
        pend_regs = conn.execute("SELECT COUNT(*) FROM registration_requests WHERE status='pending'").fetchone()[0]
        pays = [dict(r) for r in conn.execute(
            "SELECT p.id, p.shop_id, p.kind, p.months, p.amount, p.method, p.status, "
            "COALESCE(p.decided_at, p.created_at) AS at, s.shop_name, s.username "
            "FROM sub_payments p LEFT JOIN shops s ON s.id = p.shop_id "
            "WHERE p.status IN ('confirmed', 'pending') ORDER BY COALESCE(p.decided_at, p.created_at) DESC "
            "LIMIT 12").fetchall()]
        try:
            sec_high = conn.execute(
                "SELECT COUNT(*) FROM security_events WHERE severity='high' AND created_at >= ?",
                ((datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d"),)).fetchone()[0]
        except Exception:
            sec_high = 0

    # ---------- точки ----------
    mains = [p for p in all_points if p["role"] == "shop"]
    branches = [p for p in all_points if p["role"] == "branch"]
    new_cur = sum(1 for p in mains if fs <= _day(p["created_at"]) <= ts)
    new_prev = sum(1 for p in mains if pfs <= _day(p["created_at"]) <= pts)
    new_by_day = {}
    for p in mains:
        d = _day(p["created_at"])
        if fs <= d <= ts:
            new_by_day[d] = new_by_day.get(d, 0) + 1

    # ---------- здоровье сети: давно ли точка работала в программе ----------
    health = {"green": 0, "yellow": 0, "red": 0, "off": 0}
    for p in all_points:
        if not p["is_active"]:
            health["off"] += 1
            continue
        last = db._parse_day(last_act.get(p["id"]))
        idle = (today - last).days if last else None
        health["green" if idle is not None and idle <= 3 else "yellow" if idle is not None and idle <= 14 else "red"] += 1

    # ---------- активность по дням (только количество точек) ----------
    dau, vol, vol_prev = {}, {}, {}
    shops_cur, shops_prev = set(), set()
    for r in act_rows:
        if r["d"] >= fs:
            dau[r["d"]] = dau.get(r["d"], 0) + 1
            vol[r["d"]] = vol.get(r["d"], 0) + r["n"]
            shops_cur.add(r["s"])
        else:
            vol_prev[r["d"]] = vol_prev.get(r["d"], 0) + r["n"]
            shops_prev.add(r["s"])
    active_shops = len(shops_cur)
    # объём работы всей сети — только если цифра собрана минимум из N точек
    network = None
    if active_shops >= db.ADMIN_MIN_SHOPS:
        total = sum(vol.values())
        prev_total = sum(vol_prev.values()) if len(shops_prev) >= db.ADMIN_MIN_SHOPS else 0
        network = {"total": total, "delta": _delta(total, prev_total), "series": _series(f, days, vol)}
    dau_series = _series(f, days, dau)
    if days > 92:  # по неделям — среднее в день
        dau_series = [[d, round(n / 7.0, 1)] for d, n in dau_series]

    # ---------- кому нужно внимание ----------
    def head_row(h, **more):
        return {"id": h["id"], "name": h["name"], "phone": h.get("phone") or "", **more}

    expiring = sorted((h for h in heads if h["status"] in ("soon", "grace")),
                      key=lambda h: h["days_left"] if h["days_left"] is not None else 99)
    trials_ending = sorted((h for h in heads if h["status"] == "trial" and h["days_left"] is not None
                            and h["days_left"] <= 3), key=lambda h: h["days_left"])
    branch_ids = {}
    for b in branches:
        branch_ids.setdefault(b["parent_shop_id"], []).append(b["id"])
    at_risk = []
    for h in heads:
        if h["status"] not in ("paying", "soon", "grace", "lifetime", "trial"):
            continue
        lasts = [db._parse_day(last_act.get(i)) for i in [h["id"]] + branch_ids.get(h["id"], [])]
        lasts = [x for x in lasts if x]
        last = max(lasts) if lasts else None
        idle = (today - last).days if last else None
        if idle is None or idle > 14:
            at_risk.append(head_row(h, status=h["status"], idle=idle, last=last.strftime("%Y-%m-%d") if last else None))
    at_risk.sort(key=lambda r: -(r["idle"] if r["idle"] is not None else 10 ** 6))

    # ---------- воронка заявок и источники ----------
    cur_regs = [r for r in regs if _day(r["created_at"]) >= fs]
    prev_regs = [r for r in regs if _day(r["created_at"]) < fs]
    paid_heads = {h["id"] for h in heads if h["paid_count"]}
    funnel = {
        "created": len(cur_regs),
        "confirmed": sum(1 for r in cur_regs if r["status"] in ("pending", "approved", "rejected")),
        "approved": sum(1 for r in cur_regs if r["status"] == "approved"),
        "paid": sum(1 for r in cur_regs if r["status"] == "approved" and r["shop_id"] in paid_heads),
    }
    sources = {}
    for r in cur_regs:
        src = (r.get("utm_source") or "").strip().lower() or "direct"
        s = sources.setdefault(src, {"source": src, "leads": 0, "approved": 0, "paid": 0, "campaigns": {}})
        s["leads"] += 1
        if r["status"] == "approved":
            s["approved"] += 1
            if r["shop_id"] in paid_heads:
                s["paid"] += 1
        camp = (r.get("utm_campaign") or "").strip()
        if camp:
            s["campaigns"][camp] = s["campaigns"].get(camp, 0) + 1
    src_list = sorted(sources.values(), key=lambda s: -s["leads"])
    for s in src_list:
        s["campaigns"] = [{"name": k, "n": v} for k, v in sorted(s["campaigns"].items(), key=lambda kv: -kv[1])[:5]]
    reg_by_day, cities = {}, {}
    for r in cur_regs:
        d = _day(r["created_at"])
        reg_by_day[d] = reg_by_day.get(d, 0) + 1
        c = " ".join((r.get("city") or "").split()).title()
        if c:
            cities[c] = cities.get(c, 0) + 1

    # ---------- лента событий ----------
    feed = []
    for p in pays:
        feed.append({"at": p["at"], "type": "pay_" + p["status"], "name": p["shop_name"] or p["username"] or "—",
                     "shop_id": p["shop_id"], "amount": p["amount"], "kind": p["kind"], "months": p["months"],
                     "method": p["method"]})
    for r in regs[:12]:
        feed.append({"at": r["created_at"], "type": "reg_" + (r["status"] or "new"), "name": r["shop_name"],
                     "city": r.get("city") or "", "source": r.get("utm_source") or ""})
    for p in sorted(mains, key=lambda p: p["created_at"] or "", reverse=True)[:8]:
        feed.append({"at": p["created_at"], "type": "shop_new", "name": p["shop_name"] or p["username"],
                     "shop_id": p["id"]})
    feed.sort(key=lambda e: e["at"] or "", reverse=True)

    return {
        "ok": True, "days": days, "from": fs, "to": ts, "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "shops": {
            "mains": len(mains), "branches": len(branches), "points": len(all_points),
            "active": sum(1 for p in all_points if p["is_active"]),
            "new": new_cur, "new_prev": new_prev, "new_delta": _delta(new_cur, new_prev),
            "new_series": _series(f, days, new_by_day),
        },
        "health": health,
        "activity": {
            "active_shops": active_shops, "active_prev": len(shops_prev),
            "active_delta": _delta(active_shops, len(shops_prev)),
            "dau_series": dau_series, "dau_avg": round(sum(dau.values()) / float(days), 1),
        },
        "network": network, "min_shops": db.ADMIN_MIN_SHOPS,
        "money": {
            "mrr": inc["mrr"], "arr": inc["arr"], "arpu": inc["arpu"], "paying": inc["paying"],
            "received": inc["received"], "prev_received": inc["prev_received"],
            "received_delta": _delta(inc["received"], inc["prev_received"]),
            "payments": inc["payments"], "avg": inc["avg"],
            "months": inc["months"], "months_received": inc["months_received"], "months_spread": inc["months_spread"],
            "by_method": inc["by_method"], "by_kind": inc["by_kind"], "terms": inc["terms"],
            "forecast": inc["forecast"], "churn_pct": inc["churn_pct"], "churned_count": inc["churned_count"],
            "lost_mrr": inc["lost_mrr"], "new_paying": inc["new_paying"],
            "trial_total": inc["trial_total"], "trial_paid": inc["trial_paid"], "trial_conv": inc["trial_conv"],
        },
        "statuses": inc["counts"],
        "funnel": funnel, "funnel_prev": len(prev_regs),
        "sources": src_list, "reg_series": _series(f, days, reg_by_day),
        "cities": [{"city": k, "n": v} for k, v in sorted(cities.items(), key=lambda kv: -kv[1])[:8]],
        "attention": {
            "pending_pay": inc["pending"]["count"], "pending_pay_sum": inc["pending"]["sum"],
            "pending_regs": pend_regs, "ref_owed": inc["ref_owed"]["count"], "ref_owed_sum": inc["ref_owed"]["sum"],
            "security_high": sec_high,
            "expiring": [head_row(h, status=h["status"], days_left=h["days_left"], monthly=h["monthly"],
                                  has_tg=h["has_tg"]) for h in expiring[:12]],
            "expiring_count": len(expiring),
            "trials_ending": [head_row(h, days_left=h["days_left"]) for h in trials_ending[:8]],
            "at_risk": at_risk[:12], "at_risk_count": len(at_risk),
        },
        "feed": feed[:16],
    }
