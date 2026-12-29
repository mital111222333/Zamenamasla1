"""Печать чека на чековый принтер (лента 80 мм, например Xprinter XP-A160M).

Вариант D «Чек + талон» (выбран владельцем 10.12.2026): сверху обычный чек,
под линией отреза — талон «Следующая замена» (пробег, дата, номер машины,
масло, телефон точки и QR на бот клиента). Талон клиент кладёт в машину.

Печать идёт через браузер: панель открывает /print/receipt/<id> в скрытом
фрейме и вызывает печать. Принтер подключён к компьютеру по USB и
установлен в Windows как обычный принтер, ширина бумаги 80 мм.

С 29.12.2026 вид чека — «Премиум» (объединение вариантов C и D, выбран
владельцем): номер машины, история замен, которая стекает в каплю масла с
пробегом следующей замены, QR; ниже линии отрыва — сам чек. Прежний вид
остаётся в RECEIPT_PAGE и включается выключателем receipt_premium.

Чек — нефискальный (товарный): закупочные цены, наценка и прибыль в нём
не печатаются никогда. Маршруты регистрируются на общем app из webapp.py
при импорте этого файла."""
import io
import json
import re
from datetime import datetime

from flask import abort, g, render_template_string, request

import database as db
import features
from receipt_art import ART
from webapp import _client_link, app, login_required

try:  # QR рисуем на сервере — печать не зависит от внешних сервисов
    import segno
except Exception:  # pragma: no cover - без библиотеки чек печатается без QR
    segno = None

FEATURE = "receipt_print"
FEATURE_PREMIUM = "receipt_premium"
# что предлагаем проверить, если в этот раз не меняли (первые три)
NOT_DONE_KEYS = ("filter_2", "fluid_2", "fluid_1", "fluid_3", "filter_1")


def _money(v) -> str:
    return f"{int(round(v or 0)):,}".replace(",", " ")


