"""Карта точек OilBook и отзывы: только свой реальный визит и только 7 дней,
один визит — один отзыв, 1–3 ⭐ — уведомление владельцу, взвешенный рейтинг,
своя точка первой, бета/всем/выкл, скрыть с карты, ответ владельца,
скрыть отзыв — только админ, сотрудник не видит отзывы."""
import hashlib
import hmac
import json
import sqlite3
import time
import urllib.parse
from datetime import datetime, timedelta

import pytest

import database as db

PW = "Zx9-points-map"
TG_A = 881000111
TG_B = 881000222
OIL = {"key": "fluid_0", "name": "Моторное масло", "brand": "MITANOL 5W-30", "unit_price": 80000, "qty": 4,
       "total": 320000, "cost_price": 60000}


def _q(sql, *a):
    with sqlite3.connect(db.DB_PATH) as c:
        c.row_factory = sqlite3.Row
        r = c.execute(sql, a)
        c.commit()
        return [dict(x) for x in r.fetchall()]


def _shop(name, lat, lon, beta=True, role="shop", parent=None):
    s = db.create_shop("pt_" + name, PW, name, lat=lat, lon=lon, role=role)
    sid = s["id"]
    _q("UPDATE shops SET is_beta=?, parent_shop_id=? WHERE id=?", 1 if beta else 0, parent, sid)
    return sid


def _visit(shop_id, plate, tg, name="Азиз Каримов", days_ago=0, created_h=2):
    ex = _q("SELECT id FROM clients WHERE shop_id=? AND telegram_id=?", shop_id, tg) if tg else []
    if ex:
        cl = ex[0]["id"]
    else:
        cl = db.get_or_create_client(shop_id, name, None)
        cl = cl["id"] if isinstance(cl, dict) else cl
        if tg:
            _q("UPDATE clients SET telegram_id=? WHERE id=?", tg, cl)
    car = db.create_or_update_car(shop_id, plate, cl, "Chevrolet", "Cobalt")
    car = car["id"] if isinstance(car, dict) else car
    db.add_oil_change(car, 70000, "", "", True, 0, 3, items=[OIL])
    oc = _q("SELECT id FROM oil_changes WHERE car_id=? ORDER BY id DESC LIMIT 1", car)[0]["id"]
    when = datetime.now() - timedelta(days=days_ago, hours=created_h)
    _q("UPDATE oil_changes SET change_date=?, created_at=? WHERE id=?",
       when.strftime("%Y-%m-%d"), when.strftime("%Y-%m-%d %H:%M:%S"), oc)
    return oc


def _init_data(tg_id):
    import webapp
    user = json.dumps({"id": tg_id, "first_name": "Test"})
    data = {"auth_date": str(int(time.time())), "user": user}
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", webapp.BOT_TOKEN.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return {"X-Telegram-Init-Data": urllib.parse.urlencode(data)}


@pytest.fixture(scope="module")
def w():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    db.set_feature_mode("points_map", "beta")
    a = _shop("Moy Markazi", 40.7821, 72.3442)
    b = _shop("AutoOil", 40.7930, 72.3610)
    br = _shop("Moy Filial", 40.7712, 72.3301, role="branch", parent=a)
    far = _shop("Far Away", 41.3111, 69.2797)                  # Ташкент
    real = _shop("Not Beta", 40.7800, 72.3400, beta=False)     # не пробная — в бете не видна
    nolok = _shop("No Location", None, None)
    oc_a = _visit(a, "01A111AA", TG_A)
    oc_old = _visit(a, "01A222AA", TG_A, days_ago=9)
    oc_b = _visit(b, "01B333BB", TG_B, name="Шерзод")
    _q("UPDATE shops SET notify_telegram_id='5551111' WHERE id=?", a)
    db.create_shop_employee(a, "pt_emp", PW, full_name="Jasur")
    return {"webapp": webapp, "a": a, "b": b, "br": br, "far": far, "real": real, "nolok": nolok,
            "oc_a": oc_a, "oc_old": oc_old, "oc_b": oc_b}


