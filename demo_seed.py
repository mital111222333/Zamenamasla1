"""
Демо-данные для пробной точки (бета-тест новых функций и дизайна).

Заполняет ТОЛЬКО точку, отмеченную is_demo=1 (создаётся кнопкой в админке
«Бета-тест» → «Создать пробную точку»). Настоящие точки этот код не трогает.

Что появляется: склад (масла, фильтры, жидкости, работа), ~40 клиентов и
машин, история замен за 90 дней (с разной выручкой по дням и часам — чтобы
были графики), оплаты наличными / картой / в долг, расходы, очередь.
"""
import random
from datetime import datetime, timedelta

import database as db

PRODUCTS = [
    # (категория, название, ед., цена, закупка, остаток)
    ("fluid_0", "Mitanol 5W-30 SL", "l", 95000, 72000, 64),
    ("fluid_0", "Mitanol 5W-40 SN", "l", 98000, 74000, 48),
    ("fluid_0", "Mitanol 10W-40", "l", 78000, 58000, -1),
    ("fluid_0", "Liman OIL 10W-40", "l", 68000, 50000, 30),
    ("fluid_1", "Mitanol ATF Dexron III", "l", 85000, 62000, 4),
    ("filter_0", "ECO FILTER Cobalt / Gentra", "pcs", 30000, 20000, -1),
    ("filter_0", "ECO FILTER Nexia", "pcs", 26000, 17000, 0),
    ("filter_0", "ECO FILTER Spark", "pcs", 28000, 18000, -1),
    ("filter_0", "ECO FILTER Malibu", "pcs", 45000, 31000, 9),
    ("filter_1", "Воздушный фильтр Cobalt", "pcs", 35000, 22000, 14),
    ("filter_2", "Салонный фильтр Cobalt", "pcs", 32000, 20000, 11),
]
FIRST = ["Азизбек", "Шерзод", "Дилшод", "Жасур", "Улугбек", "Бобур", "Акмал", "Санжар", "Фаррух", "Отабек",
         "Нодир", "Рустам", "Тимур", "Сардор", "Камол", "Анвар", "Ильхом", "Бахтиёр", "Жамшид", "Шохрух",
         "Достон", "Мирзо", "Элёр", "Лазиз", "Ойбек", "Хуршид", "Зафар", "Аброр", "Мухаммад", "Исломбек",
         "Абдулла", "Бекзод", "Гайрат", "Даврон", "Икром", "Комил", "Мансур", "Нурбек", "Равшан", "Собир"]
LAST = ["Каримов", "Рахимов", "Юсупов", "Тошев", "Насимов", "Алиев", "Исмоилов", "Хасанов", "Умаров", "Сафаров"]
CARS = [("Chevrolet", "Cobalt", 4), ("Chevrolet", "Nexia 3", 4), ("Chevrolet", "Gentra", 4), ("Chevrolet", "Spark", 3),
        ("Chevrolet", "Malibu", 5), ("Chevrolet", "Tracker", 4), ("Chevrolet", "Damas", 3), ("Kia", "K5", 5),
        ("BYD", "Song Plus", 4), ("Hyundai", "Elantra", 4)]
REGIONS = ["01", "10", "40", "60", "70"]


def _plate(rnd):
    return "%s A %03d %s" % (rnd.choice(REGIONS), rnd.randint(100, 999), rnd.choice(["AA", "BC", "CA", "DA", "BA"]))


