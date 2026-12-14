"""«OilBook вам вернул» и авто-возврат: честный подсчёт и выбор, кому писать."""
import sqlite3
import uuid
from datetime import date, datetime, timedelta

import database as db
import features
import winback
from werkzeug.security import generate_password_hash

_N = [0]


def _ds(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def _shop(**kw):
    db.init_db()
    _N[0] += 1
    with sqlite3.connect(db.DB_PATH) as c:
        sid = c.execute("INSERT INTO shops (username, password_hash, shop_name, role, is_active, is_beta, language) "
                        "VALUES (?, ?, ?, 'shop', 1, 1, 'ru')",
                        ("wb_t%d" % _N[0], generate_password_hash("wb-test-pass"), "WB %d" % _N[0])).lastrowid
        c.commit()
    return sid


def _car(sid, plate, tg=None, name="Jasur Aliyev"):
    with sqlite3.connect(db.DB_PATH) as c:
        cl = c.execute("INSERT INTO clients (shop_id, telegram_id, full_name, phone, link_token) VALUES (?, ?, ?, '+998901112233', ?)",
                       (sid, tg, name, uuid.uuid4().hex)).lastrowid
        car = c.execute("INSERT INTO cars (shop_id, plate_number, client_id, car_brand, car_model) VALUES (?, ?, ?, 'Chevrolet', 'Cobalt')",
                        (sid, plate, cl)).lastrowid
        c.commit()
    return car


def _visit(car, days_ago, cost=300000, next_in=None, reminded_days_ago=None, created=None):
    d = _ds(days_ago)
    with sqlite3.connect(db.DB_PATH) as c:
        oid = c.execute("INSERT INTO oil_changes (car_id, change_date, cost, next_change_date, last_reminder_date, reminder_count, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (car, d, cost, _ds(days_ago - next_in) if next_in is not None else None,
                         _ds(reminded_days_ago) if reminded_days_ago is not None else None,
                         1 if reminded_days_ago is not None else 0, created or (d + " 10:00:00"))).lastrowid
        c.commit()
    return oid


def _nudge(sid, car, kind, days_ago, oc=None):
    with sqlite3.connect(db.DB_PATH) as c:
        c.execute("INSERT INTO nudge_log (shop_id, car_id, oil_change_id, kind, created_at) VALUES (?, ?, ?, ?, ?)",
                  (sid, car, oc, kind, _ds(days_ago) + " 09:00:00"))
        c.commit()


def _range():
    return _ds(30), _ds(0)


def test_visit_after_reminder_counts_and_first_visit_does_not():
    sid = _shop()
    a = _car(sid, "01A%03dAA" % _N[0])
    _visit(a, 200, next_in=180)
    _nudge(sid, a, "remind", 12)
    _visit(a, 5, cost=310000)
    b = _car(sid, "01B%03dBB" % _N[0])        # новый клиент — OilBook его не приводил
    _visit(b, 3, cost=250000)
    c = _car(sid, "01C%03dCC" % _N[0])        # постоянный, но без напоминания
    _visit(c, 120, next_in=90)
    _visit(c, 2, cost=280000)
    r = winback.report([sid], *_range())
    assert r["remind"] == {"n": 1, "sum": 310000}
    assert r["winback"]["n"] == 0
    assert r["total"] == 310000
    assert r["funnel"]["arrived"] == 1 and r["funnel"]["reminded"] >= 1


def test_legacy_reminder_date_counts():
    """Записи до журнала: дата напоминания хранится в прошлой замене."""
    sid = _shop()
    a = _car(sid, "01D%03dDD" % _N[0])
    _visit(a, 150, next_in=120, reminded_days_ago=20)
    _visit(a, 4, cost=200000)
    assert winback.report([sid], *_range())["remind"]["sum"] == 200000


def test_winback_classified_and_reminder_not_reused():
    sid = _shop()
    a = _car(sid, "01E%03dEE" % _N[0])
    _visit(a, 140, next_in=60)
    _nudge(sid, a, "remind", 70)
    _nudge(sid, a, "winback1", 10)
    _visit(a, 6, cost=400000)
    _visit(a, 1, cost=50000)   # второй визит после того же сообщения — не считается
    r = winback.report([sid], *_range())
    assert r["winback"] == {"n": 1, "sum": 400000}
    assert r["remind"]["n"] == 0


def test_nudge_after_visit_does_not_count():
    sid = _shop()
    a = _car(sid, "01F%03dFF" % _N[0])
    _visit(a, 100, next_in=90)
    _visit(a, 8, cost=300000)
    _nudge(sid, a, "remind", 3)   # напомнили уже после визита
    assert winback.report([sid], *_range())["total"] == 0


