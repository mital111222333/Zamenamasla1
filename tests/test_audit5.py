"""Аудит, круг 5: деньги (списания — не касса, правка записей с долгом),
напоминания (правка записи, «записался», запись без масла), рассылки."""
import asyncio
import json
import sqlite3
from datetime import datetime, timedelta

import pytest
from dateutil.relativedelta import relativedelta

import database as db

PW = "Audit5#Pass2026x"
OIL = {"key": "fluid_0", "name": "Моторное масло", "brand": "MITANOL", "unit_price": 80000, "qty": 4, "total": 320000}
ATF = {"key": "fluid_1", "name": "АКПП", "brand": "ATF", "unit_price": 90000, "qty": 4, "total": 360000}
AIR = {"key": "filter_1", "name": "Воздушный фильтр", "brand": "AF", "unit_price": 50000, "qty": 1, "total": 50000}


def _today(shift=0):
    return (datetime.now() + timedelta(days=shift)).strftime("%Y-%m-%d")


def _months(n, shift=0):
    return (datetime.now() + timedelta(days=shift) + relativedelta(months=n)).strftime("%Y-%m-%d")


def _sql(q, *args):
    with sqlite3.connect(db.DB_PATH, timeout=30) as c:
        c.row_factory = sqlite3.Row
        rows = [dict(r) for r in c.execute(q, args).fetchall()]
        c.commit()
        return rows


@pytest.fixture(scope="module")
def env():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    head = db.create_shop("a5_head", PW, shop_name="A5 Head")
    _sql("UPDATE shops SET paid_until='2099-01-01', trial=0, warehouse_enabled=1 WHERE id=?", head["id"])
    db.set_shop_dir_enabled(head["id"], "part", True)
    db.create_shop_employee(head["id"], "a5_emp", PW, full_name="Usta A5")

    def login(user):
        cl = webapp.app.test_client()
        assert cl.post("/login", data={"username": user, "password": PW}).status_code in (302, 303)
        return cl
    owner = login("a5_head")
    p = owner.post("/api/products", json={"category": "motor_oil", "name": "A5 OIL", "sell_price": 50000,
                                          "purchase_price": 35000, "initial_stock": 200}).get_json()
    return {"head": head["id"], "owner": owner, "emp": login("a5_emp"), "pid": (p.get("product") or p)["id"]}


def _add(env, plate, items, **kw):
    r = env["owner"].post("/api/add", json={"plate": plate, "owner_name": "Клиент " + plate, "items": items,
                                            "interval_value": 3, **kw}).get_json()
    assert r["ok"], r
    return r["oc_id"]


def _rec(oc_id):
    return _sql("SELECT * FROM oil_changes WHERE id=?", oc_id)[0]


def _plan(oc_id):
    rows = _sql("SELECT * FROM installment_plans WHERE oil_change_id=?", oc_id)
    return rows[0] if rows else None


def _put(env, oc_id, **kw):
    """Окно правки всегда присылает срок и единицу срока — как в браузере."""
    rec = _rec(oc_id)
    body = {"interval_value": rec["interval_months"], "interval_unit": rec["interval_unit"] or "months",
            "notes": rec["notes"] or "", "items": json.loads(rec["items_json"] or "[]"),
            "cash_amount": rec["cash_amount"], "card_amount": rec["card_amount"],
            "discount": rec["discount_amount"] or 0, "mileage": rec["mileage"], "next_mileage": rec["next_mileage"]}
    body.update(kw)
    r = env["owner"].put(f"/api/oil_change/{oc_id}", json=body).get_json()
    assert r["ok"], r
    return _rec(oc_id)


def _due_ids():
    return {x["id"] for x in db.get_due_reminders()}


# ---------- списания уменьшают прибыль, но не кассу ----------

def test_writeoffs_reduce_profit_not_cash(env):
    before = db.get_day_details(env["head"], _today())["totals"]
    close0 = env["owner"].get("/api/day_close").get_json()
    spent0 = db.get_expense_summary(env["head"])["total"]
    oc = _add(env, "05A001AA", [OIL], cash_amount=170000, card_amount=0, debt_amount=150000,
              installment_amount=150000, interval_days=30)
    assert env["owner"].post(f"/api/debts/{_plan(oc)['id']}/writeoff", json={"reason": "other"}).get_json()["ok"]
    r = env["owner"].post("/api/wh/writeoff", json={"product_id": env["pid"], "qty": 2, "reason": "spill"}).get_json()
    assert r["ok"] and r["amount"] == 70000
    day = db.get_day_details(env["head"], _today())
    t = day["totals"]
    assert t["expenses"] == before["expenses"]                       # денег из кассы не брали
    assert t["writeoffs"] == before["writeoffs"] + 150000 + 70000    # но списания видны отдельно
    assert t["outcome"] == before["outcome"]
    assert {w["amount"] for w in day["writeoffs"]} >= {150000, 70000}
    assert any("Клиент 05A001AA" in (w["name"] or "") for w in day["writeoffs"])
    # «Закрытие дня»: в кассе ждём только то, что пришло
    close1 = env["owner"].get("/api/day_close").get_json()
    assert close1["expected"] - close0["expected"] == 170000
    # а в расходах (чистая прибыль) списания остаются
    assert db.get_expense_summary(env["head"])["total"] - spent0 == 220000


def test_old_writeoffs_are_marked_on_update():
    """База точки, обновившейся со старой версии: прежние списания узнаём сами."""
    with sqlite3.connect(":memory:") as c:
        c.row_factory = sqlite3.Row
        c.executescript("""
            CREATE TABLE expense_entries (id INTEGER PRIMARY KEY, shop_id INT, recurring_expense_id INT, category TEXT, amount INT);
            CREATE TABLE installment_plans (id INTEGER PRIMARY KEY, writeoff_expense_id INT);
            INSERT INTO expense_entries VALUES (1,1,NULL,'Аренда',10), (2,1,NULL,'Списанные долги',20),
                                               (3,1,NULL,'Списание товара',30), (4,1,7,'Списание товара',40);
            INSERT INTO installment_plans VALUES (1, 2), (2, NULL);
        """)
        db._migrate_noncash_expenses(c)
        db._migrate_noncash_expenses(c)
        assert [r["non_cash"] for r in c.execute("SELECT non_cash FROM expense_entries ORDER BY id")] == [0, 1, 1, 0]


def test_expense_date_must_be_real_and_not_future(env):
    def post(day):
        return env["owner"].post("/api/expenses", json={"category": "Аренда", "name": "x", "amount": 1000, "expense_date": day})
    assert post(_today()).status_code == 200 and post("").status_code == 200
    for bad in ("2026-13-45", "вчера", _today(3)):
        assert post(bad).status_code == 400, bad


# ---------- правка записи, по которой есть долг ----------

def _debt_record(env, plate):
    return _add(env, plate, [OIL], cash_amount=120000, card_amount=0, debt_amount=200000,
                installment_amount=200000, interval_days=30)


