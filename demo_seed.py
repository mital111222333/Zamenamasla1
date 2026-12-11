"""
Демо-данные для пробной точки (бета-тест новых функций и дизайна).

Заполняет ТОЛЬКО точку, отмеченную is_demo=1 (создаётся кнопкой в админке
«Бета-тест» → «Создать пробную точку»). Настоящие точки этот код не трогает.

Что появляется: склад (масла, фильтры, жидкости, работа), ~40 клиентов и
машин, история замен за 90 дней (с разной выручкой по дням и часам — чтобы
были графики), оплаты наличными / картой / в долг, расходы, очередь.
"""
import json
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
    ("filter_0", "ECO FILTER Cobalt / Gentra", "pc", 30000, 20000, -1),
    ("filter_0", "ECO FILTER Nexia", "pc", 26000, 17000, 0),
    ("filter_0", "ECO FILTER Spark", "pc", 28000, 18000, -1),
    ("filter_0", "ECO FILTER Malibu", "pc", 45000, 31000, 9),
    ("filter_1", "Воздушный фильтр Cobalt", "pc", 35000, 22000, 14),
    ("filter_2", "Салонный фильтр Cobalt", "pc", 32000, 20000, 11),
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

    _tune_stock(shop_id, days)

    for d in range(0, days, 7):
        day = (now - timedelta(days=d)).strftime("%Y-%m-%d")
        db.log_expense(shop_id, "Питание", "Обед и чай для мастеров", rnd.choice([60000, 80000, 100000]), day)
    for d in range(0, days, 30):
        # аренда и свет — 1-го числа месяца (не «сегодня»: иначе касса дня уходит в минус)
        day = (now - timedelta(days=d)).replace(day=1).strftime("%Y-%m-%d")
        db.log_expense(shop_id, "Аренда", "Аренда бокса", 3000000, day)
        db.log_expense(shop_id, "Коммунальные", "Свет и вода", 450000, day)

    for p in (_plate(rnd), _plate(rnd), _plate(rnd)):
        try:
            db.queue_add(shop_id, p, rnd.choice(["Cobalt", "Nexia 3", "Malibu", "Gentra"]))
        except Exception:
            pass
    return {"visits": made, "clients": clients, "products": len(prods)}


def _tune_stock(shop_id: int, days: int = 90):
    """Итоговые остатки: часть товаров «мало» (хватит дня на 3) и «нет» (0)."""
    want = {name: st for _, name, _, _, _, st in PRODUCTS}
    sales = db.get_product_sales(shop_id, 30)
    old = (datetime.now() - timedelta(days=days + 30)).strftime("%Y-%m-%d %H:%M:%S")
    with db.get_conn() as conn:
        for p in conn.execute("SELECT id, name FROM products WHERE shop_id=?", (shop_id,)).fetchall():
            st = want.get(p["name"])
            if st is None:
                continue
            if st < 0:
                per_day = (sales.get(p["id"], {}).get("qty") or 0) / 30.0
                st = max(1, int(per_day * 3)) if per_day else 2
            conn.execute("UPDATE products SET stock_qty=?, created_at=? WHERE id=? AND shop_id=?", (st, old, p["id"], shop_id))
        conn.commit()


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
               "Новый дизайн iOS 27 «Стекло» уже включён на нём. У остальных точек ничего не изменилось. "
               "Управление: Админка → Система → «Бета-тест».")
    return info


# ======================================================================
# Полная пробная сеть: филиалы, сотрудники, поставщики, отработка, касса,
# закрытые дни, обучение, курс доллара. Делается один раз на пробную точку
# (метка в feature_flags), безопасно для уже созданной пробной точки.
# ======================================================================
ENRICH_MARK = "_demo_enrich_v1_%d"
STAFF = [("usta1", "Жасур Каримов"), ("usta2", "Бобур Алиев"), ("usta3", "Санжар Юсупов")]
BRANCHES = [("f1", "Филиал Чиланзар", 30, 7), ("f2", "Филиал Юнусабад", 24, 11)]
SUPPLIERS = [
    {"name": "MITAL Ташкент", "phone": "+998 71 200 00 00", "contact": "Отдел продаж", "pay_days": 14,
     "delivery_days": "вт, пт", "match": ("Mitanol",)},
    {"name": "ECO FILTER опт", "phone": "+998 90 111 22 33", "contact": "Фаррух", "pay_days": 7,
     "delivery_days": "каждый день", "match": ("ECO FILTER", "фильтр")},
    {"name": "Liman OIL дилер", "phone": "+998 93 555 44 33", "contact": "Акмал", "pay_days": 10,
     "delivery_days": "пн", "match": ("Liman",)},
]


