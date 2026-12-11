"""Склад: приёмка перемещений («Принял»), ревизия, списание, журнал (кто
сделал), обзор сети — и права: деньги только владельцу главной точки."""
import sqlite3

import pytest

import database as db
import wh_hub

PW = "Zx9-wh-hub-test"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    head = db.create_shop("whh_head", PW, "WH Head")
    hid = head["id"]
    db.set_shop_warehouse_enabled(hid, True)
    br = db.create_branch_shop(hid, "whh_branch", PW, "Hakan Test")
    bid = br["id"]
    db.set_shop_warehouse_enabled(bid, True)
    other = db.create_shop("whh_other", PW, "Other Shop")
    db.set_shop_warehouse_enabled(other["id"], True)
    oil = db.create_product(hid, "oil", "MITANOL 5W-30", "l", 45000, 30000, 100)
    flt = db.create_product(hid, "filter", "ECO FILTER SPARK", "pc", 20000, 10000, 20)
    oil = oil["id"] if isinstance(oil, dict) else oil
    flt = flt["id"] if isinstance(flt, dict) else flt
    emp = db.create_shop_employee(bid, "whh_yusuf", PW, "Юсуф")
    hemp = db.create_shop_employee(hid, "whh_aziz", PW, "Азиз")
    return {"webapp": webapp, "hid": hid, "bid": bid, "oid": other["id"], "oil": oil, "flt": flt,
            "emp": emp, "hemp": hemp}


@pytest.fixture(autouse=True)
def _limits():
    import security
    import webapp
    security.rate_reset()
    webapp._login_fails.clear()


def _client(env, sid, employee=None):
    webapp = env["webapp"]
    c = webapp.app.test_client()
    shop = db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"] = shop["id"], shop["role"]
        if employee:
            row = db.get_active_employee(employee, sid)
            s["username"], s["is_employee"] = employee, True
            s["pwf"] = webapp._pw_fingerprint(row.get("password_hash"))
        else:
            s["username"], s["is_employee"] = shop["username"], False
            s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def _stock(pid):
    with sqlite3.connect(db.DB_PATH) as c:
        return c.execute("SELECT stock_qty FROM products WHERE id=?", (pid,)).fetchone()[0]


def _branch_pid(env, name):
    return next(p["id"] for p in db.list_products(env["bid"]) if p["name"] == name)


def test_transfer_creates_pending_receipt_with_actor(env):
    c = _client(env, env["hid"])
    r = c.post("/api/warehouse/bulk_transfer", json={"from_shop_id": env["hid"], "to_shop_id": env["bid"],
               "lines": [{"product_id": env["oil"], "quantity": 20}, {"product_id": env["flt"], "quantity": 5}]})
    assert r.get_json().get("ok"), r.get_json()
    pend = wh_hub.pending_receipts(env["bid"])
    assert len(pend) == 1 and pend[0]["positions"] == 2
    assert pend[0]["created_by"] == "WH Head"
    # товар уже на остатке филиала — продавать можно сразу
    assert _stock(_branch_pid(env, "MITANOL 5W-30")) == 20
    # у отправителя приёмки нет
    assert wh_hub.pending_receipts(env["hid"]) == []