def test_edit_of_record_with_written_off_debt_keeps_cash(env):
    oc = _debt_record(env, "05A002AA")
    db.write_off_installment(_plan(oc)["id"], env["head"], "other")
    rec = _put(env, oc, notes="поправил заметку")
    # раньше списанные 200 000 превращались в наличные
    assert (rec["cash_amount"], rec["card_amount"]) == (120000, 0)
    assert _plan(oc)["status"] == "written_off" and _plan(oc)["total_amount"] == 200000


def test_price_fix_after_writeoff_moves_the_writeoff(env):
    oc = _debt_record(env, "05A003AA")
    db.write_off_installment(_plan(oc)["id"], env["head"], "other")
    exp_id = _plan(oc)["writeoff_expense_id"]
    rec = _put(env, oc, items=[{**OIL, "unit_price": 70000, "total": 280000}])
    plan = _plan(oc)
    assert (rec["cost"], rec["cash_amount"]) == (280000, 120000)
    assert plan["total_amount"] == plan["written_off_amount"] == 160000
    assert _sql("SELECT amount FROM expense_entries WHERE id=?", exp_id)[0]["amount"] == 160000
    # оказалось, что клиент заплатил всё: списания больше нет ни в долгах, ни в расходах
    rec = _put(env, oc, cash_amount=280000)
    assert rec["cash_amount"] == 280000
    assert not _sql("SELECT 1 FROM expense_entries WHERE id=?", exp_id)
    assert _plan(oc) is None or _plan(oc)["status"] == "completed"


def test_phantom_cash_from_old_bug_is_repaired_once(env):
    oc = _debt_record(env, "05A004AA")
    db.write_off_installment(_plan(oc)["id"], env["head"], "other")
    _sql("UPDATE oil_changes SET cash_amount=cost WHERE id=?", oc)   # так портила запись старая ошибка
    for _ in range(2):
        db.init_db()
        assert _rec(oc)["cash_amount"] == 120000


def test_active_debt_follows_price_and_payment(env):
    oc = _debt_record(env, "05A005AA")
    rec = _put(env, oc, items=[{**OIL, "unit_price": 75000, "total": 300000}])
    assert rec["cash_amount"] == 120000 and _plan(oc)["total_amount"] == 180000
    rec = _put(env, oc, cash_amount=0)
    assert rec["cash_amount"] == 0 and _plan(oc)["total_amount"] == 300000


# ---------- правка записи и напоминания ----------

def test_edit_without_touching_interval_keeps_shifted_date(env):
    oc = _add(env, "05A006AA", [OIL])
    _sql("UPDATE oil_changes SET change_date=?, next_change_date=?, reminder_count=2, last_reminder_date=? WHERE id=?",
         _today(-120), _today(-30), _today(-10), oc)
    db.mark_already_changed_elsewhere(oc)                # клиент: «уже поменял» — срок сдвинулся
    shifted = _rec(oc)["next_change_date"]
    assert shifted == _months(3)
    assert _put(env, oc, notes="фильтр был другой")["next_change_date"] == shifted
    # а если мастер исправил сам срок — считаем от даты замены
    assert _put(env, oc, interval_value=5)["next_change_date"] == _months(5, shift=-120)


def test_edit_adds_and_removes_oil(env):
    first = _add(env, "05A007AA", [OIL], mileage=100000, next_mileage=108000)
    _sql("UPDATE oil_changes SET change_date=?, next_change_date=? WHERE id=?", _today(-60), _today(30), first)
    second = _add(env, "05A007AA", [AIR], mileage=104000)
    assert _rec(second)["next_change_date"] == _today(30)        # без масла — прежний срок
    # забыли внести масло — добавили правкой: срок считается от этого визита
    rec = _put(env, second, items=[OIL, AIR], interval_value=3, next_mileage=112000)
    assert rec["next_change_date"] == _months(3) and rec["next_mileage"] == 112000 and rec["reminder_count"] == 0
    # внесли по ошибке — убрали: вернулся срок прошлой замены
    rec = _put(env, second, items=[AIR])
    assert rec["next_change_date"] == _today(30) and rec["next_mileage"] == 108000


def test_edit_adds_and_removes_atf(env):
    oc = _add(env, "05A008AA", [OIL], mileage=50000)
    assert _rec(oc)["atf_next_date"] is None
    rec = _put(env, oc, items=[OIL, ATF])
    assert rec["atf_next_date"] == _months(6) and rec["atf_next_mileage"] == 90000
    rec = _put(env, oc, items=[OIL])
    assert rec["atf_next_date"] is None and rec["atf_next_mileage"] is None


def test_fixing_old_interval_updates_later_visit_without_oil(env):
    first = _add(env, "05A009AA", [OIL])
    second = _add(env, "05A009AA", [AIR])
    _put(env, first, interval_value=6)
    assert _rec(second)["next_change_date"] == _months(6) and _rec(second)["interval_months"] == 6


# ---------- «записался», визиты без масла, удаление ----------

def test_booked_client_comes_for_filter_only(env):
    oc = _add(env, "05A010AA", [OIL])
    _sql("UPDATE oil_changes SET next_change_date=? WHERE id=?", _today(2), oc)
    db.mark_booked(oc)
    second = _add(env, "05A010AA", [AIR])
    assert _rec(oc)["status"] == "done"
    assert _rec(second)["next_change_date"] == _today(2)          # масло ещё впереди — напомним
    env["owner"].delete(f"/api/oil_change/{second}")
    assert _rec(oc)["status"] == "active"                         # удалили — снова действует прошлая


def test_booked_without_reminders_is_reminded_if_not_came(env):
    oc = _add(env, "05A011AA", [OIL])
    _sql("UPDATE oil_changes SET next_change_date=? WHERE id=?", _today(-1), oc)
    db.mark_booked(oc)                                            # записался сам, из «Моего гаража»
    assert oc not in _due_ids()
    _sql("UPDATE oil_changes SET last_reminder_date=? WHERE id=?", _today(-db.FOLLOWUP_INTERVAL_DAYS), oc)
    assert oc in _due_ids()


def test_reminders_stop_for_switched_off_shop(env):
    oc = _add(env, "05A012AA", [OIL], cash_amount=0, debt_amount=320000, installment_amount=320000, interval_days=1)
    _sql("UPDATE oil_changes SET next_change_date=? WHERE id=?", _today(-1), oc)
    _sql("UPDATE installment_plans SET next_due_date=? WHERE oil_change_id=?", _today(-1), oc)
    plan_id = _plan(oc)["id"]
    assert oc in _due_ids()
    assert plan_id in {x["id"] for x in db.get_due_installment_reminders()}
    db.set_shop_active(env["head"], False)
    try:
        assert oc not in _due_ids()
        assert plan_id not in {x["id"] for x in db.get_due_installment_reminders()}
    finally:
        db.set_shop_active(env["head"], True)


def test_base_shows_car_overdue_for_two_months(env):
    oc = _add(env, "05A013AA", [OIL])
    _sql("UPDATE oil_changes SET change_date=?, next_change_date=? WHERE id=?", _today(-150), _today(-60), oc)
    groups = db.base_due(env["head"])["groups"]
    # раньше такой машины не было ни в «Просрочили» (до 30 дней), ни в «Давно не были» (от 180)
    assert "05A013AA" in {x["plate"] for x in groups["lost"]}


