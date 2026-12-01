"""Meta Pixel и Conversions API для рекламы OilBook в Instagram/Facebook.

Пока переменная окружения META_PIXEL_ID не задана — модуль ничего не делает.

  META_PIXEL_ID         — ID пикселя (Events Manager → Источники данных)
  META_CAPI_TOKEN       — токен Conversions API (там же → Настройки → «Создать маркер доступа»).
                          Без него работают только события из браузера.
  META_TEST_EVENT_CODE  — код «Тестовых событий» (TEST12345) на время проверки; потом убрать.

События воронки:
  PageView / ViewContent / PlanSelect — браузер, лендинг /welcome
  Lead          — заявка отправлена (браузер + сервер, один event_id → Meta склеит)
  StartTrial    — заявка одобрена, начался пробный период (сервер)
  Purchase      — подтверждённая оплата подписки (сервер, сумма в USD)
"""
import hashlib
import json
import logging
import os
import re
import threading
import time

import requests

logger = logging.getLogger(__name__)

_GRAPH = "https://graph.facebook.com/v21.0"
_PIXEL_RE = re.compile(r"^\d{5,20}$")


def pixel_id() -> str:
    pid = (os.environ.get("META_PIXEL_ID") or "").strip()
    return pid if _PIXEL_RE.match(pid) else ""


def head_snippet() -> str:
    """Базовый код пикселя для <head>. Пустая строка, если пиксель не настроен."""
    pid = pixel_id()
    if not pid:
        return ""
    return (
        "<script>!function(f,b,e,v,n,t,s){if(f.fbq)return;n=f.fbq=function(){n.callMethod?"
        "n.callMethod.apply(n,arguments):n.queue.push(arguments)};if(!f._fbq)f._fbq=n;n.push=n;"
        "n.loaded=!0;n.version='2.0';n.queue=[];t=b.createElement(e);t.async=!0;t.src=v;"
        "s=b.getElementsByTagName(e)[0];s.parentNode.insertBefore(t,s)}(window,document,'script',"
        "'https://connect.facebook.net/en_US/fbevents.js');"
        f"fbq('init','{pid}');fbq('track','PageView');</script>"
        f'<noscript><img height="1" width="1" style="display:none" alt="" '
        f'src="https://www.facebook.com/tr?id={pid}&ev=PageView&noscript=1"></noscript>'
    )


def _h(value) -> str:
    value = str(value or "").strip().lower()
    return hashlib.sha256(value.encode("utf-8")).hexdigest() if value else ""


def _phone_digits(phone) -> str:
    d = "".join(ch for ch in str(phone or "") if ch.isdigit())
    return "998" + d if len(d) == 9 else d


def build_event(name: str, *, event_id: str, phone=None, external_id=None, first_name=None, city=None,
                fbp=None, fbc=None, client_ip=None, user_agent=None, source_url=None,
                value=None, currency="USD", custom: dict = None) -> dict:
    user = {"country": [_h("uz")]}
    if _phone_digits(phone):
        user["ph"] = [_h(_phone_digits(phone))]
    if external_id:
        user["external_id"] = [_h(external_id)]
    if first_name:
        user["fn"] = [_h(first_name.split()[0])]
    if city:
        user["ct"] = [_h(re.sub(r"[^a-z]", "", str(city).lower()))]
    if fbp:
        user["fbp"] = str(fbp)[:200]
    if fbc:
        user["fbc"] = str(fbc)[:300]
    if client_ip:
        user["client_ip_address"] = client_ip
    if user_agent:
        user["client_user_agent"] = str(user_agent)[:400]
    ev = {"event_name": name, "event_time": int(time.time()), "event_id": event_id,
          "action_source": "website", "user_data": user}
    if source_url:
        ev["event_source_url"] = source_url
    data = dict(custom or {})
    if value is not None:
        data.update(value=round(float(value), 2), currency=currency)
    if data:
        ev["custom_data"] = data
    return ev


def _post(events: list):
    pid, token = pixel_id(), (os.environ.get("META_CAPI_TOKEN") or "").strip()
    body = {"data": json.dumps(events), "access_token": token}
    test = (os.environ.get("META_TEST_EVENT_CODE") or "").strip()
    if test:
        body["test_event_code"] = test
    try:
        r = requests.post(f"{_GRAPH}/{pid}/events", data=body, timeout=10)
        if not r.ok:
            logger.warning(f"Meta CAPI {events[0]['event_name']}: HTTP {r.status_code} — {r.text[:300]}")
    except Exception as e:
        logger.warning(f"Meta CAPI {events[0]['event_name']} не отправлено: {e}")


def send(name: str, **kw) -> bool:
    """Событие на сервер Meta в фоне (ответ клиенту не ждёт). False — CAPI не настроен."""
    if not pixel_id() or not (os.environ.get("META_CAPI_TOKEN") or "").strip():
        return False
    try:
        ev = build_event(name, **kw)
    except Exception as e:
        logger.warning(f"Meta CAPI {name}: не собрано событие: {e}")
        return False
    threading.Thread(target=_post, args=([ev],), daemon=True).start()
    return True
