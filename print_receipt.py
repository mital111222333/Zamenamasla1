"""Печать чека на чековый принтер (лента 80 мм, например Xprinter XP-A160M).

Вариант D «Чек + талон» (выбран владельцем 10.12.2026): сверху обычный чек,
под линией отреза — талон «Следующая замена» (пробег, дата, номер машины,
масло, телефон точки и QR на бот клиента). Талон клиент кладёт в машину.

Печать идёт через браузер: панель открывает /print/receipt/<id> в скрытом
фрейме и вызывает печать. Принтер подключён к компьютеру по USB и
установлен в Windows как обычный принтер, ширина бумаги 80 мм.

Чек — нефискальный (товарный): закупочные цены, наценка и прибыль в нём
не печатаются никогда. Маршруты регистрируются на общем app из webapp.py
при импорте этого файла."""
import io
import json
from datetime import datetime

from flask import abort, g, render_template_string, request

import database as db
import features
from webapp import _client_link, app, login_required

try:  # QR рисуем на сервере — печать не зависит от внешних сервисов
    import segno
except Exception:  # pragma: no cover - без библиотеки чек печатается без QR
    segno = None

FEATURE = "receipt_print"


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


def _qr_svg(link: str) -> str:
    if not link or segno is None:
        return ""
    try:
        buf = io.BytesIO()
        segno.make(link, error="m").save(buf, kind="svg", scale=3, border=0, xmldecl=False, svgns=True,
                                         svgclass="qr", lineclass=None, omitsize=True)
        return buf.getvalue().decode("utf-8")
    except Exception:
        return ""


def _is_liquid(it: dict) -> bool:
    return it.get("unit") == "l" or str(it.get("key") or "").startswith("fluid_")


def _line_name(it: dict) -> str:
    # у масла/фильтра name — категория («Моторное масло»), brand — сам товар
    return it.get("brand") or it.get("name") or ""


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
        "qr": _qr_svg(link) if talon else "",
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


@app.route("/print/receipt/<int:oc_id>")
@login_required
def print_receipt(oc_id):
    shop = db.get_shop(g.shop_id) or {}
    if not features.enabled(FEATURE, shop):
        abort(404)
    r = receipt_data(oc_id, g.shop_id, g.T)
    if not r:
        abort(404)
    resp = app.make_response(render_template_string(
        RECEIPT_PAGE, r=r, T=g.T, lang=g.lang, auto=request.args.get("auto") == "1"))
    resp.headers["Cache-Control"] = "no-store"
    return resp