def test_miniapp_booking_notifies_shop_once(env):
    oc = _add(env, "05A014AA", [OIL])
    _sql("UPDATE clients SET telegram_id=? WHERE id=(SELECT client_id FROM cars WHERE id=?)", 777014, _rec(oc)["car_id"])

    def garage_car():
        return next(c for c in db.miniapp_garage(777014)["cars"] if c["plate"] == "05A014AA")
    first, again = db.miniapp_book(777014, "05A014AA"), db.miniapp_book(777014, "05A014AA")
    assert first and not first["already"] and again["already"]
    assert garage_car()["booked"] is True
    # не приехал: через несколько дней кнопка снова работает
    _sql("UPDATE nudge_log SET created_at=? WHERE oil_change_id=? AND kind='booked'", _today(-9) + " 10:00:00", oc)
    assert garage_car()["booked"] is False
    assert not db.miniapp_book(777014, "05A014AA")["already"]


def test_atf_changed_elsewhere_moves_date(env):
    oc = _add(env, "05A015AA", [OIL, ATF], mileage=60000)
    _sql("UPDATE oil_changes SET atf_next_date=?, atf_reminder_count=1 WHERE id=?", _today(-1), oc)
    db.mark_atf_changed_elsewhere(oc)
    rec = _rec(oc)
    assert rec["atf_next_date"] == _months(6) and rec["atf_reminder_count"] == 0
    assert rec["next_change_date"] == _months(3)                  # моторное масло не тронули


# ---------- рассылки ----------

def test_broadcast_resumes_after_restart(env):
    for plate, tg in (("05A016AA", 888001), ("05A017AA", 888002)):
        oc = _add(env, plate, [AIR])
        _sql("UPDATE clients SET telegram_id=? WHERE id=(SELECT client_id FROM cars WHERE id=?)", tg, _rec(oc)["car_id"])
    people = [c for c in db.get_all_linked_clients(env["head"]) if str(c["telegram_id"]).startswith("888")]
    bid = db.create_broadcast(env["head"], "Скидка")
    db.mark_broadcast_sending(bid)
    db.broadcast_progress(bid, people[0]["id"], 1, 0)             # сервер перезапустился после первого
    assert not db.broadcast_allowed(env["head"])
    db.resume_interrupted_broadcasts()
    pend = db.get_pending_broadcast()
    assert pend["id"] == bid and pend["last_client_id"] == people[0]["id"] and pend["total_sent"] == 1

    import bot
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, **kw):
            sent.append(int(chat_id))

    class Ctx:
        pass
    ctx = Ctx()
    ctx.bot = Bot()
    res = asyncio.run(bot.send_broadcast_to_all(ctx, env["head"], pend["message"], broadcast=pend))
    assert int(people[0]["telegram_id"]) not in sent and 888002 in sent
    assert res[0] == 1 + len(sent)
    db.mark_broadcast_done(bid, *res)


# ---------- «Клиент привёз своё масло» ----------

OWN = {"key": "fluid_0", "name": "Моторное масло", "brand": "Shell (привёз клиент)", "qty": 4, "unit_price": 0,
       "total": 0, "own": 1}
WORK = {"key": "other", "name": "Прочее: Работа", "unit_price": 50000, "qty": 1, "total": 50000}


def test_client_own_oil_is_a_real_change_but_not_a_sale(env):
    stock = _sql("SELECT stock_qty FROM products WHERE id=?", env["pid"])[0]["stock_qty"]
    # даже если браузер пришлёт цену и товар — «своё» бесплатно и со склада не уходит
    oc = _add(env, "05F001AA", [{**OWN, "unit_price": 70000, "total": 280000, "product_id": env["pid"]}, WORK],
              next_mileage=95000, mileage=87000)
    rec = _rec(oc)
    assert (rec["cost"], rec["cash_amount"]) == (50000, 50000)
    it = json.loads(rec["items_json"])[0]
    assert it["own"] == 1 and it["total"] == 0 and not it.get("product_id")
    assert rec["next_change_date"] == _months(3) and rec["next_mileage"] == 95000   # напоминание придёт
    assert _sql("SELECT stock_qty FROM products WHERE id=?", env["pid"])[0]["stock_qty"] == stock
    # в «что продаётся», «часто берут» и наборах чужого масла нет
    brands = json.dumps(db.get_brand_breakdown(env["head"], _today(), _today()), ensure_ascii=False)
    assert "Shell" not in brands
    assert "Shell" not in json.dumps(db.get_frequent_items(env["head"]), ensure_ascii=False)
    # только своё масло, без работы: сумма 0, но замена есть
    rec = _rec(_add(env, "05F002AA", [OWN]))
    assert rec["cost"] == 0 and rec["next_change_date"]
    assert env["owner"].get("/api/stats/profit?from=%s&to=%s" % (_today(), _today())).status_code in (200, 404)


# ---------- Номер: русские и латинские буквы — одна машина ----------

@pytest.mark.parametrize("typed,stored", [
    ("01А123ВС", "01A123BC"),        # кириллица
    ("01 a 123 bc", "01A123BC"), ("01-A-123-BC", "01A123BC"), ("01\u00a0A123BC", "01A123BC"),
    ("А123ВС77", "A123BC77"), ("01 123 ААА", "01123AAA"),
    ("БЕЗ НОМЕРА", "БЕЗНОМЕРА"), ("ТРАКТОР-1", "ТРАКТОР-1"), ("#SALE", "#SALE"), ("", ""), (None, ""),
])
def test_plate_one_form(typed, stored):
    assert db.normalize_plate(typed) == stored


def test_same_car_typed_in_cyrillic_is_found(env):
    a = _add(env, "05Н001ВС", [OIL])     # русская раскладка
    b = _add(env, "05H001BC", [OIL])     # латинская
    assert _rec(a)["car_id"] == _rec(b)["car_id"]
    assert _rec(a)["status"] == "done" and _rec(b)["status"] == "active"
    hist = env["owner"].get("/api/history/05Н001ВС").get_json()
    assert len(hist["history"]) == 2


