"""
Карта точек OilBook и отзывы водителей.

Честность — главное:
  • оценку ставит только водитель, который РЕАЛЬНО был на точке: один визит
    (запись замены) = один отзыв, в течение REVIEW_DAYS дней после визита;
  • владелец может публично ответить, но удалить отзыв не может;
    скрыть оскорбление может только платформенный админ;
  • 1–3 звезды — владельцу сразу уведомление в Telegram, чтобы успел исправить.

Рейтинг для сортировки — «взвешенный» (байесовский): точка с двумя пятёрками
не обгоняет точку с двумястами оценками 4.8. «Top OilBook» — за последние
TOP_DAYS дней средняя ≥ TOP_MIN_AVG и отзывов ≥ TOP_MIN_N.

Своя точка водителя (где обслуживается его машина) всегда показывается первой —
чтобы точки не боялись, что их клиент уйдёт к соседу.

Ни телефонов, ни госномеров других водителей, ни сумм здесь наружу не отдаётся.
"""
import json
import math
import os
from datetime import datetime, timedelta

import database as db
import features

FEATURE = "points_map"
REVIEW_DAYS = 7           # сколько дней после визита можно оценить / изменить оценку
TOP_DAYS = 90
TOP_MIN_AVG = 4.7
TOP_MIN_N = 30
BAYES_C = 10              # «вес» средней по сети для точек с малым числом отзывов
BAYES_DEFAULT = 4.5
ASK_AFTER_MIN = 60        # бот просит оценить через час после записи...
ASK_WITHIN_H = 24         # ...и не позже суток
QUEUE_NEAREST = 40        # живую очередь считаем только для ближайших точек
COMMENT_MAX = 500
REPLY_MAX = 500
TAGS_GOOD = ("fast", "polite", "fair", "clean", "explained")
TAGS_BAD = ("slow", "pricey", "rude", "dirty", "unclear")
ALL_TAGS = TAGS_GOOD + TAGS_BAD


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _since(days: int) -> str:
    return (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def km_between(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1.0, a)))


def mask_name(full_name) -> str:
    """«Азиз Каримов» → «Азиз К.»; пусто → ""."""
    parts = [p for p in str(full_name or "").replace(".", " ").split() if p]
    if not parts:
        return ""
    first = parts[0][:20]
    return f"{first} {parts[1][0].upper()}." if len(parts) > 1 else first


def _clean_tags(tags, rating) -> list:
    allowed = TAGS_BAD if rating <= 3 else TAGS_GOOD
    out = []
    for t in tags or []:
        t = str(t)
        if t in allowed and t not in out:
            out.append(t)
    return out


# ---------- какие точки видны на карте ----------