def _qty(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return ""
    return str(int(f)) if f == int(f) else f"{f:g}".replace(".", ",")


def _date(s) -> str:
    """'2027-03-10' или '2026-12-10 19:52:01' → '10.03.2027' (и время, если есть)."""
    s = str(s or "").strip()
    if not s:
        return ""
    s = s.replace("T", " ")
    for n, fmt, out in ((19, "%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M"), (16, "%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M"),
                        (10, "%Y-%m-%d", "%d.%m.%Y")):
        try:
            return datetime.strptime(s[:n], fmt).strftime(out)
        except ValueError:
            continue
    return s


def _qr_svg(link: str, error: str = "m") -> str:
    if not link or segno is None:
        return ""
    try:
        buf = io.BytesIO()
        segno.make(link, error=error).save(buf, kind="svg", scale=3, border=0, xmldecl=False, svgns=True,
                                         svgclass="qr", lineclass=None, omitsize=True)
        return buf.getvalue().decode("utf-8")
    except Exception:
        return ""


def _is_liquid(it: dict) -> bool:
    return it.get("unit") == "l" or str(it.get("key") or "").startswith("fluid_")


def _line_name(it: dict) -> str:
    # у масла/фильтра name — категория («Моторное масло»), brand — сам товар
    return it.get("brand") or it.get("name") or ""


def _split_plate(plate: str) -> tuple:
    """'01A123BC' → ('01', 'A 123 BC'), '01123ABC' → ('01', '123 ABC').
    Прочие номера (иностранные, старые) — без отдельного кода региона."""
    p = re.sub(r"\s+", "", str(plate or "")).upper()
    m = re.fullmatch(r"(\d{2})([A-Z])(\d{3})([A-Z]{2})", p) or re.fullmatch(r"(\d{2})(\d{3})([A-Z]{3})", p)
    return (m.group(1), " ".join(m.groups()[1:])) if m else ("", str(plate or "").strip())


def _fit(text, size, width, per_char) -> int:
    """Кегль, при котором строка гарантированно влезает в width точек."""
    return int(min(size, width / max(1, len(str(text or "")) * per_char)))


def _past_changes(rec: dict, limit: int = 3) -> list:
    """Прошлые визиты этой машины (раньше печатаемого) — от старых к новым."""
    day = str(rec.get("change_date") or "")
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT change_date, mileage FROM oil_changes
            WHERE car_id=? AND id<>? AND COALESCE(mileage, 0)>0
              AND (change_date<? OR (change_date=? AND id<?))
            ORDER BY change_date DESC, id DESC LIMIT ?
        """, (rec["car_id"], rec["id"], day, day, rec["id"], limit)).fetchall()
    return [{"date": _date(str(h["change_date"] or "")[:10]), "km": _money(h["mileage"])} for h in reversed(rows)]


def premium_data(r: dict, rec: dict, T: dict) -> dict:
    """Дополнение к receipt_data для чека «Премиум»."""
    try:
        raw = [i for i in (json.loads(rec.get("items_json") or "[]") or []) if isinstance(i, dict)]
    except (TypeError, ValueError):
        raw = []
    keys = {str(i.get("key") or "") for i in raw}
    is_today = str(rec.get("change_date") or "")[:10] == datetime.now().strftime("%Y-%m-%d")
    region, plate = _split_plate(r["plate"])
    p = {
        "region": region, "plate": plate,
        "plate_px": _fit(plate, 74, 345 if region else 440, 0.58),
        "shop_px": max(30, _fit(r["shop_name"], 50, 576, 0.78)),
        "total_px": _fit(r["total"], 78, 395 if len(T["rp_sum"]) > 4 else 420, 0.76),
        "past": [] if r["walkin"] else _past_changes(rec),
        "day": T["rp_today"] if is_today else _date(str(rec.get("change_date") or "")[:10]),
        "not_done": [], "not_done_title": T["rp_not_done"] if is_today else T["rp_not_done_then"],
        "drop": None,
    }
    if not r["walkin"] and "fluid_0" in keys:
        p["not_done"] = [T["rp_atf"] if k == "fluid_1" else T[k] for k in NOT_DONE_KEYS if k not in keys][:3]
    km, date, label = r["next_km"], r["next_date"], T["sv_next_change"]
    if not km and not date:  # меняли только масло коробки — в капле его срок
        km, date, label = r["atf_km"], _date(rec.get("atf_next_date")), T["rp_atf"]
    if not r["walkin"] and (km or date):
        sub = f"{T['km_short']} {T['rp_or']} {date}" if km and date else (T["km_short"] if km else "")
        big = km or date
        p["drop"] = {"label": label, "big": big, "sub": sub, "px": _fit(big, 76, 385, 0.72)}
    return p


def receipt_data(oc_id: int, shop_id: int, T: dict):
    """Всё, что печатается на чеке, — только из записи своей точки."""
    rec = db.get_oil_change_for_shop(oc_id, shop_id)
    if not rec:
        return None
    shop = db.get_shop(shop_id) or {}
    with db.get_conn() as conn:
        car = conn.execute("""
            SELECT c.plate_number, c.car_brand, c.car_model, cl.link_token, cl.telegram_id
            FROM cars c JOIN clients cl ON cl.id = c.client_id WHERE c.id=?
        """, (rec["car_id"],)).fetchone()
    car = dict(car) if car else {}
    walkin = (car.get("plate_number") or rec.get("plate_number")) == db.WALKIN_PLATE
    try:
        raw = json.loads(rec.get("items_json") or "[]") or []
    except (TypeError, ValueError):
        raw = []
    lines = []
    for it in raw:
        if not isinstance(it, dict):
            continue
        q = it.get("qty")
        qs = _qty(q)
        extra = ""
        if qs and qs != "1":
            extra = f"{qs} {T.get('unit_l', 'l')}" if _is_liquid(it) else f"{qs} {T.get('unit_pc', 'dona')}"
        lines.append({"name": _line_name(it), "extra": extra,
                      "total": T.get("bn_tag", "BONUS") if it.get("bonus") else ("—" if it.get("own") else _money(it.get("total")))})
    cost = rec.get("cost") or 0
    discount = rec.get("discount_amount") or 0
    cash, card = rec.get("cash_amount") or 0, rec.get("card_amount") or 0
    debt = max(0, cost - cash - card)
    model = " ".join(x for x in (car.get("car_brand"), car.get("car_model")) if x)
    oil = next((it for it in raw if isinstance(it, dict) and it.get("key") == "fluid_0"), None)
    oil_line = ""
    if oil:
        oil_line = _line_name(oil) + (f" · {_qty(oil.get('qty'))} {T.get('unit_l', 'l')}" if _qty(oil.get("qty")) else "")
    link = ""
    if not walkin and car.get("link_token") and not car.get("telegram_id"):
        link = _client_link(car["link_token"]) or ""
    talon = (not walkin) and bool(rec.get("next_mileage") or rec.get("next_change_date"))
    atf_talon = (not walkin) and bool(rec.get("atf_next_mileage") or rec.get("atf_next_date"))
    return {
        "id": rec["id"],
        "shop_name": shop.get("shop_name") or shop.get("username") or "",
        "address": shop.get("address") or "",
        "phone": shop.get("phone") or "",
        "when": _date(rec.get("created_at") or rec.get("change_date")),
        "walkin": walkin,
        "plate": "" if walkin else (car.get("plate_number") or rec.get("plate_number") or ""),
        "model": model,
        "mileage": _money(rec["mileage"]) if rec.get("mileage") else "",
        "lines": lines,
        "discount": _money(discount) if discount else "",
        "total": _money(cost),
        "cash": _money(cash) if cash else "",
        "card": _money(card) if card else "",
        "debt": _money(debt) if debt else "",
        "talon": talon,
        "next_km": _money(rec["next_mileage"]) if rec.get("next_mileage") else "",
        "next_date": _date(rec.get("next_change_date")),
        "atf_km": _money(rec["atf_next_mileage"]) if rec.get("atf_next_mileage") else "",
        "oil_line": oil_line,
        "linked": bool(car.get("telegram_id")),
        "qr": _qr_svg(link) if talon or atf_talon else "",
    }


RECEIPT_PAGE = """<!doctype html>
<html lang="{{ lang }}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ T.rp_title }} №{{ r.id }}</title>
<style>
@page { size: 80mm auto; margin: 0; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: #fff; color: #000; }
body { width: 72mm; margin: 0 auto; padding: 2mm 0 6mm;
  font-family: Arial, "Helvetica Neue", "DejaVu Sans", sans-serif; font-size: 12.5px; line-height: 1.35;
  -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.c { text-align: center; } .b { font-weight: 700; } .s { font-size: 11px; }
.r { display: flex; justify-content: space-between; gap: 6px; }
.r > span:first-child { min-width: 0; overflow-wrap: anywhere; }
.r > span:last-child { white-space: nowrap; text-align: right; }
.shop { font-size: 15px; font-weight: 800; text-transform: uppercase; overflow-wrap: anywhere; }
.dash { border-top: 1.5px dashed #000; margin: 6px 0; }
.big { font-size: 19px; font-weight: 800; }
.cut { border-top: 2px dashed #000; margin: 12px 0 9px; position: relative; }
.cut span { position: absolute; left: 0; top: -9px; background: #fff; font-size: 13px; padding-right: 4px; }
.box { border: 2px solid #000; border-radius: 6px; padding: 6px 8px; }
.ttl { letter-spacing: 1px; font-weight: 800; }
.km { font-size: 26px; font-weight: 800; margin: 1px 0; }
.tl { display: flex; justify-content: space-between; align-items: center; gap: 6px; }
.qr { width: 24mm; height: 24mm; flex: none; }
.noprint { margin: 14px auto 0; text-align: center; }
.noprint button { font: 700 15px Arial, sans-serif; padding: 10px 18px; border: 0; border-radius: 10px;
  background: #1f5cff; color: #fff; cursor: pointer; }
@media print { .noprint { display: none; } }
</style></head>
<body>
  <div class="c shop">{{ r.shop_name }}</div>
  {% if r.address or r.phone %}<div class="c s">{{ r.address }}{% if r.address and r.phone %} · {% endif %}{{ r.phone }}</div>{% endif %}
  <div class="dash"></div>
  {% if not r.walkin %}
  <div class="r"><span class="b">{{ r.plate }}</span><span>{{ r.model }}</span></div>
  <div class="r s"><span>{{ r.when }} · №{{ r.id }}</span><span>{% if r.mileage %}{{ r.mileage }} {{ T.km_short }}{% endif %}</span></div>
  {% else %}
  <div class="r s"><span>{{ T.rp_sale }}</span><span>{{ r.when }} · №{{ r.id }}</span></div>
  {% endif %}
  <div class="dash"></div>
  {% for l in r.lines %}
  <div class="r"><span>{{ l.name }}{% if l.extra %} · {{ l.extra }}{% endif %}</span><span>{{ l.total }}</span></div>
  {% endfor %}
  {% if r.discount %}<div class="r"><span>{{ T.rp_discount }}</span><span>−{{ r.discount }}</span></div>{% endif %}
  <div class="dash"></div>
  <div class="r big"><span>{{ T.rp_total }}</span><span>{{ r.total }}</span></div>
  {% if r.cash or r.card or r.debt %}
  <div class="s">{% if r.cash %}{{ T.rp_cash }} {{ r.cash }}{% endif %}{% if r.cash and r.card %} · {% endif %}{% if r.card %}{{ T.rp_card }} {{ r.card }}{% endif %}{% if r.debt %}{% if r.cash or r.card %} · {% endif %}<b>{{ T.rp_debt }} {{ r.debt }}</b>{% endif %}</div>
  {% endif %}
  <div class="c s" style="margin-top:6px">{{ T.rp_thanks }} · OilBook.uz</div>
  {% if r.talon %}
  <div class="cut"><span>✂</span></div>
  <div class="box">
    <div class="c ttl">{{ T.rp_next_title }}</div>
    {% if r.next_km %}<div class="c km">{{ r.next_km }} {{ T.km_short }}</div>{% endif %}
    {% if r.next_date %}<div class="c b">{% if r.next_km %}{{ T.rp_or }} {% endif %}{{ r.next_date }}</div>{% endif %}
    {% if r.atf_km %}<div class="c s">{{ T.rp_atf }}: {{ r.atf_km }} {{ T.km_short }}</div>{% endif %}
    <div class="dash"></div>
    <div class="tl">
      <div class="s">{{ r.plate }}{% if r.oil_line %}<br>{{ r.oil_line }}{% endif %}<br><b>{{ r.shop_name }}</b>{% if r.phone %}<br>{{ r.phone }}{% endif %}
        {% if r.qr %}<br>{{ T.rp_scan }}{% elif r.linked %}<br>{{ T.rp_tg_on }}{% endif %}</div>
      {% if r.qr %}{{ r.qr|safe }}{% endif %}
    </div>
  </div>
  {% endif %}
  <div class="noprint"><button type="button" onclick="window.print()">{{ T.rp_print }}</button></div>
  {% if auto %}<script>window.addEventListener('load', function () { setTimeout(function () { window.print(); }, 150); });</script>{% endif %}
</body></html>"""


# шрифты печатных страниц (чек и наклейка) — свои файлы, без внешних сервисов
FONTS_HEAD = """{% for f in ('onest-latin', 'unbounded-latin', 'onest-cyrillic', 'unbounded-cyrillic') %}<link rel="preload" as="font" type="font/woff2" crossorigin href="/static/receipt/{{ f }}.woff2">
{% endfor %}<style>
{% for fam in ('Onest', 'Unbounded') %}@font-face { font-family: "{{ fam }}"; font-weight: 200 900; font-display: block; src: url(/static/receipt/{{ fam|lower }}-cyrillic.woff2) format("woff2"); unicode-range: U+0301, U+0400-045F, U+0490-0491, U+04B0-04B1, U+2116; }
@font-face { font-family: "{{ fam }}"; font-weight: 200 900; font-display: block; src: url(/static/receipt/{{ fam|lower }}-latin.woff2) format("woff2"); unicode-range: U+0000-00FF, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+2000-206F, U+20AC, U+2122, U+2212; }
{% endfor %}"""

PREMIUM_PAGE = """<!doctype html>
<html lang="{{ lang }}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ T.rp_title }} №{{ r.id }}</title>
%%FONTS%%@page { size: 80mm auto; margin: 0; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: #fff; color: #000; }
body { width: 72mm; margin: 0 auto; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
/* вёрстка в точках принтера: 576 точек = 72 мм */
.p { width: 576px; zoom: .47244; padding: 14px 0 44px; font: 500 28px/1.3 Onest, Arial, "DejaVu Sans", sans-serif; }
.p svg { display: block; }
.u { font-family: Unbounded, Onest, Arial, sans-serif; font-weight: 800; }
.c { text-align: center; }
.shop { font-weight: 900; line-height: 1.1; letter-spacing: -1px; overflow-wrap: anywhere; }
.adr { font-size: 25px; font-weight: 600; margin-top: 4px; }
.rw { display: flex; justify-content: space-between; gap: 16px; }
.rw > span:first-child { min-width: 0; overflow-wrap: anywhere; }
.rw > span:last-child { white-space: nowrap; }
.plate { display: flex; height: 112px; border: 7px solid #000; border-radius: 20px; margin: 14px 0 8px; font-weight: 800; line-height: 1; }
.plate > div { display: flex; align-items: center; justify-content: center; }
.plate .reg { width: 118px; border-right: 5px solid #000; font-size: 68px; }
.plate .num { flex: 1; white-space: nowrap; }
.plate .uz { width: 80px; flex-direction: column; gap: 6px; font-size: 28px; }
.hs { display: grid; grid-template-columns: 1fr 56px 1fr; align-items: center; height: 47px; position: relative; }
.hs:before { content: ""; position: absolute; left: 286px; top: 0; bottom: 0; width: 5px; background: #000; }
.hs svg { position: relative; margin: 0 auto; }
.hs span:first-child { text-align: right; }
.hs.on { height: 64px; font-size: 31px; font-weight: 800; }
.drop { position: relative; height: 536px; break-inside: avoid; }
.drop i { position: absolute; left: 286px; top: 0; width: 5px; height: 22px; background: #000; }
.drop svg { position: absolute; left: 0; top: 10px; }
.drop div { position: absolute; left: 0; right: 0; top: 286px; text-align: center; font-weight: 700; line-height: 1.2; }
.drop b { display: block; font-weight: 900; line-height: 85px; letter-spacing: -3px; white-space: nowrap; }
.drop em { font-style: normal; font-size: 31px; font-weight: 800; }
.tg { display: flex; gap: 26px; align-items: center; margin-top: 16px; font-weight: 600; break-inside: avoid; }
.tg b { font-size: 34px; font-weight: 800; line-height: 1.25; }
.tg .q { width: 165px; height: 165px; flex: none; }
.qr { width: 165px; height: 165px; shape-rendering: crispEdges; }
.cut { border-top: 4px dashed #000; margin: 20px 0 14px; }
.ln { height: 5px; background: #000; margin: 8px 0 12px; }
.ln.t { height: 3px; margin: 12px 0 10px; }
.it { display: flex; flex-direction: column; gap: 5px; }
.ck { display: flex; align-items: flex-start; gap: 12px; }
.ck svg { flex: none; width: 34px; height: 34px; }
.pad { padding-left: 46px; }
.nd { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 6px 8px; font-weight: 600; font-size: {{ 26 if lang == 'uz' else 22 }}px; }
.nd .ck { align-items: center; gap: 8px; white-space: nowrap; }
.oil { margin-top: 10px; break-inside: avoid; }
.sum { background: #000; color: #fff; border-radius: 0 0 34px 34px; margin-top: -1px; padding: 0 28px 22px; }
.sum .rw { align-items: baseline; }
.sum .big { font-weight: 900; line-height: 1.1; letter-spacing: -4px; }
.pay { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0 20px; font-weight: 700; margin-top: 4px; }
.noprint { margin: 14px auto; text-align: center; }
.noprint button { font: 700 15px Arial, sans-serif; padding: 10px 18px; border: 0; border-radius: 10px; background: #1f5cff; color: #fff; cursor: pointer; }
@media print { .noprint { display: none; } }
</style></head>
<body><div class="p">
  <div class="c u shop" style="font-size:{{ p.shop_px }}px">{{ r.shop_name }}</div>
  {% if r.address or r.phone %}<div class="c adr">{{ r.address }}{% if r.address and r.phone %} · {% endif %}<span style="white-space:nowrap">{{ r.phone }}</span></div>{% endif %}
  {% if not r.walkin %}
  <div class="plate" role="img" aria-label="{{ r.plate }}">
    {% if p.region %}<div class="reg">{{ p.region }}</div>{% endif %}
    <div class="num" style="font-size:{{ p.plate_px }}px">{{ p.plate }}</div>
    {% if p.region %}<div class="uz">{{ A.flag|safe }}UZ</div>{% endif %}
  </div>
  {% if r.model or r.mileage %}<div class="rw" style="font-weight:700"><span>{{ r.model }}</span><span>{% if r.mileage %}{{ r.mileage }} {{ T.km_short }}{% endif %}</span></div>{% endif %}
  {% if p.past %}<div class="c u" style="font-size:30px;margin:12px 0 4px">{{ T.rp_history }}</div>
  {% for h in p.past %}<div class="hs"><span>{{ h.date }}</span>{{ A.mini|safe }}<span>{{ h.km }} {{ T.km_short }}</span></div>
  {% endfor %}{% endif %}
  {% if p.drop or p.past %}<div class="hs on"{% if not p.past %} style="margin-top:12px"{% endif %}><span>{{ p.day }}</span>{{ A.mini_on|safe }}<span>{% if r.mileage %}{{ r.mileage }} {{ T.km_short }}{% endif %}</span></div>{% endif %}
  {% if p.drop %}<div class="drop"><i></i>{{ A.drop|safe }}
    <div>{{ p.drop.label }}<b class="u" style="font-size:{{ p.drop.px }}px">{{ p.drop.big }}</b><em>{{ p.drop.sub }}</em></div>
  </div>
  <div class="tg">
    {% if r.qr %}<div class="q">{{ r.qr|safe }}</div>{% endif %}
    <div{% if not r.qr %} class="c" style="flex:1"{% endif %}>
      {% if r.qr %}<b>{{ T.rp_tg_title }}</b><br>{{ T.rp_qr }}{% elif r.linked %}<b>{{ T.rp_tg_on }}</b>{% endif %}
      {% if r.oil_line %}<br>{{ r.oil_line }}{% endif %}
      {% if r.atf_km and p.drop.label != T.rp_atf %}<br>{{ T.rp_atf }}: {{ r.atf_km }} {{ T.km_short }}{% endif %}
    </div>
  </div>{% endif %}
  {% endif %}
  <div class="cut"></div>
  <div class="rw" style="align-items:baseline"><span class="u" style="font-size:{{ 36 if r.id < 1000000 else 30 }}px">{{ T.rp_title }} №{{ r.id }}</span><span style="font-size:25px;font-weight:600">{{ r.when }}</span></div>
  <div class="ln"></div>
  <div class="it">
    {% for l in r.lines %}<div class="rw"><span class="ck">{% if not r.walkin %}{{ A.on|safe }}{% endif %}<span>{{ l.name }}{% if l.extra %}, {{ l.extra }}{% endif %}</span></span><span>{{ l.total }}</span></div>
    {% endfor %}
    {% if r.discount %}<div class="rw"><span{% if not r.walkin %} class="pad"{% endif %}>{{ T.rp_discount }}</span><span>−{{ r.discount }}</span></div>{% endif %}
  </div>
  {% if p.not_done %}<div class="ln t"></div>
  <div style="font-size:25px;font-weight:700;margin-bottom:6px">{{ p.not_done_title }}</div>
  <div class="nd">{% for n in p.not_done %}<span class="ck">{{ A.off|safe }}{{ n }}</span>{% endfor %}</div>{% endif %}
  <div class="oil">{{ A.wave|safe }}
    <div class="sum">
      <div class="rw"><span style="font-size:32px;font-weight:800;white-space:nowrap">{{ T.rp_sum }}</span><span class="u big" style="font-size:{{ p.total_px }}px">{{ r.total }}</span></div>
      {% if r.cash or r.card or r.debt %}<div class="pay">{% if r.cash %}<span>{{ T.rp_cash }} {{ r.cash }}</span>{% endif %}{% if r.card %}<span>{{ T.rp_card }} {{ r.card }}</span>{% endif %}{% if r.debt %}<span>{{ T.rp_debt }} {{ r.debt }}</span>{% endif %}</div>{% endif %}
    </div>
  </div>
  <div class="rw" style="align-items:baseline;margin-top:14px"><span class="u" style="font-size:30px">{{ T.rp_thanks }}</span><span style="font-size:25px;font-weight:600">{% if not r.walkin %}{{ T.rp_road }} {% endif %}OilBook.uz</span></div>
  </div>
  <div class="noprint"><button type="button" onclick="window.print()">{{ T.rp_print }}</button></div>
  {% if auto %}<script>window.addEventListener('load', function () { document.fonts.ready.then(function () { setTimeout(function () { window.print(); }, 150); }); });</script>{% endif %}
</body></html>""".replace("%%FONTS%%", FONTS_HEAD)


@app.route("/print/receipt/<int:oc_id>")
@login_required
def print_receipt(oc_id):
    shop = db.get_shop(g.shop_id) or {}
    if not features.enabled(FEATURE, shop):
        abort(404)
    r = receipt_data(oc_id, g.shop_id, g.T)
    if not r:
        abort(404)
    page, extra = RECEIPT_PAGE, {}
    if features.enabled(FEATURE_PREMIUM, shop):
        rec = db.get_oil_change_for_shop(oc_id, g.shop_id)
        page, extra = PREMIUM_PAGE, {"p": premium_data(r, rec, g.T), "A": ART}
    resp = app.make_response(render_template_string(
        page, **extra, r=r, T=g.T, lang=g.lang, auto=request.args.get("auto") == "1"))
    resp.headers["Cache-Control"] = "no-store"
    return resp
