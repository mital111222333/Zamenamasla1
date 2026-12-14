"""Вариант A «Светлый 3D»: «Главная», новая нижняя панель, тема."""
import re

import pytest

import i18n


@pytest.fixture(scope="module")
def env():
    import database as db
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    sh = db.create_shop("a3d_head", "Pass12345!", shop_name="A3D")
    sid = sh["id"] if isinstance(sh, dict) else sh
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET warehouse_enabled=1 WHERE id=?", (sid,))
        conn.commit()
    db.create_shop_employee(sid, "a3d_emp", "Pass12345!", full_name="Usta")
    return {"db": db, "webapp": webapp, "sid": sid}


def _login(env, employee=False):
    db, webapp = env["db"], env["webapp"]
    shop = db.get_shop(env["sid"])
    c = webapp.app.test_client()
    with c.session_transaction() as s:
        s["shop_id"], s["role"] = env["sid"], "shop"
        if employee:
            full = db.get_active_employee("a3d_emp", env["sid"])
            s["username"], s["is_employee"] = "a3d_emp", True
            s["pwf"] = webapp._pw_fingerprint(full.get("password_hash"))
        else:
            s["username"], s["is_employee"] = shop["username"], False
            s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def test_home_texts_in_both_languages():
    import panel_template
    src = open(panel_template.__file__, encoding="utf-8").read()
    keys = set(re.findall(r"\bT\.(home_[a-z_]+|tab_home|st_[a-z0-9_]+|dow_short)\b", src))
    assert "tab_home" in keys and len(keys) > 15
    for k in keys:
        assert i18n.RU.get(k) and i18n.UZ.get(k), k


def test_panel_has_home_and_new_bar(env):
    env["db"].set_feature_mode("design_a3d", "all")
    html = _login(env).get("/").get_data(as_text=True)
    env["db"].set_feature_mode("design_a3d", "off")
    assert 'id="view-home"' in html and 'id="tab-home"' in html
    bar = html[html.index('id="bottomBar"'):html.index('</nav>', html.index('id="bottomBar"'))]
    assert 'data-tab="home"' in bar and 'data-tab="table"' in bar and 'bb-add' in bar
    assert 'data-bar="home,table,add,stats"' in html


def test_home_api_owner_sees_revenue(env):
    d = _login(env).get("/api/home").get_json()
    assert d["ok"] and "total" in d["data"]["rev"] and "stock" in d["data"]
    assert "profit" not in str(d["data"]["rev"].keys())


def test_home_api_employee_no_revenue_no_costs(env):
    d = _login(env, employee=True).get("/api/home").get_json()
    assert d["ok"] and d["employee"]
    assert "total" not in d["data"]["rev"] and "stock" not in d["data"]
    assert all("cost" not in r for r in d["data"]["recent"]["rows"])


def test_a3d_layer_in_theme(env):
    css = env["webapp"].app.test_client().get("/ui/a3d.css").get_data(as_text=True)
    assert "iOS 27" in css and ".bb-plus" in css and ".hm-hero" in css
