"""Бета-тест: новый дизайн «Светлый 3D» включается переключателем
off / beta / all; пробная точка с демо-данными; доступ только админу."""
import sqlite3

import pytest

import database as db

PW = "Zx9-beta-oil"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    a = db.create_shop("beta_head", PW, shop_name="Beta Head")
    b = db.create_shop("plain_shop", PW, shop_name="Plain")
    br = db.create_shop("beta_branch", PW, shop_name="Beta Branch", role="branch")
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET parent_shop_id=? WHERE id=?", (a["id"], br["id"]))
        conn.commit()
    return {"webapp": webapp, "a": a["id"], "b": b["id"], "br": br["id"]}


@pytest.fixture(autouse=True)
def _limits():
    import security
    import webapp
    security.rate_reset()
    webapp._login_fails.clear()


def _client(env, sid, role="shop"):
    shop = db.get_shop(sid)
    c = env["webapp"].app.test_client()
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = sid, role, shop["username"], False
        s["pwf"] = env["webapp"]._pw_fingerprint(shop.get("password_hash"))
    return c


def _admin(env):
    with sqlite3.connect(db.DB_PATH) as c:
        aid, name = c.execute("SELECT id, username FROM shops WHERE role='admin' LIMIT 1").fetchone()
    db.reset_shop_password(aid, PW)
    cl = env["webapp"].app.test_client()
    assert cl.post("/login", data={"username": name, "password": PW}).status_code == 302
    return cl


def _is_new(html):
    return 'id="view-home"' in html and "/ui/a3d.css" in html


def test_off_by_default_everyone_sees_old_design(env):
    for k in ("design_a3d", "home_widgets", "add_steps"):
        db.set_feature_mode(k, "off")
    db.set_shop_beta(env["a"], True)
    for sid in (env["a"], env["b"]):
        html = _client(env, sid).get("/").get_data(as_text=True)
        assert not _is_new(html)
        assert 'id="bottomBar"' in html and 'data-tab="home"' not in html


def test_beta_only_for_beta_shops_and_their_branches(env):
    db.set_feature_mode("design_a3d", "beta")
    db.set_shop_beta(env["a"], True)
    assert _is_new(_client(env, env["a"]).get("/").get_data(as_text=True))
    assert _is_new(_client(env, env["br"], role="branch").get("/").get_data(as_text=True))
    assert not _is_new(_client(env, env["b"]).get("/").get_data(as_text=True))


def test_all_turns_on_for_everyone_and_off_rolls_back(env):
    db.set_feature_mode("design_a3d", "all")
    assert _is_new(_client(env, env["b"]).get("/").get_data(as_text=True))
    db.set_feature_mode("design_a3d", "off")
    assert not _is_new(_client(env, env["b"]).get("/").get_data(as_text=True))
    assert not _is_new(_client(env, env["a"]).get("/").get_data(as_text=True))


def test_admin_api_requires_admin(env):
    anon = env["webapp"].app.test_client()
    shop = _client(env, env["b"])
    for c in (anon, shop):
        assert c.get("/api/admin/beta").status_code in (302, 401, 403)
        assert c.post("/api/admin/beta/feature", json={"key": "design_a3d", "mode": "all"}).status_code in (302, 401, 403)
        assert c.post("/api/admin/beta/demo_shop", json={}).status_code in (302, 401, 403)
    assert db.get_feature_modes().get("design_a3d") != "all"


def test_admin_switches_and_rejects_bad_values(env):
    adm = _admin(env)
    d = adm.get("/api/admin/beta").get_json()
    assert d["ok"] and any(f["key"] == "design_a3d" for f in d["features"])
    assert adm.post("/api/admin/beta/feature", json={"key": "design_a3d", "mode": "nope"}).status_code == 400
    assert adm.post("/api/admin/beta/feature", json={"key": "x", "mode": "all"}).status_code == 400
    assert adm.post("/api/admin/beta/feature", json={"key": "design_a3d", "mode": "beta"}).get_json()["ok"]
    assert db.get_feature_modes()["design_a3d"] == "beta"
    # филиал нельзя отметить «бета» отдельно — он идёт за главной
    assert adm.post("/api/admin/beta/shop", json={"shop_id": env["br"], "beta": True}).status_code == 400
    db.set_feature_mode("design_a3d", "off")


def test_demo_seed_only_for_demo_shops(env):
    import demo_seed
    with pytest.raises(ValueError):
        demo_seed.seed(env["b"])


