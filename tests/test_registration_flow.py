"""Упрощённая регистрация: точка подключается сразу после номера в Telegram,
локация — по желанию после, вход в панель без пароля (сайт и ссылка /go/),
администратору — сообщение о застрявших заявках."""
import sqlite3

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
    sent = []
    monkeypatch.setattr(registration, "ADMIN_TELEGRAM_ID", 999)
    monkeypatch.setattr(registration, "_tg_api", lambda method, payload: sent.append((method, payload)) or
                        {"message_id": len(sent)})
    monkeypatch.setattr(meta_ads, "send", lambda *a, **kw: None)
    registration.sent = sent
    return registration


_n = [0]


def _new_req(tg_id=None):
    _n[0] += 1
    n = _n[0]
    phone = f"+998 90 700 {n // 100:02d} {n % 100:02d}"
    req = db.create_registration(f"Flow Shop {n}", "Ali", "Andijon", phone, "", f"flow_user_{n}",
                                 "Strong-pass-123", "uz", "10.0.0.1")
    if tg_id:
        assert db.reg_bind_telegram(req["code"], tg_id, "ali", "Ali")["ok"]
    return req


def _approve(reg, tg_id):
    req = _new_req(tg_id)
    r = db.reg_set_contact(tg_id, f"+99891{tg_id % 10000000:07d}")
    assert r["ok"] and r["req"]["status"] == "pending"
    dec = reg.reg_decide(req["id"], True, True)
    assert dec["ok"]
    return db.get_registration(req["id"]), dec["shop"]


def _go_path(reg, tg_id):
    text = [p for m, p in reg.sent if m == "sendMessage" and p["chat_id"] == tg_id][-1]["text"]
    return "/go/" + text.split("/go/")[1].split()[0]


def test_phone_is_last_required_step(app, reg):
    req, shop = _approve(reg, 7100001)
    assert req["status"] == "approved" and shop["lat"] is None
    msg = [p for m, p in reg.sent if m == "sendMessage" and p["chat_id"] == 7100001][-1]
    assert "/go/" in msg["text"] and msg["disable_web_page_preview"] == "true"


def test_location_later_saved_once(app, reg):
    req, shop = _approve(reg, 7100002)
    saved = db.shop_location_from_tg(7100002, 40.78, 72.34)
    assert saved and saved["lat"] == pytest.approx(40.78)
    assert db.shop_location_from_tg(7100002, 41.0, 69.0) is None  # уже есть — не перезаписываем
    assert db.get_shop(shop["id"])["lat"] == pytest.approx(40.78)
    assert db.shop_location_from_tg(7199999, 40.0, 70.0) is None  # чужой Telegram — ничего


def test_go_link_logs_in_only_on_post(app, reg):
    req, shop = _approve(reg, 7100003)
    path = _go_path(reg, 7100003)
    c = app.test_client()
    page = c.get(path)
    assert page.status_code == 200 and 'method="post"' in page.get_data(as_text=True)
    with c.session_transaction() as s:
        assert "shop_id" not in s  # предпросмотр ссылки (GET) не входит
    r = c.post(path)
    assert r.status_code == 302
    with c.session_transaction() as s:
        assert s["shop_id"] == shop["id"] and s["role"] == "shop"
    bad = app.test_client().post("/go/not-a-real-key")
    assert bad.status_code == 200 and "/login" in bad.get_data(as_text=True)


def test_go_link_expires(app, reg):
    req, _ = _approve(reg, 7100004)
    path = _go_path(reg, 7100004)
    with sqlite3.connect(db.DB_PATH) as conn:
        conn.execute("UPDATE registration_requests SET go_until='2000-01-01 00:00:00' WHERE id=?", (req["id"],))
        conn.commit()
    c = app.test_client()
    c.post(path)
    with c.session_transaction() as s:
        assert "shop_id" not in s


def test_site_enters_panel_once(app, reg):
    req, shop = _approve(reg, 7100005)
    c = app.test_client()
    r = c.post("/api/register/enter", json={"t": req["token"]})
    assert r.status_code == 200 and r.get_json()["ok"]
    with c.session_transaction() as s:
        assert s["shop_id"] == shop["id"]
    again = app.test_client().post("/api/register/enter", json={"t": req["token"]})
    assert again.status_code == 403  # второй раз (другое устройство) — только по паролю


def test_site_enter_needs_approved(app, reg):
    req = _new_req()
    assert app.test_client().post("/api/register/enter", json={"t": req["token"]}).status_code == 404
    assert app.test_client().post("/api/register/enter", json={"t": "nope"}).status_code == 404


def test_stalled_registration_reported_once(app, reg):
    req = _new_req()
    bound = _new_req(tg_id=7100006)
    with sqlite3.connect(db.DB_PATH) as conn:
        conn.execute("UPDATE registration_requests SET created_at=datetime('now','localtime','-15 minutes') "
                     "WHERE id IN (?, ?)", (req["id"], bound["id"]))
        conn.commit()
    reg.sent.clear()
    assert reg.reg_notify_stalled() >= 2
    texts = [p["text"] for m, p in reg.sent if p["chat_id"] == 999]
    assert any(f"№{req['id']}" in t and "не открыл" in t and req["phone"] in t for t in texts)
    assert any(f"№{bound['id']}" in t and "номер не отправил" in t for t in texts)
    reg.sent.clear()
    assert reg.reg_notify_stalled() == 0


def test_fresh_registration_not_reported(app, reg):
    req = _new_req()
    assert all(r["id"] != req["id"] for r in db.stalled_registrations(10))
