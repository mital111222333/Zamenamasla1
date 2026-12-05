"""Табло у входа: ноутбук-табло (/kiosk), «камера работает» в «Моя точка»,
архив программы для IP-камеры с готовым config.json и файл для ноутбука."""
import io
import json
import re
import zipfile

import pytest

import i18n


@pytest.fixture(scope="module")
def env():
    import database as db
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    sh = db.create_shop("cam_head", "Pass12345!", shop_name="Cam Shop")
    sid = sh["id"] if isinstance(sh, dict) else sh
    other = db.create_shop("cam_other", "Pass12345!", shop_name="Other")
    oid = other["id"] if isinstance(other, dict) else other
    return {"db": db, "webapp": webapp, "sid": sid, "oid": oid}


def _login(env, shop_key="sid"):
    db, webapp = env["db"], env["webapp"]
    shop = db.get_shop(env[shop_key])
    c = webapp.app.test_client()
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = shop["id"], "shop", shop["username"], False
        s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def _token(env, key="sid"):
    return env["db"].get_shop(env[key])["anpr_token"]


def test_texts_exist_in_both_languages():
    import display
    import panel_template
    src = open(panel_template.__file__, encoding="utf-8").read() + open(display.__file__, encoding="utf-8").read()
    keys = set(re.findall(r"\bT\.((?:myshop_cam|myshop_tv|myshop_kiosk|scn_)[a-z_]*)\b", src))
    keys |= {f"myshop_cam_src_{s}" for s in ("webcam", "laptop", "ipcam", "anpr")}
    assert len(keys) > 10
    missing = [k for k in keys if not i18n.RU.get(k) or not i18n.UZ.get(k)]
    assert not missing, missing


def test_kiosk_page_embeds_display_and_scanner(env):
    tok = _token(env)
    html = env["webapp"].app.test_client().get(f"/kiosk/{tok}").get_data(as_text=True)
    assert f'src="/display/{tok}"' in html and "const KIOSK = true;" in html
    assert "plate_ocr_uz.onnx" in html
    plain = env["webapp"].app.test_client().get(f"/scanner/{tok}").get_data(as_text=True)
    assert "const KIOSK = false;" in plain and 'id="tv"' not in plain
    assert env["webapp"].app.test_client().get("/kiosk/nope").status_code == 404


def test_ping_shows_camera_status_in_my_shop(env):
    tok = _token(env)
    anon = env["webapp"].app.test_client()
    c = _login(env)
    shops = c.get("/api/my_shop").get_json()["shops"]
    assert shops[0]["camera"] is None
    assert anon.post("/api/anpr/bad/ping", json={"source": "ipcam"}).status_code == 403
    assert anon.post(f"/api/anpr/{tok}/ping", json={"source": "ipcam", "camera": False}).get_json()["ok"]
    cam = c.get("/api/my_shop").get_json()["shops"][0]["camera"]
    assert cam["source"] == "ipcam" and cam["camera"] is False and cam["ago"] < 5
    # пришёл номер — камера точно жива
    assert anon.post(f"/api/anpr/{tok}", json={"plate": "01A123BC"}).get_json()["ok"]
    cam = c.get("/api/my_shop").get_json()["shops"][0]["camera"]
    assert cam["camera"] is True and cam["source"] == "ipcam"
    # чужая точка не видит
    assert _login(env, "oid").get("/api/my_shop").get_json()["shops"][0]["camera"] is None


def test_agent_zip_has_ready_config(env):
    c = _login(env)
    r = c.get(f"/download/plate-agent.zip?shop={env['sid']}")
    zf = zipfile.ZipFile(io.BytesIO(r.data))
    names = set(zf.namelist())
    assert {"OilBook-kamera/OilBook-kamera.bat", "OilBook-kamera/Sozlash.bat", "OilBook-kamera/YORIQNOMA.txt",
            "OilBook-kamera/plate_agent.py", "OilBook-kamera/config.json"} <= names
    cfg = json.loads(zf.read("OilBook-kamera/config.json"))
    assert cfg["token"] == _token(env) and cfg["server"].startswith("http")
    bat = zf.read("OilBook-kamera/OilBook-kamera.bat")
    assert b"\r\n" in bat and b"\n" not in bat.replace(b"\r\n", b"")
    # чужую точку подставить нельзя — получит свою
    r = c.get(f"/download/plate-agent.zip?shop={env['oid']}")
    cfg = json.loads(zipfile.ZipFile(io.BytesIO(r.data)).read("OilBook-kamera/config.json"))
    assert cfg["token"] == _token(env)


def test_laptop_bat(env):
    c = _login(env)
    r = c.get("/download/oilbook-tv.bat")
    text = r.data.decode("utf-8")
    assert r.status_code == 200 and f"/kiosk/{_token(env)}" in text
    assert "Startup" in text and "\r\n" in text
    assert env["webapp"].app.test_client().get("/download/oilbook-tv.bat").status_code in (302, 401)


def test_agent_helpers():
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(__file__), "..", "tools", "plate_agent", "plate_agent.py")
    spec = importlib.util.spec_from_file_location("plate_agent", path)
    pa = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pa)
    for kind in ("scanner", "display", "kiosk"):
        assert pa.parse_scanner_link(f"https://oilbook.uz/{kind}/AbC_1-2") == ("https://oilbook.uz", "AbC_1-2")
    assert pa.parse_scanner_link("hello") == (None, None)
    urls = pa.rtsp_candidates("192.168.1.64", "admin", "p@ss:1", 2)
    assert urls[0] == "rtsp://admin:p%40ss%3A1@192.168.1.64:554/Streaming/Channels/201"
    assert "channel=2" in urls[1]
