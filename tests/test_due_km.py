"""Сроки замены по дате И по пробегу — моторное масло и масло АКПП:
гараж клиента показывает оба срока, напоминание приходит и когда машина
доехала до нужного пробега раньше даты (пробег в день — по истории машины),
«уже поменял» переносит и пробег, а текст напоминания пишет, когда менять."""
import sqlite3
from datetime import datetime, timedelta

import pytest

import database as db

OIL = {"key": "fluid_0", "name": "Моторное масло", "brand": "MITANOL", "unit_price": 80000, "qty": 4, "total": 320000}
ATF = {"key": "fluid_1", "name": "АКПП", "brand": "ATF", "unit_price": 90000, "qty": 4, "total": 360000}
TG = 777000555


def _q(sql, *a):
    with sqlite3.connect(db.DB_PATH) as c:
        c.row_factory = sqlite3.Row
        r = c.execute(sql, a)
        c.commit()
        return [dict(x) for x in r.fetchall()]


def _ago(days):
    return (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")


def _last(car_id):
    return _q("SELECT * FROM oil_changes WHERE car_id=? ORDER BY id DESC LIMIT 1", car_id)[0]


@pytest.fixture(scope="module")
def shop():
    db.init_db()
    db.create_shop("u_due_km", "pass12345", "Due KM")
    return _q("SELECT id FROM shops WHERE username='u_due_km'")[0]["id"]


def _car(shop_id, plate, tg=None):
    cl = db.get_or_create_client(shop_id, "Akmal", None)
    cl = cl["id"] if isinstance(cl, dict) else cl
    if tg:
        _q("UPDATE clients SET telegram_id=? WHERE id=?", tg, cl)
    car = db.create_or_update_car(shop_id, plate, cl, "Chevrolet", "Malibu")
    return car["id"] if isinstance(car, dict) else car


def _two_visits(shop_id, plate, tg=None):
    """100 дней назад — 30 000 км; 50 дней назад — 40 000 км: масло (до 48 000)
    и АКПП (до 80 000). Ездит ≈ 200 км в день → сейчас ≈ 50 000 км."""
    car = _car(shop_id, plate, tg)
    db.add_oil_change(car, 30000, "", "", False, 0, 3, items=[OIL], next_mileage=38000)
    _q("UPDATE oil_changes SET change_date=? WHERE id=?", _ago(100), _last(car)["id"])
    db.add_oil_change(car, 40000, "", "", False, 0, 3, items=[OIL, ATF], next_mileage=48000,
                      atf={"interval_value": 6, "next_mileage": 80000})
    last = _last(car)
    nd = (datetime.now() + timedelta(days=40)).strftime("%Y-%m-%d")
    _q("UPDATE oil_changes SET change_date=?, next_change_date=? WHERE id=?", _ago(50), nd, last["id"])
    return car, _last(car)


def test_garage_shows_oil_and_atf_date_and_km(shop):
    _two_visits(shop, "01D100KM", TG)
    g = db.miniapp_garage(TG)
    c = next(x for x in g["cars"] if x["plate"] == "01D100KM")
    assert c["next_mileage"] == 48000 and c["next_date"]
    assert c["est_km"] == 50000 and c["km_left"] == -2000       # по пробегу уже пора
    assert c["oil_ratio"] >= 1
    a = c["atf"]
    assert a["next_mileage"] == 80000 and a["next_date"] and a["days_left"] > 100
    assert a["km_left"] == 30000 and 0 < a["ratio"] < 1


def test_reminder_by_mileage_before_date(shop):
    car, rec = _two_visits(shop, "01D200KM")
    assert rec["next_change_date"] > datetime.now().strftime("%Y-%m-%d")   # по дате ещё рано
    due = {r["id"]: r for r in db.get_due_reminders()}
    assert rec["id"] in due
    assert due[rec["id"]]["due_oil"] is True and due[rec["id"]]["due_atf"] is False
    db.mark_reminder_sent(rec["id"], oil=True)
    assert rec["id"] not in {r["id"] for r in db.get_due_reminders()}   # повтор — не раньше чем через 14 дней


def test_atf_reminder_by_mileage(shop):
    car, rec = _two_visits(shop, "01D300KM")
    _q("UPDATE oil_changes SET atf_next_mileage=49000, next_mileage=60000 WHERE id=?", rec["id"])
    due = {r["id"]: r for r in db.get_due_reminders()}
    assert due[rec["id"]]["due_atf"] is True and due[rec["id"]]["due_oil"] is False


def test_no_km_reminder_without_mileage_history(shop):
    car = _car(shop, "01D400KM")
    db.add_oil_change(car, 40000, "", "", False, 0, 3, items=[OIL], next_mileage=48000)
    assert _last(car)["id"] not in {r["id"] for r in db.get_due_reminders()}


def test_already_changed_moves_mileage_too(shop):
    car, rec = _two_visits(shop, "01D500KM")
    db.mark_already_changed_elsewhere(rec["id"])
    after = _last(car)
    assert after["next_mileage"] == 58000                 # ≈ 50 000 сейчас + 8 000 интервал
    assert rec["id"] not in {r["id"] for r in db.get_due_reminders()}


def test_oil_ratio_counts_from_oil_visit_not_atf_only_visit(shop):
    car = _car(shop, "01D600KM")
    db.add_oil_change(car, 40000, "", "", False, 0, 6, items=[OIL], next_mileage=50000)
    oil_rec = _last(car)
    _q("UPDATE oil_changes SET change_date=?, next_change_date=? WHERE id=?",
       _ago(90), (datetime.now() + timedelta(days=90)).strftime("%Y-%m-%d"), oil_rec["id"])
    db.add_oil_change(car, 41000, "", "", False, 0, 6, items=[ATF])      # заехал только за АКПП
    _q("UPDATE oil_changes SET change_date=? WHERE id=?", _ago(1), _last(car)["id"])
    hist = _q("SELECT * FROM oil_changes WHERE car_id=? ORDER BY change_date DESC, id DESC", car)
    oil = db.car_health(hist)["oil"]
    assert 0.45 < oil < 0.55                               # полсрока от замены масла, а не «почти сразу»


def test_reminder_text_says_when_to_change(shop):
    import bot
    car, rec = _two_visits(shop, "01D700KM")
    item = db.reminder_item(rec["id"])
    text = bot.reminder_card_text(item, "ru")
    assert "48 000" in text and "80 000" in text
    assert "Масло АКПП" in text and "Моторное масло" in text
