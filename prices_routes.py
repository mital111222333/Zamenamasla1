"""Экран «Цены» — маршруты. Логика и правила — в prices.py."""
from flask import g, jsonify, request

import database as db
import prices
from webapp import app, employee_blocked, login_required, profit_blocked

LOCKED = "цену продажи меняет главная точка"


def _off():
    if not (db.get_shop(g.shop_id) or {}).get("warehouse_enabled"):
        return jsonify({"ok": False, "error": "warehouse_off"}), 403
    return None


@app.route("/api/prices")
@login_required
@employee_blocked
def api_prices():
    return _off() or jsonify(prices.screen(g.shop_id))


@app.route("/api/prices", methods=["POST"])
@login_required
@employee_blocked
def api_prices_save():
    off = _off()
    if off:
        return off
    if not prices.may_edit(g.shop_id):
        return jsonify({"ok": False, "error": LOCKED}), 403
    data = request.get_json(silent=True) or {}
    items = data.get("items")
    if not isinstance(items, list) or not items or len(items) > 5000 or len(prices._clean(items)) != len(items):
        return jsonify({"ok": False, "error": "неверные данные"}), 400
    return jsonify(prices.change(g.shop_id, items, "screen" if len(items) > 1 else "edit"))


@app.route("/api/prices/resolve", methods=["POST"])
@login_required
@profit_blocked
def api_prices_resolve():
    data = request.get_json(silent=True) or {}
    ids = data.get("product_ids")
    if not isinstance(ids, list) or data.get("mode") not in ("head", "own"):
        return jsonify({"ok": False, "error": "неверные данные"}), 400
    return jsonify(prices.resolve(g.shop_id, ids, data["mode"] == "own"))


@app.route("/api/prices/undo", methods=["POST"])
@login_required
@employee_blocked
def api_prices_undo():
    if not prices.may_edit(g.shop_id):
        return jsonify({"ok": False, "error": LOCKED}), 403
    res = prices.undo(g.shop_id, (request.get_json(silent=True) or {}).get("batch") or "")
    return jsonify(res), (200 if res["ok"] else 404)


@app.route("/api/prices/branch/<int:branch_id>", methods=["POST"])
@login_required
@profit_blocked
def api_prices_branch(branch_id):
    """Разрешить филиалу самому менять цены продажи."""
    on = bool((request.get_json(silent=True) or {}).get("on"))
    if not prices.set_branch_permission(g.shop_id, branch_id, on):
        return jsonify({"ok": False, "error": "это не ваш филиал"}), 403
    return jsonify({"ok": True, "on": on})
