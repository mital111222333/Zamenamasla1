"""Продажа без машины: скидка (суммой / процентом), бонус товаром, список продаж
за день, изменение количества (возврат части на склад) и удаление."""
from datetime import datetime

import pytest


def _today():
    return datetime.now().strftime("%Y-%m-%d")


@pytest.fixture(scope="module")
def env():
    import database as db
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    head = db.create_shop("wse_head", "Pass12345!", shop_name="WSE Head")
    hid = head["id"] if isinstance(head, dict) else head
    db.set_shop_warehouse_enabled(hid, True)
    db.set_shop_dir_enabled(hid, "part", True)
    return {"db": db, "webapp": webapp, "hid": hid}


def _login(env):
    db, webapp = env["db"], env["webapp"]
    shop = db.get_shop(env["hid"])
    c = webapp.app.test_client()
    with c.session_transaction() as s:
        s["shop_id"], s["role"] = env["hid"], "shop"
        s["username"], s["is_employee"] = shop["username"], False
        s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def _line(pid, qty, price=100000):
    return {"key": "other_stock", "name": "Kanistra", "product_id": pid, "unit_price": price,
            "qty": qty, "total": price * qty}


def test_sale_with_discount_and_bonus(env):
    db = env["db"]
    c = _login(env)
    p = db.create_product(env["hid"], "other", "Kanistra A", "pc", 100000, 60000, 10, dir="part")
    gift = db.create_product(env["hid"], "other", "Salfetka", "pc", 5000, 2000, 10, dir="part")
    r = c.post("/api/walkin", json={"kind": "sale", "cash_amount": 360000, "card_amount": 0,
                                    "discount": 40000, "discount_pct": 10,
                                    "items": [_line(p["id"], 4),
                                              {"key": "bonus", "name": "Salfetka", "product_id": gift["id"],
                                               "unit_price": 0, "qty": 1, "total": 0, "bonus": 1}]}).get_json()
    assert r["ok"] and r["total"] == 360000
    rec = db.get_oil_change_for_shop(r["id"], env["hid"])
    assert rec["discount_amount"] == 40000 and rec["discount_pct"] == 10
    assert rec["cash_amount"] == 360000 and rec["service_type"] == "sale"
    assert db.get_product(gift["id"], env["hid"])["stock_qty"] == 9


def test_debt_rest_accounts_for_discount(env):
    c = _login(env)
    p = env["db"].create_product(env["hid"], "other", "Kanistra D", "pc", 100000, 60000, 10, dir="part")
    r = c.post("/api/walkin", json={"kind": "sale", "cash_amount": 50000, "card_amount": 0, "discount": 50000,
                                    "debt": {"name": "Ali", "days": 7}, "items": [_line(p["id"], 2)]}).get_json()
    assert r["ok"]
    sale = next(s for s in c.get("/api/walkin/sales").get_json()["sales"] if s["id"] == r["id"])
    assert sale["total"] == 150000 and sale["debt"] == 100000 and sale["debtor"] == "Ali"


def test_partial_return_and_delete(env):
    db = env["db"]
    c = _login(env)
    p = db.create_product(env["hid"], "other", "Kanistra R", "pc", 100000, 60000, 10, dir="part")
    r = c.post("/api/walkin", json={"kind": "sale", "cash_amount": 400000, "card_amount": 0,
                                    "items": [_line(p["id"], 4)]}).get_json()
    assert db.get_product(p["id"], env["hid"])["stock_qty"] == 6
    sales = c.get("/api/walkin/sales?day=" + _today()).get_json()["sales"]
    sale = next(s for s in sales if s["id"] == r["id"])
    assert sale["items"][0]["product_id"] == p["id"] and sale["items"][0]["qty"] == 4
    # клиент вернул 2 канистры из 4
    j = c.put(f"/api/oil_change/{r['id']}", json={"items": [_line(p["id"], 2)], "discount": 0}).get_json()
    assert j["ok"]
    rec = db.get_oil_change_for_shop(r["id"], env["hid"])
    assert rec["cost"] == 200000 and rec["cash_amount"] == 200000
    assert rec["service_type"] == "sale"  # осталась продажей без машины
    assert db.get_product(p["id"], env["hid"])["stock_qty"] == 8
    assert any(s["id"] == r["id"] for s in c.get("/api/walkin/sales").get_json()["sales"])
    # вернул всё — продажа удаляется, товар на складе
    assert c.delete(f"/api/oil_change/{r['id']}").get_json()["ok"]
    assert db.get_product(p["id"], env["hid"])["stock_qty"] == 10
    assert not any(s["id"] == r["id"] for s in c.get("/api/walkin/sales").get_json()["sales"])


def test_sales_list_bad_day(env):
    c = _login(env)
    assert c.get("/api/walkin/sales?day=xx").status_code == 400