def test_old_cyrillic_cards_are_joined(env):
    sid = env["head"]
    with db.get_conn() as c:
        def client(name, phone):
            return c.execute("INSERT INTO clients (shop_id, full_name, phone, link_token) VALUES (?, ?, ?, ?)",
                             (sid, name, phone, db.generate_token())).lastrowid

        def car(plate, cid, token):
            return c.execute("INSERT INTO cars (shop_id, plate_number, client_id, passport_token) VALUES (?, ?, ?, ?)",
                             (sid, plate, cid, token)).lastrowid
        one, two, three = client("Один", "901"), client("Два", "902"), client("Три", "903")
        only_cyr = car("05К100КК", one, "pt-1")
        lat, cyr = car("05K200KK", two, "pt-2"), car("05К200КК", two, "pt-3")
        other_lat, other_cyr = car("05K300KK", one, "pt-4"), car("05К300КК", three, "pt-5")
        c.commit()
    # у латинской карточки последний визит — фильтр, масло меняли в «русской»
    oil, _ = db.add_oil_change(cyr, 1000, None, None, False, None, 3, items=[dict(OIL)], next_mileage=9000)
    air, _ = db.add_oil_change(lat, 1500, None, None, False, None, 3, items=[dict(AIR)])
    with db.get_conn() as c:
        out = db._migrate_plate_letters(c)
    assert (out["renamed"], out["merged"], out["left"]) == (1, 1, 1)
    plates = {r["id"]: r["plate_number"] for r in _sql("SELECT id, plate_number FROM cars WHERE shop_id=?", sid)}
    assert plates[only_cyr] == "05K100KK" and cyr not in plates
    assert _rec(oil)["car_id"] == lat and _rec(oil)["status"] == "done"
    last = _rec(air)
    assert last["status"] == "active" and last["next_mileage"] == 9000 and last["next_change_date"] == _months(3)
    # старая ссылка на паспорт (QR у клиента) продолжает открываться
    assert db.get_car_by_passport_token("pt-3")[0]["plate_number"] == "05K200KK"
    # разные владельцы — сами не объединяем, и каждая карточка открывается своя
    assert db.find_car(sid, "05К300КК")["id"] == other_cyr and db.find_car(sid, "05K300KK")["id"] == other_lat
    with db.get_conn() as c:   # второй запуск ничего не меняет
        assert db._migrate_plate_letters(c) == {"renamed": 0, "merged": 0, "left": 1}
    _sql("DELETE FROM cars WHERE id=?", other_cyr)


# ---------- Форма замены: защита от случайных записей, чек клиенту ----------

def test_bad_plate_and_bad_bonus_leave_nothing_behind(env):
    post = env["owner"].post
    assert post("/api/add", json={"plate": "  ", "owner_name": "X", "items": [OIL]}).status_code == 400
    assert post("/api/add", json={"plate": "#sale", "owner_name": "X", "items": [OIL]}).status_code == 400
    _add(env, "05G001AA", [OIL], owner_phone="+998901112233")
    # машину продали, но в чеке ошибка (бонус не со склада) — владелец остаётся прежним
    r = post("/api/add", json={"plate": "05G001AA", "owner_name": "Новый", "owner_phone": "+998907778899",
                               "new_owner": True, "items": [OIL, {"name": "Подарок", "qty": 1, "bonus": 1}]})
    assert r.status_code == 400
    assert db.get_car_history(env["head"], "05G001AA")[0]["owner_name"] == "Клиент 05G001AA"


def test_client_receipt_matches_saved_record(env):
    import webapp
    oc = _add(env, "05G002AA", [{**OIL, "qty": 4.5, "total": 360000}, {**AIR, "qty": 2, "total": 100000}, OWN | {"key": "fluid_1"}],
              cash_amount=100000, card_amount=50000, discount=10000, debt_amount=1, installment_amount=300000,
              interval_days=14, next_mileage=98000, mileage=90000)
    rec = db.get_oil_change_for_shop(oc, env["head"])
    shop = db.get_shop(env["head"])
    ru, uz = webapp.service_receipt_text(shop, rec, "ru"), webapp.service_receipt_text(shop, rec, "uz")
    assert "4,5 л" in ru and "2 шт" in ru                       # фильтры — штуки, а не литры
    assert "Итого: 450 000 сум" in ru and "Скидка: −10 000" in ru
    assert "Наличными: 100 000" in ru and "Картой: 50 000" in ru and "В долг: 300 000" in ru
    assert "бесплатно" in ru and "98 000 км" in ru
    assert (datetime.now() + relativedelta(months=3)).strftime("%d.%m.%Y") in ru
    assert "Qarzga: 300 000 so'm" in uz and "2 dona" in uz and "{" not in ru + uz


# ---------- Долг погасили переводом: это не наличные в кассе ----------

def test_debt_paid_by_card_is_not_in_the_cash_box(env):
    own, emp, day = env["owner"], env["emp"], _today()
    oc = _add(env, "05J001AA", [OIL], cash_amount=0, card_amount=0, debt_amount=1, installment_amount=320000, interval_days=14)
    plan = _plan(oc)["id"]
    before = own.get("/api/day_close").get_json()
    staff0 = before["staff_cash"]
    assert own.post(f"/api/debts/{plan}/pay", json={"amount": 100000, "method": "card"}).get_json()["ok"]
    assert own.post(f"/api/debts/{plan}/pay", json={"amount": 50000}).get_json()["ok"]             # как раньше — наличные
    assert emp.post(f"/api/debts/{plan}/pay", json={"amount": 30000, "method": "card"}).get_json()["ok"]
    after = own.get("/api/day_close").get_json()
    t0, t1 = before["totals"], after["totals"]
    assert t1["repaid"] - t0["repaid"] == 180000 and t1["repaid_card"] - t0.get("repaid_card", 0) == 130000
    assert after["expected"] - before["expected"] == 50000 and after["staff_cash"] == staff0
    assert t1["cash"] == t0["cash"] and t1["card"] == t0["card"]        # выручка дня по способам не меняется
    rows = {(r["amount"], r["method"]) for r in db.get_day_details(env["head"], day)["repaid"]}
    assert {(100000, "card"), (50000, "cash"), (30000, "card")} <= rows
    # закрытие дня запоминает эту часть отдельно
    done = db.close_day(env["head"], day, after["expected"], after["settings"]["float_start"])
    assert done["ok"], done
    saved = db.get_day_closing(env["head"], day)
    assert saved["repaid_card"] == t1["repaid_card"] and saved["counted"] == saved["expected"]
    _sql("DELETE FROM day_closings WHERE shop_id=?", env["head"])


def test_cancelled_payment_is_not_counted_anywhere(env):
    oc = _add(env, "05J002AA", [OIL], cash_amount=0, card_amount=0, debt_amount=1, installment_amount=320000, interval_days=14)
    plan = _plan(oc)["id"]
    env["owner"].post(f"/api/debts/{plan}/pay", json={"amount": 120000})
    pay = _sql("SELECT id FROM installment_payments WHERE plan_id=?", plan)[0]["id"]
    assert env["owner"].post(f"/api/debts/{plan}/payments/{pay}/cancel").get_json()["ok"]
    d = next(x for x in db.get_active_debts(env["head"]) if x["id"] == plan)
    assert (d["payments_count"], d["payments_all"], d["paid_amount"]) == (0, 1, 0)
    import winback
    car = _rec(oc)["car_id"]
    winback.log_nudge(env["head"], car, "debt")
    total = winback.report([env["head"]], _today(), _today())["debts"]["sum"]
    env["owner"].post(f"/api/debts/{plan}/pay", json={"amount": 20000})
    assert winback.report([env["head"]], _today(), _today())["debts"]["sum"] - total == 20000


# ---------- Клиенты и машины ----------

