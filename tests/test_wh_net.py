"""Новый «Склад» (warehouse_v2): суммы по местам сходятся, перемещения не
оставляют дающую точку без товара, заявки филиалов, заказ с теми же
количествами, права (филиал — без денег и чужих остатков)."""
import json
from datetime import datetime, timedelta

import pytest

import database as db
import features
import wh_hub
import wh_net

PW = "Zx9-wh-net-test"


def _pid(p):
    return p["id"] if isinstance(p, dict) else p


def _sell(sid, pid, qty, price, cost, days_ago=1):
    """Продажа напрямую в базу: нужна только скорость продаж и прибыль."""
    day = (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        cl = conn.execute("INSERT INTO clients (shop_id, full_name, link_token) VALUES (?, 'Т', ?)", (sid, f"wn{sid}-{pid}")).lastrowid
        cid = conn.execute("INSERT INTO cars (shop_id, client_id, plate_number) VALUES (?, ?, ?)",
                           (sid, cl, f"01A{pid:03d}AA")).lastrowid
        conn.execute("INSERT INTO oil_changes (car_id, change_date, items_json) VALUES (?, ?, ?)",
                     (cid, day, json.dumps([{"product_id": pid, "qty": qty, "total": qty * price, "cost_price": cost}])))
        conn.commit()


def _age(pid, days=60):
    with db.get_conn() as conn:
        conn.execute("UPDATE products SET created_at=? WHERE id=?",
                     ((datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S"), pid))
        conn.commit()


_n = [0]


@pytest.fixture
def net():
    db.init_db()
    import security
    import webapp
    webapp.app.config["TESTING"] = True
    security.rate_reset()
    _n[0] += 1
    n = _n[0]
    hid = db.create_shop(f"wn_head{n}", PW, "Голова")["id"]
    db.set_shop_warehouse_enabled(hid, True)
    a = db.create_branch_shop(hid, f"wn_a{n}", PW, "Чиланзар")["id"]
    b = db.create_branch_shop(hid, f"wn_b{n}", PW, "Сергели")["id"]
    for s in (a, b):
        db.set_shop_warehouse_enabled(s, True)
    p = {
        "h_oil": _pid(db.create_product(hid, "fluid_0", "MOBIL 5W-30", "l", 60000, 40000, 100)),
        "a_oil": _pid(db.create_product(a, "fluid_0", "Mobil  5w-30", "l", 60000, None, 2)),
        "b_flt": _pid(db.create_product(b, "filter_0", "SPARK F1", "pc", 25000, 15000, 40)),
        "a_flt": _pid(db.create_product(a, "filter_0", "SPARK F1", "pc", 25000, 15000, 0)),
    }
    for x in p.values():
        _age(x)
    return {"webapp": webapp, "hid": hid, "a": a, "b": b, **p}


def _client(net, sid, employee=None):
    webapp = net["webapp"]
    c = webapp.app.test_client()
    shop = db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"] = shop["id"], shop["role"]
        s["username"], s["is_employee"] = employee or shop["username"], bool(employee)
        row = db.get_active_employee(employee, sid) if employee else shop
        s["pwf"] = webapp._pw_fingerprint(row.get("password_hash"))
    return c


def _q(pid):
    with db.get_conn() as conn:
        return conn.execute("SELECT stock_qty FROM products WHERE id=?", (pid,)).fetchone()[0]


def test_sums_match_everywhere(net):
    hid = net["hid"]
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET store_enabled=1 WHERE id=?", (hid,))
        conn.execute("UPDATE products SET shop_qty=30 WHERE id=?", (net["h_oil"],))
        conn.commit()
    db.create_product(hid, "fluid_0", "MOBIL 5W-30", "l", 60000, 40000, 7)
    db.create_product(hid, "other", "МИНУС", "pc", 100, 50, -5)
    d = wh_net.network(hid)
    brk = db.stock_value_breakdown(hid)
    assert [l["key"] for l in d["locations"]] == ["m", "s", f"b{net['a']}", f"b{net['b']}"]
    for loc, ref in zip(d["locations"], brk["locations"]):
        cells = [r["cells"][loc["key"]] for r in d["goods"] if loc["key"] in r["cells"]]
        assert sum(c["v"] or 0 for c in cells) == loc["value"] == ref["value"]
        assert loc["items"] == ref["items"] == sum(1 for c in cells if c["q"] > 0)
    assert d["total"]["value"] == sum(l["value"] for l in d["locations"])
    by = {l["key"]: l for l in d["locations"]}
    assert (by["m"]["l"], by["s"]["l"]) == (77, 30)
    # филиал без своей цены закупки — по цене главной
    assert by[f"b{net['a']}"]["value"] == 2 * 40000


def test_profit_uses_real_sale_prices(net):
    _sell(net["hid"], net["h_oil"], 4, 55000, 40000)      # продали дешевле сегодняшней цены
    d = wh_net.network(net["hid"])
    c = next(r for r in d["goods"] if r["c"] == "fluid_0")["cells"]["m"]
    assert (c["rev"], c["profit"], c["sold"]) == (220000, 60000, 4)


def test_plan_keeps_donor_reserve_and_uses_branches(net):
    _sell(net["a"], net["a_oil"], 30, 60000, 40000)       # 1 л в день, осталось 2 л
    _sell(net["a"], net["a_flt"], 15, 25000, 15000)       # кончился, на главной такого нет
    _sell(net["hid"], net["h_oil"], 90, 60000, 40000)     # главной самой нужно 90 из 100
    moves = wh_net.network(net["hid"])["moves"]
    got = {(m["from_id"], m["to_id"]): m["lines"] for m in moves}
    assert got[(net["hid"], net["a"])][0]["qty"] == 10     # только лишнее сверх месяца
    assert got[(net["b"], net["a"])][0]["product_id"] == net["b_flt"]
    plan = {r["id"]: r for r in db.get_ship_plan(net["hid"], net["hid"], net["a"], keep_reserve=True)["rows"]}
    assert plan[net["h_oil"]]["suggested"] == 10 and plan[net["h_oil"]]["stock"] == 100


def test_ship_plan_never_empties_sender(net):
    _sell(net["a"], net["a_oil"], 300, 60000, 40000)
    _sell(net["hid"], net["h_oil"], 60, 60000, 40000)
    def plan():
        rows = _client(net, net["hid"]).get(f"/api/warehouse/ship_plan?from={net['hid']}&to={net['a']}").get_json()["rows"]
        return next(x for x in rows if x["id"] == net["h_oil"])["suggested"]
    assert plan() == 40       # у отправителя остаётся запас на месяц


def test_request_send_accept_once(net):
    ca, ch, cb = _client(net, net["a"]), _client(net, net["hid"]), _client(net, net["b"])
    r = ca.post("/api/wh/requests", json={"lines": [{"product_id": net["a_oil"], "qty": 20}], "note": "к пятнице"}).get_json()
    assert r["ok"]
    # поправили — та же заявка, не вторая
    r2 = ca.post("/api/wh/requests", json={"lines": [{"product_id": net["a_oil"], "qty": 25}]}).get_json()
    assert r2["id"] == r["id"]
    assert ca.post("/api/wh/requests", json={"lines": [{"product_id": net["h_oil"], "qty": 5}]}).status_code == 400
    d = ch.get("/api/wh/net").get_json()
    rq = d["requests"][0]
    assert rq["lines"][0]["give"] == 25 and rq["lines"][0]["from_pid"] == net["h_oil"]
    assert ch.get("/api/wh/receipts/pending").get_json()["requests"][0]["n"] == 1
    mv = lambda to: [{"from_shop_id": net["hid"], "to_shop_id": to, "lines": [{"product_id": net["h_oil"], "quantity": 25}]}]
    # чужая точка-получатель, филиал, второй раз — нельзя
    assert ch.post("/api/wh/net/send", json={"moves": mv(net["b"]), "request_id": rq["id"]}).status_code == 400
    assert ca.post("/api/wh/net/send", json={"moves": mv(net["a"])}).status_code == 403
    assert _q(net["h_oil"]) == 100
    assert ch.post("/api/wh/net/send", json={"moves": mv(net["a"]), "request_id": rq["id"]}).get_json()["ok"]
    again = ch.post("/api/wh/net/send", json={"moves": mv(net["a"]), "request_id": rq["id"]})
    assert again.status_code == 400 and again.get_json()["error"] == "request_closed"
    assert (_q(net["h_oil"]), _q(net["a_oil"])) == (75, 27)
    mine = ca.get("/api/wh/net").get_json()["requests"][0]
    assert mine["status"] == "done" and mine["lines"][0]["sent_qty"] == 25
    assert len(ca.get("/api/wh/receipts/pending").get_json()["receipts"]) == 1
    assert not cb.get("/api/wh/net").get_json()["requests"]


def test_request_close_rights(net):
    ca, cb, ch = _client(net, net["a"]), _client(net, net["b"]), _client(net, net["hid"])
    rid = ca.post("/api/wh/requests", json={"lines": [{"product_id": net["a_oil"], "qty": 3}]}).get_json()["id"]
    assert cb.post(f"/api/wh/requests/{rid}/close").status_code == 400
    assert ch.post(f"/api/wh/requests/{rid}/close").get_json()["ok"]
    assert ca.post(f"/api/wh/requests/{rid}/close").status_code == 400
    assert ch.post("/api/wh/requests", json={"lines": []}).status_code == 403


def test_send_is_all_or_nothing(net):
    ch = _client(net, net["hid"])
    good = {"from_shop_id": net["b"], "to_shop_id": net["a"], "lines": [{"product_id": net["b_flt"], "quantity": 5}]}
    bad = lambda q, to: {"from_shop_id": net["hid"], "to_shop_id": to, "lines": [{"product_id": net["h_oil"], "quantity": q}]}
    # 60 + 60 из одного остатка 100: каждая строка по отдельности проходит, вместе — нет
    r = ch.post("/api/wh/net/send", json={"moves": [good, bad(60, net["a"]), bad(60, net["b"])]})
    assert r.status_code == 400 and r.get_json()["problems"][0]["available"] == 100
    assert (_q(net["b_flt"]), _q(net["h_oil"])) == (40, 100)
    for v in ("NaN", "inf", None, "x"):
        assert ch.post("/api/wh/net/send", json={"moves": [bad(v, net["a"])]}).status_code == 400
    assert ch.post("/api/wh/net/send", json={"moves": "x"}).status_code == 400
    assert ch.post("/api/wh/net/send", json={"moves": [good, bad(10, net["a"])]}).get_json()["routes"] == 2
    assert (_q(net["b_flt"]), _q(net["h_oil"]), _q(net["a_flt"])) == (35, 90, 5)


def test_foreign_shop_is_closed(net):
    other = db.create_shop(f"wn_other{_n[0]}", PW, "Чужой")["id"]
    db.set_shop_warehouse_enabled(other, True)
    op = _pid(db.create_product(other, "fluid_0", "MOBIL 5W-30", "l", 1, 1, 50))
    ch = _client(net, net["hid"])
    for a, b, p in ((other, net["a"], op), (net["hid"], other, net["h_oil"])):
        r = ch.post("/api/wh/net/send", json={"moves": [{"from_shop_id": a, "to_shop_id": b, "lines": [{"product_id": p, "quantity": 1}]}]})
        assert r.status_code == 400 and r.get_json()["error"] == "not_your_shop"
    assert ch.get(f"/api/wh/net/history?items={other}:{op}").status_code == 403


def test_branch_sees_only_own_and_no_money(net):
    _sell(net["a"], net["a_oil"], 5, 60000, 40000)
    ca = _client(net, net["a"])
    d = ca.get("/api/wh/net").get_json()
    assert d["role"] == "branch" and len(d["locations"]) == 1
    text = json.dumps(d)
    for word in ('"v"', '"buy"', '"profit"', '"rev"', '"value"', '"margin"', "dead_v", "Сергели"):
        assert word not in text, word
    assert ca.get(f"/api/wh/net/history?items={net['hid']}:{net['h_oil']}").status_code == 403
    h = ca.get(f"/api/wh/net/history?items={net['a']}:{net['a_oil']}").get_json()
    assert h["events"][0]["type"] == "sale" and "value" not in h["events"][0]
    emp = db.create_shop_employee(net["a"], f"wn_emp{_n[0]}", PW, "Юсуф")
    assert emp
    ce = _client(net, net["a"], f"wn_emp{_n[0]}")
    assert ce.get("/api/wh/net").status_code == 403
    assert ce.post("/api/wh/requests", json={"lines": []}).status_code == 403


def test_order_keeps_edited_quantities_per_supplier(net):
    hid = net["hid"]
    s1 = db.save_supplier(hid, {"name": "Поставщик 1"})[2]
    f = _pid(db.create_product(hid, "filter_0", "SPARK F2", "pc", 20000, 9000, 1))
    with db.get_conn() as conn:
        conn.execute("UPDATE products SET supplier_id=? WHERE id=?", (s1, net["h_oil"]))
        conn.commit()
    ch = _client(net, hid)
    r = ch.post("/api/wh/net/order", json={"lines": [{"product_id": net["h_oil"], "qty": 208}, {"product_id": f, "qty": 13}]}).get_json()
    assert r["ok"] and len(r["ids"]) == 2
    got = {}
    for oid in r["ids"]:
        o = db.get_order(hid, oid)
        assert o["status"] == "draft"
        for ln in o["lines"]:
            got[ln["product_id"]] = (ln["qty_ordered"], o["supplier_id"])
    assert got == {net["h_oil"]: (208, s1), f: (13, None)}
    assert _client(net, net["a"]).post("/api/wh/net/order", json={"lines": []}).status_code == 403


def test_screen_by_switch(net):
    before = features.modes()["warehouse_v2"]
    try:
        db.set_feature_mode("warehouse_v2", "off")
        page = _client(net, net["hid"]).get("/").get_data(as_text=True)
        assert 'data-s="hub"' in page and 'id="wnView"' not in page
        db.set_feature_mode("warehouse_v2", "all")
        page = _client(net, net["hid"]).get("/").get_data(as_text=True)
        # новый «Склад» — без вкладок, у владельца и у филиала
        assert 'id="wnView"' in page and 'id="whhSeg"' not in page and "WH_V2 = true" in page
        page = _client(net, net["a"]).get("/").get_data(as_text=True)
        assert 'id="wnView"' in page and 'id="whhSeg"' not in page
    finally:
        db.set_feature_mode("warehouse_v2", before)


def test_low_only_when_sold(net):
    """«Заканчивается» — только то, что покупают: 10 штук без продаж не тревога."""
    hid = net["hid"]
    few = _pid(db.create_product(hid, "filter_0", "FEW", "pc", 100, 50, 1))
    gone = _pid(db.create_product(hid, "filter_0", "GONE", "pc", 100, 50, 0))
    _age(few), _age(gone)
    _sell(hid, net["h_oil"], 600, 60000, 40000)          # 20 л в день, осталось 100 л
    st = {r["n"]: r["cells"]["m"]["st"] for r in wh_net.network(hid)["goods"] if "m" in r["cells"]}
    assert (st["FEW"], st["GONE"], st["MOBIL 5W-30"]) == ("dead", "none", "low")


def test_public_demo_can_try_every_action():
    import demo_routes
    for path in ("/api/wh/net/send", "/api/wh/net/order", "/api/store/move", "/api/products/5/restock",
                 "/api/branches/4/products/5/restock", "/api/wh/writeoff"):
        assert not demo_routes.demo_blocked("POST", path)
    assert demo_routes.demo_blocked("DELETE", "/api/products/5")


def test_branch_delete_removes_requests(net):
    ca = _client(net, net["a"])
    assert ca.post("/api/wh/requests", json={"lines": [{"product_id": net["a_oil"], "qty": 3}]}).get_json()["ok"]
    assert db.delete_branch_with_data(net["a"])
    with db.get_conn() as conn:
        for t in ("stock_requests", "stock_request_lines"):
            assert conn.execute(f"SELECT COUNT(*) FROM {t} WHERE shop_id=?", (net["a"],)).fetchone()[0] == 0


def test_order_and_send_work_without_new_screen(net):
    """Флаг выключен (обычные точки): «Список закупки» → заказ и отправка работают."""
    hid = net["hid"]
    assert not features.enabled("warehouse_v2", db.get_shop(hid))
    ch = _client(net, hid)
    r = ch.post("/api/wh/net/order", json={"lines": [{"product_id": net["h_oil"], "qty": 7}]}).get_json()
    assert r["ok"] and db.get_order(hid, r["ids"][0])["lines"][0]["qty_ordered"] == 7
    r = ch.post("/api/wh/net/send", json={"moves": [{"from_shop_id": hid, "to_shop_id": net["a"],
                                                    "lines": [{"product_id": net["h_oil"], "quantity": 5}]}]}).get_json()
    assert r["ok"] and db.get_product(net["h_oil"], hid)["stock_qty"] == 95


def test_branch_sees_what_was_not_sent(net):
    """Просили два товара, отправили часть одного: филиал видит, чего не хватает."""
    hid, a = net["hid"], net["a"]
    ca, ch = _client(net, a), _client(net, hid)
    assert ca.post("/api/wh/requests", json={"lines": [{"product_id": net["a_oil"], "qty": 30},
                                                      {"product_id": net["a_flt"], "qty": 4}]}).get_json()["ok"]
    rid = wh_net.open_requests(hid)[0]["id"]
    assert ch.post("/api/wh/net/send", json={"request_id": rid, "moves": [
        {"from_shop_id": hid, "to_shop_id": a, "lines": [{"product_id": net["h_oil"], "quantity": 20}]}]}).get_json()["ok"]
    last = ca.get("/api/wh/net").get_json()["requests"][0]
    assert last["status"] == "done"
    assert {ln["product_id"]: (ln["qty"], ln["sent_qty"]) for ln in last["lines"]} == {net["a_oil"]: (30, 20), net["a_flt"]: (4, 0)}


def test_new_warehouse_off_by_default_and_demo_mode(net):
    """Владелец оставил прежний «Склад»: новый вид выключен у всех, и на демо.
    В режиме «Демо» его видят только демо-точки и их филиалы."""
    assert features.modes()["warehouse_v2"] == "off"
    db.set_feature_mode("warehouse_v2", "demo")
    db.set_shop_beta(net["hid"], True)
    on = lambda sid: features.enabled("warehouse_v2", db.get_shop(sid))
    assert not on(net["hid"]) and not on(net["a"])
    assert 'id="wnView"' not in _client(net, net["hid"]).get("/").get_data(as_text=True)
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET is_demo=1 WHERE id=?", (net["hid"],))
        conn.commit()
    assert on(net["hid"]) and on(net["a"])
    assert 'id="wnView"' in _client(net, net["hid"]).get("/").get_data(as_text=True)
    db.set_feature_mode("warehouse_v2", "off")


def test_unsold_goods_are_not_running_low():
    """«Мало» — только у товара, который покупают; без продаж считается отдельно."""
    h = wh_hub._health([{"status": "low", "dead": True}, {"status": "low", "dead": False},
                        {"status": "out", "dead": False}, {"status": "ok", "dead": False}])
    assert (h["ok"], h["low"], h["out"], h["dead"]) == (1, 1, 1, 1)


def test_more_menu_closes_only_by_header(net):
    """Телефон: список под «тремя точками» листается вниз и не закрывается сам."""
    html = _client(net, net["hid"]).get("/").get_data(as_text=True)
    assert "sheet.scrollTop <= 0 && e.target.closest('.more-grab, .more-head')" in html


def test_supply_cards_keep_reserve_and_urgent_first(net):
    """«Нужно привезти»: запас главной на месяц не трогаем, чего нет — отдельной строкой."""
    _sell(net["hid"], net["h_oil"], 60, 60000, 40000)      # главной самой нужно 60 из 100
    _sell(net["a"], net["a_oil"], 300, 60000, 40000)
    d = _client(net, net["hid"]).get("/api/wh/net").get_json()
    s = d["supply"][str(net["a"])]
    ln = next(x for x in s["lines"] if x["product_id"] == net["h_oil"])
    assert ln["qty"] == 40 and ln["have"] == 100 and ln["to_qty"] == 2
    assert d["supply"][str(net["b"])]["lines"] == []
    r = _client(net, net["hid"]).post("/api/wh/net/send", json={"moves": [
        {"from_shop_id": net["hid"], "to_shop_id": net["a"], "lines": [{"product_id": ln["product_id"], "quantity": ln["qty"]}]}]})
    assert r.get_json()["ok"]
    s = _client(net, net["hid"]).get("/api/wh/net").get_json()["supply"][str(net["a"])]
    assert s["lines"] == [] and [x["name"] for x in s["short"]] == ["Mobil  5w-30"]


def test_network_screen_markup(net):
    html = _client(net, net["hid"]).get("/").get_data(as_text=True)
    for x in ('id="mvCards"', 'id="mvWay"', 'id="mvAll"', "shipSwap()"):
        assert x in html
    assert 'id="transferModal"' not in html


def test_add_goods_is_on_top_of_warehouse(net):
    """Добавление товара и Excel — над вкладками склада, одним блоком и без повторов."""
    html = _client(net, net["hid"]).get("/").get_data(as_text=True)
    bar = html.index('id="whAddBar"')
    assert html.index('id="whhSeg"') < bar < html.index('id="whOwnView"')
    assert "/api/products/import_template" in html[bar:bar + 900]
    assert html.count('<button class="wh-tbtn wh-tbtn-primary" onclick="openAddProductModal()"') == 0
