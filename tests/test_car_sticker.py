"""Наклейка в машину 120×80 мм: данные, доступ, отсутствие цен и защита QR."""
import asyncio
import re
from types import SimpleNamespace

import pytest

import database as db

PW = "Zx9-car-sticker"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import demo_seed
    import webapp
    webapp.app.config["TESTING"] = True
    old_bot, webapp.BOT_USERNAME = webapp.BOT_USERNAME, "OilBookTestBot"
    shop = demo_seed.create_demo_shop(username="st_shop", password=PW)
    yield {"webapp": webapp, "sid": shop["id"]}
    webapp.BOT_USERNAME = old_bot


def _client(env, sid):
    c, shop = env["webapp"].app.test_client(), db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = shop["id"], shop["role"], shop["username"], False
        s["pwf"] = env["webapp"]._pw_fingerprint(shop.get("password_hash"))
    return c


def _oil(env):
    p = next(x for x in db.list_products(env["sid"]) if x["category"] == "fluid_0")
    return p, [{"key": "fluid_0", "name": "Oil", "brand": p["name"], "product_id": p["id"], "unit_price": 55000,
                "qty": 4, "total": 220000},
               {"key": "labor", "name": "Работа", "unit_price": 30000, "qty": 1, "total": 30000}]


def _add(c, items, token, **kw):
    r = c.post("/api/add", json={"plate": "01S123TK", "owner_name": "Olim", "mileage": 142500, "next_mileage": 150500,
                                 "items": items, "cash_amount": 250000, "token": token, **kw}).get_json()
    assert r["ok"], r
    return r["oc_id"]


def test_sticker_has_everything_but_money(env):
    c = _client(env, env["sid"])
    _, items = _oil(env)
    oc = _add(c, items, "st-1")
    r = c.get(f"/print/sticker/{oc}")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "no-store" in r.headers["Cache-Control"]
    body = html.split("<body>")[1]
    assert "150 500" in body and "142 500" in body and "S 123 TK" in body and 'class="reg">01<' in body
    px = int(re.search(r"\.qr { width: (\d+)px", html).group(1))
    assert 130 <= px <= 148      # QR крупный: не мельче 16 мм
    assert "OilBook.uz" in body and 'class="qr"' in body and 'class="shop' in body
    text = re.sub(r"<svg.*?</svg>", "", body, flags=re.S)
    assert "250 000" not in text and "250000" not in text
    # срок замены не указан — наклейка всё равно печатается
    oc2 = _add(c, items, "st-2", next_mileage=None, mileage=143000)
    assert "143 000" in c.get(f"/print/sticker/{oc2}").get_data(as_text=True)


def test_sticker_access(env):
    c = _client(env, env["sid"])
    pid, items = _oil(env)
    oc = _add(c, items, "st-3")
    assert c.get("/print/sticker/999999").status_code == 404
    other = db.create_shop("st_other", "Zx9-st-other", "Other")
    other = other["id"] if isinstance(other, dict) else other
    assert _client(env, other).get(f"/print/sticker/{oc}").status_code == 404
    w = db.add_walkin(env["sid"], "sale", [{"key": "fluid_0", "name": "Oil", "brand": "Oil", "unit_price": 1000, "qty": 1,
                                            "total": 1000}], cash_amount=1000, card_amount=0)
    assert c.get(f"/print/sticker/{w}").status_code == 404
    assert 'id="svSticker"' in c.get("/").get_data(as_text=True)
    db.set_feature_mode("car_sticker", "off")
    try:
        assert c.get(f"/print/sticker/{oc}").status_code == 404
        assert 'id="svSticker"' not in c.get("/").get_data(as_text=True)
    finally:
        db.set_feature_mode("car_sticker", "all")


def test_sticker_qr_does_not_give_car_to_stranger(env, monkeypatch):
    import bot

    async def no_intro(*a, **kw):
        return None
    monkeypatch.setattr(bot, "send_app_intro", no_intro)
    c = _client(env, env["sid"])
    _, items = _oil(env)
    oc = _add(c, items, "st-4")
    with db.get_conn() as conn:
        row = conn.execute("""SELECT cl.id, cl.link_token FROM oil_changes o JOIN cars c ON c.id=o.car_id
                              JOIN clients cl ON cl.id=c.client_id WHERE o.id=?""", (oc,)).fetchone()

    def scan(uid):
        said = []

        async def reply_text(text, **kw):
            said.append(text)
        user = SimpleNamespace(id=uid, username="u", first_name="U", full_name="U U", language_code="uz")
        upd = SimpleNamespace(effective_user=user, effective_chat=SimpleNamespace(id=uid),
                              message=SimpleNamespace(reply_text=reply_text))
        asyncio.run(bot.start(upd, SimpleNamespace(args=["st_" + row["link_token"]], bot=None)))
        with db.get_conn() as conn:
            return str(conn.execute("SELECT telegram_id FROM clients WHERE id=?", (row["id"],)).fetchone()[0]), said

    assert len("st_" + row["link_token"]) <= 64      # предел Telegram для ссылки
    assert scan(770001)[0] == "770001"               # владелец привязался
    tg, said = scan(770002)                          # посторонний — нет
    assert tg == "770001" and "boshqa Telegram" in said[0]
    assert scan(770001)[0] == "770001"               # владелец сканирует снова
