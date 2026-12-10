"""Камера у въезда: сервер сверяет прочтения с базой точки и исправляет одну
«спорную» букву (O↔0, B↔8 …), но не угадывает, если подходят две машины."""
import io

import pytest

import database as db

PW = "Zx9-anpr-match"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    before = webapp.app.config.get("RATELIMIT_ENABLED", True)
    webapp.app.config["RATELIMIT_ENABLED"] = False
    db.set_feature_mode("camera_v2", "beta")
    shop = db.create_shop("anpr_match_shop", PW, shop_name="Match")
    db.set_shop_beta(shop["id"], True)
    plain = db.create_shop("anpr_match_plain", PW, shop_name="Plain")
    cl = db.get_or_create_client(plain["id"], "Plain", None)
    db.create_or_update_car(plain["id"], "40S450LB", cl["id"] if isinstance(cl, dict) else cl)
    other = db.create_shop("anpr_match_other", PW, shop_name="Other")
    sid = shop["id"]
    for plate, name in (("40S450LB", "Akmal Karimov"), ("01A123BC", "Bobur"), ("01A128BC", "Sardor")):
        cl = db.get_or_create_client(sid, name, None)
        db.create_or_update_car(sid, plate, cl["id"] if isinstance(cl, dict) else cl)
    cl = db.get_or_create_client(other["id"], "Chet", None)
    db.create_or_update_car(other["id"], "70K777AA", cl["id"] if isinstance(cl, dict) else cl)
    yield {"c": webapp.app.test_client(), "sid": sid, "tok": db.get_shop(sid)["anpr_token"],
           "plain_tok": db.get_shop(plain["id"])["anpr_token"], "plain": plain["id"], "webapp": webapp}
    webapp.app.config["RATELIMIT_ENABLED"] = before


def test_exact_and_candidates(env):
    import display
    assert display.match_plate(env["sid"], "40S450LB") == ("40S450LB", True)
    # первое прочтение неверное, запасное — есть в базе
    assert display.match_plate(env["sid"], "40S45LLB", ["40S45LLB", "40S450LB"]) == ("40S450LB", True)


def test_confusable_fixed(env):
    import display
    assert display.match_plate(env["sid"], "40S45OLB") == ("40S450LB", True)    # O → 0
    assert display.match_plate(env["sid"], "4OS450L8") == ("4OS450L8", False)   # две ошибки — не трогаем


def test_ambiguous_not_guessed(env):
    import display
    # 01A12?BC: 3 и 8 оба «спорные» с B — две машины базы подходят, не угадываем
    assert display.match_plate(env["sid"], "01A12BBC") == ("01A12BBC", False)


def test_other_shop_base_not_used(env):
    import display
    assert display.match_plate(env["sid"], "70K777AA") == ("70K777AA", False)


def test_api_returns_name_and_shows_on_display(env):
    c, tok = env["c"], env["tok"]
    r = c.post(f"/api/anpr/{tok}", json={"plate": "40S45OLB", "candidates": ["40S45OLB"], "conf": 0.9})
    d = r.get_json()
    assert r.status_code == 200 and d["plate"] == "40S450LB" and d["found"] is True and d["name"] == "Akmal"
    st = c.get(f"/api/display_state/{tok}").get_json()
    assert st["found"] and st["plate"] == "40S450LB" and st["owner_name"] == "Akmal"


def test_new_client_and_bad_input(env):
    c, tok = env["c"], env["tok"]
    d = c.post(f"/api/anpr/{tok}", json={"plate": "01 B 555 CC"}).get_json()
    assert d["plate"] == "01B555CC" and d["found"] is False and d["name"] is None
    assert c.post(f"/api/anpr/{tok}", json={"candidates": ["01B555CC"]}).status_code == 400
    assert c.post(f"/api/anpr/{tok}", json={"plate": "40S450LB", "candidates": "junk"}).get_json()["found"]
    assert c.post("/api/anpr/wrong-token", json={"plate": "40S450LB"}).status_code == 403


def test_hikvision_xml_and_query_still_work(env):
    c, tok = env["c"], env["tok"]
    xml = b"<EventNotificationAlert><ANPR><licensePlate>01A123BC</licensePlate></ANPR></EventNotificationAlert>"
    r = c.post(f"/api/anpr/{tok}", data={"anpr.xml": (io.BytesIO(xml), "anpr.xml", "text/xml")},
               content_type="multipart/form-data")
    assert r.get_json()["plate"] == "01A123BC" and r.get_json()["found"]
    assert c.get(f"/api/anpr/{tok}?plate=01a123bc").get_json()["plate"] == "01A123BC"


def test_non_beta_point_keeps_old_behaviour(env):
    c = env["c"]
    d = c.post(f"/api/anpr/{env['plain_tok']}", json={"plate": "40S45OLB"}).get_json()
    assert d["plate"] == "40S45OLB" and d["found"] is None       # без исправления, как раньше


def test_exe_download_beta_vs_plain(env):
    webapp = env["webapp"]
    for sid, release in ((env["sid"], "/camera-beta/"), (env["plain"], "/camera-latest/")):
        c = webapp.app.test_client()
        shop = db.get_shop(sid)
        with c.session_transaction() as s:
            s["shop_id"], s["role"], s["is_employee"] = sid, shop["role"], False
            s["username"], s["pwf"] = shop["username"], webapp._pw_fingerprint(shop.get("password_hash"))
        r = c.get("/download/camera.exe")
        assert r.status_code == 302 and release in r.headers["Location"]
