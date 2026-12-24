"""
Склад — маршруты панели: «Обзор» сети, приёмка товара («Принял»),
ревизия, списание, журнал движения. Логика — в wh_hub.py.

Деньги (стоимость, недостача в сумах, цена закупки) отдаются только
владельцу главной / самостоятельной точки — как во всём складе.
"""
from flask import g, jsonify, request

import database as db
import wh_hub
import wh_net
from webapp import app, login_required


def _shop():
    return db.get_shop(g.shop_id) or {}


def _is_owner() -> bool:
    """Владелец главной / самостоятельной точки (не филиал, не сотрудник)."""
    return not g.is_employee and not g.is_branch


def _wh_on(shop) -> bool:
    return bool(shop and shop.get("warehouse_enabled"))


def _err(code, status=400, **extra):
    return jsonify({"ok": False, "error": code, **extra}), status


def _target_shop(raw):
    """Чей склад: свой или (для главной) склад своего филиала."""
    try:
        sid = int(raw) if raw not in (None, "") else g.shop_id
    except (TypeError, ValueError):
        return None
    if sid == g.shop_id:
        return sid
    if _is_owner() and db.is_branch_of(sid, g.shop_id):
        return sid
    return None


def _actor() -> str:
    return db.current_actor() or ""


def _account_label() -> str:
    shop = _shop()
    return shop.get("shop_name") or shop.get("username") or ""


# ------------------------------ Обзор ------------------------------

@app.route("/api/wh/hub")
@login_required
def api_wh_hub():
    if not _is_owner():
        return _err("forbidden", 403)
    if not _wh_on(_shop()):
        return _err("warehouse_off", 403)
    return jsonify(wh_hub.hub(g.shop_id))


# ----------------------------- Приёмка -----------------------------

@app.route("/api/wh/receipts/pending")
@login_required
def api_wh_receipts_pending():
    """Что пришло на мою точку и ждёт «Принял» — видят все на точке
    (и сотрудник), только количество, без денег."""
    shop = _shop()
    rev = None
    if _wh_on(shop):
        st = wh_hub.active_revision(g.shop_id)
        if st:
            rev = st
    out = {"ok": True, "receipts": wh_hub.pending_receipts(g.shop_id), "revision": rev}
    if _is_owner() and _wh_on(shop):
        out["requests"] = [{"id": r["id"], "shop": r["shop"], "n": len(r["lines"]), "created_at": r["created_at"]}
                           for r in wh_net.open_requests(g.shop_id)]
    return jsonify(out)


@app.route("/api/wh/receipts")
@login_required
def api_wh_receipts():
    if g.is_employee:
        return _err("forbidden", 403)
    if _is_owner():
        return jsonify({"ok": True, "receipts": wh_hub.network_receipts(g.shop_id)})
    # филиал — свои входящие, без денег
    rows = [r for r in wh_hub.network_receipts(wh_hub.head_of(g.shop_id)) if r["to_id"] == g.shop_id]
    for r in rows:
        r["diff_value"] = None
        for ln in r["lines"]:
            ln.pop("buy", None)
    return jsonify({"ok": True, "receipts": rows})


@app.route("/api/wh/receipts/<int:rid>")
@login_required
def api_wh_receipt(rid):
    r = wh_hub.get_receipt(rid)
    if not r:
        return _err("not_found", 404)
    owner_view = _is_owner() and r["parent_shop_id"] == g.shop_id
    if not owner_view and r["to_shop_id"] != g.shop_id:
        return _err("not_found", 404)
    view = wh_hub.receipt_view(rid, owner_view)
    view["can_accept"] = r["to_shop_id"] == g.shop_id and r["status"] == "pending"
    return jsonify({"ok": True, "receipt": view})


@app.route("/api/wh/receipts/<int:rid>/accept", methods=["POST"])
@login_required
def api_wh_receipt_accept(rid):
    data = request.get_json(silent=True) or {}
    lines = data.get("lines") or []
    if not isinstance(lines, list):
        return _err("bad_request")
    res = wh_hub.accept_receipt(rid, g.shop_id, lines, data.get("who") or "", account=_account_label(),
                                emp_id=g.employee_id, note=data.get("note"))
    if not res.get("ok"):
        return jsonify(res), (404 if res.get("error") == "not_found" else 400)
    return jsonify(res)


# ----------------------------- Ревизия -----------------------------

