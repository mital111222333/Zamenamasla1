"""
Карта точек OilBook и отзывы — маршруты.

Мини-приложение водителя («Мой гараж», вход по Telegram):
  GET  /api/m/points?lat=&lon=   — все точки на карте, своя первой
  GET  /api/m/point/<id>         — карточка точки: рейтинг, метки, отзывы, очередь
  GET  /api/m/reviews/pending    — визиты, которые водитель ещё не оценил
  GET  /api/m/review/<oc_id>     — своя оценка визита (чтобы изменить)
  POST /api/m/review             — оценить визит (только свой, только 7 дней)

Панель точки («Моя точка», владелец — не сотрудник):
  GET  /api/my_shop/reviews                — отзывы своей точки (главная — и филиалов)
  POST /api/my_shop/reviews/<id>/reply     — публичный ответ владельца
  POST /api/my_shop/<id>/map               — показывать / скрыть точку на карте

Платформенный админ: GET /api/admin/reviews, POST /api/admin/reviews/<id>/hide
"""
import logging

from flask import g, jsonify, request

import database as db
import features
import points
from webapp import (_send_telegram_message, admin_required, app, employee_blocked, login_required,
                    tg_client_required)

logger = logging.getLogger(__name__)


def _coord(name, lo, hi):
    try:
        v = float(request.args.get(name))
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


# ---------- мини-приложение ----------

@app.route("/api/m/points")
@tg_client_required
def api_m_points():
    if not points.client_enabled(g.tg_id):
        return jsonify({"ok": False, "error": "off"}), 404
    lat, lon = _coord("lat", -90, 90), _coord("lon", -180, 180)
    if lat is None or lon is None:
        lat = lon = None
    return jsonify(points.list_points(g.tg_id, lat, lon))


@app.route("/api/m/point/<int:shop_id>")
@tg_client_required
def api_m_point(shop_id):
    if not points.client_enabled(g.tg_id):
        return jsonify({"ok": False, "error": "off"}), 404
    p = points.point_detail(shop_id)
    if not p:
        return jsonify({"ok": False, "error": "not_found"}), 404
    p["mine"] = shop_id in points.client_shop_ids(g.tg_id)
    return jsonify({"ok": True, "point": p})


@app.route("/api/m/reviews/pending")
@tg_client_required
def api_m_reviews_pending():
    return jsonify({"ok": True, "pending": points.pending_reviews(g.tg_id)})


@app.route("/api/m/review/<int:oc_id>")
@tg_client_required
def api_m_review_get(oc_id):
    visit = points._visit_for(g.tg_id, oc_id)
    if not visit:
        return jsonify({"ok": False, "error": "not_found"}), 404
    shop = db.get_shop(visit["shop_id"]) or {}
    return jsonify({"ok": True, "review": points.get_my_review(g.tg_id, oc_id),
                    "visit": {"oc_id": oc_id, "shop": shop.get("shop_name") or "", "date": visit["change_date"],
                              "plate": visit["plate_number"], "open": points._in_window(visit)}})


@app.route("/api/m/review", methods=["POST"])
@tg_client_required
def api_m_review_save():
    data = request.get_json(force=True, silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "bad_request"}), 400
    try:
        oc_id = int(data.get("oc_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "bad_request"}), 400
    tags = data.get("tags") if isinstance(data.get("tags"), list) else []
    res = points.save_review(g.tg_id, oc_id, data.get("rating"), tags[:10], data.get("comment"))
    if not res["ok"]:
        code = {"not_yours": 404, "off": 404, "too_late": 409}.get(res["error"], 400)
        return jsonify(res), code
    notify_low(res)
    return jsonify({"ok": True, "review_id": res["review_id"], "low": res["rating"] <= 3})


def notify_low(res: dict):
    """1–3 ⭐ — сразу владельцу точки (и главной, если это филиал)."""
    if not res.get("low_alert"):
        return
    shop = db.get_shop(res["shop_id"]) or {}
    text = points.alert_text(res, shop, shop.get("language") or "ru")
    for tid in points.alert_recipients(res["shop_id"]):
        try:
            _send_telegram_message(tid, text)
        except Exception as e:  # уведомление не должно ломать сохранение отзыва
            logger.warning(f"Уведомление о низкой оценке не отправлено: {e}")


# ---------- панель точки ----------

def _my_shops():
    shops = [db.get_shop(g.shop_id)]
    if not g.is_branch:
        shops += db.get_branches(g.shop_id)
    return [s for s in shops if s]


def _can_edit(shop_id: int) -> bool:
    if shop_id == g.shop_id:
        return True
    return not g.is_branch and db.is_branch_of(shop_id, g.shop_id)


@app.route("/api/my_shop/reviews")
@login_required
@employee_blocked
def api_my_shop_reviews():
    shops = _my_shops()
    if not shops or not features.enabled(points.FEATURE, shops[0]):
        return jsonify({"ok": True, "enabled": False, "shops": []})
    data = {r["shop_id"]: r for r in points.shop_reviews([s["id"] for s in shops])}
    out = []
    for s in shops:
        r = data.get(s["id"]) or {}
        out.append({**r, "shop_id": s["id"], "name": s.get("shop_name") or s.get("username") or "",
                    "show_on_map": int(s.get("show_on_map") if s.get("show_on_map") is not None else 1) == 1,
                    "has_location": s.get("lat") is not None and s.get("lon") is not None})
    return jsonify({"ok": True, "enabled": True, "shops": out,
                    "top_rule": {"avg": points.TOP_MIN_AVG, "n": points.TOP_MIN_N, "days": points.TOP_DAYS}})


@app.route("/api/my_shop/reviews/<int:review_id>/reply", methods=["POST"])
@login_required
@employee_blocked
def api_my_shop_review_reply(review_id):
    sid = points.review_shop_id(review_id)
    if not sid or not _can_edit(sid):
        return jsonify({"ok": False, "error": "not_found"}), 404
    data = request.get_json(force=True, silent=True) or {}
    text = data.get("text") if isinstance(data, dict) else ""
    points.set_reply(sid, review_id, text)
    return jsonify({"ok": True})


@app.route("/api/my_shop/<int:shop_id>/map", methods=["POST"])
@login_required
@employee_blocked
def api_my_shop_map(shop_id):
    if not _can_edit(shop_id):
        return jsonify({"ok": False, "error": "это не ваша точка"}), 403
    data = request.get_json(force=True, silent=True) or {}
    points.set_show_on_map(shop_id, bool(data.get("on")) if isinstance(data, dict) else True)
    return jsonify({"ok": True})


# ---------- платформенный админ ----------

@app.route("/api/admin/reviews")
@admin_required
def api_admin_reviews():
    return jsonify({"ok": True, "reviews": points.admin_list()})


@app.route("/api/admin/reviews/<int:review_id>/hide", methods=["POST"])
@admin_required
def api_admin_review_hide(review_id):
    data = request.get_json(force=True, silent=True) or {}
    ok = points.admin_hide(review_id, bool(data.get("hidden", True)) if isinstance(data, dict) else True)
    return jsonify({"ok": ok}), (200 if ok else 404)
