"""
Веб-панель системы учёта замены масла — мультитенантная версия.

- /login — вход по логину/паролю (для точки замены масла ИЛИ платформенного
  администратора). Никакого доступа без входа.
- Точка (role='shop') видит и редактирует ТОЛЬКО свои данные — во всех
  запросах ниже используется g.shop_id из сессии, и все обращения к БД идут
  с этим shop_id. Это и есть изоляция данных между точками.
- Админ (role='admin') управляет списком точек на /admin — создаёт новые,
  включает/выключает — но не видит клиентских данных ни одной из них.
"""

import os
import re
import time
import json
import secrets
import logging
import urllib.parse
import threading
import requests
from datetime import datetime
from functools import wraps
from flask import Flask, request, jsonify, render_template_string, Response, session, redirect, url_for, g, send_file, make_response

import database as db
import backup_store
import i18n
import help_content
import glass_theme
import apple_theme
import theme_a3d
import errors_uz
import prices
import supplier_ledger
import features
import carhist  # пункт 3: честный пробег и «Продаю машину»
import winback  # «Возврат клиентов»: обещанная ботом скидка
import hashlib
import security

logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config.setdefault("RATELIMIT_ENABLED", True)

# Платформенная админка — самый ценный вход: её сессия живёт не дольше
# 12 часов (у точек — как раньше, до 31 дня, чтобы мастерам не вводить
# пароль каждый день).
ADMIN_SESSION_MAX_SEC = 12 * 60 * 60


@app.before_request
def _force_https():
    """Если сайт настроен на https (PUBLIC_URL), обычные страницы, открытые по
    http, перенаправляем на https — иначе пароль ушёл бы открытым текстом.
    POST и адреса камер не трогаем: камера может уметь только http, а
    перенаправление POST браузеры выполняют небезопасно."""
    if not os.environ.get("PUBLIC_URL", "").startswith("https://") or request.is_secure:
        return None
    host = (request.host or "").split(":")[0]
    if host in ("localhost", "127.0.0.1", "::1") or request.method not in ("GET", "HEAD"):
        return None
    if request.path.startswith(("/api/anpr/", "/api/display_state/", "/api/hamyon/")):
        return None
    return redirect("https://" + request.host + request.full_path.rstrip("?"), code=301)


@app.before_request
def _rate_limit():
    """Ограничение частоты запросов с одного адреса: защищает от подбора
    паролей/токенов и от «заваливания» сервера (один процесс обслуживает и
    сайт, и бота)."""
    if not app.config.get("RATELIMIT_ENABLED", True):
        return None
    ip = _client_ip()
    path = request.path or "/"
    rule = security.rate_rule_for(path)
    over = None
    if rule and security.rate_hit(rule[0], ip, rule[1], rule[2]):
        over = rule[0]
    elif security.rate_hit("global", ip, *security.GLOBAL_RATE):
        over = "global"
    if not over:
        return None
    # в журнал — один раз за окно, а не каждый лишний запрос
    if not security.rate_hit("rl_log", (ip, over), 1, 300):
        security.log_event("rate_limited", security.HIGH if over in ("login", "forgot", "anpr", "hamyon", "jumavoy") else
                           security.MEDIUM, ip=ip, path=path, bucket=over)
    resp = jsonify({"ok": False, "error": "слишком много запросов — подождите минуту"})
    resp.status_code = 429
    resp.headers["Retry-After"] = "60"
    return resp


_GZIP_TYPES = ("text/html", "application/json", "text/css", "application/javascript",
               "text/javascript", "text/plain", "application/manifest+json", "image/svg+xml")


@app.after_request
def _no_stale_cache(resp):
    """Данные не кешируем в браузере: иначе при возврате в приложение/кнопке
    «назад» телефон показывает старые цифры. Статика (иконки, шрифты)
    кешируется как обычно.

    Слабый интернет:
    - страница приложения (~600 КБ) получает «отпечаток» (ETag): телефон
      хранит её у себя, но каждый раз сверяется с сервером — если ничего не
      поменялось, сервер отвечает коротким «не изменилось» (304) вместо
      повторной загрузки всей страницы;
    - текст (страницы, данные) отдаётся сжатым (gzip) — в 4–5 раз меньше."""
    path = request.path or ""
    is_html = resp.mimetype == "text/html"
    if is_html and path == "/" and request.method == "GET" and resp.status_code == 200 and not resp.direct_passthrough:
        resp.headers["Cache-Control"] = "private, no-cache"
        try:
            resp.add_etag()
            resp.make_conditional(request)
        except Exception:
            resp.headers["Cache-Control"] = "no-store, max-age=0"
    elif path.startswith("/api/") or is_html:
        resp.headers["Cache-Control"] = "no-store, max-age=0"
    elif path in ("/static/manifest.json", "/sw.js"):
        # по manifest телефон рисует заставку при запуске — всегда свежий
        resp.headers["Cache-Control"] = "no-cache"
    try:
        _gzip_response(resp)
    except Exception as e:  # сжатие — только ускорение, ответ уйдёт и без него
        logger.warning(f"gzip: {e}")
    return resp


def _gzip_response(resp):
    if resp.direct_passthrough or resp.is_streamed or resp.status_code in (204, 206, 304) or resp.status_code < 200:
        return
    if resp.mimetype not in _GZIP_TYPES or "Content-Encoding" in resp.headers:
        return
    if "gzip" not in (request.headers.get("Accept-Encoding") or "").lower():
        return
    data = resp.get_data()
    if len(data) < 1024:
        return
    import gzip
    comp = gzip.compress(data, compresslevel=6)
    if len(comp) >= len(data):
        return
    resp.set_data(comp)
    resp.headers["Content-Encoding"] = "gzip"
    resp.headers["Content-Length"] = str(len(comp))
    resp.vary.add("Accept-Encoding")
    etag = resp.headers.get("ETag")
    if etag and not etag.startswith("W/"):
        resp.headers["ETag"] = "W/" + etag  # сжатый вариант — «слабый» отпечаток


@app.after_request
def _security_headers(resp):
    """Базовые заголовки безопасности. Встраивать сайт во фрейм можно только
    ему самому и Telegram (панель открывается как Telegram Mini App, а в
    веб-версии Telegram это фрейм) — чужой сайт не сможет «накрыть» кнопки
    панели своими (clickjacking). Скрипты CSP не ограничиваем: в страницах
    много встроенного JS."""
    resp.headers.setdefault("Content-Security-Policy",
                            "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    # ссылки паспорта и табло содержат токен — не отдаём полный адрес чужим сайтам
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    # камера нужна сканеру номеров, место — карте; микрофон и прочее — никому
    resp.headers.setdefault("Permissions-Policy",
                            "camera=(self), geolocation=(self), microphone=(), payment=(), usb=(), interest-cohort=()")
    resp.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    if request.is_secure:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return resp


# Камера ANPR шлёт номера со своего устройства, а не из браузера — её не проверяем
# (там защита — секретный токен в адресе).
_CSRF_EXEMPT_PREFIXES = ("/api/anpr/", "/api/hamyon/", "/api/jumavoy/")  # jumavoy: сервер JUMAVOY, вход по токену


# Общий предел MAX_CONTENT_LENGTH (300 МБ) нужен только восстановлению базы.
# Остальным адресам хватает 20 МБ (чек, Excel, фото) — иначе любой вошедший
# (а регистрация открыта) мог бы слать огромные запросы и забивать память
# единственного процесса, где работают и сайт, и бот.
UPLOAD_LIMIT_BYTES = 20 * 1024 * 1024
_BIG_UPLOAD_PATHS = ("/api/admin/restore_backup",)


@app.before_request
def _limit_request_size():
    n = request.content_length
    if n and n > UPLOAD_LIMIT_BYTES and request.path not in _BIG_UPLOAD_PATHS:
        return jsonify({"ok": False, "error": "файл слишком большой"}), 413
    return None


@app.before_request
def _csrf_origin_check():
    """Защита от CSRF: изменяющий запрос (POST/PUT/DELETE) принимаем, только
    если браузер прислал его с нашего же сайта. Иначе чужая страница могла
    бы от имени вошедшего владельца что-то удалить или изменить. Сравниваем
    только домен (без http/https — за прокси схема может отличаться)."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    if request.path.startswith(_CSRF_EXEMPT_PREFIXES):
        return None
    source = request.headers.get("Origin") or request.headers.get("Referer")
    if not source:
        return None  # не браузер (или очень старый) — у таких нет чужих cookie
    source_host = urllib.parse.urlparse(source).netloc.lower()
    allowed = {(request.host or "").lower()}
    public_host = urllib.parse.urlparse(os.environ.get("PUBLIC_URL", "")).netloc.lower()
    if public_host:
        allowed.add(public_host)
    if source_host and source_host in allowed:
        return None
    logger.warning(f"CSRF: отклонён {request.method} {request.path} с источника {source_host or source!r}")
    security.log_event("csrf_blocked", security.MEDIUM, ip=_client_ip(), username=session.get("username"),
                       path=request.path, source=(source_host or str(source))[:120])
    return jsonify({"ok": False, "error": "запрос с чужого сайта отклонён"}), 403

# ---------- Защита от дублей при плохом интернете ----------
# Приложение отправляет каждое изменение (замена, оплата, склад…) с ключом
# X-Request-Id. Если связь оборвалась уже ПОСЛЕ того, как сервер всё
# сохранил, человек нажимает ещё раз — запрос приходит с тем же ключом, и
# сервер возвращает прежний ответ, а не создаёт вторую запись/списание.
_IDEM_LOCK = threading.Lock()
_IDEM = {}
_IDEM_TTL = 15 * 60
_IDEM_LAST_CLEAN = [0.0]


def _idem_key():
    rid = request.headers.get("X-Request-Id") or ""
    if not rid or len(rid) > 100 or request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    if not request.path.startswith("/api/"):
        return None
    return (session.get("role"), session.get("shop_id"), session.get("username"),
            request.method, request.path, rid)


@app.before_request
def _idem_before():
    key = _idem_key()
    if key is None:
        return None
    now = time.time()
    with _IDEM_LOCK:
        if now - _IDEM_LAST_CLEAN[0] > 60:
            _IDEM_LAST_CLEAN[0] = now
            for k in [k for k, v in _IDEM.items() if now - v["ts"] > _IDEM_TTL and v["ev"].is_set()]:
                _IDEM.pop(k, None)
        ent = _IDEM.get(key)
        if ent is None:
            _IDEM[key] = {"ev": threading.Event(), "resp": None, "ts": now}
            g._idem_key = key
            return None
    # тот же запрос уже был — ждём, пока первый закончится, и отдаём его ответ
    ent["ev"].wait(90)
    if ent["resp"] is None:
        return jsonify({"ok": False, "error": "запрос ещё выполняется — подождите и обновите страницу"}), 409
    body, status, mimetype = ent["resp"]
    resp = Response(body, status=status, mimetype=mimetype)
    resp.headers["X-Idempotent-Replay"] = "1"
    return resp


_USD_COST_KEYS = ("purchase_usd_cents", "purchase_currency")


def _strip_usd_cost(obj):
    if isinstance(obj, dict):
        for k in _USD_COST_KEYS:
            obj.pop(k, None)
        for v in obj.values():
            _strip_usd_cost(v)
    elif isinstance(obj, list):
        for v in obj:
            _strip_usd_cost(v)
    return obj


@app.after_request
def _remember_lang(resp):
    """Язык точки запоминаем на устройстве: после выхода или окончания входа
    страница «Вход» открывается на нём, а не всегда по-русски."""
    lang = getattr(g, "lang", None)
    if lang and not getattr(g, "demo", False) and not request.path.startswith("/api/") \
            and request.cookies.get("ob_lang") != lang:
        resp.set_cookie("ob_lang", lang, max_age=365 * 86400, httponly=True, samesite="Lax", secure=_COOKIE_SECURE)
    return resp


@app.after_request
def _translate_error(resp):
    """Точке с узбекским интерфейсом ошибки сервера — тоже на узбекском."""
    if resp.status_code < 400 or resp.mimetype != "application/json" or resp.direct_passthrough:
        return resp
    if (getattr(g, "lang", None) or session.get("lang") or request.args.get("lang")) != "uz":
        return resp
    try:
        data = json.loads(resp.get_data())
    except ValueError:
        return resp
    text = errors_uz.ERR_UZ.get(data.get("error")) if isinstance(data, dict) else None
    if text:
        data["error"] = text
        resp.set_data(json.dumps(data, ensure_ascii=False))
    return resp


@app.errorhandler(OverflowError)
def _number_too_big(e):
    """Слишком большое число в запросе — это ошибка ввода, а не поломка сервера."""
    return jsonify({"ok": False, "error": "неверные данные"}), 400


@app.after_request
def _hide_usd_cost(resp):
    """Филиал и сотрудник не видят закупку — значит и закупку в $ тоже: из
    любого JSON-ответа для них убираем долларовую цену закупки товара."""
    if not (getattr(g, "is_branch", False) or getattr(g, "is_employee", False)):
        return resp
    if resp.mimetype != "application/json" or resp.direct_passthrough:
        return resp
    body = resp.get_data()
    if b"purchase_usd_cents" not in body and b"purchase_currency" not in body:
        return resp
    try:
        data = _strip_usd_cost(json.loads(body))
    except ValueError:
        return resp
    resp.set_data(json.dumps(data, ensure_ascii=False))
    return resp


@app.after_request
def _idem_after(resp):
    key = getattr(g, "_idem_key", None)
    if key is None:
        return resp
    g._idem_key = None
    with _IDEM_LOCK:
        ent = _IDEM.get(key)
    if ent is None:
        return resp
    # «войдите заново», «подписка закончилась», «занято» — не ответ на саму запись:
    # после входа или оплаты повтор с тем же ключом должен выполниться по-настоящему
    if resp.status_code < 500 and resp.status_code not in (401, 402, 403, 409, 429) \
            and resp.mimetype == "application/json" and not resp.direct_passthrough:
        resp = _hide_usd_cost(resp)   # запоминаем уже без закупки в $ — ровно то, что ушло человеку
        ent["resp"] = (resp.get_data(), resp.status_code, resp.mimetype)
        ent["ts"] = time.time()
    else:
        with _IDEM_LOCK:
            _IDEM.pop(key, None)  # ошибка сервера/файл — повтор выполнится заново
    ent["ev"].set()
    return resp


@app.teardown_request
def _idem_teardown(exc):
    key = getattr(g, "_idem_key", None)
    if key is None:
        return
    with _IDEM_LOCK:
        ent = _IDEM.pop(key, None)
    if ent is not None:
        ent["ev"].set()


if not os.environ.get("SECRET_KEY") or len(os.environ.get("SECRET_KEY", "")) < 32:
    # без постоянного ключа: все сессии сбрасываются при каждом перезапуске,
    # а пароль Eskiz в базе шифруется общеизвестным ключом (см. database.py)
    logger.critical("SECRET_KEY не задан или короче 32 символов — задайте длинный случайный "
                    "SECRET_KEY в переменных окружения хостинга")
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024  # самый большой законный файл — резервная копия базы
# SameSite=None (только на https): иначе в веб-версии Telegram, где панель
# открыта во фрейме, браузер не отправит cookie входа и войти будет нельзя.
# От подделки запросов чужими сайтами защищает проверка Origin (_csrf_origin_check).
_COOKIE_SECURE = os.environ.get("PUBLIC_URL", "").startswith("https://")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="None" if _COOKIE_SECURE else "Lax",
                  SESSION_COOKIE_SECURE=_COOKIE_SECURE)

PUBLIC_URL = os.environ.get("PUBLIC_URL", "")
BOT_USERNAME = os.environ.get("BOT_USERNAME", "")
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
class _PageCache(app.jinja_environment):
    """Страница панели — это шаблон на 1,1 МБ. Flask разбирал его заново при
    каждом открытии (больше половины всего времени ответа) — разбираем один
    раз и держим готовым."""
    _ready: dict = {}

    def from_string(self, source, globals=None, template_class=None):
        if globals is not None or template_class is not None or not isinstance(source, str):
            return super().from_string(source, globals, template_class)
        tpl = self._ready.get(source)
        if tpl is None:
            tpl = super().from_string(source)
            if len(self._ready) >= 40:
                self._ready.clear()
            self._ready[source] = tpl
        return tpl


app.jinja_environment = _PageCache
app.jinja_env.globals["tg_bot_username"] = BOT_USERNAME.lstrip("@")
ADMIN_TELEGRAM_ID = os.environ.get("ADMIN_TELEGRAM_ID", "")


def _send_telegram_document(chat_id, file_path, filename, caption=""):
    """Отправка файла (например, резервной копии базы) напрямую через HTTP
    API Telegram, без участия асинхронного бот-процесса. Возвращает
    (успех, сообщение) — сообщение объясняет причину, если не получилось,
    чтобы её можно было сразу показать в интерфейсе, а не только в логах
    сервера, которые обычному пользователю недоступны."""
    if not BOT_TOKEN:
        return False, "BOT_TOKEN не задан на сервере"
    if not chat_id:
        return False, "ADMIN_TELEGRAM_ID не задан на сервере — некому отправлять"
    try:
        with open(file_path, "rb") as f:
            resp = requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument",
                data={"chat_id": chat_id, "caption": caption},
                files={"document": (filename, f)},
                timeout=300,  # часть копии до 45 МБ на медленном канале
            )
        if resp.ok:
            return True, None
        return False, f"Telegram отклонил файл: HTTP {resp.status_code} — {resp.text[:300]}"
    except Exception as e:
        return False, f"Не удалось отправить файл: {e}"


def _create_and_send_backup(chat_id, caption_note=""):
    """Строит резервную копию базы (через безопасный backup API SQLite —
    не ломается, даже если в этот момент кто-то пишет в базу) и
    отправляет её файлом в Telegram. Общая логика для ночной автоматической
    отправки и для кнопки 'отправить сейчас' в админке — чтобы не
    дублировать её в двух местах."""
    import sqlite3
    today_str = datetime.now().strftime("%Y-%m-%d")
    backup_path, gz_path = db.make_compressed_backup(f"manual_{today_str}")
    parts, extra = [], []
    try:
        size_mb = os.path.getsize(gz_path) / 1024 / 1024
        # шифруем паролем (если задан) — в копии телефоны клиентов всех точек
        path, name, enc = backup_store.prepare(gz_path, f"oilbot_backup_{today_str}.db.gz")
        if path != gz_path:
            extra.append(path)
        lock = "🔒 зашифрована" if enc else "⚠️ без шифрования — задайте BACKUP_PASSWORD"
        # больше лимита Telegram — шлём частями (иначе копия не дошла бы вовсе)
        parts = db.split_backup(path)
        for i, part in enumerate(parts, 1):
            caption = (f"📦 Резервная копия базы данных за {today_str} ({size_mb:.1f} МБ, сжатая, "
                       f"{lock}){caption_note}")
            if len(parts) > 1:
                caption += f"\nЧасть {i} из {len(parts)} — для восстановления выберите все части сразу"
            ok, err = _send_telegram_document(
                chat_id, part, name if len(parts) == 1 else f"{name}.part{i:02d}", caption=caption)
            if not ok:
                return False, err, size_mb
        # вторая копия — в Google Диск (если настроен); старше 30 дней удаляются там сами
        gd_ok, gd_err = backup_store.to_gdrive(path, name)
        if gd_ok is False:
            _send_telegram_message(chat_id, f"⚠️ Копия НЕ загружена в Google Диск: {gd_err}")
        return True, None, size_mb
    finally:
        for pth in {backup_path, gz_path, *parts, *extra}:
            if os.path.exists(pth):
                os.remove(pth)


def _validate_sqlite_backup(file_path):
    """Проверяет, что загруженный файл — действительно база данных этой
    платформы (SQLite с нужными таблицами), а не случайный или чужой файл,
    прежде чем позволить им заменить текущую живую базу."""
    import sqlite3
    required_tables = {"shops", "clients", "cars", "oil_changes"}
    try:
        conn = sqlite3.connect(file_path)
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        conn.close()
    except Exception as e:
        return False, f"Это не похоже на файл базы данных: {e}"
    missing = required_tables - tables
    if missing:
        return False, f"В файле нет нужных таблиц ({', '.join(sorted(missing))}) — это не резервная копия этой платформы"
    return True, None


RESTORE_MAX_BYTES = 1024 * 1024 * 1024  # 1 ГБ распакованной базы


def _restore_from_backup(uploaded_bytes, notify_chat_id=None):
    """Заменяет текущую базу данных на загруженную резервную копию —
    атомарно (через os.replace, чтобы не оставить базу в 'наполовину
    заменённой' при сбое посередине). Временный файл кладём В ТУ ЖЕ папку,
    что и текущая база (а не просто /tmp) — иначе на Railway, где база
    лежит на отдельном постоянном диске (Volume), atomic-замена между
    разными дисками может не сработать. Перед заменой отправляет ТЕКУЩУЮ
    базу владельцу как safety-копию — чтобы даже ошибочное восстановление
    можно было откатить."""
    same_dir_tmp = os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), ".restore_upload.db")
    if backup_store.is_encrypted(uploaded_bytes):
        # зашифрованная копия (.enc) — сначала расшифровываем паролем с сервера
        try:
            uploaded_bytes = backup_store.decrypt_bytes(uploaded_bytes, backup_store.backup_password())
        except ValueError as e:
            return False, f"Не удалось расшифровать копию: {e}"
    if uploaded_bytes[:2] == b"\x1f\x8b":
        # сжатая копия (.db.gz) — распаковываем, но не больше RESTORE_MAX_BYTES:
        # маленький «gz-бомба» файл иначе раздулся бы в памяти до гигабайт
        import zlib
        try:
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            uploaded_bytes = d.decompress(uploaded_bytes, RESTORE_MAX_BYTES)
            if d.unconsumed_tail:
                return False, f"Распакованный файл больше {RESTORE_MAX_BYTES // (1024 * 1024)} МБ — это не похоже на копию базы"
        except Exception as e:
            return False, f"Не удалось распаковать файл: {e}"
    with open(same_dir_tmp, "wb") as f:
        f.write(uploaded_bytes)
    valid, err = _validate_sqlite_backup(same_dir_tmp)
    if not valid:
        os.remove(same_dir_tmp)
        return False, err
    if notify_chat_id:
        _create_and_send_backup(notify_chat_id)  # снимок ТЕКУЩЕГО состояния перед заменой, для отката
    # Копируем содержимое в ЖИВУЮ базу штатным механизмом SQLite (backup API),
    # а не подменой файла: база работает в режиме WAL (рядом файлы -wal/-shm),
    # и подмена одного файла могла бы смешать старый журнал с новой базой.
    # Под общим замком — чтобы в этот момент никто ничего не записал.
    import sqlite3
    with db.WRITE_LOCK:
        src = sqlite3.connect(same_dir_tmp)
        dst = sqlite3.connect(db.DB_PATH, timeout=60)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    os.remove(same_dir_tmp)
    # копия могла быть сделана старой версией программы — докатываем схему
    # (новые таблицы/колонки создаются, существующие данные не трогаются)
    try:
        db.init_db()
    except Exception as e:
        print(f"init_db после восстановления: {e}")
    return True, None


DISPLAY_SHOW_SECONDS = int(os.environ.get("DISPLAY_SHOW_SECONDS", "45"))


def _tg_api(method: str, data: dict = None, files: dict = None):
    if not BOT_TOKEN:
        return None
    try:
        resp = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
                             data=data, files=files, timeout=30)
        if not resp.ok:
            logger.warning(f"Telegram {method}: HTTP {resp.status_code} — {resp.text[:300]}")
            return None
        return resp.json().get("result")
    except Exception as e:
        logger.error(f"Telegram {method} не выполнен: {e}")
        return None


def _send_telegram_message(chat_id, text) -> bool:
    """Отправка сообщения напрямую через HTTP API Telegram — синхронно, без
    участия основного бот-процесса (веб-панель работает в отдельном потоке
    того же процесса, но без доступа к его асинхронному event loop).
    Частая причина отказа: получатель ни разу не писал этому боту — Telegram
    не разрешает боту писать первым, даже если chat_id указан верно."""
    if not BOT_TOKEN:
        logger.warning("Telegram-сообщение не отправлено: BOT_TOKEN не задан")
        return False
    if not chat_id:
        logger.warning("Telegram-сообщение не отправлено: chat_id не указан")
        return False
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=10,
        )
        if not resp.ok:
            logger.warning(f"Telegram отклонил сообщение для chat_id={chat_id}: "
                            f"HTTP {resp.status_code} — {resp.text[:300]}")
        return resp.ok
    except Exception as e:
        logger.error(f"Не удалось отправить Telegram-сообщение для chat_id={chat_id}: {e}")
        return False

# Состояние табло — отдельно для каждой точки (по shop_id), чтобы камера
# одной точки не могла подсветить экран другой.
_display_lock = threading.Lock()
_display_states = {}
# Когда камера точки последний раз дала о себе знать (сканер в браузере,
# ноутбук-табло или программа для IP-камеры шлют «я работаю» раз в минуту):
# shop_id -> {"at": time, "source": "webcam"|"laptop"|"ipcam", "camera": bool}.
# Владелец видит в «Моя точка», работает ли камера, — не выезжая на точку.
_camera_seen = {}


def camera_status(shop_id):
    with _display_lock:
        st = _camera_seen.get(shop_id)
    if not st:
        return None
    return {"ago": int(time.time() - st["at"]), "source": st.get("source") or "",
            "camera": bool(st.get("camera", True))}

# Марки и их модели — для кнопок-подсказок под полем «Модель» (самые
# частые в Узбекистане — первыми). Названия марок не менять: они уже
# сохранены у машин в базе.
CAR_MODELS = {
    "Chevrolet": ["Cobalt", "Nexia 3", "Gentra", "Spark", "Damas", "Labo", "Lacetti", "Malibu", "Malibu 2",
                  "Tracker", "Onix", "Captiva", "Equinox", "Monza", "Tahoe", "Traverse", "Trailblazer",
                  "Aveo", "Cruze", "Orlando", "Epica"],
    "Daewoo": ["Nexia", "Nexia 2", "Matiz", "Lacetti", "Damas", "Labo", "Tico", "Espero", "Gentra"],
    "Ravon": ["R2", "R3", "R4", "Gentra", "Nexia R3", "Matiz"],
    "BYD": ["Song Plus", "Chazor", "Han", "Tang", "Seal", "Song L", "Qin Plus", "Destroyer 05", "Seagull",
            "Dolphin", "Atto 3", "Yuan Plus", "Leopard 5"],
    "Kia": ["K5", "Sportage", "Rio", "Cerato", "K3", "Seltos", "Sorento", "Carnival", "K8", "Optima",
            "Picanto", "Soul", "Sonet", "Mohave"],
    "Hyundai": ["Elantra", "Sonata", "Tucson", "Santa Fe", "Accent", "Solaris", "Creta", "Palisade", "Kona",
                "Grandeur", "Ioniq 5", "Starex", "Porter"],
    "Toyota": ["Camry", "Corolla", "RAV4", "Land Cruiser Prado", "Land Cruiser 200", "Land Cruiser 300",
               "Hilux", "Fortuner", "Highlander", "C-HR", "Yaris", "Avalon", "Sequoia", "Tundra"],
    "Lexus": ["LX 570", "LX 600", "RX", "ES", "NX", "GX", "LS"],
    "Chery": ["Tiggo 2 Pro", "Tiggo 4 Pro", "Tiggo 7 Pro", "Tiggo 8 Pro", "Arrizo 5", "Arrizo 6 Pro", "Arrizo 8",
              "Omoda C5", "Jaecoo J7", "Exeed TXL", "Exeed LX"],
    "Haval": ["Jolion", "H6", "Dargo", "M6", "H9"],
    "Geely": ["Monjaro", "Tugella", "Coolray", "Atlas", "Emgrand", "Okavango", "Geometry C"],
    "Changan": ["CS35 Plus", "CS55 Plus", "CS75 Plus", "UNI-K", "UNI-V", "Eado", "Alsvin"],
    "Jetour": ["Dashing", "X70 Plus", "X90 Plus", "T2"],
    "Li Auto": ["L6", "L7", "L8", "L9"],
    "Zeekr": ["001", "007", "7X", "X"],
    "Leapmotor": ["C10", "C11", "C16"],
    "Hongqi": ["H5", "H9", "HS5", "E-HS9"],
    "Tesla": ["Model 3", "Model Y", "Model S", "Model X"],
    "Mercedes-Benz": ["C-Class", "E-Class", "S-Class", "GLA", "GLC", "GLE", "GLS", "G-Class", "ML", "CLS",
                      "Sprinter", "Vito", "Actros"],
    "BMW": ["3 Series", "5 Series", "7 Series", "X1", "X3", "X5", "X6", "X7", "M5"],
    "Audi": ["A4", "A6", "A8", "Q3", "Q5", "Q7", "Q8", "e-tron"],
    "Volkswagen": ["Polo", "Jetta", "Passat", "Golf", "Tiguan", "Touareg", "Teramont", "ID.4", "ID.6",
                   "Caddy", "Transporter"],
    "Skoda": ["Rapid", "Octavia", "Superb", "Kodiaq", "Karoq"],
    "Porsche": ["Cayenne", "Macan", "Panamera", "911", "Taycan"],
    "Land Rover": ["Range Rover", "Range Rover Sport", "Velar", "Evoque", "Discovery", "Defender"],
    "Nissan": ["X-Trail", "Qashqai", "Almera", "Teana", "Patrol", "Juke", "Murano", "Pathfinder", "Sunny"],
    "Honda": ["Civic", "Accord", "CR-V", "HR-V", "Fit", "Odyssey", "Pilot"],
    "Mazda": ["3", "6", "CX-5", "CX-30", "CX-9"],
    "Mitsubishi": ["Lancer", "Outlander", "Pajero", "Pajero Sport", "ASX", "L200"],
    "Subaru": ["Forester", "Outback", "XV", "Impreza"],
    "Suzuki": ["Swift", "Vitara", "Jimny", "SX4"],
    "Ford": ["Focus", "Fusion", "Mondeo", "Explorer", "Escape", "Ranger", "Mustang", "Transit"],
    "Isuzu": ["NPR", "NQR", "NMR", "ELF", "D-Max"],
    "JAC": ["J7", "JS4", "S3", "T6", "N35", "N56", "N80", "N120"],
    "Lada (ВАЗ)": ["Vesta", "Granta", "Largus", "Priora", "Kalina", "Niva", "Niva Travel", "XRAY",
                   "2107", "2109", "2110", "2114"],
    "Datsun": ["on-DO", "mi-DO"],
    "ГАЗ": ["Газель Next", "Газель Бизнес", "ГАЗон Next", "ГАЗ-53", "ГАЗ-3307"],
    "УАЗ": ["Patriot", "Hunter", "Буханка", "Profi"],
    "КамАЗ": ["5320", "65115", "5490", "K5"],
    "MAN": ["TGS", "TGX", "CLA"],
    "Sinotruk": ["HOWO", "A7", "T7H", "Sitrak C7H"],
    "Shacman": ["F3000", "X3000"],
    "Foton": ["Aumark", "Auman"],
    "Iveco": ["Daily", "Stralis", "Trakker"],
}
CAR_BRANDS = list(CAR_MODELS) + ["Другое"]
SERVICE_TYPES = ["Замена масла", "Замена масла + фильтр", "Полное ТО", "Другое"]


def _guest_lang() -> str:
    """Язык посетителя без входа: из ссылки, из прошлого визита, из браузера."""
    lang = request.args.get("lang") or request.cookies.get("ob_lang")
    if lang in ("ru", "uz"):
        return lang
    return "uz" if (request.headers.get("Accept-Language") or "").lower().startswith("uz") else "ru"


def _valid_days(*days) -> bool:
    """Настоящие даты в виде ГГГГ-ММ-ДД: «2026-02-31» и мусор из адреса — нет."""
    for d in days:
        try:
            if datetime.strptime(d, "%Y-%m-%d").strftime("%Y-%m-%d") != d:
                return False
        except (TypeError, ValueError):
            return False
    return True


def _pw_fingerprint(password_hash) -> str:
    """Короткий отпечаток текущего пароля (хвост его хэша — сам пароль из
    него не восстановить). Хранится в сессии при входе; сменили пароль —
    отпечаток перестаёт совпадать, и все старые входы закрываются."""
    return (password_hash or "")[-16:]


def _session_password_ok(current_fp) -> bool:
    saved = session.get("pwf")
    if saved is None:
        # вход сделан до этого обновления — запоминаем текущий отпечаток,
        # чтобы не выкидывать всех разом при выкатке
        session["pwf"] = current_fp
        return True
    return saved == current_fp


def _auth_fail():
    """Нет входа (истёк, пароль сменили, точку выключили). Запросы данных из
    приложения получают понятный ответ 401 — приложение само покажет
    «войдите заново» и откроет страницу входа. Раньше они получали HTML
    страницы входа, и разделы молча оставались пустыми. Обычный переход
    по ссылке (скачать Excel и т.п.) по-прежнему ведёт на страницу входа."""
    if request.path.startswith("/api/") and "text/html" not in (request.headers.get("Accept") or ""):
        return jsonify({"ok": False, "error": "session", "login": True}), 401
    return redirect(url_for("login_page"))


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") not in ("shop", "branch") or not session.get("shop_id"):
            return _auth_fail()
        shop = db.get_shop(session["shop_id"])
        if not shop or not shop["is_active"]:
            was_demo, back = session.get("demo"), session.get("back")
            session.clear()
            if was_demo and back:
                session.update(demo=True, back=back)   # свой аккаунт не теряем
            if was_demo and not request.path.startswith("/api/"):
                return redirect("/demo")  # демо-сеть пересобрана ночью — входим в новую
            return _auth_fail()
        if session.get("is_employee"):
            emp = db.get_active_employee(session.get("username") or "", session["shop_id"])
            if not emp:
                # сотрудника удалили/отключили — доступ закрывается сразу
                session.clear()
                return _auth_fail()
            cur_pwf = _pw_fingerprint(emp.get("password_hash"))
        else:
            cur_pwf = _pw_fingerprint(shop.get("password_hash"))
        if not _session_password_ok(cur_pwf):
            # пароль сменили — все, кто вошёл со старым паролем, выходят
            session.clear()
            return _auth_fail()
        g.shop_id = session["shop_id"]
        g.lang = (session.get("lang") if session.get("demo") else None) or shop.get("language") or "ru"
        g.T = i18n.get_texts(g.lang)
        g.demo = bool(session.get("demo"))
        if g.demo:
            blocked = demo_routes.demo_blocked(request.method, request.path)
            if blocked:
                if request.path.startswith("/api/"):
                    return jsonify({"ok": False, "error": g.T["demo_blocked"], "demo": True}), 403
                return redirect("/")
        g.is_employee = bool(session.get("is_employee"))
        # кто из сотрудников работает — его наличные копятся в его «кассе»
        g.employee_id = emp["id"] if g.is_employee else None
        g.is_branch = shop.get("role") == "branch"
        g.parent_shop_id = shop.get("parent_shop_id")
        # подписка: не оплачено (или новый филиал ещё не оплачен) — вся
        # панель закрыта, открыта только страница «Подписка» (там оплата)
        g.sub = db.subscription_state(shop)
        if g.sub["blocked"] and not getattr(view, "_sub_exempt", False):
            if request.path.startswith("/api/") and "text/html" not in (request.headers.get("Accept") or ""):
                return jsonify({"ok": False, "error": "subscription", "subscription": True}), 402
            return redirect("/subscription")
        # срок закончился — режим «только просмотр»: читать можно всё,
        # а любые изменения (добавить, изменить, удалить) — после оплаты
        if (g.sub.get("readonly") and request.method not in ("GET", "HEAD", "OPTIONS")
                and not getattr(view, "_sub_exempt", False) and not getattr(view, "_ro_ok", False)):
            resp = jsonify({"ok": False, "error": g.T["ro_error"], "readonly": True})
            resp.status_code = 402
            resp.headers["X-OilBook-Readonly"] = "1"
            return resp
        # кто работает — для журнала склада (кто принял, переместил, поправил)
        if g.is_employee:
            db.set_actor(emp.get("full_name") or emp.get("username") or session.get("username"), emp["id"])
        else:
            db.set_actor(shop.get("shop_name") or shop.get("username"))
        try:
            return view(*args, **kwargs)
        finally:
            db.set_actor(None)
    return wrapped


def readonly_ok(view):
    """Действие, которое не меняет данные точки (язык, отметка урока) —
    работает и в режиме «только просмотр». Ставить сразу ПОД @login_required."""
    view._ro_ok = True
    return view


def sub_exempt(view):
    """Разрешает разделу работать и при неоплаченной подписке (страница
    оплаты, отправка чека). Ставить сразу ПОД @login_required."""
    view._sub_exempt = True
    return view


def employee_blocked(view):
    """Закрывает API-эндпоинт для логина сотрудника (прибыль, цены закупки,
    экспорт, управление складом) — даже если кто-то обратится к нему напрямую,
    в обход интерфейса. Ставить ПОСЛЕ @login_required."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if getattr(g, "is_employee", False):
            return jsonify({"ok": False, "error": "недоступно для этого аккаунта"}), 403
        return view(*args, **kwargs)
    return wrapped


def profit_blocked(view):
    """Закрывает прибыль и от сотрудника, и от филиала — прибыль по филиалам
    видит только их главный аккаунт (в сложенном виде, см. агрегированную
    статистику). Остальное (статистика по выручке, экспорт, рассылка, SMS)
    филиалу по-прежнему доступно, поэтому это отдельный декоратор, а не
    расширение employee_blocked."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if getattr(g, "is_employee", False) or getattr(g, "is_branch", False):
            return jsonify({"ok": False, "error": "недоступно для этого аккаунта"}), 403
        return view(*args, **kwargs)
    return wrapped



def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin":
            return _auth_fail()
        admin = db.get_shop(session.get("shop_id")) if session.get("shop_id") else None
        if not admin or admin.get("role") != "admin" or not _session_password_ok(_pw_fingerprint(admin.get("password_hash"))):
            session.clear()
            return _auth_fail()
        # вход в админку действует не дольше ADMIN_SESSION_MAX_SEC — украденная
        # cookie перестаёт работать сама (старые входы без отметки — тоже)
        login_at = session.get("login_at") or 0
        if time.time() - login_at > ADMIN_SESSION_MAX_SEC:
            security.log_event("admin_session_expired", security.LOW, ip=_client_ip(),
                               username=session.get("username"), path=request.path)
            session.clear()
            return _auth_fail()
        return view(*args, **kwargs)
    return wrapped


def _client_link(token):
    if not token or not BOT_USERNAME:
        return None
    return f"https://t.me/{BOT_USERNAME}?start={token}"


LOGIN_PAGE = """
<!DOCTYPE html>
<html lang="{{ lang or 'ru' }}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{{ T.app_title }}</title>
<link rel="manifest" href="/static/manifest.json?v=2">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Sora:wght@700;800&display=swap" crossorigin="anonymous" media="print" onload="this.media='all'">
<noscript><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Sora:wght@700;800&display=swap"></noscript>
<meta name="theme-color" content="#F2F2F7">
<script>try{if(localStorage.getItem('ob_scheme')==='dark'){document.documentElement.classList.add('dk');document.querySelector('meta[name=theme-color]').setAttribute('content','#000000');}}catch(e){}</script>
<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="OilBook">
<script>
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}
</script>
<style>
  /* вход — в стиле Apple: светлый фон, значок приложения, поля «как в iOS» */
  * { box-sizing: border-box; }
  :root { --bg:#F2F2F7; --card:#fff; --label:#1D1D1F; --l2:#6E6E73; --l3:#8E8E93; --fill:#F2F2F7; --sep:rgba(60,60,67,.18); --accent:#007AFF; }
  html.dk { --bg:#000; --card:#1C1C1E; --label:#F5F5F7; --l2:rgba(235,235,245,.6); --l3:rgba(235,235,245,.45); --fill:#2C2C2E; --sep:rgba(84,84,88,.6); --accent:#0A84FF; color-scheme:dark; }
  body {
    margin:0; background:var(--bg); color:var(--label);
    font-family:-apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", "Segoe UI", Roboto, sans-serif;
    -webkit-font-smoothing:antialiased; letter-spacing:-.01em;
    display:flex; flex-direction:column; align-items:center; justify-content:center; min-height:100vh; min-height:100dvh;
    padding:32px 16px calc(28px + env(safe-area-inset-bottom, 0px));
  }
  /* «жидкое стекло»: мягкий неподвижный фон и матовые карточки */
  html:not(.dk) body { background:radial-gradient(55vmax 45vmax at 0% 0%, rgba(122,184,255,.42), transparent 62%),radial-gradient(45vmax 40vmax at 100% 18%, rgba(120,226,222,.30), transparent 64%),radial-gradient(50vmax 42vmax at 85% 100%, rgba(255,196,168,.32), transparent 62%),radial-gradient(42vmax 38vmax at 8% 82%, rgba(196,182,255,.30), transparent 64%),#EDF0F7; background-attachment:fixed; }
  .box { background:var(--card); border-radius:22px; padding:24px 20px 18px; width:100%; max-width:380px; box-shadow:0 1px 1px rgba(0,0,0,.03), 0 12px 34px rgba(28,39,72,.08), inset 0 1px 0 rgba(255,255,255,.9); border:1px solid rgba(255,255,255,.7); }
  html:not(.dk) .box, html:not(.dk) .app-link, html:not(.dk) .video-link { background:rgba(255,255,255,.78); }
  html:not(.dk) input { background:rgba(255,255,255,.9); border-color:rgba(60,60,67,.14); }
  html.dk .box { border-color:rgba(255,255,255,.08); }
  h1 { font-size:22px; font-weight:700; letter-spacing:-.02em; margin:0 0 18px; text-align:center; }
  .login-brand { display:flex; flex-direction:column; align-items:center; gap:12px; margin:0 0 26px; }
  .login-brand .drop { width:76px; height:76px; border-radius:18px; background:linear-gradient(180deg,#3D9BFF 0%,#007AFF 55%,#0062E0 100%);
    display:flex; align-items:center; justify-content:center; box-shadow:0 10px 26px rgba(0,122,255,.28), inset 0 0 0 .5px rgba(0,0,0,.1); }
  .login-brand .drop svg { width:30px; height:35px; }
  .login-brand .drop svg path { fill:#fff; }
  .login-brand .drop svg ellipse { fill:#9CCBFF; }
  .login-brand .wordmark { font-family:'Sora', -apple-system, sans-serif; font-weight:800; font-size:34px; letter-spacing:-1px; line-height:1; }
  .login-brand .wm-oil { color:var(--accent); }
  .login-brand .wm-book { color:var(--label); }
  .login-brand .tagline { font-size:15px; color:var(--l2); }
  label { display:block; font-size:13px; font-weight:500; color:var(--l2); margin:0 0 6px 4px; }
  input { width:100%; padding:13px 14px; border-radius:12px; border:1px solid transparent; background:var(--fill); color:var(--label);
    font:inherit; font-size:17px; margin-bottom:14px; outline:none; transition:border-color .15s, box-shadow .15s, background .15s; }
  input:focus { border-color:var(--accent); background:var(--card); box-shadow:0 0 0 3px rgba(0,122,255,.18); }
  button { width:100%; min-height:50px; padding:12px; border:none; border-radius:12px; background:var(--accent); color:#fff; font:inherit; font-size:17px; font-weight:600; cursor:pointer; transition:transform .25s cubic-bezier(.34,1.4,.64,1), filter .15s; }
  button:active { transform:scale(.97); filter:brightness(.92); }
  .error { background:#FFECEB; color:#D70015; padding:11px 12px; border-radius:12px; margin-bottom:14px; font-size:15px; }
  .ok-msg { background:#E8F8EC; color:#248A3D; padding:11px 12px; border-radius:12px; margin-bottom:14px; font-size:15px; }
  html.dk .error { background:rgba(255,69,58,.16); color:#FF6961; } html.dk .ok-msg { background:rgba(48,209,88,.16); color:#30D158; }
  .lang-link { display:block; text-align:center; margin-top:14px; color:var(--l3); font-size:14px; text-decoration:none; }
  .forgot-link { display:block; width:auto; min-height:44px; margin:4px auto 0; color:var(--accent); font-size:15px; font-weight:500; background:none; border:none; cursor:pointer; padding:0 8px; }
  .forgot-link:active { transform:none; filter:none; opacity:.6; }
  .hint { font-size:13px; color:var(--l3); margin:-8px 4px 14px; }
  .pw { position:relative; }
  .pw input { padding-right:54px; }
  .pw button { position:absolute; right:2px; top:2px; width:48px; min-height:46px; padding:0; border-radius:11px; background:none; color:var(--l3); display:flex; align-items:center; justify-content:center; }
  .pw button svg { width:22px; height:22px; fill:none; stroke:currentColor; stroke-width:1.8; stroke-linecap:round; stroke-linejoin:round; }
  .pw button.on { color:var(--accent); }
  .reg-link { display:block; text-align:center; margin-top:6px; padding:14px; border-radius:12px; background:rgba(0,122,255,.1); color:var(--accent); font-size:16px; font-weight:600; text-decoration:none; }
  .app-link, .video-link { display:flex; align-items:center; justify-content:center; gap:10px; width:100%; max-width:380px; margin-top:14px; padding:14px 18px; border-radius:14px; background:var(--card); color:var(--label); font-size:15px; font-weight:500; text-decoration:none; box-shadow:0 1px 2px rgba(0,0,0,.04); }
  .video-link { margin-top:10px; }
  @media (display-mode: standalone) { .app-link { display:none; } }
  .video-link i { font-style:normal; width:24px; height:17px; border-radius:5px; background:#FF0033; color:#fff; font-size:9px; display:flex; align-items:center; justify-content:center; }
</style>
</head>
<body>
  <div class="login-brand">
    <div class="drop"><svg width="26" height="30" viewBox="0 0 26 30" aria-hidden="true"><path d="M13 1C13 1 2 13.5 2 19.5A11 11 0 0 0 24 19.5C24 13.5 13 1 13 1Z" fill="#0EA5E9"/><ellipse cx="8.5" cy="19" rx="2.2" ry="3.6" fill="#BAE6FD" opacity=".85"/></svg></div>
    <div class="wordmark"><span class="wm-oil">Oil</span><span class="wm-book">Book</span></div>
    <div class="tagline">{{ T.app_tagline }}</div>
  </div>
  <form class="box" method="POST" id="loginForm">
    <h1>{{ T.login_title }}</h1>
    {% if error %}<div class="error">{{ error }}</div>{% endif %}
    <input type="hidden" name="_lang" value="{{ lang }}">
    <label for="lg_user">{{ T.login_username }}</label>
    <input id="lg_user" name="username" value="{{ username or '' }}" {% if not username %}autofocus {% endif %}required autocapitalize="none" autocorrect="off" spellcheck="false" autocomplete="username">
    <label for="lg_pw">{{ T.login_password }}</label>
    <div class="pw"><input id="lg_pw" name="password" type="password" required {% if username %}autofocus {% endif %}autocapitalize="none" autocorrect="off" spellcheck="false" autocomplete="current-password">
      <button type="button" aria-label="{{ T.login_show_pw }}" title="{{ T.login_show_pw }}" onclick="togglePw(this)"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg></button></div>
    <button type="submit">{{ T.login_button }}</button>
    <button type="button" class="forgot-link" onclick="showForgot()">{{ T.forgot_password_link }}</button>
    <a class="reg-link" href="/register?lang={{ lang }}">{{ T.reg_link_login }}</a>
    <a class="lang-link" href="/login?lang={{ other_lang }}">{{ T.lang_switch }}</a>
  </form>
  <a class="app-link" href="/app?lang={{ lang }}">{{ T.inst_login_link }}</a>
  <a class="video-link" href="https://youtu.be/4p436_6TxIM" target="_blank" rel="noopener"><i>▶</i>{{ T.login_video_link }}</a>

  <div class="box" id="forgotBox" style="display:none;">
    <h1>{{ T.forgot_title }}</h1>
    <div id="forgotMsg"></div>
    <div id="forgotStep1">
      <label>{{ T.login_username }}</label>
      <input id="forgot_username" autocapitalize="none" autocorrect="off" spellcheck="false" autocomplete="username">
      <p class="hint">{{ T.forgot_hint }}</p>
      <button type="button" onclick="requestResetCode()">{{ T.forgot_send_code }}</button>
    </div>
    <div id="forgotStep2" style="display:none;">
      <label>{{ T.forgot_code_label }}</label>
      <input id="forgot_code" inputmode="numeric" maxlength="6" autocomplete="one-time-code">
      <label>{{ T.forgot_new_password }}</label>
      <div class="pw"><input id="forgot_new_password" type="password" autocomplete="new-password">
        <button type="button" aria-label="{{ T.login_show_pw }}" title="{{ T.login_show_pw }}" onclick="togglePw(this)"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg></button></div>
      <button type="button" onclick="confirmResetCode()">{{ T.forgot_save_btn }}</button>
    </div>
    <button type="button" class="forgot-link" onclick="hideForgot()">{{ T.forgot_back }}</button>
  </div>

  <script>
    const LANG = {{ lang|tojson }}, NET_ERR = {{ T.dc_err_net|tojson }};
    function togglePw(btn) {
      const inp = btn.parentNode.querySelector('input'), show = inp.type === 'password';
      inp.type = show ? 'text' : 'password';
      btn.classList.toggle('on', show);
      inp.focus();
    }
    async function post(url, body) {   // без связи — понятное сообщение, а не «кнопка не работает»
      try {
        const res = await fetch(url + '?lang=' + LANG, {
          method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
        });
        return await res.json();
      } catch (e) { return { ok: false, error: NET_ERR }; }
    }
    function showForgot() {
      document.getElementById('loginForm').style.display = 'none';
      document.getElementById('forgotBox').style.display = 'block';
      const u = document.getElementById('forgot_username');
      u.value = u.value || document.getElementById('lg_user').value.trim();
      u.focus();
    }
    function hideForgot() {
      document.getElementById('forgotBox').style.display = 'none';
      document.getElementById('loginForm').style.display = 'block';
      document.getElementById('forgotStep1').style.display = 'block';
      document.getElementById('forgotStep2').style.display = 'none';
      document.getElementById('forgotMsg').innerHTML = '';
    }
    async function requestResetCode() {
      const username = document.getElementById('forgot_username').value.trim();
      const msg = document.getElementById('forgotMsg');
      if (!username) return;
      const data = await post('/api/forgot_password/request', {username});
      if (data.ok) {
        msg.innerHTML = `<div class="ok-msg">{{ T.forgot_code_sent }}</div>`;
        document.getElementById('forgotStep1').style.display = 'none';
        document.getElementById('forgotStep2').style.display = 'block';
      } else {
        showMsg('error', data.error);
      }
    }
    function showMsg(cls, text) {
      const msg = document.getElementById('forgotMsg');
      msg.innerHTML = '';
      const d = document.createElement('div'); d.className = cls; d.textContent = text || '';
      msg.appendChild(d);
    }
    async function confirmResetCode() {
      const username = document.getElementById('forgot_username').value.trim();
      const code = document.getElementById('forgot_code').value.trim();
      const new_password = document.getElementById('forgot_new_password').value;
      const msg = document.getElementById('forgotMsg');
      const data = await post('/api/forgot_password/confirm', {username, code, new_password});
      if (data.ok) {
        msg.innerHTML = `<div class="ok-msg">{{ T.forgot_success }}</div>`;
        setTimeout(() => { window.location.href = '/login?lang=' + LANG; }, 1800);
      } else {
        showMsg('error', data.error);
      }
    }
  </script>
</body>
</html>
"""


# Города и страница самостоятельной регистрации — в registration.py.


PASSPORT_PAGE = """
<!DOCTYPE html>
<html lang="{{ lang }}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{{ T.pp_title }} — {{ car.plate_number }}</title>
<meta property="og:title" content="{{ T.pp_title }} · {{ car.plate_number }}">
<meta property="og:description" content="{{ (car.car_brand or '') ~ ' ' ~ (car.car_model or '') }} · {{ stats.count }} {{ T.pp_changes }}">
<meta name="theme-color" content="#0B1B3A">
<style>
  * { box-sizing:border-box; }
  html, body { margin:0; }
  body { font-family:-apple-system,BlinkMacSystemFont,'SF Pro Text','Segoe UI',Roboto,sans-serif; color:#fff; min-height:100vh;
    background:#0B1B3A linear-gradient(170deg,#0B1B3A 0%,#13306B 55%,#1D4FB0 100%); }
  .wrap { max-width:560px; margin:0 auto; padding:calc(18px + env(safe-area-inset-top)) 16px calc(40px + env(safe-area-inset-bottom)); }
  .top { display:flex; justify-content:space-between; align-items:center; margin-bottom:18px; }
  .wm { font-weight:800; font-size:18px; letter-spacing:-.3px; }
  .wm span { color:#7DB3FF; }
  .lang { color:#fff; text-decoration:none; font-size:12px; font-weight:700; border:1px solid rgba(255,255,255,.25); border-radius:999px; padding:5px 11px; }
  .muted { color:#A9BDE6; }
  .head { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; }
  .head h1 { font-size:26px; margin:2px 0 4px; letter-spacing:-.4px; }
  .plate { display:inline-flex; align-items:center; border:2px solid #fff; border-radius:7px; font-weight:800; font-size:16px; letter-spacing:.6px; padding:2px 9px; margin-top:6px; }
  .seal { width:62px; height:62px; flex:none; border-radius:50%; border:2px solid #4ADE80; color:#4ADE80; display:flex; flex-direction:column;
    align-items:center; justify-content:center; font-size:10px; font-weight:800; line-height:1.15; text-align:center; }
  .seal b { font-size:18px; }
  .g { background:rgba(255,255,255,.09); border:1px solid rgba(255,255,255,.16); border-radius:18px;
    -webkit-backdrop-filter:blur(14px); backdrop-filter:blur(14px); }
  .stats { display:grid; grid-template-columns:repeat(3,1fr); gap:9px; margin:18px 0 10px; }
  .stats .g { padding:12px 6px; text-align:center; }
  .stats b { display:block; font-size:21px; letter-spacing:-.4px; }
  .stats span { font-size:11.5px; }
  .ok { color:#4ADE80; }
  .info { padding:12px 14px; font-size:13.5px; display:flex; justify-content:space-between; gap:10px; margin-bottom:8px; }
  .info b { text-align:right; }
  h2 { font-size:16px; margin:20px 2px 10px; }
  .e { padding:13px 14px; margin-bottom:9px; }
  .e-h { display:flex; justify-content:space-between; gap:10px; font-weight:700; font-size:14.5px; }
  .e-s { font-size:12.5px; margin-top:3px; }
  .e-i { margin-top:8px; padding-top:8px; border-top:1px dashed rgba(255,255,255,.18); font-size:13px; }
  .e-i div { display:flex; justify-content:space-between; gap:10px; padding:2px 0; }
  .e-i div span:last-child { white-space:nowrap; color:#DCE7FF; }
  .cost { white-space:nowrap; color:#7DB3FF; }
  .chk { display:inline-block; font-size:11px; font-weight:800; color:#4ADE80; background:rgba(74,222,128,.14); border-radius:999px; padding:2px 8px; margin-left:6px; vertical-align:middle; }
  .empty { text-align:center; padding:30px 10px; }
  .btns { display:flex; gap:9px; margin-top:18px; }
  .btn { flex:1; display:flex; align-items:center; justify-content:center; gap:6px; height:48px; border-radius:15px; border:none; cursor:pointer;
    font:700 15px inherit; font-family:inherit; text-decoration:none; color:#fff; background:linear-gradient(135deg,#2F7BFF,#1450D6); box-shadow:0 10px 22px rgba(20,80,214,.35); }
  .btn.ghost { background:rgba(255,255,255,.1); box-shadow:none; border:1px solid rgba(255,255,255,.22); }
  .foot { text-align:center; font-size:12px; line-height:1.6; margin-top:22px; }
  .toast { position:fixed; left:50%; bottom:28px; transform:translateX(-50%); background:#fff; color:#0B1B3A; font-weight:700; font-size:14px;
    padding:10px 16px; border-radius:12px; opacity:0; transition:opacity .2s; pointer-events:none; }
  .toast.on { opacity:1; }
  .kmb { display:flex; gap:12px; align-items:center; padding:14px; margin-bottom:8px; }
  .kmb b { font-size:15.5px; } .kmb .muted { font-size:12.5px; margin-top:2px; line-height:1.4; }
  .kmi { width:42px; height:42px; flex:none; border-radius:50%; display:flex; align-items:center; justify-content:center; font-weight:900; font-size:20px; }
  .kmb.ok { border-color:rgba(74,222,128,.45); } .kmb.ok .kmi { background:#16A34A; color:#fff; } .kmb.ok b { color:#4ADE80; }
  .kmb.warn { border-color:rgba(251,191,36,.5); } .kmb.warn .kmi { background:#F59E0B; color:#1F1300; } .kmb.warn b { color:#FBBF24; }
  .kmc { padding:12px 14px; margin-bottom:8px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="top"><div class="wm"><span>Oil</span>Book</div>
    <a class="lang" href="?lang={{ 'ru' if lang == 'uz' else 'uz' }}">{{ 'RU' if lang == 'uz' else 'UZ' }}</a></div>

  <div class="head">
    <div>
      <div class="muted" style="font-size:13px;">{{ T.pp_title }}</div>
      <h1>{{ ((car.car_brand or '') ~ ' ' ~ (car.car_model or '')).strip() or T.pp_car }}</h1>
      <div class="plate">{{ car.plate_number }}</div>
    </div>
    <div class="seal"><b>✓</b>OilBook</div>
  </div>

  <div class="stats">
    <div class="g"><b>{{ stats.count }}</b><span class="muted">{{ T.pp_changes }}</span></div>
    <div class="g"><b class="{{ 'ok' if stats.on_time is not none and stats.on_time >= 80 else '' }}">{{ (stats.on_time ~ '%') if stats.on_time is not none else '—' }}</b><span class="muted">{{ T.pp_on_time }}</span></div>
    <div class="g"><b>{{ ("{:,}".format(stats.last_km).replace(',', ' ')) if stats.last_km else '—' }}</b><span class="muted">{{ T.pp_km }}</span></div>
  </div>

  {% if car.owner_name %}<div class="g info"><span class="muted">{{ T.pp_owner }}</span><b>{{ car.owner_name }}</b></div>{% endif %}
  {% if stats.since %}<div class="g info"><span class="muted">{{ T.pp_since }}</span><b>{{ stats.since }}</b></div>{% endif %}
  {% if km and km.state == 'ok' %}
  <div class="g kmb ok"><div class="kmi">✓</div><div><b>{{ T.pp_km_verified }}</b>
    <div class="muted">{{ T.pp_km_verified_sub|replace('{km}', "{:,}".format(km.km).replace(',', ' '))|replace('{n}', km.shops) }}</div></div></div>
  {% elif km and km.state == 'lower' %}
  {% set ld = km.lower[-1] %}
  <div class="g kmb warn"><div class="kmi">!</div><div><b>{{ T.pp_km_lower|replace('{date}', ld[8:10] ~ '.' ~ ld[5:7] ~ '.' ~ ld[0:4]) }}</b>
    <div class="muted">{{ T.pp_km_lower_sub }}</div></div></div>
  {% elif stats.km_ok %}<div class="g info"><span class="muted">{{ T.pp_km_check }}</span><b class="ok">✓ {{ T.pp_km_ok }}</b></div>{% endif %}
  {% if km and km.cluster %}<div class="g info"><span class="muted">{{ T.pp_km_cluster }}</span><b>{% for d in km.cluster %}{{ d[8:10] }}.{{ d[5:7] }}.{{ d[0:4] }}{% if not loop.last %}, {% endif %}{% endfor %}</b></div>{% endif %}
  {% if km and km.points %}
  <div class="g kmc"><div class="muted" style="font-size:13px;margin-bottom:6px;">{{ T.pp_km_chart }}</div>
    <svg viewBox="0 0 320 110" width="100%" height="110" role="img" aria-label="{{ T.pp_km_chart }}">
      <polyline points="{% for p in km.points %}{{ p.x }},{{ p.y }} {% endfor %}" fill="none" stroke="#7DB3FF" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"></polyline>
      {% for p in km.points %}<circle cx="{{ p.x }}" cy="{{ p.y }}" r="{{ 5 if loop.last or p.bad else 3.5 }}" fill="{{ '#FBBF24' if p.bad else ('#4ADE80' if loop.last else '#7DB3FF') }}"></circle>{% endfor %}
    </svg></div>
  {% endif %}
  {% if sale %}<div class="g info"><span class="muted">{{ T.pp_sale_views }}</span><b>{{ sale.views }}</b></div>{% endif %}

  <h2>{{ T.pp_history }} ({{ history|length }})</h2>
  {% if history %}
    {% for h in history %}
    <div class="g e">
      <div class="e-h"><span>{{ h.date_fmt }}{% if h.mileage %} · {{ "{:,}".format(h.mileage).replace(',', ' ') }} {{ T.pp_km_unit }}{% endif %}<span class="chk">✓</span></span>
        {% if h.cost %}<span class="cost">{{ "{:,}".format(h.cost|int).replace(',', ' ') }} {{ T.pp_sum }}</span>{% endif %}</div>
      <div class="e-s muted">{{ h.shop_name or '' }}{% if h.shop_address %} · {{ h.shop_address }}{% endif %}</div>
      {% if h.lines %}
      <div class="e-i">
        {% for it in h.lines %}
        <div><span>{{ it.name }}{% if it.brand and it.brand != it.name %} — {{ it.brand }}{% endif %}{% if it.qty and it.qty != 1 %} ×&nbsp;{{ (it.qty|string).replace('.', ',') }}{% if it.unit == 'l' %}&nbsp;{{ T.pp_l }}{% endif %}{% endif %}</span>
          <span>{% if it.total %}{{ "{:,}".format(it.total|int).replace(',', ' ') }}{% endif %}</span></div>
        {% endfor %}
        {% if h.discount_amount %}<div><span>{{ T.pp_discount }}</span><span>−{{ "{:,}".format(h.discount_amount|int).replace(',', ' ') }}</span></div>{% endif %}
      </div>
      {% else %}
      <div class="e-s">{{ h.service_type or '' }}{% if h.oil_brand %} — {{ h.oil_brand }}{% endif %}{% if h.filter_changed %}, {{ T.pp_filter }}{% endif %}</div>
      {% endif %}
    </div>
    {% endfor %}
  {% else %}
    <div class="g empty muted">{{ T.pp_empty }}</div>
  {% endif %}

  <div class="btns">
    <button class="btn" onclick="share()">↗ {{ T.pp_share }}</button>
    {% if not sale %}<a class="btn ghost" href="{{ request.path }}/pdf?lang={{ lang }}">PDF</a>{% endif %}
  </div>
  <div class="foot muted">{{ T.pp_footer }}<br><b style="color:#fff;">oilbook.uz</b></div>
</div>
<div class="toast" id="toast">{{ T.pp_copied }}</div>
<script>
function share() {
  var url = location.origin + location.pathname;
  var title = {{ (T.pp_title ~ ' · ' ~ car.plate_number)|tojson }};
  if (navigator.share) { navigator.share({ title: title, url: url }).catch(function () {}); return; }
  var done = function () { var t = document.getElementById('toast'); t.classList.add('on'); setTimeout(function () { t.classList.remove('on'); }, 1800); };
  if (navigator.clipboard) navigator.clipboard.writeText(url).then(done, function () { prompt('', url); });
  else prompt('', url);
}
</script>
</body>
</html>
"""


@app.route("/passport/<token>")
def public_passport(token):
    """Публичная страница сервисного паспорта машины — без входа в систему.
    Владелец пересылает её покупателю при продаже авто: вся история по
    госномеру во всех точках OilBook, с суммами, которые он платил."""
    car, history, stats = db.passport_full(token)
    if not car:
        return i18n.t("pp_not_found", _passport_lang()), 404
    lang = _passport_lang(car)
    texts = {k: v for k, v in i18n.get_texts(lang).items() if k.startswith("pp_")}
    km = carhist.verdict(car["plate_number"]) if carhist.enabled_for_shop_id(car.get("shop_id")) else None
    return render_template_string(PASSPORT_PAGE, car=car, history=history, stats=stats, lang=lang, T=texts, km=km,
                                  sale=None)


@app.route("/p/<token>")
def public_sale_passport(token):
    """«Продаю машину»: паспорт по ссылке, которую водитель сам сделал в «Мой гараж».
    Суммы и имя — только если он разрешил; телефон — никогда; ссылка живёт,
    сколько он выбрал, и её можно отключить."""
    link = carhist.open_sale_link(token)
    if not link or not link.get("passport_token"):
        return i18n.t("pp_link_gone", _passport_lang()), 404
    car, history, stats = db.passport_full(link["passport_token"])
    if not car:
        return i18n.t("pp_link_gone", _passport_lang()), 404
    if not link["show_owner"]:
        car["owner_name"] = None
    if not link["show_costs"]:
        for h in history:
            h["cost"] = None
            h["discount_amount"] = 0
            for it in h.get("lines") or []:
                it["total"] = None
    lang = _passport_lang(car)
    texts = {k: v for k, v in i18n.get_texts(lang).items() if k.startswith("pp_")}
    return render_template_string(PASSPORT_PAGE, car=car, history=history, stats=stats, lang=lang, T=texts,
                                  km=carhist.verdict(car["plate_number"]), sale=link)


def _register_pdf_fonts():
    """Регистрирует шрифт с поддержкой кириллицы для reportlab — встроен
    прямо в проект (fonts/), чтобы PDF одинаково работал что локально, что
    на любом хостинге, независимо от того, какие шрифты есть на сервере."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "DejaVuSans" in pdfmetrics.getRegisteredFontNames():
        return
    base_dir = os.path.dirname(os.path.abspath(__file__))
    pdfmetrics.registerFont(TTFont("DejaVuSans", os.path.join(base_dir, "fonts", "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", os.path.join(base_dir, "fonts", "DejaVuSans-Bold.ttf")))


def _generate_passport_pdf(car, history, stats, T, output_path):
    """PDF сервисного паспорта — та же история, что на публичной странице
    (по всем точкам OilBook), на том же языке, файлом для пересылки."""
    from xml.sax.saxutils import escape as esc   # «Иванов & <сын>» — текст, а не разметка PDF
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle
    from reportlab.lib.styles import ParagraphStyle

    def num(v):
        return f"{int(round(v)):,}".replace(",", " ")

    _register_pdf_fonts()
    doc = SimpleDocTemplate(output_path, pagesize=A4, topMargin=18 * mm, bottomMargin=18 * mm,
                             leftMargin=18 * mm, rightMargin=18 * mm,
                             title=f"{T['pp_title']} — {car['plate_number']}", author="OilBook")
    styles = {
        "title": ParagraphStyle("title", fontName="DejaVuSans-Bold", fontSize=20, leading=26, spaceAfter=8),
        "sub": ParagraphStyle("sub", fontName="DejaVuSans", fontSize=12, textColor=colors.HexColor("#6B7280"), spaceAfter=14),
        "label": ParagraphStyle("label", fontName="DejaVuSans", fontSize=9, textColor=colors.HexColor("#8A93A6")),
        "value": ParagraphStyle("value", fontName="DejaVuSans-Bold", fontSize=12, spaceAfter=10),
        "hist_title": ParagraphStyle("hist_title", fontName="DejaVuSans-Bold", fontSize=13, spaceBefore=10, spaceAfter=8),
        "cell": ParagraphStyle("cell", fontName="DejaVuSans", fontSize=9, leading=12),
        "cell_bold": ParagraphStyle("cell_bold", fontName="DejaVuSans-Bold", fontSize=9, leading=12),
        "footer": ParagraphStyle("footer", fontName="DejaVuSans", fontSize=8, textColor=colors.HexColor("#9AA3B2"), spaceBefore=16),
    }
    story = [
        Paragraph(f"✓ {esc(T['pp_title'])} — {esc(car['plate_number'])}", styles["title"]),
        Paragraph(esc(f"{car.get('car_brand') or ''} {car.get('car_model') or ''}".strip()) or "—", styles["sub"]),
    ]
    summary = [(T["pp_owner"], car.get("owner_name")), (T["pp_since"], stats.get("since")),
               (T["pp_km_check"], f"{num(stats['last_km'])} {T['pp_km_unit']}"
                + (f" · {T['pp_km_ok']}" if stats.get("km_ok") else "") if stats.get("last_km") else None),
               (T["pp_on_time"].capitalize(), f"{stats['on_time']}%" if stats.get("on_time") is not None else None)]
    for label, value in summary:
        if value:
            story += [Paragraph(esc(label), styles["label"]), Paragraph(esc(value), styles["value"])]
    story.append(Paragraph(f"{esc(T['pp_history'])} ({len(history)})", styles["hist_title"]))
    if history:
        rows = [[Paragraph(esc(T[k]), styles["cell_bold"])
                 for k in ("pp_col_date", "pp_km_check", "pp_col_service", "pp_col_sum")]]
        for h in history:
            lines = []
            for it in h.get("lines") or []:
                line = it["name"] + (f" — {it['brand']}" if it.get("brand") and it["brand"] != it["name"] else "")
                if it.get("qty") and it["qty"] != 1:
                    line += f" × {it['qty']:g}".replace(".", ",") + (f" {T['pp_l']}" if it.get("unit") == "l" else "")
                lines.append("• " + esc(line))
            if not lines:
                lines.append(esc(h.get("service_type") or "") + (f" — {esc(h['oil_brand'])}" if h.get("oil_brand") else "")
                             + (f", {esc(T['pp_filter'])}" if h.get("filter_changed") else ""))
            if h.get("discount_amount"):
                lines.append(f"• {esc(T['pp_discount'])} −{num(h['discount_amount'])} {esc(T['pp_sum'])}")
            place = " · ".join(x for x in (h.get("shop_name"), h.get("shop_address")) if x)
            if place:
                lines.append(f'<font color="#8A93A6">{esc(place)}</font>')
            rows.append([
                Paragraph(esc(h.get("date_fmt") or "—"), styles["cell"]),
                Paragraph(f"{num(h['mileage'])} {esc(T['pp_km_unit'])}" if h.get("mileage") else "—", styles["cell"]),
                Paragraph("<br/>".join(lines), styles["cell"]),
                Paragraph(f"{num(h['cost'])} {esc(T['pp_sum'])}" if h.get("cost") else "—", styles["cell"]),
            ])
        table = Table(rows, colWidths=[24 * mm, 26 * mm, 92 * mm, 32 * mm], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F4F9")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E5E9F0")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(table)
    else:
        story.append(Paragraph(esc(T["pp_empty"]), styles["cell"]))
    story.append(Paragraph(f"{esc(T['pp_footer'])} oilbook.uz", styles["footer"]))
    doc.build(story)


def _passport_lang(car=None) -> str:
    """Язык страницы паспорта: из ссылки, иначе — язык точки машины."""
    lang = request.args.get("lang")
    if lang in ("ru", "uz"):
        return lang
    shop = db.get_shop(car["shop_id"]) if car and car.get("shop_id") else None
    return (shop or {}).get("language") or _guest_lang()


@app.route("/passport/<token>/pdf")
def public_passport_pdf(token):
    """Скачивание сервисного паспорта в виде PDF — та же публичная ссылка,
    без входа в систему."""
    car, history, stats = db.passport_full(token)
    if not car:
        return i18n.t("pp_not_found", _passport_lang()), 404
    texts = i18n.get_texts(_passport_lang(car))
    import tempfile
    fd, output_path = tempfile.mkstemp(prefix="passport_", suffix=".pdf")
    os.close(fd)
    # номер может быть на кириллице (А123ВС77), а в filename="..." допустим
    # только ASCII — иначе сервер падал с ошибкой 500. Настоящее имя — в filename*
    filename = f"passport_{car['plate_number']}.pdf"
    try:
        _generate_passport_pdf(car, history, stats, texts, output_path)
        with open(output_path, "rb") as f:
            body = f.read()
        return Response(
            body,
            mimetype="application/pdf",
            headers={"Content-Disposition": f"inline; filename=\"passport.pdf\"; "
                                            f"filename*=UTF-8''{urllib.parse.quote(filename)}"}
        )
    finally:
        if os.path.exists(output_path):
            os.remove(output_path)


@app.route("/sw.js")
def service_worker():
    """Service worker обязательно отдаётся с корня (не из /static/), иначе
    его область действия (scope) ограничится только папкой /static/ и он
    не сможет ничего перехватывать на реальных страницах приложения."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "sw.js"), encoding="utf-8") as f:
        # метка экрана обновления: сменился список новостей — телефон скачает его заново
        import updates
        response = Response(f.read() + f"\n// {updates.PAGE_TAG}\n", mimetype="application/javascript")
    response.headers["Service-Worker-Allowed"] = "/"
    return response


# Сканер госномера: файлы распознавания (движок ONNX + модель) лежат в
# static/ocr/. Распознавание идёт на телефоне — сервер только один раз
# отдаёт эти файлы, дальше телефон берёт их из своего кэша. Фото номера
# на сервер не отправляются. Файлы сжимаем gzip один раз и держим в памяти
# (≈ 4,5 МБ вместо 13 МБ трафика на телефон).
_OCR_FILES = {
    "ort.wasm.min.js": "text/javascript",
    "ort-wasm-simd-threaded.mjs": "text/javascript",
    "ort-wasm-simd-threaded.wasm": "application/wasm",
    "plate_ocr_uz.onnx": "application/octet-stream",  # дообучена на номерах UZ / RU / KZ / KG / TJ
    # «искатель»: находит номер в любом месте кадра. Имя с размером входа —
    # файлы кэшируются «навсегда», новая версия модели = новое имя файла
    "plate_det_s256.onnx": "application/octet-stream",
    # для программы камеры на компьютере: вход 384 — находит номер издалека
    "plate_det_384.onnx": "application/octet-stream",
}
_ocr_gz_cache = {}
_ocr_gz_lock = threading.Lock()


@app.route("/ocr/v1/<name>")
def ocr_file(name):
    import gzip
    mime = _OCR_FILES.get(name)
    if not mime:
        return Response(status=404)
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "ocr", name)
    if not os.path.exists(path):
        return Response(status=404)
    if "gzip" in (request.headers.get("Accept-Encoding") or ""):
        with _ocr_gz_lock:
            body = _ocr_gz_cache.get(name)
            if body is None:
                with open(path, "rb") as f:
                    body = gzip.compress(f.read(), 6)
                _ocr_gz_cache[name] = body
        resp = Response(body, mimetype=mime)
        resp.headers["Content-Encoding"] = "gzip"
    else:
        with open(path, "rb") as f:
            resp = Response(f.read(), mimetype=mime)
    resp.headers["Vary"] = "Accept-Encoding"
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


# Защита от подбора пароля: не больше 10 неверных попыток за 15 минут для
# одной пары «адрес + логин». Хранится в памяти процесса (после перезапуска
# сервера счётчик обнуляется — это нормально).
_login_fail_lock = threading.Lock()
_login_fails = {}
LOGIN_MAX_FAILS = 10
LOGIN_WINDOW_SEC = 15 * 60


def _client_ip():
    # Render дописывает настоящий адрес клиента В КОНЕЦ X-Forwarded-For;
    # первые значения присылает сам клиент и может подделать (раньше так
    # можно было обойти ограничение на подбор пароля, меняя заголовок)
    fwd = request.headers.get("X-Forwarded-For", "")
    return (fwd.split(",")[-1].strip() if fwd else request.remote_addr) or "?"


LOGIN_MAX_FAILS_PER_USER = 30  # с любых адресов вместе — на случай перебора с разных IP

# «Доверенное устройство» администратора платформы: после входа браузер
# получает подписанную метку (логин + отпечаток пароля). Следующие входы
# с этого устройства не шлют тревогу в Telegram; новое устройство — шлёт.
ADMIN_DEVICE_COOKIE = "ob_admin_device"
ADMIN_DEVICE_MAX_AGE = 365 * 24 * 3600


def _admin_device_signer():
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(app.secret_key, salt="oilbook-admin-device")


def _admin_device_token(username, pwf) -> str:
    return _admin_device_signer().dumps({"u": (username or "").lower(), "p": pwf or ""})


def _admin_device_trusted(username, pwf) -> bool:
    raw = request.cookies.get(ADMIN_DEVICE_COOKIE)
    if not raw:
        return False
    try:
        data = _admin_device_signer().loads(raw, max_age=ADMIN_DEVICE_MAX_AGE)
    except Exception:
        return False
    return (isinstance(data, dict) and data.get("u") == (username or "").lower()
            and bool(pwf) and data.get("p") == pwf)


def _login_blocked(key) -> bool:
    now = time.time()
    user_key = ("*", key[1])
    with _login_fail_lock:
        fails = [t for t in _login_fails.get(key, []) if now - t < LOGIN_WINDOW_SEC]
        _login_fails[key] = fails
        user_fails = [t for t in _login_fails.get(user_key, []) if now - t < LOGIN_WINDOW_SEC]
        _login_fails[user_key] = user_fails
        return len(fails) >= LOGIN_MAX_FAILS or len(user_fails) >= LOGIN_MAX_FAILS_PER_USER


def _login_failed(key):
    now = time.time()
    with _login_fail_lock:
        if len(_login_fails) > 5000:
            # чистим только устаревшее (раньше очищалось всё — счётчики
            # можно было «сбросить», засыпав сервер попытками)
            for k in [k for k, v in _login_fails.items() if not v or now - v[-1] > LOGIN_WINDOW_SEC]:
                _login_fails.pop(k, None)
        _login_fails.setdefault(key, []).append(now)
        _login_fails.setdefault(("*", key[1]), []).append(now)


@app.route("/login", methods=["GET", "POST"])
def login_page():
    error = None
    lang = request.form.get("_lang")
    if lang not in ("ru", "uz"):
        lang = _guest_lang()
    username = ""
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        fail_key = (_client_ip(), username.lower())
        if _login_blocked(fail_key):
            if not security.rate_hit("lock_log", fail_key, 1, LOGIN_WINDOW_SEC):
                security.log_event("login_locked", security.HIGH, ip=fail_key[0], username=username[:64],
                                   path="/login")
            T = i18n.get_texts(lang)
            return render_template_string(LOGIN_PAGE, error=i18n.t("login_too_many", lang), T=T, lang=lang,
                                          username=username[:64], other_lang="uz" if lang == "ru" else "ru"), 429
        shop = db.authenticate_shop(username, password)
        if shop:
            session.clear()
            session["shop_id"] = shop["id"]
            session["role"] = shop["role"]
            session["username"] = shop["username"]
            session["shop_name"] = shop.get("shop_name") or shop["username"]
            session["is_employee"] = False
            session["pwf"] = _pw_fingerprint(shop.get("password_hash"))
            session["login_at"] = int(time.time())
            session.permanent = True
            if shop["role"] == "admin":
                # вход в админку всегда пишется в журнал, но сообщение в Telegram
                # приходит только с НОВОГО устройства: своё устройство после
                # первого входа запоминается (подписанная cookie на год).
                # Сменили пароль — все устройства снова считаются новыми.
                trusted = _admin_device_trusted(shop["username"], session["pwf"])
                security.log_event("admin_login", security.LOW if trusted else security.HIGH,
                                   ip=fail_key[0], username=shop["username"], path="/login",
                                   user_agent=(request.headers.get("User-Agent") or "")[:120],
                                   device="known" if trusted else "new")
                resp = redirect(url_for("admin_page"))
                resp.set_cookie(ADMIN_DEVICE_COOKIE, _admin_device_token(shop["username"], session["pwf"]),
                                max_age=ADMIN_DEVICE_MAX_AGE, httponly=True, samesite="Lax",
                                secure=_COOKIE_SECURE)
                return resp
            return redirect(url_for("index"))
        employee = db.authenticate_shop_employee(username, password)
        if employee:
            parent_shop = db.get_shop(employee["shop_id"])
            session.clear()
            session["shop_id"] = employee["shop_id"]
            session["role"] = "shop"
            session["username"] = employee["username"]
            session["shop_name"] = (parent_shop.get("shop_name") or "") if parent_shop else ""
            session["is_employee"] = True
            session["pwf"] = _pw_fingerprint(employee.get("password_hash"))
            session["login_at"] = int(time.time())
            session.permanent = True
            return redirect(url_for("index"))
        _login_failed(fail_key)
        security.log_event("login_failed", security.LOW, ip=fail_key[0], username=username[:64], path="/login")
        error = i18n.t("login_error", lang)
    T = i18n.get_texts(lang)
    return render_template_string(LOGIN_PAGE, error=error, T=T, lang=lang, username=username[:64],
                                  other_lang="uz" if lang == "ru" else "ru")


# Лимит на отправку кодов восстановления: без него можно было заспамить
# Telegram владельца кодами и каждым новым запросом сжигать его настоящий код.
_reset_req_lock = threading.Lock()
_reset_req_hits = {}
RESET_REQ_WINDOW_SEC = 10 * 60
RESET_REQ_MAX_PER_IP = 10
RESET_REQ_MAX_PER_USER = 3


def _reset_request_limited(ip, username) -> bool:
    now = time.time()
    keys = (("ip", ip, RESET_REQ_MAX_PER_IP), ("user", username.lower(), RESET_REQ_MAX_PER_USER))
    with _reset_req_lock:
        if len(_reset_req_hits) > 5000:
            for k in [k for k, v in _reset_req_hits.items() if not v or now - v[-1] > RESET_REQ_WINDOW_SEC]:
                _reset_req_hits.pop(k, None)
        for kind, value, limit in keys:
            hits = [t for t in _reset_req_hits.get((kind, value), []) if now - t < RESET_REQ_WINDOW_SEC]
            _reset_req_hits[(kind, value)] = hits
            if len(hits) >= limit:
                return True
        for kind, value, _ in keys:
            _reset_req_hits[(kind, value)].append(now)
    return False


@app.route("/api/forgot_password/request", methods=["POST"])
def api_forgot_password_request():
    """Первый шаг восстановления пароля — отправляет 6-значный код в
    привязанный Telegram точки. Несуществующий логин и логин без Telegram
    получают ОДИНАКОВЫЙ ответ — чтобы по ответам нельзя было выяснить,
    какие логины есть на платформе."""
    data = request.get_json(force=True, silent=True) or {}
    username = str(data.get("username") or "").strip()[:64]
    if not username:
        return jsonify({"ok": False, "error": "укажите логин"}), 400
    if _reset_request_limited(_client_ip(), username):
        return jsonify({"ok": False, "error": "слишком много запросов — подождите 10 минут и попробуйте снова"}), 429
    no_code = jsonify({"ok": False, "error": "не удалось отправить код: проверьте логин. Если к точке не привязан "
                                              "Telegram — обратитесь к администратору платформы для сброса пароля"})
    shop = db.find_shop_by_username(username)
    if not shop or not shop.get("notify_telegram_id"):
        return no_code, 400
    code = db.create_password_reset_code(shop["id"])
    lang = shop.get("language") or "ru"
    text = i18n.t("password_reset_code_message", lang, code=code)
    sent = _send_telegram_message(shop["notify_telegram_id"], text)
    if not sent:
        return jsonify({"ok": False, "error": "не удалось отправить код в Telegram, попробуйте позже или обратитесь к администратору"}), 500
    return jsonify({"ok": True})


@app.route("/api/forgot_password/confirm", methods=["POST"])
def api_forgot_password_confirm():
    """Второй шаг — проверяет код и, если верный, задаёт новый пароль."""
    data = request.get_json(force=True, silent=True) or {}
    username = str(data.get("username") or "").strip()[:64]
    code = str(data.get("code") or "").strip()[:12]
    new_password = str(data.get("new_password") or "")
    if not username or not code:
        return jsonify({"ok": False, "error": "заполните все поля"}), 400
    problem = security.password_problem(new_password, username)
    if problem:
        return jsonify({"ok": False, "error": _PASSWORD_ERRORS.get(problem)}), 400
    ip = _client_ip()
    ok = db.reset_password_with_code(username, code, new_password)
    if not ok:
        # 6+ неверных кодов к одному логину за 10 минут — похоже на подбор
        brute = security.rate_hit("reset_fail", username.lower(), 5, RESET_REQ_WINDOW_SEC)
        security.log_event("reset_code_bruteforce" if brute else "reset_code_failed",
                           security.HIGH if brute else security.LOW, ip=ip, username=username,
                           path=request.path)
        return jsonify({"ok": False, "error": "неверный или просроченный код"}), 400
    security.log_event("password_reset", security.MEDIUM, ip=ip, username=username, path=request.path)
    return jsonify({"ok": True})


# Тексты ошибок к security.password_problem() — для форм, где нет перевода
_PASSWORD_ERRORS = {
    "short": f"пароль — минимум {security.PASSWORD_MIN} символов",
    "long": f"пароль — не длиннее {security.PASSWORD_MAX} символов",
    "common": "этот пароль слишком простой и часто встречается — придумайте другой",
    "same_as_login": "пароль не должен совпадать с логином",
}


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login_page"))


# ---------- Страница «Скачать приложение» (/app) ----------
# Открыта без входа: ссылку можно дать любому (сотруднику, новой точке).
# Сама определяет телефон и браузер:
#   Android + Chrome  → кнопка «Установить» (системное окно Chrome);
#   iPhone            → инструкция для Safari («Поделиться» → «На экран Домой»);
#   внутри Telegram   → просьба открыть в Chrome/Safari (оттуда установить нельзя);
#   компьютер         → QR-код, чтобы открыть страницу на телефоне;
#   уже установлено   → кнопка «Открыть OilBook».
APP_PAGE = """
<!DOCTYPE html>
<html lang="{{ lang }}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<title>{{ T.inst_title }}</title>
<meta name="description" content="{{ T.inst_lead }}">
<link rel="manifest" href="/static/manifest.json?v=2">
<meta name="theme-color" content="#0A2540">
<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="OilBook">
<meta property="og:title" content="{{ T.inst_title }}">
<meta property="og:description" content="{{ T.inst_lead }}">
<meta property="og:image" content="{{ page_origin }}/static/icons/icon-512.png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Sora:wght@700;800&display=swap" crossorigin="anonymous" media="print" onload="this.media='all'">
<script>
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}
</script>
<style>
  * { box-sizing:border-box; }
  html, body { margin:0; }
  body { background:#F1F5F9; color:#0F172A; font-family:-apple-system, 'Segoe UI', Roboto, sans-serif; -webkit-font-smoothing:antialiased; }
  .hero { background:linear-gradient(160deg, #0A2540 0%, #0B1B3A 60%, #10305E 100%); color:#fff; padding:calc(22px + env(safe-area-inset-top, 0px)) 16px 64px; text-align:center; position:relative; overflow:hidden; }
  .hero::after { content:''; position:absolute; width:340px; height:340px; border-radius:50%; background:radial-gradient(circle, rgba(56,189,248,.22), rgba(56,189,248,0) 70%); top:-120px; right:-120px; }
  .top { display:flex; justify-content:space-between; align-items:center; max-width:520px; margin:0 auto 22px; position:relative; z-index:1; }
  .wordmark { font-family:'Sora', -apple-system, sans-serif; font-weight:800; font-size:22px; letter-spacing:-.6px; }
  .wm-oil { background:linear-gradient(135deg, #38BDF8 0%, #3B82F6 100%); -webkit-background-clip:text; background-clip:text; color:transparent; }
  .wm-book { color:#fff; }
  .lang { color:#B9CBEA; font-size:13px; text-decoration:none; border:1px solid rgba(255,255,255,.18); padding:6px 12px; border-radius:20px; }
  .app-icon { width:96px; height:96px; border-radius:24px; display:block; margin:0 auto 16px; box-shadow:0 14px 36px rgba(0,0,0,.35), 0 0 0 1px rgba(255,255,255,.08); position:relative; z-index:1; }
  .hero h1 { font-family:'Sora', -apple-system, sans-serif; font-size:26px; margin:0 0 8px; letter-spacing:-.5px; position:relative; z-index:1; }
  .hero p { margin:0 auto; max-width:360px; color:#B9CBEA; font-size:15px; line-height:1.45; position:relative; z-index:1; }
  .chips { display:flex; justify-content:center; gap:8px; margin-top:14px; position:relative; z-index:1; flex-wrap:wrap; }
  .chip { font-size:12.5px; color:#E2E8F0; background:rgba(255,255,255,.08); border:1px solid rgba(255,255,255,.12); border-radius:20px; padding:5px 11px; display:inline-flex; align-items:center; gap:6px; }
  .chip svg { width:14px; height:14px; }

  .wrap { max-width:520px; margin:-40px auto 0; padding:0 16px calc(28px + env(safe-area-inset-bottom, 0px)); position:relative; z-index:2; }
  .card { background:#fff; border-radius:20px; padding:18px 16px; margin-bottom:12px; box-shadow:0 6px 24px rgba(15,23,42,.08); }
  .card h2 { font-size:17px; margin:0 0 12px; }
  .btn { display:flex; align-items:center; justify-content:center; gap:10px; width:100%; border:none; border-radius:14px; padding:15px 16px; font-size:16px; font-weight:700; cursor:pointer; text-decoration:none; font-family:inherit; }
  .btn svg { width:20px; height:20px; flex:none; }
  .btn-main { background:#E63946; color:#fff; box-shadow:0 8px 20px rgba(230,57,70,.30); }
  .btn-blue { background:#2563EB; color:#fff; }
  .btn-ghost { background:#F1F5F9; color:#0F172A; margin-top:8px; }
  .state { display:none; }
  .state.on { display:block; }
  .note { font-size:14px; color:#475569; line-height:1.5; margin:0 0 12px; }
  .ok { display:flex; gap:12px; align-items:center; }
  .ok .tick { width:40px; height:40px; border-radius:50%; background:#DCFCE7; color:#16A34A; display:flex; align-items:center; justify-content:center; flex:none; }
  .ok .tick svg { width:22px; height:22px; }
  .ok b { font-size:15px; }
  .warn { border-left:4px solid #F59E0B; }

  .tabs { display:flex; background:#F1F5F9; border-radius:12px; padding:4px; margin-bottom:14px; }
  .tab { flex:1; border:none; background:none; padding:9px 6px; border-radius:9px; font-size:14px; font-weight:700; color:#64748B; cursor:pointer; font-family:inherit; display:flex; align-items:center; justify-content:center; gap:6px; }
  .tab svg { width:16px; height:16px; }
  .tab.on { background:#fff; color:#0F172A; box-shadow:0 1px 4px rgba(15,23,42,.10); }
  .steps { list-style:none; margin:0; padding:0; display:none; }
  .steps.on { display:block; }
  .steps li { display:flex; gap:12px; align-items:flex-start; padding:10px 0; border-bottom:1px dashed #E2E8F0; font-size:14.5px; line-height:1.45; }
  .steps li:last-child { border-bottom:none; }
  .num { width:28px; height:28px; border-radius:50%; background:#0A2540; color:#fff; font-weight:800; font-size:14px; display:flex; align-items:center; justify-content:center; flex:none; }
  .steps .pic { margin-left:auto; flex:none; width:40px; height:40px; border-radius:10px; background:#F1F5F9; display:flex; align-items:center; justify-content:center; color:#334155; }
  .steps .pic svg { width:22px; height:22px; }
  .result { display:flex; gap:12px; align-items:center; background:#EFF6FF; border-radius:14px; padding:12px; margin-top:12px; font-size:14px; color:#1E3A8A; line-height:1.4; }
  .result img { width:44px; height:44px; border-radius:11px; flex:none; }

  .qr { display:flex; gap:16px; align-items:center; }
  .qr img, .qr svg { width:132px; height:132px; border-radius:12px; border:1px solid #E2E8F0; padding:6px; background:#fff; flex:none; }
  .qr p { margin:0; font-size:14px; color:#475569; line-height:1.5; }
  .qr .url { display:block; margin-top:8px; font-weight:700; color:#0F172A; word-break:break-all; }

  details { border-bottom:1px solid #F1F5F9; padding:12px 0; }
  details:last-child { border-bottom:none; padding-bottom:0; }
  summary { font-weight:700; font-size:14.5px; cursor:pointer; list-style:none; display:flex; justify-content:space-between; gap:10px; }
  summary::-webkit-details-marker { display:none; }
  summary::after { content:'+'; color:#94A3B8; font-size:18px; line-height:1; }
  details[open] summary::after { content:'−'; }
  details p { margin:8px 0 0; font-size:14px; color:#475569; line-height:1.5; }
  .foot { text-align:center; margin-top:16px; }
  .foot a { color:#2563EB; font-weight:600; font-size:14px; text-decoration:none; }
  .toast { position:fixed; left:50%; bottom:calc(24px + env(safe-area-inset-bottom, 0px)); transform:translateX(-50%) translateY(20px); background:#0F172A; color:#fff; padding:11px 16px; border-radius:12px; font-size:14px; opacity:0; transition:.2s; pointer-events:none; z-index:10; }
  .toast.on { opacity:1; transform:translateX(-50%) translateY(0); }
  @media (min-width: 700px) { .hero { padding-bottom:72px; } .hero h1 { font-size:30px; } }
</style>
</head>
<body>
<div class="hero">
  <div class="top">
    <span class="wordmark"><span class="wm-oil">Oil</span><span class="wm-book">Book</span></span>
    <a class="lang" href="/app?lang={{ other_lang }}">{{ T.lang_switch_short }}</a>
  </div>
  <img class="app-icon" src="/static/icons/icon-192.png" alt="OilBook">
  <h1>{{ T.inst_title }}</h1>
  <p>{{ T.inst_lead }}</p>
  <div class="chips">
    <span class="chip"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M17.6 9.48l1.84-3.18a.38.38 0 0 0-.66-.38l-1.86 3.22A11.4 11.4 0 0 0 12 8.1c-1.77 0-3.43.39-4.92 1.04L5.22 5.92a.38.38 0 0 0-.66.38L6.4 9.48A10.8 10.8 0 0 0 1 18h22a10.8 10.8 0 0 0-5.4-8.52zM7 15.25a1.25 1.25 0 1 1 0-2.5 1.25 1.25 0 0 1 0 2.5zm10 0a1.25 1.25 0 1 1 0-2.5 1.25 1.25 0 0 1 0 2.5z"/></svg>Android</span>
    <span class="chip"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M16.37 12.6c-.02-2.3 1.88-3.4 1.96-3.46a4.2 4.2 0 0 0-3.32-1.8c-1.4-.14-2.75.83-3.46.83-.72 0-1.82-.81-3-.79a4.43 4.43 0 0 0-3.74 2.28c-1.6 2.77-.41 6.86 1.14 9.1.76 1.1 1.66 2.33 2.85 2.29 1.14-.05 1.58-.74 2.96-.74 1.38 0 1.77.74 2.98.71 1.23-.02 2-1.11 2.75-2.22a9.6 9.6 0 0 0 1.25-2.57 3.97 3.97 0 0 1-2.37-3.63zM14.1 5.86A3.98 3.98 0 0 0 15.04 3a4.06 4.06 0 0 0-2.63 1.36 3.8 3.8 0 0 0-.96 2.76 3.36 3.36 0 0 0 2.65-1.26z"/></svg>iPhone</span>
    <span class="chip">{{ T.inst_chip_free }}</span>
  </div>
</div>

<div class="wrap">
  <!-- уже установлено -->
  <div class="card state" id="stInstalled">
    <div class="ok"><span class="tick"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></span><b>{{ T.inst_installed }}</b></div>
    <a class="btn btn-blue" href="/tg" style="margin-top:14px;">{{ T.inst_open }}</a>
  </div>

  <!-- Android Chrome: системная кнопка установки -->
  <div class="card state" id="stPrompt">
    <button class="btn btn-main" id="installBtn" type="button">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12M6.5 10L12 15.5 17.5 10M4 20h16"/></svg>
      <span>{{ T.inst_btn }}</span>
    </button>
  </div>

  <!-- только что установили -->
  <div class="card state" id="stDone">
    <div class="ok"><span class="tick"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></span><b>{{ T.inst_done }}</b></div>
  </div>

  <!-- открыто внутри Telegram и т.п. -->
  <div class="card warn state" id="stInApp">
    <h2>{{ T.inst_inapp_title }}</h2>
    <p class="note" id="inAppText"></p>
    <a class="btn btn-blue" id="openChromeBtn" href="#">{{ T.inst_open_chrome }}</a>
    <button class="btn btn-ghost" type="button" onclick="copyLink()">{{ T.inst_copy }}</button>
  </div>

  <!-- компьютер: QR-код -->
  <div class="card state" id="stDesktop">
    <h2>{{ T.inst_qr_title }}</h2>
    <div class="qr">
      {{ page_qr|safe }}
      <p>{{ T.inst_qr_text }}<span class="url">{{ page_url_short }}</span></p>
    </div>
  </div>

  <div class="card" id="howCard">
    <h2>{{ T.inst_how }}</h2>
    <div class="tabs">
      <button class="tab" type="button" data-os="android" onclick="pickOs('android')"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M17.6 9.48l1.84-3.18a.38.38 0 0 0-.66-.38l-1.86 3.22A11.4 11.4 0 0 0 12 8.1c-1.77 0-3.43.39-4.92 1.04L5.22 5.92a.38.38 0 0 0-.66.38L6.4 9.48A10.8 10.8 0 0 0 1 18h22a10.8 10.8 0 0 0-5.4-8.52zM7 15.25a1.25 1.25 0 1 1 0-2.5 1.25 1.25 0 0 1 0 2.5zm10 0a1.25 1.25 0 1 1 0-2.5 1.25 1.25 0 0 1 0 2.5z"/></svg>Android</button>
      <button class="tab" type="button" data-os="ios" onclick="pickOs('ios')"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M16.37 12.6c-.02-2.3 1.88-3.4 1.96-3.46a4.2 4.2 0 0 0-3.32-1.8c-1.4-.14-2.75.83-3.46.83-.72 0-1.82-.81-3-.79a4.43 4.43 0 0 0-3.74 2.28c-1.6 2.77-.41 6.86 1.14 9.1.76 1.1 1.66 2.33 2.85 2.29 1.14-.05 1.58-.74 2.96-.74 1.38 0 1.77.74 2.98.71 1.23-.02 2-1.11 2.75-2.22a9.6 9.6 0 0 0 1.25-2.57 3.97 3.97 0 0 1-2.37-3.63zM14.1 5.86A3.98 3.98 0 0 0 15.04 3a4.06 4.06 0 0 0-2.63 1.36 3.8 3.8 0 0 0-.96 2.76 3.36 3.36 0 0 0 2.65-1.26z"/></svg>iPhone</button>
    </div>
    <ol class="steps" id="steps-android">
      <li><span class="num">1</span><span>{{ T.inst_a1|safe }}</span><span class="pic"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="#EA4335"/><path d="M12 2a10 10 0 0 1 8.66 5H12a5 5 0 0 0-4.33 2.5L3.34 7A10 10 0 0 1 12 2z" fill="#EA4335"/><path d="M20.66 7A10 10 0 0 1 12 22l4.33-7.5A5 5 0 0 0 17 12a5 5 0 0 0-.67-2.5z" fill="#FBBC05"/><path d="M12 22A10 10 0 0 1 3.34 7l4.33 7.5A5 5 0 0 0 12 17a5 5 0 0 0 4.33-2.5z" fill="#34A853"/><circle cx="12" cy="12" r="4" fill="#4285F4" stroke="#fff" stroke-width="1.6"/></svg></span></li>
      <li><span class="num">2</span><span>{{ T.inst_a2|safe }}</span><span class="pic"><svg viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="5" r="2.2"/><circle cx="12" cy="12" r="2.2"/><circle cx="12" cy="19" r="2.2"/></svg></span></li>
      <li><span class="num">3</span><span>{{ T.inst_a3|safe }}</span><span class="pic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="2.5" width="12" height="19" rx="2.5"/><path d="M12 7.5v7M9 11.5l3 3 3-3"/></svg></span></li>
    </ol>
    <ol class="steps" id="steps-ios">
      <li><span class="num">1</span><span>{{ T.inst_i1|safe }}</span><span class="pic"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="#1E90FF"/><circle cx="12" cy="12" r="8.4" fill="none" stroke="#fff" stroke-width=".8" stroke-dasharray="1 2"/><path d="M15.8 8.2l-5.2 2.4-2.4 5.2 5.2-2.4z" fill="#fff"/><path d="M15.8 8.2l-2.4 5.2-2.8-2.8z" fill="#FF3B30"/></svg></span></li>
      <li><span class="num">2</span><span>{{ T.inst_i2|safe }}</span><span class="pic"><svg viewBox="0 0 24 24" fill="none" stroke="#1E90FF" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 9H6.5A1.5 1.5 0 0 0 5 10.5v9A1.5 1.5 0 0 0 6.5 21h11a1.5 1.5 0 0 0 1.5-1.5v-9A1.5 1.5 0 0 0 17.5 9H16"/><path d="M12 14V2.5M8.5 6L12 2.5 15.5 6"/></svg></span></li>
      <li><span class="num">3</span><span>{{ T.inst_i3|safe }}</span><span class="pic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="3.5" width="17" height="17" rx="4"/><path d="M12 8v8M8 12h8"/></svg></span></li>
    </ol>
    <div class="result"><img src="/static/icons/icon-192.png" alt=""><span>{{ T.inst_result }}</span></div>
  </div>

  <div class="card">
    <button class="btn btn-ghost" type="button" style="margin-top:0;" onclick="shareLink()">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.5 3.5L10.5 14.5M21.5 3.5l-7 18-4-7-7-4z"/></svg>
      <span>{{ T.inst_share }}</span>
    </button>
  </div>

  <div class="card">
    <details><summary>{{ T.inst_faq1_q }}</summary><p>{{ T.inst_faq1_a }}</p></details>
    <details><summary>{{ T.inst_faq2_q }}</summary><p>{{ T.inst_faq2_a }}</p></details>
  </div>

  <div class="foot"><a href="/login?lang={{ lang }}">{{ T.inst_login }} →</a></div>
</div>
<div class="toast" id="toast"></div>

<script>
  const L = {{ js_texts|tojson }};
  const PAGE_URL = {{ page_url|tojson }};
  const ua = navigator.userAgent || '';
  const isIOS = /iPhone|iPad|iPod/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const isAndroid = ua.indexOf('Android') !== -1;
  const isMobile = isIOS || isAndroid;
  const standalone = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
  // встроенные браузеры (Telegram, Instagram, Facebook, WebView) — из них установить нельзя
  const inApp = ['Telegram', 'FBAN', 'FBAV', 'Instagram', '; wv)'].some(s => ua.indexOf(s) !== -1);
  // на iPhone ставится только из Safari
  const iosOther = isIOS && ['CriOS', 'FxiOS', 'EdgiOS', 'OPiOS', 'YaBrowser', 'GSA'].some(s => ua.indexOf(s) !== -1);

  function show(id) {
    ['stInstalled', 'stPrompt', 'stDone', 'stInApp', 'stDesktop'].forEach(x => document.getElementById(x).classList.toggle('on', x === id));
  }
  function pickOs(os) {
    document.querySelectorAll('.tab').forEach(t => t.classList.toggle('on', t.dataset.os === os));
    document.getElementById('steps-android').classList.toggle('on', os === 'android');
    document.getElementById('steps-ios').classList.toggle('on', os === 'ios');
  }
  function toast(text) {
    const el = document.getElementById('toast');
    el.textContent = text;
    el.classList.add('on');
    setTimeout(() => el.classList.remove('on'), 2200);
  }
  async function copyLink() {
    try { await navigator.clipboard.writeText(PAGE_URL); toast(L.copied); }
    catch (e) { window.prompt(L.copy, PAGE_URL); }
  }
  async function shareLink() {
    if (navigator.share) {
      try { await navigator.share({ title: L.title, text: L.share_text, url: PAGE_URL }); return; }
      catch (e) { if (e && e.name === 'AbortError') return; }
    }
    copyLink();
  }

  pickOs(isIOS ? 'ios' : 'android');

  if (standalone) {
    show('stInstalled');
  } else if (inApp || iosOther) {
    document.getElementById('inAppText').textContent = isIOS ? L.inapp_ios : L.inapp_android;
    const chrome = document.getElementById('openChromeBtn');
    if (isAndroid) {
      const u = new URL(PAGE_URL);
      chrome.href = 'intent://' + u.host + u.pathname + u.search + '#Intent;scheme=https;package=com.android.chrome;end';
    } else {
      chrome.style.display = 'none';
    }
    show('stInApp');
  } else if (!isMobile) {
    show('stDesktop');
  }

  // Android Chrome сам предлагает установку — показываем большую кнопку
  let deferred = null;
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferred = e;
    if (!standalone && !inApp) show('stPrompt');
  });
  document.getElementById('installBtn').addEventListener('click', async () => {
    if (!deferred) return;
    deferred.prompt();
    try {
      const choice = await deferred.userChoice;
      if (choice && choice.outcome === 'accepted') show('stDone');
    } catch (e) {}
    deferred = null;
  });
  window.addEventListener('appinstalled', () => show('stDone'));
</script>
</body>
</html>
"""


# Политика конфиденциальности: публичная страница (нужна по закону о
# персональных данных и для подключения Google Диска к резервным копиям).
PRIVACY_TEXT = {
    "ru": ("Политика конфиденциальности OilBook", [
        ("Кто мы", "OilBook — сервис учёта для пунктов замены масла: клиенты, автомобили, замены, склад, напоминания."),
        ("Какие данные храним", "Данные точки (название, адрес, телефон, логин), данные клиентов точки, которые вносит сама точка (гос. номер, телефон, имя, пробег, история обслуживания), и Telegram ID клиентов, подписавшихся на напоминания."),
        ("Зачем", "Только для работы сервиса: учёт обслуживания, статистика точки и напоминания клиентам о следующей замене. Мы не продаём и не передаём данные третьим лицам для рекламы."),
        ("Кто видит данные", "Каждая точка видит только свои данные. Доступ администратора сервиса используется только для поддержки и восстановления."),
        ("Резервные копии", "Ежедневные копии базы шифруются паролем (AES-256) и хранятся в Telegram и Google Диске владельца сервиса не дольше 30 дней. Приложение имеет доступ только к созданным им файлам на Диске."),
        ("Ваши права", "Точка может изменить или удалить данные клиента в панели. Клиент может отписаться от напоминаний в боте или попросить точку удалить его данные."),
        ("Контакты", "Вопросы о данных: напишите в Telegram-бот OilBook или администратору сервиса."),
    ]),
    "uz": ("OilBook maxfiylik siyosati", [
        ("Biz kimmiz", "OilBook — moy almashtirish shoxobchalari uchun hisob xizmati: mijozlar, avtomobillar, almashtirishlar, ombor, eslatmalar."),
        ("Qanday ma'lumotlar saqlanadi", "Shoxobcha ma'lumotlari (nomi, manzili, telefoni, logini), shoxobcha o'zi kiritgan mijozlar ma'lumotlari (davlat raqami, telefon, ism, probeg, xizmat tarixi) va eslatmalarga obuna bo'lgan mijozlarning Telegram ID raqami."),
        ("Nima uchun", "Faqat xizmat ishlashi uchun: xizmat hisobi, shoxobcha statistikasi va mijozlarga keyingi almashtirish haqida eslatma. Ma'lumotlar reklama uchun sotilmaydi va uchinchi shaxslarga berilmaydi."),
        ("Ma'lumotlarni kim ko'radi", "Har bir shoxobcha faqat o'z ma'lumotlarini ko'radi. Xizmat administratori kirishidan faqat yordam va tiklash uchun foydalaniladi."),
        ("Zaxira nusxalar", "Bazaning kunlik nusxalari parol bilan shifrlanadi (AES-256) va xizmat egasining Telegram va Google Diskida 30 kundan ko'p saqlanmaydi. Ilova Diskda faqat o'zi yaratgan fayllarga kira oladi."),
        ("Sizning huquqlaringiz", "Shoxobcha panelda mijoz ma'lumotlarini o'zgartirishi yoki o'chirishi mumkin. Mijoz botda eslatmalardan voz kechishi yoki shoxobchadan ma'lumotlarini o'chirishni so'rashi mumkin."),
        ("Aloqa", "Ma'lumotlar bo'yicha savollar: OilBook Telegram-botiga yoki xizmat administratoriga yozing."),
    ]),
}

PRIVACY_PAGE = """<!doctype html>
<html lang="{{ lang }}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }}</title>
<style>
body{margin:0;background:#f5f6f8;color:#1d2330;font:16px/1.6 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:760px;margin:0 auto;padding:32px 16px 48px}
h1{font-size:26px;line-height:1.25;margin:0 0 8px}
h2{font-size:18px;margin:24px 0 4px}
p{margin:0}
.lang{margin-bottom:20px;font-size:14px}.lang a{color:#2563eb}
</style></head><body><main>
<div class="lang"><a href="?lang=ru">Русский</a> · <a href="?lang=uz">O'zbekcha</a></div>
<h1>{{ title }}</h1>
{% for h, p in sections %}<h2>{{ h }}</h2><p>{{ p }}</p>{% endfor %}
</main></body></html>"""


@app.route("/privacy")
def privacy_page():
    lang = request.args.get("lang")
    if lang not in ("ru", "uz"):
        lang = "ru"
    title, sections = PRIVACY_TEXT[lang]
    return render_template_string(PRIVACY_PAGE, lang=lang, title=title, sections=sections)


@app.route("/app")
@app.route("/install")
def app_install_page():
    """Публичная страница установки приложения (без входа)."""
    lang = request.args.get("lang")
    if lang not in ("ru", "uz"):
        al = (request.headers.get("Accept-Language") or "").lower()
        lang = "uz" if al.startswith("uz") else "ru"
    T = i18n.get_texts(lang)
    origin = (PUBLIC_URL or request.host_url).rstrip("/")
    page_url = f"{origin}/app" + ("?lang=uz" if lang == "uz" else "")
    js_texts = {
        "title": T["inst_title"], "copied": T["inst_copied"], "copy": T["inst_copy"],
        "inapp_ios": T["inst_inapp_ios"], "inapp_android": T["inst_inapp_android"],
        "share_text": T["inst_share_text"],
    }
    return render_template_string(
        APP_PAGE, T=T, lang=lang, other_lang="uz" if lang == "ru" else "ru",
        page_url=page_url, page_url_short=page_url.split("://", 1)[-1],
        page_origin=origin, js_texts=js_texts, page_qr=carhist.qr_svg(page_url),
    )


# ---------- Справка (раздел «Справка» / «Yordam») ----------
# Общие куски для панели точки и для /admin/help. Статьи — в help_content.py.
from panel_template import HELP_CSS  # noqa: E402  (сам текст — в panel_template.py)

from panel_template import HELP_VIEW  # noqa: E402  (сам текст — в panel_template.py)

from panel_template import HELP_JS  # noqa: E402  (сам текст — в panel_template.py)

from panel_template import PAGE  # noqa: E402  (сам текст — в panel_template.py)

from panel_template import MODAL_AND_SCRIPT  # noqa: E402  (сам текст — в panel_template.py)

from panel_template import NET_GUARD_JS  # noqa: E402  (сам текст — в panel_template.py)

_SW_SNIPPET = "<script>\nif ('serviceWorker' in navigator) {"



# Сканер госномера камерой телефона (распознавание прямо в браузере)
from panel_template import PLATE_DECODE_JS  # noqa: E402  (сам текст — в panel_template.py)


from panel_template import PLATE_SCAN_HTML  # noqa: E402  (сам текст — в panel_template.py)

PAGE = PAGE + MODAL_AND_SCRIPT
import wh_hub_ui  # noqa: E402  (склад: Обзор / Движение / Ревизия / приёмка — вставки в панель)
for _wh_mark, _wh_html in (("<!--__WH_HUB_TOP__-->", wh_hub_ui.TOP_HTML), ("<!--__WH_HUB_VIEWS__-->", wh_hub_ui.VIEWS_HTML + "<!--__PRICES_VIEW__--><!--__WH_NET_VIEWS__-->"),
                           ("<!--__WH_HUB_NOTICE__-->", wh_hub_ui.NOTICE_HTML)):
    assert PAGE.count(_wh_mark) == 1, _wh_mark
    PAGE = PAGE.replace(_wh_mark, _wh_html, 1)
import wh_net_ui  # noqa: E402  (новый «Склад»: товары всех точек и «Филиалы», переключатель warehouse_v2)
PAGE = PAGE.replace("<!--__WH_NET_VIEWS__-->", wh_net_ui.VIEWS_HTML, 1)
PAGE = PAGE.replace("</body>", wh_hub_ui.MODALS_HTML + wh_hub_ui.CSS + wh_net_ui.CSS
                    + wh_hub_ui.JS + wh_net_ui.JS + "</body>", 1)
import prices_ui  # noqa: E402  (экран «Цены» и смена цены нажатием)
PAGE = PAGE.replace("<!--__PRICES_VIEW__-->", prices_ui.VIEW_HTML, 1)
PAGE = PAGE.replace("<!--__PRICES_SEG__-->", prices_ui.SEG_HTML, 1)
PAGE = PAGE.replace("</body>", prices_ui.MODALS_HTML + prices_ui.CSS + prices_ui.JS + "</body>", 1)
import supplier_ui  # noqa: E402  (карточка фирмы: возврат, график, долг в $)
PAGE = PAGE.replace("</body>", supplier_ui.MODALS_HTML + supplier_ui.CSS + supplier_ui.JS + "</body>", 1)
PAGE = PAGE.replace("</body>", HELP_JS + "</body>", 1)
from panel_template import VIN_SCAN_HTML  # noqa: E402  (сам текст — в panel_template.py)

_ps_i = PAGE.rfind("</body>")
PLATE_SCAN_HTML = PLATE_SCAN_HTML.replace("/*__PLATE_DECODE_JS__*/", PLATE_DECODE_JS)
PAGE = PAGE[:_ps_i] + PLATE_SCAN_HTML + VIN_SCAN_HTML + PAGE[_ps_i:]
assert PAGE.count(_SW_SNIPPET) == 1
PAGE = PAGE.replace(_SW_SNIPPET, NET_GUARD_JS + _SW_SNIPPET, 1)


KNOWN_COOKIE = "ob_known"  # «в этом браузере уже входили в OilBook»


def welcome_for_guests(view):
    """Главный адрес сайта для нового человека — рекламная страница /welcome
    (воронка из Instagram), а не форма входа. Кто уже пользуется OilBook,
    попадает как раньше: вошедший — в панель, а тот, у кого вход истёк, — на
    страницу входа (его браузер помечен после первого входа)."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        logged_in = session.get("role") in ("shop", "branch", "admin") and session.get("shop_id")
        if not logged_in and not request.cookies.get(KNOWN_COOKIE):
            qs = request.query_string.decode("utf-8", "ignore")
            return redirect("/welcome" + ("?" + qs if qs else ""))
        resp = make_response(view(*args, **kwargs))
        if logged_in and not request.cookies.get(KNOWN_COOKIE) and resp.status_code < 400:
            resp.set_cookie(KNOWN_COOKIE, "1", max_age=2 * 365 * 24 * 3600, samesite="Lax",
                            secure=request.is_secure, httponly=True)
        return resp
    return wrapped


def _draft_owner() -> str:
    """Чей это телефонный черновик/очередь замен: точка + логин."""
    return f"{g.shop_id}_{session.get('username') or ''}"


@app.route("/")
@welcome_for_guests
@login_required
def index():
    import json as _json
    shop = db.get_shop(g.shop_id)
    _has_staff = (not g.is_employee) and bool(db.list_shop_employees(g.shop_id))
    _ff = features.for_shop(shop)
    # подсказки «С чего начать»: владельцу новой точки (не сотруднику и не
    # посетителю общего демо с сайта; пробная бета-точка их видит — для проверки)
    _tips_on = bool(_ff.get("start_tips") and shop and not g.is_employee and not getattr(g, "demo", False))
    _guide = db.start_guide_steps(shop) if (_tips_on and _ff["start_guide"]) else None
    html = render_template_string(
        PAGE, brands=CAR_BRANDS, car_models=CAR_MODELS, service_types=SERVICE_TYPES,
        shop_name=session.get("shop_name") or "Замена масла",
        T=g.T, lang=g.lang, t_json=_json.dumps(g.T, ensure_ascii=False), bot_username=BOT_USERNAME,
        sms_enabled=bool(shop.get("sms_enabled")) if shop else False,
        eskiz_email=(shop.get("eskiz_email") or "") if shop else "",
        warehouse_enabled=bool(shop.get("warehouse_enabled")) if shop else False,
        store_enabled=_store_on(shop),
        dirs=db.shop_dirs(shop),
        sale_on=bool(shop and shop.get("warehouse_enabled") and any(db.shop_dirs(shop).values())),
        is_employee=g.is_employee,
        has_staff=_has_staff,
        team_on=g.is_employee or _has_staff or ((not g.is_branch) and bool(db.get_branches(g.shop_id))),
        my_employee_id=g.employee_id or 0,
        is_branch=g.is_branch,
        usd_rate=_effective_usd_rate(shop),
        usd_rate_own=shop.get("usd_rate") if shop else None,
        usd_rate_head=_head_usd_rate(shop),
        draft_owner=_draft_owner(),
        sub_banner=_sub_banner(shop),
        sub_ro=_sub_ro_ctx(),
        is_sub_owner=_is_sub_owner(),
        a3d=_ff["design_a3d"],
        a3d_v=A3D_CSS_V,
        home_on=_ff["design_a3d"] or _ff["home_widgets"],
        steps_on=_ff["add_steps"],
        freq_in_search=_ff["freq_in_search"],
        receipt_print=_ff["receipt_print"],
        car_sticker=_ff["car_sticker"],
        supplier_v2=_ff["supplier_v2"] and not g.is_employee and not g.is_branch,
        supplier_look=_ff["supplier_look"] and _ff["supplier_v2"] and not g.is_employee and not g.is_branch,
        stock_values=_ff["stock_values"] and not g.is_employee and not g.is_branch,
        price_edit=not g.is_employee and prices.may_edit(g.shop_id),
        wh_v2=bool(_ff["warehouse_v2"] and shop and shop.get("warehouse_enabled") and not g.is_employee),
        bonus_items=_ff["bonus_items"],
        winback_on=_ff["winback"] and not g.is_employee,
        net_v2=_ff["net_stats_v2"] and not g.is_employee and not g.is_branch,
        demo_tg=(demo_routes.TELEGRAM_CONTACT if (shop and shop.get("is_demo")) else ""),
        demo_session=bool(getattr(g, "demo", False)),
        demo_back=bool(session.get("demo") and session.get("back")),
        quick_sale=_ff["add_steps"] and bool(shop and shop.get("warehouse_enabled")),
        tips_on=_tips_on,
        tips_show=_tips_on and bool(shop.get("start_tips")) and not (_guide and all(x["done"] for x in _guide)),
        guide=_guide,
        guide_done=sum(1 for x in _guide or [] if x["done"]),
        guide_video=_intro_video() if _guide else "",
        tips_tg=demo_routes.TELEGRAM_CONTACT,
        **_help_context(shop),
    )
    resp = make_response(html)
    # по этому заголовку телефон понимает, что это панель, и хранит её копию —
    # чтобы открыть «Замену» без интернета
    resp.headers["X-OB-Panel"] = "1"
    return resp


def _intro_video() -> str:
    url = (db.get_platform_settings().get("intro_video_url") or "").strip()
    return url if url.startswith("https://") else "https://youtu.be/4p436_6TxIM"


@app.route("/api/start_guide")
@login_required
def api_start_guide():
    if g.is_employee:
        return jsonify({"ok": False}), 403
    return jsonify({"ok": True, "steps": db.start_guide_steps(db.get_shop(g.shop_id))})


@app.route("/api/start_tips/done", methods=["POST"])
@login_required
@readonly_ok
def api_start_tips_done():
    """«Tushunarli» — подсказки «С чего начать» больше не всплывают сверху
    (открыть их снова можно в «Yordam»)."""
    if g.is_employee:
        return jsonify({"ok": False}), 403
    db.set_start_tips(g.shop_id, False)
    return jsonify({"ok": True})


def _support_contact():
    """Контакт поддержки из настроек подписки: текст и ссылка (Telegram / телефон)."""
    try:
        c = (db.get_platform_settings().get("support_contact") or "").strip()
    except Exception:
        return "", ""
    if not c:
        return "", ""
    if c.startswith("@") and len(c) > 1:
        return c, "https://t.me/" + c[1:]
    if c.startswith("https://") or c.startswith("http://"):
        return c, c
    digits = re.sub(r"[^0-9+]", "", c)
    return c, ("tel:" + digits if len(digits) >= 7 else "")


def _help_context(shop) -> dict:
    """Справка под роль: главная (есть филиалы), самостоятельная, филиал, сотрудник."""
    has_branches = False
    if not g.is_employee and not g.is_branch:
        try:
            has_branches = bool(db.get_branches(g.shop_id))
        except Exception:
            has_branches = False
    role = help_content.detect_role(g.is_employee, g.is_branch, has_branches)
    support, support_url = _support_contact()
    return dict(
        help_sections=help_content.build(
            g.lang, role,
            warehouse=bool(shop.get("warehouse_enabled")) if shop else False,
            sms=bool(shop.get("sms_enabled")) if shop else False),
        help_role=help_content.role_name(g.lang, role),
        help_support=support, help_support_url=support_url,
    )


# ---------- Обучение: курс для пунктов замены масла ----------
# Уроки — готовые страницы в папке course/ (только для вошедших в панель).
# Сотрудник (мастер) видит модули 1–7, владелец точки и филиал — все 12.
COURSE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "course")
COURSE_MODULES = [
    (1, "Moy almashtirish shoxobchasi qanday daromad qiladi", 40),
    (2, "Moy: qovushqoqlik, standartlar, tanlash", 50),
    (3, "Filtrlar va texnik suyuqliklar", 45),
    (4, "Mashinaga moy va filtr tanlash", 45),
    (5, "Moy almashtirish texnologiyasi", 45),
    (6, "Mijozni kutib olish va kuzatib qo\u02bbyish", 40),
    (7, "Majburlamasdan qo\u02bbshimcha sotish", 40),
    (8, "Mijozlar bazasi va qayta tashriflar", 45),
    (9, "Ombor va xaridlar", 45),
    (10, "Shoxobcha pullari", 50),
    (11, "Jamoa: ustalarni yollash va rivojlantirish", 45),
    (12, "Shoxobchani reklama qilish", 45),
]
COURSE_EMPLOYEE_MAX = 7
# Бонус-урок (доступен всем, вне основной карты): электромобили и гибриды.
COURSE_BONUS = (13, "Elektromobil reduktorlari uchun moylar", 195)
COURSE_BONUS_FILE = "bonus-ev.html"


def _course_max() -> int:
    return COURSE_EMPLOYEE_MAX if g.is_employee else len(COURSE_MODULES)


COURSE_FREE_MODULES = 1  # сколько первых модулей открыты всем (для пробы)


def _course_locked() -> bool:
    """Курс (кроме первых модулей) закрыт: новая точка ещё не получила его в
    подарок с годовой подпиской или «Безлимитом». Считается раз на запрос."""
    if not hasattr(g, "_course_locked"):
        try:
            # в пробный период открыто всё, в том числе обучение
            g._course_locked = (not db.trial_active(g.shop_id)) and bool(db.course_access(g.shop_id)["locked"])
        except Exception:
            g._course_locked = False
    return g._course_locked


def _course_allowed(n: int) -> bool:
    if _course_locked():
        return 1 <= n <= min(COURSE_FREE_MODULES, _course_max())
    return 1 <= n <= _course_max() or n == COURSE_BONUS[0]


# Дизайн «Dala» (DESIGN.md): уроки написаны в старой сине-голубой палитре.
# Перекрашиваем их на лету (жёсткие цвета в CSS/SVG) и снижаем жирность
# шрифта; остальное делает общий static/course/dala.css.
_DALA_COLORS = {
    "#1463E6": "#8052FF", "#1F8BEA": "#8052FF", "#1FB5F2": "#A98BFF", "#0A2A5E": "#34343E",
    "#15A35B": "#2FBF9F", "#F2A20C": "#FFB829", "#E5484D": "#FF6B6B", "#9DB4D6": "#55555F",
    "#0A2350": "#FFFFFF", "#6B7F9E": "#9A9A9A", "#3E5479": "#BDBDBD", "#E8F0FC": "#FFFFFF",
    "#B9C9E2": "#BDBDBD", "#8CA0C0": "#9A9A9A", "#22396A": "#2A2A32", "#16305F": "#18181E",
    "#11234A": "#0C0C10", "#0A1730": "#000000", "#E3EEFD": "#18181E", "#D9E4F2": "#2A2A32",
    "#EEF4FB": "#000000",
}
_DALA_COLOR_RE = re.compile("|".join(_DALA_COLORS), re.I)
_DALA_WEIGHT = {"900": "400", "800": "500", "700": "500"}
_DALA_WEIGHT_RE = re.compile(r"font-weight:\s*(900|800|700)")
_DALA_HEAD = ('<link rel="preconnect" href="https://fonts.googleapis.com">'
              '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
              '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@200;300;400;500;600&display=swap">'
              '<link rel="stylesheet" href="/static/course/dala.css?v=2">')
_DALA_SCRIPT = '<script src="/static/course/dala-fx.js?v=5" defer></script>'


def _dala_lesson(html: str) -> str:
    html = _DALA_COLOR_RE.sub(lambda m: _DALA_COLORS[m.group(0).upper()], html)
    html = _DALA_WEIGHT_RE.sub(lambda m: "font-weight:" + _DALA_WEIGHT[m.group(1)], html)
    html = html.replace("<body>", '<body class="ob-les">', 1)
    return html


def _course_user_key() -> str:
    if g.is_employee:
        return "emp:" + (session.get("username") or "")
    return "owner"


_COURSE_HOOK = """<script>
(function () {
  var M = %d, MAX = %d, L = %s;
  function post(ev, score) {
    try {
      fetch('/api/course/progress', { method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ module: M, event: ev, score: score }) });
    } catch (e) {}
  }
  post('open');
  try {
    var orig = Storage.prototype.setItem;
    Storage.prototype.setItem = function (k, v) {
      orig.apply(this, arguments);
      try { if (String(k).slice(-5) === '-quiz') post('quiz', parseInt(v, 10)); } catch (e) {}
    };
  } catch (e) {}
  function fix() {
    var bar = document.querySelector('.bar-in');
    if (bar && !document.getElementById('obBack')) {
      var a = document.createElement('a');
      a.id = 'obBack'; a.href = '/?tab=course';
      a.textContent = '\u2190 ' + L.back;
      a.setAttribute('style', 'margin-left:auto;flex:none;font-weight:800;font-size:14px;color:#fff;background:#1463E6;text-decoration:none;border-radius:10px;padding:8px 12px');
      bar.appendChild(a);
    }
    var brand = document.querySelector('.bar .brand');
    if (brand) brand.setAttribute('href', '/?tab=course');
    var next = document.querySelector('.done-card a.btn');
    if (next) {
      if (M < MAX) { next.href = '/course/' + (M + 1); next.textContent = L.next + ' \u2192'; }
      else { next.href = '/?tab=course'; next.textContent = L.map; }
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fix); else fix();
})();
</script>"""

# Бонус-урок — самостоятельное мини-приложение со своим тестом: результат
# итогового теста (из его localStorage) пересчитываем в баллы из 10.
_COURSE_BONUS_HOOK = """<script>
(function () {
  var M = %d, L10 = %s, KEY = 'ev-oil-course-uz-v1', sent = null;
  function report() {
    try {
      var s = JSON.parse(localStorage.getItem(KEY) || '{}'), done = s.done || {};
      var fin = (window.L || []).filter(function (l) { return l.final; })[0];
      if (!fin || done[fin.id] == null) return;
      var score = Math.round(done[fin.id] * 10 / fin.quiz.length);
      if (score === sent) return;
      sent = score;
      fetch('/api/course/progress', { method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ module: M, event: 'quiz', score: score }) });
    } catch (e) {}
  }
  try {
    fetch('/api/course/progress', { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ module: M, event: 'open' }) });
    var orig = Storage.prototype.setItem;
    Storage.prototype.setItem = function (k, v) { orig.apply(this, arguments); if (k === KEY) report(); };
  } catch (e) {}
  function fix() {
    var bar = document.querySelector('.topbar-in');
    if (bar && !document.getElementById('obBackEv')) {
      var a = document.createElement('a');
      a.id = 'obBackEv'; a.href = '/?tab=course'; a.textContent = '\\u2190 ' + L10.back;
      var menu = document.getElementById('menuBtn');
      bar.insertBefore(a, menu || null);
    }
    report();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fix); else fix();
})();
</script>"""


def _inject(html: str, head: str, tail: str) -> str:
    i = html.find("</head>")
    html = html[:i] + head + html[i:] if i != -1 else head + html
    i = html.rfind("</body>")
    return html[:i] + tail + html[i:] if i != -1 else html + tail


@app.route("/course/<int:n>")
@login_required
def course_page(n):
    if not _course_allowed(n):
        return redirect("/?tab=course")
    bonus = n == COURSE_BONUS[0]
    path = os.path.join(COURSE_DIR, COURSE_BONUS_FILE if bonus else "modul-%d.html" % n)
    if not os.path.isfile(path):
        return redirect("/?tab=course")
    with open(path, encoding="utf-8") as f:
        html = f.read()
    if bonus:
        hook = _COURSE_BONUS_HOOK % (n, json.dumps({"back": g.T["tab_course"]}))
    else:
        html = _dala_lesson(html)
        labels = json.dumps({"back": g.T["tab_course"], "next": g.T["course_next"], "map": g.T["course_to_map"]})
        hook = _COURSE_HOOK % (n, _course_max(), labels)
    html = _inject(html, _DALA_HEAD, _DALA_SCRIPT + hook)
    return Response(html, mimetype="text/html")


@app.route("/api/course")
@login_required
def api_course():
    prog = db.course_progress(g.shop_id, _course_user_key())
    mods = []
    for n, title, mins in COURSE_MODULES[:_course_max()]:
        p = prog.get(n) or {}
        mods.append({"n": n, "title": title, "mins": mins, "opened": bool(p.get("opened")),
                     "best": p.get("best"), "passed": bool(p.get("passed")), "locked": not _course_allowed(n)})
    n, title, mins = COURSE_BONUS
    p = prog.get(n) or {}
    bonus = {"n": n, "title": title, "mins": mins, "opened": bool(p.get("opened")),
             "best": p.get("best"), "passed": bool(p.get("passed")), "locked": not _course_allowed(n)}
    # закрыт — показываем, как открыть: владелец — кнопкой на подписку,
    # филиал и сотрудник — подсказкой (платит владелец главной точки)
    gate = {"locked": _course_locked(), "owner": _is_sub_owner(), "months": db.COURSE_GIFT_MONTHS}
    return jsonify({"ok": True, "modules": mods, "bonus": bonus, "gate": gate})


@app.route("/api/course/progress", methods=["POST"])
@login_required
@readonly_ok
def api_course_progress():
    data = request.get_json(silent=True) or {}
    try:
        n = int(data.get("module"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "module"}), 400
    if not _course_allowed(n):
        return jsonify({"ok": False, "error": "module"}), 403
    event = data.get("event")
    score = None
    if event == "quiz":
        try:
            score = int(data.get("score"))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "score"}), 400
        if score < 0 or score > 10:
            return jsonify({"ok": False, "error": "score"}), 400
    elif event != "open":
        return jsonify({"ok": False, "error": "event"}), 400
    db.course_mark(g.shop_id, _course_user_key(), n, event, score)
    return jsonify({"ok": True})


@app.route("/api/set_language", methods=["POST"])
@login_required
@readonly_ok
def api_set_language():
    data = request.get_json(force=True)
    lang = data.get("language")
    if lang not in ("ru", "uz"):
        return jsonify({"ok": False, "error": "invalid language"}), 400
    if g.demo:  # общий демо-аккаунт: язык — только у этого посетителя
        session["lang"] = lang
        return jsonify({"ok": True})
    db.set_shop_language(g.shop_id, lang)
    return jsonify({"ok": True})


def _head_usd_rate(shop):
    """Курс доллара главной точки — для филиала, если он не задал свой."""
    if shop and shop.get("role") == "branch" and shop.get("parent_shop_id"):
        parent = db.get_shop(shop["parent_shop_id"])
        return parent.get("usd_rate") if parent else None
    return None


def _effective_usd_rate(shop):
    """Единый курс сети: у филиала действует курс главной точки (свой — только
    если у главной курс ещё не задан)."""
    if not shop:
        return None
    return _head_usd_rate(shop) or shop.get("usd_rate")


def _usd_head_id():
    """Чей курс меняем: главная/самостоятельная точка — свой; филиал не меняет."""
    return None if g.is_branch or g.is_employee else g.shop_id


@app.route("/api/usd_rate", methods=["GET"])
@login_required
@employee_blocked
def api_get_usd_rate():
    """Раздел «Курс доллара»: текущий курс сети и история изменений."""
    shop = db.get_shop(g.shop_id)
    hist = db.get_usd_rate_history(g.shop_id)
    if g.is_branch:
        for h in hist:
            h.pop("reval_amount", None)
            h.pop("usd_products", None)
    return jsonify({"ok": True, "rate": _effective_usd_rate(shop), "can_edit": _usd_head_id() is not None,
                    "history": hist})


@app.route("/api/usd_rate", methods=["POST"])
@login_required
@employee_blocked
def api_set_usd_rate():
    """Новый курс доллара — для всей сети (главная + филиалы). Задаёт только
    главная или самостоятельная точка. Долларовые товары переоцениваются,
    в ответе — предложения поднять цены продажи."""
    head = _usd_head_id()
    if head is None:
        return jsonify({"ok": False, "error": "курс задаёт главная точка"}), 403
    data = request.get_json(force=True) or {}
    try:
        rate = float(data.get("rate"))
        if not (0 < rate < 1_000_000):
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "укажите положительное число"}), 400
    res = db.set_network_usd_rate(head, rate)
    res.update({"ok": True, "effective": rate, "history": db.get_usd_rate_history(head)})
    return jsonify(res)


@app.route("/api/usd_rate/apply_prices", methods=["POST"])
@login_required
@profit_blocked
def api_usd_apply_prices():
    data = request.get_json(force=True) or {}
    n = db.apply_price_suggestions(g.shop_id, data.get("items") or [])
    return jsonify({"ok": True, "updated": n})


@app.route("/api/usd_rate/setup", methods=["GET"])
@login_required
@profit_blocked
def api_usd_setup_get():
    res = db.usd_setup_products(g.shop_id)
    res.update({"ok": True, "rate": _effective_usd_rate(db.get_shop(g.shop_id))})
    return jsonify(res)


@app.route("/api/usd_rate/setup", methods=["POST"])
@login_required
@profit_blocked
def api_usd_setup_save():
    """Разметка товаров: какие закупаются в $ и по какому курсу их вводили."""
    data = request.get_json(force=True) or {}
    try:
        entered = float(data.get("entered_rate"))
        if not (0 < entered < 1_000_000):
            raise ValueError()
        ids = [int(x) for x in data.get("product_ids") or []]
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "укажите курс, по которому вводили товары"}), 400
    res = db.mark_usd_products(g.shop_id, ids, entered)
    res["ok"] = True
    return jsonify(res)




# ---- Подбор масла по модели машины ----
# Справочник лежит в car_specs.py (сгенерирован из Excel-справочника).
# Поиск по тексту модели: «Cobalt», «кобальт», «Nexia 3», «R4»… Марка из
# списка отсекает чужие карточки. Отдаём 1 основной вариант и до 3
# альтернатив (например «Nexia» → Nexia 1/2, а Nexia 3 — кнопкой).
from car_specs import CAR_SPECS as _CAR_SPECS


def _spec_norm(s):
    s = (s or "").lower().replace("ё", "е")
    return re.sub(r"[^0-9a-zа-яўқғҳ]+", " ", s).strip()


def _spec_phrases(spec):
    out = set()
    for a in (spec.get("aliases") or "").split(","):
        if _spec_norm(a):
            out.add(_spec_norm(a))
    for part in re.split(r"[/()]", spec.get("model") or ""):
        if len(_spec_norm(part)) >= 3:
            out.add(_spec_norm(part))
    return out


def _spec_codes(spec):
    """Короткие коды моделей из названия карточки («K5», «A7»): слишком
    общие для обычного поиска, поэтому ищутся, только когда марка совпала."""
    parts = (_spec_norm(x) for x in re.split(r"[/()]", spec.get("model") or ""))
    return {x for x in parts if re.fullmatch(r"[a-z]\d", x)}


_SPEC_INDEX = [(sp, _spec_phrases(sp), _spec_codes(sp)) for sp in _CAR_SPECS]
# Одни и те же машины под разными марками (у Jetour VIN начинается как у Chery)
_SPEC_KIN = ({"chevrolet", "daewoo", "ravon"}, {"chery", "jetour"})
_SPEC_PUBLIC = ("id", "brand", "model", "engine", "oil_vol", "liters", "approval", "visc",
                "visc_list", "visc_hot", "trans", "trans_spec", "brake", "coolant", "approx")


def _spec_brand_ok(b, spec):
    """Карточка подходит марке: сама марка, родственная или названная в
    карточке («Kia K5 / Hyundai Sonata»). Марка не указана — подходит любая."""
    if not b or b == "другое":
        return True
    sb = _spec_norm(spec.get("brand"))
    if sb.startswith(b) or b.startswith(sb) or any(b in kin and sb in kin for kin in _SPEC_KIN):
        return True
    return f" {b} " in f" {sb} {_spec_norm(spec.get('model'))} "


def _spec_word_starts(words):
    """Где начинаются слова, если склеить фразу без пробелов."""
    out, n = set(), 0
    for w in words.split():
        out.add(n)
        n += len(w)
    return out, n


def _spec_inside(part, words):
    """part стоит в начале слова фразы: «tang» есть в «tang ev», но не в «mustang»."""
    starts, _ = _spec_word_starts(words)
    whole = words.replace(" ", "")
    return any(whole.startswith(part, i) for i in starts)


def _spec_typed(part, words):
    """Недописанная модель: «cob» — начало «cobalt»; в середине фразы
    годятся только целые слова («cla» — это не «c class»)."""
    starts, n = _spec_word_starts(words)
    whole = words.replace(" ", "")
    return any(whole.startswith(part, i) and (i == 0 or i + len(part) in starts | {n}) for i in starts)


def match_car_specs(brand, model, limit=4):
    q = _spec_norm(model)
    if len(q) < 2:
        return []
    qc = q.replace(" ", "")
    qt = set(q.split())
    b = _spec_norm(brand)
    if b == "ravon":
        b = "chevrolet"
    found = []
    for sp, phrases, codes in _SPEC_INDEX:
        if not _spec_brand_ok(b, sp):
            continue
        best, best_pc = 0, ""
        if b and b != "другое" and codes & qt:
            best, best_pc = 100, min(codes & qt)
        for p in phrases:
            pc = p.replace(" ", "")
            if len(pc) <= 3:
                sc = 100 if (p in qt or pc == qc) else 0
            elif pc == qc:
                sc = 100
            elif _spec_inside(pc, q):
                sc = 60 + len(pc)
            elif len(qc) >= 3 and _spec_typed(qc, p):
                sc = 30 + len(qc)
            else:
                sc = 0
            if sc > best:
                best, best_pc = sc, pc
        if best:
            sb = _spec_norm(sp.get("brand"))
            if b and b not in ("другое",) and (sb.startswith(b) or b.startswith(sb)):
                best += 5
            found.append((best, best_pc, sp))
    if not found:
        return []
    # «nexia» внутри «nexia3»: если найдено более длинное совпадение,
    # короткое (другой модели) не предлагаем
    full = [f for f in found if f[0] >= 60]
    found = [f for f in found if not (f[0] >= 60 and any(
        o is not f and o[0] >= 60 and f[1] != o[1] and f[1] in o[1] for o in full))]
    found.sort(key=lambda f: -f[0])
    return [{k: f[2].get(k) for k in _SPEC_PUBLIC} for f in found[:limit]]


# ---- VIN: расшифровка без платных сервисов ----
# 1) производитель — по первым 3 знакам (WMI, таблица ниже);
# 2) модель — из опыта всех точек OilBook (db.vin_models: мастер один раз
#    выбрал модель для такого начала VIN — дальше она подставляется сама);
# 3) если не знаем — бесплатный справочник NHTSA (vPIC), он хорошо знает
#    машины американского/корейского/японского рынка, для узбекских Chevrolet
#    обычно молчит — тогда мастер выбирает модель кнопкой, и мы её запоминаем.
_VIN_WMI = {
    "XWB": "Chevrolet", "KL1": "Chevrolet", "KL3": "Chevrolet", "KL4": "Chevrolet", "KL7": "Chevrolet",
    "KL8": "Chevrolet", "KLA": "Daewoo", "KLY": "Daewoo", "1G1": "Chevrolet", "1GN": "Chevrolet",
    "1GC": "Chevrolet", "3G1": "Chevrolet", "3GN": "Chevrolet", "X9L": "Chevrolet",
    "KMH": "Hyundai", "KMF": "Hyundai", "KMJ": "Hyundai", "KM8": "Hyundai", "5NP": "Hyundai", "5NM": "Hyundai",
    "KNA": "Kia", "KNB": "Kia", "KNC": "Kia", "KND": "Kia", "KNE": "Kia", "U5Y": "Kia", "U6Y": "Kia",
    "5XY": "Kia", "5XX": "Kia",
    "JTD": "Toyota", "JTE": "Toyota", "JTF": "Toyota", "JTK": "Toyota", "JTM": "Toyota", "JTN": "Toyota",
    "JT1": "Toyota", "JT2": "Toyota", "JT3": "Toyota", "SB1": "Toyota", "NMT": "Toyota", "4T1": "Toyota",
    "4T3": "Toyota", "5TD": "Toyota", "5TF": "Toyota", "MR0": "Toyota", "AHT": "Toyota",
    "JTH": "Lexus", "JTJ": "Lexus", "2T2": "Lexus",
    "JN1": "Nissan", "JN8": "Nissan", "SJN": "Nissan", "VSK": "Nissan", "1N4": "Nissan", "3N1": "Nissan",
    "5N1": "Nissan", "JHM": "Honda", "JHL": "Honda", "SHH": "Honda", "SHS": "Honda", "1HG": "Honda",
    "2HG": "Honda", "5J6": "Honda", "19X": "Honda",
    "WDB": "Mercedes-Benz", "WDD": "Mercedes-Benz", "WDC": "Mercedes-Benz", "WDF": "Mercedes-Benz",
    "W1K": "Mercedes-Benz", "W1N": "Mercedes-Benz", "W1V": "Mercedes-Benz",
    "WBA": "BMW", "WBS": "BMW", "WBX": "BMW", "WBY": "BMW", "5UX": "BMW", "5YM": "BMW",
    "WAU": "Audi", "WA1": "Audi", "TRU": "Audi", "WUA": "Audi",
    "WVW": "Volkswagen", "WVG": "Volkswagen", "WV1": "Volkswagen", "WV2": "Volkswagen", "3VW": "Volkswagen",
    "1VW": "Volkswagen", "XW8": "Volkswagen", "TMB": "Skoda", "WP0": "Porsche", "WP1": "Porsche",
    "XTA": "Lada (ВАЗ)", "XTT": "УАЗ", "X96": "ГАЗ", "XTC": "КамАЗ",
    "JAA": "Isuzu", "JAL": "Isuzu", "JM1": "Mazda", "JMZ": "Mazda", "JA3": "Mitsubishi", "JA4": "Mitsubishi",
    "JMB": "Mitsubishi", "WF0": "Ford", "NM0": "Ford", "1FA": "Ford", "1FM": "Ford", "1FT": "Ford",
    "LVV": "Chery", "LGW": "Haval", "L6T": "Geely", "LS5": "Changan", "LS4": "Changan", "LGX": "BYD",
    "LC0": "BYD", "LZZ": "Sinotruk", "LZG": "Shacman", "LFW": "FAW", "WMA": "MAN", "YV2": "Volvo",
    "YS2": "Scania", "XLR": "DAF", "ZCF": "Iveco",
}
# коды производителей нужны и сканеру на телефоне (выбор варианта VIN)
PAGE = PAGE.replace("__VIN_WMI__", json.dumps(sorted(_VIN_WMI)), 1)
# тема «Тёмное стекло»: стили строятся из уже собранной страницы (все вкладки
# и окна), отдаются отдельным файлом /ui/glass.css с версией в адресе
# тема Apple (по умолчанию, светлая) строится по исходным стилям страницы; тёмный
# режим Apple = автоматический слой glass_theme (html.gl) + тёмная палитра из
# apple_theme поверх него
APPLE = apple_theme.Theme(PAGE)
GLASS = glass_theme.Theme(PAGE)
PAGE = APPLE.install(GLASS.install(PAGE, boot=False))


def _glass_asset(body, mimetype):
    resp = Response(body, mimetype=mimetype)
    # адрес меняется при каждом изменении темы (?v=...) — можно хранить долго
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


@app.route("/ui/glass.css")
def glass_css():
    return _glass_asset(GLASS.css, "text/css")


@app.route("/ui/glass.js")
def glass_js():
    return _glass_asset(GLASS.js, "application/javascript")


@app.route("/ui/apple.css")
def apple_css():
    return _glass_asset(APPLE.css, "text/css")


@app.route("/ui/apple.js")
def apple_js():
    return _glass_asset(APPLE.js, "application/javascript")


# Новый дизайн «Светлый 3D» — отдельным файлом, подключается только тем точкам,
# у которых он включён переключателем (features.py, админка → «Бета-тест»)
A3D_CSS_V = hashlib.sha1(theme_a3d.CSS.encode("utf-8")).hexdigest()[:10]


@app.route("/ui/a3d.css")
def a3d_css():
    return _glass_asset(theme_a3d.CSS, "text/css")
_VIN_YEAR_CODES = "ABCDEFGHJKLMNPRSTVWXY123456789"
_VIN_TRANSLIT = {**{c: i + 1 for i, c in enumerate("ABCDEFGH")}, **{c: i + 1 for i, c in enumerate("JKLMN")},
                 "P": 7, "R": 9, **{c: i + 2 for i, c in enumerate("STUVWXYZ")}}
_VIN_WEIGHTS = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)
_vpic_cache = {}


def _vin_check_ok(vin):
    total = sum((int(c) if c.isdigit() else _VIN_TRANSLIT.get(c, 0)) * w for c, w in zip(vin, _VIN_WEIGHTS))
    r = total % 11
    return vin[8] == ("X" if r == 10 else str(r))


def _vin_year(vin):
    i = _VIN_YEAR_CODES.find(vin[9])
    if i < 0:
        return None
    now = datetime.now().year
    years = [y for y in (1980 + i, 2010 + i) if y <= now + 1]
    return max(years) if years else None


def _vin_vpic(vin):
    if vin in _vpic_cache:
        return _vpic_cache[vin]
    res = None
    try:
        r = requests.get(f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{vin}?format=json", timeout=4)
        row = (r.json().get("Results") or [{}])[0]
        make, model = (row.get("Make") or "").strip(), (row.get("Model") or "").strip()
        if model:
            res = {"brand": make.title(), "model": model}
    except Exception:
        res = None
    if len(_vpic_cache) > 2000:
        _vpic_cache.clear()
    _vpic_cache[vin] = res
    return res


_BRAND_WORDS = ("kia", "hyundai", "toyota", "lexus", "ravon", "chevrolet", "daewoo", "skoda", "volkswagen",
                "lada", "mercedes-benz", "bmw", "audi", "porsche", "byd", "chery", "haval", "geely", "isuzu", "gaz", "uaz")


def _vin_model_choices(brand_lower):
    """Короткие названия моделей марки из справочника — для кнопок выбора."""
    out = []
    for sp in _CAR_SPECS:
        sb = (sp.get("brand") or "").lower()
        bw = (brand_lower.split() or [""])[0]
        if (sb != brand_lower and not (brand_lower == "chevrolet" and sb == "daewoo")
                and bw + " " not in (sp.get("model") or "").lower()):
            continue
        same = sb == brand_lower or (brand_lower == "chevrolet" and sb == "daewoo")
        own = (bw, sb.split()[0] if (sb and same) else "")
        for part in re.sub(r"\s*\(.*?\)", "", sp.get("model") or "").split(" / "):
            name = part.strip()
            low = name.lower()
            pref = next((w for w in own if w and low.startswith(w + " ")), None)
            if pref:
                name = name[len(pref) + 1:].strip()
            elif any(low.startswith(w + " ") for w in _BRAND_WORDS):
                continue
            name = re.sub(r"\s+1$", "", name)
            if len(name) < 2 or name.isdigit() or name in out:
                continue
            out.append(name)
    return out[:18]


def decode_vin(vin, shop_id=None):
    v = db.normalize_vin(vin)
    if not v:
        return {"ok": False}
    brand = _VIN_WMI.get(v[:3])
    out = {"ok": True, "vin": v, "brand": brand, "year": _vin_year(v), "check_ok": _vin_check_ok(v),
           "model": None, "model_source": None}
    learned = db.vin_lookup_model(v)
    if learned:
        out["model"], out["model_source"] = learned["model"], "learned"
        out["brand"] = out["brand"] or learned.get("brand")
    elif v[0] in "12345JKW":
        vp = _vin_vpic(v)
        if vp:
            out["model"], out["model_source"] = vp["model"], "vpic"
            out["brand"] = out["brand"] or vp["brand"]
    if shop_id:
        out["car"] = db.find_car_by_vin(shop_id, v)
    out["brand_in_list"] = out["brand"] in CAR_BRANDS
    q = " ".join(x for x in [out["model"]] if x)
    out["specs"] = match_car_specs(out["brand"] or "", q) if q else []
    # модели из справочника этой марки — кнопки «выберите модель»
    if not out["model"] and out["brand"]:
        b = out["brand"].lower()
        out["choices"] = _vin_model_choices(b)
    return out


@app.route("/api/top_models")
@login_required
def api_top_models():
    return jsonify({"models": db.top_car_models(g.shop_id)})


@app.route("/api/vin/decode")
@login_required
def api_vin_decode():
    return jsonify(decode_vin(request.args.get("vin", ""), g.shop_id))


@app.route("/api/car_specs")
@login_required
def api_car_specs():
    return jsonify({"matches": match_car_specs(request.args.get("brand", ""), request.args.get("model", ""))})


@app.route("/api/cars")
@login_required
def api_cars():
    """Список машин для «Базы» и подсказок госномера. Отдаём только поля,
    которые нужны экрану (раньше шло всё подряд — 1,4 МБ на 2 500 машин).
    Версия списка (X-Data-Version) — если у телефона уже есть такая же
    версия (?v=…), отвечаем 204 без данных: при повторном открытии «Базы»
    ничего заново не скачивается, пока в базе ничего не поменялось."""
    import hashlib
    cars = db.get_all_cars_overview(g.shop_id)
    slim = [{
        "plate_number": c["plate_number"], "car_brand": c["car_brand"], "car_model": c["car_model"],
        "owner_name": c["owner_name"], "owner_phone": c["owner_phone"], "client_id": c["client_id"],
        "link_token": c["link_token"], "telegram_id": 1 if c["telegram_id"] else 0,
        "change_date": c["change_date"], "next_change_date": c["next_change_date"], "cost": c["cost"],
    } for c in cars]
    body = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
    version = hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]
    if request.args.get("v") == version:
        resp = Response(status=204)
    else:
        resp = Response(body, mimetype="application/json")
    resp.headers["X-Data-Version"] = version
    return resp


@app.route("/api/base/due")
@login_required
def api_base_due():
    """«База»: кому пора на замену — сегодня, завтра, неделя, месяц, просрочили."""
    return jsonify({"ok": True, **db.base_due(g.shop_id)})


@app.route("/api/base/call", methods=["POST"])
@login_required
def api_base_call():
    """Отметка обзвона: дозвонился / записался / не берёт / отказался."""
    data = request.get_json(silent=True) or {}
    try:
        car_id = int(data.get("car_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "bad car"}), 400
    result = str(data.get("result") or "")
    booked_for = str(data.get("booked_for") or "").strip()[:16] or None   # «Записался» на YYYY-MM-DD HH:MM
    if result == "bot" or not db.log_call(g.shop_id, car_id, result, actor=session.get("username"),
                                          booked_for=booked_for):
        return jsonify({"ok": False, "error": "bad request"}), 400
    return jsonify({"ok": True})


@app.route("/api/base/remind", methods=["POST"])
@login_required
def api_base_remind():
    """Напомнить клиенту в боте прямо сейчас (не чаще раза в день на машину) —
    с теми же кнопками «Уже поменял» / «Записаться», что и обычное напоминание."""
    data = request.get_json(silent=True) or {}
    try:
        car_id = int(data.get("car_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "bad car"}), 400
    car = db.car_of_shop(g.shop_id, car_id)
    if not car:
        return jsonify({"ok": False, "error": "not found"}), 404
    tg = car.get("client_telegram_id")
    if not tg:
        return jsonify({"ok": False, "error": g.T["base_no_bot"]}), 400
    if db.bot_reminded_today(g.shop_id, car_id):
        return jsonify({"ok": False, "error": g.T["base_bot_already"]}), 429
    entry = next((e for grp in db.base_due(g.shop_id)["groups"].values() for e in grp if e["car_id"] == car_id), None)
    kinds_list = [k["kind"] for k in entry["kinds"]] if entry else ["oil"]
    kinds = ("o" if "oil" in kinds_list else "") + ("a" if "atf" in kinds_list else "")
    oc_id = entry["oc_id"] if entry else (db.get_last_service(car_id) or {}).get("id")
    if not oc_id:
        return jsonify({"ok": False, "error": "no service"}), 400
    shop = db.get_shop(g.shop_id) or {}
    lang = db.client_lang_by_telegram(tg) or shop.get("language") or "ru"
    what = i18n.t({"o": "rem_what_oil", "a": "rem_what_atf", "oa": "rem_what_both"}[kinds], lang)
    text = i18n.t("bot_reminder_any_first", lang, plate=car["plate_number"], what=what,
                  shop=shop.get("shop_name") or shop.get("username") or "")
    markup = {"inline_keyboard": [[
        {"text": i18n.t("btn_changed", lang), "callback_data": f"changed:{oc_id}:{kinds}"},
        {"text": i18n.t("btn_book", lang), "callback_data": f"book:{oc_id}:{kinds}"},
    ]]}
    if not _tg_api("sendMessage", {"chat_id": tg, "text": text, "reply_markup": json.dumps(markup)}):
        return jsonify({"ok": False, "error": g.T["base_bot_failed"]}), 502
    db.log_call(g.shop_id, car_id, "bot", actor=session.get("username"), oil_change_id=oc_id)
    return jsonify({"ok": True})


def _strip_cost_price(history):
    """Убирает cost_price (цена закупки, снятая со склада на момент продажи) из
    items_json перед отправкой сотруднику — иначе цена закупки была бы видна
    через сырой ответ сервера, даже если интерфейс её не показывает."""
    import json as _json
    for row in history:
        if not row.get("items_json"):
            continue
        try:
            items = _json.loads(row["items_json"])
        except (ValueError, TypeError):
            continue
        for item in items:
            item.pop("cost_price", None)
        row["items_json"] = _json.dumps(items, ensure_ascii=False)
    return history


@app.route("/api/history/<plate>")
@login_required
def api_history(plate):
    car, history = db.get_car_history(g.shop_id, plate)
    if g.is_employee or g.is_branch:
        history = _strip_cost_price(history)
    cross_history = db.get_cross_network_history(plate, g.shop_id)
    owner_cars = db.get_owner_cars(g.shop_id, plate) if car else []
    km_base = None
    if carhist.enabled_for_shop_id(g.shop_id):
        b = carhist.baseline(plate)
        if b:
            km_base = {"km": b["km"], "date": b["date"], "own": b["shop_id"] == g.shop_id,
                       "shop": None if b["shop_id"] == g.shop_id else b["shop"]}
    return jsonify({"car": car, "history": history, "cross_history": cross_history, "owner_cars": owner_cars,
                    "km_base": km_base, "promo": winback.promo_for(car["id"]) if car else None})


@app.route("/api/passport/send_tg/<plate>", methods=["POST"])
@login_required
def api_passport_send_tg(plate):
    """Отправить клиенту ссылку на сервисный паспорт машины через бота.
    Только машины своей точки; клиент должен быть подключён к боту."""
    car, _history = db.get_car_history(g.shop_id, plate)
    if not car:
        return jsonify({"ok": False, "error": g.T.get("kc_passport_tg_failed", "kc_passport_tg_failed")}), 404
    if not car.get("telegram_id"):
        return jsonify({"ok": False, "error": g.T.get("kc_passport_tg_no_client", "kc_passport_tg_no_client")}), 400
    if not car.get("passport_token"):
        return jsonify({"ok": False, "error": g.T.get("kc_passport_no_token", "kc_passport_no_token")}), 400
    origin = (PUBLIC_URL or request.host_url).rstrip("/")
    link = f"{origin}/passport/{car['passport_token']}"
    shop = db.get_shop(g.shop_id) or {}
    lang = "uz" if (shop.get("language") == "uz") else "ru"
    shop_name = shop.get("shop_name") or "OilBook"
    car_line = " ".join(x for x in [car.get("car_brand"), car.get("car_model")] if x)
    if lang == "uz":
        text = (f"🛡 Avtomobilingiz servis pasporti\n"
                f"{car['plate_number']}{(' · ' + car_line) if car_line else ''}\n\n"
                f"Barcha almashtirishlar tarixi «{shop_name}»da. Havolani ochib ko'ring yoki PDF yuklab oling.")
        btn = "Pasportni ochish"
    else:
        text = (f"🛡 Сервисный паспорт вашей машины\n"
                f"{car['plate_number']}{(' · ' + car_line) if car_line else ''}\n\n"
                f"Вся история замен в «{shop_name}». Откройте ссылку или скачайте PDF.")
        btn = "Открыть паспорт"
    if not BOT_TOKEN:
        return jsonify({"ok": False, "error": g.T.get("kc_passport_tg_failed", "kc_passport_tg_failed")}), 500
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={"chat_id": car["telegram_id"], "text": text,
                  "reply_markup": {"inline_keyboard": [[{"text": btn, "url": link}]]}},
            timeout=10,
        )
        ok = resp.ok
        if not ok:
            logger.warning(f"Паспорт не отправлен chat_id={car['telegram_id']}: HTTP {resp.status_code} — {resp.text[:300]}")
    except Exception as e:
        logger.error(f"Паспорт не отправлен: {e}")
        ok = False
    if not ok:
        return jsonify({"ok": False, "error": g.T.get("kc_passport_tg_failed", "kc_passport_tg_failed")}), 502
    return jsonify({"ok": True})


@app.route("/api/entry_presets")
@login_required
def api_entry_presets():
    """Готовые наборы для формы замены — частые сочетания масла и фильтров
    этой точки для выбранной модели (только позиции и цены продажи)."""
    model = (request.args.get("model") or "").strip()[:60]
    try:
        sets = db.get_popular_item_sets(g.shop_id, model)
    except Exception:
        sets = []
    return jsonify({"sets": sets})


def _employee_record_guard(rec):
    """Сотрудник правит и удаляет только СВОИ записи и только за сегодня —
    иначе запись «за наличные» можно было бы убрать или уменьшить задним
    числом. Владелец и филиал — без ограничений."""
    if not g.is_employee:
        return None
    today = datetime.now().strftime("%Y-%m-%d")
    if rec.get("employee_id") == g.employee_id and str(rec.get("change_date") or "")[:10] == today:
        return None
    return jsonify({"ok": False, "error": g.T["emp_only_own_today"]}), 403


def _log_action(action, details):
    """Журнал для владельца (удаления и правки денег). Сбой журнала не должен
    ломать само действие — только пишем в лог сервера."""
    try:
        db.log_action(g.shop_id, session.get("username"), g.is_employee, action, details)
    except Exception as e:
        logger.error(f"Журнал действий не записан ({action}): {e}")


def _money(rec):
    return {"cost": rec.get("cost"), "cash": rec.get("cash_amount"), "card": rec.get("card_amount")}


@app.route("/api/oil_change/<int:oc_id>", methods=["PUT"])
@login_required
def api_update_oil_change(oc_id):
    data = request.get_json(force=True)
    before = db.get_oil_change_for_shop(oc_id, g.shop_id)
    if not before:
        return jsonify({"ok": False, "error": "запись не найдена"}), 404
    denied = _employee_record_guard(before)
    if denied:
        return denied
    try:
        ok = db.update_oil_change(
            oc_id, g.shop_id,
            mileage=int(data["mileage"]) if data.get("mileage") not in (None, "") else None,
            next_mileage=int(data["next_mileage"]) if data.get("next_mileage") not in (None, "") else None,
            cost=int(data["cost"]) if data.get("cost") not in (None, "") else None,
            interval_value=int(data["interval_value"]) if data.get("interval_value") not in (None, "") else None,
            interval_unit=data.get("interval_unit"),
            notes=data.get("notes"),
            items=data.get("items"),
            cash_amount=int(data["cash_amount"]) if data.get("cash_amount") not in (None, "") else None,
            card_amount=int(data["card_amount"]) if data.get("card_amount") not in (None, "") else None,
            discount=int(float(data["discount"])) if data.get("discount") not in (None, "") else None,
            discount_pct=data.get("discount_pct"),
            atf_next_mileage=int(data["atf_next_mileage"]) if data.get("atf_next_mileage") not in (None, "") else None,
        )
    except (ValueError, TypeError) as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    if not ok:
        return jsonify({"ok": False, "error": "запись не найдена"}), 404
    after = db.get_oil_change_for_shop(oc_id, g.shop_id) or {}
    if _money(after) != _money(before):
        _log_action("edit_service", {"plate": before.get("plate_number"), "date": before.get("change_date"),
                                     "before": _money(before), "after": _money(after)})
    # «Мастер» меняет только владелец (сотрудник не может переписать замену на себя)
    if "master_id" in data and not g.is_employee:
        raw = data.get("master_id")
        try:
            if raw in (None, "", 0, "0"):
                rec = db.get_oil_change_for_shop(oc_id, g.shop_id) or {}
                db.set_oil_change_master(oc_id, g.shop_id, 0 if rec.get("employee_id") else None)
            elif db.is_shop_employee(g.shop_id, raw):
                db.set_oil_change_master(oc_id, g.shop_id, int(raw))
        except Exception as e:
            logger.warning(f"мастер замены не сохранён: {e}")
    return jsonify({"ok": True})


@app.route("/api/oil_change/<int:oc_id>", methods=["DELETE"])
@login_required
def api_delete_oil_change(oc_id):
    rec = db.get_oil_change_for_shop(oc_id, g.shop_id)
    if not rec:
        return jsonify({"ok": False, "error": "запись не найдена"}), 404
    denied = _employee_record_guard(rec)
    if denied:
        return denied
    ok = db.delete_oil_change(oc_id, g.shop_id)
    if ok == "has_debt":
        return jsonify({"ok": False, "error": "has_debt"}), 400
    if not ok:
        return jsonify({"ok": False, "error": "запись не найдена"}), 404
    _log_action("delete_service", {"plate": rec.get("plate_number"), "date": rec.get("change_date"),
                                   "service": rec.get("service_type"), **_money(rec)})
    return jsonify({"ok": True})


@app.route("/api/car/<plate>", methods=["PUT"])
@login_required
def api_update_car(plate):
    """Редактирование данных клиента и машины — имя, телефон, госномер,
    марка/модель. Доступно всем ролям (владелец, филиал, сотрудник),
    ограничено только собственной точкой."""
    data = request.get_json(force=True)
    new_plate = (data.get("plate") or "").strip()
    owner_name = (data.get("owner_name") or "").strip()
    owner_phone = (data.get("owner_phone") or "").strip()
    car_brand = data.get("car_brand") or None
    car_model = (data.get("car_model") or "").strip() or None
    if not new_plate or not owner_name:
        return jsonify({"ok": False, "error": "госномер и имя обязательны"}), 400
    with db.WRITE_LOCK:
        car = db.find_car(g.shop_id, plate)
        twin = db.find_car(g.shop_id, new_plate)
        if not car or (twin and twin["id"] != car["id"]):
            # проверяем до смены владельца: иначе владелец уже поменялся, а номер — нет
            return jsonify({"ok": False, "error": "машина не найдена, или новый госномер уже занят другой машиной"}), 400
        if data.get("new_owner"):
            # машину продали — переводим на нового владельца, история остаётся
            res = db.change_car_owner(g.shop_id, plate, owner_name, owner_phone)
            if not res["ok"]:
                return jsonify({"ok": False, "error": _owner_change_error(res["error"])}), 400
        ok = db.update_car_and_client(g.shop_id, plate, new_plate, owner_name, owner_phone, car_brand, car_model)
    if not ok:
        return jsonify({"ok": False, "error": "машина не найдена, или новый госномер уже занят другой машиной"}), 400
    return jsonify({"ok": True, "plate": db.normalize_plate(new_plate)})


def _owner_change_error(code):
    return {"has_debt": g.T["err_owner_has_debt"], "same_owner": g.T["err_owner_same"]}.get(code, "машина не найдена")


@app.route("/api/car/<plate>", methods=["DELETE"])
@login_required
@employee_blocked
def api_delete_car(plate):
    """Полное удаление машины — сама машина, вся её история, связанные
    долги. Клиент (владелец) остаётся, если у него есть другие машины.
    Только владелец/филиал: сотрудник не может стереть историю целиком."""
    ok = db.delete_car_completely(g.shop_id, plate)
    if not ok:
        return jsonify({"ok": False, "error": "машина не найдена"}), 404
    _log_action("delete_car", {"plate": db.normalize_plate(plate)})
    return jsonify({"ok": True})


@app.route("/api/action_log")
@login_required
@employee_blocked
def api_action_log():
    return jsonify({"ok": True, "log": db.list_action_log(g.shop_id)})


def service_receipt_text(shop, rec, lang) -> str:
    """Чек для клиента по СОХРАНЁННОЙ записи (а не по тому, что прислал браузер):
    оплата, долг и скидка — ровно как в учёте точки."""
    def money(v):
        return f"{int(round(v or 0)):,}".replace(",", " ")

    def when(day, km):
        try:
            day = datetime.strptime(str(day)[:10], "%Y-%m-%d").strftime("%d.%m.%Y") if day else ""
        except ValueError:
            day = ""
        return " · ".join(x for x in (day, f"{money(km)} {i18n.t('km_short', lang)}" if km else "") if x)

    try:
        items = json.loads(rec.get("items_json") or "[]") or []
    except (TypeError, ValueError):
        items = []
    lines = []
    for it in items:
        qty = it.get("qty") or 0
        unit = i18n.t("unit_l" if str(it.get("key") or "").startswith("fluid_") or it.get("unit") == "l" else "unit_pc", lang)
        free = it.get("bonus") or it.get("own") or not (it.get("total") or 0)
        lines.append(f"• {it.get('name', '')}" + (f" ({it['brand']})" if it.get("brand") else "")
                     + (f" — {str(round(qty, 2)).removesuffix('.0').replace('.', ',')} {unit}" if qty and qty != 1 else "")
                     + ": " + (i18n.t("bot_receipt_free", lang) if free else money(it.get("total"))))
    if rec.get("discount_amount"):
        lines.append(i18n.t("bot_receipt_discount", lang, amount=money(rec["discount_amount"])))
    cost, cash, card = rec.get("cost") or 0, rec.get("cash_amount") or 0, rec.get("card_amount") or 0
    paid = [i18n.t(k, lang, amount=money(v)) for k, v in
            (("bot_receipt_cash", cash), ("bot_receipt_card", card), ("bot_receipt_debt", cost - cash - card)) if v > 0]
    nxt = [i18n.t(k, lang, when=w) for k, w in
           (("bot_receipt_next", when(rec.get("next_change_date"), rec.get("next_mileage"))),
            ("bot_receipt_next_atf", when(rec.get("atf_next_date"), rec.get("atf_next_mileage")))) if w]
    return i18n.t("bot_service_receipt", lang, plate=rec.get("plate_number") or "",
                  shop=shop.get("shop_name") or shop.get("username") or "", items="\n".join(lines) or "—",
                  total=money(cost), paid=" · ".join(paid), next="\n\n" + "\n".join(nxt) if nxt else "")


def _send_service_receipt(shop, oc_id: int, telegram_id) -> None:
    """Чек клиенту в Telegram вскоре после замены — что залили, сколько стоило,
    когда следующая. На языке клиента (его выбор в боте)."""
    rec = db.get_oil_change_for_shop(oc_id, shop["id"])
    if not rec or not telegram_id:
        return  # запись успели отменить — чека нет
    lang = db.client_lang_by_telegram(telegram_id) or shop.get("language") or "ru"
    _send_telegram_message(telegram_id, service_receipt_text(shop, rec, lang))


@app.route("/api/add", methods=["POST"])
@login_required
def api_add():
    data = request.get_json(force=True)
    try:
        plate = data["plate"]
        if db.normalize_plate(plate) in ("", db.WALKIN_PLATE):
            return jsonify({"ok": False, "error": g.T["msg_fill_required"]}), 400
        owner_name = data["owner_name"]
        owner_phone = data.get("owner_phone") or None
        car_brand = data.get("car_brand") or None
        car_model = data.get("car_model") or None
        vin = db.normalize_vin(data.get("vin"))
        mileage = int(data["mileage"]) if data.get("mileage") else None
        next_mileage = int(data["next_mileage"]) if data.get("next_mileage") else None
        # проверяем позиции ДО того, как создадим клиента/машину — иначе при
        # ошибке в позициях остались бы пустые записи
        items = db.sanitize_items(data.get("items") or [])
        db.check_items(items, g.shop_id)
        # срок моторного масла (если его в этом визите нет — сервер сохранит
        # прежнее напоминание) и масла АКПП — у каждого свой
        interval_value = int(data.get("interval_value") or 0)
        atf = None
        if data.get("atf_interval") not in (None, "") or data.get("atf_next_mileage") not in (None, ""):
            atf = {"interval_value": max(1, min(60, int(data.get("atf_interval") or db.ATF_DEFAULT_MONTHS))),
                   "next_mileage": int(data["atf_next_mileage"]) if data.get("atf_next_mileage") not in (None, "") else None}
        interval_unit = data.get("interval_unit") or "months"
        if interval_unit not in ("days", "months"):
            interval_unit = "months"
        notes = data.get("notes") or ""
        cash_amount = int(data["cash_amount"]) if data.get("cash_amount") not in (None, "") else None
        card_amount = int(data["card_amount"]) if data.get("card_amount") not in (None, "") else None
        debt_amount = int(data["debt_amount"]) if data.get("debt_amount") not in (None, "") else 0
        discount = int(float(data["discount"])) if data.get("discount") not in (None, "") else 0
        discount_pct = data.get("discount_pct")
        installment_amount = int(data["installment_amount"]) if data.get("installment_amount") not in (None, "") else None
        interval_days = int(data["interval_days"]) if data.get("interval_days") not in (None, "") else None
        try:
            daily_km = int(float(data["daily_km"])) if data.get("daily_km") not in (None, "") else None
        except (TypeError, ValueError):
            daily_km = None
        if daily_km is not None and not (1 <= daily_km <= 2000):
            daily_km = None

        # проверка рассрочки — ДО сохранения: раньше запись и списание склада
        # уже происходили, а потом приходила ошибка, человек нажимал ещё раз —
        # и замена сохранялась дважды
        if debt_amount > 0 and (not installment_amount or not interval_days):
            return jsonify({"ok": False, "error": "укажите сумму платежа и период для рассрочки"}), 400

        # весь приём замены — под общим замком записи: два телефона одной точки,
        # одновременно вносящие одну и ту же новую машину, больше не получают
        # ошибку «UNIQUE constraint failed» и не плодят пустых клиентов
        add_token = str(data.get("token") or "")[:64] or None
        # замена из очереди телефона (вносили без интернета): она должна уйти в
        # тот же аккаунт, где её вносили, и получить время, когда её внесли
        offline_owner = data.get("offline_owner")
        if offline_owner is not None and str(offline_owner) != _draft_owner():
            return jsonify({"ok": False, "error": g.T["off_err_owner"], "wrong_owner": True}), 409
        offline_at = db.parse_offline_at(data.get("offline_at")) if offline_owner is not None else None
        with db.WRITE_LOCK:
            # повторная отправка той же замены (ответ не дошёл по слабому
            # интернету, нажали ещё раз) — ничего не пишем, отвечаем «уже сохранено»
            prev = db.get_add_token_result(g.shop_id, add_token)
            if prev is not None:
                prev["ok"] = True
                prev["duplicate"] = True
                return jsonify(prev)
            existing_car = db.find_car(g.shop_id, plate)
            if existing_car and data.get("new_owner"):
                # машину продали: сначала переводим на нового владельца (если
                # нельзя — ничего не сохраняем и объясняем почему)
                res = db.change_car_owner(g.shop_id, plate, owner_name, owner_phone)
                if not res["ok"]:
                    return jsonify({"ok": False, "error": _owner_change_error(res["error"])}), 400
                existing_car = db.find_car(g.shop_id, plate)
            if existing_car:
                client_id = existing_car["client_id"]
                car_id = db.create_or_update_car(g.shop_id, plate, client_id, car_brand, car_model, vin=vin)
            else:
                client = db.get_or_create_client(g.shop_id, owner_name, owner_phone)
                client_id = client["id"]
                car_id = db.create_or_update_car(g.shop_id, plate, client_id, car_brand, car_model, vin=vin)

            oc_id, next_date = db.add_oil_change(
                car_id, mileage, None, None, False, None, interval_value, interval_unit, notes,
                next_mileage=next_mileage, items=items, cash_amount=cash_amount, card_amount=card_amount,
                allow_debt=debt_amount > 0, discount=discount, discount_pct=discount_pct,
                employee_id=g.employee_id, master_id=_master_arg(data.get("master_id")), atf=atf
            )
            if debt_amount > 0:
                # сумму долга считает сервер: сумма замены − нал − карта (раньше
                # бралась из браузера и могла не совпасть с самой записью)
                _saved = db.get_oil_change_for_shop(oc_id, g.shop_id) or {}
                debt_amount = max(0, (_saved.get("cost") or 0) - (_saved.get("cash_amount") or 0)
                                  - (_saved.get("card_amount") or 0))
            if vin and car_model:
                try:
                    db.vin_learn(vin, car_brand, car_model)
                except Exception as e:
                    logger.warning(f"vin_learn: {e}")
            if daily_km:
                try:
                    db.set_oil_change_daily_km(oc_id, daily_km)
                except Exception as e:  # не критично: замена уже сохранена
                    logger.warning(f"не удалось сохранить пробег в день: {e}")

            if debt_amount > 0:
                db.create_installment_plan(g.shop_id, car_id, debt_amount, installment_amount, interval_days, oil_change_id=oc_id)
            if offline_at:
                db.apply_offline_time(oc_id, g.shop_id, offline_at)
                next_date = (db.get_oil_change_for_shop(oc_id, g.shop_id) or {}).get("next_change_date") or next_date
            try:
                # пробег меньше, чем был в любой точке сети → отметка в записи (carhist.py)
                carhist.check_on_save(oc_id, g.shop_id, plate, mileage, data.get("km_reason"))
            except Exception as e:  # не критично: замена уже сохранена
                logger.warning(f"проверка пробега: {e}")

        # с этого места замена УЖЕ сохранена — что бы дальше ни случилось,
        # человеку нельзя показывать «ошибку» (он нажмёт ещё раз и будет дубль)
        link, client_tg = None, False
        try:
            car_after, _ = db.get_car_history(g.shop_id, plate)
            if car_after and not car_after["telegram_id"]:
                link = _client_link(car_after["link_token"])
            elif car_after and car_after["telegram_id"]:
                shop = db.get_shop(g.shop_id)
                if shop:
                    client_tg = True
                    # чек в Telegram — в фоне: не задерживаем ответ и не держим запрос
                    def _bg_receipt(shop=shop, oc=oc_id, tg=car_after["telegram_id"]):
                        try:
                            # 12 с ждём: мастер может нажать «Отменить» на экране
                            # «Сохранено» — тогда чек клиенту не уходит
                            time.sleep(12)
                            _send_service_receipt(shop, oc, tg)
                        except Exception as ex:
                            logger.warning(f"чек не отправлен: {ex}")
                    threading.Thread(target=_bg_receipt, daemon=True).start()
        except Exception as e:
            logger.warning(f"после сохранения замены: {e}")
        result = {"ok": True, "next_date": next_date, "client_link": link, "oc_id": oc_id, "client_tg": client_tg}
        try:
            db.save_add_token_result(g.shop_id, add_token, result)
        except Exception as e:
            logger.warning(f"не удалось запомнить номер отправки: {e}")
        return jsonify(result)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/api/debts")
@login_required
def api_list_debts():
    return jsonify(db.get_active_debts(g.shop_id))


@app.route("/api/qr.svg")
@login_required
def api_qr_svg():
    """QR-код ссылки рисуем сами. Раньше ссылка клиента (личный ключ к его
    карточке) уходила на чужой сайт, и без него код просто не показывался."""
    link = request.args.get("d") or ""
    if not re.match(r"^https?://", link) or len(link) > 500:
        return jsonify({"ok": False, "error": "неверные данные"}), 400
    svg = carhist.qr_svg(link)
    if not svg:
        return jsonify({"ok": False, "error": "недоступно"}), 503
    return Response(svg, mimetype="image/svg+xml", headers={"Cache-Control": "private, max-age=86400"})


@app.route("/api/debts/overview")
@login_required
def api_debts_overview():
    return jsonify(db.get_debts_overview(g.shop_id))


@app.route("/api/debts/closed")
@login_required
def api_debts_closed():
    return jsonify(db.get_closed_debts(g.shop_id))


@app.route("/api/dashboard")
@login_required
def api_dashboard():
    """Всё для dashboard одним запросом — график выручки за 30 дней, топ
    товаров по количеству, сводка по долгам, и товары с малым остатком.
    Склад и товары не относятся к филиалу/сотруднику без склада — тогда
    просто возвращаются пустыми, без ошибки."""
    result = {
        "daily_revenue": db.get_daily_revenue(g.shop_id, days=30),
        "top_products": db.get_top_products_by_qty(g.shop_id, days=30, limit=5),
        "debt_summary": db.get_debt_summary(g.shop_id),
        "low_stock": [],
        "net_profit": None,
    }
    # прибыль (и чистая прибыль) — только для самостоятельной точки или главного
    # аккаунта; филиал и сотрудник её не видят, как и в остальной статистике
    if not g.is_employee and not g.is_branch:
        result["net_profit"] = db.get_net_profit_30d(g.shop_id)
    shop = db.get_shop(g.shop_id)
    if shop and shop.get("warehouse_enabled") and not g.is_employee:
        result["low_stock"] = db.get_low_stock_products(g.shop_id)
    return jsonify(result)


@app.route("/api/dashboard/top_brands")
@login_required
def api_dashboard_top_brands():
    """Топ-10 брендов внутри одной категории — для раскрытия по клику на
    строку категории, что на dashboard (30 дней), что в произвольном
    периоде (если переданы from/to)."""
    category = request.args.get("category", "")
    if not category:
        return jsonify({"ok": False, "error": "укажите категорию"}), 400
    date_from = request.args.get("from")
    date_to = request.args.get("to")
    if date_from and date_to:
        return jsonify(db.get_top_brands_for_category_range(g.shop_id, category, date_from, date_to, limit=10))
    return jsonify(db.get_top_brands_for_category(g.shop_id, category, days=30, limit=10))


@app.route("/api/expenses/categories")
@login_required
def api_expense_categories():
    return jsonify(db.EXPENSE_PRESET_CATEGORIES)


@app.route("/api/expenses")
@login_required
@employee_blocked
def api_list_expenses():
    """Журнал разовых расходов за период — сотруднику не показываем
    (финансовая информация точки, как и цена закупки)."""
    date_from = request.args.get("from") or "2000-01-01"
    date_to = request.args.get("to") or "2100-01-01"
    return jsonify(db.get_expenses(g.shop_id, date_from, date_to))


def _expense_day(value):
    """Дата расхода: пусто — сегодня; кривая или будущая — None (такая запись
    терялась бы из отчётов или портила прибыль за сегодня)."""
    today = datetime.now().strftime("%Y-%m-%d")
    if value in (None, ""):
        return today
    try:
        day = datetime.strptime(str(value)[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        return None
    return day if day <= today else None


@app.route("/api/expenses", methods=["POST"])
@login_required
@employee_blocked
def api_log_expense():
    data = request.get_json(force=True)
    category = (data.get("category") or "").strip()
    name = (data.get("name") or "").strip() or None
    try:
        amount = int(data["amount"])
        if amount <= 0:
            raise ValueError()
    except (KeyError, ValueError, TypeError):
        return jsonify({"ok": False, "error": "укажите положительную сумму"}), 400
    if not category:
        return jsonify({"ok": False, "error": "укажите категорию"}), 400
    day = _expense_day(data.get("expense_date"))
    if not day:
        return jsonify({"ok": False, "error": g.T["expense_err_date"]}), 400
    db.log_expense(g.shop_id, category, name, amount, day)
    return jsonify({"ok": True})


@app.route("/api/expenses/<int:entry_id>", methods=["PUT"])
@login_required
@employee_blocked
def api_update_expense(entry_id):
    data = request.get_json(force=True)
    category = (data.get("category") or "").strip()
    name = (data.get("name") or "").strip() or None
    try:
        amount = int(data["amount"])
        if amount <= 0:
            raise ValueError()
    except (KeyError, ValueError, TypeError):
        return jsonify({"ok": False, "error": "укажите положительную сумму"}), 400
    if not category:
        return jsonify({"ok": False, "error": "укажите категорию"}), 400
    expense_date = _expense_day(data.get("expense_date"))
    if not expense_date:
        return jsonify({"ok": False, "error": g.T["expense_err_date"]}), 400
    ok = db.update_expense_entry(entry_id, g.shop_id, category, name, amount, expense_date)
    if not ok:
        return jsonify({"ok": False, "error": "запись не найдена"}), 404
    return jsonify({"ok": True})


@app.route("/api/expenses/<int:entry_id>", methods=["DELETE"])
@login_required
@employee_blocked
def api_delete_expense(entry_id):
    ok = db.delete_expense_entry(entry_id, g.shop_id)
    if not ok:
        return jsonify({"ok": False, "error": "запись не найдена"}), 404
    return jsonify({"ok": True})


@app.route("/api/recurring_expenses")
@login_required
@employee_blocked
def api_list_recurring_expenses():
    return jsonify(db.get_recurring_expenses(g.shop_id))


@app.route("/api/recurring_expenses", methods=["POST"])
@login_required
@employee_blocked
def api_create_recurring_expense():
    data = request.get_json(force=True)
    category = (data.get("category") or "").strip()
    name = (data.get("name") or "").strip() or None
    try:
        amount = int(data["amount"])
        day_of_month = int(data["day_of_month"])
        if amount <= 0 or not (1 <= day_of_month <= 28):
            raise ValueError()
    except (KeyError, ValueError, TypeError):
        return jsonify({"ok": False, "error": "укажите сумму и число месяца (1-28)"}), 400
    if not category:
        return jsonify({"ok": False, "error": "укажите категорию"}), 400
    plan = db.create_recurring_expense(g.shop_id, category, name, amount, day_of_month)
    return jsonify({"ok": True, "expense": plan})


@app.route("/api/recurring_expenses/<int:expense_id>", methods=["DELETE"])
@login_required
@employee_blocked
def api_delete_recurring_expense(expense_id):
    ok = db.delete_recurring_expense(expense_id, g.shop_id)
    if not ok:
        return jsonify({"ok": False, "error": "не найдено"}), 404
    return jsonify({"ok": True})


@app.route("/api/recurring_expenses/<int:expense_id>/pay", methods=["POST"])
@login_required
@employee_blocked
def api_pay_recurring_expense(expense_id):
    plan = db.get_recurring_expense(expense_id, g.shop_id)
    if not plan:
        return jsonify({"ok": False, "error": "не найдено"}), 404
    db.log_expense(g.shop_id, plan["category"], plan["name"], plan["amount"], recurring_expense_id=expense_id)
    return jsonify({"ok": True})


@app.route("/api/debts/<int:plan_id>/pay", methods=["POST"])
@login_required
def api_pay_debt(plan_id):
    data = request.get_json(force=True)
    try:
        amount = int(data["amount"])
        if amount <= 0:
            raise ValueError()
    except (KeyError, ValueError, TypeError):
        return jsonify({"ok": False, "error": "укажите положительную сумму платежа"}), 400
    # дата платежа — настоящая и не в будущем; сотрудник вносит только сегодняшним
    # днём (иначе деньги «уезжают» в другой день статистики и кассы)
    today = datetime.now().date()
    try:
        paid_day = datetime.strptime(str(data.get("paid_date") or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        paid_day = today
    if paid_day > today or g.is_employee:
        paid_day = today
    plan = db.log_installment_payment(plan_id, g.shop_id, amount, paid_day.strftime("%Y-%m-%d"),
                                      employee_id=g.employee_id, method=str(data.get("method") or "cash"))
    if not plan:
        return jsonify({"ok": False, "error": "долг не найден"}), 404
    if plan.get("error") == "overpay":
        return jsonify({"ok": False, "error": "overpay", "remaining": plan["remaining"]}), 400
    if plan.get("error"):
        return jsonify({"ok": False, "error": "долг уже закрыт"}), 400
    return jsonify({"ok": True, "plan": plan})


@app.route("/api/debts/<int:plan_id>/payments/<int:payment_id>/cancel", methods=["POST"])
@login_required
@employee_blocked
def api_cancel_debt_payment(plan_id, payment_id):
    plan = db.cancel_installment_payment(plan_id, g.shop_id, payment_id)
    if not plan:
        return jsonify({"ok": False, "error": "долг не найден"}), 404
    if plan.get("error") == "written_off":
        return jsonify({"ok": False, "error": "долг списан — платежи по нему не отменяются"}), 400
    if plan.get("error"):
        return jsonify({"ok": False, "error": "платёж не найден или уже отменён"}), 404
    return jsonify({"ok": True, "plan": plan})


@app.route("/api/debts/<int:plan_id>/writeoff", methods=["POST"])
@login_required
@employee_blocked
def api_writeoff_debt(plan_id):
    data = request.get_json(silent=True) or {}
    plan = db.write_off_installment(plan_id, g.shop_id, data.get("reason"))
    if not plan:
        return jsonify({"ok": False, "error": "долг не найден"}), 404
    if plan.get("error"):
        return jsonify({"ok": False, "error": "долг уже закрыт"}), 400
    return jsonify({"ok": True, "plan": plan})


@app.route("/api/debts/<int:plan_id>/payments")
@login_required
def api_debt_payments(plan_id):
    return jsonify(db.get_installment_payments(plan_id, g.shop_id))


# ============ Рассылки ============

@app.route("/api/broadcast/recipients")
@login_required
def api_broadcast_recipients():
    return jsonify({"count": len(db.get_all_linked_clients(g.shop_id))})


@app.route("/api/broadcast/history")
@login_required
def api_broadcast_history():
    return jsonify(db.get_recent_broadcasts(g.shop_id))


BROADCAST_MAX_LEN = 3500   # у Telegram предел 4096 символов на сообщение


@app.route("/api/broadcast", methods=["POST"])
@login_required
@employee_blocked
def api_broadcast_create():
    data = request.get_json(force=True, silent=True) or {}
    message = str(data.get("message") or "").strip()
    if not message:
        return jsonify({"ok": False, "error": "empty message"}), 400
    if len(message) > BROADCAST_MAX_LEN:
        return jsonify({"ok": False, "error": g.T["broadcast_too_long"].format(n=BROADCAST_MAX_LEN)}), 400
    # частые рассылки — клиенты блокируют бота, и Telegram может закрыть его
    # для всех точек сразу; поэтому не больше одной в очереди и N в сутки
    if not db.broadcast_allowed(g.shop_id):
        return jsonify({"ok": False, "error": g.T["broadcast_limit"].format(n=db.BROADCAST_PER_DAY)}), 429
    broadcast_id = db.create_broadcast(g.shop_id, message)
    return jsonify({"ok": True, "id": broadcast_id})


# ============ Экспорт / бэкап ============

@app.route("/api/stats")
@login_required
@employee_blocked
def api_stats():
    result = db.get_revenue_stats(g.shop_id)
    result["comparison"] = db.get_revenue_comparison(g.shop_id)
    return jsonify(result)


@app.route("/api/stats/day")
@login_required
@employee_blocked
def api_stats_day():
    """Подробно за день (по умолчанию — сегодня): машины и работы, оплаты,
    погашенные долги, расходы, оплаты поставщикам. Цен закупки в ответе нет."""
    day = (request.args.get("date") or "").strip()[:10] or datetime.now().strftime("%Y-%m-%d")
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return jsonify({"ok": False, "error": "неверная дата"}), 400
    sid = g.shop_id
    scope = (request.args.get("scope") or "").strip()
    if scope:
        # главный смотрит день своего филиала (одна точка, не «вся сеть»)
        shop_ids = None if (g.is_branch or g.is_employee or scope == "all") else _resolve_network_scope(scope)
        if not shop_ids:
            return jsonify({"ok": False, "error": "нет доступа к этой точке"}), 403
        sid = shop_ids[0]
    result = db.get_day_details(sid, day)
    result["ok"] = True
    return jsonify(result)


@app.route("/api/aggregated_stats")
@login_required
@profit_blocked
def api_aggregated_stats():
    """Для главного аккаунта — сложенные выручка и прибыль по нему самому и
    всем его филиалам вместе, плюс разбивка кто сколько продал по отдельности.
    Для точки без филиалов просто вернёт её же собственные числа (сумма по
    пустому списку филиалов — это она сама)."""
    branches = db.get_branches(g.shop_id)
    return jsonify({
        "has_branches": len(branches) > 0,
        "branch_count": len(branches),
        "revenue": db.get_aggregated_revenue_stats(g.shop_id),
        "profit": db.get_aggregated_profit_stats(g.shop_id),
        "breakdown": db.get_branch_breakdown_stats(g.shop_id),
        "shops": db.network_shops(g.shop_id) if branches else [],
    })


@app.route("/api/aggregated_stats/range")
@login_required
@profit_blocked
def api_aggregated_stats_range():
    """То же самое, но за произвольный период — для календаря на вкладке
    'Все филиалы', как и у собственной статистики."""
    date_from = request.args.get("from", "")
    date_to = request.args.get("to", "")
    if not _valid_days(date_from, date_to):
        return jsonify({"ok": False, "error": "invalid date"}), 400
    return jsonify({
        "ok": True,
        "revenue": db.get_aggregated_revenue_range(g.shop_id, date_from, date_to),
        "profit": db.get_aggregated_profit_range(g.shop_id, date_from, date_to),
        "breakdown": db.get_branch_breakdown_range(g.shop_id, date_from, date_to),
    })


@app.route("/api/my_branches")
@login_required
@profit_blocked
def api_my_branches():
    """Список филиалов главного аккаунта со сводкой по складу — для панели
    управления ценами закупки. Филиалу самому это не нужно (заблокировано
    profit_blocked)."""
    branches = db.get_branches(g.shop_id)
    summary = {s["id"]: s for s in db.get_branch_warehouse_summary(g.shop_id)}
    result = []
    for b in branches:
        s = summary.get(b["id"], {"product_count": 0, "missing_price_count": 0, "stock_value": 0})
        result.append({
            "id": b["id"], "shop_name": b["shop_name"], "username": b["username"],
            "product_count": s["product_count"], "missing_price_count": s["missing_price_count"],
            "stock_value": s.get("stock_value", 0),
        })
    return jsonify(result)


@app.route("/api/warehouse/values")
@login_required
@profit_blocked
def api_warehouse_values():
    """Сколько денег в товаре (по цене закупки): основной склад, магазин,
    каждый филиал и вся сеть. Только хозяину главной / самостоятельной точки."""
    denied = _warehouse_required()
    if denied:
        return denied
    return jsonify({"ok": True, **db.stock_value_breakdown(g.shop_id), "usd_rate": db.shop_usd_rate(g.shop_id)})


@app.route("/api/branches/<int:branch_id>/products")
@login_required
@profit_blocked
def api_branch_products(branch_id):
    """Главный аккаунт смотрит склад конкретного своего филиала — с ценой
    закупки, которую сам филиал не видит. Проверяем, что это реально его
    филиал, а не чужая точка."""
    if not db.is_branch_of(branch_id, g.shop_id):
        return jsonify({"ok": False, "error": "это не ваш филиал"}), 403
    return jsonify(db.list_products(branch_id))


@app.route("/api/branches/<int:branch_id>/products/<int:product_id>/purchase_price", methods=["POST"])
@login_required
@profit_blocked
def api_set_branch_purchase_price(branch_id, product_id):
    if not db.is_branch_of(branch_id, g.shop_id):
        return jsonify({"ok": False, "error": "это не ваш филиал"}), 403
    data = request.get_json(force=True)
    try:
        purchase_price = int(data["purchase_price"]) if data.get("purchase_price") not in (None, "") else None
    except (ValueError, TypeError):
        return jsonify({"ok": False, "error": "неверная цена"}), 400
    ok = db.set_product_purchase_price(product_id, branch_id, purchase_price)
    if not ok:
        return jsonify({"ok": False, "error": "товар не найден"}), 404
    return jsonify({"ok": True})


@app.route("/api/stats/brands")
@login_required
@employee_blocked
def api_stats_brands():
    """Топ-10 брендов по каждой категории (масла, антифриз, фильтры...) за период."""
    date_from = request.args.get("from", "")
    date_to = request.args.get("to", "")
    if not _valid_days(date_from, date_to):
        return jsonify({"ok": False, "error": "invalid date"}), 400
    scope = request.args.get("scope", "")
    if scope:
        # сводка по сети — только главному аккаунту и только по своим филиалам
        if g.is_branch:
            return jsonify({"ok": False, "error": "недоступно для этого аккаунта"}), 403
        shop_ids = _resolve_network_scope(scope)
        if not shop_ids:
            return jsonify({"ok": False, "error": "нет доступа к этой точке"}), 403
    else:
        shop_ids = [g.shop_id]
    result = db.get_brand_breakdown(shop_ids, date_from, date_to, limit=10)
    result["ok"] = True
    return jsonify(result)


def _resolve_network_scope(scope: str):
    """'all' — главный + все его филиалы; число — одна точка, но только если это
    сам главный или ЕГО филиал (чужой филиал подставить нельзя)."""
    if scope == "all":
        return [g.shop_id] + [b["id"] for b in db.get_branches(g.shop_id)]
    try:
        sid = int(scope)
    except (TypeError, ValueError):
        return None
    if sid == g.shop_id or db.is_branch_of(sid, g.shop_id):
        return [sid]
    return None


@app.route("/api/network/overview")
@login_required
@profit_blocked
def api_network_overview():
    """Полная картина по сети филиалов (или по одному филиалу) для главного."""
    shop_ids = _resolve_network_scope(request.args.get("scope", "all"))
    if not shop_ids:
        return jsonify({"ok": False, "error": "нет доступа к этой точке"}), 403
    result = db.get_network_overview(shop_ids)
    result["shops"] = db.network_shops(g.shop_id)
    result["ok"] = True
    return jsonify(result)


@app.route("/api/network/compare")
@login_required
@profit_blocked
def api_network_compare():
    """Сравнение филиалов между собой за неделю/месяц/год."""
    result = db.get_network_compare(g.shop_id, request.args.get("period", "month"))
    result["ok"] = True
    return jsonify(result)


@app.route("/api/stats/range")
@login_required
@employee_blocked
def api_stats_range():
    date_from = request.args.get("from", "")
    date_to = request.args.get("to", "")
    if not _valid_days(date_from, date_to):
        return jsonify({"ok": False, "error": "invalid date"}), 400
    result = db.get_revenue_range(g.shop_id, date_from, date_to)
    result["ok"] = True
    # график по дням разворачивает каждый день диапазона — при случайно
    # огромном периоде (например, опечатка в годе) это могло бы дать
    # десятки тысяч точек; сами суммы (revenue/top_products/прибыль) не
    # затронуты, они считаются агрегатно, а не по дням
    span_days = (datetime.strptime(date_to, "%Y-%m-%d") - datetime.strptime(date_from, "%Y-%m-%d")).days
    result["daily_revenue"] = db.get_daily_revenue_range(g.shop_id, date_from, date_to) if 0 <= span_days <= 730 else []
    result["top_products"] = db.get_top_products_by_qty_range(g.shop_id, date_from, date_to, limit=5)
    if not g.is_branch:
        pb = db.get_profit_breakdown(g.shop_id, date_from, date_to)
        expenses = sum(e["amount"] for e in db.get_expenses(g.shop_id, date_from, date_to))
        result["profit"] = pb["profit"]
        result["goods_profit"] = pb["goods_profit"]
        result["services"] = pb["services"]
        result["unpriced"] = pb["unpriced"]
        result["discounts"] = pb["discounts"]
        result["markups"] = pb["markups"]
        result["bonuses"] = pb["bonuses"]
        result["expenses"] = expenses
        result["net_profit"] = pb["profit"] - expenses
        usd = db.profit_usd_range(g.shop_id, date_from, date_to)
        result["profit_usd"] = usd["profit_usd"]
        result["net_profit_usd"] = usd["net_usd"]
    return jsonify(result)


@app.route("/api/stats/analytics")
@login_required
@employee_blocked
def api_stats_analytics():
    """Новый уровень статистики: план и прогноз, сравнение 30 дней, вязкости,
    клиенты, загрузка по дням и часам, фильтр к маслу. Без закупки."""
    return jsonify({"ok": True, **db.stats_analytics(g.shop_id)})


@app.route("/api/stats/pulse")
@login_required
@employee_blocked
def api_stats_pulse():
    """Блок «Сегодня» (выручка по часам против вчера, из чего выручка,
    мастера дня) и столбики карточки «Неделя / Месяц / Год». Без закупки."""
    scope = (request.args.get("scope") or "").strip()
    if scope:
        # главный: «Сегодня» по всей сети или по одному своему филиалу
        shop_ids = None if (g.is_branch or g.is_employee) else _resolve_network_scope(scope)
        if not shop_ids:
            return jsonify({"ok": False, "error": "нет доступа к этой точке"}), 403
        if len(shop_ids) == 1:
            return jsonify({"ok": True, **db.stats_pulse(shop_ids[0])})
        names = {sh["id"]: sh["name"] for sh in db.network_shops(g.shop_id)}
        parts = []
        for sid in shop_ids:
            p = db.stats_pulse(sid)
            for m in p["masters"]:
                m["name"] = f"{m['name']} · {names.get(sid, '')}"
            parts.append(p)
        return jsonify({"ok": True, **db.merge_pulses(parts)})
    return jsonify({"ok": True, **db.stats_pulse(g.shop_id)})


@app.route("/api/stats/plan", methods=["POST"])
@login_required
@employee_blocked
def api_stats_plan():
    data = request.get_json(force=True) or {}
    try:
        amount = int(float(data.get("amount") or 0))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "bad amount"}), 400
    if amount < 0 or amount > 10 ** 13:
        return jsonify({"ok": False, "error": "bad amount"}), 400
    db.set_month_plan(g.shop_id, amount or None)
    return jsonify({"ok": True})


@app.route("/api/stats/directions")
@login_required
@employee_blocked
def api_stats_directions():
    """Выручка по направлениям: масло / шиномонтаж / запчасти. Только суммы
    продаж, без закупки — можно и филиалу."""
    date_from = request.args.get("from", "")
    date_to = request.args.get("to", "")
    if not _valid_days(date_from, date_to):
        return jsonify({"ok": False, "error": "invalid date"}), 400
    return jsonify({"ok": True, "dirs": db.get_direction_range(g.shop_id, date_from, date_to)})


@app.route("/api/stats/dir")
@login_required
@employee_blocked
def api_stats_dir():
    """Вкладки «Шиномонтаж» и «Запчасти» в «Статистике». Прибыль и стоимость
    склада — только главной/одиночной точке со складом (не филиалу)."""
    dr = request.args.get("dir", "")
    shop = db.get_shop(g.shop_id) or {}
    if dr not in ("tire", "part") or not db.shop_dirs(shop).get(dr):
        return jsonify({"ok": False, "error": "not enabled"}), 400
    with_profit = bool(shop.get("warehouse_enabled")) and not g.is_branch
    return jsonify({"ok": True, **db.dir_analytics(g.shop_id, dr, with_profit=with_profit)})


@app.route("/api/sms_settings", methods=["POST"])
@login_required
@employee_blocked
def api_sms_settings():
    shop = db.get_shop(g.shop_id)
    if not shop or not shop.get("sms_enabled"):
        return jsonify({"ok": False, "error": "SMS не включены для вашей точки"}), 403
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip()
    password = data.get("password") or ""
    if not email:
        return jsonify({"ok": False, "error": "укажите email от Eskiz"}), 400
    if not password:
        # пароль не прислан -> оставляем прежний, меняем только email
        _, existing_password = db.get_shop_eskiz_credentials(g.shop_id)
        password = existing_password or ""
    if not password:
        return jsonify({"ok": False, "error": "укажите пароль от Eskiz"}), 400
    db.set_shop_eskiz_credentials(g.shop_id, email, password)
    return jsonify({"ok": True})


def _warehouse_required():
    shop = db.get_shop(g.shop_id)
    if not shop or not shop.get("warehouse_enabled"):
        return jsonify({"ok": False, "error": "Склад не включён для вашей точки"}), 403
    return None


def _store_on(shop) -> bool:
    """Включён ли «Склад магазина» (нужен и сам склад)."""
    return bool(shop and shop.get("warehouse_enabled") and shop.get("store_enabled"))


@app.route("/api/frequent_items")
@login_required
def api_frequent_items():
    """«Часто берут» по категориям для формы замены (только цены продажи)."""
    try:
        return jsonify(db.get_frequent_items(g.shop_id))
    except Exception as e:
        logger.warning(f"frequent_items: {e}")
        return jsonify({})


@app.route("/api/products")
@login_required
def api_list_products():
    products = db.list_products(g.shop_id)
    if g.is_employee or g.is_branch:
        for p in products:
            p.pop("purchase_price", None)
    if g.is_employee and _store_on(db.get_shop(g.shop_id)):
        # сотрудник работает только с магазином — основной склад ему не виден
        for p in products:
            p["stock_qty"] = p.get("shop_qty") or 0
    return jsonify(products)


# ---------- «Склад магазина» ----------
STORE_EMPLOYEE_FIELDS = ("id", "name", "category", "unit", "sell_price", "shop_qty", "per_day",
                         "store_days_left", "store_status")


@app.route("/api/store/overview")
@login_required
def api_store_overview():
    """Склад магазина. Хозяину — всё (включая остаток основного склада и
    подсказку, сколько перенести); сотруднику — только магазин."""
    shop = db.get_shop(g.shop_id)
    if not _store_on(shop):
        return jsonify({"ok": False, "error": "Склад магазина не включён"}), 403
    result = db.get_warehouse_overview(g.shop_id)
    s = result["summary"]
    summary = {"product_count": s["product_count"], "store_low_count": s["store_low_count"],
               "store_out_count": s["store_out_count"]}
    if g.is_employee:
        products = [{k: p.get(k) for k in STORE_EMPLOYEE_FIELDS} for p in result["products"]]
    else:
        summary["store_suggest_count"] = s["store_suggest_count"]
        products = result["products"]
        if g.is_branch:
            for p in products:
                p.pop("purchase_price", None)
                p.pop("margin_pct", None)
    return jsonify({"ok": True, "products": products, "summary": summary})


@app.route("/api/store/move", methods=["POST"])
@login_required
@employee_blocked
def api_store_move():
    """Перенос основной склад → магазин (back=true — обратно). Только хозяин."""
    if not _store_on(db.get_shop(g.shop_id)):
        return jsonify({"ok": False, "error": "Склад магазина не включён"}), 403
    data = request.get_json(force=True) or {}
    lines = [(l.get("product_id"), l.get("qty")) for l in (data.get("lines") or []) if isinstance(l, dict)]
    res = db.move_to_store(g.shop_id, lines, back=bool(data.get("back")))
    if res.get("ok"):
        return jsonify(res)
    err = res.get("error")
    msg = {"empty": g.T.get("st_err_empty", "empty"), "bad_qty": g.T.get("st_err_qty", "bad qty"),
           "not_found": g.T.get("st_err_not_found", "not found")}.get(err)
    if err == "not_enough":
        msg = g.T.get("st_err_not_enough", "{name}: {n}").replace("{name}", res.get("name") or "") \
            .replace("{n}", f"{res.get('available'):g}")
    return jsonify({"ok": False, "error": msg or err}), 400


@app.route("/api/store/count/<int:product_id>", methods=["POST"])
@login_required
@employee_blocked
def api_store_count(product_id):
    """Пересчёт магазина по факту (найдено/пропало). Только хозяин."""
    if not _store_on(db.get_shop(g.shop_id)):
        return jsonify({"ok": False, "error": "Склад магазина не включён"}), 403
    data = request.get_json(force=True) or {}
    try:
        qty = float(data.get("qty"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": PRODUCT_EDIT_ERRORS["bad_qty"]}), 400
    ok, err = db.set_store_count(product_id, g.shop_id, qty, data.get("reason"))
    if not ok:
        return jsonify({"ok": False, "error": PRODUCT_EDIT_ERRORS.get(err, err)}), (404 if err == "not_found" else 400)
    return jsonify({"ok": True})


@app.route("/api/products", methods=["POST"])
@login_required
@employee_blocked
def api_create_product():
    denied = _warehouse_required()
    if denied:
        return denied
    data = request.get_json(force=True)
    try:
        category = data["category"]
        name = data["name"].strip()
        if not name:
            return jsonify({"ok": False, "error": "укажите название товара"}), 400
        if category == "other":
            unit = "pc" if data.get("unit") == "pc" else "l"
        else:
            unit = "pc" if category.startswith("filter_") else "l"
        sell_price = _money_or_none(data.get("sell_price"))
        purchase_price = _money_or_none(data.get("purchase_price"))
        if g.is_branch:
            purchase_price = None  # филиал не вписывает цену закупки — это делает только главный аккаунт
        initial_stock = float(data["initial_stock"]) if data.get("initial_stock") not in (None, "") else 0
        purchase_currency = "USD" if data.get("purchase_currency") == "USD" and not g.is_branch else None
        purchase_usd = float(data["purchase_usd"]) if purchase_currency and data.get("purchase_usd") not in (None, "") else None
        if (purchase_usd is not None and not 0 <= purchase_usd < 10 ** 7) or not 0 <= initial_stock < 10 ** 7:
            raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return jsonify({"ok": False, "error": "неверные данные"}), 400
    if db.find_product(g.shop_id, category, name):
        # второй такой же товар раздвоил бы остаток и продажи — пополняем имеющийся
        return jsonify({"ok": False, "error": PRODUCT_EDIT_ERRORS["duplicate"]}), 400
    product = db.create_product(g.shop_id, category, name, unit, sell_price, purchase_price, initial_stock,
                                purchase_currency=purchase_currency, purchase_usd=purchase_usd,
                                dir=str(data.get("dir") or ""))
    # новинка, заведённая прямо из заказа поставщику, сразу закрепляется за ним
    if data.get("supplier_id") not in (None, "") and not g.is_branch:
        try:
            if db.set_product_supplier(g.shop_id, product["id"], int(data["supplier_id"])):
                product["supplier_id"] = int(data["supplier_id"])
        except (TypeError, ValueError):
            pass
    return jsonify({"ok": True, "product": product})


PRODUCT_EDIT_ERRORS = {
    "not_found": "товар не найден",
    "empty_name": "укажите название",
    "duplicate": "товар с таким названием и типом уже есть на складе",
    "bad_price": "цена не может быть отрицательной",
    "bad_qty": "остаток не может быть отрицательным",
}


def _apply_product_edit(shop_id: int, product_id: int, data: dict, allow_purchase: bool):
    """Общая логика изменения товара — для своего склада и для склада филиала
    (главным аккаунтом). Цена закупки меняется только если allow_purchase.
    Остаток — отдельной корректировкой с записью в историю."""
    try:
        name = data.get("name")
        sell_price = _money_or_none(data.get("sell_price"), minus=True)      # минус отклонит update_product
        purchase_price = _money_or_none(data.get("purchase_price"), minus=True) if allow_purchase else None
        clear_purchase = allow_purchase and "purchase_price" in data and data.get("purchase_price") in (None, "")
        stock_qty = float(data["stock_qty"]) if data.get("stock_qty") not in (None, "") else None
        currency = data.get("purchase_currency") if allow_purchase and data.get("purchase_currency") in ("USD", "UZS") else None
        purchase_usd = float(data["purchase_usd"]) if currency == "USD" and data.get("purchase_usd") not in (None, "") else None
    except (ValueError, TypeError, OverflowError):
        return jsonify({"ok": False, "error": "неверные данные"}), 400
    if stock_qty is not None and not 0 <= stock_qty < 10 ** 7:
        # остаток проверяем ДО цены и названия: ошибка не должна сохранять половину правки
        return jsonify({"ok": False, "error": PRODUCT_EDIT_ERRORS["bad_qty"]}), 400
    if sell_price is not None and shop_id == g.shop_id and not prices.may_edit(shop_id):
        # филиал: прежнюю цену меняет только главный; пустую вписать можно
        cur = db.get_product(product_id, shop_id)
        if cur and cur.get("sell_price") is not None and cur["sell_price"] != sell_price:
            return jsonify({"ok": False, "error": prices_routes.LOCKED}), 403
    ok, err = db.update_product(product_id, shop_id, name=name, sell_price=sell_price,
                                purchase_price=purchase_price, clear_purchase_price=clear_purchase,
                                purchase_currency=currency, purchase_usd=purchase_usd, by_shop_id=g.shop_id)
    if not ok:
        return jsonify({"ok": False, "error": PRODUCT_EDIT_ERRORS.get(err, err)}), (404 if err == "not_found" else 400)
    if "dir" in data:
        db.set_product_dir(product_id, shop_id, str(data.get("dir") or ""))
    if stock_qty is not None:
        ok, err = db.set_stock_count(product_id, shop_id, stock_qty, data.get("stock_reason"))
        if not ok:
            return jsonify({"ok": False, "error": PRODUCT_EDIT_ERRORS.get(err, err)}), 400
    # в каких филиалах цена другая и никто не решил, своя ли она, — спросит окно
    conf = prices.conflicts(shop_id, [product_id]) if sell_price is not None and not g.is_branch else []
    kept = prices.kept(shop_id, [product_id]) if sell_price is not None and not g.is_branch and shop_id == g.shop_id else 0
    return jsonify({"ok": True, "conflicts": conf, "kept": kept})


@app.route("/api/products/<int:product_id>", methods=["PUT"])
@login_required
@employee_blocked
def api_update_product(product_id):
    """Изменить товар своего склада. Филиал меняет название, цену продажи и
    остаток; цену закупки — только главный или самостоятельная точка."""
    return _apply_product_edit(g.shop_id, product_id, request.get_json(force=True), allow_purchase=not g.is_branch)


@app.route("/api/branches/<int:branch_id>/products/<int:product_id>", methods=["PUT"])
@login_required
@profit_blocked
def api_update_branch_product(branch_id, product_id):
    """Главный аккаунт меняет товар на складе своего филиала (включая закупку)."""
    if not db.is_branch_of(branch_id, g.shop_id):
        return jsonify({"ok": False, "error": "это не ваш филиал"}), 403
    return _apply_product_edit(branch_id, product_id, request.get_json(force=True), allow_purchase=True)


@app.route("/api/products/<int:product_id>", methods=["DELETE"])
@login_required
@employee_blocked
def api_delete_product(product_id):
    ok = db.delete_product(product_id, g.shop_id)
    if not ok:
        return jsonify({"ok": False, "error": "товар не найден"}), 404
    return jsonify({"ok": True})


def _money_or_none(v, minus=False):
    """Цена из формы: «12500», 12500.4, пусто → None. Отрицательная, NaN и
    «бесконечность» — ValueError."""
    if v in (None, ""):
        return None
    n = float(v)
    if not (-10 ** 11 if minus else 0) <= n < 10 ** 11:
        raise ValueError
    return int(round(n))


def _restock_args(data: dict):
    """Количество, закупка и дата прихода. Количество None — не больше нуля;
    отрицательная цена, выдуманная или будущая дата — ошибка."""
    quantity = float(data["quantity"])
    if not 0 < quantity < 10 ** 7:
        quantity = None
    price = int(round(float(data["purchase_price"]))) if data.get("purchase_price") not in (None, "") else None
    usd = float(data["purchase_usd"]) if data.get("purchase_usd") not in (None, "") else None
    if (price is not None and price < 0) or (usd is not None and not 0 <= usd < 10 ** 7):
        raise ValueError
    day = data.get("restock_date") or None
    if day and (not _valid_days(day) or day > datetime.now().strftime("%Y-%m-%d")):
        raise ValueError
    return quantity, price, usd, day


@app.route("/api/products/<int:product_id>/restock", methods=["POST"])
@login_required
@employee_blocked
def api_restock_product(product_id):
    try:
        quantity, purchase_price, purchase_usd, restock_date = _restock_args(request.get_json(force=True))
    except (KeyError, ValueError, TypeError, OverflowError):
        return jsonify({"ok": False, "error": "неверные данные"}), 400
    if quantity is None:
        return jsonify({"ok": False, "error": "количество должно быть больше нуля"}), 400
    if g.is_branch:
        purchase_price = purchase_usd = None  # филиал не вписывает цену закупки при пополнении — только главный аккаунт
    ok = db.restock_product(product_id, g.shop_id, quantity, purchase_price, restock_date, purchase_usd=purchase_usd)
    if not ok:
        return jsonify({"ok": False, "error": "товар не найден"}), 404
    return jsonify({"ok": True})


@app.route("/api/warehouse/overview")
@login_required
@employee_blocked
def api_warehouse_overview():
    """Склад своей точки: товары с прогнозом + сводка. Филиалу закупочные
    цены и всё, что из них считается (стоимость, наценка), не отдаём."""
    denied = _warehouse_required()
    if denied:
        return denied
    result = db.get_warehouse_overview(g.shop_id)
    if not g.is_branch:
        result["summary"]["usd_reval"] = db.last_usd_revaluation(g.shop_id)
        result["summary"]["usd_setup_done"] = db.usd_setup_products(g.shop_id)["done"]
    if g.is_branch:
        for p in result["products"]:
            p.pop("purchase_price", None)
            p.pop("margin_pct", None)
        for k in ("stock_value", "retail_value", "potential_margin", "dead_value", "missing_price_count",
                  "main_value", "shop_value", "main_margin", "shop_margin"):
            result["summary"].pop(k, None)
    result["ok"] = True
    return jsonify(result)


@app.route("/api/warehouse/movements")
@login_required
@employee_blocked
def api_warehouse_movements():
    moves = db.get_stock_movements(g.shop_id)
    if g.is_branch:
        for m in moves:
            m.pop("purchase_price", None)
    return jsonify(moves)


@app.route("/api/branches/<int:branch_id>/warehouse")
@login_required
@profit_blocked
def api_branch_warehouse(branch_id):
    """Главный смотрит склад своего филиала так же подробно, как свой:
    сводка, прогноз, закупочные цены, движение товара."""
    if not db.is_branch_of(branch_id, g.shop_id):
        return jsonify({"ok": False, "error": "это не ваш филиал"}), 403
    result = db.get_warehouse_overview(branch_id)
    result["movements"] = db.get_stock_movements(branch_id)
    branch = db.get_shop(branch_id)
    result["name"] = branch.get("shop_name") or branch["username"]
    result["ok"] = True
    return jsonify(result)


@app.route("/api/branches/<int:branch_id>/products/<int:product_id>/restock", methods=["POST"])
@login_required
@profit_blocked
def api_branch_restock(branch_id, product_id):
    """Главный пополняет товар на складе своего филиала (с ценой закупки)."""
    if not db.is_branch_of(branch_id, g.shop_id):
        return jsonify({"ok": False, "error": "это не ваш филиал"}), 403
    try:
        quantity, purchase_price, purchase_usd, restock_date = _restock_args(request.get_json(force=True))
    except (KeyError, ValueError, TypeError, OverflowError):
        return jsonify({"ok": False, "error": "неверные данные"}), 400
    if quantity is None:
        return jsonify({"ok": False, "error": "количество должно быть больше нуля"}), 400
    ok = db.restock_product(product_id, branch_id, quantity, purchase_price, restock_date, purchase_usd=purchase_usd)
    if not ok:
        return jsonify({"ok": False, "error": "товар не найден"}), 404
    return jsonify({"ok": True})


@app.route("/api/warehouse/copy_catalog", methods=["POST"])
@login_required
@profit_blocked
def api_copy_catalog():
    """Скопировать товары главного в филиал (остаток 0, те же цены)."""
    data = request.get_json(force=True)
    try:
        branch_id = int(data["branch_id"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"ok": False, "error": "bad_request"}), 400
    cats = [c for c in (data.get("categories") or []) if isinstance(c, str)] or None
    result = db.copy_catalog_to_branch(g.shop_id, branch_id, cats)
    return jsonify(result), (200 if result.get("ok") else 403)


@app.route("/api/warehouse/ship_plan")
@login_required
@profit_blocked
def api_ship_plan():
    try:
        from_id, to_id = int(request.args["from"]), int(request.args["to"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"ok": False, "error": "bad_request"}), 400
    # отправителю всегда оставляем запас на месяц — иначе подсказка забирала у него всё
    result = db.get_ship_plan(g.shop_id, from_id, to_id, keep_reserve=True)
    return jsonify(result), (200 if result.get("ok") else 403)


@app.route("/api/warehouse/bulk_transfer", methods=["POST"])
@login_required
@profit_blocked
def api_bulk_transfer():
    """Накладная: много товаров из одной точки сети в другую одним действием."""
    data = request.get_json(force=True)
    try:
        result = db.bulk_transfer(g.shop_id, int(data["from_shop_id"]), int(data["to_shop_id"]), data.get("lines") or [])
    except (KeyError, TypeError, ValueError):
        return jsonify({"ok": False, "error": "bad_request"}), 400
    return jsonify(result), (200 if result.get("ok") else 400)


IMPORT_CATEGORY_KEYS = ["fluid_0", "fluid_1", "fluid_2", "fluid_3", "fluid_4",
                        "filter_0", "filter_1", "filter_2", "filter_3", "other"]


def _import_category_names() -> dict:
    """Название типа (как пишут люди, на русском или узбекском) → ключ."""
    names = {}
    for texts in i18n.TEXTS.values():
        for k in IMPORT_CATEGORY_KEYS[:-1]:
            if texts.get(k):
                names[texts[k].strip().lower()] = k
        other = (texts.get("wh_category_other") or "").replace("➕", "").strip().lower()
        if other:
            names[other] = "other"
            names[other.split("(")[0].strip()] = "other"
    for k in IMPORT_CATEGORY_KEYS:
        names[k] = k
    names.update({"прочее": "other", "другое": "other", "boshqa": "other"})
    return names


IMPORT_HEADER_HINTS = {
    "category": ("тип", "tur", "type", "категор"),
    "name": ("назв", "марк", "nom", "name", "tovar", "товар"),
    "unit": ("един", "birlik", "unit", "ед."),
    "sell_price": ("продаж", "sotish", "sell"),
    "purchase_price": ("закуп", "xarid", "purchase", "приход"),
    "quantity": ("колич", "остат", "miqdor", "qoldiq", "qty", "quantity"),
    "pack_size": ("тара", "idish", "pack size"),
    "packs": ("сколько канистр", "кол-во канистр", "nechta", "packs"),
}

# готовые объёмы тары в выпадающем списке шаблона (можно вписать и своё число)
IMPORT_PACK_SIZES = [4, 5, 1, 20, 200, 208]


@app.route("/api/products/import_template")
@login_required
@employee_blocked
def api_import_template():
    """Шаблон Excel для загрузки склада: колонки, список типов в выпадающем
    меню и лист с примером. Филиалу колонку цены закупки не даём."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.comments import Comment
    from openpyxl.utils import get_column_letter
    T = g.T
    # колонки: … | Тара, л | Сколько канистр | Количество (= канистры × тара)
    headers = [T["imp_col_type"], T["imp_col_name"], T["imp_col_unit"], T["imp_col_sell"]]
    widths = [22, 34, 10, 16]
    if not g.is_branch:
        headers.append(T["imp_col_buy"])
        widths.append(16)
    headers += [T["imp_col_pack"], T["imp_col_packs"], T["imp_col_qty"]]
    widths += [16, 14, 16]
    n = len(headers)
    L_pack, L_packs, L_qty = (get_column_letter(n - 2), get_column_letter(n - 1), get_column_letter(n))
    type_names = [T[k] for k in IMPORT_CATEGORY_KEYS[:-1]] + [T["imp_type_other"]]
    last_row = 2000

    def qty_formula(r):
        return f'=IF(AND(ISNUMBER({L_pack}{r}),ISNUMBER({L_packs}{r})),{L_pack}{r}*{L_packs}{r},"")'

    def put_headers(sheet, styled):
        for i, h in enumerate(headers, start=1):
            c = sheet.cell(row=1, column=i, value=h)
            c.font = Font(bold=True, color="FFFFFF") if styled else Font(bold=True)
            if styled:
                c.fill = fill
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for i, w in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(i)].width = w
        sheet.row_dimensions[1].height = 32

    wb = Workbook()
    ws = wb.active
    ws.title = T["imp_sheet_goods"]
    fill = PatternFill(start_color="0F52BA", end_color="0F52BA", fill_type="solid")
    auto_fill = PatternFill(start_color="EEF4FF", end_color="EEF4FF", fill_type="solid")
    put_headers(ws, True)
    ws.freeze_panes = "A2"
    ws[f"{L_pack}1"].comment = Comment(T["imp_note_pack"], "OilBook")
    ws[f"{L_packs}1"].comment = Comment(T["imp_note_packs"], "OilBook")
    ws[f"{L_qty}1"].comment = Comment(T["imp_note_qty"], "OilBook")
    # «Количество» считается само: канистры × объём тары. Можно затереть формулу
    # и вписать литры/штуки руками — сервер всё равно перепроверит
    for r in range(2, last_row + 1):
        c = ws[f"{L_qty}{r}"]
        c.value = qty_formula(r)
        c.fill = auto_fill

    lists = wb.create_sheet(T["imp_sheet_types"])
    for i, nm in enumerate(type_names, start=1):
        lists.cell(row=i, column=1, value=nm)
    lists.cell(row=1, column=3, value="л")
    lists.cell(row=2, column=3, value="шт")
    for i, v in enumerate(IMPORT_PACK_SIZES, start=1):
        lists.cell(row=i, column=5, value=v)
    lists.column_dimensions["A"].width = 26
    dv = DataValidation(type="list", formula1=f"='{T['imp_sheet_types']}'!$A$1:$A${len(type_names)}", allow_blank=True)
    dv_unit = DataValidation(type="list", formula1=f"='{T['imp_sheet_types']}'!$C$1:$C$2", allow_blank=True)
    # тара: список 4 / 5 / 1 / 20 / 200 / 208, но своё число тоже принимаем
    dv_pack = DataValidation(type="list", formula1=f"='{T['imp_sheet_types']}'!$E$1:$E${len(IMPORT_PACK_SIZES)}",
                             allow_blank=True, showErrorMessage=False)
    for v in (dv, dv_unit, dv_pack):
        ws.add_data_validation(v)
    dv.add(f"A2:A{last_row}")
    dv_unit.add(f"C2:C{last_row}")
    dv_pack.add(f"{L_pack}2:{L_pack}{last_row}")

    ex = wb.create_sheet(T["imp_sheet_example"])
    put_headers(ex, False)
    # [тип, название, ед., продажа, закупка, тара, канистр, количество(None = формула)]
    sample = [[T["fluid_0"], "MITANOL 5W-30 SL", "л", 100000, 80000, 4, 100, None],
              [T["fluid_0"], "GOLDEN BOOSTER 10W-40", "л", 90000, 70000, 5, 100, None],
              [T["fluid_0"], "LIMAN 15W-40", "л", 60000, 45000, 208, 2, None],
              [T["fluid_0"], "DELPIN 5W-40", "л", 95000, 75000, None, None, 35],
              [T["filter_0"], "ECO FILTER Spark", "шт", 30000, 12000, None, None, 50],
              [T["imp_type_other"], "Освежитель воздуха", "шт", 10000, 5000, None, None, 20]]
    for r_i, row in enumerate(sample, start=2):
        if g.is_branch:
            row = row[:4] + row[5:]
        for c_i, v in enumerate(row, start=1):
            ex.cell(row=r_i, column=c_i, value=v)
        if row[-1] is None:
            ex[f"{L_qty}{r_i}"] = qty_formula(r_i)
        ex[f"{L_qty}{r_i}"].fill = auto_fill

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="oilbook_sklad_shablon.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _read_import_sheet(file_storage):
    """Читает первый лист Excel: колонки узнаём по заголовкам (на русском или
    узбекском), поэтому подойдёт и шаблон, и свой прайс с похожими колонками."""
    from openpyxl import load_workbook
    from itertools import islice
    wb = load_workbook(file_storage, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    # читаем не больше 5001 строки и 40 колонок: файл в пару МБ может
    # содержать миллионы сжатых строк, и list() по всему листу съел бы память
    rows = list(islice(ws.iter_rows(values_only=True, max_col=40), 5001))
    if not rows:
        return None, "empty"
    header = [str(h or "").strip().lower() for h in rows[0]]
    colmap = {}
    for field, hints in IMPORT_HEADER_HINTS.items():
        for idx, h in enumerate(header):
            if idx in colmap.values():
                continue
            if any(hint in h for hint in hints):
                colmap[field] = idx
                break
    if "name" not in colmap or "category" not in colmap:
        return None, "no_columns"
    raw = []
    for r in rows[1:5001]:
        raw.append({f: (r[i] if i < len(r) else None) for f, i in colmap.items()})
    return raw, None


@app.route("/api/products/import_preview", methods=["POST"])
@login_required
@employee_blocked
def api_import_preview():
    denied = _warehouse_required()
    if denied:
        return denied
    f = request.files.get("file")
    if not f:
        return jsonify({"ok": False, "error": "no_file"}), 400
    try:
        raw, err = _read_import_sheet(f)
    except Exception:
        return jsonify({"ok": False, "error": "bad_file"}), 400
    if err:
        return jsonify({"ok": False, "error": err}), 400
    rows = db.parse_import_rows(raw, _import_category_names())
    existing = {(p["category"], " ".join(p["name"].upper().split())) for p in db.list_products(g.shop_id)}
    for r in rows:
        r["exists"] = bool(r.get("category")) and (r["category"], r["name"].upper()) in existing
        if g.is_branch:
            r["purchase_price"] = None
    return jsonify({"ok": True, "rows": rows})


@app.route("/api/products/import_apply", methods=["POST"])
@login_required
@employee_blocked
def api_import_apply():
    denied = _warehouse_required()
    if denied:
        return denied
    data = request.get_json(force=True)
    raw = data.get("rows") or []
    if not isinstance(raw, list) or len(raw) > 5000:
        return jsonify({"ok": False, "error": "bad_request"}), 400
    # всё проверяем заново на сервере — не доверяем тому, что прислал браузер
    rows = db.parse_import_rows(raw, _import_category_names())
    result = db.apply_import(g.shop_id, rows, allow_purchase=not g.is_branch)
    result["skipped_errors"] = sum(1 for r in rows if r["errors"])
    return jsonify(result)


@app.route("/api/warehouse/network")
@login_required
@profit_blocked
def api_warehouse_network():
    """Остатки всех складов сети — только для главного аккаунта."""
    result = db.get_network_stock_matrix(g.shop_id)
    result["ok"] = True
    return jsonify(result)


@app.route("/api/warehouse/transfer", methods=["POST"])
@login_required
@profit_blocked
def api_warehouse_transfer():
    """Перемещение товара между складами своей сети (делает только главный)."""
    data = request.get_json(force=True)
    try:
        result = db.transfer_stock(g.shop_id, int(data["from_shop_id"]), int(data["product_id"]),
                                   int(data["to_shop_id"]), float(data["quantity"]))
    except (KeyError, ValueError, TypeError):
        return jsonify({"ok": False, "error": "bad_request"}), 400
    return jsonify(result), (200 if result.get("ok") else 400)


@app.route("/api/restock_history")
@login_required
@employee_blocked
def api_restock_history():
    history = db.get_restock_history(g.shop_id)
    if g.is_branch:
        for r in history:
            r.pop("purchase_price", None)
    return jsonify(history)


# ---------- Поставщики и заказы поставщику (главная / самостоятельная точка) ----------

def _orders_allowed():
    """Заказы ведёт только главная или самостоятельная точка со складом:
    филиалу и сотруднику закрыто (profit_blocked), без склада — тоже."""
    return _warehouse_required()


@app.route("/api/suppliers")
@login_required
@profit_blocked
def api_list_suppliers():
    denied = _orders_allowed()
    if denied:
        return denied
    if request.args.get("archived"):
        return jsonify({"ok": True, "suppliers": [_public_supplier(x) for x in db.list_suppliers(g.shop_id, archived=True)]})
    sups = db.list_suppliers(g.shop_id)
    # сколько товара каждого поставщика лежит сейчас (по цене закупки, вся сеть)
    stock = db.supplier_stock(g.shop_id)
    empty = {"value": 0, "items": 0, "in_stock": 0, "missing": 0}
    for x in sups:
        x["stock"] = stock.get(x["id"], empty)
    with db.get_conn() as conn:
        archived = conn.execute("SELECT COUNT(*) FROM suppliers WHERE shop_id=? AND is_active=0", (g.shop_id,)).fetchone()[0]
    return jsonify({"ok": True, "suppliers": [_public_supplier(x) for x in sups],
                    "stock_total": sum(v["value"] for k, v in stock.items() if any(x["id"] == k for x in sups)),
                    "totals": db.supplier_totals(sups), "archived_count": archived,
                    "usd_rate": db.shop_usd_rate(g.shop_id),
                    "bot_ready": bool(BOT_TOKEN and BOT_USERNAME)})


@app.route("/api/suppliers/<int:supplier_id>/stock")
@login_required
@profit_blocked
def api_supplier_stock(supplier_id):
    """Что из товаров поставщика есть сейчас: по товарам и местам, на какую
    сумму по цене закупки."""
    denied = _orders_allowed()
    if denied:
        return denied
    if not db.get_supplier(g.shop_id, supplier_id, include_archived=True):
        return jsonify({"ok": False, "error": "not_found"}), 404
    return jsonify({"ok": True, **db.supplier_stock(g.shop_id, supplier_id), "usd_rate": db.shop_usd_rate(g.shop_id)})


@app.route("/api/suppliers/<int:supplier_id>/restore", methods=["POST"])
@login_required
@profit_blocked
def api_restore_supplier(supplier_id):
    denied = _orders_allowed()
    if denied:
        return denied
    result = db.restore_supplier(g.shop_id, supplier_id)
    return jsonify(result), (200 if result.get("ok") else (404 if result.get("error") == "not_found" else 400))


def _public_supplier(sup):
    """Поставщик для интерфейса: вместо chat_id и токена — признак «бот
    подключён» и ссылка для подключения."""
    if not sup:
        return None
    sup = dict(sup)
    sup["tg_connected"] = bool(sup.pop("tg_chat_id", None))
    sup.pop("link_token", None)
    return sup


@app.route("/api/suppliers/<int:supplier_id>/tg_link")
@login_required
@profit_blocked
def api_supplier_tg_link(supplier_id):
    denied = _orders_allowed()
    if denied:
        return denied
    if not BOT_USERNAME:
        return jsonify({"ok": False, "error": "no_bot"}), 400
    token = db.supplier_link_token(g.shop_id, supplier_id)
    if not token:
        return jsonify({"ok": False, "error": "not_found"}), 404
    return jsonify({"ok": True, "link": f"https://t.me/{BOT_USERNAME}?start=sup_{token}"})


@app.route("/api/suppliers/<int:supplier_id>/tg_unlink", methods=["POST"])
@login_required
@profit_blocked
def api_supplier_tg_unlink(supplier_id):
    denied = _orders_allowed()
    if denied:
        return denied
    if not db.unlink_supplier_telegram(g.shop_id, supplier_id):
        return jsonify({"ok": False, "error": "not_found"}), 404
    return jsonify({"ok": True})


@app.route("/api/suppliers", methods=["POST"])
@app.route("/api/suppliers/<int:supplier_id>", methods=["PUT"])
@login_required
@profit_blocked
def api_save_supplier(supplier_id=None):
    denied = _orders_allowed()
    if denied:
        return denied
    data = request.get_json(force=True) or {}
    cur = data.get("debt_currency") if features.enabled("supplier_v2", db.get_shop(g.shop_id) or {}) else None
    if cur == "USD" and not db.shop_usd_rate(g.shop_id):
        return jsonify({"ok": False, "error": "no_rate"}), 400
    ok, err, sid = db.save_supplier(g.shop_id, data, supplier_id)
    if not ok:
        return jsonify({"ok": False, "error": err}), (404 if err == "not_found" else 400)
    if cur:
        supplier_ledger.set_currency(g.shop_id, sid, cur)
    return jsonify({"ok": True, "id": sid})


@app.route("/api/suppliers/<int:supplier_id>", methods=["DELETE"])
@login_required
@profit_blocked
def api_delete_supplier(supplier_id):
    denied = _orders_allowed()
    if denied:
        return denied
    if not db.delete_supplier(g.shop_id, supplier_id):
        return jsonify({"ok": False, "error": "not_found"}), 404
    return jsonify({"ok": True})


@app.route("/api/suppliers/<int:supplier_id>/products", methods=["POST"])
@login_required
@profit_blocked
def api_assign_supplier_products(supplier_id):
    denied = _orders_allowed()
    if denied:
        return denied
    data = request.get_json(force=True) or {}
    before = {p["id"] for p in db.list_products(g.shop_id) if p.get("supplier_id") == supplier_id}
    result = db.assign_supplier_products(g.shop_id, supplier_id, data.get("product_ids") or [])
    if result.get("ok") and features.enabled("supplier_v2", db.get_shop(g.shop_id) or {}):
        # товар уже лежал на складе — окно спросит, должны ли ещё за него
        fresh = {p["id"] for p in db.list_products(g.shop_id) if p.get("supplier_id") == supplier_id} - before
        if fresh:
            result["opening"] = supplier_ledger.opening(g.shop_id, supplier_id, fresh)
    return jsonify(result), (200 if result.get("ok") else 404)


def _supplier_arg(raw):
    if raw in (None, "", "none", "null", "0", 0):
        return None
    return int(raw)


@app.route("/api/orders")
@login_required
@profit_blocked
def api_list_orders():
    denied = _orders_allowed()
    if denied:
        return denied
    try:
        limit = max(1, min(500, int(request.args.get("limit") or 40)))
    except ValueError:
        limit = 40
    return jsonify({"ok": True, "orders": db.list_orders(g.shop_id, limit), "total": db.count_orders(g.shop_id),
                    "has_branches": len(db.order_network(g.shop_id)) > 1})


@app.route("/api/orders/suggest")
@login_required
@profit_blocked
def api_suggest_order():
    denied = _orders_allowed()
    if denied:
        return denied
    try:
        supplier_id = _supplier_arg(request.args.get("supplier_id"))
    except ValueError:
        return jsonify({"ok": False, "error": "bad_request"}), 400
    if supplier_id and not db.get_supplier(g.shop_id, supplier_id):
        return jsonify({"ok": False, "error": "no_supplier"}), 404
    return jsonify(db.suggest_order(g.shop_id, supplier_id))


@app.route("/api/orders/<int:order_id>")
@login_required
@profit_blocked
def api_get_order(order_id):
    denied = _orders_allowed()
    if denied:
        return denied
    order = db.get_order(g.shop_id, order_id)
    if not order:
        return jsonify({"ok": False, "error": "not_found"}), 404
    shop = db.get_shop(g.shop_id) or {}
    order["shop"] = {"name": shop.get("shop_name") or shop.get("username"),
                     "address": shop.get("address"), "phone": shop.get("phone")}
    order["supplier"] = _public_supplier(order.get("supplier"))
    order["ok"] = True
    return jsonify(order)


def _order_message(order, shop) -> str:
    """Текст заказа для поставщика (на языке точки): только товары и
    количество — без цен и без разбивки по филиалам."""
    T = i18n.get_texts(shop.get("language") or "ru")
    def q(x):
        x = round(float(x or 0), 2)
        return f"{x:g}".replace(".", ",")
    stamp = (order.get("sent_at") or order.get("created_at") or "")[:10]
    date = f"{stamp[8:10]}.{stamp[5:7]}.{stamp[0:4]}" if len(stamp) == 10 else ""
    lines = [f"📦 {T['ord_title_n'].replace('{n}', str(order['number']))} — {shop.get('shop_name') or shop.get('username')}", date, ""]
    n = 0
    for ln in order["lines"]:
        if (ln.get("qty_ordered") or 0) > 0:
            n += 1
            unit = T["unit_pc"] if ln["unit"] == "pc" else T["unit_l"]
            lines.append(f"{n}. {ln['name']} — {q(ln['qty_ordered'])} {unit}")
    tail = []
    if shop.get("address"):
        tail.append(f"{T['ord_msg_address']}: {shop['address']}")
    if shop.get("phone"):
        tail.append(f"{T['ord_msg_phone']}: {shop['phone']}")
    if tail:
        lines += [""] + tail
    return "\n".join(lines)


@app.route("/api/orders/<int:order_id>/send_tg", methods=["POST"])
@login_required
@profit_blocked
def api_order_send_tg(order_id):
    """Заказ уходит поставщику в Telegram от бота — если поставщик подключён
    (один раз нажал Start по своей ссылке). При успехе заказ = «отправлен»."""
    denied = _orders_allowed()
    if denied:
        return denied
    order = db.get_order(g.shop_id, order_id)
    if not order:
        return jsonify({"ok": False, "error": "not_found"}), 404
    if order["status"] not in ("draft", "sent"):
        return jsonify({"ok": False, "error": "bad_status"}), 400
    sup = order.get("supplier") or {}
    if not sup.get("tg_chat_id"):
        return jsonify({"ok": False, "error": "tg_not_connected"}), 400
    if not order.get("sent_at"):
        order["sent_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not _send_telegram_message(sup["tg_chat_id"], _order_message(order, db.get_shop(g.shop_id) or {})):
        return jsonify({"ok": False, "error": "tg_failed"}), 502
    db.mark_order_sent(g.shop_id, order_id)
    return jsonify({"ok": True})


@app.route("/api/orders", methods=["POST"])
@app.route("/api/orders/<int:order_id>", methods=["PUT"])
@login_required
@profit_blocked
def api_save_order(order_id=None):
    denied = _orders_allowed()
    if denied:
        return denied
    data = request.get_json(force=True) or {}
    try:
        supplier_id = _supplier_arg(data.get("supplier_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "bad_request"}), 400
    result = db.save_order(g.shop_id, supplier_id, data.get("lines") or [], data.get("note"), order_id)
    if result.get("ok") and data.get("send"):
        db.mark_order_sent(g.shop_id, result["id"])
    return jsonify(result), (200 if result.get("ok") else 400)


def _order_action(fn, order_id, *args):
    denied = _orders_allowed()
    if denied:
        return denied
    result = fn(g.shop_id, order_id, *args)
    code = 200 if result.get("ok") else (404 if result.get("error") == "not_found" else 400)
    return jsonify(result), code


@app.route("/api/orders/<int:order_id>/sent", methods=["POST"])
@login_required
@profit_blocked
def api_order_sent(order_id):
    return _order_action(db.mark_order_sent, order_id)


@app.route("/api/orders/<int:order_id>", methods=["DELETE"])
@login_required
@profit_blocked
def api_cancel_order(order_id):
    return _order_action(db.cancel_order, order_id)


@app.route("/api/orders/<int:order_id>/receive", methods=["POST"])
@login_required
@profit_blocked
def api_receive_order(order_id):
    data = request.get_json(force=True) or {}
    resp, code = _order_action(db.receive_order, order_id, data.get("lines") or [])
    if code == 200 and data.get("paid_now"):
        # «Оплачено сразу» — долг по этому заказу сразу закрывается оплатой
        order = db.get_order(g.shop_id, order_id)
        amount = db.order_amount(g.shop_id, order_id)
        if order and order.get("supplier_id") and amount > 0:
            db.add_supplier_payment(g.shop_id, order["supplier_id"], "payment", amount,
                                    note=g.T["ord_title_n"].replace("{n}", str(order["number"])), order_id=order_id)
    return resp, code


@app.route("/api/suppliers/<int:supplier_id>/card")
@login_required
@profit_blocked
def api_supplier_card(supplier_id):
    denied = _orders_allowed()
    if denied:
        return denied
    try:
        offset = int(request.args.get("offset") or 0)
    except ValueError:
        offset = 0
    card = db.supplier_card(g.shop_id, supplier_id, request.args.get("year"), offset)
    if not card:
        return jsonify({"ok": False, "error": "not_found"}), 404
    card["supplier"] = _public_supplier(card["supplier"])
    card["usd_rate"] = db.shop_usd_rate(g.shop_id)
    card["ok"] = True
    return jsonify(card)


@app.route("/api/suppliers/<int:supplier_id>/payments", methods=["POST"])
@login_required
@profit_blocked
def api_supplier_payment(supplier_id):
    denied = _orders_allowed()
    if denied:
        return denied
    data = request.get_json(force=True) or {}
    result = db.add_supplier_payment(g.shop_id, supplier_id, data.get("kind") or "payment", data.get("amount"),
                                     data.get("date"), data.get("note"), currency=data.get("currency") or "UZS",
                                     amount_usd=data.get("amount_usd"), rate=data.get("rate"),
                                     method=data.get("method"), client_token=data.get("token"))
    return jsonify(result), (200 if result.get("ok") else (404 if result.get("error") == "not_found" else 400))


@app.route("/api/suppliers/<int:supplier_id>/payments/<int:payment_id>/cancel", methods=["POST"])
@app.route("/api/suppliers/<int:supplier_id>/payments/<int:payment_id>", methods=["DELETE"])
@login_required
@profit_blocked
def api_cancel_supplier_payment(supplier_id, payment_id):
    """Оплату не удаляем, а отменяем с причиной — запись остаётся в истории."""
    denied = _orders_allowed()
    if denied:
        return denied
    data = request.get_json(silent=True) or {}
    if not db.cancel_supplier_payment(g.shop_id, supplier_id, payment_id, data.get("reason")):
        return jsonify({"ok": False, "error": "not_found"}), 404
    return jsonify({"ok": True})


@app.route("/api/suppliers/<int:supplier_id>/statement.xlsx")
@login_required
@profit_blocked
def api_supplier_statement(supplier_id):
    """Акт сверки с поставщиком за период — Excel."""
    denied = _orders_allowed()
    if denied:
        return denied
    def _d(v):
        v = (v or "")[:10]
        try:
            datetime.strptime(v, "%Y-%m-%d")
            return v
        except ValueError:
            return None
    st = db.supplier_statement(g.shop_id, supplier_id, _d(request.args.get("from")), _d(request.args.get("to")))
    if not st:
        return jsonify({"ok": False, "error": "not_found"}), 404
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill
    T = g.T
    wb = Workbook()
    ws = wb.active
    ws.title = T["ss_sheet"]
    shop = db.get_shop(g.shop_id) or {}
    fmt_d = lambda d: f"{d[8:10]}.{d[5:7]}.{d[0:4]}" if d else ""
    period = f"{fmt_d(st['date_from']) or '…'} — {fmt_d(st['date_to']) or fmt_d(datetime.now().strftime('%Y-%m-%d'))}"
    ws.append([T["ss_title"]])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"{shop.get('shop_name') or shop.get('username') or ''} — {st['supplier']['name']}"])
    ws.append([f"{T['ss_period']}: {period}"])
    ws.append([])
    ws.append([T["ss_opening"], "", "", "", "", "", st["opening"]])
    ws.cell(ws.max_row, 1).font = Font(bold=True)
    usd_led = st["cur"] == "USD"
    m = lambda t: t.rsplit(",", 1)[0] + ", $" if usd_led else t
    head = [T["ss_date"], T["ss_op"], m(T["ss_debit"]), m(T["ss_credit"]), T["ss_rate"],
            T["sv_ss_uzs"] if usd_led else T["ss_usd"], m(T["ss_balance"]), T["ss_note"]]
    ws.append(head)
    hr = ws.max_row
    for c in range(1, len(head) + 1):
        ws.cell(hr, c).font = Font(bold=True, color="FFFFFF")
        ws.cell(hr, c).fill = PatternFill("solid", fgColor="0F52BA")
        ws.cell(hr, c).alignment = Alignment(wrap_text=True, vertical="center")
    methods = {"cash": T["sp_m_cash"], "card": T["sp_m_card"], "transfer": T["sp_m_transfer"]}
    for e in st["rows"]:
        if e["type"] == "order":
            op = T["ord_title_n"].replace("{n}", str(e["number"]))
        elif e["type"] == "payment":
            op = T["sd_payment"] + (f" ({methods[e['method']]})" if e.get("method") in methods else "")
        elif e["type"] == "return":
            op = T["sv_return"]
        elif e["type"] == "refund":
            op = T["sv_refund"]
        else:
            op = T["sd_charge"]
        pay = e["minus"]
        note = e.get("note") or ""
        if e.get("currency") == "USD" and e.get("amount_usd") is not None:
            note = (f"${e['amount_usd']:,.2f} " + note).strip()
        # доллар — валюта долга: суммы и остаток в $, а в столбце эквивалента — сумы
        ws.append([fmt_d(e["date"]), op, None if pay else e["value"], e["value"] if pay else None,
                   e.get("usd_rate"), e["amount"] if usd_led else e.get("usd"), e["balance"], note])
    ws.append([])
    ws.append([T["ss_closing"], "", "", "", "", "", st["closing"]])
    ws.cell(ws.max_row, 1).font = Font(bold=True)
    ws.cell(ws.max_row, 7).font = Font(bold=True)
    rate_now = db.shop_usd_rate(g.shop_id)
    if rate_now and not usd_led:
        ws.append([T["ss_closing_usd"].replace("{rate}", f"{rate_now:g}"), "", "", "", "", "", round(st["closing"] / rate_now, 2)])
    for row in ws.iter_rows(min_row=hr + 1):
        if len(row) >= 7 and row[2].value is not None or row[3].value is not None or row[6].value is not None:
            for idx in (2, 3, 6):
                row[idx].number_format = "#,##0.00" if usd_led else "#,##0"
            row[5].number_format = "#,##0" if usd_led else "#,##0.00"
            row[4].number_format = "#,##0.##"
    ws.cell(5, 7).number_format = "#,##0.00" if usd_led else "#,##0"
    for col, w in zip("ABCDEFGH", (12, 26, 16, 16, 10, 12, 16, 34)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    safe = "".join(ch for ch in st["supplier"]["name"] if ch.isalnum())[:30] or "supplier"
    return send_file(buf, as_attachment=True, download_name=f"akt_sverki_{safe}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/orders/<int:order_id>/distribute", methods=["POST"])
@login_required
@profit_blocked
def api_distribute_order(order_id):
    data = request.get_json(force=True) or {}
    return _order_action(db.distribute_order, order_id, data.get("lines") or [])


@app.route("/api/profit_stats")
@login_required
@profit_blocked
def api_profit_stats():
    res = db.get_profit_stats(g.shop_id)
    res["usd"] = db.profit_stats_usd(g.shop_id)
    return jsonify(res)


@app.route("/api/export")
@login_required
@employee_blocked
def api_export():
    import json
    data = db.export_shop_data(g.shop_id)
    if g.is_branch:
        # филиал не видит цену закупки — и в файле копии тоже
        for car in data.get("cars") or []:
            _strip_cost_price(car.get("oil_changes") or [])
    body = json.dumps(data, ensure_ascii=False, indent=2)
    filename = f"backup_shop_{g.shop_id}_{data['exported_at'][:10]}.json"
    return Response(
        body, mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@app.route("/api/export_excel")
@login_required
@employee_blocked
def api_export_excel():
    import io
    from datetime import datetime as _dt
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill
    import full_export

    rows = db.get_full_history_flat(g.shop_id)
    shop = db.get_shop(g.shop_id)
    X = full_export.texts(g.lang)

    wb = Workbook()
    ws = wb.active
    ws.title = X["sh_changes"][:31]

    headers = [X["date"], X["plate"], X["owner"], X["phone"], X["brand"], X["model"], X["mileage"], X["next_km"],
               X["service"], X["oil"], X["total"], X["next_date"], X["notes"]]
    header_font = Font(name="Arial", bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="3A5FCD", end_color="3A5FCD", fill_type="solid")
    for col_idx, title in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=title)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"

    body_font = Font(name="Arial", size=11)
    for row_idx, r in enumerate(rows, start=2):
        walkin = r["plate_number"] == db.WALKIN_PLATE   # служебная «машина»: ни номера, ни владельца
        values = [
            r["change_date"], X["walkin"] if walkin else r["plate_number"],
            "" if walkin else r["owner_name"] or "", "" if walkin else r["owner_phone"] or "",
            r["car_brand"] or "", r["car_model"] or "", r["mileage"], r["next_mileage"],
            full_export.service_label(r["service_type"], g.lang), r["oil_brand"] or "", r["cost"],
            r["next_change_date"] or "", r["notes"] or "",
        ]
        for col_idx, value in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            if cell.data_type == "f":   # имя или заметка, начатая с «=», — текст, а не формула
                cell.data_type = "s"
            cell.font = body_font
            if col_idx == 11 and value is not None:  # "Итого, сум"
                cell.number_format = "#,##0"

    widths = [12, 12, 20, 15, 14, 14, 12, 14, 22, 16, 13, 12, 24]
    for col_idx, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + col_idx)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    shop_name_part = (shop.get("shop_name") or "shop").replace(" ", "_") if shop else "shop"
    filename = f"{shop_name_part}_{_dt.now().strftime('%Y-%m-%d')}.xlsx"
    # Content-Disposition допускает только ASCII в filename="..." — название
    # точки почти всегда на кириллице, поэтому кодируем правильно (RFC 5987):
    # ASCII-заглушка для старых клиентов + filename*= с настоящим именем
    # в UTF-8 для всех современных браузеров.
    ascii_fallback = "history_export.xlsx"
    encoded_filename = urllib.parse.quote(filename)
    return Response(
        buf.read(),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded_filename}"
        }
    )


# ============ Админ-панель (платформа) ============

from admin_template import ADMIN_PAGE  # noqa: E402  (сам шаблон — в admin_template.py)
assert ADMIN_PAGE.count(_SW_SNIPPET) == 1
ADMIN_PAGE = ADMIN_PAGE.replace(_SW_SNIPPET, NET_GUARD_JS + _SW_SNIPPET, 1)

# ---------- Панель внутри Telegram (кнопка в боте → /tg) ----------
# Панель открывается как Telegram Mini App. Внутри Telegram: разворачиваем
# окно на весь экран, отключаем «закрытие свайпом вниз» (мешало листать),
# внешние ссылки открываем через Telegram, а файлы (Excel и т.п.) — скачать
# внутри Telegram нельзя, поэтому сервер присылает их в чат с ботом.
# Скрипт Telegram грузится только внутри Telegram — в браузере/приложении
# ничего не меняется. ВНИМАНИЕ: строка не raw — в JS без обратных слэшей.
TG_PANEL_JS = """<script>
(function () {
  var inTg = false;
  try {
    if (location.hash.indexOf('tgWebAppData') !== -1) sessionStorage.setItem('ob_tg', '1');
    inTg = !!(window.TelegramWebviewProxy || location.hash.indexOf('tgWebApp') !== -1 || sessionStorage.getItem('ob_tg') === '1');
  } catch (e) {}
  var DL_RE = /^[/](api[/]export(_excel)?|api[/]full_export|api[/]products[/]import_template|api[/]suppliers[/][0-9]+[/]statement[.]xlsx|api[/]admin[/]income[/]export|download[/]plate-agent[.]zip|download[/]oilbook-tv[.]bat)$/;
  function tg() { var w = window.Telegram && window.Telegram.WebApp; return (w && w.initData) ? w : null; }
  window.obDownload = function (u) { if (!(tg() && route(u, false))) location.href = u; };
  if (!inTg) return;
  document.documentElement.classList.add('in-tg');
  var TXT = { wait: {{ T.tgdl_wait|tojson }}, sent: {{ T.tgdl_sent|tojson }}, fail: {{ T.tgdl_fail|tojson }} };

  function toast(text, ms) {
    var el = document.getElementById('obTgToast');
    if (!el) {
      el = document.createElement('div'); el.id = 'obTgToast';
      el.style.cssText = 'position:fixed;left:50%;bottom:calc(90px + env(safe-area-inset-bottom));transform:translateX(-50%);max-width:88%;background:#0A2540;color:#fff;padding:11px 16px;border-radius:12px;font:600 14px/1.35 -apple-system,Segoe UI,Roboto,sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.25);z-index:99999;text-align:center;transition:opacity .2s;';
      document.body.appendChild(el);
    }
    el.textContent = text; el.style.opacity = '1';
    clearTimeout(el._t); el._t = setTimeout(function () { el.style.opacity = '0'; }, ms || 3500);
  }
  var busy = false;
  function sendFile(path) {
    var w = tg();
    if (busy || !w) return;
    busy = true; toast(TXT.wait, 20000);
    fetch('/api/tg/send_file', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-Telegram-Init-Data': w.initData },
      body: JSON.stringify({ path: path })
    }).then(function (r) { return r.json(); }).then(function (d) {
      var el = document.getElementById('obTgToast'); if (el) el.style.opacity = '0';
      var text = d.ok ? TXT.sent : (d.error || TXT.fail);
      try { w.HapticFeedback.notificationOccurred(d.ok ? 'success' : 'error'); } catch (e) {}
      try { w.showAlert(text); } catch (e) { toast(text, 6000); }
    }).catch(function () { toast(TXT.fail, 6000); }).then(function () { busy = false; });
  }
  // true — ссылку обработали сами (Telegram/файл в чат), false — пусть браузер
  function route(url, newWin) {
    var w = tg(); if (!w) return false;
    var a = document.createElement('a'); a.href = url;
    if (a.host === location.host) {
      if (DL_RE.test(a.pathname)) { sendFile(a.pathname + a.search); return true; }
      if (newWin) { w.openLink(a.href); return true; }
      return false;
    }
    if (a.hostname === 't.me' || a.hostname === 'telegram.me') { w.openTelegramLink(a.href); return true; }
    if (a.protocol === 'http:' || a.protocol === 'https:') { w.openLink(a.href); return true; }
    return false;  // tel:, mailto: и т.п. — как обычно
  }
  var origOpen = window.open;
  window.open = function (url) {
    try { if (url && route(String(url), true)) return null; } catch (e) {}
    return origOpen.apply(window, arguments);
  };
  document.addEventListener('click', function (e) {
    var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
    if (!a) return;
    var h = a.getAttribute('href') || '';
    if (!h || h.charAt(0) === '#' || h.indexOf('javascript:') === 0) return;
    try { if (route(a.href, a.target === '_blank')) { e.preventDefault(); e.stopPropagation(); } } catch (err) {}
  }, true);

  function setup() {
    var w = window.Telegram && window.Telegram.WebApp; if (!w) return;
    try { w.ready(); w.expand(); } catch (e) {}
    try { if (w.isVersionAtLeast('7.7')) w.disableVerticalSwipes(); } catch (e) {}
    try {
      var m = document.querySelector('meta[name=theme-color]');
      if (w.isVersionAtLeast('6.1')) {
        w.setHeaderColor(m ? m.content : '#0A2540');
        w.setBackgroundColor(getComputedStyle(document.body).backgroundColor || '#F1F5F9');
      }
    } catch (e) {}
  }
  if (window.Telegram && window.Telegram.WebApp) { setup(); return; }
  var s = document.createElement('script');
  s.src = 'https://telegram.org/js/telegram-web-app.js';
  s.onload = setup;
  document.head.appendChild(s);
})();
</script>
<style>html.in-tg .more-install, html.in-tg .tg-only-out { display:none !important; }
html.in-tg { color-scheme: light only; }</style>
"""
assert "\\" not in TG_PANEL_JS
assert PAGE.count("<!--__TG_PANEL_JS__-->") == 1
PAGE = PAGE.replace("<!--__TG_PANEL_JS__-->", TG_PANEL_JS, 1)
assert LOGIN_PAGE.count("</head>") == 1 and ADMIN_PAGE.count("</head>") == 1
# «Вход» открыт — на этом устройстве никто не вошёл: стираем списки, которые
# панель хранит для работы без интернета (клиенты, склад, цены). Неотправленные
# замены (ob_outbox_…) не трогаем — они уйдут, когда хозяин войдёт снова.
_FORGET_LISTS_JS = ("<script>try{Object.keys(localStorage).forEach(k=>{if(k.indexOf('ob_gc_')===0)"
                    "localStorage.removeItem(k);});}catch(e){}</script>\n")
LOGIN_PAGE = LOGIN_PAGE.replace("</head>", TG_PANEL_JS + _FORGET_LISTS_JS + "</head>", 1)
ADMIN_PAGE = ADMIN_PAGE.replace("</head>", TG_PANEL_JS + "</head>", 1)

# Заставка при запуске приложения с иконки (вариант 2: капля наполняется маслом).
# Показывается только в установленном приложении (standalone) и один раз за запуск:
# при переходах между страницами больше не появляется. Исчезает, когда страница
# загрузилась (но не раньше, чем капля наполнится), максимум через 10 секунд.
SPLASH_HTML = """
<script>
(function(){try{
  var sa=(window.matchMedia&&window.matchMedia('(display-mode: standalone)').matches)||window.navigator.standalone===true;
  if(sa&&!sessionStorage.getItem('ob_splash')){sessionStorage.setItem('ob_splash','1');document.documentElement.classList.add('ob-sp');window.__obSpT=Date.now();}
}catch(e){}})();
</script>
<style>
#obSplash{display:none;position:fixed;inset:0;z-index:2147483000;background:#0A2540;transition:opacity .4s ease}
html.ob-sp #obSplash{display:block}
html.ob-sp body{overflow:hidden}
#obSplash.out{opacity:0;pointer-events:none}
#obSplash svg{position:absolute;left:50%;width:min(30.7vw,170px);height:auto;top:calc(50vh - min(17.05vw,94px));transform:translateX(-50%)}
#obSplash .obs-txt{position:absolute;left:0;right:0;text-align:center;top:calc(50vh + min(26.4vw,146px))}
#obSplash .obs-wm{font-family:'Sora',-apple-system,Segoe UI,Roboto,sans-serif;font-weight:800;font-size:34px;letter-spacing:-1px;opacity:0;animation:obsUp .5s 1.1s ease-out forwards}
#obSplash .obs-oil{color:#38BDF8}
#obSplash .obs-book{color:#fff}
#obSplash .obs-sub{font-size:13px;color:#8fa6c8;margin-top:8px;opacity:0;animation:obsUp .5s 1.4s ease-out forwards}
#obSplash .obs-lvl{transform:translateY(84px);animation:obsFill 1.6s .15s cubic-bezier(.35,.1,.3,1) forwards,obsBob 2.4s 1.75s ease-in-out infinite alternate}
#obSplash .obs-wave{animation:obsWave 1.1s linear infinite}
#obSplash .obs-wave2{animation:obsWave 1.7s linear infinite reverse}
@keyframes obsFill{from{transform:translateY(84px)}to{transform:translateY(10px)}}
@keyframes obsBob{from{transform:translateY(10px)}to{transform:translateY(17px)}}
@keyframes obsWave{to{transform:translateX(-60px)}}
@keyframes obsUp{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion: reduce){ #obSplash *{animation-duration:.01s!important;animation-iteration-count:1!important}}
</style>
<div id="obSplash" aria-hidden="true">
  <svg viewBox="0 0 60 80">
    <defs><clipPath id="obsClip"><path d="M30 0C30 0 5 34 5 52a25 25 0 0050 0C55 34 30 0 30 0z"/></clipPath></defs>
    <path d="M30 0C30 0 5 34 5 52a25 25 0 0050 0C55 34 30 0 30 0z" fill="#00A8E8"/>
    <g clip-path="url(#obsClip)">
      <g class="obs-lvl">
        <path class="obs-wave2" d="M0 4q15-6 30 0t30 0 30 0 30 0V90H0z" fill="#FFD261" opacity=".6"/>
        <path class="obs-wave" d="M0 8q15-7 30 0t30 0 30 0 30 0V90H0z" fill="#F5B82E"/>
      </g>
    </g>
    <ellipse cx="20.9" cy="45.9" rx="5.5" ry="11" fill="#85D3F2"/>
  </svg>
  <div class="obs-txt">
    <div class="obs-wm"><span class="obs-oil">Oil</span><span class="obs-book">Book</span></div>
    <div class="obs-sub">{{ T.splash_loading }}</div>
  </div>
</div>
<script>
(function(){
  var el=document.getElementById('obSplash');
  if(!el||!document.documentElement.classList.contains('ob-sp'))return;
  var done=false;
  function hide(){
    if(done)return;done=true;
    el.classList.add('out');
    setTimeout(function(){document.documentElement.classList.remove('ob-sp');if(el.parentNode)el.parentNode.removeChild(el);},450);
  }
  function ready(){var left=1900-(Date.now()-(window.__obSpT||0));setTimeout(hide,left>0?left:0);}
  if(document.readyState==='complete')ready();else window.addEventListener('load',ready);
  setTimeout(hide,10000);
})();
</script>
"""


def _with_splash(page):
    assert page.count("<body>") >= 1
    return page.replace("<body>", "<body>" + SPLASH_HTML, 1)


LOGIN_PAGE = _with_splash(LOGIN_PAGE)
PAGE = _with_splash(PAGE)
ADMIN_PAGE = _with_splash(ADMIN_PAGE)
# админ-панель — в том же стиле Apple, что и панель точки (свой файл стилей)
APPLE_ADMIN = apple_theme.Theme(ADMIN_PAGE, name="apple-admin", extra_css=apple_theme.ADMIN_CSS, dark=False)
ADMIN_PAGE = APPLE_ADMIN.install(ADMIN_PAGE)


@app.route("/ui/apple-admin.css")
def apple_admin_css():
    return _glass_asset(APPLE_ADMIN.css, "text/css")


@app.route("/ui/apple-admin.js")
def apple_admin_js():
    return _glass_asset(APPLE_ADMIN.js, "application/javascript")


# Маршруты админ-панели (/admin, точки, филиалы, сотрудники, копии) —
# в admin_routes.py; он подключается в конце этого файла.


# Табло у входа, приём номеров от камеры и сканер номеров — в display.py.


# ======================================================================
# ПОДПИСКА: страница оплаты, приём чека, решения админа
# ======================================================================

def _fmt_sum(n) -> str:
    try:
        return f"{int(n):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "—"


def _fmt_day(s) -> str:
    if not s:
        return "—"
    s = str(s)[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return s


def _is_sub_owner() -> bool:
    """Платит только владелец главной точки (не филиал и не сотрудник)."""
    return not getattr(g, "is_employee", False) and not getattr(g, "is_branch", False)


def _sub_banner(shop):
    """Плашка над разделами панели: подписка скоро закончится / новый филиал
    ждёт оплаты. None — показывать нечего."""
    st = getattr(g, "sub", None) or db.subscription_state(shop)
    T = g.T
    owner = _is_sub_owner()
    n = st.get("days_left")
    if st.get("readonly"):
        if not owner:
            return {"text": T["ro_banner_staff"], "link": False, "ro": True}
        disc = db.first_month_offer(db.get_shop(st["head_id"]) or {}) if st.get("trial") else 0
        if st.get("trial") and disc:
            text = T["ro_banner_trial_owner"].format(d=disc)
        elif st.get("trial"):
            text = T["ro_banner_trial_plain"]
        else:
            text = T["ro_banner_owner"]
        return {"text": text, "link": True, "ro": True}
    if st.get("trial") and n is not None and n >= 0:
        # пробный период — плашка видна все дни пробного периода, владельцу — со ссылкой на оплату
        if owner:
            text = T["trial_banner_today"] if n == 0 else T["trial_banner_owner"].format(n=n + 1)
        else:
            text = T["trial_banner_staff_today"] if n == 0 else T["trial_banner_staff"].format(n=n + 1)
        return {"text": text, "link": owner}
    if not st.get("lifetime") and n is not None and 0 <= n <= 5:
        if owner:
            text = T["sub_banner_today"] if n == 0 else T["sub_banner_owner"].format(n=n)
        else:
            text = T["sub_banner_staff_today"] if n == 0 else T["sub_banner_staff"].format(n=n)
        return {"text": text, "link": owner}
    if owner:
        pending = [b for b in db.get_branches(g.shop_id) if b.get("is_active") and b.get("branch_pending")]
        if pending:
            names = ", ".join(b.get("shop_name") or b["username"] for b in pending)
            return {"text": T["sub_banner_branch_pending"].format(names=names), "link": True}
    return None


# Курс доллара, страница «Подписка», оплата по чеку и через Hamyon,
# решения админа по оплатам и «Доходы» — в subscription.py.


# Регистрация точек и реферальная программа «Пригласи друга» — в registration.py.


# ---------- Сотрудники: владелец точки управляет сам ----------
# Главная точка — своими, каждый филиал — своими (g.shop_id — сама точка).
# Сотрудник сюда не попадает (@employee_blocked). Админ платформы — через /api/admin.

_STAFF_LOGIN_RE = re.compile(r"^[A-Za-z0-9_]{3,30}$")


@app.route("/api/staff")
@login_required
@employee_blocked
def api_staff_list():
    emps = db.list_shop_employees(g.shop_id)
    try:
        bal = {c["employee_id"]: c["balance"] for c in db.list_staff_cash(g.shop_id)}
    except Exception as e:  # касса не должна ломать список сотрудников
        logger.warning(f"касса сотрудников: {e}")
        bal = {}
    for e in emps:
        e["cash_balance"] = bal.get(e["id"], 0)
    return jsonify({"ok": True, "employees": emps})


@app.route("/api/staff", methods=["POST"])
@login_required
@employee_blocked
def api_staff_create():
    data = request.get_json(force=True, silent=True) or {}
    T = g.T
    full_name = re.sub(r"\s+", " ", str(data.get("full_name") or "")).strip()[:60]
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    if len(full_name) < 2:
        return jsonify({"ok": False, "field": "full_name", "error": T["staff_err_name"]}), 400
    if not _STAFF_LOGIN_RE.match(username):
        return jsonify({"ok": False, "field": "username", "error": T["staff_err_login"]}), 400
    if password and security.password_problem(password, username):
        return jsonify({"ok": False, "field": "password", "error": T["staff_err_password"]}), 400
    result = db.create_shop_employee(g.shop_id, username, password=password or None, full_name=full_name)
    if not result:
        return jsonify({"ok": False, "field": "username", "error": T["staff_err_taken"]}), 400
    return jsonify({"ok": True, **result})


@app.route("/api/staff/<int:employee_id>/reset_password", methods=["POST"])
@login_required
@employee_blocked
def api_staff_reset_password(employee_id):
    new_password = db.reset_shop_employee_password(employee_id, g.shop_id)
    if not new_password:
        return jsonify({"ok": False, "error": g.T["staff_err_notfound"]}), 404
    return jsonify({"ok": True, "password": new_password})


@app.route("/api/staff/<int:employee_id>/active", methods=["POST"])
@login_required
@employee_blocked
def api_staff_set_active(employee_id):
    active = bool((request.get_json(force=True, silent=True) or {}).get("active"))
    if not db.set_shop_employee_active(employee_id, g.shop_id, active):
        return jsonify({"ok": False, "error": g.T["staff_err_notfound"]}), 404
    return jsonify({"ok": True, "active": active})


@app.route("/api/staff/<int:employee_id>", methods=["DELETE"])
@login_required
@employee_blocked
def api_staff_delete(employee_id):
    ok = db.delete_shop_employee(employee_id, g.shop_id)
    if ok == "has_cash":
        return jsonify({"ok": False, "error": g.T["cash_err_delete"]}), 400
    if not ok:
        return jsonify({"ok": False, "error": g.T["staff_err_notfound"]}), 404
    return jsonify({"ok": True})


# ---------- Касса сотрудника ----------
# Сотрудник видит только свою кассу; принимает кассу владелец точки
# (главная, самостоятельная или филиал — у своих сотрудников).

@app.route("/api/cash/my")
@login_required
def api_cash_my():
    if not g.is_employee or not g.employee_id:
        return jsonify({"ok": False, "error": "недоступно для этого аккаунта"}), 403
    return jsonify({"ok": True,
                    "cash": db.get_employee_cash(g.shop_id, g.employee_id),
                    "entries": db.employee_cash_entries(g.shop_id, g.employee_id, limit=60),
                    "history": db.list_cash_handovers(g.shop_id, g.employee_id, limit=10)})


@app.route("/api/cash/staff")
@login_required
@employee_blocked
def api_cash_staff():
    return jsonify({"ok": True, "staff": db.list_staff_cash(g.shop_id)})


@app.route("/api/cash/staff/<int:employee_id>")
@login_required
@employee_blocked
def api_cash_staff_one(employee_id):
    if not any(e["id"] == employee_id for e in db.list_shop_employees(g.shop_id)):
        return jsonify({"ok": False, "error": g.T["staff_err_notfound"]}), 404
    return jsonify({"ok": True,
                    "cash": db.get_employee_cash(g.shop_id, employee_id),
                    "entries": db.employee_cash_entries(g.shop_id, employee_id, limit=100),
                    "history": db.list_cash_handovers(g.shop_id, employee_id, limit=30)})


@app.route("/api/cash/staff/<int:employee_id>/accept", methods=["POST"])
@login_required
@employee_blocked
def api_cash_accept(employee_id):
    data = request.get_json(force=True, silent=True) or {}
    try:
        expected = int(data.get("expected"))
        amount = int(data.get("amount"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": g.T["cash_err_amount"]}), 400
    res = db.accept_cash_handover(g.shop_id, employee_id, expected, amount, data.get("note"))
    err = res.get("error")
    if err == "not_found":
        return jsonify({"ok": False, "error": g.T["staff_err_notfound"]}), 404
    if err == "changed":
        return jsonify({"ok": False, "error": "changed", "balance": res["balance"]}), 409
    if err == "empty":
        return jsonify({"ok": False, "error": g.T["cash_err_empty"]}), 400
    if err:
        return jsonify({"ok": False, "error": g.T["cash_err_amount"]}), 400
    return jsonify(res)


# ---------- Закрытие дня: сверка кассы с программой + чек в Telegram ----------
# Владелец (главная, самостоятельная точка, филиал) видит, сколько должно
# быть в кассе, и вводит, сколько насчитал. Сотрудник закрывает «вслепую»:
# вводит только сумму, цифр программы и расхождения не видит — итог уходит
# владельцу в Telegram. Прибыль в чеке — только для тех, кто её видит.

def _day_close_day(raw):
    day = (raw or "").strip() or datetime.now().strftime("%Y-%m-%d")
    return day if db._day_close_ok(day) else None


def _day_close_send(closing: dict):
    """Чек в чат точки; для филиала — ещё и главной точке (она видит прибыль филиала)."""
    import digest
    shop = db.get_shop(g.shop_id) or {}
    profit = db.get_profit_breakdown(g.shop_id, closing["day"], closing["day"])["profit"]
    closing = dict(closing, used_oil=db.used_oil_day(g.shop_id, closing["day"]))
    sent = False
    chat = shop.get("notify_telegram_id")
    if chat:
        lang = shop.get("language") if shop.get("language") in digest.TEXT else "ru"
        text = digest.render_day_close(shop, closing, lang, profit=None if g.is_branch else profit)
        sent = _send_telegram_message(chat, text)
    if g.is_branch and g.parent_shop_id:
        head = db.get_shop(g.parent_shop_id) or {}
        hchat = head.get("notify_telegram_id")
        if hchat and str(hchat) != str(chat or ""):
            hlang = head.get("language") if head.get("language") in digest.TEXT else "ru"
            text = digest.render_day_close(head, closing, hlang, profit=profit,
                                           branch_name=shop.get("shop_name") or shop.get("username"))
            sent = _send_telegram_message(hchat, text) or sent
    return sent


@app.route("/api/day_close")
@login_required
def api_day_close_get():
    day = _day_close_day(request.args.get("day"))
    if not day:
        return jsonify({"ok": False, "error": g.T["dc_err_day"]}), 400
    day_svc = None
    if db.shop_dirs(db.get_shop(g.shop_id)).get("tire"):
        day_svc = db.list_walkin(g.shop_id, day, "day_svc")
        if g.is_employee:
            # сотрудник видит только то, что вписал сам
            day_svc = [r for r in day_svc if r["employee_id"] == g.employee_id]
    used_oil = db.used_oil_day(g.shop_id, day)
    if g.is_employee:
        done = db.get_day_closing(g.shop_id, day)
        return jsonify({"ok": True, "day": day, "today": _day_close_day(None), "blind": True, "closed": bool(done),
                        "used_oil": {k: used_oil[k] for k in ("collected", "sold")},
                        "closed_at": done["updated_at"] if done else None,
                        "owner_closed": bool(done and not done["by_employee"]), "day_svc": day_svc})
    out = db.day_close_summary(g.shop_id, day)
    out["day_svc"] = day_svc
    out["used_oil"] = used_oil
    out.update({"ok": True, "blind": False, "today": _day_close_day(None),
                "history": db.list_day_closings(g.shop_id, 14)})
    if not g.is_branch:
        out["profit"] = db.get_profit_breakdown(g.shop_id, day, day)["profit"]
    shop = db.get_shop(g.shop_id) or {}
    out["has_tg"] = bool(shop.get("notify_telegram_id"))
    return jsonify(out)


@app.route("/api/walkin/sales")
@login_required
def api_walkin_sales():
    """Продажи без машины за день (по умолчанию — сегодня): посмотреть,
    изменить количество (возврат части), удалить. Сотрудник видит только свои."""
    day = (request.args.get("day") or "").strip()[:10] or datetime.now().strftime("%Y-%m-%d")
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return jsonify({"ok": False, "error": g.T["dc_err_day"]}), 400
    sales = db.list_walkin_sales(g.shop_id, day)
    if g.is_employee:
        sales = [r for r in sales if r["employee_id"] == g.employee_id]
    return jsonify({"ok": True, "day": day, "sales": sales})


@app.route("/api/walkin", methods=["POST"])
@login_required
def api_walkin():
    """Продажа без машины (kind=sale) и «Мелкие услуги за день» одной суммой
    (kind=day_svc, только у точек с шиномонтажом). Оплата — нал/карта, у продажи ещё «в долг»
    (debt: имя покупателя, телефон, через сколько дней вернёт)."""
    data = request.get_json(force=True) or {}
    kind = data.get("kind")
    shop = db.get_shop(g.shop_id) or {}
    dirs = db.shop_dirs(shop)
    if kind == "sale":
        # продажа без машины: у шиномонтажа/запчастей — всегда, у пунктов замены
        # масла — вместе с «записью по шагам» (бета), только со складом
        if not (shop.get("warehouse_enabled") and (dirs["tire"] or dirs["part"] or features.enabled("add_steps", shop))):
            return jsonify({"ok": False, "error": "not enabled"}), 403
    elif kind == "day_svc":
        if not dirs["tire"]:
            return jsonify({"ok": False, "error": "not enabled"}), 403
    else:
        return jsonify({"ok": False, "error": "bad kind"}), 400
    try:
        items = db.sanitize_items(data.get("items") or [])
        cash = int(data["cash_amount"]) if data.get("cash_amount") not in (None, "") else None
        card = int(data["card_amount"]) if data.get("card_amount") not in (None, "") else None
    except (ValueError, TypeError) as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    day = None
    if kind == "day_svc":
        day = _day_close_day(data.get("day"))
        if not day:
            return jsonify({"ok": False, "error": g.T["dc_err_day"]}), 400
        # только суммы услуг шиномонтажа: без товаров склада и без количеств
        items = [{"key": "tire_svc", "name": it["name"], "unit_price": int(it.get("total") or 0), "qty": 1,
                  "total": int(it.get("total") or 0), "dir": "tire"}
                 for it in items if int(it.get("total") or 0) > 0]
        cash, card = sum(i["total"] for i in items), 0
    if not items or not (sum(i.get("total") or 0 for i in items) > 0 or any(i.get("product_id") for i in items)):
        return jsonify({"ok": False, "error": g.T["ws_err_empty"]}), 400
    # скидка покупателю (суммой; discount_pct — если давали процентом)
    discount, discount_pct = 0, None
    if kind == "sale":
        try:
            discount, discount_pct = db.normalize_discount(
                sum(int(i.get("total") or 0) for i in items), data.get("discount"), data.get("discount_pct"))
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
    # «В долг»: остаток (сумма чека − оплачено сейчас) записывается на покупателя
    debt = None
    if kind == "sale" and isinstance(data.get("debt"), dict):
        dd = data["debt"]
        name = str(dd.get("name") or "").strip()[:80]
        if not name:
            return jsonify({"ok": False, "error": g.T["ws_debt_err_name"]}), 400
        try:
            days = int(dd.get("days") or 7)
        except (TypeError, ValueError):
            days = 7
        rest = sum(int(i.get("total") or 0) for i in items) - discount - (cash or 0) - (card or 0)
        if rest <= 0:
            return jsonify({"ok": False, "error": g.T["ws_debt_err_sum"]}), 400
        debt = {"amount": rest, "name": name, "phone": str(dd.get("phone") or "").strip()[:30],
                "days": max(1, min(365, days))}
    token = str(data.get("token") or "")[:64] or None
    with db.WRITE_LOCK:
        prev = db.get_add_token_result(g.shop_id, token)
        if prev is not None:
            prev.update({"ok": True, "duplicate": True})
            return jsonify(prev)
        oc_id = db.add_walkin(g.shop_id, kind, items, cash_amount=cash, card_amount=card,
                              employee_id=g.employee_id, day=day, allow_debt=bool(debt),
                              discount=discount, discount_pct=discount_pct)
        if debt:
            # сумму долга считает сервер по самой записи: сумма − нал − карта
            _r = db.get_oil_change_for_shop(oc_id, g.shop_id) or {}
            amount = max(0, (_r.get("cost") or 0) - (_r.get("cash_amount") or 0) - (_r.get("card_amount") or 0))
            if amount > 0:
                db.create_installment_plan(g.shop_id, db.get_walkin_car(g.shop_id), amount, amount,
                                           debt["days"], oil_change_id=oc_id,
                                           debtor_name=debt["name"], debtor_phone=debt["phone"])
        rec = db.get_oil_change_for_shop(oc_id, g.shop_id) or {}
        result = {"ok": True, "id": oc_id, "total": rec.get("cost") or 0}
        db.save_add_token_result(g.shop_id, token, result)
    return jsonify(result)


# ---------- Учёт отработки ----------
# Собрано считается само по заменам (× процент слива точки), продажа —
# запись «без машины» kind used_oil (всегда наличными). Сотрудник продаёт и
# видит остаток, но не видит итогов, истории и не делает замер.

@app.route("/api/used_oil")
@login_required
def api_used_oil_get():
    if g.is_employee:
        return jsonify({"ok": True, "full": False,
                        **db.used_oil_overview(g.shop_id, full=False, employee_id=g.employee_id)})
    out = db.used_oil_overview(g.shop_id)
    out.update({"ok": True, "full": True, "network": None})
    if not g.is_branch and db.get_branches(g.shop_id):
        out["network"] = db.used_oil_network(g.shop_id)
    return jsonify(out)


@app.route("/api/used_oil/sale", methods=["POST"])
@login_required
def api_used_oil_sale():
    data = request.get_json(force=True, silent=True) or {}
    token = str(data.get("token") or "")[:64] or None
    with db.WRITE_LOCK:
        prev = db.get_add_token_result(g.shop_id, token)
        if prev is not None:
            prev.update({"ok": True, "duplicate": True})
            return jsonify(prev)
        res = db.add_used_oil_sale(g.shop_id, data.get("liters"), data.get("price"), data.get("buyer"),
                                   employee_id=g.employee_id)
        if res.get("error"):
            return jsonify({"ok": False, "error": g.T["uo_err_amount"]}), 400
        db.save_add_token_result(g.shop_id, token, res)
    _log_action("used_oil_sale", {"liters": data.get("liters"), "total": res["total"]})
    return jsonify(res)


@app.route("/api/used_oil/check", methods=["POST"])
@login_required
@employee_blocked
def api_used_oil_check():
    data = request.get_json(force=True, silent=True) or {}
    res = db.add_used_oil_check(g.shop_id, data.get("measured"), data.get("note"),
                                by_name=session.get("username"))
    if res.get("error"):
        return jsonify({"ok": False, "error": g.T["uo_err_amount"]}), 400
    return jsonify(res)


@app.route("/api/used_oil/check/<int:check_id>", methods=["DELETE"])
@login_required
@employee_blocked
def api_used_oil_check_delete(check_id):
    if not db.delete_used_oil_check(g.shop_id, check_id):
        return jsonify({"ok": False, "error": "not found"}), 404
    return jsonify({"ok": True})


@app.route("/api/used_oil/pct", methods=["POST"])
@login_required
@employee_blocked
def api_used_oil_pct():
    data = request.get_json(force=True, silent=True) or {}
    if not db.set_used_oil_pct(g.shop_id, data.get("pct")):
        return jsonify({"ok": False, "error": g.T["uo_err_pct"]}), 400
    return jsonify({"ok": True})


@app.route("/api/day_close", methods=["POST"])
@login_required
def api_day_close_post():
    data = request.get_json(force=True, silent=True) or {}
    day = _day_close_day(data.get("day"))
    if not day:
        return jsonify({"ok": False, "error": g.T["dc_err_day"]}), 400
    try:
        counted = int(data.get("counted"))
        float_start = int(data.get("float_start") or 0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": g.T["dc_err_amount"]}), 400
    if g.is_employee:
        done = db.get_day_closing(g.shop_id, day)
        if done and not done["by_employee"]:
            # владелец уже сверил кассу — сотрудник его итог не перезаписывает
            return jsonify({"ok": False, "error": g.T["dc_err_owner_closed"]}), 409
        emp = next((e for e in db.list_shop_employees(g.shop_id) if e["id"] == g.employee_id), None) or {}
        # сотрудник не видит и не меняет настройки — берём прошлые (размен, галочки)
        st = db.day_close_summary(g.shop_id, day)["settings"]
        res = db.close_day(g.shop_id, day, counted, st["float_start"], st["expenses_from_cash"],
                           st["suppliers_from_cash"], data.get("note"),
                           closed_by=emp.get("full_name") or emp.get("username") or session.get("username"),
                           by_employee=True)
    else:
        expected_seen = data.get("expected_seen")
        try:
            expected_seen = int(expected_seen) if expected_seen is not None else None
        except (TypeError, ValueError):
            expected_seen = None
        res = db.close_day(g.shop_id, day, counted, float_start, bool(data.get("expenses_from_cash", True)),
                           bool(data.get("suppliers_from_cash", False)), data.get("note"),
                           closed_by=None, by_employee=False, expected_seen=expected_seen)
    err = res.get("error")
    if err == "changed":
        return jsonify({"ok": False, "error": "changed", "message": g.T["dc_err_changed"],
                        "expected": res["expected"]}), 409
    if err == "day":
        return jsonify({"ok": False, "error": g.T["dc_err_day"]}), 400
    if err:
        return jsonify({"ok": False, "error": g.T["dc_err_amount"]}), 400
    c = res["closing"]
    sent = _day_close_send(c)
    if g.is_employee:
        return jsonify({"ok": True, "blind": True, "sent": sent})
    return jsonify({"ok": True, "closing": c, "reclosed": res["reclosed"], "sent": sent})


@app.route("/api/cash/handover/<int:handover_id>/cancel", methods=["POST"])
@login_required
@employee_blocked
def api_cash_cancel(handover_id):
    res = db.cancel_cash_handover(g.shop_id, handover_id)
    if res.get("error") == "not_last":
        return jsonify({"ok": False, "error": g.T["cash_err_not_last"]}), 400
    if res.get("error"):
        return jsonify({"ok": False, "error": g.T["cash_err_not_found"]}), 404
    return jsonify(res)


# ---------- Команда: рейтинг, зарплата, награды ----------
# Владелец точки — своих сотрудников; главная точка — ещё и сотрудников
# своих филиалов (параметр shop). Сотрудник видит рейтинг (очки и замены,
# без чужих денег) и только СВОЮ зарплату.

def _team_target_shop(raw):
    """Точка, с которой работает владелец: своя или филиал главной. None — нельзя."""
    if g.is_employee:
        return None
    try:
        sid = int(raw) if raw not in (None, "", "null") else g.shop_id
    except (TypeError, ValueError):
        return None
    if sid == g.shop_id:
        return sid
    if not g.is_branch and db.is_branch_of(sid, g.shop_id):
        return sid
    return None


def _team_period_arg(raw):
    """Месяц 'ГГГГ-ММ'; будущие месяцы не принимаем (там нечего считать и платить)."""
    p = str(raw or "") or db.team_current_period()
    if not db.team_period_bounds(p) or p > db.team_current_period():
        return None
    return p


def _team_shops_list():
    shop = db.get_shop(g.shop_id) or {}
    out = [{"id": g.shop_id, "name": shop.get("shop_name") or shop.get("username") or ""}]
    if not g.is_branch and not g.is_employee:
        out += [{"id": b["id"], "name": b.get("shop_name") or b.get("username") or ""}
                for b in db.get_branches(g.shop_id)]
    return out


@app.route("/api/team")
@login_required
def api_team():
    period = _team_period_arg(request.args.get("period"))
    if not period:
        return jsonify({"ok": False, "error": g.T["team_err"]}), 400
    if g.is_employee:
        if not g.employee_id:
            return jsonify({"ok": False, "error": "недоступно"}), 403
        res = db.team_overview(g.shop_id, period, with_money=False, only_employee=g.employee_id)
        res["my_badges"] = db.team_badges(g.shop_id, g.employee_id)
        return jsonify({"ok": True, **res})
    sid = _team_target_shop(request.args.get("shop"))
    if not sid:
        return jsonify({"ok": False, "error": "это не ваша точка"}), 403
    res = db.team_overview(sid, period, with_money=True)
    return jsonify({"ok": True, "shop_id": sid, "shops": _team_shops_list(), **res})


@app.route("/api/team/network")
@login_required
@employee_blocked
def api_team_network():
    if g.is_branch:
        return jsonify({"ok": False, "error": "только для главной точки"}), 403
    period = _team_period_arg(request.args.get("period"))
    if not period:
        return jsonify({"ok": False, "error": g.T["team_err"]}), 400
    res = db.team_network_board(g.shop_id, period)
    return jsonify({"ok": True, "shops": _team_shops_list(),
                    "points_rule": {"service": db.TEAM_PTS_SERVICE, "filter": db.TEAM_PTS_FILTER,
                                    "repeat": db.TEAM_PTS_REPEAT}, **res})


@app.route("/api/team/emp/<int:employee_id>")
@login_required
@employee_blocked
def api_team_emp(employee_id):
    sid = _team_target_shop(request.args.get("shop"))
    period = _team_period_arg(request.args.get("period"))
    if not sid or not period:
        return jsonify({"ok": False, "error": "это не ваша точка"}), 403
    ov = db.team_overview(sid, period, with_money=True)
    row = next((r for r in ov.get("board", []) if r["id"] == employee_id), None)
    emp = next((e for e in db.list_shop_employees_pay(sid, period) if e["id"] == employee_id), None)
    if not emp:
        return jsonify({"ok": False, "error": g.T["staff_err_notfound"]}), 404
    if not row:  # выключенный без замен в этом месяце — всё равно показываем
        ov2 = db.team_overview(sid, period, with_money=True, include_all=True)
        row = next((r for r in ov2.get("board", []) if r["id"] == employee_id), None)
    return jsonify({"ok": True, "row": row, "emp": emp, "settings": ov["settings"],
                    "ops": db.list_salary_ops(sid, employee_id), "badges": db.team_badges(sid, employee_id)})


def _num_or_none(v, cast=int, lo=0, hi=10 ** 10):
    if v in (None, ""):
        return None
    try:
        n = cast(str(v).replace(",", ".").replace(" ", ""))
    except (TypeError, ValueError):
        raise ValueError
    if n < lo or n > hi:
        raise ValueError
    return n


@app.route("/api/team/emp/<int:employee_id>/pay_settings", methods=["POST"])
@login_required
@employee_blocked
def api_team_pay_settings(employee_id):
    data = request.get_json(force=True, silent=True) or {}
    sid = _team_target_shop(data.get("shop"))
    period = _team_period_arg(data.get("period"))
    if not sid or not period:
        return jsonify({"ok": False, "error": "это не ваша точка"}), 403
    try:
        fixed = _num_or_none(data.get("salary_fixed"))
        pg = _num_or_none(data.get("pct_goods"), float, 0, 100)
        pw = _num_or_none(data.get("pct_work"), float, 0, 100)
        plan = _num_or_none(data.get("plan_services"), int, 0, 100000)
        plan_bonus = _num_or_none(data.get("plan_bonus"))
    except ValueError:
        return jsonify({"ok": False, "error": g.T["team_err_values"]}), 400
    ok = db.save_employee_pay(sid, employee_id, data.get("position"), fixed,
                              round(pg, 2) if pg else None, round(pw, 2) if pw else None,
                              plan or None, plan_bonus or None, period=period)
    if not ok:
        return jsonify({"ok": False, "error": g.T["staff_err_notfound"]}), 404
    return jsonify({"ok": True})


@app.route("/api/team/settings", methods=["POST"])
@login_required
@employee_blocked
def api_team_settings():
    data = request.get_json(force=True, silent=True) or {}
    sid = _team_target_shop(data.get("shop"))
    period = _team_period_arg(data.get("period"))
    if not sid or not period:
        return jsonify({"ok": False, "error": "это не ваша точка"}), 403
    try:
        positions = {k: _num_or_none((data.get("positions") or {}).get(k)) or 0 for k in db.TEAM_POSITIONS}
        top_bonus = _num_or_none(data.get("top_bonus")) or 0
    except ValueError:
        return jsonify({"ok": False, "error": g.T["team_err_values"]}), 400
    return jsonify({"ok": True, "settings": db.save_team_settings(sid, positions, top_bonus, period=period)})


@app.route("/api/team/emp/<int:employee_id>/op", methods=["POST"])
@login_required
@employee_blocked
def api_team_op(employee_id):
    data = request.get_json(force=True, silent=True) or {}
    sid = _team_target_shop(data.get("shop"))
    period = _team_period_arg(data.get("period"))
    if not sid or not period:
        return jsonify({"ok": False, "error": "это не ваша точка"}), 403
    try:
        amount = int(data.get("amount"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": g.T["team_err_amount"]}), 400
    if abs(amount) > 10 ** 10:
        return jsonify({"ok": False, "error": g.T["team_err_amount"]}), 400
    kind = data.get("kind")
    emp = next((e for e in db.list_shop_employees(sid) if e["id"] == employee_id), None)
    if not emp:
        return jsonify({"ok": False, "error": g.T["staff_err_notfound"]}), 404
    label = g.T["team_exp_label"].format(name=emp.get("full_name") or emp.get("username"),
                                         period=period[5:7] + "." + period[:4])
    res = db.add_salary_op(sid, employee_id, period, kind, amount, data.get("note"),
                           expense_label=label)
    if res.get("error") == "not_found":
        return jsonify({"ok": False, "error": g.T["staff_err_notfound"]}), 404
    if res.get("error"):
        return jsonify({"ok": False, "error": g.T["team_err_amount"]}), 400
    return jsonify(res)


@app.route("/api/team/op/<int:op_id>/cancel", methods=["POST"])
@login_required
@employee_blocked
def api_team_op_cancel(op_id):
    data = request.get_json(force=True, silent=True) or {}
    sid = _team_target_shop(data.get("shop"))
    if not sid:
        return jsonify({"ok": False, "error": "это не ваша точка"}), 403
    res = db.cancel_salary_op(sid, op_id)
    if res.get("error"):
        return jsonify({"ok": False, "error": g.T["cash_err_not_found"]}), 404
    return jsonify(res)


@app.route("/api/team/masters")
@login_required
def api_team_masters():
    return jsonify({"ok": True, "masters": db.team_masters(g.shop_id)})


@app.route("/api/team/certificate")
@login_required
@employee_blocked
def api_team_certificate():
    sid = _team_target_shop(request.args.get("shop"))
    period = _team_period_arg(request.args.get("period"))
    if not sid or not period:
        return jsonify({"ok": False, "error": "это не ваша точка"}), 403
    try:
        emp_id = int(request.args.get("emp"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": g.T["staff_err_notfound"]}), 404
    ov = db.team_overview(sid, period, with_money=False)
    row = next((r for r in ov.get("board", []) if r["id"] == emp_id), None)
    if not row or row.get("place") != 1:
        return jsonify({"ok": False, "error": g.T["team_cert_none"]}), 400
    shop = db.get_shop(sid) or {}
    pdf = _team_certificate_pdf(row, shop.get("shop_name") or shop.get("username") or "", period, g.T)
    fname = f"OilBook_{period}_{row['id']}.pdf"
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{fname}"', "Cache-Control": "no-store"})


def _team_certificate_pdf(row, shop_name, period, T) -> bytes:
    import io
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas
    from reportlab.lib.colors import HexColor
    _register_pdf_fonts()
    buf = io.BytesIO()
    W, H = landscape(A4)
    c = canvas.Canvas(buf, pagesize=(W, H))
    blue, dark, gold, grey = HexColor("#0F52BA"), HexColor("#0A2540"), HexColor("#D97706"), HexColor("#64748B")
    c.setFillColor(HexColor("#FFFFFF"))
    c.rect(0, 0, W, H, stroke=0, fill=1)
    c.setStrokeColor(blue)
    c.setLineWidth(6)
    c.rect(22, 22, W - 44, H - 44, stroke=1, fill=0)
    c.setStrokeColor(gold)
    c.setLineWidth(1.5)
    c.rect(34, 34, W - 68, H - 68, stroke=1, fill=0)
    c.setFillColor(blue)
    c.setFont("DejaVuSans-Bold", 22)
    c.drawString(60, H - 80, "Oil")
    c.setFillColor(dark)
    c.drawString(60 + c.stringWidth("Oil", "DejaVuSans-Bold", 22), H - 80, "Book")
    c.setFillColor(grey)
    c.setFont("DejaVuSans", 11)
    c.drawRightString(W - 60, H - 78, shop_name[:60])
    c.setFillColor(dark)
    c.setFont("DejaVuSans-Bold", 46)
    c.drawCentredString(W / 2, H - 175, T["team_cert_title"])
    c.setFillColor(grey)
    c.setFont("DejaVuSans", 15)
    c.drawCentredString(W / 2, H - 210, T["team_cert_sub"])
    name = row["name"][:40]
    size = 40 if len(name) <= 22 else 30
    c.setFillColor(blue)
    c.setFont("DejaVuSans-Bold", size)
    c.drawCentredString(W / 2, H - 275, name)
    c.setStrokeColor(gold)
    c.setLineWidth(2)
    c.line(W / 2 - 170, H - 292, W / 2 + 170, H - 292)
    c.setFillColor(dark)
    c.setFont("DejaVuSans-Bold", 17)
    c.drawCentredString(W / 2, H - 330, T["team_cert_reason"])
    months = str(T["team_months"]).split(",")
    try:
        mname = months[int(period[5:7]) - 1] + " " + period[:4]
    except (ValueError, IndexError):
        mname = period
    c.setFont("DejaVuSans", 15)
    c.drawCentredString(W / 2, H - 358, mname)
    c.setFillColor(grey)
    c.setFont("DejaVuSans", 13)
    c.drawCentredString(W / 2, H - 386, T["team_cert_stats"].format(services=row["services"], points=row["points"]))
    # медаль
    cx, cy = W / 2, 108
    c.setFillColor(gold)
    c.circle(cx, cy, 34, stroke=0, fill=1)
    c.setFillColor(HexColor("#FDE68A"))
    c.circle(cx, cy, 26, stroke=0, fill=1)
    c.setFillColor(HexColor("#78350F"))
    c.setFont("DejaVuSans-Bold", 28)
    c.drawCentredString(cx, cy - 10, "1")
    c.setFillColor(grey)
    c.setFont("DejaVuSans", 10)
    c.drawString(60, 52, "oilbook.uz")
    c.drawRightString(W - 60, 52, datetime.now().strftime("%d.%m.%Y"))
    c.showPage()
    c.save()
    return buf.getvalue()


def _master_arg(raw):
    """«Мастер» из формы замены — только активный сотрудник этой же точки."""
    if raw in (None, "", 0, "0"):
        return None
    return int(raw) if db.is_shop_employee(g.shop_id, raw) else None


# ---------- «Моя точка»: контакты и локация для клиентов в боте ----------
# Главная точка правит себя и свои филиалы, филиал — только себя,
# сотрудник — ничего (employee_blocked).

def _shop_contacts(shop: dict) -> dict:
    return {"id": shop["id"], "name": shop.get("shop_name") or shop.get("username"),
            "is_branch": shop.get("role") == "branch",
            "phone": shop.get("phone") or "", "address": shop.get("address") or "",
            "hours": shop.get("hours") or "", "lat": shop.get("lat"), "lon": shop.get("lon"),
            # токен табло/сканера — только своей точке и её владельцу
            "anpr_token": shop.get("anpr_token") or "",
            "camera": camera_status(shop["id"]),
            "offer_pct": int(shop.get("offer_pct") or 0)}


def _can_edit_contacts(shop_id: int) -> bool:
    if shop_id == g.shop_id:
        return True
    return not g.is_branch and db.is_branch_of(shop_id, g.shop_id)


@app.route("/api/my_shop")
@login_required
@employee_blocked
def api_my_shop():
    shops = [db.get_shop(g.shop_id)]
    if not g.is_branch:
        shops += db.get_branches(g.shop_id)
    return jsonify({"ok": True, "shops": [_shop_contacts(s) for s in shops if s],
                    "camera_exe": features.enabled("camera_exe", shops[0]),
                    "camera_v2": features.enabled("camera_v2", shops[0])})


@app.route("/api/my_shop/<int:shop_id>", methods=["POST"])
@login_required
@employee_blocked
def api_my_shop_save(shop_id):
    if not _can_edit_contacts(shop_id):
        return jsonify({"ok": False, "error": "это не ваша точка"}), 403
    data = request.get_json(force=True, silent=True) or {}

    def text(key, limit):
        return re.sub(r"\s+", " ", str(data.get(key) or "")).strip()[:limit] or None

    lat = lon = None
    if data.get("lat") not in (None, "") or data.get("lon") not in (None, ""):
        try:
            lat, lon = float(data.get("lat")), float(data.get("lon"))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": g.T["myshop_bad_location"]}), 400
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            return jsonify({"ok": False, "error": g.T["myshop_bad_location"]}), 400
        lat, lon = round(lat, 6), round(lon, 6)
    try:
        offer_pct = int(data.get("offer_pct") or 0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": g.T["myshop_bad_offer"]}), 400
    if not 0 <= offer_pct <= 50:
        return jsonify({"ok": False, "error": g.T["myshop_bad_offer"]}), 400
    ok = db.update_shop_contacts(shop_id, phone=text("phone", 40), address=text("address", 200),
                                 hours=text("hours", 80), lat=lat, lon=lon, offer_pct=offer_pct)
    if not ok:
        return jsonify({"ok": False, "error": "точка не найдена"}), 404
    return jsonify({"ok": True, "shop": _shop_contacts(db.get_shop(shop_id))})


@app.route("/api/admin/employees/<int:employee_id>/active", methods=["POST"])
@admin_required
def api_admin_employee_active(employee_id):
    data = request.get_json(force=True, silent=True) or {}
    if not db.set_shop_employee_active(employee_id, data.get("shop_id"), bool(data.get("active"))):
        return jsonify({"ok": False, "error": "сотрудник не найден"}), 404
    return jsonify({"ok": True})


# ---------- Мини-приложение клиента в Telegram (/m) ----------
# Открывается кнопкой «OilBook» в боте. Логина нет: Telegram сам подписывает
# данные о пользователе (initData) ключом бота, сервер проверяет подпись —
# подделать чужой Telegram ID нельзя. Клиент видит только свои машины,
# историю и свои документы.

TG_INIT_MAX_AGE = 7 * 24 * 3600


def _tg_verify_init_data(raw: str):
    """Проверка подписи Telegram Mini App (core.telegram.org/bots/webapps).
    Возвращает словарь пользователя или None."""
    import hmac
    import hashlib
    if not raw or not BOT_TOKEN or len(raw) > 4096:
        return None
    data = dict(urllib.parse.parse_qsl(raw, keep_blank_values=True))
    received = data.pop("hash", "")
    if not received:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        return None
    try:
        if time.time() - int(data.get("auth_date", "0")) > TG_INIT_MAX_AGE:
            return None
        user = json.loads(data.get("user") or "{}")
        user["id"] = int(user["id"])
    except (ValueError, KeyError, TypeError):
        return None
    return user


def tg_client_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = _tg_verify_init_data(request.headers.get("X-Telegram-Init-Data") or "")
        if not user:
            return jsonify({"ok": False, "error": "tg_auth"}), 401
        g.tg_id = user["id"]
        return view(*args, **kwargs)
    return wrapped


# ---------- Панель в Telegram: вход по кнопке бота и файлы в чат ----------
@app.route("/tg")
def tg_panel_entry():
    """Сюда ведёт кнопка «Панель OilBook» в боте. Уже вошёл — сразу в панель,
    нет — на страницу входа (логин и пароль как на сайте)."""
    role = session.get("role")
    if role == "admin":
        return redirect(url_for("admin_page"))
    if role in ("shop", "branch") and session.get("shop_id"):
        return redirect(url_for("index"))
    lang = request.args.get("lang")
    return redirect(url_for("login_page", lang=lang if lang in ("ru", "uz") else None))


_TG_DL_PATH_RE = re.compile(r"^/(api/export(_excel)?|api/full_export|api/products/import_template|"
                            r"api/suppliers/\d+/statement\.xlsx|api/admin/income/export|"
                            r"download/plate-agent\.zip|download/oilbook-tv\.bat)(\?[^#]*)?$")
_TG_DL_MAX_BYTES = 45 * 1024 * 1024  # бот может отправить файл до 50 МБ


@app.route("/api/tg/send_file", methods=["POST"])
def api_tg_send_file():
    """Внутри Telegram файлы не скачиваются — получаем тот же файл, что дала
    бы кнопка «Скачать» (с теми же правами этого входа), и бот присылает его
    человеку в чат. Кому слать — берём из подписанных данных Telegram."""
    shop = db.get_shop(session["shop_id"]) if session.get("shop_id") else None
    lang = ((shop or {}).get("language") or "ru") if session.get("role") != "admin" else "ru"
    if session.get("role") not in ("shop", "branch", "admin"):
        return jsonify({"ok": False, "error": "session", "login": True}), 401
    user = _tg_verify_init_data(request.headers.get("X-Telegram-Init-Data") or "")
    if not user:
        return jsonify({"ok": False, "error": i18n.t("tgdl_no_tg", lang)}), 403
    path = str((request.get_json(silent=True) or {}).get("path") or "")
    if not _TG_DL_PATH_RE.match(path):
        return jsonify({"ok": False, "error": i18n.t("tgdl_fail", lang)}), 400
    try:
        cookie_name = app.config.get("SESSION_COOKIE_NAME") or "session"
        with app.test_client() as c:
            # тот же вход, что у человека: передаём его cookie сессии
            c.set_cookie(cookie_name, request.cookies.get(cookie_name, ""))
            r = c.get(path, headers={"Accept": "application/octet-stream"})
        disp = r.headers.get("Content-Disposition") or ""
        if r.status_code != 200 or "attachment" not in disp.lower():
            logger.warning(f"Файл для Telegram не получен: {path} → HTTP {r.status_code}")
            return jsonify({"ok": False, "error": i18n.t("tgdl_fail", lang)}), 400
        from werkzeug.http import parse_options_header
        fname = parse_options_header(disp)[1].get("filename") or "oilbook_file"
        data = r.get_data()
    except Exception as e:
        logger.error(f"Файл для Telegram: ошибка {path}: {e}")
        return jsonify({"ok": False, "error": i18n.t("tgdl_fail", lang)}), 500
    if len(data) > _TG_DL_MAX_BYTES:
        return jsonify({"ok": False, "error": i18n.t("tgdl_too_big", lang)}), 400
    sent = _tg_api("sendDocument", {"chat_id": user["id"], "caption": "OilBook · " + fname},
                   {"document": (fname, data, r.mimetype or "application/octet-stream")})
    if not sent:
        return jsonify({"ok": False, "error": i18n.t("tgdl_fail", lang)}), 502
    return jsonify({"ok": True})


def _miniapp_texts(lang):
    return {k[3:]: v for k, v in i18n.get_texts(lang).items() if k.startswith("ma_")}


@app.route("/m")
def miniapp_page():
    texts = {"ru": _miniapp_texts("ru"), "uz": _miniapp_texts("uz")}
    return render_template_string(MINIAPP_PAGE, ma_json=json.dumps(texts, ensure_ascii=False))


def _garage_ios_on(tg_id) -> bool:
    """Новый вид «Мой гараж» (iOS, виджеты): переключатель garage_ios; в режиме
    «Пробные» — клиентам пробных точек, платформенный админ видит всегда."""
    mode = features.modes().get("garage_ios", "off")
    if mode == "off":
        return False
    if mode == "all" or (ADMIN_TELEGRAM_ID and str(ADMIN_TELEGRAM_ID).strip() == str(tg_id)):
        return True
    for sid in db.client_shop_ids_by_telegram(tg_id):
        shop = db.get_shop(sid)
        if shop and features.enabled("garage_ios", shop):
            return True
    return False


@app.route("/api/m/garage")
@tg_client_required
def api_miniapp_garage():
    garage = db.miniapp_garage(g.tg_id)
    garage["docs"] = db.list_client_documents(g.tg_id)
    garage["lang"] = db.client_lang_by_telegram(g.tg_id) if garage["cars"] else None
    garage["owner"] = db.shop_owner_telegram(g.tg_id)
    for c in garage["cars"]:
        c["sale_ok"] = carhist.sale_allowed(g.tg_id, c.get("plate"))
    import points  # карта точек и отзывы (вкладка «Точки», «Оцените визит»)
    garage["points_on"] = points.client_enabled(g.tg_id)
    garage["pending_reviews"] = points.pending_reviews(g.tg_id) if garage["points_on"] else []
    garage["garage_ios"] = _garage_ios_on(g.tg_id)
    if garage["garage_ios"] and garage["points_on"]:
        for c in garage["cars"]:
            sid = (c.get("shop") or {}).get("id")
            c["shop_brief"] = points.shop_brief(sid) if sid else None
    garage["ok"] = True
    return jsonify(garage)


def _sale_payload(plate):
    base = (PUBLIC_URL or request.host_url or "").rstrip("/")
    links = []
    for x in carhist.list_sale_links(g.tg_id, plate):
        x["url"] = f"{base}/p/{x['token']}"
        x["qr"] = carhist.qr_svg(x["url"])
        links.append(x)
    v = carhist.verdict(plate)
    return {"ok": True, "links": links, "km": {"state": v["state"], "km": v["km"], "shops": v["shops"], "count": v["count"]}}


@app.route("/api/m/sale")
@tg_client_required
def api_miniapp_sale():
    """«Продаю машину»: активные ссылки этой машины и состояние пробега."""
    plate = str(request.args.get("plate") or "")[:20]
    if not carhist.sale_allowed(g.tg_id, plate):
        return jsonify({"ok": False, "error": "not_found"}), 404
    return jsonify(_sale_payload(plate))


@app.route("/api/m/sale", methods=["POST"])
@tg_client_required
def api_miniapp_sale_create():
    data = request.get_json(force=True, silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "bad_request"}), 400
    plate = str(data.get("plate") or "")[:20]
    token, err = carhist.create_sale_link(g.tg_id, plate, bool(data.get("show_costs")), bool(data.get("show_owner")),
                                          data.get("days", 30))
    if not token:
        return jsonify({"ok": False, "error": err}), (404 if err == "not_found" else 400)
    out = _sale_payload(plate)
    out["token"] = token
    return jsonify(out)


@app.route("/api/m/sale/<token>", methods=["DELETE"])
@tg_client_required
def api_miniapp_sale_revoke(token):
    if not carhist.revoke_sale_link(g.tg_id, token):
        return jsonify({"ok": False, "error": "not_found"}), 404
    return jsonify({"ok": True})


@app.route("/api/m/book", methods=["POST"])
@tg_client_required
def api_miniapp_book():
    """«Записаться» в мини-приложении — как кнопка под напоминанием:
    запись помечается «записался», точке приходит уведомление в Telegram."""
    data = request.get_json(force=True, silent=True) or {}
    plate = str((data.get("plate") if isinstance(data, dict) else "") or "")[:20]
    ctx = db.miniapp_book(g.tg_id, plate)
    if not ctx:
        return jsonify({"ok": False, "error": "not_found"}), 404
    lang = ctx.get("language") or "ru"
    # нажали ещё раз в тот же день — точка уже знает, второго сообщения не шлём
    if ctx.get("notify_telegram_id") and not ctx.get("already"):
        text = i18n.t("bot_booked_notify", lang, plate=ctx["plate_number"], owner=ctx.get("owner_name") or "—")
        if ctx.get("owner_phone"):
            text += f"\n{i18n.t('bot_shop_phone_label', lang)} {ctx['owner_phone']}"
        _send_telegram_message(ctx["notify_telegram_id"], text + "\n" + i18n.t("ma_booked_via_app", lang))
    return jsonify({"ok": True, "shop": ctx.get("shop_name") or ""})


@app.route("/api/m/documents", methods=["POST"])
@app.route("/api/m/documents/<int:doc_id>", methods=["PUT"])
@tg_client_required
def api_miniapp_save_document(doc_id=None):
    data = request.get_json(force=True, silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "bad_request"}), 400
    res = db.save_client_document(g.tg_id, data, doc_id, lang=data.get("lang"))
    if not res["ok"]:
        return jsonify(res), (404 if res["error"] == "not_found" else 400)
    res["docs"] = db.list_client_documents(g.tg_id)
    return jsonify(res)


@app.route("/api/m/documents/<int:doc_id>", methods=["DELETE"])
@tg_client_required
def api_miniapp_delete_document(doc_id):
    if not db.delete_client_document(g.tg_id, doc_id):
        return jsonify({"ok": False, "error": "not_found"}), 404
    return jsonify({"ok": True, "docs": db.list_client_documents(g.tg_id)})


MINIAPP_PAGE = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<title>OilBook</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<link rel="stylesheet" href="/static/m_points.css?v=1">
<link rel="stylesheet" href="/static/m_garage.css?v=2">
<style>
  :root {
    --bg1: #F4F8FF; --bg2: #DCE8FB; --text: #0B1B3A; --hint: #5B6B86;
    --glass: rgba(255,255,255,.66); --gline: rgba(255,255,255,.85); --line: rgba(11,27,58,.10);
    --accent: #1F66F2; --ok: #16A34A; --warn: #D97706; --bad: #DC2626;
  }
  body.dark { --bg1: #0B1220; --bg2: #13213F; --text: #EEF3FF; --hint: #93A3C4;
    --glass: rgba(255,255,255,.07); --gline: rgba(255,255,255,.12); --line: rgba(255,255,255,.12); --accent: #5B9BFF; }
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  html, body { margin: 0; color: var(--text); font-family: -apple-system, "SF Pro Text", "Segoe UI", Roboto, sans-serif; font-size: 15px; }
  body { min-height: 100vh; background: linear-gradient(165deg, var(--bg1), var(--bg2)) fixed;
    padding: 0 0 calc(90px + env(safe-area-inset-bottom)); }
  .wrap { max-width: 560px; margin: 0 auto; padding: 12px 16px; }
  .top { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
  .hi { color: var(--hint); font-size: 13.5px; min-height: 18px; }
  h1 { font-size: 30px; font-weight: 800; letter-spacing: -.6px; margin: 2px 0 14px; }
  h2 { font-size: 17px; margin: 18px 2px 10px; letter-spacing: -.2px; }
  .lang { border: 1px solid var(--line); background: var(--glass); color: var(--text); border-radius: 999px;
    padding: 6px 12px; font-size: 12px; font-weight: 700; cursor: pointer; flex: none; }
  .hint { color: var(--hint); font-size: 13px; line-height: 1.45; }
  .g { background: var(--glass); border: 1px solid var(--gline); border-radius: 20px;
    -webkit-backdrop-filter: blur(18px); backdrop-filter: blur(18px); box-shadow: 0 6px 22px rgba(30,70,150,.08); }
  .p { padding: 14px; }
  .mt { margin-top: 10px; }
  /* кошелёк */
  .wallet { display: flex; gap: 12px; overflow-x: auto; scroll-snap-type: x mandatory; margin: -10px -16px -18px; padding: 10px 16px 26px;
    scrollbar-width: none; }
  .wallet::-webkit-scrollbar { display: none; }
  .slot { flex: 0 0 100%; scroll-snap-align: center; }
  .wallet.many .slot { flex-basis: 88%; }
  .card { position: relative; overflow: hidden; border-radius: 24px; padding: 18px; color: #fff; min-height: 196px;
    box-shadow: 0 16px 34px rgba(11,47,138,.32); cursor: pointer; }
  .card:after { content: ""; position: absolute; right: -50px; top: -60px; width: 190px; height: 190px; border-radius: 50%;
    background: rgba(255,255,255,.12); }
  .card:before { content: ""; position: absolute; left: -40px; bottom: -80px; width: 170px; height: 170px; border-radius: 50%;
    background: rgba(255,255,255,.06); }
  .card > * { position: relative; z-index: 1; }
  .c0 { background: linear-gradient(140deg, #2A6CF5, #0B2F8A); }
  .c1 { background: linear-gradient(140deg, #6D4AFF, #2B1B8C); box-shadow: 0 16px 34px rgba(60,30,160,.3); }
  .c2 { background: linear-gradient(140deg, #0EA5A4, #075E6B); box-shadow: 0 16px 34px rgba(7,94,107,.3); }
  .c3 { background: linear-gradient(140deg, #334155, #0F172A); box-shadow: 0 16px 34px rgba(15,23,42,.35); }
  .card .row1 { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
  .card .mdl { font-size: 12.5px; opacity: .85; }
  .card .pl { font-size: 22px; font-weight: 800; letter-spacing: .6px; margin-top: 3px; }
  .card .wm { font-weight: 800; font-size: 14px; flex: none; }
  .card .wm span { opacity: .65; }
  .card .lbl { display: flex; justify-content: space-between; font-size: 12.5px; margin: 30px 0 7px; opacity: .95; }
  .card .lbl b { font-size: 14px; }
  .bar { height: 9px; border-radius: 9px; background: rgba(255,255,255,.22); overflow: hidden; }
  .bar i { display: block; height: 100%; border-radius: 9px; background: linear-gradient(90deg, #4ADE80, #FACC15 70%, #FB923C); }
  .bar i.bad { background: linear-gradient(90deg, #FB923C, #F43F5E); }
  .card .ends { display: flex; justify-content: space-between; font-size: 11.5px; opacity: .75; margin-top: 6px; }
  .stack1, .stack2 { border-radius: 0 0 20px 20px; opacity: .55; }
  .stack1 { height: 12px; margin: 0 14px; }
  .stack2 { height: 9px; margin: 0 28px; opacity: .35; }
  .s0 { background: #5C8FF5; } .s1 { background: #8E74FF; } .s2 { background: #3CC1BF; } .s3 { background: #64748B; }
  .dots { display: flex; justify-content: center; gap: 6px; margin-top: 8px; }
  .dots i { width: 6px; height: 6px; border-radius: 50%; background: var(--line); }
  .dots i.on { background: var(--accent); width: 16px; border-radius: 6px; }
  .pill { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; font-weight: 700; border-radius: 999px; padding: 5px 11px; }
  .pill.ok { background: rgba(22,163,74,.12); color: var(--ok); }
  .pill.warn { background: rgba(217,119,6,.13); color: var(--warn); }
  .pill.bad { background: rgba(220,38,38,.12); color: var(--bad); }
  .kv { display: flex; justify-content: space-between; gap: 12px; padding: 6px 0; font-size: 14px; }
  .kv span { color: var(--hint); }
  .kv b { text-align: right; }
  .btn { display: flex; align-items: center; justify-content: center; gap: 7px; height: 48px; border: none; border-radius: 15px;
    font: 700 15px inherit; font-family: inherit; cursor: pointer; text-decoration: none; color: #fff;
    background: linear-gradient(135deg, #2F7BFF, #1450D6); box-shadow: 0 10px 22px rgba(20,80,214,.28); width: 100%; }
  .btn:active { transform: scale(.98); }
  .btn.ghost { background: var(--glass); color: var(--accent); box-shadow: none; border: 1px solid var(--line); }
  .btn.done { background: linear-gradient(135deg, #22C55E, #15803D); box-shadow: 0 10px 22px rgba(21,128,61,.25); }
  .btn.danger { background: transparent; color: var(--bad); border: 1.5px solid var(--bad); box-shadow: none; }
  .btn[disabled] { opacity: .6; }
  .two { display: flex; gap: 9px; }
  .sw-row { align-items: center; }
  .sw { appearance: none; -webkit-appearance: none; width: 50px; height: 30px; border-radius: 15px; background: var(--line); position: relative; cursor: pointer; flex: none; margin: 0; transition: background .2s; }
  .sw::after { content: ""; position: absolute; top: 3px; left: 3px; width: 24px; height: 24px; border-radius: 12px; background: #fff; box-shadow: 0 1px 3px rgba(0,0,0,.25); transition: transform .2s; }
  .sw:checked { background: var(--ok); } .sw:checked::after { transform: translateX(20px); }
  .sale-qr { display: flex; justify-content: center; } .sale-qr svg { width: 180px; height: 180px; background: #fff; border-radius: 12px; padding: 6px; }
  .two > * { flex: 1; }
  .ic { width: 38px; height: 38px; border-radius: 12px; display: flex; align-items: center; justify-content: center; font-size: 19px; flex: none;
    background: rgba(31,102,242,.1); }
  .line { display: flex; align-items: center; gap: 12px; }
  .line .b { flex: 1; min-width: 0; }
  .line .t { font-weight: 700; font-size: 14.5px; }
  /* история */
  .tl { position: relative; padding-left: 20px; }
  .tl:before { content: ""; position: absolute; left: 6px; top: 8px; bottom: 8px; width: 2px; background: var(--line); }
  .v { position: relative; margin-bottom: 10px; }
  .v:before { content: ""; position: absolute; left: -19px; top: 17px; width: 10px; height: 10px; border-radius: 50%;
    background: var(--accent); border: 2px solid var(--bg1); }
  .v-h { display: flex; justify-content: space-between; gap: 8px; font-weight: 700; font-size: 14px; }
  .v ul { margin: 7px 0 0; padding-left: 18px; font-size: 13.5px; }
  .v li { margin: 2px 0; }
  .carsel { display: flex; gap: 7px; overflow-x: auto; margin-bottom: 10px; scrollbar-width: none; }
  .carsel button { flex: none; border: 1px solid var(--line); background: var(--glass); color: var(--text); border-radius: 999px;
    padding: 7px 13px; font-weight: 700; font-size: 13px; cursor: pointer; font-family: inherit; }
  .carsel button.on { background: var(--accent); color: #fff; border-color: var(--accent); }
  /* документы */
  .doc { display: flex; align-items: center; gap: 12px; cursor: pointer; margin-bottom: 9px; }
  .doc-b { flex: 1; min-width: 0; }
  .doc-t { font-weight: 700; font-size: 14.5px; }
  .doc-s { font-size: 12.5px; font-weight: 700; flex: none; text-align: right; }
  .doc-s.ok { color: var(--ok); } .doc-s.warn { color: var(--warn); } .doc-s.bad { color: var(--bad); }
  label.f { display: block; font-size: 12.5px; color: var(--hint); margin: 12px 0 6px; font-weight: 600; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .chip { border: 1.5px solid var(--line); background: var(--glass); color: var(--text); border-radius: 999px;
    padding: 7px 12px; font-size: 13px; cursor: pointer; font-family: inherit; }
  .chip.on { border-color: var(--accent); background: var(--accent); color: #fff; font-weight: 700; }
  input, select { width: 100%; padding: 12px; border-radius: 13px; border: 1.5px solid var(--line);
    background: var(--glass); color: var(--text); font-size: 15px; font-family: inherit; }
  .err { color: var(--bad); font-size: 13px; margin-top: 10px; min-height: 1em; }
  .empty { text-align: center; padding: 30px 18px; }
  .empty .big { font-size: 46px; }
  .back { background: none; border: none; color: var(--accent); font-size: 15px; font-weight: 600; padding: 0 0 10px; cursor: pointer; font-family: inherit; }
  .nav { position: fixed; left: 12px; right: 12px; bottom: calc(10px + env(safe-area-inset-bottom)); max-width: 536px; margin: 0 auto;
    display: flex; height: 62px; border-radius: 22px; z-index: 5; }
  .nav button { flex: 1; background: none; border: none; color: var(--hint); font-size: 11px; font-weight: 600; font-family: inherit;
    display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3px; cursor: pointer; }
  .nav button b { font-size: 20px; line-height: 1; }
  .nav button.on { color: var(--accent); }
  .toast { position: fixed; left: 50%; bottom: calc(86px + env(safe-area-inset-bottom)); transform: translateX(-50%) translateY(10px);
    background: #0B1B3A; color: #fff; font-weight: 700; font-size: 14px; padding: 11px 16px; border-radius: 14px; opacity: 0;
    transition: all .22s; pointer-events: none; z-index: 9; max-width: 90%; text-align: center; }
  .toast.on { opacity: 1; transform: translateX(-50%) translateY(0); }
</style>
</head>
<body>
<div class="wrap">
  <div class="top"><div class="hi" id="hi"></div><button class="lang" id="langBtn" onclick="toggleLang()">UZ</button></div>
  <div id="view"></div>
</div>
<nav class="nav g">
  <button id="nav-garage" class="on" onclick="go('garage')"><b>🚗</b><span id="navGarage"></span></button>
  <button id="nav-history" onclick="go('history')"><b>🕘</b><span id="navHistory"></span></button>
  <button id="nav-points" onclick="go('points')" style="display:none"><b>📍</b><span id="navPoints"></span></button>
  <button id="nav-docs" onclick="go('docs')"><b>📄</b><span id="navDocs"></span></button>
</nav>
<div class="toast" id="toast"></div>
<script src="/static/m_points.js?v=1"></script>
<script src="/static/m_garage.js?v=4"></script>
<script>
const TX = {{ ma_json|safe }};
const tg = window.Telegram && window.Telegram.WebApp;
const INIT = (tg && tg.initData) || new URLSearchParams(location.hash.slice(1)).get('tgWebAppData') || '';
const S = { tab: 'garage', data: null, idx: 0, doc: null, lang: 'ru', booked: {}, sell: null };
const KINDS = [['insurance', '🛡️'], ['inspection', '🔧'], ['gas', '🔥'], ['tint', '🕶️'], ['proxy', '📝'], ['other', '📄']];
const KIND_IC = Object.fromEntries(KINDS);
const WANT = (function () {
  const q = new URLSearchParams(location.search);
  let p = q.get('car') || '';
  const sp = tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param;
  if (!p && sp && sp.indexOf('car_') === 0) p = sp.slice(4);
  let oc = parseInt(q.get('oc') || '', 10);
  if (!oc && sp && sp.indexOf('rate_') === 0) oc = parseInt(sp.slice(5), 10);
  return { car: p.toUpperCase(), tab: q.get('tab') || (oc ? 'rate' : ''), oc: oc || 0 };
})();

function savedLang() { try { return localStorage.getItem('ma_lang'); } catch (e) { return null; } }
(function initLang() {
  let l = savedLang();
  if (!l) {
    const u = tg && tg.initDataUnsafe && tg.initDataUnsafe.user;
    l = u && /^uz/.test(u.language_code || '') ? 'uz' : 'ru';
  }
  S.lang = l === 'uz' ? 'uz' : 'ru';
  if (tg && tg.colorScheme === 'dark') document.body.classList.add('dark');
})();
function T(k) { return (TX[S.lang] && TX[S.lang][k]) || TX.ru[k] || k; }
function toggleLang() {
  S.lang = S.lang === 'ru' ? 'uz' : 'ru';
  try { localStorage.setItem('ma_lang', S.lang); } catch (e) {}
  render();
}
function esc(s) {
  return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function num(n) { return Number(n || 0).toLocaleString('ru-RU'); }
function dt(s) { if (!s) return '—'; const p = String(s).slice(0, 10).split('-'); return p.length === 3 ? `${p[2]}.${p[1]}.${p[0]}` : s; }
function haptic(kind) {
  try {
    if (!tg || !tg.HapticFeedback) return;
    if (kind) tg.HapticFeedback.notificationOccurred(kind); else tg.HapticFeedback.selectionChanged();
  } catch (e) {}
}
function toast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.classList.add('on');
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove('on'), 2200);
}

async function api(path, opts) {
  opts = opts || {};
  opts.headers = Object.assign({ 'X-Telegram-Init-Data': INIT, 'Content-Type': 'application/json' }, opts.headers || {});
  const res = await fetch(path, opts);
  let body = {};
  try { body = await res.json(); } catch (e) {}
  if (res.status === 401) throw new Error('auth');
  return body;
}

async function load() {
  document.getElementById('view').innerHTML = `<div class="empty hint">${T('loading')}</div>`;
  if (!INIT) { S.error = 'auth'; render(); return; }
  try {
    const d = await api('/api/m/garage');
    if (!d.ok) throw new Error('load');
    S.data = d; S.error = null;
    if (d.lang && !savedLang()) S.lang = d.lang;
    if (WANT.car) {
      const i = d.cars.findIndex(c => c.plate === WANT.car);
      if (i >= 0) S.idx = i;
    }
    if (['history', 'docs'].indexOf(WANT.tab) >= 0) S.tab = WANT.tab;
    if (WANT.tab === 'points' && d.points_on) S.tab = 'points';
  } catch (e) { S.error = e.message === 'auth' ? 'auth' : 'load'; }
  render();
  if (!S.error && WANT.tab === 'rate' && WANT.oc && window.PTS) { WANT.tab = ''; PTS.rate(WANT.oc); }
}

function go(tab) {
  haptic();
  if (window.PTS && tab === 'points' && S.tab === 'points') PTS.reset();  // повторный тап по «Точки» — к списку
  S.tab = tab; S.doc = null; S.sell = null; render(); window.scrollTo(0, 0);
}
function setBack(on) {
  if (!tg || !tg.BackButton) return;
  if (on) tg.BackButton.show(); else tg.BackButton.hide();
}
function car() { return S.data && S.data.cars[S.idx]; }

function render() {
  document.getElementById('langBtn').textContent = S.lang === 'ru' ? 'UZ' : 'RU';
  document.documentElement.lang = S.lang;
  document.getElementById('navGarage').textContent = T('tab_garage');
  document.getElementById('navHistory').textContent = T('tab_history');
  document.getElementById('navDocs').textContent = T('tab_docs');
  document.getElementById('navPoints').textContent = T('pt_tab');
  document.getElementById('nav-points').style.display = S.data && S.data.points_on && window.PTS ? '' : 'none';
  ['garage', 'history', 'points', 'docs'].forEach(t => document.getElementById('nav-' + t).classList.toggle('on', S.tab === t));
  if (window.PTS) PTS.leave();
  if (window.GIOS) GIOS.prepare();
  const d = S.data;
  document.getElementById('hi').textContent = d && d.name ? `${T('hello')}, ${d.name} 👋` : '';
  const v = document.getElementById('view');
  if (S.error) {
    v.innerHTML = `<h1>${T('garage_title')}</h1><div class="g p empty"><div class="big">🔒</div><p class="hint">${S.error === 'auth' ? T('open_from_bot') : T('load_error')}</p>
      ${S.error === 'auth' ? '' : `<button class="btn" onclick="load()">${T('retry')}</button>`}</div>`;
    setBack(false);
    return;
  }
  if (!d) return;
  if (S.tab === 'garage' && S.sell) v.innerHTML = sellView();
  else if (S.tab === 'garage') { v.innerHTML = window.GIOS && GIOS.on() ? GIOS.view() : garageView(); bindWallet(); }
  else if (S.tab === 'history') v.innerHTML = historyView();
  else if (S.tab === 'points' && window.PTS) { v.innerHTML = PTS.view(); PTS.after(); }
  else v.innerHTML = S.doc ? docForm(S.doc) : docsView();
  setBack(!!S.doc || !!S.sell || (window.PTS && PTS.canBack()));
}

function forecast(c) {
  const r = c.oil_ratio;
  const due = (r != null && r >= 1) || (c.days_left != null && c.days_left <= 0) || (c.km_left != null && c.km_left <= 0);
  const pct = r != null ? Math.max(4, Math.min(100, Math.round(r * 100))) : 0;
  if (due) return { cls: 'bad', big: T('change_now'), pill: '⚠️ ' + T('change_now'), pct: 100 };
  let big = '—';
  if (c.km_left != null) big = `${num(c.km_left)} ${T('km')}`;
  else if (c.days_left != null) big = `${c.days_left} ${T('days')}`;
  const parts = [];
  if (c.km_left != null) parts.push(`≈ ${num(c.km_left)} ${T('km')}`);
  if (c.days_left != null) parts.push(`${c.days_left} ${T('days')}`);
  if (!parts.length) return { cls: '', big: '—', pill: T('no_forecast'), pct: 0 };
  const cls = (r || 0) >= 0.8 ? 'warn' : 'ok';
  return { cls, big, pill: (cls === 'ok' ? '✓ ' : '⏳ ') + parts.join(' · ') + ' ' + T('until_change'), pct };
}

// когда менять: дата и/или пробег + сколько осталось (моторное масло и АКПП)
function dueText(date, km) {
  return [date ? dt(date) : '', km ? num(km) + ' ' + T('km') : ''].filter(Boolean).join(' · ');
}
function dueLeft(daysLeft, kmLeft, ratio) {
  if ((ratio != null && ratio >= 1) || (daysLeft != null && daysLeft <= 0) || (kmLeft != null && kmLeft <= 0)) return { bad: true, text: '⚠️ ' + T('change_now') };
  const p = [];
  if (kmLeft != null) p.push(`≈ ${num(kmLeft)} ${T('km')}`);
  if (daysLeft != null) p.push(`${daysLeft} ${T('days')}`);
  return { bad: false, text: p.join(' · ') };
}
function dueBlock(c) {
  const oil = dueText(c.next_date, c.next_mileage), a = c.atf;
  if (!oil && !a) return '';
  const row = (ic, title, when, left) => `<div class="kv"><b style="text-align:left;">${ic} ${esc(title)}</b><span>${esc(when || '—')}</span></div>`
    + (left && left.text ? `<div class="hint" style="text-align:right;margin-top:-4px;${left.bad ? 'color:#FF453A;font-weight:700;' : ''}">${esc(left.text)}</div>` : '');
  return `<div class="g p mt">${oil ? row('🛢', T('oil_title'), oil, dueLeft(c.days_left, c.km_left, c.oil_ratio)) : ''}${a ? row('⚙️', T('atf_title'), dueText(a.next_date, a.next_mileage), dueLeft(a.days_left, a.km_left, a.ratio)) : ''}</div>`;
}

function walletCard(c, i) {
  const f = forecast(c);
  const k = i % 4;
  const from = c.est_km || c.last_mileage;
  return `<div class="slot"><div class="card c${k}" onclick="openPassport(${i})">
      <div class="row1"><div><div class="mdl">${esc([c.brand, c.model].filter(Boolean).join(' ') || T('car'))}</div>
        <div class="pl">${esc(c.plate)}</div></div><div class="wm">Oil<span>Book</span></div></div>
      <div class="lbl"><span>${T('until_oil')}</span><b>${f.big}</b></div>
      <div class="bar"><i class="${f.cls === 'bad' ? 'bad' : ''}" style="width:${f.pct}%"></i></div>
      <div class="ends"><span>${from ? num(from) + ' ' + T('km') : dt(c.last_date)}</span>
        <span>${c.next_mileage ? num(c.next_mileage) + ' ' + T('km') : dt(c.next_date)}</span></div>
    </div><div class="stack1 s${k}"></div><div class="stack2 s${k}"></div></div>`;
}

function itemsText(h) {
  const items = (h.items || []).filter(i => i.name);
  if (items.length) return items.map(i => {
    const nm = i.brand && i.brand !== i.name ? i.brand : i.name;
    const u = i.unit || (String(i.key || '').indexOf('fluid') === 0 ? 'l' : '');
    return esc(nm) + (i.qty && i.qty !== 1 ? ` ${String(i.qty).replace('.', ',')}${unitText(u)}` : '');
  }).join(' · ');
  return esc([h.service, h.oil].filter(Boolean).join(' — ')) + (h.filter ? ', ' + T('filter') : '');
}

function garageView() {
  const d = S.data;
  if (!d.cars.length) {
    return `<h1>${T('garage_title')}</h1><div class="g p empty"><div class="big">🚗</div><h2>${T('garage_empty_title')}</h2>
      <p class="hint">${T('garage_empty')}</p></div>
      <div class="g p mt"><div class="line"><div class="ic">📄</div><div class="b"><div class="t">${T('docs_title')}</div>
      <div class="hint">${T('docs_hint')}</div></div></div>
      <div class="mt"><button class="btn ghost" onclick="go('docs')">${T('add_doc')}</button></div></div>`;
  }
  const many = d.cars.length > 1;
  const c = car();
  const f = forecast(c);
  const shop = c.shop || {};
  const phone = (shop.phone || '').replace(/[^0-9+]/g, '');
  const last = (c.history || [])[0];
  const booked = S.booked[c.plate] || c.booked;
  const soon = (d.docs || []).filter(x => x.days_left <= 30);
  return `${d.owner ? `<button class="lang" style="float:right;margin-top:10px;" onclick="location.href='/tg'">🛠 ${T('owner_panel')}</button>` : ''}<h1>${T('garage_title')}</h1>
    ${window.PTS && d.points_on ? PTS.banner() : ''}
    <div class="wallet ${many ? 'many' : ''}" id="wallet">${d.cars.map(walletCard).join('')}</div>
    ${many ? `<div class="dots">${d.cars.map((_, i) => `<i class="${i === S.idx ? 'on' : ''}"></i>`).join('')}</div>` : ''}
    <div style="margin-top:12px;"><span class="pill ${f.cls}">${f.pill}</span></div>
    ${dueBlock(c)}
    ${last ? `<div class="g p mt">
      <div class="kv" style="padding-top:0;"><b style="text-align:left;">${T('last_visit')}</b><span>${dt(last.date)}</span></div>
      <div class="hint">${itemsText(last)}</div>
      <div class="hint" style="margin-top:3px;">${esc(last.shop || '')}${last.mileage ? ' · ' + num(last.mileage) + ' ' + T('km') : ''}</div>
    </div>` : ''}
    <div class="mt"><button class="btn ${booked ? 'done' : ''}" id="bookBtn" onclick="book()" ${booked ? 'disabled' : ''}>
      ${booked ? '✓ ' + T('booked') : '📅 ' + T('book')}</button></div>
    <div class="two mt">
      ${c.passport ? `<button class="btn ghost" onclick="openPassport(${S.idx})">📘 ${T('open_passport')}</button>
      <button class="btn ghost" onclick="sharePassport()">↗ ${T('share_passport')}</button>` : ''}
    </div>
    ${c.sale_ok ? `<div class="mt"><button class="btn ghost" onclick="openSell()">🏷 ${T('sell_btn')}</button></div>` : ''}
    ${shop.name ? `<h2>${T('your_shop')}</h2><div class="g p">
      <div class="line"><div class="ic">📍</div><div class="b"><div class="t">${esc(shop.name)}</div>
        <div class="hint">${esc([shop.address, shop.hours].filter(Boolean).join(' · '))}</div></div></div>
      <div class="two mt">
        ${phone ? `<a class="btn ghost" href="tel:${esc(phone)}">📞 ${T('call_shop')}</a>` : ''}
        ${shop.lat && shop.lon ? `<button class="btn ghost" onclick="openRoute(${Number(shop.lat)}, ${Number(shop.lon)})">🧭 ${T('route')}</button>` : ''}
      </div></div>` : ''}
    <div class="g p mt line" onclick="go('docs')" style="cursor:pointer;"><div class="ic">📄</div><div class="b">
      <div class="t">${T('docs_title')}</div>
      <div class="hint">${soon.length ? T('docs_soon').replace('{n}', soon.length) : T('docs_hint_short')}</div></div><b style="color:var(--hint);">›</b></div>`;
}

function bindWallet() {
  const w = document.getElementById('wallet');
  if (!w || S.data.cars.length < 2) return;
  const slot = w.children[S.idx];
  if (slot) w.scrollLeft = slot.offsetLeft - 16;
  let t;
  w.addEventListener('scroll', () => {
    clearTimeout(t);
    t = setTimeout(() => {
      let best = 0, dist = 1e9;
      [...w.children].forEach((el, i) => {
        const dd = Math.abs(el.offsetLeft - 16 - w.scrollLeft);
        if (dd < dist) { dist = dd; best = i; }
      });
      if (best !== S.idx) { S.idx = best; haptic(); render(); }
    }, 120);
  }, { passive: true });
}

async function book() {
  const c = car();
  const btn = document.getElementById('bookBtn');
  btn.disabled = true;
  try {
    const r = await api('/api/m/book', { method: 'POST', body: JSON.stringify({ plate: c.plate }) });
    if (!r.ok) throw new Error('x');
    S.booked[c.plate] = true;
    haptic('success');
    toast(T('booked_toast').replace('{shop}', r.shop || ''));
    render();
  } catch (e) { btn.disabled = false; toast(e.message === 'auth' ? T('open_from_bot') : T('err_save')); }
}

function unitText(u) { return u === 'l' ? ' ' + T('l') : (u === 'pc' ? ' ' + T('pc') : ''); }

function historyView() {
  const d = S.data;
  if (!d.cars.length) return `<h1>${T('tab_history')}</h1><div class="g p empty"><div class="big">🕘</div><p class="hint">${T('no_history')}</p></div>`;
  const c = car();
  const sel = d.cars.length > 1 ? `<div class="carsel">${d.cars.map((x, i) =>
    `<button class="${i === S.idx ? 'on' : ''}" onclick="S.idx=${i};haptic();render();">${esc(x.plate)}</button>`).join('')}</div>` : '';
  const total = (c.history || []).reduce((a, h) => a + (Number(h.cost) || 0), 0);
  const visits = c.history.length ? `<div class="tl">${c.history.map(h => {
    const items = (h.items || []).filter(i => i.name).map(i => {
      const u = i.unit || (String(i.key || '').indexOf('fluid') === 0 ? 'l' : '');
      const qty = i.qty ? ` × ${String(i.qty).replace('.', ',')}${unitText(u)}` : '';
      return `<li>${esc(i.name)}${i.brand && i.brand !== i.name ? ' — ' + esc(i.brand) : ''}${qty}</li>`;
    }).join('');
    return `<div class="v g p">
      <div class="v-h"><span>${dt(h.date)}${h.mileage ? ' · ' + num(h.mileage) + ' ' + T('km') : ''}</span><span>${h.cost ? num(h.cost) + ' ' + T('sum') : ''}</span></div>
      <div class="hint">${esc(h.shop || '')}</div>
      ${items ? `<ul>${items}</ul>` : `<div class="hint">${itemsText(h)}</div>`}
    </div>`;
  }).join('')}</div>` : `<div class="g p empty"><p class="hint">${T('no_history')}</p></div>`;
  return `<h1>${T('tab_history')}</h1>${sel}
    <div class="g p"><div class="kv" style="padding:0;"><span>${esc([c.brand, c.model].filter(Boolean).join(' '))} · ${esc(c.plate)}</span>
      <b>${T('visits')}: ${c.history.length}</b></div>
      ${total ? `<div class="kv" style="padding:6px 0 0;"><span>${T('spent_total')}</span><b>${num(total)} ${T('sum')}</b></div>` : ''}</div>
    <h2>${T('service_book')}</h2>${visits}`;
}

function passportUrl(i) { const c = S.data.cars[i == null ? S.idx : i]; return `${location.origin}/passport/${encodeURIComponent(c.passport)}?lang=${S.lang}`; }
function openLink(url) { if (tg && tg.openLink) tg.openLink(url); else window.open(url, '_blank'); }
function openPassport(i) { haptic(); if (S.data.cars[i].passport) openLink(passportUrl(i)); }
function openRoute(lat, lon) { openLink(`https://yandex.uz/maps/?rtext=~${lat},${lon}&rtt=auto`); }
function sharePassport() {
  const c = car();
  const url = `https://t.me/share/url?url=${encodeURIComponent(passportUrl())}&text=${encodeURIComponent(T('share_text').replace('{plate}', c.plate))}`;
  if (tg && tg.openTelegramLink) tg.openTelegramLink(url); else window.open(url, '_blank');
}

// ---------- «Продаю машину»: ссылка на паспорт для покупателя ----------
async function openSell() {
  haptic();
  const c = car();
  S.sell = { plate: c.plate, costs: false, owner: false, days: 30, data: null, busy: false, err: '' };
  render(); window.scrollTo(0, 0);
  try {
    const d = await api('/api/m/sale?plate=' + encodeURIComponent(c.plate));
    if (S.sell && d.ok) { S.sell.data = d; render(); }
  } catch (e) { if (S.sell) { S.sell.err = T('load_error'); render(); } }
}
function sellSet(k, v) { haptic(); S.sell[k] = v; render(); }
function sellKm(d) {
  if (!d || !d.km || !d.km.km) return '';
  if (d.km.state === 'ok') return `<span class="pill ok">✓ ${T('sell_km_ok').replace('{n}', d.km.shops)}</span>`;
  if (d.km.state === 'lower') return `<span class="pill warn">⚠️ ${T('sell_km_lower')}</span>`;
  return '';
}
function sellView() {
  const s = S.sell, c = car(), d = s.data;
  const sw = (k, label) => `<label class="kv sw-row"><b style="text-align:left;font-weight:600;">${label}</b>
      <input type="checkbox" class="sw" ${s[k] ? 'checked' : ''} onchange="sellSet('${k}', this.checked)"></label>`;
  const links = (d && d.links) || [];
  return `<h1>${T('sell_title')}</h1>
    <div class="g p"><div class="t" style="font-weight:800;font-size:18px;letter-spacing:.5px;">${esc(c.plate)}</div>
      <div class="hint">${esc([c.brand, c.model].filter(Boolean).join(' '))}${d && d.km && d.km.km ? ' · ' + num(d.km.km) + ' ' + T('km') : ''}</div>
      <div style="margin-top:8px;">${sellKm(d)}</div></div>
    <p class="hint" style="margin:12px 2px;">${T('sell_hint')}</p>
    <div class="g p">
      <div class="kv" style="padding-top:0;"><b style="text-align:left;font-weight:600;">${T('sell_history')}</b><span>✓</span></div>
      ${sw('costs', T('sell_costs'))}
      ${sw('owner', T('sell_owner'))}
      <div class="hint" style="margin-top:6px;">${T('sell_phone_never')}</div>
      <div class="hint" style="margin-top:12px;">${T('sell_days')}</div>
      <div class="chips">${[7, 30, 0].map(n => `<button class="chip ${s.days === n ? 'on' : ''}" onclick="sellSet('days', ${n})">${n ? T('sell_days_n').replace('{n}', n) : T('sell_forever')}</button>`).join('')}</div>
      <div class="err">${esc(s.err || '')}</div>
      <div class="mt"><button class="btn" onclick="sellCreate()" ${s.busy ? 'disabled' : ''}>🔗 ${T('sell_create')}</button></div>
    </div>
    ${links.length ? `<h2>${T('sell_active')}</h2>` + links.map(x => `<div class="g p mt">
      <div class="sale-qr">${x.qr || ''}</div>
      <div class="t" style="font-weight:700;word-break:break-all;margin-top:8px;">${esc(x.url)}</div>
      <div class="hint">${T('sell_views').replace('{n}', x.views)} · ${x.expires_at ? T('sell_until').replace('{d}', dt(x.expires_at)) : T('sell_forever')}
        · ${x.show_costs ? T('sell_with_costs') : T('sell_no_costs')}</div>
      <div class="two mt"><button class="btn" onclick="sellShare('${esc(x.url)}')">↗ ${T('sell_share')}</button>
        <button class="btn ghost" onclick="sellCopy('${esc(x.url)}')">${T('sell_copy')}</button></div>
      <div class="mt"><button class="btn ghost" style="color:var(--bad);" onclick="sellRevoke('${esc(x.token)}')">${T('sell_revoke')}</button></div>
    </div>`).join('') : ''}`;
}
async function sellCreate() {
  const s = S.sell;
  if (!s || s.busy) return;
  s.busy = true; s.err = ''; render();
  try {
    const d = await api('/api/m/sale', { method: 'POST', body: JSON.stringify({ plate: s.plate, show_costs: s.costs, show_owner: s.owner, days: s.days }) });
    s.busy = false;
    if (!d.ok) { s.err = d.error === 'too_many' ? T('sell_too_many') : T('load_error'); render(); return; }
    s.data = d; haptic('success'); toast(T('sell_created')); render();
  } catch (e) { s.busy = false; s.err = T('load_error'); render(); }
}
function sellShare(url) {
  const c = car();
  openLink(`https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(T('sell_share_text').replace('{plate}', c.plate))}`);
}
function sellCopy(url) {
  if (navigator.clipboard) navigator.clipboard.writeText(url).then(() => toast(T('sell_copied')), () => toast(url));
  else toast(url);
}
async function sellRevoke(token) {
  if (!confirm(T('sell_revoke_q'))) return;
  try {
    const d = await api('/api/m/sale/' + encodeURIComponent(token), { method: 'DELETE' });
    if (d.ok) { S.sell.data.links = S.sell.data.links.filter(x => x.token !== token); toast(T('sell_revoked')); render(); }
  } catch (e) { toast(T('load_error')); }
}
function docStatus(d) {
  if (d.days_left < 0) return { cls: 'bad', text: `${T('expired')} ${-d.days_left} ${T('days')}` };
  if (d.days_left === 0) return { cls: 'bad', text: T('today') };
  if (d.days_left <= 30) return { cls: 'warn', text: `${T('left')} ${d.days_left} ${T('days')}` };
  return { cls: 'ok', text: T('until_date').replace('{date}', dt(d.expires_on)) };
}
function docName(d) { return d.kind === 'other' && d.title ? d.title : T('doc_' + d.kind); }

function docsView() {
  const docs = S.data.docs || [];
  const list = docs.length ? docs.map((d, i) => {
    const st = docStatus(d);
    return `<div class="g p doc" onclick="editDoc(${i})">
      <div class="ic">${KIND_IC[d.kind] || '📄'}</div>
      <div class="doc-b"><div class="doc-t">${esc(docName(d))}</div>
        <div class="hint">${d.plate ? esc(d.plate) + ' · ' : ''}${dt(d.expires_on)}</div></div>
      <div class="doc-s ${st.cls}">${st.text}</div>
    </div>`;
  }).join('') : `<div class="g p empty"><div class="big">📄</div><p class="hint">${T('docs_empty')}</p></div>`;
  return `<h1>${T('docs_title')}</h1><p class="hint" style="margin-top:-6px;">${T('docs_hint')}</p>${list}
    <div class="mt"><button class="btn" onclick="editDoc(-1)">＋ ${T('add_doc')}</button></div>`;
}

function editDoc(i) {
  haptic();
  const plates = (S.data.cars || []).map(c => c.plate);
  S.doc = i >= 0 ? Object.assign({}, S.data.docs[i]) : { kind: 'insurance', title: '', plate: plates.length === 1 ? plates[0] : '', expires_on: '' };
  render(); window.scrollTo(0, 0);
}
function closeView() {
  if (window.PTS && PTS.canBack()) { PTS.back(); return; }
  S.doc = null; S.sell = null; render(); window.scrollTo(0, 0);
}
function keepForm() {
  const t = document.getElementById('docTitle'), p = document.getElementById('docPlate'), d = document.getElementById('docDate');
  if (t) S.doc.title = t.value;
  if (p) S.doc.plate = p.value;
  if (d) S.doc.expires_on = d.value;
}
function setKind(k) { keepForm(); S.doc.kind = k; render(); }

function docForm(d) {
  const plates = (S.data.cars || []).map(c => c.plate);
  if (d.plate && plates.indexOf(d.plate) < 0) plates.push(d.plate);
  return `<button class="back" onclick="closeView()">‹ ${T('back')}</button>
    <div class="g p">
      <h2 style="margin-top:0;">${d.id ? esc(docName(d)) : T('add_doc')}</h2>
      <label class="f">${T('doc_kind')}</label>
      <div class="chips">${KINDS.map(([k, ic]) => `<button class="chip ${d.kind === k ? 'on' : ''}" onclick="setKind('${k}')">${ic} ${T('doc_' + k)}</button>`).join('')}</div>
      ${d.kind === 'other' ? `<label class="f">${T('doc_title')}</label><input id="docTitle" maxlength="60" placeholder="${T('doc_title_ph')}" value="${esc(d.title || '')}">` : ''}
      <label class="f">${T('doc_car')}</label>
      <select id="docPlate"><option value="">${T('doc_no_car')}</option>${plates.map(p => `<option ${p === d.plate ? 'selected' : ''}>${esc(p)}</option>`).join('')}</select>
      <label class="f">${T('doc_date')}</label>
      <input id="docDate" type="date" value="${esc(d.expires_on || '')}">
      <div class="err" id="docErr"></div>
      <div class="two">
        <button class="btn" id="docSave" onclick="saveDoc()">${T('save')}</button>
        ${d.id ? `<button class="btn danger" onclick="deleteDoc()">${T('delete')}</button>` : `<button class="btn ghost" onclick="closeView()">${T('cancel')}</button>`}
      </div>
    </div>`;
}

async function saveDoc() {
  keepForm();
  const d = S.doc;
  const body = { kind: d.kind, title: (d.title || '').trim(), plate: d.plate || '', expires_on: d.expires_on || '', lang: S.lang };
  const err = document.getElementById('docErr');
  if (!body.expires_on) { err.textContent = T('err_date'); return; }
  if (d.kind === 'other' && !body.title) { err.textContent = T('err_title'); return; }
  const btn = document.getElementById('docSave');
  btn.disabled = true;
  try {
    const r = await api(d.id ? `/api/m/documents/${d.id}` : '/api/m/documents', { method: d.id ? 'PUT' : 'POST', body: JSON.stringify(body) });
    if (!r.ok) { err.textContent = r.error === 'too_many' ? T('err_too_many') : (r.error === 'bad_date' ? T('err_date') : T('err_save')); btn.disabled = false; return; }
    S.data.docs = r.docs; S.doc = null;
    haptic('success');
    render();
  } catch (e) { err.textContent = e.message === 'auth' ? T('open_from_bot') : T('err_save'); btn.disabled = false; }
}

function deleteDoc() {
  const run = async ok => {
    if (!ok) return;
    try {
      const r = await api(`/api/m/documents/${S.doc.id}`, { method: 'DELETE' });
      if (r.ok) { S.data.docs = r.docs; S.doc = null; render(); }
    } catch (e) { document.getElementById('docErr').textContent = T('err_save'); }
  };
  if (tg && tg.showConfirm && tg.platform && tg.platform !== 'unknown') tg.showConfirm(T('delete_confirm'), run);
  else run(confirm(T('delete_confirm')));
}

if (tg) {
  try { tg.ready(); tg.expand(); } catch (e) {}
  if (tg.BackButton) tg.BackButton.onClick(closeView);
}
render();
load();
</script>
</body>
</html>
"""


def _security_notify(text):
    if ADMIN_TELEGRAM_ID:
        _send_telegram_message(ADMIN_TELEGRAM_ID, text)


security.set_notifier(_security_notify)


def run_webapp():
    port = int(os.environ.get("PORT", 8000))
    db.init_db()
    try:
        features.migrate()
    except Exception as e:
        logger.error(f"Переключатели бета-теста: {e}")
    # проверка переменных окружения — итог в логах сервера при каждом запуске
    problems = security.log_env_report()
    crit = [m for lvl, m in problems if lvl == "critical"]
    if crit and ADMIN_TELEGRAM_ID:
        _send_telegram_message(ADMIN_TELEGRAM_ID, "⚠️ OilBook: проблемы настройки сервера\n• " + "\n• ".join(crit))
    # пробная точка для бета-теста: создаётся один раз, логин и пароль — админу в Telegram
    def _ensure_test_account():
        try:
            import demo_seed
            demo_seed.ensure_test_account(_send_telegram_message, ADMIN_TELEGRAM_ID)
        except Exception as e:
            logger.error(f"Пробная точка не создана: {e}")
        try:
            import demo_seed
            for r in demo_seed.enrich_all(_send_telegram_message, ADMIN_TELEGRAM_ID):
                if r.get("steps"):
                    logger.info(f"Пробная сеть дополнена: {r}")
        except Exception as e:
            logger.error(f"Пробная сеть не дополнена: {e}")
        try:
            import demo_seed
            demo_seed.seed_winback_all()  # «Возврат клиентов» на пробной сети — один раз
        except Exception as e:
            logger.error(f"Пробные данные «Возврат клиентов» не добавлены: {e}")
        try:
            import demo_seed
            demo_seed.seed_points_all()  # карта точек и отзывы на пробной сети — один раз
        except Exception as e:
            logger.error(f"Пробные данные карты точек не добавлены: {e}")
    threading.Thread(target=_ensure_test_account, daemon=True).start()
    # живой демо-аккаунт для посетителей сайта: собирается каждую ночь, днём пополняется
    try:
        import demo_live
        demo_live.start_background(logger)
    except Exception as e:
        logger.error(f"Демо-аккаунт не запущен: {e}")
    try:
        # waitress — надёжный сервер для работы в интернете (встроенный
        # сервер Flask рассчитан только на разработку)
        from waitress import serve
        # перед сайтом стоит прокси Render: он сообщает настоящий адрес
        # клиента в X-Forwarded-For (последнее значение) и https в
        # X-Forwarded-Proto — без этих настроек waitress их отбрасывает
        serve(app, host="0.0.0.0", port=port, threads=16, channel_timeout=180,
              connection_limit=200, ident="OilBook",
              trusted_proxy="*", trusted_proxy_count=1,
              trusted_proxy_headers="x-forwarded-for x-forwarded-proto",
              clear_untrusted_proxy_headers=True)
    except ImportError:
        app.run(host="0.0.0.0", port=port, use_reloader=False, threaded=True)


def run_webapp_in_thread():
    t = threading.Thread(target=run_webapp, daemon=True)
    t.start()
    return t


# Разделы, вынесенные в отдельные файлы: импортируются последними, когда
# всё, что они берут отсюда, уже определено.
import display  # noqa: E402,F401
import registration  # noqa: E402,F401
import oferta  # noqa: E402,F401  (соглашение /oferta и согласие перед оплатой)
from registration import (  # noqa: E402,F401  (их вызывает bot.py)
    reg_decide, reg_notify_admin, reg_notify_location, reg_notify_stalled,
)
import subscription  # noqa: E402,F401
from subscription import (  # noqa: E402,F401  (нужны остальной программе и bot.py)
    _admin_sub_summary, _sub_owner_link, _sub_ro_ctx, notify_sub_decision, sub_decide,
)
import admin_routes  # noqa: E402,F401
import beta_routes  # noqa: E402,F401  (админка → «Бета-тест»: переключатели и пробные точки)
import jumavoy_api  # noqa: E402,F401  (вход для ИИ-ассистента JUMAVOY по токену)
import print_receipt  # noqa: E402,F401  (печать чека на принтер 80 мм)
import print_sticker  # noqa: E402,F401  (наклейка в машину 120×80 мм)
import queue_routes  # noqa: E402,F401  («Машина готова» и живая очередь)
import demo_routes  # noqa: E402,F401  (живой демо-аккаунт для посетителей сайта: /demo)
import home_routes  # noqa: E402,F401  («Главная»: сводка точки, вариант A «Светлый 3D»)
import returned_routes  # noqa: E402,F401  («Возврат клиентов»: «OilBook вам вернул» и авто-возврат)
import full_export_routes  # noqa: E402,F401  («Экспорт» → полный архив всех данных и авто-отправка в Telegram)
import points_routes  # noqa: E402,F401  (карта точек OilBook и отзывы водителей)
import supplier_routes  # noqa: E402,F401  (возврат фирме, график оплаты)
import prices_routes  # noqa: E402,F401  (экран «Цены»: одна цена продажи на сеть)
import updates  # noqa: E402,F401  (экран «OilBook обновляется» вместо 502)
import wh_routes  # noqa: E402,F401  (склад: обзор сети, приёмка, ревизия, списание, журнал)


if __name__ == "__main__":
    # запуск напрямую (python webapp.py): работаем с модулем webapp, на app
    # которого зарегистрированы и вынесенные маршруты
    import webapp
    webapp.run_webapp()