def _pw(rnd, n=10):
    abc = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(rnd.choice(abc) for _ in range(n))


def _attribute_staff(shop_id: int, emp_ids: list, rnd):
    """Раздать замены точки мастерам (кто делал и кто внёс)."""
    if not emp_ids:
        return
    with db.get_conn() as conn:
        rows = conn.execute("""SELECT oc.id FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                               WHERE c.shop_id=? AND c.plate_number<>? ORDER BY oc.id""",
                            (shop_id, db.WALKIN_PLATE)).fetchall()
        weights = [5, 3, 2][:len(emp_ids)]
        for r in rows:
            if rnd.random() < .15:
                continue  # часть замен делал сам владелец
            e = rnd.choices(emp_ids, weights=weights)[0]
            conn.execute("UPDATE oil_changes SET employee_id=?, master_id=? WHERE id=?", (e, e, r["id"]))
        conn.commit()


def _cash_handover(shop_id: int, emp_ids: list):
    """Старые деньги мастера уже сдали — на руках только сегодняшние."""
    today = datetime.now().strftime("%Y-%m-%d")
    for e in emp_ids:
        st = db.get_employee_cash(shop_id, e)
        bal = int(st.get("balance") or 0)
        with db.get_conn() as conn:
            t = conn.execute("""SELECT COALESCE(SUM(oc.cash_amount), 0) FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                                WHERE c.shop_id=? AND oc.employee_id=? AND oc.change_date=?""", (shop_id, e, today)).fetchone()[0] or 0
        give = bal - int(t)
        if give > 0:
            db.accept_cash_handover(shop_id, e, bal, give, note="демо")