def test_admin_creates_demo_shop_with_data(env):
    adm = _admin(env)
    d = adm.post("/api/admin/beta/demo_shop", json={"username": "beta_demo1"}).get_json()
    assert d["ok"] and d["username"] == "beta_demo1" and d["password"] and d["visits"] > 40
    shop = db.get_shop(d["id"])
    assert shop["is_demo"] and shop["is_beta"] and shop["warehouse_enabled"]
    assert db.subscription_state(shop)["lifetime"]
    rev = db.get_revenue_stats(d["id"])
    assert (rev.get("month") or {}).get("total", 0) > 0
    s = db.get_warehouse_overview(d["id"])["summary"]
    assert (s.get("low_count") or 0) + (s.get("out_count") or 0) >= 2
    assert adm.post("/api/admin/beta/demo_shop", json={"username": "beta_demo1"}).status_code == 400


def test_demo_shop_has_debts(env):
    import demo_seed
    info = demo_seed.create_demo_shop(username="beta_demo_debts")
    ov = db.get_debts_overview(info["id"])
    assert ov["count"] >= 2 and ov["total_remaining"] > 0


def test_ensure_test_account_once_and_notifies(env):
    import demo_seed
    sent = []
    first = demo_seed.ensure_test_account(lambda chat, text: sent.append((chat, text)), "42")
    # в этом наборе пробные точки уже есть (созданы выше) — второй раз не создаётся
    assert first is None and not sent


def test_design_default_is_off_new_parts_for_all(env):
    with db.get_conn() as conn:
        conn.execute("DELETE FROM feature_flags WHERE key IN ('design_a3d','home_widgets','add_steps')")
        conn.commit()
    import features
    ms = features.modes()
    # 08.12: «Главная» и запись по шагам одобрены и включены всем; «Стекло» выключено
    assert ms["design_a3d"] == "off" and ms["home_widgets"] == "all" and ms["add_steps"] == "all"
    db.set_shop_beta(env["b"], False)
    assert '/ui/a3d.css' not in _client(env, env["b"]).get("/").get_data(as_text=True)


def test_migration_turns_glass_off_once(env):
    import features
    with db.get_conn() as conn:
        conn.execute("DELETE FROM feature_flags WHERE key LIKE '_mig_%'")
        conn.commit()
    db.set_feature_mode("design_a3d", "beta")
    features.migrate()
    assert features.modes()["design_a3d"] == "off"
    db.set_feature_mode("design_a3d", "beta")   # владелец включил снова — повторно не выключаем
    features.migrate()
    assert features.modes()["design_a3d"] == "beta"
    db.set_feature_mode("design_a3d", "off")


def test_home_and_steps_only_for_beta(env):
    db.set_feature_mode("design_a3d", "off")
    db.set_feature_mode("home_widgets", "beta")
    db.set_feature_mode("add_steps", "beta")
    db.set_shop_beta(env["a"], True)
    db.set_shop_beta(env["b"], False)
    beta = _client(env, env["a"]).get("/").get_data(as_text=True)
    plain = _client(env, env["b"]).get("/").get_data(as_text=True)
    assert 'id="view-home"' in beta and 'class="hw-grid"' in beta and "/ui/a3d.css" not in beta
    assert 'id="stBar"' in beta and 'st-on' in beta and 'data-cur="1"' in beta
    assert 'id="view-home"' not in plain and 'id="stBar"' not in plain and 'data-tab="home"' not in plain
    # «+ Замена» на главной больше нет — новая запись только кнопкой внизу
    home = beta[beta.index('id="view-home"'):beta.index('id="view-add"')]
    assert "openAddChooser" not in home and "showTab('add')" not in home
    for k in ("home_widgets", "add_steps"):
        db.set_feature_mode(k, "off")


def test_sections_restyled_only_for_beta(env):
    db.set_feature_mode("design_a3d", "beta")
    db.set_shop_beta(env["a"], True)
    db.set_shop_beta(env["b"], False)
    beta = _client(env, env["a"]).get("/").get_data(as_text=True)
    plain = _client(env, env["b"]).get("/").get_data(as_text=True)
    assert beta.count('class="a3-title"') >= 4 and 'class="a3-title"' not in plain
    css = env["webapp"].app.test_client().get("/ui/a3d.css").get_data(as_text=True)
    for sel in (".plate-wrap", ".car-card::before", ".bb-add", "#whSummaryCard::after", ".dsum", ".more-gl"):
        assert sel in css, sel
    db.set_feature_mode("design_a3d", "off")


def test_rollout_migration_runs_once_and_keeps_manual_rollback(env):
    import features
    with db.get_conn() as conn:
        conn.execute("DELETE FROM feature_flags WHERE key LIKE '_mig_%' OR key IN ('home_widgets','add_steps','start_tips')")
        conn.commit()
    db.set_feature_mode("home_widgets", "beta")
    features.migrate()
    ms = features.modes()
    assert ms["home_widgets"] == ms["add_steps"] == ms["start_tips"] == "all"
    # владелец откатил кнопкой — повторный запуск сервера не включает обратно
    db.set_feature_mode("home_widgets", "off")
    features.migrate()
    assert features.modes()["home_widgets"] == "off"
    db.set_feature_mode("home_widgets", "beta")