def test_debt_repaid_after_debt_reminder():
    sid = _shop()
    a = _car(sid, "01G%03dGG" % _N[0])
    oc = _visit(a, 40)
    with sqlite3.connect(db.DB_PATH) as c:
        plan = c.execute("INSERT INTO installment_plans (shop_id, car_id, oil_change_id, total_amount, paid_amount, "
                         "installment_amount, interval_days, next_due_date) VALUES (?, ?, ?, 300000, 100000, 100000, 7, ?)",
                         (sid, a, oc, _ds(0))).lastrowid
        c.execute("INSERT INTO installment_payments (plan_id, amount, paid_date) VALUES (?, 100000, ?)", (plan, _ds(2)))
        c.commit()
    assert winback.report([sid], *_range())["debts"]["sum"] == 0
    _nudge(sid, a, "debt", 5)
    assert winback.report([sid], *_range())["debts"] == {"n": 1, "sum": 100000}


def test_due_winbacks_steps_quiet_and_once():
    sid = _shop()
    db.set_feature_mode("winback", "beta")
    a = _car(sid, "01H%03dHH" % _N[0], tg=7000 + _N[0])
    _visit(a, 140, next_in=105)     # срок прошёл 35 дней назад → шаг 1
    b = _car(sid, "01I%03dII" % _N[0], tg=8000 + _N[0])
    oc_b = _visit(b, 200, next_in=130)     # 70 дней → шаг 2 со скидкой
    c = _car(sid, "01J%03dJJ" % _N[0])     # без Telegram — не пишем
    _visit(c, 140, next_in=105)
    d = _car(sid, "01K%03dKK" % _N[0], tg=9000 + _N[0])
    _visit(d, 140, next_in=105)
    _nudge(sid, d, "remind", 2)            # только что напоминали — тишина
    items = {i["car_id"]: i for i in winback.due_winbacks() if i["shop_id"] == sid}
    assert set(items) == {a, b}
    assert items[a]["step"] == 1 and items[a]["discount"] == 0
    assert items[b]["step"] == 2 and items[b]["discount"] == 10
    assert "10%" in winback.client_text(items[b])
    _nudge(sid, b, "winback2", 20, oc=oc_b)
    items = {i["car_id"]: i for i in winback.due_winbacks() if i["shop_id"] == sid}
    assert b not in items
    winback.set_settings(sid, on=False)
    assert not [i for i in winback.due_winbacks() if i["shop_id"] == sid]


def test_feature_off_means_no_messages():
    sid = _shop()
    a = _car(sid, "01L%03dLL" % _N[0], tg=6000 + _N[0])
    _visit(a, 140, next_in=105)
    db.set_feature_mode("winback", "off")
    try:
        assert not [i for i in winback.due_winbacks() if i["shop_id"] == sid]
    finally:
        db.set_feature_mode("winback", "beta")


def test_lost_list_and_owner_report():
    sid = _shop()
    a = _car(sid, "01M%03dMM" % _N[0], tg=5000 + _N[0])
    _visit(a, 150, next_in=100)
    b = _car(sid, "01N%03dNN" % _N[0])
    _visit(b, 300, next_in=200)
    lost = {x["car_id"]: x for x in winback.lost_list([sid])}
    assert set(lost) == {a, b}
    assert lost[a]["telegram"] and not lost[b]["telegram"]
    shop = db.get_shop(sid)
    text = winback.owner_report_text(shop, date.today().strftime("%Y-%m"))
    assert "WB" in text and "2" in text


def test_booked_from_bot_is_logged():
    sid = _shop()
    a = _car(sid, "01O%03dOO" % _N[0], tg=4000 + _N[0])
    oc = _visit(a, 100, next_in=90)
    db.mark_booked(oc)
    with sqlite3.connect(db.DB_PATH) as c:
        assert c.execute("SELECT COUNT(*) FROM nudge_log WHERE car_id=? AND kind='booked'", (a,)).fetchone()[0] == 1


def test_feature_registered():
    assert "winback" in features.FEATURES
    assert datetime.now()


def test_demo_seed_gives_numbers_and_skips_real_shops():
    import demo_seed
    real = _shop()
    a = _car(real, "01P%03dPP" % _N[0])
    _visit(a, 100, next_in=90)
    _visit(a, 5)
    assert demo_seed.seed_winback([real]) == 0     # настоящую точку не трогаем
    info = demo_seed.create_demo_shop(username="wb_demo_%d" % _N[0])
    assert demo_seed.seed_winback_all() > 0
    ids = winback.network_ids(db.get_shop(info["id"]))
    total = sum(x["total"] for x in winback.series(ids))
    assert total > 0
    assert demo_seed.seed_winback_all() == 0       # второй раз — ничего
