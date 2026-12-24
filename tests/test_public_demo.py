"""Живой демо-аккаунт для посетителей сайта: вход без пароля, «сегодня»
всегда заполнено, опасные действия закрыты, ночная пересборка не трогает
настоящие точки."""
from datetime import datetime

import pytest

import database as db


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    import demo_live
    webapp.app.config["TESTING"] = True
    real = db.create_shop("real_shop_demo_test", "Zx9-real-shop", shop_name="Real")
    head = demo_live.build(days_head=6, days_branch=4)
    return {"webapp": webapp, "dl": demo_live, "head": head, "real": real["id"]}


@pytest.fixture(autouse=True)
def _limits():
    import security
    security.rate_reset()


def _enter(env):
    c = env["webapp"].app.test_client()
    r = c.get("/demo?lang=ru")
    assert r.status_code == 302 and "/?tab=home" in r.headers["Location"]
    return c


def test_demo_network_has_branches_staff_and_today(env):
    dl, head = env["dl"], env["head"]
    assert dl.current()[0] == head
    ids = dl.network(head)
    assert len(ids) == 3
    today = datetime.now().strftime("%Y-%m-%d")
    for sid in ids:
        with db.get_conn() as conn:
            n = conn.execute("""SELECT COUNT(*) FROM oil_changes oc JOIN cars c ON c.id=oc.car_id
                                WHERE c.shop_id=? AND oc.change_date=?""", (sid, today)).fetchone()[0]
        assert n >= 2, sid
    assert db.list_shop_employees(head)
    assert db.list_suppliers(head)


def test_enter_without_password_and_see_panel(env):
    c = _enter(env)
    html = c.get("/").get_data(as_text=True)
    assert 'class="demo-bar"' in html and "t.me/Saidbonur405" in html
    d = c.get("/api/home").get_json()
    assert d["ok"] and "branches" in d["available"]


def test_demo_allows_work_blocks_dangerous(env):
    c = _enter(env)
    assert c.post("/api/home/layout", json={"layout": ["rev"]}).get_json()["ok"]
    for method, path in (("POST", "/api/staff"), ("POST", "/api/broadcast"), ("POST", "/api/subscription/pay"),
                         ("DELETE", "/api/oil_change/1"), ("POST", "/api/my_shop/1"), ("POST", "/api/staff/1/reset_password"),
                         ("POST", "/api/sms_settings"), ("DELETE", "/api/products/1")):
        r = c.open(path, method=method, json={})
        assert r.status_code == 403 and r.get_json().get("demo"), path
    assert c.get("/subscription").status_code == 302


def test_demo_language_is_per_visitor(env):
    c = _enter(env)
    lang_before = db.get_shop(env["head"]).get("language")
    assert c.post("/api/set_language", json={"language": "uz"}).get_json()["ok"]
    assert db.get_shop(env["head"]).get("language") == lang_before


def test_rebuild_purges_only_old_demo(env):
    dl = env["dl"]
    old = dl.network(env["head"])
    new = dl.build(days_head=3, days_branch=2)
    assert dl.current()[0] == new and new not in old
    for sid in old:
        assert db.get_shop(sid) is None
    assert db.get_shop(env["real"]) is not None
    assert dl.purge([env["real"]]) == 0 and db.get_shop(env["real"]) is not None
    env["head"] = new


def test_old_demo_session_goes_to_new_demo(env):
    c = _enter(env)
    env["head"] = env["dl"].build(days_head=2, days_branch=2)
    r = c.get("/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/demo")


def test_owner_returns_from_demo_to_own_account(env):
    """Владелец показал демо со своего телефона — возвращается в свой аккаунт
    без пароля; обычный посетитель после выхода попадает на «Вход»."""
    c = env["webapp"].app.test_client()
    assert c.post("/login", data={"username": "real_shop_demo_test", "password": "Zx9-real-shop"}).status_code == 302
    assert c.get("/demo?lang=ru").status_code == 302
    with c.session_transaction() as s:
        assert s["demo"] and s["shop_id"] == env["head"] and s["back"]["shop_id"] == env["real"]
    assert "/demo/exit" in c.get("/").get_data(as_text=True)
    c.get("/demo?lang=ru")                                    # зашёл в демо ещё раз — свой аккаунт не потерян
    assert c.get("/demo/exit").headers["Location"].endswith("/")
    with c.session_transaction() as s:
        assert s["shop_id"] == env["real"] and not s.get("demo") and "back" not in s
    assert c.get("/api/me").status_code in (200, 404) and c.get("/").status_code == 200
    guest = _enter(env)
    assert "/demo/exit" not in guest.get("/").get_data(as_text=True)
    assert guest.get("/demo/exit").headers["Location"].endswith("/login")
