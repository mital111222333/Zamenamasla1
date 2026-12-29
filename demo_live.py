"""
Публичный «живой» демо-аккаунт для посетителей сайта (кнопка «Попробовать»
на /welcome → /demo).

Как устроено:
- Отдельная сеть точек (главная + 2 филиала, сотрудники, склад, поставщики),
  отмечена is_demo=1. Пробный аккаунт владельца (oilbook_test) не трогается.
- Каждую ночь сеть собирается заново: история за год с датами до вчера —
  так стираются записи посетителей, а «Неделя/Месяц/Год» всегда полные.
- Днём каждые 15 минут добавляются новые машины за «сегодня» (3–7 в день
  у главной, 2–5 у филиалов, по ходу дня), очередь, оплаты долгов.
- Старая сеть удаляется целиком только после того, как готова новая.

Указатель на текущую сеть — в feature_flags: ключ _public_demo, значение
"<id главной>|<дата сборки>".
"""
import json
import random
import secrets
import threading
import time
from datetime import datetime, timedelta

import database as db
import demo_seed as ds

POINTER = "_public_demo"
TICK_EVERY = 15 * 60
_build_lock = threading.Lock()


# ---------- указатель ----------
def current():
    """(id главной, дата сборки) или (None, None)."""
    raw = db.get_feature_modes().get(POINTER) or ""
    try:
        sid, day = raw.split("|")
        sid = int(sid)
    except ValueError:
        return None, None
    shop = db.get_shop(sid)
    if not shop or not shop.get("is_demo") or not shop.get("is_active"):
        return None, None
    return sid, day


def network(head_id: int) -> list:
    return [head_id] + [b["id"] for b in db.get_branches(head_id)]


# ---------- одна машина / один визит ----------
def _prods(shop_id: int) -> dict:
    return {p["name"]: (p["id"], p.get("sell_price") or 0, p["unit"]) for p in db.list_products(shop_id)}


def _new_car(shop_id: int, rnd: random.Random, n: int):
    name = f"{rnd.choice(ds.FIRST)} {rnd.choice(ds.LAST)}"
    cl = db.get_or_create_client(shop_id, name, "+99890%07d" % (1000000 + shop_id * 7919 % 900000 + n * 37))
    cid = cl["id"] if isinstance(cl, dict) else cl
    brand, model, litres = rnd.choice(ds.CARS)
    for _ in range(5):
        try:
            car = db.create_or_update_car(shop_id, ds._plate(rnd), cid, brand, model)
            break
        except Exception:
            car = None
    if not car:
        return None
    return {"id": car["id"] if isinstance(car, dict) else car, "model": model, "litres": litres,
            "mileage": rnd.randint(30000, 140000)}


