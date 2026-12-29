"""Цена продажи — одна на сеть: главный меняет, филиалы получают сразу; «своя
цена» филиала не перезаписывается; старые отличия — по решению владельца;
филиал меняет цену только с разрешения; историю можно вернуть."""
import itertools

import pytest

import database as db
import prices

PW = "Zx9-sell-price"
_n = itertools.count()


@pytest.fixture()
def net():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    k = next(_n)
    hid = db.create_shop(f"sp_head{k}", PW, "SP Head")
    hid = hid["id"] if isinstance(hid, dict) else hid
    db.set_shop_warehouse_enabled(hid, True)
    br = [db.create_branch_shop(hid, f"sp_br{k}_{i}", PW, f"SP Br{i}")["id"] for i in (1, 2)]
    for b in br:
        db.set_shop_warehouse_enabled(b, True)
    return {"w": webapp, "h": hid, "b1": br[0], "b2": br[1]}


def cl(net, sid):
    c = net["w"].app.test_client()
    shop = db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = shop["id"], shop["role"], shop["username"], False
        s["pwf"] = net["w"]._pw_fingerprint(shop.get("password_hash"))
    return c


def seed(net, name="Oil A", head=50000, b1=50000, b2=50000):
    """Товары напрямую в базу — как у точек, что работали до этой правки."""
    out = {}
    with db.get_conn() as c:
        for k, pr in (("h", head), ("b1", b1), ("b2", b2)):
            nm = name if k != "b1" else name.upper().replace(" ", "  ")
            out[k] = c.execute("""INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price,
                                  is_active) VALUES (?, 'fluid_0', ?, 'l', 100, ?, 30000, 1)""", (net[k], nm, pr)).lastrowid
        c.commit()
    return out


def price(net, ids, k):
    return db.get_product(ids[k], net[k])["sell_price"]


def test_head_change_reaches_all_branches(net):
    ids = seed(net)
    r = cl(net, net["h"]).put(f"/api/products/{ids['h']}", json={"sell_price": "55000"}).get_json()
    assert r["ok"] and r["conflicts"] == []
    assert [price(net, ids, k) for k in ("h", "b1", "b2")] == [55000] * 3


def test_old_difference_follows_head_unless_named_own(net):
    """Жалоба клиента 29.12.2026: главный меняет цену, а в филиале старая."""
    ids = seed(net, b2=45000)
    h = cl(net, net["h"])
    # пока главная цену не меняла — отличие видно на экране «Цены»
    assert [c["product_id"] for c in h.get("/api/prices").get_json()["conflicts"]] == [ids["b2"]]
    r = h.post("/api/prices", json={"items": [{"product_id": ids["h"], "sell_price": 60000}]}).get_json()
    assert r["branch_rows"] == 2 and r["conflicts"] == [] and r["kept"] == 0
    assert [price(net, ids, k) for k in ("h", "b1", "b2")] == [60000] * 3
    # вернуть как было — у филиала снова его прежняя цена
    h.post("/api/prices/undo", json={"batch": r["batch"]})
    assert price(net, ids, "b2") == 45000
    # владелец сказал «оставить свою» — главная её не перезаписывает и сообщает об этом
    h.post("/api/prices/resolve", json={"product_ids": [ids["b2"]], "mode": "own"})
    r = h.post("/api/prices", json={"items": [{"product_id": ids["h"], "sell_price": 65000}]}).get_json()
    assert r["kept"] == 1 and price(net, ids, "b2") == 45000 and price(net, ids, "b1") == 65000
    # «как у главной» — снова идёт за главной
    h.post("/api/prices/resolve", json={"product_ids": [ids["b2"]], "mode": "head"})
    h.post("/api/prices", json={"items": [{"product_id": ids["h"], "sell_price": 70000}]})
    assert price(net, ids, "b2") == 70000


def test_edit_window_updates_stale_branch(net):
    ids = seed(net, b1=48000, b2=45000)
    r = cl(net, net["h"]).put(f"/api/products/{ids['h']}", json={"sell_price": 61000}).get_json()
    assert r["ok"] and r["conflicts"] == [] and [price(net, ids, k) for k in ("b1", "b2")] == [61000] * 2


def test_rename_in_head_keeps_branches_linked(net):
    ids = seed(net)
    h = cl(net, net["h"])
    assert h.put(f"/api/products/{ids['h']}", json={"name": "Oil A New", "sell_price": 52000}).get_json()["ok"]
    assert db.get_product(ids["b1"], net["b1"])["name"] == db.get_product(ids["b2"], net["b2"])["name"] == "Oil A New"
    assert [price(net, ids, k) for k in ("h", "b1", "b2")] == [52000] * 3
    # в филиале уже есть товар с новым названием — дубль не создаём
    two, other = seed(net, "Oil B"), seed(net, "Oil C")
    db.delete_product(other["h"], net["h"])
    h.put(f"/api/products/{two['h']}", json={"name": "Oil C"})
    assert db.get_product(two["b2"], net["b2"])["name"] == "Oil B"


