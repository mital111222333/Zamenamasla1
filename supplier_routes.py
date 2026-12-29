"""Расчёты с фирмой (возврат, график, валюта долга) — маршруты. Логика — в supplier_ledger.py."""
from flask import g, jsonify, request

import database as db
import features
import supplier_ledger as sl
from webapp import app, login_required, profit_blocked

FEATURE = "supplier_v2"


def _denied():
    shop = db.get_shop(g.shop_id) or {}
    if not features.enabled(FEATURE, shop):
        return jsonify({"ok": False, "error": "not_found"}), 404
    if not shop.get("warehouse_enabled"):
        return jsonify({"ok": False, "error": "warehouse_off"}), 403
    return None


def _res(result):
    return jsonify(result), (200 if result.get("ok") else 404 if result.get("error") == "not_found" else 400)


@app.route("/api/suppliers/<int:supplier_id>/returnable")
@login_required
@profit_blocked
def api_sup_returnable(supplier_id):
    off = _denied()
    if off:
        return off
    d = sl.returnable(g.shop_id, supplier_id)
    return _res({"ok": True, **d} if d else {"ok": False, "error": "not_found"})


@app.route("/api/suppliers/<int:supplier_id>/returns", methods=["POST"])
@login_required
@profit_blocked
def api_sup_return(supplier_id):
    off = _denied()
    if off:
        return off
    d = request.get_json(silent=True) or {}
    return _res(sl.add_return(g.shop_id, supplier_id, d.get("lines"), d.get("excess") or "credit", d.get("date"),
                              d.get("note"), d.get("token")))


@app.route("/api/suppliers/<int:supplier_id>/returns/<int:return_id>")
@login_required
@profit_blocked
def api_sup_return_info(supplier_id, return_id):
    off = _denied()
    if off:
        return off
    r = sl.get_return(g.shop_id, supplier_id, return_id)
    return _res({"ok": True, "ret": r} if r else {"ok": False, "error": "not_found"})


@app.route("/api/suppliers/<int:supplier_id>/returns/<int:return_id>/cancel", methods=["POST"])
@login_required
@profit_blocked
def api_sup_return_cancel(supplier_id, return_id):
    off = _denied()
    if off:
        return off
    ok = sl.cancel_return(g.shop_id, supplier_id, return_id, (request.get_json(silent=True) or {}).get("reason"))
    return _res({"ok": True} if ok else {"ok": False, "error": "not_found"})


@app.route("/api/suppliers/<int:supplier_id>/plan", methods=["POST"])
@login_required
@profit_blocked
def api_sup_plan(supplier_id):
    off = _denied()
    if off:
        return off
    return _res(sl.save_plan(g.shop_id, supplier_id, (request.get_json(silent=True) or {}).get("rows")))


@app.route("/api/suppliers/<int:supplier_id>/opening")
@login_required
@profit_blocked
def api_sup_opening(supplier_id):
    off = _denied()
    if off:
        return off
    d = sl.opening(g.shop_id, supplier_id)
    return _res({"ok": True, **d} if d else {"ok": False, "error": "not_found"})
