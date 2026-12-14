"""
Админка → «Бета-тест»: переключатели новых функций, пробные точки,
пробная точка с демо-данными. Только для платформенного админа.
"""
from flask import jsonify, request

import database as db
import demo_seed
import features
from webapp import admin_required, app


@app.route("/api/admin/beta")
@admin_required
def api_admin_beta():
    ms = features.modes()
    feats = [{"key": k, "title": v["title"], "desc": v["desc"], "mode": ms[k]} for k, v in features.FEATURES.items()]
    return jsonify({"ok": True, "features": feats, "shops": db.list_beta_candidates()})


@app.route("/api/admin/beta/feature", methods=["POST"])
@admin_required
def api_admin_beta_feature():
    data = request.get_json(force=True) or {}
    key, mode = data.get("key"), data.get("mode")
    if key not in features.FEATURES or mode not in features.MODES:
        return jsonify({"ok": False, "error": "bad"}), 400
    db.set_feature_mode(key, mode)
    return jsonify({"ok": True, "mode": mode})


@app.route("/api/admin/beta/shop", methods=["POST"])
@admin_required
def api_admin_beta_shop():
    data = request.get_json(force=True) or {}
    shop = db.get_shop(int(data.get("shop_id") or 0))
    if not shop or (shop.get("role") or "shop") != "shop":
        return jsonify({"ok": False, "error": "только главная или самостоятельная точка"}), 400
    db.set_shop_beta(shop["id"], bool(data.get("beta")))
    return jsonify({"ok": True})


@app.route("/api/admin/beta/demo_shop", methods=["POST"])
@admin_required
def api_admin_beta_demo_shop():
    data = request.get_json(force=True) or {}
    username = (data.get("username") or "").strip() or None
    if username and db.username_taken(username):
        return jsonify({"ok": False, "error": "такой логин уже занят"}), 400
    info = demo_seed.create_demo_shop(username=username)
    return jsonify({"ok": True, **info})