def _panel(w, sid, emp=False):
    webapp = w["webapp"]
    c = webapp.app.test_client()
    with c.session_transaction() as s:
        if emp:
            e = db.get_active_employee("pt_emp", sid)
            s["shop_id"], s["role"], s["username"], s["is_employee"] = sid, "shop", "pt_emp", True
            s["pwf"] = webapp._pw_fingerprint(e.get("password_hash"))
        else:
            shop = db.get_shop(sid)
            s["shop_id"], s["role"], s["username"], s["is_employee"] = sid, shop["role"], shop["username"], False
            s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def test_feature_registered_beta_by_default():
    import features
    assert features.FEATURES["points_map"]["default"] == "beta"


def test_visible_only_beta_with_location(w):
    import points
    ids = {s["id"] for s in points.visible_shops()}
    assert {w["a"], w["b"], w["br"], w["far"]} <= ids
    assert w["real"] not in ids and w["nolok"] not in ids


def test_only_own_visit_and_once(w):
    import points
    assert points.save_review(TG_B, w["oc_a"], 5)["error"] == "not_yours"       # чужой визит
    assert points.save_review(TG_A, w["oc_old"], 5)["error"] == "too_late"      # 9 дней назад
    assert points.save_review(TG_A, w["oc_a"], 7)["error"] == "rating"
    r = points.save_review(TG_A, w["oc_a"], 5, ["fast", "rude", "fast", "hack"], "  Отлично   всё  ")
    assert r["ok"] and r["tags"] == ["fast"] and not r["low_alert"]
    # тот же визит ещё раз — обновление, а не второй отзыв
    r2 = points.save_review(TG_A, w["oc_a"], 2, ["slow", "fast"])
    assert r2["ok"] and r2["review_id"] == r["review_id"] and r2["low_alert"] and r2["tags"] == ["slow"]
    rows = _q("SELECT * FROM reviews WHERE oil_change_id=?", w["oc_a"])
    assert len(rows) == 1 and rows[0]["rating"] == 2 and rows[0]["comment"] == "Отлично всё"
    assert rows[0]["author"] == "Азиз К." and rows[0]["car_label"] == "Chevrolet Cobalt"
    points.save_review(TG_A, w["oc_a"], 5, ["fast"])


def test_walkin_sale_cannot_be_rated(w):
    import points
    oc = _visit(w["a"], db.WALKIN_PLATE, TG_A)
    assert points.save_review(TG_A, oc, 5)["error"] == "not_yours"


def test_bayes_many_good_beats_few_perfect():
    import points
    few = {"n": 2, "sum": 10}
    many = {"n": 200, "sum": 960}          # 4.8
    assert points.bayes(many, 4.5) > points.bayes(few, 4.5)


def test_top_badge_rule():
    import points
    assert points.is_top({"n90": 30, "sum90": 30 * 4.8})
    assert not points.is_top({"n90": 29, "sum90": 29 * 5})
    assert not points.is_top({"n90": 40, "sum90": 40 * 4.6})


def test_api_points_mine_first_and_no_private_data(w):
    c = w["webapp"].app.test_client()
    d = c.get("/api/m/points?lat=40.7935&lon=72.3605", headers=_init_data(TG_A)).get_json()
    assert d["ok"]
    pts = d["points"]
    assert pts[0]["id"] == w["a"] and pts[0]["mine"]              # своя — первой, хотя AutoOil ближе
    by = {p["id"]: p for p in pts}
    assert by[w["b"]]["km"] < 1 and by[w["far"]]["km"] > 200
    flat = json.dumps(d, ensure_ascii=False)
    for bad in ("password", "cost_price", "notify_telegram_id", "01A111AA", "anpr_token", "username"):
        assert bad not in flat
    # без координат — тоже работает
    d2 = c.get("/api/m/points", headers=_init_data(TG_A)).get_json()
    assert d2["ok"] and all(p["km"] is None for p in d2["points"])


def test_api_requires_telegram(w):
    c = w["webapp"].app.test_client()
    assert c.get("/api/m/points").status_code == 401
    assert c.post("/api/m/review", json={"oc_id": w["oc_b"], "rating": 5}).status_code == 401


