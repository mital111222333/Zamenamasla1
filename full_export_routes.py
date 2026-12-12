"""
Раздел «Экспорт» → «Полный архив»: скачать всё одной кнопкой, настроить
авто-отправку в Telegram и отправить архив сейчас. Сборка — в full_export.py.

Права: сотрудник — нет доступа совсем; филиал — скачивает только свой
архив без закупок/прибыли/поставщиков, авто-отправки у него нет (архив сети
получает главный); главный и самостоятельная точка — всё.
Скачать свои данные можно всегда — даже если подписка закончилась.
"""
import time
import urllib.parse

from flask import Response, g, jsonify, request

import database as db
import full_export as fx
from webapp import _tg_api, app, employee_blocked, login_required, readonly_ok, sub_exempt

_SEND_GAP_SEC = 60          # «Отправить сейчас» — не чаще раза в минуту на точку
_last_send = {}


def _attachment_headers(filename: str) -> dict:
    # имя точки часто на кириллице — как в /api/export_excel (RFC 5987)
    return {"Content-Disposition": "attachment; filename=\"oilbook_archive.zip\"; "
                                   f"filename*=UTF-8''{urllib.parse.quote(filename)}"}


@app.route("/api/full_export")
@login_required
@sub_exempt
@employee_blocked
def api_full_export():
    shop = db.get_shop(g.shop_id)
    arch = fx.build_archive(shop, lang=g.lang, hide_costs=bool(g.is_branch))
    return Response(arch["bytes"], mimetype="application/zip", headers=_attachment_headers(arch["filename"]))


@app.route("/api/full_export/settings", methods=["GET", "POST"])
@login_required
@readonly_ok
@employee_blocked
def api_full_export_settings():
    shop = db.get_shop(g.shop_id)
    if request.method == "POST":
        if g.is_branch:
            return jsonify({"ok": False, "error": "forbidden"}), 403
        freq = str((request.get_json(silent=True) or {}).get("freq") or "")
        if not fx.set_freq(g.shop_id, freq):
            return jsonify({"ok": False, "error": "freq"}), 400
        shop = db.get_shop(g.shop_id)
    network = (not g.is_branch) and bool(db.get_branches(g.shop_id))
    return jsonify({"ok": True, "freq": fx.freq_of(shop), "branch": bool(g.is_branch), "network": network,
                    "tg": bool(str(shop.get("notify_telegram_id") or "").strip()),
                    "last": shop.get("backup_sent_at") or None})


@app.route("/api/full_export/send", methods=["POST"])
@login_required
@readonly_ok
@employee_blocked
def api_full_export_send():
    if g.is_branch:
        return jsonify({"ok": False, "error": "forbidden"}), 403
    shop = db.get_shop(g.shop_id)
    chat = str(shop.get("notify_telegram_id") or "").strip()
    if not chat:
        return jsonify({"ok": False, "error": "no_tg"}), 400
    now = time.time()
    if now - _last_send.get(g.shop_id, 0) < _SEND_GAP_SEC:
        return jsonify({"ok": False, "error": "wait"}), 429
    _last_send[g.shop_id] = now
    lang = g.lang if g.lang in fx.TEXT else "ru"
    arch = fx.build_archive(shop, lang=lang, hide_costs=False)
    sent = _tg_api("sendDocument", {"chat_id": chat, "caption": fx.caption(shop, arch, "daily", lang)},
                   {"document": (arch["filename"], arch["bytes"], "application/zip")})
    if not sent:
        _last_send.pop(g.shop_id, None)
        return jsonify({"ok": False, "error": "tg_fail"}), 502
    fx.mark_sent(g.shop_id, arch["hash"])
    return jsonify({"ok": True, "size": fx.size_label(arch["size"], lang)})