def test_receipt_accept_rules_and_diff(env):
    rid = wh_hub.pending_receipts(env["bid"])[0]["id"]
    lines = wh_hub.pending_receipts(env["bid"])[0]["lines"]
    oil_line = next(l for l in lines if l["name"] == "MITANOL 5W-30")
    # чужая точка и главная не могут принять за филиал
    assert _client(env, env["oid"]).post(f"/api/wh/receipts/{rid}/accept", json={"who": "X"}).status_code == 404
    assert _client(env, env["hid"]).post(f"/api/wh/receipts/{rid}/accept", json={"who": "X"}).status_code == 404
    # без имени — нельзя
    c = _client(env, env["bid"], employee="whh_yusuf")
    assert c.post(f"/api/wh/receipts/{rid}/accept", json={"who": " "}).get_json()["error"] == "who"
    # сотрудник филиала принимает: масла пришло 18 вместо 20
    r = c.post(f"/api/wh/receipts/{rid}/accept", json={
        "who": "Юсуф", "note": "одна канистра помята",
        "lines": [{"transfer_id": oil_line["transfer_id"], "qty": 18, "note": "не хватает 2 л"}]})
    assert r.get_json() == {"ok": True, "status": "diff"}
    assert _stock(_branch_pid(env, "MITANOL 5W-30")) == 18
    assert _stock(_branch_pid(env, "ECO FILTER SPARK")) == 5
    # второй раз принять нельзя
    assert c.post(f"/api/wh/receipts/{rid}/accept", json={"who": "Юсуф"}).get_json()["error"] == "already"
    rc = wh_hub.get_receipt(rid)
    assert rc["status"] == "diff" and rc["accepted_by"] == "Юсуф" and rc["accepted_emp_id"]
    # владелец видит расхождение в деньгах: −2 л × 30 000
    hub = _client(env, env["hid"]).get("/api/wh/hub").get_json()
    assert hub["diffs"][0]["diff_value"] == -60000
    # журнал филиала: приход по перемещению с отметкой кто принял + строка расхождения
    ev = _client(env, env["bid"]).get("/api/wh/journal").get_json()["events"]
    tin = next(e for e in ev if e["type"] == "transfer_in" and e["name"] == "MITANOL 5W-30")
    assert tin["accepted_by"] == "Юсуф" and tin["recv_qty"] == 18 and tin["rstatus"] == "diff"
    d = next(e for e in ev if e["type"] == "receipt")
    assert d["qty"] == -2 and d["actor"] == "Юсуф" and "value" not in d


def test_accept_ok_without_diff(env):
    c = _client(env, env["hid"])
    assert c.post("/api/warehouse/transfer", json={"from_shop_id": env["hid"], "to_shop_id": env["bid"],
                  "product_id": env["flt"], "quantity": 2}).get_json().get("ok")
    pend = wh_hub.pending_receipts(env["bid"])
    assert len(pend) == 1
    r = _client(env, env["bid"]).post(f"/api/wh/receipts/{pend[0]['id']}/accept", json={"who": "Юсуф"})
    assert r.get_json()["status"] == "ok"
    assert _stock(_branch_pid(env, "ECO FILTER SPARK")) == 7


def test_revision_flow_with_sale_during_count(env):
    bid = env["bid"]
    pid = _branch_pid(env, "MITANOL 5W-30")   # в системе 18
    ce = _client(env, bid, employee="whh_yusuf")
    rid = ce.post("/api/wh/revision/start", json={}).get_json()["id"]
    st = ce.get("/api/wh/revision").get_json()
    assert st["revision"]["id"] == rid
    # сотрудник считает «вслепую»: остаток системы ему не показываем
    assert all("system" not in i for i in st["items"]) and not st["can_apply"]
    assert ce.post("/api/wh/revision/count", json={"id": rid, "product_id": pid, "qty": 15}).get_json()["ok"]
    # продажа после подсчёта не должна дать ложной недостачи
    with sqlite3.connect(db.DB_PATH) as c:
        c.execute("UPDATE products SET stock_qty = stock_qty - 4 WHERE id=?", (pid,))
    assert ce.post("/api/wh/revision/submit", json={"id": rid}).get_json()["ok"]
    # сотрудник/филиал не применяют
    assert ce.post("/api/wh/revision/apply", json={"id": rid}).status_code == 403
    assert _client(env, bid).post("/api/wh/revision/apply", json={"id": rid}).status_code == 403
    # чужая точка не видит ревизию филиала
    assert _client(env, env["oid"]).get(f"/api/wh/revision?shop={bid}").status_code == 403
    ch = _client(env, env["hid"])
    st = ch.get(f"/api/wh/revision?shop={bid}").get_json()
    assert st["revision"]["status"] == "submitted" and st["revision"]["shortage_value"] == 3 * 30000
    hub = ch.get("/api/wh/hub").get_json()
    assert any(s["shop_id"] == bid for s in hub["revisions_submitted"])
    r = ch.post("/api/wh/revision/apply", json={"id": rid, "shop": bid}).get_json()
    assert r["ok"] and r["shortage_n"] == 1 and r["shortage_value"] == 90000
    assert _stock(pid) == 11            # было 18 − 4 продано − 3 недостача
    ev = ch.get(f"/api/wh/journal?shop={bid}").get_json()["events"]
    rv = next(e for e in ev if e["type"] == "revision")
    assert rv["qty"] == -3 and rv["value"] == 90000 and rv["actor"] == "WH Head"