def test_api_point_detail_and_review_flow(w, monkeypatch):
    import points_routes
    sent = []
    monkeypatch.setattr(points_routes, "_send_telegram_message", lambda chat, text: sent.append((chat, text)) or True)
    c = w["webapp"].app.test_client()
    h = _init_data(TG_B)
    pend = c.get("/api/m/garage", headers=h).get_json()
    assert pend["points_on"] and [p["oc_id"] for p in pend["pending_reviews"]] == [w["oc_b"]]
    r = c.post("/api/m/review", json={"oc_id": w["oc_b"], "rating": 1, "tags": ["rude"], "comment": "долго"}, headers=h)
    assert r.get_json()["ok"] and r.get_json()["low"]
    assert not sent                                   # у AutoOil нет Telegram владельца — некому
    # повтор от чужого — нельзя
    r = c.post("/api/m/review", json={"oc_id": w["oc_b"], "rating": 5}, headers=_init_data(TG_A))
    assert r.status_code == 404
    d = c.get(f"/api/m/point/{w['b']}", headers=h).get_json()["point"]
    assert d["n"] == 1 and d["rating"] == 1.0 and d["reviews"][0]["comment"] == "долго"
    assert d["reviews"][0]["author"] == "Шерзод" and "tg_id" not in d["reviews"][0]
    assert c.get(f"/api/m/point/{w['real']}", headers=h).status_code == 404   # не на карте
    assert c.get("/api/m/garage", headers=h).get_json()["pending_reviews"] == []


def test_low_rating_alerts_owner_and_head(w, monkeypatch):
    import points_routes
    sent = []
    monkeypatch.setattr(points_routes, "_send_telegram_message", lambda chat, text: sent.append((chat, text)) or True)
    oc = _visit(w["br"], "01F555FF", TG_A, name="Дилноза")
    _q("UPDATE shops SET notify_telegram_id='5552222' WHERE id=?", w["br"])
    c = w["webapp"].app.test_client()
    r = c.post("/api/m/review", json={"oc_id": oc, "rating": 3, "tags": ["slow"]}, headers=_init_data(TG_A))
    assert r.get_json()["ok"]
    assert {x[0] for x in sent} == {"5552222", "5551111"}      # филиал и главная
    assert "01F555FF" in sent[0][1] and "Долго ждал" in sent[0][1]


def test_bot_asks_once_after_an_hour(w):
    import points
    fresh = _visit(w["a"], "01A777AA", TG_A, created_h=0)       # только что — рано
    ready = _visit(w["a"], "01A888AA", TG_A, created_h=2)
    due = {x["oc_id"] for x in points.due_asks()}
    assert ready in due and fresh not in due and w["oc_a"] not in due   # уже оценён — не спрашиваем
    points.mark_asked(ready, TG_A)
    assert ready not in {x["oc_id"] for x in points.due_asks()}


def test_bot_star_button_saves(w, monkeypatch):
    import asyncio
    import bot
    oc = _visit(w["a"], "01A999AA", TG_A, created_h=2)
    monkeypatch.setattr(bot, "webapp_notify_low", lambda res: None)
    answered, edited = [], []

    class Q:
        data = f"rv:{oc}:4"
        from_user = type("U", (), {"id": TG_A})()

        async def answer(self, text=None, show_alert=False):
            answered.append(text)

        async def edit_message_text(self, text, reply_markup=None):
            edited.append(text)

    upd = type("Upd", (), {"callback_query": Q()})()
    asyncio.run(bot.review_button_callback(upd, None))
    assert _q("SELECT rating FROM reviews WHERE oil_change_id=?", oc)[0]["rating"] == 4
    assert answered == ["⭐⭐⭐⭐"] and edited