def visible_shops() -> list:
    """Активные точки и филиалы с локацией, которые не скрыли себя с карты и у
    которых включена функция. Пока функция в режиме «бета» — только пробные
    точки (вместе с демо-данными); когда «всем» — демо-аккаунты скрыты."""
    ms = features.modes()
    mode = ms.get(FEATURE, "off")
    if mode == "off":
        return []
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT * FROM shops
            WHERE is_active=1 AND COALESCE(role, 'shop') IN ('shop', 'branch')
              AND lat IS NOT NULL AND lon IS NOT NULL AND COALESCE(show_on_map, 1)=1
        """).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        if not features.enabled(FEATURE, r, ms):
            continue
        if mode == "all" and r.get("is_demo"):
            continue
        out.append(r)
    return out


def _public(shop: dict) -> dict:
    return {"id": shop["id"], "name": shop.get("shop_name") or "", "address": shop.get("address") or "",
            "hours": shop.get("hours") or "", "phone": shop.get("phone") or "",
            "lat": shop.get("lat"), "lon": shop.get("lon")}


# ---------- рейтинг ----------

def _stats(shop_ids) -> dict:
    ids = list({int(i) for i in shop_ids})
    out = {i: {"n": 0, "sum": 0, "n90": 0, "sum90": 0, "dist": {k: 0 for k in range(1, 6)},
               "tags": {}} for i in ids}
    if not ids:
        return out
    since = _since(TOP_DAYS)
    marks = ",".join("?" * len(ids))
    with db.get_conn() as conn:
        rows = conn.execute(f"""SELECT shop_id, rating, tags, created_at FROM reviews
                                WHERE hidden=0 AND shop_id IN ({marks})""", ids).fetchall()
    for r in rows:
        st = out[r["shop_id"]]
        st["n"] += 1
        st["sum"] += r["rating"]
        st["dist"][r["rating"]] = st["dist"].get(r["rating"], 0) + 1
        if (r["created_at"] or "") >= since:
            st["n90"] += 1
            st["sum90"] += r["rating"]
        try:
            for t in json.loads(r["tags"] or "[]"):
                if t in ALL_TAGS:
                    st["tags"][t] = st["tags"].get(t, 0) + 1
        except (ValueError, TypeError):
            pass
    return out


def network_mean() -> float:
    with db.get_conn() as conn:
        r = conn.execute("SELECT AVG(rating) AS a, COUNT(*) AS n FROM reviews WHERE hidden=0").fetchone()
    if not r or not r["n"] or r["n"] < 20:
        return BAYES_DEFAULT
    return float(r["a"])


def bayes(st: dict, mean: float) -> float:
    return (BAYES_C * mean + st["sum"]) / (BAYES_C + st["n"])


def is_top(st: dict) -> bool:
    return st["n90"] >= TOP_MIN_N and st["sum90"] / st["n90"] >= TOP_MIN_AVG


def _avg(st: dict):
    return round(st["sum"] / st["n"], 1) if st["n"] else None


def _queue_now(shop_id: int) -> dict:
    try:
        rows = db.queue_list(shop_id)
    except Exception:
        return {"cars": 0, "eta": 0}
    live = [r for r in rows if r.get("status") in ("wait", "work")]
    if not live:
        return {"cars": 0, "eta": 0}
    wait = [r.get("eta_min") or 0 for r in live if r.get("status") == "wait"]
    work = [r.get("eta_min") or 0 for r in live if r.get("status") == "work"]
    eta = max(wait) if wait else (min(work) if work else 0)
    return {"cars": len(live), "eta": int(eta)}


def client_shop_ids(tg_id: int) -> list:
    """Точки, где водитель — клиент (своя точка — первой показывается ему)."""
    with db.get_conn() as conn:
        rows = conn.execute("SELECT DISTINCT shop_id FROM clients WHERE telegram_id=?", (tg_id,)).fetchall()
    return [r["shop_id"] for r in rows]


def client_enabled(tg_id: int) -> bool:
    """Вкладка «Точки» в «Мой гараж»: функция включена хотя бы у одной точки
    водителя (в бете — только у клиентов пробной точки)."""
    ms = features.modes()
    if ms.get(FEATURE, "off") == "off":
        return False
    if ms.get(FEATURE) == "all":
        return True
    # платформенный админ видит вкладку и в бете — чтобы проверить до запуска
    admin = str(os.environ.get("ADMIN_TELEGRAM_ID") or "").strip()
    if admin and admin == str(tg_id):
        return True
    for sid in client_shop_ids(tg_id):
        shop = db.get_shop(sid)
        if shop and features.enabled(FEATURE, shop, ms):
            return True
    return False


def list_points(tg_id: int, lat=None, lon=None) -> dict:
    shops = visible_shops()
    mine = set(client_shop_ids(tg_id))
    stats = _stats([s["id"] for s in shops])
    mean = network_mean()
    has_loc = lat is not None and lon is not None
    items = []
    for s in shops:
        st = stats[s["id"]]
        p = _public(s)
        p.update({"rating": _avg(st), "n": st["n"], "top": is_top(st), "mine": s["id"] in mine,
                  "km": round(km_between(lat, lon, s["lat"], s["lon"]), 1) if has_loc else None})
        p["_bayes"] = bayes(st, mean)
        items.append(p)
    # живая очередь — только для ближайших (или всех своих)
    near = sorted(items, key=lambda p: p["km"] if p["km"] is not None else 0)[:QUEUE_NEAREST]
    near_ids = {p["id"] for p in near} | mine
    for p in items:
        p["queue"] = _queue_now(p["id"]) if p["id"] in near_ids else None
        cars = (p["queue"] or {}).get("cars") or 0
        score = p["_bayes"] - 0.03 * cars
        if p["km"] is not None:
            score -= 0.06 * min(p["km"], 30)
        p["score"] = round(score, 4)
        p["bayes"] = round(p.pop("_bayes"), 3)
    items.sort(key=lambda p: (not p["mine"], -p["score"]))
    return {"ok": True, "points": items, "top_rule": {"avg": TOP_MIN_AVG, "n": TOP_MIN_N, "days": TOP_DAYS}}


def point_detail(shop_id: int) -> dict:
    shop = next((s for s in visible_shops() if s["id"] == shop_id), None)
    if not shop:
        return None
    st = _stats([shop_id])[shop_id]
    p = _public(shop)
    p.update({"rating": _avg(st), "n": st["n"], "top": is_top(st), "dist": st["dist"],
              "tags": sorted(([k, v] for k, v in st["tags"].items() if k in TAGS_GOOD), key=lambda x: -x[1]),
              "queue": _queue_now(shop_id)})
    with db.get_conn() as conn:
        rows = conn.execute("""SELECT id, rating, tags, comment, author, car_label, reply, reply_at, created_at
                               FROM reviews WHERE shop_id=? AND hidden=0
                               ORDER BY created_at DESC, id DESC LIMIT 30""", (shop_id,)).fetchall()
    p["reviews"] = [_review_public(r) for r in rows]
    return p


def _review_public(r) -> dict:
    try:
        tags = [t for t in json.loads(r["tags"] or "[]") if t in ALL_TAGS]
    except (ValueError, TypeError):
        tags = []
    return {"id": r["id"], "rating": r["rating"], "tags": tags, "comment": r["comment"] or "",
            "author": r["author"] or "", "car": r["car_label"] or "", "date": (r["created_at"] or "")[:10],
            "reply": r["reply"] or "", "reply_date": (r["reply_at"] or "")[:10]}


# ---------- оценка визита ----------

def _visit_for(tg_id: int, oc_id: int):
    """Запись замены этого водителя (по его Telegram) или None."""
    with db.get_conn() as conn:
        r = conn.execute("""
            SELECT oc.id, oc.change_date, oc.created_at, c.id AS car_id, c.shop_id, c.plate_number,
                   c.car_brand, c.car_model, cl.full_name, cl.telegram_id
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id JOIN clients cl ON cl.id = c.client_id
            WHERE oc.id=?
        """, (oc_id,)).fetchone()
    if not r or not r["telegram_id"] or int(r["telegram_id"]) != int(tg_id):
        return None
    if (r["plate_number"] or "") == db.WALKIN_PLATE:
        return None
    return dict(r)


def _in_window(visit: dict) -> bool:
    day = str(visit.get("created_at") or visit.get("change_date") or "")[:10]
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError:
        return False
    return (datetime.now().date() - d).days <= REVIEW_DAYS


def pending_reviews(tg_id: int) -> list:
    """Визиты за последние дни, которые водитель ещё не оценил."""
    since = (datetime.now() - timedelta(days=REVIEW_DAYS)).strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.id, oc.change_date, c.shop_id, c.plate_number, s.shop_name
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id JOIN clients cl ON cl.id = c.client_id
            JOIN shops s ON s.id = c.shop_id
            LEFT JOIN reviews rv ON rv.oil_change_id = oc.id
            WHERE cl.telegram_id=? AND rv.id IS NULL AND c.plate_number != ?
              AND substr(COALESCE(oc.created_at, oc.change_date), 1, 10) >= ?
            ORDER BY oc.id DESC LIMIT 5
        """, (tg_id, db.WALKIN_PLATE, since)).fetchall()
    ms = features.modes()
    out = []
    for r in rows:
        shop = db.get_shop(r["shop_id"])
        if shop and features.enabled(FEATURE, shop, ms):
            out.append({"oc_id": r["id"], "shop_id": r["shop_id"], "shop": r["shop_name"] or "",
                        "date": r["change_date"], "plate": r["plate_number"]})
    return out


