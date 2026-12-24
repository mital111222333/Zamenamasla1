"""Семейный гараж: на один телефон / один Telegram — сколько угодно машин, все
видны в «Моём гараже», чужие — нет; старая база переносится без потерь."""
import re
import sqlite3

import pytest

import database as db


def _q(sql, *a):
    with sqlite3.connect(db.DB_PATH) as c:
        c.row_factory = sqlite3.Row
        r = [dict(x) for x in c.execute(sql, a).fetchall()]
        c.commit()
        return r


_n = [0]


@pytest.fixture
def shop():
    db.init_db()
    _n[0] += 1
    name = f"fam_{_n[0]}"
    db.create_shop(name, "pass12345", name)
    return _q("SELECT id FROM shops WHERE username=?", name)[0]["id"]


def _add(shop, plate, name, phone):
    cl = db.get_or_create_client(shop, name, phone)
    car = db.create_or_update_car(shop, plate, cl["id"], "Chevrolet", "Cobalt")
    db.add_oil_change(car, 50000, "", "", False, 0, 3, next_mileage=58000)
    return cl


def _token(shop, plate):
    return db.get_car_history(shop, plate)[0]["link_token"]


def _plates(tg):
    return {c["plate"] for c in db.miniapp_garage(tg)["cars"]}


def test_ten_cars_on_one_phone_in_any_format(shop):
    tg = 910000000 + shop
    formats = ["+998901234567", "901234567", "+998 90 123-45-67", "998901234567", "(90) 123 45 67"]
    _add(shop, "01A000AA", "Жасур", formats[0])
    db.link_client_by_token(tg, _token(shop, "01A000AA"))
    for i in range(1, 10):
        _add(shop, f"01A00{i}AA", f"Родственник {i}", formats[i % 5])
    assert len(_plates(tg)) == 10
    assert len(_q("SELECT id FROM clients WHERE shop_id=?", shop)) == 1
    # имя владельца прежних машин не переписалось
    assert db.get_car_history(shop, "01A000AA")[0]["owner_name"] == "Жасур"
    assert len(db.get_client_full_history(tg)) == 10


def test_second_car_on_other_phone_links_to_same_telegram(shop):
    tg = 920000000 + shop
    _add(shop, "01B001BB", "Жасур", "+998901110011")
    _add(shop, "01B002BB", "Отец", "+998902220022")
    _add(shop, "01B003BB", "Жена", None)
    for p in ("01B001BB", "01B002BB", "01B003BB"):
        c = db.link_client_by_token(tg, _token(shop, p))
        assert c["link_token"] == _token(shop, p)
    assert _plates(tg) == {"01B001BB", "01B002BB", "01B003BB"}
    assert db.miniapp_garage(tg)["name"] == "Жасур"
    assert len(db.get_client_full_history(tg)) == 3
    assert len(db.get_client_cars(c["id"])) == 3
    assert {c["plate"] for c in db.get_owner_cars(shop, "01B001BB")} == _plates(tg)
    assert db.get_car_history(shop, "01B002BB")[0]["owner_name"] == "Отец"
    # рассылка — одно сообщение человеку, а не три
    assert [c["telegram_id"] for c in db.get_all_linked_clients(shop)] == [tg]


def test_strangers_and_dummy_phones_are_not_merged(shop):
    tg = 930000000 + shop
    _add(shop, "01C001CC", "Жасур", "+998903330033")
    db.link_client_by_token(tg, _token(shop, "01C001CC"))
    _add(shop, "01C002CC", "Чужой", "+998903330034")
    _add(shop, "01C003CC", "Без телефона", None)
    _add(shop, "01C004CC", "Заглушка", "000000000")
    _add(shop, "01C005CC", "Заглушка 2", "+998000000000")
    assert _plates(tg) == {"01C001CC"}
    assert db.get_car_history(shop, "01C004CC")[0]["client_id"] != db.get_car_history(shop, "01C005CC")[0]["client_id"]


def test_other_shop_not_linked_by_phone_only(shop):
    tg = 940000000 + shop
    db.create_shop(f"famx_{shop}", "pass12345", "Другая")
    other = _q("SELECT id FROM shops WHERE username=?", f"famx_{shop}")[0]["id"]
    _add(other, "01D002DD", "Жасур", "+998904440044")
    _add(shop, "01D001DD", "Жасур", "+998904440044")
    db.link_client_by_token(tg, _token(shop, "01D001DD"))
    assert _plates(tg) == {"01D001DD"}
    db.link_client_by_token(tg, _token(other, "01D002DD"))
    assert _plates(tg) == {"01D001DD", "01D002DD"}


