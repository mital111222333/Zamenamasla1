"""«Продажа без машины» в долг: остаток записывается на покупателя (имя,
телефон), долг виден во вкладке «Долги» с пометкой «без машины», в
статистике дня — как долг, а наличные — только то, что заплатили сразу."""
from datetime import datetime

import pytest

import database as db

PW = "Zx9-walkin-debt"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    import demo_seed
    webapp.app.config["TESTING"] = True
    db.set_feature_mode("add_steps", "all")
    info = demo_seed.create_demo_shop(username="wd_head", password=PW)
    yield {"webapp": webapp, "sid": info["id"]}
    db.set_feature_mode("add_steps", "beta")


def _client(env):
    webapp = env["webapp"]
    c = webapp.app.test_client()
    shop = db.get_shop(env["sid"])
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = shop["id"], shop["role"], shop["username"], False
        s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def _items(env, total=180000, qty=3.5):
    p = db.list_products(env["sid"])[0]
    return [{"key": p["category"], "name": "x", "brand": p["name"], "product_id": p["id"],
             "unit_price": round(total / qty), "qty": qty, "total": total}]


def test_sale_on_debt_creates_named_debt(env):
    c = _client(env)
    r = c.post("/api/walkin", json={"kind": "sale", "items": _items(env), "cash_amount": 30000, "card_amount": 0,
                                    "debt": {"name": "Akmal aka", "phone": "+998901234567", "days": 14},
                                    "token": "wd-1"}).get_json()
    assert r["ok"]
    debts = [d for d in db.get_active_debts(env["sid"]) if d["oil_change_id"] == r["id"]]
    assert len(debts) == 1
    d = debts[0]
    assert d["owner_name"] == "Akmal aka" and d["owner_phone"] == "+998901234567" and d["walkin"]
    assert d["total_amount"] == 150000 and d["interval_days"] == 14
    rec = db.get_oil_change_for_shop(r["id"], env["sid"])
    assert rec["cash_amount"] == 30000 and (rec["card_amount"] or 0) == 0
    day = db.get_day_details(env["sid"], datetime.now().strftime("%Y-%m-%d"))
    row = next(s for s in day["services"] if s["id"] == r["id"])
    assert row["debt"] == 150000
    # повтор с тем же token — не создаёт второй долг
    c.post("/api/walkin", json={"kind": "sale", "items": _items(env), "cash_amount": 30000, "card_amount": 0,
                                "debt": {"name": "Akmal aka", "days": 14}, "token": "wd-1"})
    assert len([x for x in db.get_active_debts(env["sid"]) if x["oil_change_id"] == r["id"]]) == 1


def test_debt_needs_name_and_positive_rest(env):
    c = _client(env)
    r = c.post("/api/walkin", json={"kind": "sale", "items": _items(env), "cash_amount": 0, "card_amount": 0,
                                    "debt": {"name": "  ", "days": 7}, "token": "wd-2"})
    assert r.status_code == 400
    r = c.post("/api/walkin", json={"kind": "sale", "items": _items(env), "cash_amount": 180000, "card_amount": 0,
                                    "debt": {"name": "Bobur", "days": 7}, "token": "wd-3"})
    assert r.status_code == 400


def test_sale_screen_has_qty_sheet_and_debt_button(env):
    html = _client(env).get("/").get_data(as_text=True)
    assert 'id="wsQtySheet"' in html and "wsDebtHtml" in html and "ws-pay-debt" in html