def _rev_ctx():
    sid = _target_shop(request.values.get("shop") if request.method == "GET" else
                       (request.get_json(silent=True) or {}).get("shop"))
    if sid is None:
        return None, _err("forbidden", 403)
    shop = db.get_shop(sid) or {}
    if not _wh_on(shop):
        return None, _err("warehouse_off", 403)
    return sid, None


@app.route("/api/wh/revision")
@login_required
def api_wh_revision():
    sid, denied = _rev_ctx()
    if denied:
        return denied
    owner = _is_owner()
    hp = wh_hub._head_price_map(g.shop_id) if owner and sid != g.shop_id else None
    st = wh_hub.revision_state(sid, show_money=owner, head_prices=hp, show_system=not g.is_employee)
    st.update({"ok": True, "shop_id": sid, "can_apply": owner, "me": _actor()})
    return jsonify(st)


def _rev_body():
    data = request.get_json(silent=True) or {}
    try:
        rid = int(data.get("id") or 0)
    except (TypeError, ValueError):
        rid = 0
    return data, rid


@app.route("/api/wh/revision/start", methods=["POST"])
@login_required
def api_wh_revision_start():
    sid, denied = _rev_ctx()
    if denied:
        return denied
    return jsonify(wh_hub.revision_start(sid, _actor()))


@app.route("/api/wh/revision/count", methods=["POST"])
@login_required
def api_wh_revision_count():
    sid, denied = _rev_ctx()
    if denied:
        return denied
    data, rid = _rev_body()
    try:
        pid = int(data.get("product_id"))
    except (TypeError, ValueError):
        return _err("bad_request")
    res = wh_hub.revision_count(sid, rid, pid, data.get("qty"), _actor())
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/wh/revision/submit", methods=["POST"])
@login_required
def api_wh_revision_submit():
    sid, denied = _rev_ctx()
    if denied:
        return denied
    _, rid = _rev_body()
    res = wh_hub.revision_submit(sid, rid, _actor())
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/wh/revision/reopen", methods=["POST"])
@login_required
def api_wh_revision_reopen():
    if not _is_owner():
        return _err("forbidden", 403)
    sid, denied = _rev_ctx()
    if denied:
        return denied
    _, rid = _rev_body()
    res = wh_hub.revision_reopen(sid, rid)
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/wh/revision/cancel", methods=["POST"])
@login_required
def api_wh_revision_cancel():
    if not _is_owner():
        return _err("forbidden", 403)
    sid, denied = _rev_ctx()
    if denied:
        return denied
    _, rid = _rev_body()
    res = wh_hub.revision_cancel(sid, rid)
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/wh/revision/apply", methods=["POST"])
@login_required
def api_wh_revision_apply():
    """Исправить остатки по ревизии — только владелец (свой склад или филиала)."""
    if not _is_owner():
        return _err("forbidden", 403)
    sid, denied = _rev_ctx()
    if denied:
        return denied
    _, rid = _rev_body()
    hp = wh_hub._head_price_map(g.shop_id) if sid != g.shop_id else None
    res = wh_hub.revision_apply(sid, rid, _actor(), head_prices=hp)
    return jsonify(res), (200 if res.get("ok") else 400)


# ----------------------------- Списание -----------------------------

@app.route("/api/wh/writeoff", methods=["POST"])
@login_required
def api_wh_writeoff():
    """Списать товар (пролили, брак, просрочка, на свою машину). Стоимость по
    цене закупки уходит в расходы главной / самостоятельной точки."""
    if not _is_owner():
        return _err("forbidden", 403)
    data = request.get_json(silent=True) or {}
    sid = _target_shop(data.get("shop"))
    if sid is None:
        return _err("forbidden", 403)
    if not _wh_on(db.get_shop(sid)):
        return _err("warehouse_off", 403)
    try:
        pid = int(data.get("product_id"))
    except (TypeError, ValueError):
        return _err("bad_request")
    p = db.get_product(pid, sid)
    if not p:
        return _err("no_product", 404)
    T = g.T
    hp = wh_hub._head_price_map(g.shop_id) if sid != g.shop_id else None
    reason = str(data.get("reason") or "")
    unit = T.get("unit_l", "л") if p.get("unit") == "l" else T.get("unit_pc", "шт")
    try:
        qty_txt = ("%g" % float(data.get("qty") or 0)).replace(".", ",")
    except (TypeError, ValueError):
        qty_txt = ""
    name = f'{p["name"]} — {qty_txt} {unit} ({T.get("wo_r_" + reason, reason)})'
    if sid != g.shop_id:
        name += " · " + ((db.get_shop(sid) or {}).get("shop_name") or "")
    res = wh_hub.write_off(sid, pid, data.get("qty"), reason, data.get("note"), _actor(), head_prices=hp,
                           expense_shop_id=g.shop_id, expense_category=T.get("wo_exp_category", "Списание товара"),
                           expense_name=name)
    return jsonify(res), (200 if res.get("ok") else 400)


