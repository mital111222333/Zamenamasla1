"""Склад: сколько денег в товаре по местам (основной склад / магазин /
филиалы / вся сеть) и остатки товаров поставщика. Всё по цене закупки.
Филиалу и сотруднику суммы не отдаются."""
import pytest

import database as db

PW = "Zx9-stock-values"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    head = db.create_shop("sv_head", PW, "SV Head")
    hid = head["id"]
    db.set_shop_warehouse_enabled(hid, True)
    db.set_shop_store_enabled(hid, True)
    br = db.create_branch_shop(hid, "sv_branch", PW, "SV Filial")
    db.set_shop_warehouse_enabled(br["id"], True)
    # главный: масло 100 л по 30 000 (продажа 45 000), фильтр 20 шт по 10 000
    oil = db.create_product(hid, "oil", "MITANOL 5W-30", "l", 45000, 30000, 100)
    flt = db.create_product(hid, "filter", "ECO FILTER SPARK", "pc", 20000, 10000, 20)
    noprice = db.create_product(hid, "oil", "NO PRICE OIL", "l", 40000, None, 10)
    oil_id = oil["id"] if isinstance(oil, dict) else oil
    flt_id = flt["id"] if isinstance(flt, dict) else flt
    np_id = noprice["id"] if isinstance(noprice, dict) else noprice
    # 30 л масла в магазин → основной 70 л, магазин 30 л
    assert db.move_to_store(hid, [(oil_id, 30)])["ok"]
    # 20 л масла в филиал (цена закупки едет с товаром)
    assert db.transfer_stock(hid, hid, oil_id, br["id"], 20)["ok"]
    sup = db.save_supplier(hid, {"name": "Metall"})
    sid = sup[2]
    other = db.save_supplier(hid, {"name": "Other"})[2]
    assert db.assign_supplier_products(hid, sid, [oil_id, np_id])["ok"]
    return {"webapp": webapp, "hid": hid, "bid": br["id"], "oil": oil_id, "flt": flt_id,
            "sid": sid, "other": other, "np": np_id}


def _client(env, sid, employee=False):
    webapp = env["webapp"]
    c = webapp.app.test_client()
    shop = db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = shop["id"], shop["role"], shop["username"], employee
        s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


@pytest.fixture(autouse=True)
def _limits():
    import security
    import webapp
    security.rate_reset()
    webapp._login_fails.clear()


def test_breakdown_by_location(env):
    d = db.stock_value_breakdown(env["hid"])
    locs = {l["kind"]: l for l in d["locations"]}
    # после переноса в филиал: всего у главного 80 л (магазин 30, основной 50)
    assert locs["main"]["value"] == 50 * 30000 + 20 * 10000
    assert locs["store"]["value"] == 30 * 30000
    assert locs["branch"]["value"] == 20 * 30000
    assert d["total"]["value"] == sum(l["value"] for l in d["locations"])
    assert d["total"]["missing"] == 1          # NO PRICE OIL — не в сумме
    assert d["has_branches"] and d["store_on"]


def test_overview_main_and_shop_split(env):
    s = db.get_warehouse_overview(env["hid"])["summary"]
    assert s["main_value"] + s["shop_value"] == s["stock_value"]
    assert s["shop_value"] == 30 * 30000
    assert s["shop_margin"] == 30 * (45000 - 30000)


def test_supplier_stock_detail_and_totals(env):
    st = db.supplier_stock(env["hid"], env["sid"])
    oil = next(i for i in st["items"] if i["product_id"] == env["oil"])
    assert (oil["main"], oil["store"], oil["branch_qty"], oil["total"]) == (50, 30, 20, 100)
    assert oil["value"] == 100 * 30000
    assert oil["branches"][0]["qty"] == 20
    assert st["totals"]["value"] == 100 * 30000
    assert st["totals"]["missing"] == 1
    assert st["totals"]["items"] == 2
    allt = db.supplier_stock(env["hid"])
    assert allt[env["sid"]]["value"] == 100 * 30000
    assert env["other"] not in allt


def test_api_owner(env):
    c = _client(env, env["hid"])
    d = c.get("/api/warehouse/values").get_json()
    assert d["ok"] and len(d["locations"]) == 3
    d = c.get(f"/api/suppliers/{env['sid']}/stock").get_json()
    assert d["ok"] and d["totals"]["value"] == 3000000
    d = c.get("/api/suppliers").get_json()
    met = next(x for x in d["suppliers"] if x["id"] == env["sid"])
    assert met["stock"]["value"] == 3000000 and d["stock_total"] == 3000000
    oth = next(x for x in d["suppliers"] if x["id"] == env["other"])
    assert oth["stock"]["value"] == 0


def test_no_leaks_to_branch_and_employee(env):
    b = _client(env, env["bid"])
    assert b.get("/api/warehouse/values").status_code in (401, 403)
    assert b.get(f"/api/suppliers/{env['sid']}/stock").status_code in (401, 403, 404)
    ov = b.get("/api/warehouse/overview").get_json()
    for k in ("main_value", "shop_value", "main_margin", "shop_margin", "stock_value"):
        assert k not in ov["summary"]
    e = _client(env, env["hid"], employee=True)
    assert e.get("/api/warehouse/values").status_code in (401, 403)


def test_other_shop_cannot_read_supplier(env):
    other = db.create_shop("sv_other", PW, "Other")
    db.set_shop_warehouse_enabled(other["id"], True)
    c = _client(env, other["id"])
    assert c.get(f"/api/suppliers/{env['sid']}/stock").status_code == 404


def test_panel_flag(env):
    c = _client(env, env["hid"])
    db.set_feature_mode("stock_values", "off")
    html = c.get("/").get_data(as_text=True)
    assert 'id="whValues"' not in html and "const STOCK_VALUES = false" in html
    db.set_shop_beta(env["hid"], True)
    db.set_feature_mode("stock_values", "beta")
    html = c.get("/").get_data(as_text=True)
    assert 'id="whValues"' in html and "const STOCK_VALUES = true" in html
    # филиалу — никогда
    html = _client(env, env["bid"]).get("/").get_data(as_text=True)
    assert "const STOCK_VALUES = false" in html
