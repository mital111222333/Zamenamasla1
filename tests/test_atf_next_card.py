"""Карточка клиента: у записи с маслом АКПП видно, на каком пробеге и когда
менять АКПП (раньше стояли прочерки — показывался только план моторного масла),
и этот пробег можно исправить в «Изменить»."""
import sqlite3

import pytest

import database as db
import panel_template as pt

ATF = {"key": "fluid_1", "name": "AKPP/MKPP moyi", "brand": "Castrol dexos 6", "unit_price": 110000, "qty": 7, "total": 770000}


@pytest.fixture(scope="module")
def sid():
    db.init_db()
    with sqlite3.connect(db.DB_PATH) as c:
        return c.execute("SELECT id FROM shops WHERE role='shop' ORDER BY id LIMIT 1").fetchone()[0]


def _car(sid, plate):
    cl = db.get_or_create_client(sid, "D", "+998901112299")
    car = db.create_or_update_car(sid, plate, cl["id"] if isinstance(cl, dict) else cl, "Chevrolet", "5")
    return car["id"] if isinstance(car, dict) else car


def test_atf_only_entry_keeps_its_mileage(sid):
    car = _car(sid, "01V667VV")
    db.add_oil_change(car, 40000, "", "", False, 0, 3, items=[ATF],
                      atf={"interval_value": 6, "next_mileage": 100000})
    _c, hist = db.get_car_history(sid, "01V667VV")
    h = hist[0]
    assert h["mileage"] == 40000
    assert h["atf_next_mileage"] == 100000 and h["atf_next_date"]
    # «База» знает срок АКПП
    row = next(r for r in db.get_all_cars_overview(sid) if r["car_id"] == car)
    assert row["atf_next_date"] == h["atf_next_date"] and row["atf_next_mileage"] == 100000


def test_edit_atf_next_mileage(sid):
    car = _car(sid, "01V668VV")
    db.add_oil_change(car, 40000, "", "", False, 0, 3, items=[ATF])
    _c, hist = db.get_car_history(sid, "01V668VV")
    oc = hist[0]["id"]
    assert hist[0]["atf_next_mileage"] == 40000 + db.ATF_DEFAULT_KM  # по умолчанию
    assert db.update_oil_change(oc, sid, atf_next_mileage=95000)
    assert db.get_oil_change_for_shop(oc, sid)["atf_next_mileage"] == 95000


def test_card_renders_atf_line():
    js = pt.MODAL_AND_SCRIPT
    assert "function histNextHtml(h)" in js and "h.atf_next_mileage" in js
    assert "${histNextHtml(h)}" in js
    assert "carNextChange(c)" in js and 'id="edit_atf_next_mileage"' in js
