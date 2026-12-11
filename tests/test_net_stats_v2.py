"""«Отчёты» у главной точки с филиалами (net_stats_v2): «Сегодня» по филиалу и
по всей сети, рейтинг точек за сегодня, предупреждение «точка стоит» и права."""
import json
import re
from datetime import datetime, timedelta

import pytest

import i18n

PW = "Pass12345!"


@pytest.fixture(scope="module")
def net():
    import database as db
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    h = db.create_shop("ns_head", PW, shop_name="NS Head")
    hid = h["id"] if isinstance(h, dict) else h
    b = db.create_branch_shop(hid, "ns_branch", PW, "NS Branch")
    bid = b["id"] if isinstance(b, dict) else b
    o = db.create_shop("ns_other", PW, shop_name="Other")
    oid = o["id"] if isinstance(o, dict) else o
    b2 = db.create_branch_shop(oid, "ns_other_br", PW, "Other Branch")
    obid = b2["id"] if isinstance(b2, dict) else b2
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    yday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        def car(sid, plate):
            conn.execute("INSERT INTO clients (shop_id, full_name, link_token) VALUES (?, 'C', ?)", (sid, "tok" + plate))
            cl = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute("INSERT INTO cars (shop_id, plate_number, client_id) VALUES (?, ?, ?)", (sid, plate, cl))
            return conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("INSERT INTO shop_users (shop_id, username, password_hash, full_name) VALUES (?, 'ns_m', 'x', 'Bobur')", (bid,))
        m = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        ch, cb = car(hid, "01N001NN"), car(bid, "01N002NN")
        items = [{"key": "fluid_0", "name": "Масло", "qty": 4, "total": 100000}]
        for c, day, cost, hm, mid in [
            (ch, today, 500000, "08:05:00", None),
            (cb, today, 300000, "08:10:00", m),
            (cb, today, 100000, "08:20:00", m),
            (cb, yday, 200000, "08:00:00", None),
        ]:
            conn.execute("INSERT INTO oil_changes (car_id, change_date, cost, items_json, created_at, master_id) "
                         "VALUES (?, ?, ?, ?, ?, ?)", (c, day, cost, json.dumps(items), f"{day} {hm}", mid))
        conn.commit()
    return {"db": db, "webapp": webapp, "hid": hid, "bid": bid, "oid": oid, "obid": obid}


def _client(net, sid, employee=False):
    db, webapp = net["db"], net["webapp"]
    shop = db.get_shop(sid)
    c = webapp.app.test_client()
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = shop["id"], shop.get("role") or "shop", shop["username"], employee
        s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def test_texts_both_languages():
    import panel_template
    src = open(panel_template.__file__, encoding="utf-8").read()
    keys = set(re.findall(r"\bT\.(ns_[a-z_]+)\b", src))
    assert keys
    missing = [k for k in keys if not i18n.RU.get(k) or not i18n.UZ.get(k)]
    assert not missing, missing


def test_head_sees_branch_today(net):
    c = _client(net, net["hid"])
    p = c.get(f"/api/stats/pulse?scope={net['bid']}").get_json()
    assert p["ok"] and p["hours"]["today"][-1] == 400000
    assert p["masters"][0]["name"] == "Bobur" and p["masters"][0]["count"] == 2
    d = c.get(f"/api/stats/day?scope={net['bid']}").get_json()
    assert d["ok"] and d["totals"]["revenue"] == 400000


def test_head_sees_network_today(net):
    c = _client(net, net["hid"])
    p = c.get("/api/stats/pulse?scope=all").get_json()
    assert p["ok"] and p["hours"]["today"][-1] == 900000
    assert any(m["name"].startswith("Bobur · ") for m in p["masters"])
    assert len(p["series"]["week"]["v"]) == 7
    # «вся сеть» в «Подробно за день» не открывается — только одна точка
    assert c.get("/api/stats/day?scope=all").status_code == 403


def test_overview_has_yesterday(net):
    c = _client(net, net["hid"])
    o = c.get(f"/api/network/overview?scope={net['bid']}").get_json()
    assert o["stats"]["yesterday"]["total"] == 200000
    assert "yesterday" in o["profit"]


def test_compare_today_rating(net):
    c = _client(net, net["hid"])
    r = c.get("/api/network/compare?period=today").get_json()
    assert r["period"] == "today"
    rows = {x["id"]: x for x in r["rows"]}
    assert rows[net["hid"]]["total"] == 500000 and rows[net["bid"]]["total"] == 400000
    assert rows[net["bid"]]["top_master"]["name"] == "Bobur"
    assert "idle" in rows[net["bid"]]
    assert r["rows"][0]["id"] == net["hid"]  # отсортировано по выручке


def test_no_leak_to_other_networks(net):
    c = _client(net, net["hid"])
    for url in (f"/api/stats/pulse?scope={net['obid']}", f"/api/stats/pulse?scope={net['oid']}",
                f"/api/stats/day?scope={net['obid']}"):
        assert c.get(url).status_code == 403, url


def test_branch_and_employee_cannot_use_scope(net):
    b = _client(net, net["bid"])
    assert b.get(f"/api/stats/pulse?scope={net['hid']}").status_code == 403
    assert b.get("/api/stats/pulse?scope=all").status_code == 403
    assert b.get(f"/api/stats/day?scope={net['hid']}").status_code == 403
    assert b.get("/api/stats/pulse").get_json()["ok"]  # своё «Сегодня» — как раньше
    e = _client(net, net["hid"], employee=True)
    assert e.get("/api/stats/pulse?scope=all").status_code in (401, 403)


def test_idle_rule(net):
    db = net["db"]
    now = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0)
    sid = net["bid"]
    assert db.point_idle(sid, now=now) is None  # раньше в 13–15 машин не бывало — не тревожим
    with db.get_conn() as conn:
        car = conn.execute("SELECT id FROM cars WHERE shop_id=?", (sid,)).fetchone()[0]
        for i in range(1, 8):
            day = (now - timedelta(days=i)).strftime("%Y-%m-%d")
            for hm in ("13:30:00", "14:10:00"):
                conn.execute("INSERT INTO oil_changes (car_id, change_date, cost, created_at) VALUES (?, ?, 1000, ?)",
                             (car, day, f"{day} {hm}"))
        conn.commit()
    idle = db.point_idle(sid, now=now)
    assert idle and idle["since"] == "08:20" and idle["usual"] == 2.0
    assert db.point_idle(sid, now=now.replace(hour=21)) is None  # вне рабочих часов


def test_flag_and_template(net):
    import features
    assert "net_stats_v2" in features.FEATURES
    assert features.FEATURES["net_stats_v2"]["default"] == "beta"