def test_panel_reviews_reply_and_map_toggle(w):
    c = _panel(w, w["a"])
    d = c.get("/api/my_shop/reviews").get_json()
    assert d["enabled"] and {s["shop_id"] for s in d["shops"]} == {w["a"], w["br"]}
    rid = next(s for s in d["shops"] if s["shop_id"] == w["a"])["reviews"][0]["id"]
    assert c.post(f"/api/my_shop/reviews/{rid}/reply", json={"text": "Спасибо!"}).get_json()["ok"]
    assert _q("SELECT reply FROM reviews WHERE id=?", rid)[0]["reply"] == "Спасибо!"
    # чужой отзыв (AutoOil) — нельзя
    other = _q("SELECT id FROM reviews WHERE shop_id=?", w["b"])[0]["id"]
    assert c.post(f"/api/my_shop/reviews/{other}/reply", json={"text": "x"}).status_code == 404
    # филиал не отвечает за главную
    rb = _panel(w, w["br"])
    assert rb.post(f"/api/my_shop/reviews/{rid}/reply", json={"text": "x"}).status_code == 404
    # скрыть точку с карты
    assert c.post(f"/api/my_shop/{w['br']}/map", json={"on": False}).get_json()["ok"]
    import points
    assert w["br"] not in {s["id"] for s in points.visible_shops()}
    assert rb.post(f"/api/my_shop/{w['a']}/map", json={"on": False}).status_code == 403
    c.post(f"/api/my_shop/{w['br']}/map", json={"on": True})


def test_employee_blocked(w):
    c = _panel(w, w["a"], emp=True)
    assert c.get("/api/my_shop/reviews").status_code in (302, 403)


def test_owner_cannot_delete_admin_can_hide(w):
    import points
    rid = _q("SELECT id FROM reviews WHERE shop_id=?", w["b"])[0]["id"]
    assert points.admin_hide(rid, True)
    assert points.point_detail(w["b"])["n"] == 0
    points.admin_hide(rid, False)
    c = _panel(w, w["b"])
    assert c.post(f"/api/admin/reviews/{rid}/hide", json={"hidden": True}).status_code in (302, 401, 403)


def test_modes_off_and_all(w):
    import points
    db.set_feature_mode("points_map", "off")
    assert points.visible_shops() == [] and not points.client_enabled(TG_A)
    c = w["webapp"].app.test_client()
    assert c.get("/api/m/points", headers=_init_data(TG_A)).status_code == 404
    db.set_feature_mode("points_map", "all")
    ids = {s["id"] for s in points.visible_shops()}
    assert w["real"] in ids
    _q("UPDATE shops SET is_demo=1 WHERE id=?", w["far"])
    assert w["far"] not in {s["id"] for s in points.visible_shops()}   # демо-аккаунты всем не показываем
    _q("UPDATE shops SET is_demo=0 WHERE id=?", w["far"])
    db.set_feature_mode("points_map", "beta")


def test_demo_seed_points_only_demo(w):
    import demo_seed
    info = demo_seed.create_demo_shop(username="pt_demo_head", password=PW)
    _q("UPDATE shops SET is_demo=1, lat=NULL, lon=NULL WHERE id=?", info["id"])
    n = demo_seed.seed_points([info["id"], w["b"]])
    assert n > 0
    sh = db.get_shop(info["id"])
    assert sh["lat"] and sh["lon"]
    assert all(r["tg_id"] < 0 for r in _q("SELECT tg_id FROM reviews WHERE shop_id=?", info["id"]))
    assert len(_q("SELECT id FROM reviews WHERE shop_id=?", w["b"])) == 1        # реальная точка не тронута


def test_miniapp_page_has_points_tab():
    import webapp
    c = webapp.app.test_client()
    html = c.get("/m").get_data(as_text=True)
    assert "/static/m_points.js" in html and "nav-points" in html and '"pt_tab"' in html


def test_garage_ios_flag_admin_and_beta(w, monkeypatch):
    import webapp
    db.set_feature_mode("garage_ios", "off")
    assert not webapp._garage_ios_on(TG_A)
    db.set_feature_mode("garage_ios", "beta")
    assert webapp._garage_ios_on(TG_A)                      # клиент пробной точки
    monkeypatch.setattr(webapp, "ADMIN_TELEGRAM_ID", "4242")
    assert webapp._garage_ios_on(4242)                      # админ — всегда
    c = webapp.app.test_client()
    g = c.get("/api/m/garage", headers=_init_data(TG_A)).get_json()
    assert g["garage_ios"] and "rating" in (g["cars"][0].get("shop_brief") or {})
    html = c.get("/m").get_data(as_text=True)
    assert "/static/m_garage.js" in html and '"gi_book_v"' in html