def test_one_client_for_one_phone_however_typed(env):
    ids = {db.get_or_create_client(env["head"], "Ali", p)["id"] if isinstance(db.get_or_create_client(env["head"], "Ali", p), dict)
           else db.get_or_create_client(env["head"], "Ali", p)
           for p in ("+998 90 555-44-33", "998905554433", "905554433", "90 555 44 33")}
    assert len(ids) == 1
    # тот же хвост номера, но другая страна — другой человек
    other = db.get_or_create_client(env["head"], "Ivan", "+7 990 555-44-33")
    assert (other["id"] if isinstance(other, dict) else other) not in ids


def test_owner_is_not_changed_when_new_plate_is_taken(env):
    _add(env, "05K001AA", [OIL], owner_phone="+998901000001")
    _add(env, "05K002AA", [OIL], owner_phone="+998901000002")
    r = env["owner"].put("/api/car/05K001AA", json={"new_plate": "05K002AA", "plate_number": "05K002AA",
                                                    "owner_name": "Чужой", "owner_phone": "+998909999999"})
    assert r.status_code >= 400
    assert db.get_car_history(env["head"], "05K001AA")[0]["owner_name"] == "Клиент 05K001AA"


def test_delete_car_returns_only_todays_goods(env):
    item = {**OIL, "product_id": env["pid"], "name": "A5 OIL", "unit_price": 50000, "total": 200000}
    stock = lambda: _sql("SELECT stock_qty FROM products WHERE id=?", env["pid"])[0]["stock_qty"]
    s0 = stock()
    old = _add(env, "05L001AA", [item])
    _sql("UPDATE oil_changes SET change_date=?, created_at=? WHERE id=?", _today(-40), _today(-40) + " 10:00:00", old)
    debt = _add(env, "05L001AA", [item], cash_amount=0, card_amount=0, debt_amount=1, installment_amount=200000, interval_days=14)
    assert stock() == s0 - 8
    assert env["owner"].post(f"/api/debts/{_plan(debt)['id']}/writeoff", json={"reason": "не платит"}).get_json()["ok"]
    exp = _plan(debt)["writeoff_expense_id"]
    assert exp and _sql("SELECT 1 FROM expense_entries WHERE id=?", exp)
    car = _rec(old)["car_id"]
    _sql("INSERT INTO reviews (shop_id, car_id, oil_change_id, tg_id, rating, created_at) VALUES (?, ?, ?, 1, 2, ?)",
         env["head"], car, old, _today() + " 10:00:00")
    assert env["owner"].delete("/api/car/05L001AA").get_json()["ok"]
    assert stock() == s0 - 4                                    # старое масло уже залито — не возвращаем
    assert not _sql("SELECT 1 FROM expense_entries WHERE id=?", exp)
    assert _sql("SELECT rating FROM reviews WHERE car_id=?", car)[0]["rating"] == 2   # плохой отзыв так не стереть


def test_store_count_never_exceeds_total(env):
    pid = db.create_product(env["head"], "filter_oil", "A5 F", "pc", 20000, 10000, 10)
    pid = pid["id"] if isinstance(pid, dict) else pid
    _sql("UPDATE products SET stock_qty=1, shop_qty=4 WHERE id=?", pid)      # основной склад ушёл в минус
    assert db.set_store_count(pid, env["head"], 5)[0]
    p = _sql("SELECT stock_qty, shop_qty FROM products WHERE id=?", pid)[0]
    assert p["shop_qty"] == 5 and p["stock_qty"] == 5


# ---------- Повтор запроса, вход, язык ошибок ----------

def test_request_id_does_not_remember_a_refusal(env):
    h = {"X-Request-Id": "a5-retry-1"}
    sid = env["head"]
    body = {"plate": "05M001AA", "owner_name": "R", "items": [OIL], "interval_value": 3}
    _sql("UPDATE shops SET paid_until=? WHERE id=?", _today(-30), sid)
    r = env["owner"].post("/api/add", json=body, headers=h)
    assert r.status_code == 402
    _sql("UPDATE shops SET paid_until='2099-01-01' WHERE id=?", sid)
    r = env["owner"].post("/api/add", json=body, headers=h).get_json()     # оплатили и нажали ещё раз
    assert r["ok"], r
    again = env["owner"].post("/api/add", json=body, headers=h).get_json()
    assert again["oc_id"] == r["oc_id"]                                    # а дубль не создаётся
    assert len(_sql("SELECT 1 FROM oil_changes oc JOIN cars c ON c.id=oc.car_id WHERE c.plate_number='05M001AA'")) == 1


def test_login_ignores_letter_case_and_keeps_language(env):
    import webapp
    cl = webapp.app.test_client()
    assert cl.post("/login", data={"username": " A5_Head ", "password": PW}).status_code in (302, 303)
    assert webapp.app.test_client().post("/login", data={"username": "A5_EMP", "password": PW}).status_code in (302, 303)
    assert db.username_taken("A5_HEAD") and db.username_taken("a5_Emp") and not db.username_taken("a5_free")
    assert not db.username_taken("A5_HEAD", except_shop_id=env["head"])
    assert db.find_shop_by_username("A5_HEAD")["id"] == env["head"]
    assert db.find_shop_by_username("a5_emp") is None
    html = webapp.app.test_client().post("/login", data={"username": "Usta <b>", "password": "x"}).get_data(as_text=True)
    assert "Usta &lt;b&gt;" in html                                       # логин остаётся в поле, но безопасно
    uz = webapp.app.test_client().get("/login", headers={"Accept-Language": "uz-UZ,uz;q=0.9"}).get_data(as_text=True)
    assert "Parol" in uz


def test_server_errors_in_uzbek(env):
    import errors_uz
    sid = env["head"]
    _sql("UPDATE shops SET language='uz' WHERE id=?", sid)
    try:
        r = env["owner"].post("/api/products/999999/restock", json={"quantity": 1, "purchase_price": 1})
        assert (r.status_code, r.get_json()["error"]) == (404, errors_uz.ERR_UZ["товар не найден"])
    finally:
        _sql("UPDATE shops SET language='ru' WHERE id=?", sid)
    r = env["owner"].post("/api/products/999999/restock", json={"quantity": 1, "purchase_price": 1})
    assert r.get_json()["error"] == "товар не найден"


@pytest.mark.parametrize("url", ["/api/stats/profit", "/api/stats/brands", "/api/stats/top_products", "/api/stats/revenue_range"])
def test_bad_dates_are_a_clear_error(env, url):
    r = env["owner"].get(url + "?from=2026-99-99&to=2026-01-01")
    assert r.status_code in (400, 404)


def test_restock_rejects_impossible_values(env):
    for bad in ({"restock_date": "2026-13-45"}, {"restock_date": _today(5)}, {"purchase_price": -5}):
        r = env["owner"].post(f"/api/products/{env['pid']}/restock", json={"quantity": 1, "purchase_price": 35000, **bad})
        assert r.status_code == 400, bad