# ----------------------------- Журнал -----------------------------

@app.route("/api/wh/journal")
@login_required
def api_wh_journal():
    if g.is_employee:
        return _err("forbidden", 403)
    sid = _target_shop(request.args.get("shop"))
    if sid is None:
        return _err("forbidden", 403)
    try:
        days = int(request.args.get("days") or 14)
    except (TypeError, ValueError):
        days = 14
    owner = _is_owner()
    hp = wh_hub._head_price_map(g.shop_id) if owner and sid != g.shop_id else None
    return jsonify({"ok": True, "shop_id": sid,
                    "events": wh_hub.journal(sid, days, show_money=owner, head_prices=hp)})


# ---------------- Новый «Склад»: товары всех точек, заявки ----------------

@app.route("/api/wh/net")
@login_required
def api_wh_net():
    """Владельцу — вся сеть с деньгами, филиалу — только свой склад без денег."""
    if g.is_employee:
        return _err("forbidden", 403)
    if not _wh_on(_shop()):
        return _err("warehouse_off", 403)
    return jsonify(wh_net.own(g.shop_id) if g.is_branch else wh_net.network(g.shop_id))


@app.route("/api/wh/net/history")
@login_required
def api_wh_net_history():
    """История одного товара по точкам: items=точка:товар,точка:товар"""
    if g.is_employee:
        return _err("forbidden", 403)
    owner, events = _is_owner(), []
    hp = wh_hub._head_price_map(g.shop_id) if owner else None
    for pair in (request.args.get("items") or "").split(",")[:60]:
        sid, _, pid = pair.partition(":")
        sid = _target_shop(sid)
        if sid is None or not pid.isdigit():
            return _err("forbidden", 403)
        name = wh_hub._shop_name(db.get_shop(sid))
        for e in wh_hub.journal(sid, 90, show_money=owner, head_prices=hp if sid != g.shop_id else None,
                                product_id=int(pid)):
            events.append({**e, "shop": name})
    events.sort(key=lambda e: e["ts"] or "", reverse=True)
    return jsonify({"ok": True, "events": events[:100]})


@app.route("/api/wh/net/send", methods=["POST"])
@login_required
def api_wh_net_send():
    """Отправить товар: один или сразу несколько рейсов; по заявке — закрывает её."""
    if not _is_owner():
        return _err("forbidden", 403)
    if not _wh_on(_shop()):
        return _err("warehouse_off", 403)
    data = request.get_json(silent=True) or {}
    rid = data.get("request_id")
    if rid is not None and (isinstance(rid, bool) or not isinstance(rid, int)):
        return _err("bad_request")
    res = db.multi_transfer(g.shop_id, data.get("moves"), rid)
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/wh/requests", methods=["POST"])
@login_required
def api_wh_request_save():
    if g.is_employee or not g.is_branch:
        return _err("forbidden", 403)
    if not _wh_on(_shop()):
        return _err("warehouse_off", 403)
    data = request.get_json(silent=True) or {}
    res = wh_net.save_request(g.shop_id, data.get("lines"), data.get("note"), _actor())
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/wh/requests/<int:rid>/close", methods=["POST"])
@login_required
def api_wh_request_close(rid):
    """Филиал отменяет свою заявку, владелец — отклоняет."""
    if g.is_employee:
        return _err("forbidden", 403)
    if g.is_branch:
        res = wh_net.close_request(rid, "cancelled", _actor(), shop_id=g.shop_id)
    else:
        res = wh_net.close_request(rid, "declined", _actor(), head_id=g.shop_id)
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/wh/net/order", methods=["POST"])
@login_required
def api_wh_net_order():
    if not _is_owner():
        return _err("forbidden", 403)
    if not _wh_on(_shop()):
        return _err("warehouse_off", 403)
    res = wh_net.draft_orders(g.shop_id, (request.get_json(silent=True) or {}).get("lines"))
    return jsonify(res), (200 if res.get("ok") else 400)
