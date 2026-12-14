"""Камера для табло одним файлом: кнопка «OilBookCamera.exe» и инструкция с
картинками видны только там, где включена функция camera_exe (сначала —
пробные точки), скачивание — только владельцу, сотруднику и без входа нельзя."""
import os
import sys

import pytest

import database as db
import i18n

PW = "Zx9-camera-exe"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "plate_agent"))


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    db.set_feature_mode("camera_exe", "beta")  # тест проверяет режим beta
    beta = db.create_shop("cam_beta_shop", PW, shop_name="Beta")
    plain = db.create_shop("cam_plain_shop", PW, shop_name="Oddiy")
    db.set_shop_beta(beta["id"], True)
    db.create_shop_employee(beta["id"], "cam_emp", PW, full_name="Usta")
    yield {"webapp": webapp, "beta": beta["id"], "plain": plain["id"]}


def _client(env, sid, emp=False):
    webapp = env["webapp"]
    c = webapp.app.test_client()
    shop = db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["is_employee"] = sid, shop["role"], emp
        if emp:
            e = db.get_active_employee("cam_emp", sid)
            s["username"], s["pwf"] = "cam_emp", webapp._pw_fingerprint(e.get("password_hash"))
        else:
            s["username"], s["pwf"] = shop["username"], webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def test_flag_only_for_beta_points(env):
    assert _client(env, env["beta"]).get("/api/my_shop").get_json()["camera_exe"] is True
    assert _client(env, env["plain"]).get("/api/my_shop").get_json()["camera_exe"] is False


def test_download_redirects_owner_only(env):
    r = _client(env, env["beta"]).get("/download/camera.exe")
    # пробная точка с camera_v2 получает новую версию (camera-beta), остальные — camera-latest
    assert r.status_code == 302 and r.headers["Location"].endswith("/OilBookCamera.exe")
    assert "/releases/download/camera-" in r.headers["Location"]
    assert env["webapp"].app.test_client().get("/download/camera.exe").status_code in (302, 401, 403)
    assert "github" not in (env["webapp"].app.test_client().get("/download/camera.exe").headers.get("Location") or "")
    emp = _client(env, env["beta"], emp=True).get("/download/camera.exe")
    assert "github" not in (emp.headers.get("Location") or "")


def test_guide_texts_and_pictures():
    ru = {k for k in i18n.RU if k.startswith("cam_")}
    assert len(ru) > 30 and ru == {k for k in i18n.UZ if k.startswith("cam_")}
    for lang in ("ru", "uz"):
        T = i18n.get_texts(lang)
        for k in ru:
            assert T[k].strip(), (lang, k)
        for name in ("setup", "run"):
            assert os.path.getsize(os.path.join(ROOT, "static", "camera", f"{name}_{lang}.jpg")) > 10_000


def test_panel_has_guide_block(env):
    html = _client(env, env["beta"]).get("/").get_data(as_text=True)
    assert "function camGuideBlock" in html and "/download/camera.exe" in html


def test_agent_link_and_channels():
    import plate_agent as pa
    assert pa.parse_scanner_link("https://oilbook.uz/scanner/Ab_1-2") == ("https://oilbook.uz", "Ab_1-2")
    assert pa.parse_scanner_link(" https://oilbook.uz/display/Ab12/ ") == ("https://oilbook.uz", "Ab12")
    assert pa.parse_scanner_link("oilbook.uz/scanner/x") == (None, None)
    assert pa.hikvision_rtsp("192.168.1.64", "admin", "p@ss", 1).endswith("@192.168.1.64:554/Streaming/Channels/101")
    assert "p%40ss" in pa.hikvision_rtsp("192.168.1.64", "admin", "p@ss")
    assert pa.hikvision_rtsp("10.0.0.2", "admin", "x", "3").endswith("/Streaming/Channels/301")
    assert pa.dahua_rtsp("10.0.0.3", "admin", "x", 2).endswith("channel=2&subtype=0")
