"""Реклама в Instagram: пиксель Meta на лендинге, UTM у заявки, короткая форма."""
import json

import pytest

import database as db
import meta_ads


@pytest.fixture(scope="module")
def app():
    import webapp
    db.init_db()
    webapp.app.config["TESTING"] = True
    return webapp.app


@pytest.fixture
def reg(monkeypatch):
    import registration
    import security
    security.rate_reset()
    monkeypatch.setattr(registration, "BOT_USERNAME", "OilBookTestBot")
    monkeypatch.setattr(registration, "BOT_TOKEN", "123456:TEST")
    return registration


def test_landing_without_pixel(app, monkeypatch):
    monkeypatch.delenv("META_PIXEL_ID", raising=False)
    html = app.test_client().get("/welcome").get_data(as_text=True)
    assert "connect.facebook.net" not in html and "</head>" in html


def test_landing_with_pixel(app, monkeypatch):
    monkeypatch.setenv("META_PIXEL_ID", "1234567890123")
    html = app.test_client().get("/welcome").get_data(as_text=True)
    assert "fbq('init','1234567890123')" in html
    assert html.index("fbevents.js") < html.index("</head>")


def test_bad_pixel_id_ignored(monkeypatch):
    monkeypatch.setenv("META_PIXEL_ID", "1');alert(1);//")
    assert meta_ads.head_snippet() == ""


def test_short_form_saves_utm_and_autologin(app, reg, monkeypatch):
    sent = []
    monkeypatch.setattr(meta_ads, "send", lambda name, **kw: sent.append((name, kw)))
    r = app.test_client().post("/api/register", json={
        "lang": "uz", "short": 1, "shop_name": "Aziz Moy", "owner_name": "Aziz", "city": "Andijon",
        "phone": "+998 90 555 44 33",
        "track": {"utm_source": "instagram", "utm_campaign": "dm_test", "utm_content": "reel1", "fbp": "fb.1.1.2"}})
    assert r.status_code == 200, r.get_json()
    req = db.get_registration_by_token(r.get_json()["token"])
    assert req["username"] == "905554433" and req["auto_creds"] == 1
    assert req["utm_source"] == "instagram" and req["utm_campaign"] == "dm_test" and req["fbp"] == "fb.1.1.2"
    assert sent and sent[0][0] == "Lead" and sent[0][1]["event_id"].startswith("lead-")
    assert "Источник: instagram / dm_test / reel1" in reg._reg_admin_text(req)


def test_full_form_still_requires_login(app, reg):
    r = app.test_client().post("/api/register", json={
        "shop_name": "Full Shop", "owner_name": "Ali", "city": "Andijon", "phone": "901112299", "address": "street 1"})
    assert r.status_code == 400 and r.get_json()["field"] == "username"


def test_event_hashes_phone():
    ev = meta_ads.build_event("Lead", event_id="x", phone="+998 90 555 44 33", value=15.5)
    assert ev["user_data"]["ph"][0] == meta_ads._h("998905554433")
    assert ev["custom_data"] == {"value": 15.5, "currency": "USD"}
    json.dumps(ev)


def test_send_noop_without_token(monkeypatch):
    monkeypatch.setenv("META_PIXEL_ID", "1234567890123")
    monkeypatch.delenv("META_CAPI_TOKEN", raising=False)
    assert meta_ads.send("Lead", event_id="x") is False
