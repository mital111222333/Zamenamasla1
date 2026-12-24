"""
«OilBook вам вернул» и авто-возврат пропавших клиентов.

Честный подсчёт: визит засчитывается OilBook, только если за 60 дней ДО него
(и после прошлого визита этой машины) клиенту что-то отправил OilBook или
точка позвонила из «Базы»:
  • напоминание о замене моторного масла или АКПП (бот или SMS);
  • сообщение авто-возврата (шаги 1–3);
  • звонок / «записался» из «Базы» (call_log).
Старые записи (до появления журнала nudge_log) тоже считаются — по дате
последнего напоминания, которую OilBook и раньше хранил в самой записи замены.

Сумма визита — весь чек этой замены. Долги считаются возвращёнными, если
платёж пришёл в течение 30 дней после напоминания о долге.

Авто-возврат: если срок замены прошёл, а клиент так и не приехал, бот сам
пишет ему от имени точки — через 30, 60 и 120 дней после срока (на втором
шаге — скидка на работу, если точка её включила). Только Telegram, бесплатно.
Клиенты без Telegram попадают в список «Позвонить».

Платформенных данных здесь нет: всё считается только по точкам одной сети,
закупки и прибыли нет нигде.
"""
from datetime import date, datetime, timedelta

import database as db
import features

FEATURE = "winback"
WINDOW_DAYS = 60          # сколько дней после сообщения визит считается «вернул OilBook»
DEBT_WINDOW_DAYS = 30     # то же для погашения долга после напоминания о долге
LOST_AFTER = 30           # «пропал»: срок замены прошёл столько дней назад, а визита нет
LOST_MAX = 365            # совсем старых (больше года) в список не берём
STEPS = ((1, 30, 60), (2, 60, 120), (3, 120, 150))   # шаг, с какого дня, до какого
DAILY_CAP = 30            # не больше стольких сообщений авто-возврата одной точке в день
QUIET_DAYS = 5            # не писать, если в последние дни уже было напоминание
DISCOUNTS = (0, 5, 10, 15, 20)
PROMO_DAYS = 7            # сколько дней действует обещанная скидка
# failed* — шаг не дошёл (клиент остановил бота): второй раз не пишем, но и
# «вернул OilBook» по нему не засчитываем
NUDGE_KINDS = ("remind", "debt", "winback1", "winback2", "winback3", "booked", "failed1", "failed2", "failed3")
SALE = db.WALKIN_PLATE


def _d(s) -> date:
    return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()


def _ds(d: date) -> str:
    return d.strftime("%Y-%m-%d")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------- журнал сообщений ----------

@db._serialized
def log_nudge(shop_id, car_id, kind: str, oil_change_id=None, discount=None):
    if kind not in NUDGE_KINDS or not shop_id or not car_id:
        return
    try:
        with db.get_conn() as conn:
            conn.execute("INSERT INTO nudge_log (shop_id, car_id, oil_change_id, kind, created_at, discount) VALUES (?, ?, ?, ?, ?, ?)",
                         (int(shop_id), int(car_id), oil_change_id, kind, _now(), int(discount) if discount else None))
            conn.commit()
    except Exception:
        pass  # журнал — не повод ломать отправку напоминаний


def car_of_oc(oil_change_id: int):
    with db.get_conn() as conn:
        r = conn.execute("SELECT oc.car_id, c.shop_id FROM oil_changes oc JOIN cars c ON c.id = oc.car_id WHERE oc.id=?",
                         (oil_change_id,)).fetchone()
    return (r["shop_id"], r["car_id"]) if r else (None, None)


# ---------- сеть и настройки ----------

def head_of(shop: dict) -> dict:
    if shop and shop.get("role") == "branch" and shop.get("parent_shop_id"):
        return db.get_shop(shop["parent_shop_id"]) or shop
    return shop or {}


def network_ids(shop: dict) -> list:
    """Главная видит себя и все свои филиалы, филиал — только себя."""
    if not shop:
        return []
    if shop.get("role") == "branch":
        return [shop["id"]]
    return [shop["id"]] + [b["id"] for b in db.get_branches(shop["id"]) if b.get("is_active")]


