"""Печать чека на принтер 80 мм (вариант D «Чек + талон»): чек своей точки,
талон «Следующая замена», без закупочных цен; выключенная функция и чужая
запись — 404; продажа без машины — чек без талона."""
import pytest

import database as db

PW = "Zx9-receipt-print"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    import demo_seed
    webapp.app.config["TESTING"] = True
    old_bot, webapp.BOT_USERNAME = webapp.BOT_USERNAME, "OilBookTestBot"
    db.set_feature_mode("add_steps", "all")
    db.set_feature_mode("receipt_print", "beta")
    beta = demo_seed.create_demo_shop(username="rp_beta", password=PW)
    other = db.create_shop("rp_plain", PW, shop_name="Plain Shop")
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET phone=?, address=? WHERE id=?",
                     ("+998 90 123 45 67", "Andijon sh., Bobur ko'ch. 12", beta["id"]))
        conn.commit()
    yield {"webapp": webapp, "sid": beta["id"], "other": other["id"]}
    webapp.BOT_USERNAME = old_bot
    db.set_feature_mode("add_steps", "beta")


def _client(env, sid):
    webapp = env["webapp"]
    c = webapp.app.test_client()
    shop = db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["username"], s["is_employee"] = shop["id"], shop["role"], shop["username"], False
        s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def _oil(env):
    p = next(x for x in db.list_products(env["sid"]) if x["category"] == "fluid_0")
    return p, [{"key": "fluid_0", "name": "Моторное масло", "brand": p["name"], "product_id": p["id"],
                "unit_price": 55000, "qty": 4, "total": 220000},
               {"key": "labor", "name": "Работа", "unit_price": 30000, "qty": 1, "total": 30000}]


def test_receipt_with_talon(env):
    c = _client(env, env["sid"])
    p, items = _oil(env)
    r = c.post("/api/add", json={"plate": "01R777RA", "owner_name": "Jasur", "mileage": 84500,
                                 "next_mileage": 92500, "interval_value": 3, "items": items,
                                 "cash_amount": 200000, "card_amount": 50000, "token": "rp-1"}).get_json()
    assert r["ok"] and r["oc_id"]
    html = c.get(f"/print/receipt/{r['oc_id']}").get_data(as_text=True)
    assert "01R777RA" in html and "84 500" in html and "92 500" in html
    assert p["name"] in html and "220 000" in html and "250 000" in html
    assert "Bobur ko&#39;ch. 12" in html and "+998 90 123 45 67" in html
    assert "@page" in html and "80mm" in html
    assert "cost_price" not in html
    # QR на бот — у клиента, ещё не подключённого к Telegram
    assert 'class="qr"' in html
    # новый вид: капля с пробегом, номер с кодом региона, что не меняли
    assert 'class="drop"' in html and 'class="reg">01<' in html and "R 777 RA" in html
    assert 'class="nd"' in html
    # первый визит — истории ещё нет
    assert html.count('class="hs"') == 0 and 'class="hs on"' in html


def test_history_only_before_this_visit(env):
    c = _client(env, env["sid"])
    _, items = _oil(env)
    ids = []
    for n, km in enumerate((50000, 58000, 66000, 74000, 82000)):
        r = c.post("/api/add", json={"plate": "01H123AB", "owner_name": "Olim", "mileage": km, "next_mileage": km + 8000,
                                     "items": items, "cash_amount": 250000, "token": f"rp-h{n}"}).get_json()
        assert r["ok"], r
        ids.append(r["oc_id"])
    with db.get_conn() as conn:
        for n, i in enumerate(ids):
            conn.execute("UPDATE oil_changes SET change_date=? WHERE id=?", (f"2026-0{n + 1}-10", i))
        conn.commit()
    last = c.get(f"/print/receipt/{ids[-1]}").get_data(as_text=True)
    assert last.count('class="hs"') == 3
    assert "50 000" not in last.split("rw")[0] and "10.02.2026" in last and "10.01.2026" not in last
    assert last.index("10.02.2026") < last.index("10.04.2026") < last.index('class="drop"')
    second = c.get(f"/print/receipt/{ids[1]}").get_data(as_text=True)
    assert second.count('class="hs"') == 1 and "66 000" in second and "74 000" not in second


def test_old_look_switch(env):
    c = _client(env, env["sid"])
    _, items = _oil(env)
    r = c.post("/api/add", json={"plate": "01R779RA", "owner_name": "Vali", "mileage": 1000, "next_mileage": 9000,
                                 "items": items, "cash_amount": 250000, "token": "rp-old"}).get_json()
    db.set_feature_mode("receipt_premium", "off")
    try:
        html = c.get(f"/print/receipt/{r['oc_id']}").get_data(as_text=True)
        assert 'class="box"' in html and 'class="drop"' not in html
    finally:
        db.set_feature_mode("receipt_premium", "all")


def test_plate_split():
    import print_receipt as pr
    assert pr._split_plate("01a123bc") == ("01", "A 123 BC")
    assert pr._split_plate("30 123 ABC") == ("30", "123 ABC")
    assert pr._split_plate("KG 123 XYZ") == ("", "KG 123 XYZ")


def test_fonts_served(env):
    c = _client(env, env["sid"])
    for f in ("onest", "unbounded"):
        for s in ("latin", "cyrillic"):
            assert c.get(f"/static/receipt/{f}-{s}.woff2").status_code == 200


def test_panel_has_print_button(env):
    c = _client(env, env["sid"])
    html = c.get("/").get_data(as_text=True)
    assert 'id="svPrint"' in html and "const RECEIPT_PRINT = true" in html


def test_off_and_foreign(env):
    c = _client(env, env["sid"])
    _, items = _oil(env)
    r = c.post("/api/add", json={"plate": "01R778RA", "owner_name": "Ali", "items": items,
                                 "cash_amount": 250000, "token": "rp-2"}).get_json()
    # чужая точка (и без беты) — не видит
    o = _client(env, env["other"])
    assert o.get(f"/print/receipt/{r['oc_id']}").status_code == 404
    # выключено у всех — 404 и у своей
    db.set_feature_mode("receipt_print", "off")
    try:
        assert c.get(f"/print/receipt/{r['oc_id']}").status_code == 404
        assert "const RECEIPT_PRINT = false" in c.get("/").get_data(as_text=True)
    finally:
        db.set_feature_mode("receipt_print", "beta")


def test_walkin_receipt_no_talon(env):
    c = _client(env, env["sid"])
    p, items = _oil(env)
    items = [dict(items[0], qty=1, total=55000, unit_price=55000)]
    r = c.post("/api/walkin", json={"kind": "sale", "items": items, "cash_amount": 55000,
                                    "card_amount": 0, "token": "rp-3"}).get_json()
    assert r["ok"]
    html = c.get(f"/print/receipt/{r['id']}").get_data(as_text=True)
    assert "55 000" in html and db.WALKIN_PLATE not in html
    assert 'class="box"' not in html and 'class="drop"' not in html and 'class="plate"' not in html
    assert 'class="nd"' not in html


def test_printer_guide_in_panel(env):
    import os
    c = _client(env, env["sid"])
    html = c.get("/").get_data(as_text=True)
    assert "function prnGuideBlock" in html and "RECEIPT_PRINT ? prnGuideBlock()" in html
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ("connect", "windows", "paper", "print", "kiosk"):
        for lang in ("uz", "ru"):
            assert os.path.exists(os.path.join(root, "static", "printer", f"{name}_{lang}.jpg"))
    assert c.get("/static/printer/print_uz.jpg").status_code == 200
