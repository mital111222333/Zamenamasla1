"""Одна цена закупки на сеть: главный вписывает её один раз — у филиалов тот
же товар получает её сам (при переносе, при смене цены у главного, при
заведении товара филиалом, при «Скопировать каталог»). Филиалу цена закупки
по-прежнему не отдаётся."""
import pytest

import database as db

PW = "Zx9-net-purchase"


@pytest.fixture(scope="module")
def net():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    head = db.create_shop("np_head", PW, "NP Head")
    hid = head["id"] if isinstance(head, dict) else head
    db.set_shop_warehouse_enabled(hid, True)
    br = db.create_branch_shop(hid, "np_branch", PW, "NP Branch")
    db.set_shop_warehouse_enabled(br["id"], True)
    return {"webapp": webapp, "hid": hid, "bid": br["id"]}


def _client(net, sid):
    webapp = net["webapp"]
    c = webapp.app.test_client()
    shop = db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = shop["id"], shop["role"], shop["username"], False
        s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def _br(net, name):
    return next(p for p in db.list_products(net["bid"]) if p["name"] == name)


def test_branch_own_product_takes_head_price(net):
    # филиал сам завёл товар (без цены закупки), потом главный — с ценой
    b = _client(net, net["bid"])
    b.post("/api/products", json={"category": "fluid_0", "name": "Mitanol 5W30", "sell_price": 60000,
                                  "purchase_price": 1})
    assert _br(net, "Mitanol 5W30")["purchase_price"] is None  # филиал цену не ставит
    h = _client(net, net["hid"])
    h.post("/api/products", json={"category": "fluid_0", "name": "MITANOL 5w30", "sell_price": 60000,
                                  "purchase_price": 45000, "initial_stock": 40})
    assert _br(net, "Mitanol 5W30")["purchase_price"] == 45000


def test_head_price_change_reaches_branch(net):
    hp = next(p for p in db.list_products(net["hid"]) if p["name"] == "MITANOL 5w30")
    h = _client(net, net["hid"])
    r = h.put(f"/api/products/{hp['id']}", json={"purchase_price": "47000"}).get_json()
    assert r["ok"]
    assert _br(net, "Mitanol 5W30")["purchase_price"] == 47000
    # пополнение главного с новой ценой партии — тоже уходит филиалу
    h.post(f"/api/products/{hp['id']}/restock", json={"quantity": 10, "purchase_price": 48000})
    assert _br(net, "Mitanol 5W30")["purchase_price"] == 48000


def test_new_branch_product_takes_head_price(net):
    h = _client(net, net["hid"])
    h.post("/api/products", json={"category": "filter_0", "name": "ECO FILTER SPARK", "sell_price": 35000,
                                  "purchase_price": 22000, "initial_stock": 20})
    b = _client(net, net["bid"])
    b.post("/api/products", json={"category": "filter_0", "name": "Eco Filter Spark", "sell_price": 35000})
    assert _br(net, "Eco Filter Spark")["purchase_price"] == 22000


def test_transfer_keeps_price_and_branch_does_not_see_it(net):
    h = _client(net, net["hid"])
    r = h.post("/api/products", json={"category": "fluid_1", "name": "Liman ATF", "sell_price": 70000,
                                      "purchase_price": 52000, "initial_stock": 30}).get_json()
    pid = r["product"]["id"]
    r = h.post("/api/warehouse/bulk_transfer", json={"from_shop_id": net["hid"], "to_shop_id": net["bid"],
                                                     "lines": [{"product_id": pid, "quantity": 6}]}).get_json()
    assert r["ok"]
    assert _br(net, "Liman ATF")["purchase_price"] == 52000
    w = h.get(f"/api/branches/{net['bid']}/warehouse").get_json()
    assert next(p for p in w["products"] if p["name"] == "Liman ATF")["purchase_price"] == 52000
    # сам филиал цену закупки не получает
    b = _client(net, net["bid"])
    ov = b.get("/api/warehouse/overview").get_json()
    assert all("purchase_price" not in p for p in ov["products"])


def test_copy_catalog_fills_existing_and_startup_fills_gaps(net):
    # старые данные: у филиала товар без цены, у главного цена есть
    with db.get_conn() as conn:
        conn.execute("""INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price, is_active)
                        VALUES (?, 'fluid_0', 'Old Oil', 'l', 0, 50000, 40000, 1)""", (net["hid"],))
        conn.execute("""INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price, is_active)
                        VALUES (?, 'fluid_0', 'Old Oil', 'l', 5, 50000, NULL, 1)""", (net["bid"],))
        conn.commit()
    assert _br(net, "Old Oil")["purchase_price"] is None
    db.init_db()  # при запуске пропуски заполняются
    assert _br(net, "Old Oil")["purchase_price"] == 40000
    # «Скопировать каталог» тоже дозаполняет уже бывшие товары
    with db.get_conn() as conn:
        conn.execute("UPDATE products SET purchase_price=NULL WHERE shop_id=? AND name='Old Oil'", (net["bid"],))
        conn.commit()
    r = db.copy_catalog_to_branch(net["hid"], net["bid"])
    assert r["ok"] and _br(net, "Old Oil")["purchase_price"] == 40000


def test_usd_price_follows(net):
    db.set_network_usd_rate(net["hid"], 12800)
    h = _client(net, net["hid"])
    r = h.post("/api/products", json={"category": "fluid_0", "name": "Usd Oil", "sell_price": 90000,
                                      "purchase_currency": "USD", "purchase_usd": 5}).get_json()
    assert r["ok"]
    b = _client(net, net["bid"])
    b.post("/api/products", json={"category": "fluid_0", "name": "Usd Oil", "sell_price": 90000})
    p = _br(net, "Usd Oil")
    assert p["purchase_price"] == 64000 and p["purchase_currency"] == "USD" and p["purchase_usd_cents"] == 500