def settings(shop: dict) -> dict:
    h = head_of(shop)
    disc = h.get("winback_discount")
    disc = 10 if disc is None else int(disc)
    on = h.get("winback_on")
    return {"on": True if on is None else bool(on), "discount": disc if disc in DISCOUNTS else 10}


@db._serialized
def set_settings(shop_id: int, on=None, discount=None):
    with db.get_conn() as conn:
        if on is not None:
            conn.execute("UPDATE shops SET winback_on=? WHERE id=?", (1 if on else 0, shop_id))
        if discount is not None and int(discount) in DISCOUNTS:
            conn.execute("UPDATE shops SET winback_discount=? WHERE id=?", (int(discount), shop_id))
        conn.commit()


def monthly_price(shop: dict):
    """Сколько сеть платит за OilBook в месяц; None — вечная лицензия (не платит)."""
    h = head_of(shop)
    if (h.get("license_type") or "sub") == "lifetime":
        return None
    st = db.get_platform_settings()
    n = len([b for b in db.get_branches(h["id"]) if b.get("is_active")]) if h.get("id") else 0
    return int(db.head_main_price(h, st) + st["price_branch"] * n)


def month_bounds(ym: str = None):
    """'2026-11' → ('2026-11-01', '2026-11-30'); без ym — текущий месяц до сегодня."""
    today = date.today()
    if not ym:
        return _ds(today.replace(day=1)), _ds(today), today.strftime("%Y-%m")
    y, m = int(ym[:4]), int(ym[5:7])
    first = date(y, m, 1)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    last = min(nxt - timedelta(days=1), today)
    return _ds(first), _ds(last), ym


