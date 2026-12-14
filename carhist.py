"""
Пункт 3: честный пробег по всей сети OilBook и «Продаю машину».

Пробег машины — общий по госномеру во всех точках (как и история без цен).
Правила:
  • запись с km_flag='cluster' (мастер отметил «меняли щиток / спидометр»)
    начинает отсчёт заново — сравниваем только с тем, что после неё;
  • пробег меньше самого большого известного (с последней 'cluster') —
    это «пробег уменьшался»: в записи km_flag 'lower' или 'rollback';
  • точки и мастера в паспорте за «уменьшался» не называются — только дата.

«Продаю машину»: водитель в «Мой гараж» создаёт ссылку на паспорт для
покупателя и сам решает, показывать ли суммы и своё имя, и сколько она живёт.
Телефон владельца не показывается никогда.
"""
import secrets
from datetime import date, datetime, timedelta

import database as db
import features

FEATURE = "car_history_km"
FLAGS = ("lower", "rollback", "cluster")
REASONS = ("rollback", "cluster")      # что мастер может выбрать сам
SALE_DAYS = (7, 30, 0)                 # 0 — пока владелец не отключит
MAX_SALE_LINKS = 5                     # активных ссылок на одну машину


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def enabled_for_shop_id(shop_id) -> bool:
    shop = db.get_shop(shop_id) if shop_id else None
    return bool(shop) and features.enabled(FEATURE, shop)