def test_qr_is_drawn_by_our_server(env):
    import webapp
    r = env["owner"].get("/api/qr.svg?d=https%3A%2F%2Ft.me%2Fbot%3Fstart%3Dabc")
    assert r.status_code == 200 and r.mimetype == "image/svg+xml" and b"<svg" in r.data
    assert webapp.app.test_client().get("/api/qr.svg?d=x").status_code in (302, 401, 403)
    src = open(webapp.__file__, encoding="utf-8").read() + open(webapp.os.path.join(
        webapp.os.path.dirname(webapp.__file__), "panel_template.py"), encoding="utf-8").read()
    assert "api.qrserver.com" not in src and "chart.googleapis.com" not in src


# ---------- Бот: история клиента, паспорт PDF, обещанная скидка ----------

def test_bot_history_has_no_none_and_fits_telegram():
    import bot
    h = {"change_date": "2026-12-05", "service_type": None, "filter_changed": 0, "oil_brand": None, "mileage": None,
         "cost": None, "next_change_date": None, "next_mileage": None, "notes": None}
    text = bot.history_entry(h, "ru")
    assert "None" not in text and "05.12.2026" in text and "Замена масла" in text
    full = {**h, "oil_brand": "Shell", "mileage": 87000, "cost": 320000, "next_change_date": "2027-03-05",
            "next_mileage": 95000, "notes": "x" * 9000, "filter_changed": 1}
    uz = bot.history_entry(full, "uz")
    assert "87 000 km" in uz and "05.03.2027 · 95 000 km" in uz and "320 000 so'm" in uz
    msgs = bot.split_text("head", [bot.history_entry({**full, "notes": "y" * 700}, "ru") for _ in range(15)] + [uz])
    assert len(msgs) > 1 and all(0 < len(m) <= 4096 for m in msgs) and msgs[0].startswith("head")


def test_passport_pdf_survives_any_name_and_shows_whole_history(env):
    import webapp
    a = _add(env, "05N001AA", [{**OIL, "brand": "A&B <x>"}, OWN | {"key": "fluid_1"}], mileage=90000)
    _sql("UPDATE clients SET full_name='O''g''li & <b>Co' WHERE id=(SELECT client_id FROM cars WHERE id=?)", _rec(a)["car_id"])
    token = _sql("SELECT passport_token FROM cars WHERE id=?", _rec(a)["car_id"])[0]["passport_token"]
    cl = webapp.app.test_client()
    for lang in ("ru", "uz"):
        r = cl.get(f"/passport/{token}/pdf?lang={lang}")
        assert r.status_code == 200 and r.data[:4] == b"%PDF"
    assert cl.get("/passport/нет-такого/pdf").status_code == 404
    page = cl.get(f"/passport/{token}?lang=uz").get_data(as_text=True)
    assert "/pdf?lang=uz" in page and "Servis pasporti" in page


def test_promised_discount_is_shown_until_client_comes(env):
    import winback
    oc = _add(env, "05P001AA", [OIL])
    car = _rec(oc)["car_id"]
    _sql("UPDATE oil_changes SET change_date=?, created_at=? WHERE id=?", _today(-160), _today(-160) + " 10:00:00", oc)
    hist = lambda: env["emp"].get("/api/history/05P001AA").get_json()["promo"]
    assert hist() is None
    winback.log_nudge(env["head"], car, "winback2", oc, 10)
    assert hist() == {"pct": 10, "until": _today(7)}
    _sql("UPDATE nudge_log SET created_at=? WHERE car_id=?", _today(-8) + " 11:00:00", car)
    assert hist() is None                                       # 7 дней прошло
    _sql("UPDATE nudge_log SET created_at=? WHERE car_id=?", _today(-1) + " 11:00:00", car)
    assert hist()["pct"] == 10
    _add(env, "05P001AA", [OIL])                                # приехал — обещание выполнено
    assert hist() is None


def test_undelivered_winback_is_not_our_merit(env):
    import winback
    oc = _add(env, "05P002AA", [OIL])
    car = _rec(oc)["car_id"]
    _sql("UPDATE oil_changes SET change_date=?, created_at=?, next_change_date=? WHERE id=?",
         _today(-130), _today(-130) + " 10:00:00", _today(-40), oc)
    client = _sql("SELECT client_id FROM cars WHERE id=?", car)[0]["client_id"]
    _sql("UPDATE clients SET telegram_id='777001' WHERE id=?", client)
    mode = db.get_feature_modes().get("winback")
    db.set_feature_mode("winback", "all")
    due = [x for x in winback.due_winbacks() if x["oc_id"] == oc]
    assert [x["step"] for x in due] == [1]
    winback.log_nudge(env["head"], car, "failed1", oc)          # бот заблокирован
    _sql("UPDATE nudge_log SET created_at=? WHERE car_id=?", _today(-6) + " 11:00:00", car)
    assert not [x for x in winback.due_winbacks() if x["oc_id"] == oc]
    if mode:
        db.set_feature_mode("winback", mode)
    _add(env, "05P002AA", [OIL])
    rows = winback.report([env["head"]], _today(), _today())["rows"]
    assert "05P002AA" not in [r["plate"] for r in rows]


class _Bot:
    """Подставной Telegram: кто в blocked — остановил бота."""
    def __init__(self, blocked=()):
        self.blocked, self.sent = set(map(str, blocked)), []

    async def send_message(self, chat_id, text, **kw):
        from telegram.error import Forbidden
        if str(chat_id) in self.blocked:
            raise Forbidden("bot was blocked by the user")
        self.sent.append((str(chat_id), text))


def test_blocked_bot_client_gets_sms(env, monkeypatch):
    import types
    import bot
    oc = _add(env, "05Q001AA", [OIL], owner_phone="+998901234567")
    _sql("UPDATE oil_changes SET next_change_date=?, change_date=? WHERE id=?", _today(-1), _today(-95), oc)
    _sql("UPDATE clients SET telegram_id='888777' WHERE id=(SELECT client_id FROM cars WHERE id=?)", _rec(oc)["car_id"])
    item = {**db.reminder_item(oc), "sms_enabled": 1, "due_oil": True, "due_atf": False}
    texts = []
    monkeypatch.setattr(bot.widgets, "send_reminder_widget", lambda *a, **k: (False, "blocked"))
    monkeypatch.setattr(bot.sms, "send_sms", lambda sid, e, p, phone, text: (texts.append((phone, text)) or True, None))
    ctx = types.SimpleNamespace(bot=_Bot(blocked=["888777"]))
    asyncio.run(bot._send_one_reminder(ctx, item, {}))
    assert len(texts) == 1 and "05Q001AA" in texts[0][1]
    assert _rec(oc)["reminder_count"] == 1
    # SMS выключены — просто отмечаем, чтобы не пробовать каждый час
    asyncio.run(bot._send_one_reminder(ctx, {**item, "sms_enabled": 0}, {}))
    assert len(texts) == 1 and _rec(oc)["reminder_count"] == 2
    # заработает доставка в Telegram — SMS не тратим
    ctx.bot.blocked = set()
    asyncio.run(bot._send_one_reminder(ctx, item, {}))
    assert len(texts) == 1 and len(ctx.bot.sent) == 1


