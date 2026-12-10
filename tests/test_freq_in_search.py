"""Частые товары («Часто берут») — внутри поиска окна выбора, а не на главном экране окна.
Включается бета-переключателем freq_in_search."""
import pytest

import database as db
import features

PW = "Zx9-freq-oil"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    a = db.create_shop("freq_beta", PW, shop_name="Freq Beta")
    b = db.create_shop("freq_plain", PW, shop_name="Freq Plain")
    db.set_shop_beta(a["id"], True)
    return {"webapp": webapp, "a": a["id"], "b": b["id"]}


def _page(env, sid):
    shop = db.get_shop(sid)
    c = env["webapp"].app.test_client()
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = sid, "shop", shop["username"], False
        s["pwf"] = env["webapp"]._pw_fingerprint(shop.get("password_hash"))
    return c.get("/").get_data(as_text=True)


def test_flag_registered_all_by_default():
    assert features.FEATURES["freq_in_search"]["default"] == "all"  # 11.12: одобрено для всех точек


def test_flag_only_for_beta_shop(env):
    db.set_feature_mode("freq_in_search", "beta")
    assert "const FREQ_IN_SEARCH = true;" in _page(env, env["a"])
    assert "const FREQ_IN_SEARCH = false;" in _page(env, env["b"])


def test_flag_off_and_all(env):
    db.set_feature_mode("freq_in_search", "off")
    assert "const FREQ_IN_SEARCH = false;" in _page(env, env["a"])
    db.set_feature_mode("freq_in_search", "all")
    assert "const FREQ_IN_SEARCH = true;" in _page(env, env["b"])
    db.set_feature_mode("freq_in_search", "beta")


def test_search_focus_hook_present(env):
    html = _page(env, env["a"])
    assert 'onfocus="csSearchFocus()"' in html