def seed(shop_id: int, days: int = 90, clients: int = 60, rnd_seed: int = 2026) -> dict:
    shop = db.get_shop(shop_id)
    if not shop or not shop.get("is_demo"):
        raise ValueError("demo-only")
    rnd = random.Random(rnd_seed)
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET warehouse_enabled=1, license_type='lifetime' WHERE id=?", (shop_id,))
        conn.commit()

    prods = {}
    for cat, name, unit, sp, pp, st in PRODUCTS:
        # остатки ставим с запасом, в конце — «красивые» (часть товаров мало / нет)
        p = db.create_product(shop_id, cat, name, unit, sell_price=sp, purchase_price=pp, initial_stock=5000)
        prods[name] = (p["id"], sp, st, unit)

    now = datetime.now()
    made = 0
    for i in range(clients):
        name = f"{FIRST[i % len(FIRST)]} {LAST[(i * 7) % len(LAST)]}"
        cl = db.get_or_create_client(shop_id, name, "+99890%07d" % (2000000 + i * 173))
        cid = cl["id"] if isinstance(cl, dict) else cl
        brand, model, litres = rnd.choice(CARS)
        car = db.create_or_update_car(shop_id, _plate(rnd), cid, brand, model)
        car_id = car["id"] if isinstance(car, dict) else car
        visits = rnd.choice([1, 2, 2, 3, 3, 4, 5])
        mileage = rnd.randint(30000, 140000)
        agos = [rnd.randint(2, days) for _ in range(visits)]
        if i < 9:
            agos[0] = 0  # у части машин замена сегодня, у части — вчера (для «Сегодня» и сравнения)
        elif i < 15:
            agos[0] = 1
        # по порядку: от старой замены к новой — пробег растёт вместе с датой
        for ago in sorted(agos, reverse=True):
            when = now - timedelta(days=ago)
            # больше машин вечером и в выходные — чтобы на графиках была форма
            hour = rnd.choice([9, 10, 11, 12, 13, 14, 15, 16, 17, 17, 18, 18, 19, 20])
            when = when.replace(hour=hour, minute=rnd.randint(0, 59), second=0, microsecond=0)
            if when > now:
                # сегодняшние визиты — до текущего часа (с утра до сейчас)
                start = now.replace(hour=9, minute=0, second=0, microsecond=0)
                span = max(10, int((now - start).total_seconds() // 60)) if now > start else 10
                when = now - timedelta(minutes=rnd.randint(5, span))
            oil = rnd.choice(["Mitanol 5W-30 SL", "Mitanol 5W-30 SL", "Mitanol 5W-40 SN", "Mitanol 10W-40", "Liman OIL 10W-40"])
            pid, sp, _, _ = prods[oil]
            items = [{"key": "fluid_0", "name": "Моторное масло", "brand": oil, "product_id": pid,
                      "unit_price": sp, "qty": litres, "total": sp * litres}]
            fname = {"Cobalt": "ECO FILTER Cobalt / Gentra", "Gentra": "ECO FILTER Cobalt / Gentra", "Nexia 3": "ECO FILTER Nexia",
                     "Spark": "ECO FILTER Spark", "Malibu": "ECO FILTER Malibu"}.get(model)
            if fname and rnd.random() < .85:
                fpid, fsp, _, _ = prods[fname]
                items.append({"key": "filter_0", "name": "Масляный фильтр", "brand": fname, "product_id": fpid,
                              "unit_price": fsp, "qty": 1, "total": fsp})
            if rnd.random() < .25:
                apid, asp, _, _ = prods["Воздушный фильтр Cobalt"]
                items.append({"key": "filter_1", "name": "Воздушный фильтр", "brand": "Воздушный фильтр Cobalt",
                              "product_id": apid, "unit_price": asp, "qty": 1, "total": asp})
            if rnd.random() < .5:
                items.append({"key": "work", "name": "Работа", "unit_price": 30000, "qty": 1, "total": 30000})
            total = sum(it["total"] for it in items)
            r = rnd.random()
            if r < .12 and ago < 40:  # в долг (часть оплачена)
                cash, card, debt = total // 3 // 1000 * 1000, 0, True
            elif r < .35:
                cash, card, debt = 0, total, False
            else:
                cash, card, debt = total, 0, False
            mileage += rnd.randint(6000, 9000)
            try:
                db.add_oil_change(car_id, mileage, "engine", oil, True, total, 3, "months",
                                  next_mileage=mileage + 8000, items=items, cash_amount=cash, card_amount=card,
                                  allow_debt=debt)
            except Exception:
                continue
            ts = when.strftime("%Y-%m-%d %H:%M:%S")
            with db.get_conn() as conn:
                row = conn.execute("SELECT id FROM oil_changes WHERE car_id=? ORDER BY id DESC LIMIT 1", (car_id,)).fetchone()
                nd = (when + timedelta(days=90)).strftime("%Y-%m-%d")
                conn.execute("UPDATE oil_changes SET created_at=?, change_date=?, next_change_date=? WHERE id=?",
                             (ts, ts[:10], nd, row["id"]))
                conn.commit()
            if debt:
                rest = total - cash
                plan = db.create_installment_plan(shop_id, car_id, rest, max(50000, rest // 3 // 1000 * 1000),
                                                  14, oil_change_id=row["id"])
                if plan and rnd.random() < .5:  # часть долгов — просрочены
                    with db.get_conn() as conn:
                        conn.execute("UPDATE installment_plans SET next_due_date=? WHERE id=?",
                                     ((now - timedelta(days=rnd.randint(2, 9))).strftime("%Y-%m-%d"), plan["id"]))
                        conn.commit()
            made += 1

    # итоговые остатки: часть товаров «мало» (-1: хватит дня на 3 по скорости продаж) и «нет» (0)
    sales = db.get_product_sales(shop_id, 30)
    old = (now - timedelta(days=days + 30)).strftime("%Y-%m-%d %H:%M:%S")
    with db.get_conn() as conn:
        for name, (pid, _, st, _) in prods.items():
            if st < 0:
                per_day = (sales.get(pid, {}).get("qty") or 0) / 30.0
                st = max(1, int(per_day * 3)) if per_day else 2
            conn.execute("UPDATE products SET stock_qty=?, created_at=? WHERE id=? AND shop_id=?", (st, old, pid, shop_id))
        conn.commit()

    for d in range(0, days, 7):
        day = (now - timedelta(days=d)).strftime("%Y-%m-%d")
        db.log_expense(shop_id, "Питание", "Обед и чай для мастеров", rnd.choice([60000, 80000, 100000]), day)
    for d in range(0, days, 30):
        day = (now - timedelta(days=d)).strftime("%Y-%m-%d")
        db.log_expense(shop_id, "Аренда", "Аренда бокса", 3000000, day)
        db.log_expense(shop_id, "Коммунальные", "Свет и вода", 450000, day)

    for p in (_plate(rnd), _plate(rnd), _plate(rnd)):
        try:
            db.queue_add(shop_id, p, rnd.choice(["Cobalt", "Nexia 3", "Malibu", "Gentra"]))
        except Exception:
            pass
    return {"visits": made, "clients": clients, "products": len(prods)}


def create_demo_shop(username: str = None, password: str = None) -> dict:
    """Новая пробная точка: отмечена «бета» и «демо», заполнена данными."""
    import secrets
    username = username or ("test_" + secrets.token_hex(3))
    while db.username_taken(username):
        username = "test_" + secrets.token_hex(3)
    password = password or secrets.token_urlsafe(8)
    shop = db.create_shop(username, password, shop_name="OilBook Тест (бета)")
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET is_demo=1, is_beta=1 WHERE id=?", (shop["id"],))
        conn.commit()
    info = seed(shop["id"])
    return {"id": shop["id"], "username": username, "password": password, **info}


TEST_LOGIN = "oilbook_test"


def ensure_test_account(notify=None, admin_chat_id=None):
    """При запуске сайта: если пробной точки ещё нет — создать её с демо-данными
    и прислать логин и пароль админу платформы в Telegram. Если уже есть —
    ничего не делать (данные и пароль не меняются)."""
    with db.get_conn() as conn:
        if conn.execute("SELECT 1 FROM shops WHERE COALESCE(is_demo, 0)=1 LIMIT 1").fetchone():
            return None
    login = TEST_LOGIN if not db.username_taken(TEST_LOGIN) else None
    info = create_demo_shop(username=login)
    if notify and admin_chat_id:
        notify(admin_chat_id,
               "🧪 OilBook: создан пробный аккаунт для проверки новых функций\n\n"
               f"Вход: https://oilbook.uz/login\nЛогин: {info['username']}\nПароль: {info['password']}\n\n"
               "Новый дизайн «Светлый 3D» уже включён на нём. У остальных точек ничего не изменилось. "
               "Управление: Админка → Система → «Бета-тест».")
    return info