def test_discount_never_makes_services_negative(env):
    b0 = db.get_profit_breakdown(env["head"], _today(), _today())
    item = {**OIL, "product_id": env["pid"], "name": "A5 OIL", "unit_price": 50000, "total": 200000}
    _add(env, "05Q002AA", [item], discount=20000, cash_amount=180000)                   # только товар
    b1 = db.get_profit_breakdown(env["head"], _today(), _today())
    assert b1["services"] == b0["services"] and b1["goods_profit"] - b0["goods_profit"] == 60000 - 20000
    _add(env, "05Q003AA", [item, WORK], discount=70000, cash_amount=180000)             # работа 50 000 + товар
    b2 = db.get_profit_breakdown(env["head"], _today(), _today())
    assert b2["services"] == b1["services"] and b2["goods_profit"] - b1["goods_profit"] == 60000 - 20000
    assert b2["profit"] - b1["profit"] == 60000 + 50000 - 70000


def test_deleted_branch_leaves_no_data(env):
    br = db.create_branch_shop(env["head"], "a5_branch_del", PW, shop_name="A5 del")
    bid = br["id"]
    cid = db.get_or_create_client(bid, "X", "+998901111199")
    cid = cid["id"] if isinstance(cid, dict) else cid
    car = db.create_or_update_car(bid, "05R001AA", cid)
    db.add_oil_change(car, 1000, None, None, False, None, 3, items=[dict(OIL)])
    now = _today() + " 10:00:00"
    _sql("INSERT INTO car_queue (shop_id, plate, owner_phone, status, token, created_at) VALUES (?, '05R001AA', '+998901111199', 'wait', 'a5tok', ?)", bid, now)
    _sql("INSERT INTO nudge_log (shop_id, car_id, kind, created_at) VALUES (?, ?, 'remind', ?)", bid, car, now)
    _sql("INSERT INTO home_layouts (owner_key, ids) VALUES (?, '[]')", f"{bid}:0")
    assert db.delete_branch_with_data(bid)
    for (t,) in [tuple(r.values()) for r in _sql("SELECT name FROM sqlite_master WHERE type='table'")]:
        if "shop_id" in {r["name"] for r in _sql(f"PRAGMA table_info({t})")}:
            assert not _sql(f"SELECT 1 FROM {t} WHERE shop_id=?", bid), t
    assert not _sql("SELECT 1 FROM home_layouts WHERE owner_key LIKE ?", f"{bid}:%")


# ---------- склад: «мало», новые товары, создание товара ----------

def _product(env, name, stock, **kw):
    r = env["owner"].post("/api/products", json={"category": "motor_oil", "name": name, "sell_price": 50000,
                                                 "purchase_price": 35000, "initial_stock": stock, **kw})
    return r.status_code, r.get_json()


def test_low_stock_by_sales_speed_not_fixed_number(env):
    _, slow = _product(env, "A5 SLOW", 4)
    _, fast = _product(env, "A5 FAST", 60)
    slow, fast = slow["product"]["id"], fast["product"]["id"]
    # товар завели 40 дней назад; «быстрый» уходит по 10 л в день, «медленный» не продаётся
    _sql("UPDATE products SET created_at=? WHERE id IN (?, ?)", _today(-40) + " 10:00:00", slow, fast)
    for i in range(1, 29):
        oc = _add(env, f"05S{i:03d}AA", [{**OIL, "product_id": fast, "name": "A5 FAST", "qty": 1, "total": 50000}])
        _sql("UPDATE oil_changes SET change_date=? WHERE id=?", _today(-i), oc)
    _sql("UPDATE products SET stock_qty=5 WHERE id=?", fast)
    low = {p["id"]: p for p in db.get_low_stock_products(env["head"])}
    assert fast in low and low[fast]["days_left"] <= 7
    assert slow not in low                                     # не продаётся — это «лежит», а не «мало»


def test_product_duplicates_and_bad_numbers(env):
    code, d = _product(env, "A5 DUP", 3)
    assert code == 200 and d["ok"]
    code, d = _product(env, "  a5   dup ", 7)
    assert code == 400 and not d["ok"]
    assert len(_sql("SELECT 1 FROM products WHERE shop_id=? AND UPPER(name)='A5 DUP'", env["head"])) == 1
    for bad in ({"initial_stock": -5}, {"initial_stock": "nan"}, {"initial_stock": 1e18}, {"sell_price": -1},
                {"purchase_price": -100}):
        code, d = _product(env, "A5 BAD", bad.pop("initial_stock", 1), **bad)
        assert code == 400 and not d["ok"], bad
    assert not _sql("SELECT 1 FROM products WHERE shop_id=? AND name='A5 BAD'", env["head"])


def test_huge_number_is_input_error_not_crash(env):
    assert env["owner"].post("/api/stats/plan", json={"amount": 10 ** 30}).status_code == 400


# ---------- запись без интернета: срок долга — от настоящей даты ----------

def test_offline_record_moves_debt_due_date(env):
    oc = _add(env, "05S901AA", [OIL], cash_amount=0, card_amount=0, debt_amount=320000,
              installment_amount=320000, interval_days=30)
    assert _plan(oc)["next_due_date"] == _today(30)
    db.apply_offline_time(oc, env["head"], datetime.now() - timedelta(days=2))
    assert _rec(oc)["change_date"] == _today(-2) and _plan(oc)["next_due_date"] == _today(28)


# ---------- статистика: прогноз месяца, часы, очередь ----------

def test_month_forecast_uses_full_days(env):
    s = db.create_shop("a5_forecast", PW, shop_name="A5 F")
    car = db.get_walkin_car(s["id"])
    db.set_month_plan(s["id"], 31_000_000)

    def add(day, cost):
        _sql("INSERT INTO oil_changes (car_id, change_date, cost, items_json) VALUES (?, ?, ?, '[]')", car, day, cost)
    from datetime import date
    for i in range(1, 30):                                     # 29 дней до 1 марта — ровно по миллиону
        add((date(2026, 3, 1) - timedelta(days=i)).isoformat(), 1_000_000)
    p = db.stats_analytics(s["id"], today=date(2026, 3, 1))["plan"]
    assert p["forecast"] == 31_000_000 and p["per_day"] == 1_000_000 and p["need_per_day"] == 1_000_000
    add("2026-03-01", 1_000_000)
    p = db.stats_analytics(s["id"], today=date(2026, 3, 2))["plan"]   # утро 2-го: сегодня ещё пусто
    assert p["forecast"] == 31_000_000 and p["need_per_day"] == 1_000_000
    add("2026-03-02", 3_000_000)
    p = db.stats_analytics(s["id"], today=date(2026, 3, 2))["plan"]   # сильный день уже в прогнозе
    assert p["forecast"] == 1_000_000 + 3_000_000 + 29 * 1_000_000


def test_queue_average_ignores_unknown_start(env):
    s = db.create_shop("a5_queue", PW, shop_name="A5 Q")["id"]
    base = datetime.now() - timedelta(hours=4)
    for i in range(3):
        q = db.queue_add(s, f"05T{i:03d}AA")
        _sql("UPDATE car_queue SET created_at=? WHERE id=?", base.strftime("%Y-%m-%d %H:%M:%S"), q["id"])
        assert db.queue_set_status(s, q["id"], "done")["started_at"] is None
    assert db.queue_avg_minutes(s) == db.QUEUE_DEFAULT_MIN      # ждали 4 часа — это не время замены


