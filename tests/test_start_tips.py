"""Новая точка при первом входе видит сверху «С чего начать» (5 шагов),
работающие точки, сотрудники и посетители демо — нет. «Tushunarli» убирает
уведомление навсегда, а в «Yordam» подсказки можно открыть снова.
Плюс: панель открывается на «Главной», виджет выручки — с оплатами
вместо столбцов, «Bepul sinab koʻrish» на сайте ведёт в демо."""
import os

import pytest

import database as db

PW = "Zx9-start-tips"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    db.set_feature_mode("start_tips", "all")
    db.set_feature_mode("home_widgets", "all")
    new = db.create_shop("tips_new_shop", PW, shop_name="Yangi")
    old = db.create_shop("tips_old_shop", PW, shop_name="Eski")
    db.set_start_tips(old["id"], False)  # как у точек, работавших до обновления
    db.create_shop_employee(new["id"], "tips_new_emp", PW, full_name="Usta")
    yield {"webapp": webapp, "new": new["id"], "old": old["id"]}
    db.set_feature_mode("start_tips", "beta")
    db.set_feature_mode("home_widgets", "beta")


def _client(env, sid, emp=False):
    webapp = env["webapp"]
    c = webapp.app.test_client()
    shop = db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["is_employee"] = sid, shop["role"], emp
        if emp:
            e = db.get_active_employee("tips_new_emp", sid)
            s["username"], s["pwf"] = "tips_new_emp", webapp._pw_fingerprint(e.get("password_hash"))
        else:
            s["username"], s["pwf"] = shop["username"], webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def test_new_shop_sees_tips_until_ok(env):
    c = _client(env, env["new"])
    html = c.get("/").get_data(as_text=True)
    assert 'id="tpBanner"' in html and 'id="tpSheet"' in html and "t.me/Saidbonur405" in html
    assert html.count('class="tp-st') == 5  # склад у новой точки включён — все 5 шагов
    assert c.post("/api/start_tips/done").get_json()["ok"]
    html = c.get("/").get_data(as_text=True)
    assert 'id="tpBanner"' not in html
    assert 'class="tp-again"' in html and 'id="tpSheet"' in html  # в «Yordam» — открыть снова
    db.set_start_tips(env["new"], True)


def test_old_shop_and_employee_do_not_see_banner(env):
    assert 'id="tpBanner"' not in _client(env, env["old"]).get("/").get_data(as_text=True)
    emp = _client(env, env["new"], emp=True)
    html = emp.get("/").get_data(as_text=True)
    assert 'id="tpBanner"' not in html and 'id="tpSheet"' not in html
    assert emp.post("/api/start_tips/done").status_code == 403
    assert db.get_shop(env["new"])["start_tips"] == 1


def test_tips_off_by_flag(env):
    db.set_feature_mode("start_tips", "off")
    try:
        assert 'id="tpBanner"' not in _client(env, env["new"]).get("/").get_data(as_text=True)
    finally:
        db.set_feature_mode("start_tips", "all")


def test_panel_opens_on_home(env):
    html = _client(env, env["old"]).get("/").get_data(as_text=True)
    assert 'let CURRENT_TAB = "home";' in html
    assert '<div id="view-home" class="hm hw" style="display:block">' in html
    add = html[html.index('<div id="view-add"'):]
    assert add[:add.index(">")].endswith('style="display:none"')


def test_rev_widget_has_payments_and_periods(env):
    d = _client(env, env["old"]).get("/api/home").get_json()
    rev = d["data"]["rev"]
    for k in ("cash", "card", "debt", "y_total", "wk_total", "mo_total", "wk_cars", "plan"):
        assert k in rev, k
    emp = _client(env, env["new"], emp=True).get("/api/home").get_json()["data"]["rev"]
    assert "cash" not in emp and "mo_total" not in emp and "wk_cars" in emp


def test_welcome_try_button_goes_to_demo():
    with open(os.path.join(ROOT, "static", "landing.html"), encoding="utf-8") as f:
        html = f.read()
    hero = html[html.index('<header class="hero">'):html.index("</header>")]
    assert 'href="/demo?lang=uz">Bepul sinab koʻrish' in hero
    assert "roʻyxatdan oʻtmasdan</a>" not in hero  # отдельной кнопки демо больше нет
    assert "Ilova ichida" not in html and 'class="shots"' not in html  # старые скриншоты убраны
    assert 'id="register"' in html  # форма регистрации для тех, кто выбрал тариф, осталась
