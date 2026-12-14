"""Реферальная программа: бонус считается от реальной оплаты, ручное продление
в админке не подставляет скидку первого месяца, «Выплачено» сохраняет сумму,
которую админ реально перевёл."""
import sqlite3

import pytest

import database as db

PW = "Zx9-mountain-oil"


@pytest.fixture(scope="module")
def app():
    import webapp
    db.init_db()
    webapp.app.config["TESTING"] = True
    return webapp.app


@pytest.fixture(autouse=True)
def _limits():
    import security
    import webapp
    security.rate_reset()
    webapp._login_fails.clear()


def _admin_client(app):
    with sqlite3.connect(db.DB_PATH) as c:
        aid, name = c.execute("SELECT id, username FROM shops WHERE role='admin' LIMIT 1").fetchone()
    db.reset_shop_password(aid, PW)
    cl = app.test_client()
    assert cl.post("/login", data={"username": name, "password": PW}).status_code == 302
    return cl


def _new_pair(tag):
    ref = db.create_shop(f"ref_{tag}", PW, f"Ref {tag}", "+998900000001", "Andijon", "9-19")
    new = db.create_shop(f"new_{tag}", PW, f"New {tag}", "+998900000002", "Andijon", "9-19")
    with sqlite3.connect(db.DB_PATH) as c:
        # новая точка — на пробном периоде (имеет право на скидку первого месяца)
        c.execute("UPDATE shops SET trial=1, self_registered=1 WHERE id=?", (new["id"],))
        c.commit()
    db.create_branch_shop(new["id"], f"new_{tag}_b1", PW, f"New {tag} filial")
    assert db.admin_set_referrer(new["id"], ref["id"]) == ""
    return ref["id"], new["id"]


def _reward(new_id):
    with sqlite3.connect(db.DB_PATH) as c:
        c.row_factory = sqlite3.Row
        r = c.execute("SELECT * FROM referral_rewards WHERE referred_id=?", (new_id,)).fetchone()
        return dict(r) if r else None


def test_self_pay_quote_keeps_first_month_discount(app):
    _, new_id = _new_pair("q")
    q = db.sub_quote(new_id)
    m1 = next(o for o in q["options"] if o["months"] == 1)
    assert q["monthly"] == 298000
    assert m1["first"] and m1["amount"] == 209000          # −30% новой точке на сайте
    q2 = db.sub_quote(new_id, first_offer=False)
    assert next(o for o in q2["options"] if o["months"] == 1)["amount"] == 298000


def test_admin_extend_uses_full_price_and_half_bonus(app):
    _, new_id = _new_pair("ext")
    cl = _admin_client(app)
    r = cl.post(f"/api/admin/shops/{new_id}/sub", json={"action": "extend", "months": 1}).get_json()
    assert r["ok"]
    rw = _reward(new_id)
    assert rw["base_amount"] == 298000 and rw["reward_amount"] == 149000 and rw["status"] == "pending"


def test_edit_card_payment_amount_recalculates_bonus(app):
    _, new_id = _new_pair("card")
    # оплата по чеку на карту со скидкой первого месяца (как на сайте)
    with sqlite3.connect(db.DB_PATH) as c:
        pid = c.execute("INSERT INTO sub_payments (shop_id, kind, months, discount, amount, branch_count, method, "
                        "status, decided_at) VALUES (?, 'extend', 1, 30, 209000, 1, 'card', 'confirmed', "
                        "datetime('now','localtime'))", (new_id,)).lastrowid
        c.commit()
    db.referral_sync(new_id)
    assert _reward(new_id)["reward_amount"] == 104500
    cl = _admin_client(app)
    r = cl.post(f"/api/admin/sub/payments/{pid}/amount", json={"amount": "298 000"}).get_json()
    assert r["ok"]
    assert _reward(new_id)["reward_amount"] == 149000
    # в админке видно, откуда сумма: срок и скидка
    d = cl.get("/api/admin/referrals").get_json()
    item = next(x for x in d["pending"] if x["referred_id"] == new_id)
    assert item["pay_months"] == 1 and item["pay_discount"] == 30 and item["pay_kind"] == "extend"


def test_mark_paid_with_real_amount(app):
    ref_id, new_id = _new_pair("paid")
    cl = _admin_client(app)
    cl.post(f"/api/admin/shops/{new_id}/sub", json={"action": "extend", "months": 1})
    rw = _reward(new_id)
    r = cl.post(f"/api/admin/referrals/{rw['id']}/paid", json={"amount": "150 000"}).get_json()
    assert r["ok"]
    rw = _reward(new_id)
    assert rw["status"] == "paid" and rw["reward_amount"] == 150000 and rw["paid_at"]
    mine = db.my_referrals(ref_id)
    assert mine["paid_out"] == 150000 and mine["pending"] == 0
    # выплаченный бонус больше не меняется и повторно не отмечается
    assert cl.post(f"/api/admin/referrals/{rw['id']}/paid", json={}).status_code == 409
    db.referral_sync(new_id)
    assert _reward(new_id)["reward_amount"] == 150000


def test_mark_paid_default_amount(app):
    _, new_id = _new_pair("def")
    cl = _admin_client(app)
    cl.post(f"/api/admin/shops/{new_id}/sub", json={"action": "extend", "months": 1})
    rw = _reward(new_id)
    assert cl.post(f"/api/admin/referrals/{rw['id']}/paid", json={"amount": None}).get_json()["ok"]
    assert _reward(new_id)["reward_amount"] == 149000