def get_my_review(tg_id: int, oc_id: int):
    with db.get_conn() as conn:
        r = conn.execute("SELECT * FROM reviews WHERE oil_change_id=? AND tg_id=?", (oc_id, tg_id)).fetchone()
    if not r:
        return None
    out = _review_public(r)
    out["oc_id"] = oc_id
    return out


@db._serialized
def save_review(tg_id: int, oc_id: int, rating, tags=None, comment=None) -> dict:
    """Сохраняет или обновляет оценку визита. Возвращает
    {"ok", "review_id", "shop_id", "low_alert"} или {"ok": False, "error"}.
    low_alert — владельцу нужно уведомление (оценка стала 1–3)."""
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        return {"ok": False, "error": "rating"}
    if not 1 <= rating <= 5:
        return {"ok": False, "error": "rating"}
    visit = _visit_for(tg_id, oc_id)
    if not visit:
        return {"ok": False, "error": "not_yours"}
    shop = db.get_shop(visit["shop_id"])
    if not shop or not features.enabled(FEATURE, shop):
        return {"ok": False, "error": "off"}
    if not _in_window(visit):
        return {"ok": False, "error": "too_late"}
    tags = _clean_tags(tags, rating)
    keep = comment is None                 # текст не прислали — прежний остаётся; пустой — стирает его
    comment = " ".join(str(comment or "").split())[:COMMENT_MAX] or None
    author = mask_name(visit.get("full_name"))
    car_label = " ".join(x for x in (visit.get("car_brand"), visit.get("car_model")) if x) or None
    now = _now()
    with db.get_conn() as conn:
        ex = conn.execute("SELECT id, rating, tg_id FROM reviews WHERE oil_change_id=?", (oc_id,)).fetchone()
        if ex and int(ex["tg_id"]) != int(tg_id):
            return {"ok": False, "error": "not_yours"}
        if ex:
            conn.execute("""UPDATE reviews SET rating=?, tags=?, comment=CASE WHEN ? THEN comment ELSE ? END, author=?,
                            car_label=?, updated_at=? WHERE id=?""",
                         (rating, json.dumps(tags), keep, comment, author, car_label, now, ex["id"]))
            rid = ex["id"]
            low_alert = rating <= 3 and ex["rating"] > 3
        else:
            cur = conn.execute("""INSERT INTO reviews (shop_id, oil_change_id, car_id, tg_id, rating, tags, comment,
                                                       author, car_label, created_at)
                                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                               (visit["shop_id"], oc_id, visit["car_id"], tg_id, rating, json.dumps(tags),
                                comment, author, car_label, now))
            rid = cur.lastrowid
            low_alert = rating <= 3
        conn.commit()
    return {"ok": True, "review_id": rid, "shop_id": visit["shop_id"], "low_alert": low_alert,
            "rating": rating, "tags": tags, "comment": comment or "", "plate": visit["plate_number"]}


def alert_recipients(shop_id: int) -> list:
    """Кому писать об оценке 1–3: Telegram точки и, для филиала, — главной."""
    shop = db.get_shop(shop_id) or {}
    ids = []
    for s in (shop, db.get_shop(shop.get("parent_shop_id")) if shop.get("parent_shop_id") else None):
        tid = (s or {}).get("notify_telegram_id")
        if tid and str(tid) not in ids:
            ids.append(str(tid))
    return ids


TAG_TEXT = {
    "ru": {"fast": "Быстро", "polite": "Вежливо", "fair": "Честная цена", "clean": "Чисто",
           "explained": "Объяснили, что меняют", "slow": "Долго ждал", "pricey": "Дорого", "rude": "Грубо",
           "dirty": "Грязно", "unclear": "Не объяснили"},
    "uz": {"fast": "Tez", "polite": "Xushmuomala", "fair": "Halol narx", "clean": "Toza",
           "explained": "Nimani almashtirishni tushuntirishdi", "slow": "Uzoq kutdim", "pricey": "Qimmat",
           "rude": "Qo'pol", "dirty": "Iflos", "unclear": "Tushuntirishmadi"},
}


def alert_text(res: dict, shop: dict, lang: str) -> str:
    lang = lang if lang in TAG_TEXT else "ru"
    tags = ", ".join(TAG_TEXT[lang][t] for t in res.get("tags") or [])
    stars = "⭐" * res["rating"]
    name = shop.get("shop_name") or shop.get("username") or ""
    if lang == "uz":
        txt = (f"⚠️ Past baho: {stars} ({res['rating']}/5)\n{name} · mashina {res.get('plate') or ''}\n"
               + (f"Nima yoqmadi: {tags}\n" if tags else "")
               + (f"Izoh: «{res['comment']}»\n" if res.get("comment") else "")
               + "\nMijoz bilan bog'lanib, vaziyatni to'g'rilang. Javobni panelda «Mening nuqtam» → «Haydovchilar fikri»da yozish mumkin.")
    else:
        txt = (f"⚠️ Низкая оценка: {stars} ({res['rating']}/5)\n{name} · машина {res.get('plate') or ''}\n"
               + (f"Что не так: {tags}\n" if tags else "")
               + (f"Комментарий: «{res['comment']}»\n" if res.get("comment") else "")
               + "\nСвяжитесь с клиентом и исправьте ситуацию. Ответить публично можно в панели: «Моя точка» → «Отзывы водителей».")
    return txt


# ---------- бот: «Оцените обслуживание» ----------

def due_asks(limit: int = 200) -> list:
    """Визиты, о которых пора спросить оценку: записаны час–сутки назад,
    клиент в боте, ещё не спрашивали и не оценил."""
    now = datetime.now()
    a = (now - timedelta(hours=ASK_WITHIN_H)).strftime("%Y-%m-%d %H:%M:%S")
    b = (now - timedelta(minutes=ASK_AFTER_MIN)).strftime("%Y-%m-%d %H:%M:%S")
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.id AS oc_id, c.shop_id, c.plate_number AS plate, cl.telegram_id, s.shop_name,
                   COALESCE(s.language, 'ru') AS lang
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id JOIN clients cl ON cl.id = c.client_id
            JOIN shops s ON s.id = c.shop_id
            LEFT JOIN review_asks ra ON ra.oil_change_id = oc.id
            LEFT JOIN reviews rv ON rv.oil_change_id = oc.id
            WHERE cl.telegram_id IS NOT NULL AND ra.oil_change_id IS NULL AND rv.id IS NULL
              AND c.plate_number != ? AND oc.created_at BETWEEN ? AND ? AND s.is_active=1
            ORDER BY oc.id LIMIT ?
        """, (db.WALKIN_PLATE, a, b, limit)).fetchall()
    ms = features.modes()
    out = []
    for r in rows:
        shop = db.get_shop(r["shop_id"])
        if shop and features.enabled(FEATURE, shop, ms):
            out.append(dict(r))
    return out