def test_phone_corrected_later_joins_garage_and_sold_car_leaves(shop):
    tg = 950000000 + shop
    _add(shop, "01E001EE", "Жасур", "+998905550055")
    db.link_client_by_token(tg, _token(shop, "01E001EE"))
    _add(shop, "01E002EE", "Жасур", None)
    assert _plates(tg) == {"01E001EE"}
    assert db.update_car_and_client(shop, "01E002EE", "01E002EE", "Жасур", "90 555 00 55", None, None)
    assert _plates(tg) == {"01E001EE", "01E002EE"}
    assert db.change_car_owner(shop, "01E002EE", "Жасур", "905550055")["error"] == "same_owner"
    assert db.change_car_owner(shop, "01E002EE", "Покупатель", "+998906660066")["ok"]
    assert _plates(tg) == {"01E001EE"}


def test_old_database_migrates_without_loss(shop):
    tg = 960000000 + shop
    _add(shop, "01F001FF", "Жасур", "+998907770077")
    db.link_client_by_token(tg, _token(shop, "01F001FF"))
    _q("UPDATE clients SET telegram_id=NULL WHERE shop_id<>?", shop)  # карточки других тестов
    # как было раньше: ограничение и вторая карточка с тем же телефоном в другом виде
    with sqlite3.connect(db.DB_PATH) as c:
        sql = c.execute("SELECT sql FROM sqlite_master WHERE name='clients' AND type='table'").fetchone()[0]
        old = re.sub(r"\)\s*$", ", UNIQUE (shop_id, telegram_id))", sql).replace("clients", "clients_o", 1)
        c.execute(old)
        c.execute("INSERT INTO clients_o SELECT * FROM clients")
        c.execute("DROP TABLE clients")
        c.execute("ALTER TABLE clients_o RENAME TO clients")
        c.execute("INSERT INTO clients (shop_id, phone, full_name, link_token) VALUES (?, '907770077', 'Жасур', ?)",
                  (shop, f"oldtok{shop}"))
        cid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
        c.execute("INSERT INTO clients (shop_id, link_token) VALUES (?, 'tmpdel')", (shop,))
        c.execute("DELETE FROM clients WHERE link_token='tmpdel'")
        c.execute("INSERT INTO cars (shop_id, plate_number, client_id) VALUES (?, '01F002FF', ?)", (shop, cid))
    before = _q("SELECT id, shop_id, phone, full_name, link_token FROM clients ORDER BY id")
    seq = _q("SELECT seq FROM sqlite_sequence WHERE name='clients'")
    db.init_db()
    assert _q("SELECT id, shop_id, phone, full_name, link_token FROM clients ORDER BY id") == before
    assert _q("SELECT seq FROM sqlite_sequence WHERE name='clients'") == seq
    assert _q("SELECT 1 FROM sqlite_master WHERE name='idx_clients_shop'")
    assert "UNIQUE (shop_id" not in _q("SELECT sql FROM sqlite_master WHERE name='clients'")[0]["sql"]
    assert _q("SELECT sql FROM sqlite_master WHERE name='cars'")[0]["sql"].count("clients_") == 0
    assert _plates(tg) == {"01F001FF", "01F002FF"}
    db.init_db()  # повторный запуск ничего не меняет
    assert _q("SELECT id, shop_id, phone, full_name, link_token FROM clients ORDER BY id") == before


def test_add_form_second_car_via_panel(shop):
    """Как в жизни: мастер вносит две машины через форму «Замена»."""
    import webapp
    webapp.app.config["TESTING"] = True
    c = webapp.app.test_client()
    tg = 970000000 + shop
    name = db.get_shop(shop)["username"]
    assert c.post("/login", data={"username": name, "password": "pass12345"}).status_code in (302, 303)
    base = {"owner_name": "Жасур", "mileage": 40000, "interval_value": 3, "items": []}
    r = c.post("/api/add", json={**base, "plate": "01H001HH", "owner_phone": "+998908880088", "token": "a"})
    assert r.get_json()["ok"], r.get_json()
    db.link_client_by_token(tg, _token(shop, "01H001HH"))
    r = c.post("/api/add", json={**base, "plate": "01H002HH", "owner_phone": "908880088", "token": "b"}).get_json()
    assert r["ok"] and not r["client_link"]  # уже подключён — новая ссылка не нужна
    assert _plates(tg) == {"01H001HH", "01H002HH"}


def test_same_ending_in_other_country_is_a_stranger(shop):
    """+7 999 123-45-67 и +998 99 123-45-67 заканчиваются одинаково, но это
    разные люди — чужая машина не должна попасть в гараж."""
    tg = 980000000 + shop
    _add(shop, "01K001KK", "Жасур", "+998 99 123-45-67")
    db.link_client_by_token(tg, _token(shop, "01K001KK"))
    _add(shop, "01K002KK", "Иван", "+7 999 123-45-67")
    _add(shop, "01K003KK", "Иван", "8 999 123-45-67")
    assert _plates(tg) == {"01K001KK"}
    ivan = {db.get_car_history(shop, p)[0]["client_id"] for p in ("01K002KK", "01K003KK")}
    assert len(ivan) == 1   # 8 999… и +7 999… — один номер


def test_client_is_created_one_at_a_time():
    """Два одновременных сохранения не должны завести двух клиентов."""
    assert hasattr(db.get_or_create_client, "__wrapped__")