def _visit(shop_id: int, car: dict, when: datetime, rnd, prods: dict, emp_ids: list, debt_ok: bool = True):
    oil = rnd.choice(["Mitanol 5W-30 SL", "Mitanol 5W-30 SL", "Mitanol 5W-40 SN", "Mitanol 10W-40", "Liman OIL 10W-40"])
    if oil not in prods:
        return None
    pid, sp, _ = prods[oil]
    litres = car["litres"]
    items = [{"key": "fluid_0", "name": "Моторное масло", "brand": oil, "product_id": pid,
              "unit_price": sp, "qty": litres, "total": sp * litres}]
    fname = {"Cobalt": "ECO FILTER Cobalt / Gentra", "Gentra": "ECO FILTER Cobalt / Gentra", "Nexia 3": "ECO FILTER Nexia",
             "Spark": "ECO FILTER Spark", "Malibu": "ECO FILTER Malibu"}.get(car["model"])
    if fname and fname in prods and rnd.random() < .85:
        fpid, fsp, _ = prods[fname]
        items.append({"key": "filter_0", "name": "Масляный фильтр", "brand": fname, "product_id": fpid,
                      "unit_price": fsp, "qty": 1, "total": fsp})
    if rnd.random() < .25 and "Воздушный фильтр Cobalt" in prods:
        apid, asp, _ = prods["Воздушный фильтр Cobalt"]
        items.append({"key": "filter_1", "name": "Воздушный фильтр", "brand": "Воздушный фильтр Cobalt",
                      "product_id": apid, "unit_price": asp, "qty": 1, "total": asp})
    if rnd.random() < .08 and "Mitanol ATF Dexron III" in prods:
        tpid, tsp, _ = prods["Mitanol ATF Dexron III"]
        items.append({"key": "fluid_1", "name": "Масло АКПП", "brand": "Mitanol ATF Dexron III", "product_id": tpid,
                      "unit_price": tsp, "qty": 4, "total": tsp * 4})
    if rnd.random() < .5:
        items.append({"key": "work", "name": "Работа", "unit_price": 30000, "qty": 1, "total": 30000})
    total = sum(it["total"] for it in items)
    r = rnd.random()
    if debt_ok and r < .08:
        cash, card, debt = total // 3 // 1000 * 1000, 0, True
    elif r < .35:
        cash, card, debt = 0, total, False
    else:
        cash, card, debt = total, 0, False
    car["mileage"] += rnd.randint(6000, 9000)
    emp = rnd.choices(emp_ids, weights=[5, 3, 2][:len(emp_ids)])[0] if emp_ids and rnd.random() > .15 else None
    try:
        db.add_oil_change(car["id"], car["mileage"], "engine", oil, True, total, 3, "months",
                          next_mileage=car["mileage"] + 8000, items=items, cash_amount=cash, card_amount=card,
                          allow_debt=debt, employee_id=emp, master_id=emp)
    except Exception:
        return None
    ts = when.strftime("%Y-%m-%d %H:%M:%S")
    with db.get_conn() as conn:
        row = conn.execute("SELECT id FROM oil_changes WHERE car_id=? ORDER BY id DESC LIMIT 1", (car["id"],)).fetchone()
        conn.execute("UPDATE oil_changes SET created_at=?, change_date=?, next_change_date=? WHERE id=?",
                     (ts, ts[:10], (when + timedelta(days=90)).strftime("%Y-%m-%d"), row["id"]))
        conn.commit()
    if debt:
        rest = total - cash
        plan = db.create_installment_plan(shop_id, car["id"], rest, max(50000, rest // 3 // 1000 * 1000), 14,
                                          oil_change_id=row["id"])
        if plan:
            with db.get_conn() as conn:
                conn.execute("UPDATE installment_plans SET created_at=?, next_due_date=? WHERE id=?",
                             (ts, (when + timedelta(days=14)).strftime("%Y-%m-%d"), plan["id"]))
                conn.commit()
    return row["id"]


# ---------- заполнение дней ----------
class _Ctx:
    def __init__(self, shop_id, rnd):
        self.shop_id = shop_id
        self.rnd = rnd
        self.prods = _prods(shop_id)
        with db.get_conn() as conn:
            self.emp_ids = [r[0] for r in conn.execute(
                "SELECT id FROM shop_users WHERE shop_id=? AND is_active=1 ORDER BY id", (shop_id,)).fetchall()]
            cars = conn.execute("""
                SELECT c.id, c.car_model AS model, COALESCE(MAX(oc.mileage), 50000) AS mileage
                FROM cars c LEFT JOIN oil_changes oc ON oc.car_id = c.id
                WHERE c.shop_id=? AND c.plate_number<>? GROUP BY c.id""", (shop_id, db.WALKIN_PLATE)).fetchall()
        lit = {m: l for _, m, l in ds.CARS}
        self.cars = [{"id": r["id"], "model": r["model"], "litres": lit.get(r["model"], 4),
                      "mileage": int(r["mileage"] or 50000)} for r in cars]

    def pick_car(self, new_share: float):
        if not self.cars or self.rnd.random() < new_share:
            car = _new_car(self.shop_id, self.rnd, len(self.cars) + 1)
            if car:
                self.cars.append(car)
                return car
        return self.rnd.choice(self.cars) if self.cars else None


def _times(rnd, n, day: datetime, until: datetime = None):
    start = day.replace(hour=9, minute=0, second=0, microsecond=0)
    end = day.replace(hour=20, minute=30, second=0, microsecond=0)
    if until is not None:
        end = min(end, until - timedelta(minutes=3))
        if end <= start:  # раннее утро: «ночные» машины, чтобы «Сегодня» не было пустым
            start = day.replace(hour=0, minute=10, second=0, microsecond=0)
            end = max(start + timedelta(minutes=5), until - timedelta(minutes=3))
    span = max(1, int((end - start).total_seconds() // 60))
    return sorted(start + timedelta(minutes=rnd.randint(0, span)) for _ in range(n))


def fill_day(ctx: _Ctx, day: datetime, n: int, new_share: float, until: datetime = None, debt_ok=True) -> int:
    made = 0
    for when in _times(ctx.rnd, n, day, until):
        car = ctx.pick_car(new_share)
        if car and _visit(ctx.shop_id, car, when, ctx.rnd, ctx.prods, ctx.emp_ids, debt_ok):
            made += 1
    return made


def _day_extras(shop_id: int, day: datetime, rnd, close: bool):
    d = day.strftime("%Y-%m-%d")
    if day.day == 1:
        db.log_expense(shop_id, "Аренда", "Аренда бокса", 3000000, d)
        db.log_expense(shop_id, "Коммунальные", "Свет и вода", 450000, d)
    if day.weekday() == 0:
        db.log_expense(shop_id, "Питание", "Обед и чай для мастеров", rnd.choice([60000, 80000, 100000]), d)
    # клиенты понемногу гасят долги
    with db.get_conn() as conn:
        plans = conn.execute("""SELECT id, installment_amount FROM installment_plans
                                WHERE shop_id=? AND status='active' AND created_at < ? ORDER BY id""",
                             (shop_id, d)).fetchall()
    for p in plans:
        if rnd.random() < .12:
            try:
                db.log_installment_payment(p["id"], shop_id, int(p["installment_amount"] or 50000), d)
            except Exception:
                pass
    if close:
        try:
            exp = db.day_close_summary(shop_id, d).get("expected") or 0
            db.close_day(shop_id, d, exp if rnd.random() > .2 else max(0, exp - 20000), float_start=200000,
                         closed_by="Владелец")
        except Exception:
            pass


def _target_today(shop_id: int, base: tuple, now: datetime) -> int:
    rnd = random.Random(f"{shop_id}-{now:%Y-%m-%d}")
    full = rnd.randint(*base)
    frac = min(1.0, max(0.0, (now.hour + now.minute / 60 - 9) / 11.5))
    return max(2, round(full * frac))


def top_up_today(head_id: int, now: datetime = None) -> int:
    """Довести «сегодня» до нужного числа машин к этому часу (быстро, можно на запрос)."""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    made = 0
    for sid in network(head_id):
        base = (3, 7) if sid == head_id else (2, 5)
        with db.get_conn() as conn:
            have = conn.execute("""SELECT COUNT(*) FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                                   WHERE c.shop_id=? AND oc.change_date=? AND c.plate_number<>?""",
                                (sid, today, db.WALKIN_PLATE)).fetchone()[0]
        need = _target_today(sid, base, now) - have
        if need <= 0:
            continue
        rnd = random.Random(f"{sid}-{now:%Y-%m-%d-%H-%M}")
        ctx = _Ctx(sid, rnd)
        with db.get_conn() as conn:
            last = conn.execute("""SELECT MAX(oc.created_at) FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                                   WHERE c.shop_id=? AND oc.change_date=?""", (sid, today)).fetchone()[0]
        start = datetime.strptime(last, "%Y-%m-%d %H:%M:%S") if last else now.replace(hour=9, minute=0, second=0)
        if start >= now:
            start = now - timedelta(minutes=30)
        for k in range(need):
            when = start + (now - start) * (k + 1) / (need + 1)
            car = ctx.pick_car(.2)
            if car and _visit(sid, car, when, rnd, ctx.prods, ctx.emp_ids):
                made += 1
        _queue(sid, rnd)
    return made


def _queue(shop_id: int, rnd):
    try:
        q = db.queue_list(shop_id)
        live = [r for r in q if r.get("status") in ("wait", "work")]
        while len(live) < 2:
            db.queue_add(shop_id, ds._plate(rnd), rnd.choice(["Cobalt", "Nexia 3", "Malibu", "Gentra"]))
            live = [r for r in db.queue_list(shop_id) if r.get("status") in ("wait", "work")]
        if not any(r.get("status") == "work" for r in live):
            db.queue_set_status(shop_id, live[0]["id"], "work")
    except Exception:
        pass


# ---------- сборка всей сети ----------
def _empty_shop(username: str, title: str, role: str = "shop", parent: int = None) -> int:
    shop = db.create_shop(username, secrets.token_urlsafe(16), shop_name=title, role=role)
    with db.get_conn() as conn:
        conn.execute("""UPDATE shops SET is_demo=1, is_beta=1, warehouse_enabled=1, license_type='lifetime',
                        parent_shop_id=? WHERE id=?""", (parent, shop["id"]))
        conn.commit()
    for cat, name, unit, sp, pp, st in ds.PRODUCTS:
        db.create_product(shop["id"], cat, name, unit, sell_price=sp, purchase_price=pp, initial_stock=100000)
    return shop["id"]


def _history(sid: int, days: int, per_day: tuple, rnd, staff: list, today: datetime):
    for full, login in staff:
        db.create_shop_employee(sid, login, secrets.token_urlsafe(12), full_name=full)
    ctx = _Ctx(sid, rnd)
    for k in range(days, 0, -1):
        day = (today - timedelta(days=k)).replace(hour=12, minute=0, second=0, microsecond=0)
        n = rnd.randint(*per_day) + (1 if day.weekday() in (4, 5) else 0)
        # новых клиентов больше в начале истории, потом в основном повторные
        fill_day(ctx, day, n, new_share=.6 if k > days - 30 else .25)
        _day_extras(sid, day, rnd, close=k <= 30)


def build(now: datetime = None, days_head: int = 365, days_branch: int = 180) -> int:
    """Собрать новую демо-сеть, переключить на неё указатель, удалить старую."""
    with _build_lock:
        now = now or datetime.now()
        tag = now.strftime("%m%d") + secrets.token_hex(2)
        rnd = random.Random(tag)
        old, _ = current()
        head = _empty_shop(f"demo_{tag}", "OilBook Демо")
        _history(head, days_head, (3, 7), rnd, [("Жасур Каримов", f"demo_{tag}_u1"), ("Бобур Алиев", f"demo_{tag}_u2"),
                                          ("Санжар Юсупов", f"demo_{tag}_u3")], now)
        for key, title in (("f1", "Филиал Чиланзар"), ("f2", "Филиал Юнусабад")):
            b = _empty_shop(f"demo_{tag}_{key}", title, role="branch", parent=head)
            _history(b, days_branch, (2, 5), rnd, [("Ойбек Хасанов", f"demo_{tag}_{key}_u1")], now)
        for sid in network(head):
            ds._tune_stock(sid, 365)
            ds._used_oil(sid, rnd)
            with db.get_conn() as conn:  # прошлую кассу мастера уже сдали — на руках только сегодняшняя
                emps = [r[0] for r in conn.execute("SELECT id FROM shop_users WHERE shop_id=?", (sid,)).fetchall()]
            ds._cash_handover(sid, emps)
        ds._suppliers(head, rnd)
        ds.seed_winback(network(head), rnd)
        ds._tune_stock(head, 365)
        ds._course(head, [("owner", 5)])
        db.set_shop_usd_rate(head, 12850)
        db.create_recurring_expense(head, "Аренда", "Аренда бокса", 3000000, 1)
        top_up_today(head, now)
        db.set_feature_mode(POINTER, f"{head}|{now:%Y-%m-%d}")
        if old:
            purge(network(old))
        return head


def purge(shop_ids: list):
    """Удалить демо-точки со всеми данными. Только is_demo=1 — настоящие не трогает."""
    with db.get_conn() as conn:
        ids = [r[0] for r in conn.execute(
            f"SELECT id FROM shops WHERE COALESCE(is_demo,0)=1 AND id IN ({','.join('?' * len(shop_ids))})",
            shop_ids).fetchall()] if shop_ids else []
        if not ids:
            return 0
        q = ",".join("?" * len(ids))
        conn.execute(f"DELETE FROM oil_changes WHERE car_id IN (SELECT id FROM cars WHERE shop_id IN ({q}))", ids)
        conn.execute(f"DELETE FROM installment_payments WHERE plan_id IN (SELECT id FROM installment_plans WHERE shop_id IN ({q}))", ids)
        conn.execute(f"DELETE FROM supplier_return_lines WHERE return_id IN (SELECT id FROM supplier_returns WHERE shop_id IN ({q}))", ids)
        conn.execute(f"DELETE FROM supplier_order_lines WHERE order_id IN (SELECT id FROM supplier_orders WHERE shop_id IN ({q}))", ids)
        conn.execute(f"DELETE FROM stock_transfers WHERE from_shop_id IN ({q}) OR to_shop_id IN ({q}) OR parent_shop_id IN ({q})", ids * 3)
        conn.execute(f"DELETE FROM stock_receipts WHERE from_shop_id IN ({q}) OR to_shop_id IN ({q}) OR parent_shop_id IN ({q})", ids * 3)
        conn.execute(f"DELETE FROM stock_revision_lines WHERE revision_id IN (SELECT id FROM stock_revisions WHERE shop_id IN ({q}))", ids)
        for i in ids:
            conn.execute("DELETE FROM home_layouts WHERE owner_key LIKE ?", (f"{i}:%",))
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        for t in tables:
            if t == "shops":
                continue
            cols = [c[1] for c in conn.execute(f"PRAGMA table_info({t})").fetchall()]
            if "shop_id" in cols:
                conn.execute(f"DELETE FROM {t} WHERE shop_id IN ({q})", ids)
        conn.execute(f"DELETE FROM shops WHERE id IN ({q})", ids)
        conn.commit()
    return len(ids)


# ---------- фоновый цикл ----------
def tick():
    sid, day = current()
    today = datetime.now().strftime("%Y-%m-%d")
    if not sid or day != today:
        build()
        return
    top_up_today(sid)


def start_background(logger=None):
    def loop():
        time.sleep(20)
        while True:
            try:
                tick()
            except Exception as e:
                if logger:
                    logger.error(f"Демо-аккаунт: {e}")
            time.sleep(TICK_EVERY)
    threading.Thread(target=loop, daemon=True, name="public-demo").start()
