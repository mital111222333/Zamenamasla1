"""Расчёты с фирмой: долг и склад — разные цифры, возврат меняет оба, график
настраивается, долг в долларах не зависит от курса."""
import itertools
from datetime import datetime, timedelta

import pytest

import database as db
import supplier_ledger as sl

PW = "Zx9-supplier-v2"
RATE = 12500
_n = itertools.count()
day = lambda n: (datetime.now().date() + timedelta(days=n)).isoformat()


@pytest.fixture()
def s():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    k = next(_n)
    sid = db.create_shop(f"sv_head{k}", PW, "SV Head")
    sid = sid["id"] if isinstance(sid, dict) else sid
    db.set_shop_warehouse_enabled(sid, True)
    with db.get_conn() as c:
        c.execute("UPDATE shops SET usd_rate=? WHERE id=?", (RATE, sid))
        c.commit()
    db.set_feature_mode("supplier_v2", "all")
    yield {"w": webapp, "id": sid, "c": client(webapp, sid)}
    db.set_feature_mode("supplier_v2", "all")


def client(webapp, sid, emp=False):
    c, shop = webapp.app.test_client(), db.get_shop(sid)
    with c.session_transaction() as x:
        x["shop_id"], x["role"], x["username"], x["is_employee"] = shop["id"], shop["role"], shop["username"], emp
        x["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def product(s, name="Oil 5W-30", qty=400, usd=25):
    with db.get_conn() as c:
        pid = c.execute("""INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price,
                           purchase_currency, purchase_usd_cents, is_active) VALUES (?, 'fluid_0', ?, 'l', ?, 400000, ?, 'USD', ?, 1)""",
                        (s["id"], name, qty, usd * RATE, usd * 100)).lastrowid
        c.commit()
    return pid


def firm(s, cur="USD", name="Firma"):
    r = s["c"].post("/api/suppliers", json={"name": name, "debt_currency": cur}).get_json()
    assert r["ok"], r
    return r["id"]


def debt(s, f):
    return s["c"].get(f"/api/suppliers/{f}/card").get_json()["debt"]


def pay(s, f, usd, kind="payment"):
    r = s["c"].post(f"/api/suppliers/{f}/payments", json={"kind": kind, "currency": "USD", "amount_usd": usd, "rate": RATE}).get_json()
    assert r["ok"], r
    return r["id"]


def stock(pid, s):
    return db.get_product(pid, s["id"])["stock_qty"]


def set_rate(s, r):
    with db.get_conn() as c:
        c.execute("UPDATE shops SET usd_rate=? WHERE id=?", (r, s["id"]))
        c.commit()


def test_owner_example(s):
    """$10 000 взяли, продали на $5 000, два платежа по $2 000 → должны 6 000, на складе 5 000."""
    c, f, pid = s["c"], firm(s), product(s)      # 400 л × $25 = $10 000
    r = c.post(f"/api/suppliers/{f}/products", json={"product_ids": [pid]}).get_json()
    assert r["opening"] == {"n": 1, "amount": 10000, "cur": "USD", "missing": 0}
    assert debt(s, f)["cur_balance"] == 0          # сам по себе долг не появляется
    pay(s, f, 10000, "charge")
    plan = [{"due": day(30 * i + 1), "amount": 2000} for i in range(5)]
    assert c.post(f"/api/suppliers/{f}/plan", json={"rows": plan}).get_json()["ok"]
    pay(s, f, 2000), pay(s, f, 2000)
    db.add_walkin(s["id"], "sale", [{"key": "fluid_0", "name": "o", "brand": "o", "product_id": pid, "unit_price": 400000,
                                     "qty": 200, "total": 80000000}], cash_amount=80000000, card_amount=0)
    d = debt(s, f)
    assert d["cur_balance"] == 6000 and d["cur_paid"] == 4000 and stock(pid, s) == 200
    assert [x["state"] for x in d["plan"]["rows"]] == ["paid", "paid", "wait", "wait", "wait"]
    assert d["next_due"]["cur_amount"] == 2000 and d["next_due"]["date"] == day(61)
    # возврат 10 л × $25 = $250: и склад, и долг, и конец графика
    ret = c.post(f"/api/suppliers/{f}/returns", json={"lines": [{"product_id": pid, "qty": 10, "price": 25}], "token": "a"}).get_json()
    assert ret["ok"] and ret["total"] == 250
    d = debt(s, f)
    assert d["cur_balance"] == 5750 and d["cur_returned"] == 250 and stock(pid, s) == 190
    assert [x["rest"] for x in d["plan"]["rows"]] == [0, 0, 2000, 2000, 1750] and d["plan"]["unplanned"] == 0
    # повтор той же отправки ничего не списывает второй раз
    assert c.post(f"/api/suppliers/{f}/returns", json={"lines": [{"product_id": pid, "qty": 10, "price": 25}], "token": "a"}).get_json()["duplicate"]
    assert stock(pid, s) == 190
    # отмена возвращает всё как было, вторая отмена невозможна
    assert c.post(f"/api/suppliers/{f}/returns/{ret['id']}/cancel", json={"reason": "x"}).get_json()["ok"]
    assert c.post(f"/api/suppliers/{f}/returns/{ret['id']}/cancel", json={}).status_code == 404
    assert debt(s, f)["cur_balance"] == 6000 and stock(pid, s) == 200


def test_dollar_debt_ignores_rate(s):
    f, u = firm(s), firm(s, "UZS", "Sum firma")
    pay(s, f, 1000, "charge"), pay(s, u, 1000, "charge")
    set_rate(s, 15000)
    d, du = debt(s, f), debt(s, u)
    assert d["cur_balance"] == 1000 and d["balance"] == 15000000
    assert du["cur"] == "UZS" and du["cur_balance"] == du["balance"] == 1000 * RATE
    # оплата сумами гасит доллары по курсу дня
    s["c"].post(f"/api/suppliers/{f}/payments", json={"kind": "payment", "amount": 3000000, "rate": 15000})
    assert debt(s, f)["cur_balance"] == 800


def test_uneven_plan_overdue_and_edit(s):
    c, f = s["c"], firm(s)
    pay(s, f, 6000, "charge")
    rows = [{"due": day(-3), "amount": 1000}, {"due": day(5), "amount": 2000}, {"due": day(40), "amount": 3000}]
    assert c.post(f"/api/suppliers/{f}/plan", json={"rows": rows}).get_json()["ok"]
    d = debt(s, f)
    assert d["cur_overdue"] == 1000 and d["oldest_overdue"] == day(-3) and d["next_due"]["cur_amount"] == 2000
    pay(s, f, 1500)
    d = debt(s, f)
    assert d["cur_overdue"] == 0 and d["next_due"]["cur_amount"] == 1500
    # новая поставка в график сама не попадает
    pay(s, f, 700, "charge")
    assert debt(s, f)["plan"]["unplanned"] == 700
    # правка: уже оплаченное остаётся отметками, остаток — новыми строками
    assert c.post(f"/api/suppliers/{f}/plan", json={"rows": [{"due": day(10), "amount": 5200}]}).get_json()["ok"]
    p = debt(s, f)["plan"]
    assert [(x["state"], x["amount"]) for x in p["rows"]] == [("paid", 1000), ("paid", 500), ("wait", 5200)] and p["unplanned"] == 0
    for bad in ([{"due": "x", "amount": 1}], [{"due": day(1), "amount": 0}], [{"due": day(1), "amount": "nan"}], "no"):
        assert c.post(f"/api/suppliers/{f}/plan", json={"rows": bad}).status_code == 400
    assert c.post(f"/api/suppliers/{f}/plan", json={"rows": []}).get_json()["ok"] and debt(s, f)["plan"] is None


def test_return_above_debt(s):
    c, f, pid = s["c"], firm(s), product(s, qty=100, usd=10)
    c.post(f"/api/suppliers/{f}/products", json={"product_ids": [pid]})
    pay(s, f, 100, "charge")
    line = lambda q: {"lines": [{"product_id": pid, "qty": q, "price": 10}]}
    r = c.post(f"/api/suppliers/{f}/returns", json={**line(15), "excess": "cash"}).get_json()     # $150 при долге $100
    assert r["refund"] == 50 and debt(s, f)["cur_balance"] == 0
    c.post(f"/api/suppliers/{f}/returns", json={**line(5), "excess": "credit"})
    assert debt(s, f)["cur_balance"] == -50                                                    # фирма должна нам
    pay(s, f, 50, "refund")
    assert debt(s, f)["cur_balance"] == 0 and stock(pid, s) == 80


def test_return_limits_and_access(s):
    c, f, pid = s["c"], firm(s), product(s, qty=5, usd=10)
    other = product(s, "Chujoy", 5)
    c.post(f"/api/suppliers/{f}/products", json={"product_ids": [pid]})
    url = f"/api/suppliers/{f}/returns"
    r = c.post(url, json={"lines": [{"product_id": pid, "qty": 6, "price": 10}]})
    assert r.status_code == 400 and r.get_json()["error"] == "not_enough"
    for bad in ([], [{"product_id": other, "qty": 1, "price": 1}], [{"product_id": pid, "qty": -1, "price": 1}],
                [{"product_id": pid, "qty": 1, "price": -1}], [{"product_id": pid, "qty": "nan", "price": 1}], None):
        assert c.post(url, json={"lines": bad}).status_code == 400
    assert stock(pid, s) == 5 and stock(other, s) == 5
    stranger = db.create_shop(f"sv_str{next(_n)}", PW, "X")
    stranger = stranger["id"] if isinstance(stranger, dict) else stranger
    db.set_shop_warehouse_enabled(stranger, True)
    x = client(s["w"], stranger)
    assert x.get(f"/api/suppliers/{f}/returnable").status_code == 404
    assert x.post(url, json={"lines": [{"product_id": pid, "qty": 1, "price": 1}]}).status_code == 404
    br = db.create_branch_shop(s["id"], f"sv_br{next(_n)}", PW, "Br")["id"]
    assert client(s["w"], br).get(f"/api/suppliers/{f}/returnable").status_code in (403, 404)
    db.set_feature_mode("supplier_v2", "off")
    assert c.post(url, json={"lines": [{"product_id": pid, "qty": 1, "price": 1}]}).status_code == 404
    assert "svRetModal" not in c.get("/").get_data(as_text=True).split("<script")[0]


def test_return_takes_main_stock_then_store(s):
    c, f, pid = s["c"], firm(s), product(s, qty=10, usd=10)
    c.post(f"/api/suppliers/{f}/products", json={"product_ids": [pid]})
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET store_enabled=1 WHERE id=?", (s["id"],))
        conn.execute("UPDATE products SET shop_qty=4 WHERE id=?", (pid,))
        conn.commit()
    r = c.post(f"/api/suppliers/{f}/returns", json={"lines": [{"product_id": pid, "qty": 8, "price": 10}]}).get_json()
    p = db.get_product(pid, s["id"])
    assert p["stock_qty"] == 2 and p["shop_qty"] == 2
    c.post(f"/api/suppliers/{f}/returns/{r['id']}/cancel", json={})
    p = db.get_product(pid, s["id"])
    assert p["stock_qty"] == 10 and p["shop_qty"] == 4


def test_statement_history_and_reminders(s):
    import io
    from openpyxl import load_workbook
    c, f, pid = s["c"], firm(s), product(s)
    c.post(f"/api/suppliers/{f}/products", json={"product_ids": [pid]})
    pay(s, f, 1000, "charge")
    c.post(f"/api/suppliers/{f}/returns", json={"lines": [{"product_id": pid, "qty": 4, "price": 25}]})
    ws = load_workbook(io.BytesIO(c.get(f"/api/suppliers/{f}/statement.xlsx").data)).active
    vals = [[x.value for x in r] for r in ws.iter_rows()]
    assert any(r[1] == "Возврат фирме" and r[3] == 100 and r[6] == 900 for r in vals), vals
    assert any(m["reason"] == "Firma" and m["delta"] == -4 for m in c.get("/api/warehouse/movements").get_json() if m["type"] == "adjust")
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET notify_telegram_id='77' WHERE id=?", (s["id"],))
        conn.commit()
    c.post(f"/api/suppliers/{f}/plan", json={"rows": [{"due": day(1), "amount": 400}, {"due": day(31), "amount": 500}]})
    mine = [x for x in sl.upcoming() if x["id"] == f]
    assert mine and mine[0]["debt"]["next_due"]["cur_amount"] == 400
    sl.mark_upcoming(f, day(1))
    assert not [x for x in sl.upcoming() if x["id"] == f]
    assert sl.money(6000, "USD") == "$6 000" and sl.money(12.5, "USD") == "$12.50"


def test_currency_switch_and_rate_required(s):
    c, f = s["c"], firm(s, "UZS")
    pay(s, f, 1000, "charge")
    c.post(f"/api/suppliers/{f}/plan", json={"rows": [{"due": day(5), "amount": 12500000}]})
    assert c.put(f"/api/suppliers/{f}", json={"name": "Firma", "debt_currency": "USD"}).get_json()["ok"]
    d = debt(s, f)
    assert d["cur"] == "USD" and d["cur_balance"] == 1000 and d["plan"]["rows"][0]["rest"] == 1000
    set_rate(s, None)
    assert c.post("/api/suppliers", json={"name": "N", "debt_currency": "USD"}).get_json()["error"] == "no_rate"
    assert debt(s, f)["cur_balance"] == 1000      # курс убрали — долг не пропал


def test_history_never_disappears(s):
    """Просьба владельца: покупки, оплаты, возвраты и графики остаются навсегда."""
    import full_export
    c, f, pid = s["c"], firm(s), product(s)
    c.post(f"/api/suppliers/{f}/products", json={"product_ids": [pid]})
    pay(s, f, 1000, "charge"), pay(s, f, 300)
    gone = pay(s, f, 50)
    c.post(f"/api/suppliers/{f}/payments/{gone}/cancel", json={"reason": "xato"})
    c.post(f"/api/suppliers/{f}/returns", json={"lines": [{"product_id": pid, "qty": 4, "price": 25}]})
    c.post(f"/api/suppliers/{f}/plan", json={"rows": [{"due": day(9), "amount": 600}]})
    c.post(f"/api/suppliers/{f}/plan", json={"rows": []})
    hist = lambda: [(e["type"], e["amount"], e["status"]) for e in c.get(f"/api/suppliers/{f}/card").get_json()["entries"]]
    before = hist()
    assert len(before) == 4 and sum(1 for e in before if e[2] == "cancelled") == 1
    db.set_feature_mode("supplier_v2", "off")          # выключили функцию — история видна
    assert hist() == before
    db.set_feature_mode("supplier_v2", "all")
    db.delete_product(pid, s["id"])                    # удалили товар
    c.delete(f"/api/suppliers/{f}")                    # фирма в архиве
    db.init_db()                                       # перезапуск сайта
    assert hist() == before
    assert c.post(f"/api/suppliers/{f}/restore").get_json()["ok"] and hist() == before
    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM supplier_plan WHERE supplier_id=? AND archived_at IS NOT NULL", (f,)).fetchone()[0] == 1
    names = full_export.SHOP_TABLES
    assert {"supplier_payments", "supplier_returns", "supplier_plan", "supplier_orders"} <= set(names)
