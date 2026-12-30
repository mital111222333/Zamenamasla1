"""10 машин и 5 покупок без машины — это «10 машин», а не 15. Деньги и прибыль
при этом считаются со всех 15; средний чек — по машинам."""
from datetime import datetime

import pytest

import database as db

PW = "Zx9-walkin-cnt"
TODAY = datetime.now().strftime("%Y-%m-%d")


@pytest.fixture(scope="module")
def env():
    db.init_db()
    hid = db.create_shop("wc_head", PW, "WC Head")
    hid = hid["id"] if isinstance(hid, dict) else hid
    bid = db.create_branch_shop(hid, "wc_br", PW, "WC Br")["id"]
    db.create_shop_employee(hid, "wc_emp", PW, "Usta")
    emp = db.list_shop_employees(hid)[0]["id"]
    for sid, cars in ((hid, 10), (bid, 2)):
        db.set_shop_warehouse_enabled(sid, True)
        p = db.create_product(sid, "fluid_0", "WC Oil", "l", 50000, 30000, 500)

        def it(q):
            return [{"key": "fluid_0", "name": "Моторное масло", "brand": "WC Oil", "product_id": p["id"],
                     "unit_price": 50000, "qty": q, "total": 50000 * q}]
        for i in range(cars):
            cl = db.get_or_create_client(sid, f"C{i}", f"+99890{sid:03d}{i:04d}")
            car = _car(sid, f"01A{100 + i}BC", cl["id"], "Chevrolet", "Cobalt")
            db.add_oil_change(car["id"], 1000, "engine", "WC Oil", False, 200000, 3, "months", items=it(4),
                              cash_amount=200000, card_amount=0, employee_id=emp if sid == hid else None)
        if sid == hid:
            for _ in range(5):
                db.add_walkin(sid, "sale", it(1), cash_amount=50000, card_amount=0, employee_id=emp)
            db.add_walkin(sid, "day_svc", [{"key": "tire_svc", "name": "Подкачка", "qty": 1, "total": 30000}],
                          cash_amount=30000, card_amount=0)
            db.add_used_oil_sale(sid, 10, 6000)
    return {"h": hid, "b": bid, "emp": emp}


HEAD_REV = 10 * 200000 + 5 * 50000 + 30000 + 60000


def _car(*a):
    r = db.create_or_update_car(*a)
    return r if isinstance(r, dict) and "id" in r else {"id": r["car"]["id"] if isinstance(r, dict) else r}


def check(d, cars=10, rev=HEAD_REV):
    assert (d["count"], d["sales"], d["total"]) == (cars, 5, rev)
    assert d["avg"] == 200000


def test_periods(env):
    st = db.get_revenue_stats(env["h"])
    for k in ("today", "week", "month", "year"):
        check(st[k])
        assert st[k]["sales_total"] == 250000 and st[k]["clients"]["total"] == 10
    check(db.get_revenue_range(env["h"], TODAY, TODAY))
    d = db.get_daily_revenue(env["h"], days=30)[-1]
    assert (d["count"], d["sales"], d["total"]) == (10, 5, HEAD_REV)
    assert db.get_revenue_comparison(env["h"])["week"]["paid_current"] == 10


def test_network(env):
    ov = db.get_network_overview([env["h"], env["b"]])
    check(ov["stats"]["today"], 12, HEAD_REV + 400000)
    assert (ov["daily_revenue"][-1]["count"], ov["daily_revenue"][-1]["sales"]) == (12, 5)
    check(db.get_aggregated_revenue_stats(env["h"])["month"], 12, HEAD_REV + 400000)
    check(db.get_aggregated_revenue_range(env["h"], TODAY, TODAY), 12, HEAD_REV + 400000)
    for per in ("today", "month"):
        rows = {r["id"]: r for r in db.get_network_compare(env["h"], per)["rows"]}
        assert (rows[env["h"]]["count"], rows[env["h"]]["sales"], rows[env["b"]]["count"]) == (10, 5, 2)


def test_profit_counts_everything(env):
    # товары: (50−30) тыс × 45 л; работа: подкачка и отработка целиком
    pb = db.get_profit_breakdown(env["h"], TODAY, TODAY)
    assert pb["goods_profit"] == 45 * 20000 and pb["services"] == 90000 and pb["unpriced"] == 0


def test_stock_left(env):
    assert db.list_products(env["h"])[0]["stock_qty"] == 500 - 45


def test_day_close_cash_and_digest(env):
    t = db.get_day_details(env["h"], TODAY)["totals"]
    assert (t["cars"], t["sales"], t["revenue"], t["cash"]) == (10, 5, HEAD_REV, HEAD_REV)
    c = db.close_day(env["h"], TODAY, HEAD_REV)["closing"]
    assert (c["services"], c["sales"], c["diff"]) == (10, 5, 0)
    k = db.get_employee_cash(env["h"], env["emp"])
    assert (k["cars"], k["sales"], k["balance"]) == (10, 5, 2250000)
    import digest
    txt = digest.render_day_close(db.get_shop(env["h"]), c, "ru")
    assert ("Замен: 10" in txt and "без машины: 5" in txt)


def test_free_visit_is_still_a_car(env):
    cl = db.get_or_create_client(env["b"], "Free", "+998909999999")
    car = _car(env["b"], "01A999ZZ", cl["id"], "Chevrolet", "Cobalt")
    db.add_oil_change(car["id"], 1000, "engine", "", False, None, 3, "months")
    d = db.get_revenue_stats(env["b"])["today"]
    assert d["count"] == 3 and d["total"] == 400000 and d["avg"] == 200000