# ---------- отзыв: текст можно стереть ----------

def test_review_comment_can_be_erased(env):
    import points
    old = db.get_feature_modes().get(points.FEATURE)
    db.set_feature_mode(points.FEATURE, "all")
    try:
        oc = _add(env, "05S902AA", [OIL])
        _sql("UPDATE clients SET telegram_id='55512' WHERE id=(SELECT client_id FROM cars WHERE id=?)", _rec(oc)["car_id"])
        assert points.save_review(55512, oc, 2, [], "Долго ждал")["ok"]
        assert points.save_review(55512, oc, 3)["ok"]                          # из бота — только звёзды
        assert _sql("SELECT comment FROM reviews WHERE oil_change_id=?", oc)[0]["comment"] == "Долго ждал"
        assert points.save_review(55512, oc, 5, [], "")["ok"]                  # человек стёр текст
        assert _sql("SELECT comment FROM reviews WHERE oil_change_id=?", oc)[0]["comment"] is None
    finally:
        db.set_feature_mode(points.FEATURE, old or "off")


# ---------- админка: координаты, «в пересчёте на месяц», отсрочка ----------

def test_admin_coords_and_income(env, monkeypatch):
    import admin_routes
    for bad in ({"lat": "abc", "lon": 1}, {"lat": 100, "lon": 69}, {"lat": 41.3}, {"lat": "nan", "lon": 1}):
        with pytest.raises(ValueError):
            admin_routes._coords(bad)
    assert admin_routes._coords({"lat": "", "lon": None}) == (None, None)
    assert admin_routes._coords({"lat": "41.3111", "lon": "69.2797"}) == (41.3111, 69.2797)
    s = db.create_shop("a5_income", PW, shop_name="A5 Income")["id"]
    ym = lambda n: (datetime.now().replace(day=1) + relativedelta(months=n)).strftime("%Y-%m")
    before = sum(db.get_income_overview()["months_spread"])
    _sql("INSERT INTO sub_payments (shop_id, kind, months, amount, status, created_at, decided_at) "
         "VALUES (?, 'extend', 12, 1200000, 'confirmed', ?, ?)", s, ym(-12) + "-15 10:00:00", ym(-12) + "-15 10:00:00")
    # год оплачен 12 месяцев назад: 11 из 12 месяцев ещё видны на графике
    assert sum(db.get_income_overview()["months_spread"]) - before == 1_100_000


# ---------- «Закрыть день»: приложение открыто с вечера ----------

def test_day_close_tells_what_today_is(env):
    for who in ("owner", "emp"):
        d = env[who].get("/api/day_close").get_json()
        assert d["today"] == _today(), who
        old = env[who].get("/api/day_close?day=" + _today(-1)).get_json()
        assert old["day"] == _today(-1) and old["today"] == _today(), who


def test_broadcast_status_in_both_languages():
    import i18n
    for lang in ("ru", "uz"):
        texts = i18n.get_texts(lang)
        assert all(texts.get("broadcast_st_" + s) for s in ("pending", "sending", "done")), lang


# ---------- тексты: новый блок не должен молча менять чужую подпись ----------

def test_texts_are_not_overwritten_by_accident():
    """Один ключ на два разных места: последний блок i18n.py заменял текст
    первого («Без цены закупки: {sum}» в карточке поставщика)."""
    import ast
    import collections
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "i18n.py")
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    seen = collections.defaultdict(set)
    for node in tree.body:
        name = data = None
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name, data = node.targets[0].id, node.value
        elif (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and node.value.args
              and isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "update"):
            name, data = getattr(node.value.func.value, "id", None), node.value.args[0]
        if name not in ("RU", "UZ") or not isinstance(data, ast.Dict):
            continue
        for k, v in zip(data.keys, data.values):
            if isinstance(k, ast.Constant):
                seen[(name, k.value)].add(ast.dump(v))
    # тексты, которые поздний блок переписал намеренно
    known = {"sup_delete", "sup_delete_confirm", "sup_deleted", "bot_supplier_debt", "sub_expired_text",
             "sub_bot_blocked", "trial_bot_blocked", "vin_ph", "vs_title"}
    assert {k for (_, k), v in seen.items() if len(v) > 1} <= known


def test_translations_have_same_placeholders():
    import re
    import i18n
    assert set(i18n.RU) == set(i18n.UZ)
    ph = lambda s: set(re.findall(r"\{(\w+)\}", s)) if isinstance(s, str) else set()
    assert [k for k in i18n.RU if ph(i18n.RU[k]) != ph(i18n.UZ[k])] == []


# ---------- тема: выбранная кнопка остаётся выбранной ----------

def test_themes_keep_colours_of_selected_buttons():
    """Тема перекрашивала обычную кнопку более сильным правилом, а белый текст и
    var(--blue) у выбранной пропускала: выбранная выглядела как обычная."""
    import apple_theme
    import glass_theme
    page = ("<style>.x button{background:#F1F5F9;color:#475569;border:1px solid #E2E8F0}"
            ".x button.on{background:var(--blue);color:#fff;border-color:var(--blue)}"
            ".x .row{border-bottom:1px solid #E2E8F0}.x .row:last-child{border-bottom:0}"
            ".y{color:#fff}</style>")
    apple = apple_theme.build_auto_css(page)
    assert "html.ap:not(.gl) .x button.on{background:var(--blue);color:#fff;border-color:var(--blue)}" in apple
    assert ".row:last-child{border-bottom:0}" in apple
    assert ".y{" not in apple  # без общего правила повторять нечего
    dark = glass_theme.build_auto_css(page)
    assert "html.gl .x button.on{background:var(--blue);color:#fff;border-color:var(--blue)}" in dark


def test_theme_selector_matching():
    from glass_theme import States, _compounds
    st = States()
    st.add(".a .b button", "color")
    st.add("input", "border")
    assert st.hides(_compounds(".a .b button.on"), "color")
    assert st.hides(_compounds(".q .a > .b button:hover"), "color")
    assert not st.hides(_compounds(".a .b button"), "color")
    assert not st.hides(_compounds(".b button.on"), "color")          # нет .a — другой элемент
    assert not st.hides(_compounds(".a .b button::before"), "color")  # псевдоэлемент — отдельный
    assert not st.hides(_compounds(".a .b button.on"), "background")
    assert st.hides(_compounds(".z input:focus"), "border-color")
    assert not st.hides(_compounds(".z input"), "border-radius")


def test_page_templates_are_compiled_once():
    """Главная страница не разбирается заново при каждом открытии."""
    import webapp
    from flask import render_template_string
    e = webapp.app.jinja_env
    assert e.from_string(webapp.PAGE) is e.from_string(webapp.PAGE)
    with webapp.app.test_request_context("/"):
        assert render_template_string("{{ x }}", x=1) == "1"
        assert render_template_string("{{ x }}", x="<b>") == "&lt;b&gt;"
