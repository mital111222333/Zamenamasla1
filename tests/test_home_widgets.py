"""«Главная» с настраиваемыми виджетами: что видит каждая роль, раскладка
у каждого своя, данные без ошибок и без чужих денег."""
import pytest

import database as db

PW = "Zx9-home-widgets"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    import demo_seed
    webapp.app.config["TESTING"] = True
    info = demo_seed.create_demo_shop(username="hw_demo_head", password=PW)
    sid = info["id"]
    db.create_shop_employee(sid, "hw_demo_emp", PW, full_name="Jasur")
    br = db.create_shop("hw_demo_branch", PW, shop_name="Filial", role="branch")
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET parent_shop_id=?, warehouse_enabled=1 WHERE id=?", (sid, br["id"]))
        conn.commit()
    return {"webapp": webapp, "sid": sid, "br": br["id"]}


def _client(env, who):
    webapp = env["webapp"]
    c = webapp.app.test_client()
    with c.session_transaction() as s:
        if who == "emp":
            emp = db.get_active_employee("hw_demo_emp", env["sid"])
            s["shop_id"], s["role"], s["username"], s["is_employee"] = env["sid"], "shop", "hw_demo_emp", True
            s["pwf"] = webapp._pw_fingerprint(emp.get("password_hash"))
        else:
            sid = env["br"] if who == "branch" else env["sid"]
            shop = db.get_shop(sid)
            s["shop_id"], s["role"], s["username"], s["is_employee"] = sid, shop["role"], shop["username"], False
            s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def _all_widgets(c):
    d = c.get("/api/home").get_json()
    assert d["ok"]
    r = c.post("/api/home/layout", json={"layout": d["available"]}).get_json()
    assert r["ok"] and r["layout"] == d["available"]
    return c.get("/api/home").get_json()


def test_owner_sees_all_widgets_with_data(env):
    d = _all_widgets(_client(env, "owner"))
    import home_routes
    assert set(d["available"]) == set(home_routes.WIDGETS)  # склад, сотрудник и филиал есть — доступно всё
    assert len(d["data"]["branches"]["rows"]) == 2 and d["data"]["branches"]["rows"][0]["head"]
    for w, v in d["data"].items():
        assert v is not None, w
    rev = d["data"]["rev"]
    assert rev["total"] >= 0 and "new" in rev and "returning" in rev and len(rev["week"]) == 7
    assert rev["new"] + rev["returning"] >= 0
    assert "profit" in d["data"] and "suppliers" in d["data"]


def test_owner_with_staff_gets_cash_and_team(env):
    c = _client(env, "owner")
    with db.get_conn() as conn:
        conn.execute("UPDATE shop_users SET is_active=1 WHERE username='hw_demo_emp'")
        conn.commit()
    d = c.get("/api/home").get_json()
    assert "cash" in d["available"] and "team" in d["available"]


def test_employee_no_money_no_profit(env):
    d = _all_widgets(_client(env, "emp"))
    av = set(d["available"])
    for hidden in ("profit", "suppliers", "stock", "month", "avg", "expenses", "rate", "branches"):
        assert hidden not in av, hidden
    rev = d["data"]["rev"]
    assert "total" not in rev and "avg" not in rev and "pct" not in rev
    assert all("t" not in x for x in rev["week"])
    assert all("cost" not in r for r in d["data"]["recent"]["rows"])
    assert d["data"]["cash"]["mine"] is True
    assert "expected" not in d["data"]["dayclose"]
    for w, v in d["data"].items():
        assert v is not None, w
    text = str(d)
    assert "purchase" not in text and "salary" not in text and "revenue" not in text


def test_branch_no_profit_no_suppliers(env):
    d = _all_widgets(_client(env, "branch"))
    av = set(d["available"])
    assert "profit" not in av and "suppliers" not in av and "branches" not in av
    assert "rev" in av and "stock" in av
    for w, v in d["data"].items():
        assert v is not None, w


def test_layout_is_per_user_and_validated(env):
    owner, emp = _client(env, "owner"), _client(env, "emp")
    owner.post("/api/home/layout", json={"layout": ["debts", "rev"]})
    emp.post("/api/home/layout", json={"layout": ["queue", "profit", "nope", "queue"]})
    assert owner.get("/api/home").get_json()["layout"] == ["debts", "rev"]
    assert emp.get("/api/home").get_json()["layout"] == ["queue"]  # чужое и лишнее отброшено
    assert owner.post("/api/home/layout", json={"layout": "x"}).status_code == 400
    r = owner.post("/api/home/layout", json={"reset": True}).get_json()
    # «OilBook вернул» (бета-функция winback) встаёт первым, если включена у точки
    import database as db
    import features
    first = "returned" if features.enabled("winback", db.get_shop(env["sid"])) else "rev"
    assert r["ok"] and r["layout"][0] == first


def test_layout_needs_login(env):
    c = env["webapp"].app.test_client()
    assert c.post("/api/home/layout", json={"layout": []}).status_code in (302, 401)
    assert c.get("/api/home").status_code in (302, 401)


def test_widget_texts_in_both_languages():
    import re
    import i18n
    import panel_template
    src = open(panel_template.__file__, encoding="utf-8").read()
    keys = set(re.findall(r"\bT\.(hw_[a-z_]+|w_[a-z]+_te?)\b", src))
    import home_routes
    keys |= {f"w_{w}_t" for w in home_routes.WIDGETS} | {f"w_{w}_d" for w in home_routes.WIDGETS}
    for k in keys:
        assert i18n.RU.get(k) and i18n.UZ.get(k), k


def test_quick_sale_without_car_for_beta_oil_shop(env):
    import features
    db.set_feature_mode("add_steps", "all")
    c = _client(env, "owner")
    html = c.get("/").get_data(as_text=True)
    assert 'class="st-sale"' in html and 'id="view-sale"' in html
    p = db.list_products(env["sid"])[0]
    r = c.post("/api/walkin", json={"kind": "sale", "items": [{"key": p["category"], "name": "x", "brand": p["name"],
                                                                 "product_id": p["id"], "unit_price": 50000, "qty": 1, "total": 50000}],
                                    "cash_amount": 50000, "card_amount": 0, "token": "t-quick-1"}).get_json()
    assert r["ok"] and r["total"] == 50000
    db.set_feature_mode("add_steps", "off")
    assert c.post("/api/walkin", json={"kind": "sale", "items": [], "token": "t2"}).status_code == 403
    db.set_feature_mode("add_steps", "beta")
