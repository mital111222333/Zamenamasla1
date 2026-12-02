"""Дашборд админки (/api/admin/dashboard): работает и не отдаёт коммерческие
данные точек (соглашение docs/foydalanish_shartlari_uz.md, разделы 5.2–5.3)."""
import sqlite3

import pytest

import database as db

PW = "Zx9-mountain-oil"
# поля про конкретную точку, которые админ видеть может (аккаунт, подписка, активность)
ROW_KEYS = {"id", "name", "phone", "status", "days_left", "monthly", "has_tg", "idle", "last"}
FEED_KEYS = {"at", "type", "name", "shop_id", "amount", "kind", "months", "method", "city", "source"}
FORBIDDEN = {"client_count", "clients", "revenue", "purchase_price", "sale_price", "profit", "cost", "eskiz_password",
             "password_hash", "password_plain"}


@pytest.fixture(scope="module")
def app():
    import webapp
    db.init_db()
    webapp.app.config["TESTING"] = True
    return webapp.app


@pytest.fixture(autouse=True)
def _limits():
    import security
    import webapp
    security.rate_reset()
    webapp._login_fails.clear()


def _admin_client(app):
    with sqlite3.connect(db.DB_PATH) as c:
        aid, name = c.execute("SELECT id, username FROM shops WHERE role='admin' LIMIT 1").fetchone()
    db.reset_shop_password(aid, PW)
    cl = app.test_client()
    assert cl.post("/login", data={"username": name, "password": PW}).status_code == 302
    return cl


def _keys(obj, out=None):
    out = set() if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(k)
            _keys(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _keys(v, out)
    return out


def test_dashboard_requires_admin(app):
    r = app.test_client().get("/api/admin/dashboard")
    assert r.status_code in (302, 401, 403)


@pytest.mark.parametrize("days", [7, 30, 90, 365, 12345])
def test_dashboard_works(app, days):
    if not db.find_shop_by_username("dash_shop_1"):
        db.create_shop("dash_shop_1", PW, shop_name="dash_shop_1")
    d = _admin_client(app).get(f"/api/admin/dashboard?days={days}").get_json()
    assert d["ok"]
    assert d["days"] in (7, 30, 90, 365)
    for k in ("shops", "health", "activity", "money", "statuses", "funnel", "sources", "attention", "feed"):
        assert k in d


def test_dashboard_has_no_business_data(app):
    d = _admin_client(app).get("/api/admin/dashboard").get_json()
    leaked = FORBIDDEN & _keys(d)
    assert not leaked, f"дашборд отдаёт данные точки: {leaked}"
    a = d["attention"]
    for row in a["expiring"] + a["at_risk"] + a["trials_ending"]:
        assert set(row) <= ROW_KEYS, set(row) - ROW_KEYS
    for e in d["feed"]:
        assert set(e) <= FEED_KEYS, set(e) - FEED_KEYS


def test_network_volume_hidden_below_min_shops(monkeypatch):
    """Общее число замен по сети — только если работали не меньше ADMIN_MIN_SHOPS точек."""
    import admin_dashboard
    monkeypatch.setattr(db, "ADMIN_MIN_SHOPS", 10 ** 6)
    assert admin_dashboard.build(30)["network"] is None