def _suppliers(shop_id: int, rnd):
    prods = db.list_products(shop_id)
    now = datetime.now()
    for i, sp in enumerate(SUPPLIERS):
        ok, _, sid = db.save_supplier(shop_id, {k: v for k, v in sp.items() if k != "match"})
        if not ok or not sid:
            continue
        mine = [p for p in prods if any(m.lower() in p["name"].lower() for m in sp["match"])]
        db.assign_supplier_products(shop_id, sid, [p["id"] for p in mine])
        if not mine:
            continue
        # принятый заказ (долг поставщику) + частичная оплата
        o = db.save_order(shop_id, sid, [{"product_id": p["id"], "qty": rnd.choice([10, 20, 40])} for p in mine[:3]],
                          note="демо-заказ")
        if o.get("ok"):
            oid = o.get("id") or (o.get("order") or {}).get("id")
            db.mark_order_sent(shop_id, oid)
            got = db.get_order(shop_id, oid) or {}
            lines = [{"line_id": ln["id"], "qty_received": ln["qty_ordered"],
                      "purchase_price": next((p.get("purchase_price") for p in mine if p["id"] == ln["product_id"]), None)}
                     for ln in got.get("lines") or []]
            db.receive_order(shop_id, oid, lines)
            total = db.order_amount(shop_id, oid) or 0
            if total and i != 1:
                db.add_supplier_payment(shop_id, sid, "payment", total // 2 // 1000 * 1000,
                                        (now - timedelta(days=rnd.randint(1, 5))).strftime("%Y-%m-%d"),
                                        note="частично", method="cash")
            with db.get_conn() as conn:  # заказ был 2–3 недели назад: часть долга уже просрочена
                back = (now - timedelta(days=12 + i * 4)).strftime("%Y-%m-%d %H:%M:%S")
                for tbl in ("supplier_orders",):
                    cols = [c[1] for c in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
                    for col in ("created_at", "sent_at", "received_at"):
                        if col in cols:
                            conn.execute(f"UPDATE {tbl} SET {col}=? WHERE id=? AND shop_id=?", (back, oid, shop_id))
                conn.commit()
        if i == 0:  # ещё один — отправлен, ждём поставку
            o2 = db.save_order(shop_id, sid, [{"product_id": p["id"], "qty": 20} for p in mine[:2]], note="на пятницу")
            if o2.get("ok"):
                db.mark_order_sent(shop_id, o2.get("id") or (o2.get("order") or {}).get("id"))


def _used_oil(shop_id: int, rnd):
    db.set_used_oil_pct(shop_id, 85)
    for buyer, liters, price in (("Нурбек (котельная)", 120, 2500), ("", 40, 2300), ("Нурбек (котельная)", 90, 2600)):
        db.add_used_oil_sale(shop_id, liters, price, buyer)
    with db.get_conn() as conn:  # продажи были в прошлые дни
        rows = conn.execute("""SELECT oc.id FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                               WHERE c.shop_id=? AND oc.service_type='used_oil' ORDER BY oc.id""", (shop_id,)).fetchall()
        for k, r in enumerate(rows):
            d = (datetime.now() - timedelta(days=20 - k * 7)).strftime("%Y-%m-%d")
            conn.execute("UPDATE oil_changes SET change_date=?, created_at=? WHERE id=?", (d, d + " 18:30:00", r["id"]))
        conn.commit()


def _close_days(shop_id: int, n: int = 10):
    for k in range(n, 0, -1):
        day = (datetime.now() - timedelta(days=k)).strftime("%Y-%m-%d")
        exp = db.day_close_summary(shop_id, day).get("expected") or 0
        counted = exp if k % 4 else max(0, exp - 20000)  # иногда недостача — как в жизни
        db.close_day(shop_id, day, counted, float_start=200000, closed_by="Владелец", expected_seen=None)


def _course(shop_id: int, keys: list):
    for key, done in keys:
        for m in range(1, done + 1):
            db.course_mark(shop_id, key, m, "open")
            db.course_mark(shop_id, key, m, "quiz", 100)
        db.course_mark(shop_id, key, done + 1, "open")


def enrich(shop_id: int, notify=None, admin_chat_id=None) -> dict:
    """Дополнить пробную точку до полной сети. Один раз; повторно ничего не делает."""
    head = db.get_shop(shop_id)
    if not head or not head.get("is_demo") or head.get("role") != "shop":
        return {"skipped": "not_demo"}
    if str(head.get("username") or "").startswith("demo_"):
        return {"skipped": "public_demo"}  # публичная демо-сеть собирается в demo_live
    mark = ENRICH_MARK % shop_id
    if mark in db.get_feature_modes():
        return {"skipped": "done"}
    db.set_feature_mode(mark, "running")
    rnd = random.Random(shop_id * 31 + 7)
    creds, steps = [], {}

    def step(name, fn):
        try:
            fn()
            steps[name] = "ok"
        except Exception as e:  # пробные данные не должны ломать запуск сайта
            steps[name] = f"error: {e}"

    base = head["username"]
    emp_ids = []

    def staff():
        for login, full in STAFF:
            u = f"{base}_{login}"
            pw = _pw(rnd)
            res = db.create_shop_employee(shop_id, u, pw, full_name=full)
            if res:
                emp = db.get_active_employee(u, shop_id)
                if emp:
                    emp_ids.append(emp["id"])
                    creds.append(("Сотрудник " + full.split()[0], u, pw))
        _attribute_staff(shop_id, emp_ids, rnd)
        _cash_handover(shop_id, emp_ids)
        db.save_team_settings(shop_id, {"intern": 0, "master": 2500000, "senior": 3500000, "expert": 4500000,
                                        "cashier": 2000000}, 500000)

    def branches():
        for key, title, n_clients, rs in BRANCHES:
            u = f"{base}_{key}"
            if db.username_taken(u):
                continue
            pw = _pw(rnd)
            br = db.create_shop(u, pw, shop_name=title, role="branch")
            with db.get_conn() as conn:
                conn.execute("UPDATE shops SET parent_shop_id=?, is_demo=1 WHERE id=?", (shop_id, br["id"]))
                conn.commit()
            seed(br["id"], days=60, clients=n_clients, rnd_seed=rs)
            bu = f"{u}_usta"
            bpw = _pw(rnd)
            if db.create_shop_employee(br["id"], bu, bpw, full_name="Ойбек Хасанов"):
                e = db.get_active_employee(bu, br["id"])
                if e:
                    _attribute_staff(br["id"], [e["id"]], rnd)
                    _cash_handover(br["id"], [e["id"]])
            _used_oil(br["id"], rnd)
            _close_days(br["id"], 5)
            creds.append((title, u, pw))

    def queue_work():
        q = db.queue_list(shop_id)
        if q and not any(r.get("status") == "work" for r in q):
            db.queue_set_status(shop_id, q[0]["id"], "work")

    def rent_dates():
        with db.get_conn() as conn:  # аренда и свет — 1-го числа (раньше демо писало их «сегодня»)
            conn.execute("""UPDATE expense_entries SET expense_date = substr(expense_date, 1, 8) || '01'
                            WHERE shop_id=? AND category IN ('Аренда', 'Коммунальные')""", (shop_id,))
            conn.execute("UPDATE products SET unit='pc' WHERE shop_id=? AND unit='pcs'", (shop_id,))  # старое демо
            conn.commit()

    step("rent_dates", rent_dates)
    step("staff", staff)
    step("branches", branches)
    step("suppliers", lambda: _suppliers(shop_id, rnd))
    step("stock", lambda: _tune_stock(shop_id))
    step("used_oil", lambda: _used_oil(shop_id, rnd))
    step("close_days", lambda: _close_days(shop_id, 10))
    step("course", lambda: _course(shop_id, [("owner", 5)] + [("emp:" + c[1], 2) for c in creds if c[0].startswith("Сотрудник")]))
    step("usd_rate", lambda: db.set_shop_usd_rate(shop_id, 12850))
    step("recurring", lambda: (db.create_recurring_expense(shop_id, "Аренда", "Аренда бокса", 3000000, 1),
                               db.create_recurring_expense(shop_id, "Коммунальные", "Свет и вода", 450000, 5)))
    step("queue", queue_work)
    db.set_feature_mode(mark, "done")
    if notify and admin_chat_id and creds:
        lines = "\n".join(f"• {t}: {u} / {p}" for t, u, p in creds)
        notify(admin_chat_id, "🧪 OilBook: пробная сеть дополнена — филиалы и сотрудники\n\n"
                              f"Вход: https://oilbook.uz/login\n{lines}\n\n"
                              "Главный аккаунт — прежний логин и пароль.")
    return {"steps": steps, "creds": [(t, u) for t, u, _ in creds]}


def enrich_all(notify=None, admin_chat_id=None):
    with db.get_conn() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM shops WHERE COALESCE(is_demo,0)=1 AND role='shop'").fetchall()]
    return [enrich(i, notify, admin_chat_id) for i in ids]


def seed_winback(shop_ids: list, rnd=None) -> int:
    """Пробные данные для «Возврат клиентов»: перед частью повторных визитов
    за полгода — напоминание OilBook (как будто бот написал), перед некоторыми —
    авто-возврат; часть пропавших уже получила сообщения. Только демо-точки."""
    rnd = rnd or random.Random(77)
    n = 0
    now = datetime.now()
    since = (now - timedelta(days=185)).strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        for sid in shop_ids:
            if not conn.execute("SELECT 1 FROM shops WHERE id=? AND COALESCE(is_demo,0)=1", (sid,)).fetchone():
                continue
            rows = conn.execute("""
                SELECT oc.id, oc.car_id, oc.change_date FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                WHERE c.shop_id=? AND c.plate_number <> ? AND oc.change_date >= ?
                  AND EXISTS (SELECT 1 FROM oil_changes p WHERE p.car_id = oc.car_id AND p.change_date < oc.change_date)
            """, (sid, db.WALKIN_PLATE, since)).fetchall()
            for r in rows:
                x = rnd.random()
                if x > 0.62:
                    continue
                kind = "winback1" if x < 0.06 else ("winback2" if x < 0.1 else "remind")
                day = datetime.strptime(r["change_date"], "%Y-%m-%d") - timedelta(days=rnd.randint(2, 18))
                conn.execute("INSERT INTO nudge_log (shop_id, car_id, oil_change_id, kind, created_at) VALUES (?, ?, NULL, ?, ?)",
                             (sid, r["car_id"], kind, day.strftime("%Y-%m-%d 11:00:00")))
                if rnd.random() < 0.45:
                    conn.execute("INSERT INTO nudge_log (shop_id, car_id, oil_change_id, kind, created_at) VALUES (?, ?, NULL, 'booked', ?)",
                                 (sid, r["car_id"], (day + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")))
                n += 1
            # напомнили, но ещё не приехали (срок недавно прошёл) — как в жизни
            for r in conn.execute("""
                SELECT oc.car_id FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                WHERE c.shop_id=? AND c.plate_number <> ? AND oc.next_change_date <= ? AND oc.next_change_date >= ?
                  AND oc.id = (SELECT MAX(o2.id) FROM oil_changes o2 WHERE o2.car_id = oc.car_id)
            """, (sid, db.WALKIN_PLATE, now.strftime("%Y-%m-%d"), (now - timedelta(days=60)).strftime("%Y-%m-%d"))).fetchall():
                conn.execute("INSERT INTO nudge_log (shop_id, car_id, oil_change_id, kind, created_at) VALUES (?, ?, NULL, 'remind', ?)",
                             (sid, r["car_id"], (now - timedelta(days=rnd.randint(1, 9))).strftime("%Y-%m-%d 11:00:00")))
            # пропавшие сейчас: части из них авто-возврат уже написал
            lost = conn.execute("""
                SELECT oc.id, oc.car_id, oc.next_change_date FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                WHERE c.shop_id=? AND c.plate_number <> ? AND oc.next_change_date <= ?
                  AND oc.id = (SELECT MAX(o2.id) FROM oil_changes o2 WHERE o2.car_id = oc.car_id)
            """, (sid, db.WALKIN_PLATE, (now - timedelta(days=31)).strftime("%Y-%m-%d"))).fetchall()
            for r in lost:
                if rnd.random() < 0.5:
                    conn.execute("INSERT INTO nudge_log (shop_id, car_id, oil_change_id, kind, created_at) VALUES (?, ?, ?, 'winback1', ?)",
                                 (sid, r["car_id"], r["id"], (now - timedelta(days=rnd.randint(1, 20))).strftime("%Y-%m-%d 11:00:00")))
                # без Telegram часть клиентов — их точка обзванивает сама
        conn.commit()
    return n


def seed_winback_all() -> int:
    """Один раз для пробных сетей (кроме публичного демо — его собирает demo_live)."""
    total = 0
    with db.get_conn() as conn:
        heads = [r[0] for r in conn.execute(
            "SELECT id FROM shops WHERE COALESCE(is_demo,0)=1 AND role='shop' AND username NOT LIKE 'demo\\_%' ESCAPE '\\'").fetchall()]
    for h in heads:
        with db.get_conn() as conn:
            ids = [h] + [r[0] for r in conn.execute("SELECT id FROM shops WHERE parent_shop_id=?", (h,)).fetchall()]
            if conn.execute(f"SELECT 1 FROM nudge_log WHERE shop_id IN ({','.join('?' * len(ids))}) LIMIT 1", ids).fetchone():
                continue
        total += seed_winback(ids, random.Random(h))
    return total


# ---------- Карта точек и отзывы (points.py): пробные данные ----------
_PT_COMMENTS_GOOD = [
    "Поменяли масло и фильтр быстро, показали старый фильтр.",
    "Мастер сам напомнил про масло в коробке. Спасибо!",
    "Tez va sifatli, narxi ham halol.",
    "Чисто, вежливо, без навязывания лишнего.",
    "Ustalar xushmuomala, hammasini tushuntirib berishdi.",
    None, None, None,
]
_PT_COMMENTS_BAD = ["Ждал 40 минут, хотя сказали 15.", "Navbat uzoq bo'ldi."]


def seed_points(shop_ids: list, rnd=None) -> int:
    """Координаты (Андижан) и отзывы для пробной сети, чтобы на карте и в
    рейтинге было что посмотреть. Только демо-точки; координаты — только
    если их ещё нет. tg_id у пробных отзывов отрицательный — это не люди."""
    rnd = rnd or random.Random(11)
    base = [(40.7821, 72.3442), (40.7930, 72.3610), (40.7712, 72.3301), (40.7655, 72.3560), (40.8010, 72.3350)]
    plan = [(36, 0.92), (18, 0.6), (9, 0.35), (6, 0.5), (4, 0.5)]   # отзывов, доля пятёрок
    n = 0
    now = datetime.now()
    with db.get_conn() as conn:
        for i, sid in enumerate(shop_ids):
            sh = conn.execute("SELECT * FROM shops WHERE id=? AND COALESCE(is_demo,0)=1", (sid,)).fetchone()
            if not sh:
                continue
            if sh["lat"] is None or sh["lon"] is None:
                la, lo = base[i % len(base)]
                conn.execute("UPDATE shops SET lat=?, lon=?, address=COALESCE(NULLIF(address, ''), ?), "
                             "hours=COALESCE(NULLIF(hours, ''), '09:00–21:00') WHERE id=?",
                             (la, lo, ["Андижан, ул. Навои, 45", "Андижан, пр. Бабура, 12", "Андижан, ул. Машраба, 7",
                                       "Андижан, ул. Фитрата, 30", "Андижан, ул. Ал-Фаргоний, 3"][i % 5], sid))
            want, p5 = plan[min(i, len(plan) - 1)]
            rows = conn.execute("""
                SELECT oc.id, oc.car_id, cl.full_name, c.car_brand, c.car_model, cl.id AS cid
                FROM oil_changes oc JOIN cars c ON c.id = oc.car_id JOIN clients cl ON cl.id = c.client_id
                LEFT JOIN reviews rv ON rv.oil_change_id = oc.id
                WHERE c.shop_id=? AND c.plate_number <> ? AND rv.id IS NULL
                ORDER BY oc.id DESC LIMIT ?
            """, (sid, db.WALKIN_PLATE, want)).fetchall()
            for k, r in enumerate(rows):
                x = rnd.random()
                rating = 5 if x < p5 else (4 if x < p5 + (1 - p5) * 0.7 else 3)
                if i == 0 and k == 4:
                    rating = 3
                good = rating >= 4
                tags = rnd.sample(["fast", "polite", "fair", "clean", "explained"], rnd.randint(1, 3)) if good \
                    else rnd.sample(["slow", "pricey"], 1)
                comment = rnd.choice(_PT_COMMENTS_GOOD) if good else rnd.choice(_PT_COMMENTS_BAD)
                reply = reply_at = None
                if not good:
                    reply = "Извините за ожидание. Добавили второго мастера на вечер — в следующий раз скидка 10%."
                created = now - timedelta(days=rnd.randint(1, 80), hours=rnd.randint(0, 9))
                if reply:
                    reply_at = (created + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
                parts = (r["full_name"] or "").split()
                author = (parts[0] + (" " + parts[1][0] + "." if len(parts) > 1 else "")) if parts else ""
                car = " ".join(x for x in (r["car_brand"], r["car_model"]) if x) or None
                conn.execute("""INSERT OR IGNORE INTO reviews (shop_id, oil_change_id, car_id, tg_id, rating, tags,
                                comment, author, car_label, reply, reply_at, created_at)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (sid, r["id"], r["car_id"], -int(r["cid"]), rating, json.dumps(tags), comment, author, car,
                              reply, reply_at, created.strftime("%Y-%m-%d %H:%M:%S")))
                n += 1
        conn.commit()
    return n


def seed_points_all() -> int:
    """Один раз для пробных сетей (кроме публичного демо)."""
    total = 0
    with db.get_conn() as conn:
        heads = [r[0] for r in conn.execute(
            "SELECT id FROM shops WHERE COALESCE(is_demo,0)=1 AND role='shop' AND username NOT LIKE 'demo\\_%' ESCAPE '\\'").fetchall()]
    for h in heads:
        with db.get_conn() as conn:
            ids = [h] + [r[0] for r in conn.execute("SELECT id FROM shops WHERE parent_shop_id=? ORDER BY id", (h,)).fetchall()]
            if conn.execute(f"SELECT 1 FROM reviews WHERE shop_id IN ({','.join('?' * len(ids))}) LIMIT 1", ids).fetchone():
                continue
        total += seed_points(ids, random.Random(h))
    return total