@db._serialized
def mark_asked(oc_id: int, tg_id: int):
    with db.get_conn() as conn:
        conn.execute("INSERT OR IGNORE INTO review_asks (oil_change_id, tg_id, sent_at) VALUES (?, ?, ?)",
                     (oc_id, tg_id, _now()))
        conn.commit()


# ---------- панель точки ----------

def shop_reviews(shop_ids) -> list:
    """Для «Моя точка»: сводка и последние отзывы по каждой точке."""
    ids = [int(i) for i in shop_ids]
    stats = _stats(ids)
    out = []
    with db.get_conn() as conn:
        for sid in ids:
            rows = conn.execute("""SELECT id, rating, tags, comment, author, car_label, reply, reply_at, created_at
                                   FROM reviews WHERE shop_id=? AND hidden=0
                                   ORDER BY created_at DESC, id DESC LIMIT 50""", (sid,)).fetchall()
            st = stats[sid]
            out.append({"shop_id": sid, "rating": _avg(st), "n": st["n"], "top": is_top(st),
                        "n90": st["n90"], "reviews": [_review_public(r) for r in rows]})
    return out


@db._serialized
def set_reply(shop_id: int, review_id: int, text) -> bool:
    text = " ".join(str(text or "").split())[:REPLY_MAX] or None
    with db.get_conn() as conn:
        cur = conn.execute("UPDATE reviews SET reply=?, reply_at=? WHERE id=? AND shop_id=?",
                           (text, _now() if text else None, review_id, shop_id))
        conn.commit()
        return cur.rowcount > 0