def prev_month(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    return f"{y - (m == 1)}-{(m - 2) % 12 + 1:02d}"


# ---------- подсчёт ----------

def _ph(ids) -> str:
    return ",".join("?" * len(ids))


def _visit_source(conn, v) -> str:
    """'winback' / 'remind' / 'call' / None — чем OilBook привёл этот визит."""
    day = _d(v["change_date"])
    at = v["at"]
    win_from = day - timedelta(days=WINDOW_DAYS)
    prev = conn.execute("""
        SELECT change_date, COALESCE(created_at, change_date || ' 23:59:59') AS at,
               last_reminder_date, atf_last_reminder_date
        FROM oil_changes WHERE car_id=? AND id<>? AND (change_date < ? OR (change_date = ? AND id < ?))
        ORDER BY change_date DESC, id DESC LIMIT 1
    """, (v["car_id"], v["id"], v["change_date"], v["change_date"], v["id"])).fetchone()
    if not prev:
        return None  # первый визит — его привёл не OilBook
    lo = max(f"{_ds(win_from)} 00:00:00", prev["at"])
    kinds = {r["kind"] for r in conn.execute(
        "SELECT kind FROM nudge_log WHERE car_id=? AND created_at > ? AND created_at < ? "
        "AND kind <> 'debt' AND kind NOT LIKE 'failed%'",
        (v["car_id"], lo, at)).fetchall()}
    if any(k.startswith("winback") for k in kinds):
        return "winback"
    if kinds:
        return "remind"
    if conn.execute("SELECT 1 FROM call_log WHERE car_id=? AND created_at > ? AND created_at < ? "
                    "AND result IN ('called', 'booked', 'bot') LIMIT 1", (v["car_id"], lo, at)).fetchone():
        return "call"
    # старые записи: дата последнего напоминания хранится в прошлой замене. С того
    # дня, как точка ведёт журнал, верим только журналу: дата в записи ставится и
    # тогда, когда клиент остановил бота и сообщение не дошло
    for k in ("last_reminder_date", "atf_last_reminder_date"):
        rd = str(prev[k] or "")[:10]
        if rd and _ds(win_from) <= rd <= v["change_date"] and rd < _log_start(conn, v["shop_id"]):
            return "remind"
    return None


def _log_start(conn, shop_id) -> str:
    r = conn.execute("SELECT MIN(created_at) FROM nudge_log WHERE shop_id=? AND kind='remind'", (shop_id,)).fetchone()[0]
    return str(r)[:10] if r else "9999-12-31"


def report(ids: list, d_from: str, d_to: str, with_rows: bool = True) -> dict:
    out = {"total": 0, "remind": {"n": 0, "sum": 0}, "winback": {"n": 0, "sum": 0},
           "debts": {"n": 0, "sum": 0}, "rows": [], "funnel": {"reminded": 0, "booked": 0, "arrived": 0}}
    if not ids:
        return out
    ph = _ph(ids)
    names = {}
    with db.get_conn() as conn:
        for r in conn.execute(f"SELECT id, shop_name, username FROM shops WHERE id IN ({ph})", ids).fetchall():
            names[r["id"]] = r["shop_name"] or r["username"]
        visits = conn.execute(f"""
            SELECT oc.id, oc.car_id, oc.change_date, COALESCE(oc.cost, 0) AS cost,
                   COALESCE(oc.created_at, oc.change_date || ' 23:59:59') AS at,
                   c.plate_number, c.car_brand, c.car_model, c.shop_id, cl.full_name
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id LEFT JOIN clients cl ON cl.id = c.client_id
            WHERE c.shop_id IN ({ph}) AND c.plate_number <> ? AND oc.change_date >= ? AND oc.change_date <= ?
              AND COALESCE(oc.service_type, '') <> 'used_oil'
            ORDER BY oc.change_date DESC, oc.id DESC
        """, (*ids, SALE, d_from, d_to)).fetchall()
        cars = set()
        for v in visits:
            src = _visit_source(conn, v)
            if not src:
                continue
            bucket = "winback" if src == "winback" else "remind"
            out[bucket]["n"] += 1
            out[bucket]["sum"] += v["cost"]
            cars.add(v["car_id"])
            if with_rows:
                out["rows"].append({
                    "plate": v["plate_number"], "owner": v["full_name"] or "",
                    "car": " ".join(x for x in (v["car_brand"], v["car_model"]) if x),
                    "date": v["change_date"], "sum": v["cost"], "via": src,
                    "shop": names.get(v["shop_id"]) if len(ids) > 1 else None})
        # долги, погашенные после напоминания о долге
        for p in conn.execute(f"""
            SELECT ip.car_id, p.amount, p.paid_date FROM installment_payments p
            JOIN installment_plans ip ON ip.id = p.plan_id
            WHERE ip.shop_id IN ({ph}) AND p.status = 'active' AND p.paid_date >= ? AND p.paid_date <= ?
        """, (*ids, d_from, d_to)).fetchall():
            lo = _ds(_d(p["paid_date"]) - timedelta(days=DEBT_WINDOW_DAYS))
            if conn.execute("SELECT 1 FROM nudge_log WHERE car_id=? AND kind='debt' AND substr(created_at, 1, 10) >= ? "
                            "AND substr(created_at, 1, 10) <= ? LIMIT 1",
                            (p["car_id"], lo, str(p["paid_date"])[:10])).fetchone():
                out["debts"]["n"] += 1
                out["debts"]["sum"] += p["amount"] or 0
        # воронка: кому написали / кто записался / кто приехал (разные машины)
        hi = d_to + " 23:59:59"
        reminded = {r["car_id"] for r in conn.execute(
            f"SELECT DISTINCT car_id FROM nudge_log WHERE shop_id IN ({ph}) AND kind IN ('remind', 'winback1', 'winback2', 'winback3') "
            "AND created_at >= ? AND created_at <= ?", (*ids, d_from, hi)).fetchall()}
        reminded |= {r["car_id"] for r in conn.execute(
            f"SELECT DISTINCT car_id FROM call_log WHERE shop_id IN ({ph}) AND result IN ('called', 'booked', 'bot', 'no_answer', 'refused') "
            "AND created_at >= ? AND created_at <= ?", (*ids, d_from, hi)).fetchall()}
        reminded |= {r["car_id"] for r in conn.execute(f"""
            SELECT DISTINCT oc.car_id FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id IN ({ph}) AND ((oc.last_reminder_date >= ? AND oc.last_reminder_date <= ?)
                 OR (oc.atf_last_reminder_date >= ? AND oc.atf_last_reminder_date <= ?))
        """, (*ids, d_from, d_to, d_from, d_to)).fetchall()}
        booked = {r["car_id"] for r in conn.execute(
            f"SELECT DISTINCT car_id FROM nudge_log WHERE shop_id IN ({ph}) AND kind='booked' AND created_at >= ? AND created_at <= ?",
            (*ids, d_from, hi)).fetchall()}
        booked |= {r["car_id"] for r in conn.execute(
            f"SELECT DISTINCT car_id FROM call_log WHERE shop_id IN ({ph}) AND result='booked' AND created_at >= ? AND created_at <= ?",
            (*ids, d_from, hi)).fetchall()}
    out["total"] = out["remind"]["sum"] + out["winback"]["sum"] + out["debts"]["sum"]
    # кто приехал после сообщения — тому точно написали; «записались» — только
    # те, кто сам нажал «Записаться» в боте или записан по звонку
    out["funnel"] = {"reminded": len(reminded | cars), "booked": len(booked), "arrived": len(cars)}
    return out


def series(ids: list, months: int = 6) -> list:
    ym = date.today().strftime("%Y-%m")
    seq = []
    for _ in range(months):
        seq.append(ym)
        ym = prev_month(ym)
    out = []
    for m in reversed(seq):
        d1, d2, _ = month_bounds(m)
        out.append({"ym": m, "total": report(ids, d1, d2, with_rows=False)["total"]})
    return out


def lost_list(ids: list, limit: int = 200) -> list:
    """Пропавшие сейчас: срок замены моторного масла прошёл 30–365 дней назад,
    новой записи нет, клиент не сказал «уже поменял»."""
    if not ids:
        return []
    today = date.today()
    ph = _ph(ids)
    with db.get_conn() as conn:
        rows = conn.execute(f"""
            SELECT oc.id AS oc_id, oc.car_id, oc.next_change_date, oc.status, c.plate_number, c.car_brand, c.car_model,
                   c.shop_id, cl.full_name, cl.phone, cl.telegram_id
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id LEFT JOIN clients cl ON cl.id = c.client_id
            WHERE c.shop_id IN ({ph}) AND c.plate_number <> ? AND oc.next_change_date IS NOT NULL
              AND oc.next_change_date <= ? AND oc.next_change_date >= ?
              AND COALESCE(oc.status, 'active') NOT IN ('changed_elsewhere')
              AND oc.id = (SELECT MAX(o2.id) FROM oil_changes o2 WHERE o2.car_id = oc.car_id)
            ORDER BY oc.next_change_date DESC
            LIMIT ?
        """, (*ids, SALE, _ds(today - timedelta(days=LOST_AFTER)), _ds(today - timedelta(days=LOST_MAX)), limit)).fetchall()
        out = []
        for r in rows:
            sent = [x["kind"] for x in conn.execute(
                "SELECT kind FROM nudge_log WHERE oil_change_id=? AND kind LIKE 'winback%' ORDER BY id", (r["oc_id"],)).fetchall()]
            booked = r["status"] == "booked" or bool(conn.execute(
                "SELECT 1 FROM call_log WHERE car_id=? AND oil_change_id=? AND result='booked' LIMIT 1",
                (r["car_id"], r["oc_id"])).fetchone())
            out.append({"car_id": r["car_id"], "plate": r["plate_number"], "owner": r["full_name"] or "",
                        "car": " ".join(x for x in (r["car_brand"], r["car_model"]) if x),
                        "phone": r["phone"] or "", "telegram": bool(r["telegram_id"]),
                        "days": (today - _d(r["next_change_date"])).days, "sent": len(sent),
                        "booked": booked, "shop_id": r["shop_id"]})
    return out


# ---------- авто-возврат (для бота) ----------

def _step_for(days: int):
    for step, lo, hi in STEPS:
        if lo <= days < hi:
            return step
    return None


def due_winbacks(today: date = None) -> list:
    """Кому сегодня написать: по всем точкам, у которых функция включена и
    авто-возврат не выключен. Каждый шаг уходит одной записи замены один раз."""
    today = today or date.today()
    ms = features.modes()
    out = []
    with db.get_conn() as conn:
        shops = [dict(r) for r in conn.execute(
            "SELECT * FROM shops WHERE role IN ('shop', 'branch') AND is_active=1").fetchall()]
    for shop in shops:
        if not features.enabled(FEATURE, shop, ms) or not settings(shop)["on"]:
            continue
        disc = settings(shop)["discount"]
        n = 0
        with db.get_conn() as conn:
            rows = conn.execute("""
                SELECT oc.id AS oc_id, oc.car_id, oc.next_change_date, c.plate_number, c.car_brand, c.car_model,
                       cl.full_name, cl.telegram_id
                FROM oil_changes oc JOIN cars c ON c.id = oc.car_id JOIN clients cl ON cl.id = c.client_id
                WHERE c.shop_id=? AND c.plate_number <> ? AND COALESCE(cl.telegram_id, '') <> ''
                  AND oc.next_change_date IS NOT NULL AND oc.next_change_date <= ? AND oc.next_change_date > ?
                  AND COALESCE(oc.status, 'active') NOT IN ('changed_elsewhere')
                  AND oc.id = (SELECT MAX(o2.id) FROM oil_changes o2 WHERE o2.car_id = oc.car_id)
                ORDER BY oc.next_change_date
            """, (shop["id"], SALE, _ds(today - timedelta(days=STEPS[0][1])),
                  _ds(today - timedelta(days=STEPS[-1][2])))).fetchall()
            quiet = f"{_ds(today - timedelta(days=QUIET_DAYS))} 00:00:00"
            for r in rows:
                days = (today - _d(r["next_change_date"])).days
                step = _step_for(days)
                if not step:
                    continue
                if conn.execute("SELECT 1 FROM nudge_log WHERE oil_change_id=? AND kind IN (?, ?) LIMIT 1",
                                (r["oc_id"], f"winback{step}", f"failed{step}")).fetchone():
                    continue
                if conn.execute("SELECT 1 FROM nudge_log WHERE car_id=? AND created_at >= ? LIMIT 1",
                                (r["car_id"], quiet)).fetchone():
                    continue
                if conn.execute("SELECT 1 FROM call_log WHERE car_id=? AND created_at >= ? LIMIT 1",
                                (r["car_id"], quiet)).fetchone():
                    continue
                out.append({"shop_id": shop["id"], "shop_name": shop.get("shop_name") or "OilBook",
                            "lang": shop.get("language") or "uz", "oc_id": r["oc_id"], "car_id": r["car_id"],
                            "plate": r["plate_number"], "owner": r["full_name"] or "",
                            "car": " ".join(x for x in (r["car_brand"], r["car_model"]) if x),
                            "telegram_id": r["telegram_id"], "days": days, "step": step,
                            "discount": disc if step == 2 else 0})
                n += 1
                if n >= DAILY_CAP:
                    break
    return out


def promo_for(car_id: int, today: date = None):
    """Скидка, которую бот пообещал этому клиенту и которая ещё действует, —
    чтобы мастер увидел её в карточке, а не узнал от клиента. None — обещаний
    нет: срок прошёл или клиент уже приезжал после сообщения."""
    today = today or date.today()
    with db.get_conn() as conn:
        r = conn.execute("SELECT discount, created_at FROM nudge_log WHERE car_id=? AND kind='winback2' "
                         "AND discount > 0 ORDER BY id DESC LIMIT 1", (car_id,)).fetchone()
        if not r:
            return None
        until = _d(r["created_at"]) + timedelta(days=PROMO_DAYS)
        if today > until or conn.execute(
                "SELECT 1 FROM oil_changes WHERE car_id=? AND COALESCE(created_at, change_date || ' 23:59:59') > ? LIMIT 1",
                (car_id, r["created_at"])).fetchone():
            return None
    return {"pct": r["discount"], "until": _ds(until)}


TEXT = {
    "ru": {
        "s1": "Здравствуйте{name}! Это «{shop}».\n\nУ машины {plate}{car} срок замены масла прошёл {days} дн. назад. Мы вас ждём — приезжайте, когда удобно.",
        "s2": "Здравствуйте{name}! «{shop}» на связи.\n\nМасло в {plate}{car} пора менять уже {days} дн. Приезжайте — старое масло изнашивает двигатель.",
        "s2_disc": "\n\nДля вас скидка {disc}% на работу, если приедете до {until}.",
        "s3": "Здравствуйте{name}! Последнее напоминание от «{shop}»: масло в {plate}{car} не меняли уже {days} дн. Будем рады видеть вас снова.",
        "book": "📅 Записаться",
        "changed": "✅ Уже поменял",
        # отчёт владельцу
        "r_title": "📊 Итоги {month} · {shop}",
        "r_head": "OilBook вам вернул: {sum} сум",
        "r_remind": "• {n} клиентов приехали после напоминания — {sum} сум",
        "r_winback": "• {n} пропавших клиентов вернулись — {sum} сум",
        "r_debts": "• Долги, погашенные после напоминания — {sum} сум",
        "r_roi": "Подписка {price} сум окупилась в {x} раз(а).",
        "r_prev": "{month}: {sum} сум",
        "r_lost": "Сейчас давно не приезжают: {n} клиентов. {tg} из них OilBook напишет сам, остальным лучше позвонить.",
        "r_none": "В этом месяце клиентов после напоминаний пока не было. Проверьте, что клиенты подключены к боту — тогда OilBook сможет им писать.",
        "r_btn": "Открыть «Возврат клиентов»",
        "months": ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"],
        "months_gen": ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"],
    },
    "uz": {
        "s1": "Assalomu alaykum{name}! Bu «{shop}».\n\n{plate}{car} mashinasida moy almashtirish vaqti {days} kun oldin o'tgan. Sizni kutamiz — qulay vaqtda keling.",
        "s2": "Assalomu alaykum{name}! «{shop}» aloqada.\n\n{plate}{car} moyini almashtirish vaqti {days} kundan beri o'tib ketgan. Keling — eski moy dvigatelni yeyadi.",
        "s2_disc": "\n\n{until} gacha kelsangiz, ish haqiga {disc}% chegirma.",
        "s3": "Assalomu alaykum{name}! «{shop}»dan oxirgi eslatma: {plate}{car} moyi {days} kundan beri almashtirilmagan. Sizni yana ko'rishdan xursand bo'lamiz.",
        "book": "📅 Yozilish",
        "changed": "✅ Almashtirdim",
        "r_title": "📊 {month} yakunlari · {shop}",
        "r_head": "OilBook sizga qaytardi: {sum} so'm",
        "r_remind": "• {n} mijoz eslatmadan keyin keldi — {sum} so'm",
        "r_winback": "• {n} yo'qolgan mijoz qaytdi — {sum} so'm",
        "r_debts": "• Eslatmadan keyin to'langan qarzlar — {sum} so'm",
        "r_roi": "{price} so'mlik obuna {x} barobar qoplandi.",
        "r_prev": "{month}: {sum} so'm",
        "r_lost": "Hozir uzoq vaqt kelmayotganlar: {n} mijoz. Ulardan {tg} tasiga OilBook o'zi yozadi, qolganlariga qo'ng'iroq qilgan ma'qul.",
        "r_none": "Bu oy eslatmadan keyin kelgan mijozlar hali yo'q. Mijozlar botga ulanganini tekshiring — shunda OilBook ularga yoza oladi.",
        "r_btn": "«Mijozlarni qaytarish»ni ochish",
        "months": ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"],
        "months_gen": ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"],
    },
}


def money(n) -> str:
    return f"{int(round(n or 0)):,}".replace(",", " ")


def _lang(lang) -> str:
    return lang if lang in TEXT else "ru"


def client_text(item: dict, today: date = None) -> str:
    L = TEXT[_lang(item.get("lang"))]
    today = today or date.today()
    name = f", {item['owner'].split()[0]}" if item.get("owner") else ""
    car = f" ({item['car']})" if item.get("car") else ""
    kw = {"name": name, "shop": item["shop_name"], "plate": item["plate"], "car": car, "days": item["days"]}
    text = L[f"s{item['step']}"].format(**kw)
    if item["step"] == 2 and item.get("discount"):
        until = today + timedelta(days=PROMO_DAYS)
        text += L["s2_disc"].format(disc=item["discount"], until=until.strftime("%d.%m"))
    return text


def ratio(total, price):
    if not price or not total:
        return None
    return round(total / float(price)) if total >= price * 2 else round(total / float(price), 1)


def month_name(ym: str, lang: str) -> str:
    return TEXT[_lang(lang)]["months"][int(ym[5:7]) - 1]


def owner_report_text(shop: dict, ym: str) -> str:
    """Отчёт владельцу за месяц ym ('2026-11') — для бота 1-го числа и кнопки «Отправить в Telegram»."""
    lang = _lang(shop.get("language"))
    L = TEXT[lang]
    ids = network_ids(shop)
    d1, d2, _ = month_bounds(ym)
    r = report(ids, d1, d2, with_rows=False)
    lines = [L["r_title"].format(month=month_name(ym, lang), shop=shop.get("shop_name") or "OilBook"), ""]
    if not r["total"]:
        lines.append(L["r_none"])
    else:
        lines.append(L["r_head"].format(sum=money(r["total"])))
        if r["remind"]["n"]:
            lines.append(L["r_remind"].format(n=r["remind"]["n"], sum=money(r["remind"]["sum"])))
        if r["winback"]["n"]:
            lines.append(L["r_winback"].format(n=r["winback"]["n"], sum=money(r["winback"]["sum"])))
        if r["debts"]["sum"]:
            lines.append(L["r_debts"].format(sum=money(r["debts"]["sum"])))
        price = monthly_price(shop) if shop.get("role") != "branch" else None
        x = ratio(r["total"], price)
        if x and x >= 1:
            lines += ["", L["r_roi"].format(price=money(price), x=str(x).replace(".", ","))]
        pm = prev_month(ym)
        p1, p2, _ = month_bounds(pm)
        prev = report(ids, p1, p2, with_rows=False)["total"]
        if prev:
            lines.append(L["r_prev"].format(month=month_name(pm, lang).capitalize(), sum=money(prev)))
    lost = lost_list(ids)
    if lost:
        tg = sum(1 for x in lost if x["telegram"]) if settings(shop)["on"] else 0
        lines += ["", L["r_lost"].format(n=len(lost), tg=tg)]
    return "\n".join(lines)


def report_shops(today: date = None) -> list:
    """Кому 1-го числа отправить отчёт: главные и самостоятельные точки с Telegram
    владельца, у которых функция включена и отчёт за прошлый месяц ещё не уходил."""
    today = today or date.today()
    ym = prev_month(today.strftime("%Y-%m"))
    ms = features.modes()
    with db.get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM shops WHERE role='shop' AND is_active=1 AND COALESCE(notify_telegram_id, '') <> '' "
            "AND COALESCE(returned_report_month, '') <> ?", (ym,)).fetchall()]
    return [s for s in rows if features.enabled(FEATURE, s, ms)], ym


@db._serialized
def mark_report_sent(shop_id: int, ym: str):
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET returned_report_month=? WHERE id=?", (ym, shop_id))
        conn.commit()