def test_similar_spelling_is_same_product(net):
    ids = seed(net, "MITANOL 5W-30 SL")
    with db.get_conn() as c:
        c.execute("UPDATE products SET name='Mitanol 5w30 sl' WHERE id=?", (ids["b1"],))
        c.execute("UPDATE products SET name='МITANОL 5W-30 SL' WHERE id=?", (ids["b2"],))   # кириллические М и О
        c.commit()
    h = cl(net, net["h"])
    h.post("/api/prices", json={"items": [{"product_id": ids["h"], "sell_price": 77000}]})
    assert [price(net, ids, k) for k in ("b1", "b2")] == [77000] * 2


def test_different_products_are_not_mixed(net):
    a, b = seed(net, "Oil 3.5 L"), seed(net, "Oil 4 SN")
    with db.get_conn() as c:
        c.execute("UPDATE products SET name='Oil 35 L' WHERE id=?", (a["b1"],))
        c.execute("UPDATE products SET name='Oil 4 SN+' WHERE id=?", (b["b1"],))
        c.commit()
    cl(net, net["h"]).post("/api/prices", json={"items": [{"product_id": a["h"], "sell_price": 1},
                                                          {"product_id": b["h"], "sell_price": 2}]})
    assert price(net, a, "b1") == 50000 and price(net, b, "b1") == 50000


def test_saving_same_price_asks_about_stale_branch(net):
    ids = seed(net, head=55000)
    r = cl(net, net["h"]).put(f"/api/products/{ids['h']}", json={"sell_price": 55000}).get_json()
    assert len(r["conflicts"]) == 2


def test_branch_locked_until_allowed(net):
    ids = seed(net)
    b, h = cl(net, net["b1"]), cl(net, net["h"])
    assert b.put(f"/api/products/{ids['b1']}", json={"sell_price": 1000}).status_code == 403
    assert b.post("/api/prices", json={"items": [{"product_id": ids["b1"], "sell_price": 1000}]}).status_code == 403
    assert price(net, ids, "b1") == 50000
    # остальное филиал по-прежнему меняет
    assert b.put(f"/api/products/{ids['b1']}", json={"stock_qty": 90, "sell_price": 50000}).get_json()["ok"]
    # сам себе разрешить не может
    assert b.post(f"/api/prices/branch/{net['b1']}", json={"on": True}).status_code == 403
    assert h.post(f"/api/prices/branch/{net['b1']}", json={"on": True}).get_json()["ok"]
    assert b.post("/api/prices", json={"items": [{"product_id": ids["b1"], "sell_price": 52000}]}).get_json()["ok"]
    assert price(net, ids, "b1") == 52000 and price(net, ids, "h") == 50000 and price(net, ids, "b2") == 50000
    h.post("/api/prices", json={"items": [{"product_id": ids["h"], "sell_price": 58000}]})
    assert price(net, ids, "b1") == 52000 and price(net, ids, "b2") == 58000


def test_branch_cannot_reach_other_products_or_see_cost(net):
    ids = seed(net)
    prices.set_branch_permission(net["h"], net["b1"], True)
    b = cl(net, net["b1"])
    b.post("/api/prices", json={"items": [{"product_id": ids["b2"], "sell_price": 1}, {"product_id": ids["h"], "sell_price": 1}]})
    assert price(net, ids, "b2") == 50000 and price(net, ids, "h") == 50000
    raw = b.get("/api/prices").get_data(as_text=True)
    assert "30000" not in raw and "buy" not in raw and "SP Br2" not in raw


def test_foreign_shop_is_isolated(net):
    ids = seed(net)
    other = db.create_shop(f"sp_alien{next(_n)}", PW, "Alien")
    other = other["id"] if isinstance(other, dict) else other
    db.set_shop_warehouse_enabled(other, True)
    a = cl(net, other)
    a.post("/api/prices", json={"items": [{"product_id": ids["h"], "sell_price": 1}]})
    a.post("/api/prices/resolve", json={"product_ids": [ids["b1"]], "mode": "own"})
    assert a.post(f"/api/prices/branch/{net['b1']}", json={"on": True}).status_code == 403
    assert price(net, ids, "h") == 50000 and not db.get_product(ids["b1"], net["b1"])["sell_own"]
    h = cl(net, net["h"])
    batch = h.post("/api/prices", json={"items": [{"product_id": ids["h"], "sell_price": 51000}]}).get_json()["batch"]
    assert a.post("/api/prices/undo", json={"batch": batch}).status_code == 404