def test_writeoff_owner_only_and_expense(env):
    hid = env["hid"]
    assert _client(env, env["bid"]).post("/api/wh/writeoff", json={"product_id": _branch_pid(env, "MITANOL 5W-30"),
                                         "qty": 1, "reason": "spill"}).status_code == 403
    assert _client(env, hid, employee="whh_aziz").post("/api/wh/writeoff", json={
        "product_id": env["oil"], "qty": 1, "reason": "spill"}).status_code == 403
    c = _client(env, hid)
    before = _stock(env["oil"])
    assert c.post("/api/wh/writeoff", json={"product_id": env["oil"], "qty": 999, "reason": "spill"}).get_json()["error"] == "not_enough"
    assert c.post("/api/wh/writeoff", json={"product_id": env["oil"], "qty": 1, "reason": "bad"}).get_json()["error"] == "bad_reason"
    r = c.post("/api/wh/writeoff", json={"product_id": env["oil"], "qty": 1.5, "reason": "spill", "note": "пролили"}).get_json()
    assert r["ok"] and r["amount"] == 45000
    assert _stock(env["oil"]) == before - 1.5
    with sqlite3.connect(db.DB_PATH) as cn:
        amt = cn.execute("SELECT amount FROM expense_entries WHERE shop_id=? ORDER BY id DESC LIMIT 1", (hid,)).fetchone()[0]
    assert amt == 45000
    # списание на складе филиала — расход у главной
    r = c.post("/api/wh/writeoff", json={"shop": env["bid"], "product_id": _branch_pid(env, "ECO FILTER SPARK"),
                                         "qty": 1, "reason": "defect"}).get_json()
    assert r["ok"] and r["amount"] == 10000
    ev = c.get("/api/wh/journal").get_json()["events"]
    w = next(e for e in ev if e["type"] == "writeoff")
    assert w["reason"] == "spill" and w["note"] == "пролили" and w["value"] == 45000


def test_hub_access_and_shape(env):
    assert _client(env, env["bid"]).get("/api/wh/hub").status_code == 403
    assert _client(env, env["hid"], employee="whh_aziz").get("/api/wh/hub").status_code == 403
    assert _client(env, env["bid"], employee="whh_yusuf").get("/api/wh/journal").status_code == 403
    # чужой филиал нельзя смотреть
    assert _client(env, env["oid"]).get(f"/api/wh/journal?shop={env['bid']}").status_code == 403
    h = _client(env, env["hid"]).get("/api/wh/hub").get_json()
    kinds = [l["kind"] for l in h["locations"]]
    assert kinds[0] == "main" and "branch" in kinds and h["has_branches"]
    for k in ("urgent", "moves", "dead", "order", "pending", "diffs", "revisions_due"):
        assert k in h


def test_sale_in_journal_with_master(env):
    hid = env["hid"]
    cl = db.get_or_create_client(hid, "Journal", None)
    car = db.create_or_update_car(hid, "01J777JJ", cl["id"] if isinstance(cl, dict) else cl, "Chevrolet", "Cobalt")
    car = car["id"] if isinstance(car, dict) else car
    items = [{"key": "fluid_0", "name": "Моторное масло", "brand": "MITANOL 5W-30", "product_id": env["oil"],
              "unit_price": 45000, "qty": 4, "total": 180000}]
    mid = db.get_active_employee("whh_aziz", hid)["id"]
    db.add_oil_change(car, 1000, "", "", False, 180000, 3, items=items, master_id=mid)
    ev = _client(env, hid).get("/api/wh/journal").get_json()["events"]
    s = next(e for e in ev if e["type"] == "sale")
    assert s["qty"] == -4 and s["plate"] == "01J777JJ"
    assert s["actor"] == "Азиз"


def test_pending_visible_to_employee_without_money(env):
    c = _client(env, env["hid"])
    assert c.post("/api/warehouse/transfer", json={"from_shop_id": env["hid"], "to_shop_id": env["bid"],
                  "product_id": env["oil"], "quantity": 1}).get_json().get("ok")
    d = _client(env, env["bid"], employee="whh_yusuf").get("/api/wh/receipts/pending").get_json()
    assert d["receipts"] and all("buy" not in l for r in d["receipts"] for l in r["lines"])
    assert d["receipts"][0]["diff_value"] is None
