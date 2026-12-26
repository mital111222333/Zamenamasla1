"""
Вход в живой демо-аккаунт без регистрации: /demo (кнопка на /welcome).

Демо общее для всех посетителей, поэтому в демо-сессии можно пробовать
работу точки (замены, продажи, очередь, долги, расходы, закрытие дня),
но закрыто всё, что меняет доступы, деньги платформы или пишет людям:
пароли, сотрудники, подписка, рассылки и SMS, Telegram, удаление.
Ночью сеть собирается заново — всё, что внесли посетители, исчезает.
"""
import re
import threading

from flask import redirect, request, session

import database as db
import demo_live
import security
from webapp import _client_ip, _pw_fingerprint, app

TELEGRAM_CONTACT = "Saidbonur405"

# что посетителю демо можно менять (метод, путь)
_ALLOWED = [
    ("POST", r"/api/add"),
    ("POST", r"/api/walkin"),
    ("PUT", r"/api/oil_change/\d+"),
    ("POST", r"/api/queue"), ("POST", r"/api/queue/\d+"), ("DELETE", r"/api/queue/\d+"),
    ("POST", r"/api/home/layout"),
    ("POST", r"/api/day_close"),
    ("POST", r"/api/used_oil/sale"), ("POST", r"/api/used_oil/check"),
    ("POST", r"/api/course/progress"),
    ("POST", r"/api/debts/\d+/pay"),
    ("POST", r"/api/expenses"),
    ("POST", r"/api/set_language"),
    ("POST", r"/api/stats/plan"),
    ("POST", r"/api/cash/staff/\d+/accept"),
    ("POST", r"/api/products/\d+/restock"),
    ("POST", r"/api/prices"), ("POST", r"/api/prices/(resolve|undo)"), ("POST", r"/api/prices/branch/\d+"),
    # новый «Склад»: всё остаётся внутри демо-сети и ночью собирается заново
    ("POST", r"/api/wh/net/send"), ("POST", r"/api/wh/net/order"), ("POST", r"/api/store/move"),
    ("POST", r"/api/branches/\d+/products/\d+/restock"), ("POST", r"/api/wh/writeoff"),
]
_ALLOWED_RE = [(m, re.compile("^" + p + "$")) for m, p in _ALLOWED]
_BLOCKED_PAGES = ("/subscription", "/referral")


def demo_blocked(method: str, path: str) -> bool:
    if method in ("GET", "HEAD", "OPTIONS"):
        return any(path == p or path.startswith(p + "/") for p in _BLOCKED_PAGES)
    return not any(m == method and rx.match(path) for m, rx in _ALLOWED_RE)


_building = threading.Lock()


def _build_async():
    if not _building.acquire(blocking=False):
        return
    def run():
        try:
            demo_live.build()
        except Exception as e:
            app.logger.error(f"демо не собрано: {e}")
        finally:
            _building.release()
    threading.Thread(target=run, daemon=True).start()


_WAIT_PAGE = """<!doctype html><html lang="{lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="15">
<title>OilBook</title><style>body{{font-family:-apple-system,system-ui,sans-serif;display:flex;min-height:100vh;
align-items:center;justify-content:center;margin:0;background:#EEF2F9;color:#0F172A;text-align:center;padding:24px}}
.b{{background:#fff;border-radius:24px;padding:28px 24px;max-width:360px;box-shadow:0 10px 30px rgba(15,23,42,.1)}}
.s{{width:40px;height:40px;border:4px solid #DBEAFE;border-top-color:#1D4ED8;border-radius:50%;margin:0 auto 16px;
animation:r 1s linear infinite}}@keyframes r{{to{{transform:rotate(360deg)}}}}</style></head>
<body><div class="b"><div class="s"></div><h2 style="margin:0 0 8px">{t}</h2><p style="color:#64748B;margin:0">{s}</p></div></body></html>"""


_OWN_SESSION = ("shop_id", "role", "username", "shop_name", "is_employee", "pwf", "login_at")


@app.route("/demo/exit")
def demo_exit():
    """Выход из демо: в свой аккаунт, если человек был в него вошедшим."""
    back = session.get("back") if session.get("demo") else None
    if not session.get("demo"):
        return redirect("/")
    session.clear()
    if not back:
        return redirect("/login")
    session.update(back)
    session.permanent = True
    return redirect("/admin" if back.get("role") == "admin" else "/")


@app.route("/demo")
def demo_enter():
    lang = request.args.get("lang") if request.args.get("lang") in ("ru", "uz") else (session.get("lang") or "uz")
    # настоящий адрес, а не первый из X-Forwarded-For: его посетитель может вписать сам
    if security.rate_hit("demo", _client_ip(), 40, 600):
        return "Too many requests", 429
    sid, _ = demo_live.current()
    if not sid:
        _build_async()
        t, s = (("Demo tayyorlanmoqda", "Bir daqiqa kuting — sahifa oʻzi yangilanadi.") if lang == "uz"
                else ("Готовим демо", "Минуту — страница обновится сама."))
        return _WAIT_PAGE.format(lang=lang, t=t, s=s)
    try:
        demo_live.top_up_today(sid)  # «сегодня» всегда живое, даже если сервер спал
    except Exception as e:
        app.logger.warning(f"демо: не дополнено сегодня: {e}")
    shop = db.get_shop(sid)
    # показывает демо со своего телефона — после показа вернётся в свой аккаунт
    # без пароля (cookie подписана, подделать её нельзя)
    back = session.get("back") if session.get("demo") else (
        {k: session[k] for k in _OWN_SESSION if k in session} if session.get("shop_id") else None)
    session.clear()
    if back:
        session["back"] = back
        session.permanent = True
    session["shop_id"] = shop["id"]
    session["role"] = shop["role"]
    session["username"] = shop["username"]
    session["shop_name"] = shop.get("shop_name") or shop["username"]
    session["is_employee"] = False
    session["pwf"] = _pw_fingerprint(shop.get("password_hash"))
    session["demo"] = True
    session["lang"] = lang
    return redirect("/?tab=home")
