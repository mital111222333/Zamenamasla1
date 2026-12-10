"""Пункт 3: честный пробег по сети и «Продаю машину»."""
import hashlib
import hmac
import json
import sqlite3
import time
import urllib.parse
from datetime import datetime, timedelta

import pytest

import carhist
import database as db

TG_OWNER = 881000111
TG_OTHER = 881000222
PW = "Zx9-carhist-pass"


def _q(sql, *a):
    with sqlite3.connect(db.DB_PATH) as c:
        c.row_factory = sqlite3.Row
        r = c.execute(sql, a)
        c.commit()
        return [dict(x) for x in r.fetchall()]


def _shop(name, beta=True):
    db.create_shop("ch_" + name, PW, name)
    sid = _q("SELECT id FROM shops WHERE username=?", "ch_" + name)[0]["id"]
    _q("UPDATE shops SET is_beta=? WHERE id=?", 1 if beta else 0, sid)
    return sid


def _car(shop_id, plate, tg=None):
    cl = db.get_or_create_client(shop_id, "Жасур", "+998901112233")
    cl = cl["id"] if isinstance(cl, dict) else cl
    if tg:
        _q("UPDATE clients SET telegram_id=? WHERE id=?", tg, cl)
    car = db.create_or_update_car(shop_id, plate, cl, "Chevrolet", "Cobalt")
    return car["id"] if isinstance(car, dict) else car


def _visit(car_id, km, days_ago, flag=None):
    d = (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d")
    with sqlite3.connect(db.DB_PATH) as c:
        oid = c.execute("INSERT INTO oil_changes (car_id, change_date, mileage, cost, km_flag, created_at) VALUES (?, ?, ?, 300000, ?, ?)",
                        (car_id, d, km, flag, d + " 10:00:00")).lastrowid
        c.commit()
    return oid


def _init_data(tg_id):
    import webapp
    user = json.dumps({"id": tg_id, "first_name": "Test"})
    data = {"auth_date": str(int(time.time())), "user": user}
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", webapp.BOT_TOKEN.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urllib.parse.urlencode(data)


@pytest.fixture(scope="module")
def world():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    db.set_feature_mode("car_history_km", "beta")
    a, b = _shop("KmA"), _shop("KmB")
    ca = _car(a, "01K111AA", TG_OWNER)
    cb = _car(b, "01K111AA")
    _visit(ca, 120000, 300)
    _visit(cb, 134900, 150)
    _visit(ca, 142300, 60)
    return {"webapp": webapp, "a": a, "b": b, "ca": ca, "cb": cb}


def _login(world, sid):
    c = world["webapp"].app.test_client()
    shop = db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = sid, shop["role"], shop["username"], False
        s["pwf"] = world["webapp"]._pw_fingerprint(shop.get("password_hash"))
    return c


def test_baseline_and_verdict_ok(world):
    b = carhist.baseline("01K111AA")
    assert b["km"] == 142300
    v = carhist.verdict("01 k 111 aa")
    assert v["state"] == "ok" and v["shops"] == 2 and v["km"] == 142300 and len(v["points"]) == 3


def test_history_api_gives_base_and_add_marks_lower(world):
    c = _login(world, world["b"])
    d = c.get("/api/history/01K111AA").get_json()
    assert d["km_base"]["km"] == 142300 and d["km_base"]["own"] is False and d["km_base"]["shop"] == "KmA"
    r = c.post("/api/add", json={"plate": "01K111AA", "owner_name": "Жасур", "mileage": "98400", "items": [],
                                  "interval_value": 3, "km_reason": "rollback"}).get_json()
    assert r["ok"]
    last = _q("SELECT km_flag FROM oil_changes WHERE car_id=? ORDER BY id DESC LIMIT 1", world["cb"])[0]
    assert last["km_flag"] == "rollback"
    v = carhist.verdict("01K111AA")
    assert v["state"] == "lower" and v["lower"]
    html = c.get("/passport/" + _q("SELECT passport_token FROM cars WHERE id=?", world["ca"])[0]["passport_token"]).get_data(as_text=True)
    assert "kmb warn" in html


def test_cluster_resets_and_higher_is_unflagged():
    sid = _shop("KmC")
    car = _car(sid, "01K222BB")
    _visit(car, 200000, 200)
    oc = _visit(car, 15000, 100)
    assert carhist.check_on_save(oc, sid, "01K222BB", 15000, "cluster") == "cluster"
    oc2 = _visit(car, 21000, 10)
    assert carhist.check_on_save(oc2, sid, "01K222BB", 21000) is None   # после щитка всё честно
    v = carhist.verdict("01K222BB")
    assert v["state"] == "ok" and v["cluster"]
    oc3 = _visit(car, 18000, 1)
    assert carhist.check_on_save(oc3, sid, "01K222BB", 18000, "bogus") == "lower"


def test_feature_off_no_flag_no_base():
    sid = _shop("KmOff", beta=False)
    car = _car(sid, "01K333CC")
    _visit(car, 90000, 100)
    oc = _visit(car, 50000, 1)
    assert carhist.check_on_save(oc, sid, "01K333CC", 50000) is None


def test_sale_link_flow(world):
    c = world["webapp"].app.test_client()
    h_own = {"X-Telegram-Init-Data": _init_data(TG_OWNER)}
    h_other = {"X-Telegram-Init-Data": _init_data(TG_OTHER)}
    g = c.get("/api/m/garage", headers=h_own).get_json()
    assert any(x.get("sale_ok") for x in g["cars"])
    assert c.get("/api/m/sale?plate=01K111AA", headers=h_other).status_code == 404
    r = c.post("/api/m/sale", json={"plate": "01K111AA", "show_costs": False, "show_owner": False, "days": 7},
               headers=h_own).get_json()
    assert r["ok"] and r["links"] and r["links"][0]["qr"].startswith("<svg")
    tok = r["token"]
    page = c.get("/p/" + tok).get_data(as_text=True)
    assert "01K111AA" in page and "Жасур" not in page and "300 000" not in page and "+998" not in page
    assert carhist.list_sale_links(TG_OWNER, "01K111AA")[0]["views"] == 1
    assert c.delete("/api/m/sale/" + tok, headers=h_other).status_code == 404
    assert c.delete("/api/m/sale/" + tok, headers=h_own).get_json()["ok"]
    assert c.get("/p/" + tok).status_code == 404
    r2 = c.post("/api/m/sale", json={"plate": "01K111AA", "show_costs": True, "show_owner": True, "days": 0},
                headers=h_own).get_json()
    page2 = c.get("/p/" + r2["token"]).get_data(as_text=True)
    assert "Жасур" in page2 and "300 000" in page2 and "+998" not in page2


def test_sale_link_expires():
    sid = _shop("KmExp")
    _car(sid, "01K444DD", TG_OWNER + 5)
    tok, err = carhist.create_sale_link(TG_OWNER + 5, "01K444DD", days=7)
    assert tok and not err
    _q("UPDATE sale_links SET expires_at='2020-01-01 00:00:00' WHERE token=?", tok)
    assert carhist.open_sale_link(tok) is None
