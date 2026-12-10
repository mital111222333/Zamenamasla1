"""«Возврат клиентов» в панели: кто что видит и кто что может менять."""
import pytest

import database as db

PW = "Zx9-returned-routes"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    import demo_seed
    webapp.app.config["TESTING"] = True
    db.set_feature_mode("winback", "beta")
    info = demo_seed.create_demo_shop(username="rt_demo_head", password=PW)
    sid = info["id"]
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET is_beta=1 WHERE id=?", (sid,))
        conn.commit()
    db.create_shop_employee(sid, "rt_demo_emp", PW, full_name="Jasur")
    br = db.create_shop("rt_demo_branch", PW, shop_name="Filial", role="branch")
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET parent_shop_id=? WHERE id=?", (sid, br["id"]))
        conn.commit()
    return {"webapp": webapp, "sid": sid, "br": br["id"]}


def _client(env, who):
    webapp = env["webapp"]
    c = webapp.app.test_client()
    with c.session_transaction() as s:
        if who == "emp":
            emp = db.get_active_employee("rt_demo_emp", env["sid"])
            s["shop_id"], s["role"], s["username"], s["is_employee"] = env["sid"], "shop", "rt_demo_emp", True
            s["pwf"] = webapp._pw_fingerprint(emp.get("password_hash"))
        else:
            sid = env["br"] if who == "branch" else env["sid"]
            shop = db.get_shop(sid)
            s["shop_id"], s["role"], s["username"], s["is_employee"] = sid, shop["role"], shop["username"], False
            s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def test_owner_sees_report_and_changes_settings(env):
    c = _client(env, "owner")
    d = c.get("/api/returned").get_json()
    assert d["ok"] and d["can_edit"] and (d["price"] or d["lifetime"]) and len(d["series"]) == 6
    assert set(d["report"]) >= {"total", "remind", "winback", "debts", "rows", "funnel"}
    assert "Jasur" in d["samples"]["1"] or d["samples"]["1"]
    r = c.post("/api/returned/settings", json={"discount": 15, "on": False}).get_json()
    assert r["ok"] and r["settings"] == {"on": False, "discount": 15}
    assert c.post("/api/returned/settings", json={"discount": 33}).status_code == 400
    c.post("/api/returned/settings", json={"discount": 10, "on": True})
    assert c.get("/api/returned?m=2099-01").get_json()["month"] <= d["cur_month"]
    html = c.get("/").get_data(as_text=True)
    assert 'id="view-returned"' in html


def test_branch_sees_own_without_price_and_cannot_edit(env):
    c = _client(env, "branch")
    d = c.get("/api/returned").get_json()
    assert d["ok"] and not d["can_edit"] and d["price"] is None and d["ratio"] is None
    assert c.post("/api/returned/settings", json={"on": False}).status_code == 403
    assert c.post("/api/returned/send", json={}).status_code == 403


def test_employee_has_no_access(env):
    c = _client(env, "emp")
    assert c.get("/api/returned").status_code == 403
    assert c.post("/api/returned/settings", json={"on": False}).status_code == 403
    assert 'id="view-returned"' not in c.get("/").get_data(as_text=True)
    assert "returned" not in c.get("/api/home").get_json()["available"]


def test_home_widget_for_owner(env):
    d = _client(env, "owner").get("/api/home").get_json()
    assert d["layout"][0] == "returned"
    w = d["data"]["returned"]
    assert w is not None and "total" in w and "lost" in w


def test_feature_off_hides_everything(env):
    db.set_feature_mode("winback", "off")
    try:
        c = _client(env, "owner")
        assert c.get("/api/returned").status_code == 403
        assert 'id="view-returned"' not in c.get("/").get_data(as_text=True)
        assert "returned" not in c.get("/api/home").get_json()["available"]
    finally:
        db.set_feature_mode("winback", "beta")