def km_rows(plate: str, exclude_oc_id=None) -> list:
    """Все записи пробега машины по сети, по порядку времени."""
    plate = db.normalize_plate(plate or "")
    if not plate or plate == db.WALKIN_PLATE:
        return []
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.id, oc.change_date, oc.mileage, oc.km_flag, s.shop_name, s.id AS shop_id
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id JOIN shops s ON s.id = c.shop_id
            WHERE c.plate_number = ? AND oc.mileage IS NOT NULL AND oc.mileage > 0 AND oc.id <> ?
            ORDER BY oc.change_date, COALESCE(oc.created_at, oc.change_date), oc.id
        """, (plate, exclude_oc_id or 0)).fetchall()
    return [dict(r) for r in rows]


def baseline(plate: str, exclude_oc_id=None):
    """Самый большой известный пробег с последней замены щитка: {km, date, shop_id, shop}."""
    best = None
    for r in km_rows(plate, exclude_oc_id):
        if r["km_flag"] == "cluster":
            best = None
        if best is None or r["mileage"] >= best["km"]:
            best = {"km": r["mileage"], "date": r["change_date"], "shop_id": r["shop_id"], "shop": r["shop_name"]}
    return best


def check_on_save(oc_id: int, shop_id: int, plate: str, mileage, reason=None):
    """После сохранения замены: пробег меньше известного → отметка в записи.
    Мастер мог сам объяснить причину (reason): 'cluster' или 'rollback'."""
    if not mileage or not enabled_for_shop_id(shop_id):
        return None
    try:
        km = int(mileage)
    except (TypeError, ValueError):
        return None
    base = baseline(plate, exclude_oc_id=oc_id)
    if not base or km >= base["km"]:
        return None
    flag = reason if reason in REASONS else "lower"
    with db.WRITE_LOCK, db.get_conn() as conn:
        conn.execute("UPDATE oil_changes SET km_flag=? WHERE id=?", (flag, oc_id))
        conn.commit()
    return flag


def verdict(plate: str) -> dict:
    """Для паспорта: подтверждён ли пробег, когда уменьшался, точки для графика."""
    rows = km_rows(plate)
    out = {"state": "none", "km": None, "shops": 0, "points": [], "lower": [], "cluster": [], "count": len(rows)}
    if not rows:
        return out
    top = None
    for r in rows:
        if r["km_flag"] == "cluster":
            out["cluster"].append(r["change_date"])
            top = r["mileage"]
            continue
        if r["km_flag"] in ("lower", "rollback") or (top is not None and r["mileage"] < top):
            out["lower"].append(r["change_date"])
        top = r["mileage"] if top is None else max(top, r["mileage"])
    out["km"] = rows[-1]["mileage"]
    out["shops"] = len({r["shop_id"] for r in rows})
    if out["lower"]:
        out["state"] = "lower"
    elif len(rows) >= 2:
        out["state"] = "ok"
    out["points"] = _chart(rows)
    return out


def _chart(rows, w=320, h=110, pad=8) -> list:
    """Точки графика пробега (x, y в пикселях) — рисует сам шаблон, без библиотек."""
    if len(rows) < 2:
        return []
    days = [date.fromisoformat(r["change_date"][:10]) for r in rows]
    kms = [r["mileage"] for r in rows]
    d0, d1 = days[0], days[-1]
    span = max(1, (d1 - d0).days)
    lo, hi = min(kms), max(kms)
    rng = max(1, hi - lo)
    pts = []
    for d, k, r in zip(days, kms, rows):
        x = pad + (w - 2 * pad) * (d - d0).days / span
        y = h - pad - (h - 2 * pad) * (k - lo) / rng
        pts.append({"x": round(x, 1), "y": round(y, 1), "bad": r["km_flag"] in ("lower", "rollback")})
    return pts


# ---------- «Продаю машину» ----------

def _owns(tg_id: int, plate: str):
    """Машина этого водителя (по Telegram) — и её точка, если там включена функция."""
    plate = db.normalize_plate(plate or "")
    with db.get_conn() as conn:
        row = conn.execute("""
            SELECT c.shop_id FROM cars c JOIN clients cl ON cl.id = c.client_id
            WHERE cl.telegram_id = ? AND c.plate_number = ? ORDER BY c.id DESC LIMIT 1
        """, (tg_id, plate)).fetchone()
    return (plate, row["shop_id"]) if row else (None, None)


def sale_allowed(tg_id: int, plate: str) -> bool:
    plate, sid = _owns(tg_id, plate)
    return bool(plate) and enabled_for_shop_id(sid)


def _link_view(r) -> dict:
    return {"token": r["token"], "plate": r["plate"], "show_costs": bool(r["show_costs"]),
            "show_owner": bool(r["show_owner"]), "expires_at": r["expires_at"], "views": r["views"],
            "created_at": r["created_at"]}


def _active_sql() -> str:
    return "revoked=0 AND (expires_at IS NULL OR expires_at >= ?)"


def list_sale_links(tg_id: int, plate: str) -> list:
    plate = db.normalize_plate(plate or "")
    with db.get_conn() as conn:
        rows = conn.execute(f"SELECT * FROM sale_links WHERE tg_id=? AND plate=? AND {_active_sql()} ORDER BY id DESC",
                            (tg_id, plate, _now())).fetchall()
    return [_link_view(r) for r in rows]


def create_sale_link(tg_id: int, plate: str, show_costs=False, show_owner=False, days=30):
    plate, sid = _owns(tg_id, plate)
    if not plate or not enabled_for_shop_id(sid):
        return None, "not_found"
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 30
    if days not in SALE_DAYS:
        days = 30
    if len(list_sale_links(tg_id, plate)) >= MAX_SALE_LINKS:
        return None, "too_many"
    token = secrets.token_urlsafe(9)
    exp = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d 23:59:59") if days else None
    with db.WRITE_LOCK, db.get_conn() as conn:
        conn.execute("INSERT INTO sale_links (token, plate, tg_id, show_costs, show_owner, expires_at, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (token, plate, tg_id, 1 if show_costs else 0, 1 if show_owner else 0, exp, _now()))
        conn.commit()
    return token, None


def revoke_sale_link(tg_id: int, token: str) -> bool:
    with db.WRITE_LOCK, db.get_conn() as conn:
        n = conn.execute("UPDATE sale_links SET revoked=1 WHERE token=? AND tg_id=?", (str(token)[:40], tg_id)).rowcount
        conn.commit()
    return bool(n)


def open_sale_link(token: str):
    """Публичная страница по ссылке: активная ссылка → её настройки (+1 просмотр)."""
    with db.WRITE_LOCK, db.get_conn() as conn:
        r = conn.execute(f"SELECT * FROM sale_links WHERE token=? AND {_active_sql()}", (str(token)[:40], _now())).fetchone()
        if not r:
            return None
        conn.execute("UPDATE sale_links SET views = views + 1 WHERE id=?", (r["id"],))
        conn.commit()
        d = dict(r)
        d["views"] += 1
        pt = conn.execute("SELECT c.passport_token FROM cars c JOIN clients cl ON cl.id = c.client_id "
                          "WHERE c.plate_number=? AND cl.telegram_id=? AND COALESCE(c.passport_token, '') <> '' "
                          "ORDER BY c.id DESC LIMIT 1", (d["plate"], d["tg_id"])).fetchone()
    d["passport_token"] = pt["passport_token"] if pt else None
    return d


def qr_svg(link: str) -> str:
    try:
        import io
        import segno
        buf = io.BytesIO()
        segno.make(link, error="m").save(buf, kind="svg", scale=4, border=1, xmldecl=False, svgns=True,
                                         omitsize=False, dark="#0A2540")
        return buf.getvalue().decode("utf-8")
    except Exception:
        return ""