def test_undo_returns_everything_but_later_changes(net):
    ids, two = seed(net), seed(net, "Oil B")
    h = cl(net, net["h"])
    b1 = h.post("/api/prices", json={"items": [{"product_id": ids["h"], "sell_price": 55000},
                                               {"product_id": two["h"], "sell_price": 56000}]}).get_json()["batch"]
    h.post("/api/prices", json={"items": [{"product_id": two["b2"], "sell_price": 40000}]})
    r = h.post("/api/prices/undo", json={"batch": b1}).get_json()
    assert r["ok"] and r["n"] == 5 and r["skipped"] == 1
    assert [price(net, ids, k) for k in ("h", "b1", "b2")] == [50000] * 3
    assert price(net, two, "h") == 50000 and price(net, two, "b2") == 40000
    assert h.post("/api/prices/undo", json={"batch": b1}).status_code == 404
    hist = h.get("/api/prices").get_json()["history"]
    assert [x["undone"] for x in hist] == [False, True]


def test_new_branch_product_and_transfer_take_head_price(net):
    ids = seed(net)
    h, b = cl(net, net["h"]), cl(net, net["b1"])
    pid = h.post("/api/products", json={"category": "fluid_0", "name": "Oil N", "sell_price": 70000, "purchase_price": 50000,
                                        "initial_stock": 40}).get_json()["product"]["id"]
    r = b.post("/api/products", json={"category": "fluid_0", "name": "oil n", "sell_price": 10}).get_json()
    assert db.get_product(r["product"]["id"], net["b1"])["sell_price"] == 70000
    # филиал со своей ценой отправляет товар туда, где его нет, — там цена главной
    h.post("/api/prices", json={"items": [{"product_id": r["product"]["id"], "sell_price": 61000}]})
    db.restock_product(r["product"]["id"], net["b1"], 10)
    assert db.transfer_stock(net["h"], net["b1"], r["product"]["id"], net["b2"], 3)["ok"]
    assert next(p for p in db.list_products(net["b2"]) if p["name"].lower() == "oil n")["sell_price"] == 70000
    assert db.get_product(pid, net["h"])["sell_price"] == 70000 and ids


def test_excel_and_usd_rate_go_through_network(net):
    ids = seed(net)
    rows = [{"category": "fluid_0", "name": "Oil A", "unit": "l", "sell_price": 53000, "quantity": 0, "errors": []}]
    db.apply_import(net["h"], rows, allow_purchase=True)
    assert [price(net, ids, k) for k in ("h", "b1", "b2")] == [53000] * 3
    db.apply_import(net["b1"], [dict(rows[0], sell_price=1)], allow_purchase=False)
    assert price(net, ids, "b1") == 53000
    db.apply_price_suggestions(net["h"], [{"product_id": ids["h"], "sell_price": 57000}])
    assert [price(net, ids, k) for k in ("h", "b1", "b2")] == [57000] * 3


def test_bad_values_change_nothing(net):
    ids = seed(net)
    h = cl(net, net["h"])
    for bad in (-1, "abc", "nan", 1e15, None):
        assert h.post("/api/prices", json={"items": [{"product_id": ids["h"], "sell_price": bad}]}).status_code == 400
    assert price(net, ids, "h") == 50000


def test_past_sales_keep_their_price(net):
    ids = seed(net)
    oc = db.add_walkin(net["b1"], "sale", [{"key": "fluid_0", "name": "Oil A", "brand": "Oil A", "product_id": ids["b1"],
                                            "unit_price": 50000, "qty": 2, "total": 100000}], cash_amount=100000, card_amount=0)
    cl(net, net["h"]).post("/api/prices", json={"items": [{"product_id": ids["h"], "sell_price": 90000}]})
    with db.get_conn() as c:
        r = c.execute("SELECT cost, items_json FROM oil_changes WHERE id=?", (oc,)).fetchone()
    assert r["cost"] == 100000 and "90000" not in r["items_json"]


def test_page_shows_prices_only_to_allowed(net):
    seed(net)
    assert 'data-s="prices"' in cl(net, net["h"]).get("/").get_data(as_text=True)
    assert 'data-s="prices"' not in cl(net, net["b1"]).get("/").get_data(as_text=True)
    prices.set_branch_permission(net["h"], net["b1"], True)
    assert 'data-s="prices"' in cl(net, net["b1"]).get("/").get_data(as_text=True)