def review_shop_id(review_id: int):
    with db.get_conn() as conn:
        r = conn.execute("SELECT shop_id FROM reviews WHERE id=?", (review_id,)).fetchone()
    return r["shop_id"] if r else None


@db._serialized
def set_show_on_map(shop_id: int, on: bool) -> bool:
    with db.get_conn() as conn:
        cur = conn.execute("UPDATE shops SET show_on_map=? WHERE id=?", (1 if on else 0, shop_id))
        conn.commit()
        return cur.rowcount > 0


# ---------- платформенный админ ----------

def admin_list(limit: int = 100) -> list:
    with db.get_conn() as conn:
        rows = conn.execute("""SELECT rv.id, rv.rating, rv.comment, rv.reply, rv.hidden, rv.created_at, rv.author,
                                      s.shop_name
                               FROM reviews rv JOIN shops s ON s.id = rv.shop_id
                               WHERE rv.comment IS NOT NULL OR rv.reply IS NOT NULL OR rv.hidden=1
                               ORDER BY rv.id DESC LIMIT ?""", (limit,)).fetchall()
    return [dict(r) for r in rows]


@db._serialized
def admin_hide(review_id: int, hidden: bool) -> bool:
    with db.get_conn() as conn:
        cur = conn.execute("UPDATE reviews SET hidden=? WHERE id=?", (1 if hidden else 0, review_id))
        conn.commit()
        return cur.rowcount > 0


def shop_brief(shop_id: int) -> dict:
    """Для виджета «Ваша точка» в «Мой гараж»: рейтинг, Top и очередь сейчас."""
    if not shop_id:
        return None
    st = _stats([shop_id])[int(shop_id)]
    return {"rating": _avg(st), "n": st["n"], "top": is_top(st), "queue": _queue_now(int(shop_id))}
