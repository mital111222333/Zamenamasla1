"""Бонус клиенту товаром со склада: в чеке 0, со склада списывается, из
прибыли уходит по цене ЗАКУПКИ (а не продажи)."""
import sqlite3
from datetime import datetime

import pytest

import database as db
from werkzeug.security import generate_password_hash


_N = [0]


def _setup():
    db.init_db()
    _N[0] += 1
    with sqlite3.connect(db.DB_PATH) as c:
        sid = c.execute("INSERT INTO shops (username, password_hash, shop_name, role) VALUES (?, ?, 'Bonus', 'shop')",
                        ("bonus_t%d" % _N[0], generate_password_hash("bonus-test-pass"))).lastrowid
        oil = c.execute("INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price, is_active) "
                        "VALUES (?, 'fluid_0', 'BN OIL 10W40', 'l', 20, 70000, 50000, 1)", (sid,)).lastrowid
        fr = c.execute("INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price, is_active) "
                       "VALUES (?, 'other', 'BN Osvejitel', 'pc', 10, 20000, 10000, 1)", (sid,)).lastrowid
        c.commit()
    cl = db.get_or_create_client(sid, "Bonus", None)
    car = db.create_or_update_car(sid, "01B11%dBB" % _N[0], cl["id"] if isinstance(cl, dict) else cl, "Chevrolet", "Cobalt")
    return sid, oil, fr, car["id"] if isinstance(car, dict) else car


def _stock(pid):
    with sqlite3.connect(db.DB_PATH) as c:
        return c.execute("SELECT stock_qty FROM products WHERE id=?", (pid,)).fetchone()[0]


def test_bonus_costs_purchase_price_not_sale_price():
    sid, oil, fr, car = _setup()
    items = [
        {"key": "fluid_0", "name": "Моторное масло", "brand": "BN OIL 10W40", "product_id": oil,
         "unit_price": 70000, "qty": 4, "total": 280000},
        # браузер прислал цену — сервер всё равно ставит 0
        {"key": "bonus", "name": "BN Osvejitel", "product_id": fr, "unit_price": 20000, "qty": 1,
         "total": 20000, "bonus": 1},
    ]
    oc_id, _ = db.add_oil_change(car, 60000, "", "", False, 0, 3, items=items)
    rec = db.get_oil_change_for_shop(oc_id, sid)
    assert rec["cost"] == 280000                      # бонус в чеке 0
    assert _stock(fr) == 9                            # со склада списан
    today = datetime.now().strftime("%Y-%m-%d")
    pb = db.get_profit_breakdown(sid, today, today)
    # масло: 4 × (70 000 − 50 000) = 80 000; бонус −10 000 (закупка), не −20 000
    assert pb["goods_profit"] == 70000
    assert pb["bonuses"] == 10000
    assert pb["markups"] == 0
    # исправление записи: бонус сохраняется, склад не задваивается
    saved = __import__("json").loads(rec["items_json"])
    assert db.update_oil_change(oc_id, sid, items=saved)
    assert _stock(fr) == 9
    assert db.get_profit_breakdown(sid, today, today)["goods_profit"] == 70000


def test_bonus_must_be_from_stock():
    sid, oil, fr, car = _setup()
    with pytest.raises(ValueError):
        db.add_oil_change(car, 1, "", "", False, 0, 3,
                          items=[{"key": "bonus", "name": "x", "qty": 1, "bonus": 1}])
