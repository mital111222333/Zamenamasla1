"""
Раздел «Возврат клиентов» («OilBook вам вернул») — маршруты панели.
Подсчёт — в winback.py. Видит владелец точки (главной, самостоятельной или
филиала) — сотрудник денег не видит. Окупаемость подписки — только тому, кто
платит (главная / самостоятельная точка). Настройки авто-возврата меняет
только главная (самостоятельная) точка, филиалы живут по её настройкам.
"""
from datetime import date

from flask import g, jsonify, request

import database as db
import features
import winback
from webapp import _send_telegram_message, app, login_required


def _shop_ok():
    shop = db.get_shop(g.shop_id)
    if not shop or g.is_employee or not features.enabled(winback.FEATURE, shop):
        return None
    return shop


def _ym(raw) -> str:
    raw = str(raw or "")
    cur = date.today().strftime("%Y-%m")
    if len(raw) == 7 and raw[4] == "-" and raw[:4].isdigit() and raw[5:].isdigit() and "2020-01" <= raw <= cur \
            and 1 <= int(raw[5:]) <= 12:
        return raw
    return cur


@app.route("/api/returned")
@login_required
def api_returned():
    shop = _shop_ok()
    if not shop:
        return jsonify({"ok": False, "error": "forbidden"}), 403
    ym = _ym(request.args.get("m"))
    ids = winback.network_ids(shop)
    d1, d2, _ = winback.month_bounds(ym)
    rep = winback.report(ids, d1, d2)
    pm = winback.prev_month(ym)
    p1, p2, _ = winback.month_bounds(pm)
    prev = winback.report(ids, p1, p2, with_rows=False)["total"]
    payer = not g.is_branch
    price = winback.monthly_price(shop) if payer else None
    lost = winback.lost_list(ids)
    st = winback.settings(shop)
    return jsonify({
        "ok": True, "month": ym, "prev_month": pm, "cur_month": date.today().strftime("%Y-%m"),
        "report": rep, "prev_total": prev,
        "series": winback.series(ids),
        "price": price, "lifetime": payer and price is None,
        "ratio": winback.ratio(rep["total"], price),
        "network": len(ids) > 1,
        "lost": lost[:100], "lost_n": len(lost), "lost_tg": sum(1 for x in lost if x["telegram"]),
        "settings": st, "can_edit": payer, "discounts": list(winback.DISCOUNTS),
        "steps": [{"step": s, "day": lo} for s, lo, _ in winback.STEPS],
        "tg": bool(shop.get("notify_telegram_id")) if payer else False,
        "samples": {str(s): winback.client_text({
            "lang": shop.get("language"), "shop_name": shop.get("shop_name") or "OilBook", "owner": "Jasur",
            "plate": "01 A 777 AA", "car": "Chevrolet Cobalt", "days": lo, "step": s,
            "discount": st["discount"] if s == 2 else 0}) for s, lo, _ in winback.STEPS},
    })


@app.route("/api/returned/settings", methods=["POST"])
@login_required
def api_returned_settings():
    shop = _shop_ok()
    if not shop or g.is_branch:
        return jsonify({"ok": False, "error": "forbidden"}), 403
    body = request.get_json(silent=True) or {}
    on = body.get("on")
    disc = body.get("discount")
    if disc is not None:
        try:
            disc = int(disc)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "bad"}), 400
        if disc not in winback.DISCOUNTS:
            return jsonify({"ok": False, "error": "bad"}), 400
    winback.set_settings(shop["id"], on=None if on is None else bool(on), discount=disc)
    return jsonify({"ok": True, "settings": winback.settings(db.get_shop(shop["id"]))})


@app.route("/api/returned/send", methods=["POST"])
@login_required
def api_returned_send():
    """Кнопка «Отправить отчёт в Telegram» — владельцу, за выбранный месяц."""
    shop = _shop_ok()
    if not shop or g.is_branch:
        return jsonify({"ok": False, "error": "forbidden"}), 403
    if not shop.get("notify_telegram_id"):
        return jsonify({"ok": False, "error": "no_tg"}), 400
    ym = _ym((request.get_json(silent=True) or {}).get("m"))
    ok = _send_telegram_message(shop["notify_telegram_id"], winback.owner_report_text(shop, ym))
    return jsonify({"ok": bool(ok)})


def home_widget(shop: dict, branch: bool) -> dict:
    """Данные виджета «OilBook вернул» для «Главной» (текущий месяц)."""
    ids = winback.network_ids(shop)
    ym = date.today().strftime("%Y-%m")
    d1, d2, _ = winback.month_bounds(ym)
    rep = winback.report(ids, d1, d2, with_rows=False)
    price = None if branch else winback.monthly_price(shop)
    return {"total": rep["total"], "cars": rep["funnel"]["arrived"],
            "ratio": winback.ratio(rep["total"], price), "lost": len(winback.lost_list(ids)), "month": ym}
