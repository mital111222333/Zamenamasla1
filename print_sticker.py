"""
Наклейка в машину 120×80 мм на ту же ленту 80 мм (вариант 2 «Горизонтальная»,
выбран владельцем 29.12.2026): печатается повёрнутой, клеится лёжа. Капля со
следующей заменой, номер, пробег, что залито и заменено, QR и реклама OilBook.
Цен на наклейке нет: она остаётся в машине.

QR ведёт в бота со ссылкой st_<токен>: по ней владелец привязывается один раз,
а чужой человек, отсканировавший наклейку позже, машину себе не заберёт
(проверка — в bot.start).
"""
import json
import re

from flask import abort, g, render_template_string, request

import database as db
import features
from print_receipt import FONTS_HEAD, _date, _fit, _line_name, _qr_svg, _qty, premium_data, receipt_data
from receipt_art import ART
from webapp import _client_link, app, login_required

FEATURE = "car_sticker"
DONE_KEYS = ("filter_0", "filter_1", "filter_2", "filter_3", "fluid_1", "fluid_2", "fluid_3", "fluid_4")


def sticker_data(oc_id: int, shop_id: int, T: dict):
    """Данные наклейки — только из записи своей точки; у продажи без машины её нет."""
    r = receipt_data(oc_id, shop_id, T)
    if not r or r["walkin"] or not r["plate"]:
        return None
    rec = db.get_oil_change_for_shop(oc_id, shop_id)
    p = premium_data(r, rec, T)
    try:
        items = [i for i in (json.loads(rec.get("items_json") or "[]") or []) if isinstance(i, dict)]
    except (TypeError, ValueError):
        items = []
    keys = {str(i.get("key") or "") for i in items}
    done = [T["rp_atf"] if k == "fluid_1" else T[k] for k in DONE_KEYS if k in keys
            and not (k == "fluid_1" and (r["atf_km"] or "fluid_0" not in keys))]   # КПП — отдельной строкой
    done = ", ".join([done[0]] + [d[:1].lower() + d[1:] if not d[:2].isupper() and d != T["rp_atf"] else d
                                  for d in done[1:]]) if done else ""
    day = _date(str(rec.get("change_date") or "")[:10])
    # срок не указан — в капле то, что известно: когда и на каком пробеге меняли
    d = p["drop"] or {"label": T["st_done"], "big": r["mileage"] or day,
                      "sub": f"{T['km_short']}, {day}" if r["mileage"] else ""}
    with db.get_conn() as conn:
        row = conn.execute("SELECT cl.link_token FROM cars c JOIN clients cl ON cl.id=c.client_id WHERE c.id=?",
                           (rec["car_id"],)).fetchone()
    link = _client_link("st_" + row["link_token"]) if row and row["link_token"] else None
    qr = _qr_svg(link, "l") if link else ""
    m = re.search(r'viewBox="0 0 (\d+)', qr)
    n = round(int(m.group(1)) / 3) if m else 37   # _qr_svg рисует с масштабом 3
    qr_px = n * max(1, 148 // n)   # модуль QR — целое число точек принтера, иначе на термоленте смазывается
    oil = r["oil_line"].replace(" · ", ", ")
    if not oil:   # меняли только масло коробки — показываем его
        atf = next((i for i in items if i.get("key") == "fluid_1"), None)
        if atf:
            oil = _line_name(atf) + (f", {_qty(atf.get('qty'))} {T.get('unit_l', 'l')}" if _qty(atf.get("qty")) else "")
    return {
        "id": r["id"], "shop": r["shop_name"], "phone": r["phone"],
        "shop_px": max(24, _fit(r["shop_name"], 42, 440, 0.76)),
        "region": p["region"], "plate": p["plate"],
        "plate_px": _fit(p["plate"], 62, 268 if p["region"] else 400, 0.58),
        "date": day, "km": r["mileage"], "drop": d, "drop_px": _fit(d["big"], 56, 292, 0.73),
        "oil": oil, "done": done,
        "atf": r["atf_km"] if d["label"] != T["rp_atf"] else "",
        "small": len(oil) > 25 or len(done) > 27,
        "qr": qr, "qr_px": qr_px,
    }


PAGE = """<!doctype html>
<html lang="{{ lang }}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ T.st_btn }} №{{ s.id }}</title>
%%FONTS%%@page { size: 80mm auto; margin: 0; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: #fff; color: #000; }
body { width: 72mm; margin: 0 auto; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
/* 576 × 956 точек = 72 × 119,5 мм; сама наклейка лежит на боку */
.p { position: relative; width: 576px; height: 956px; zoom: .47244; overflow: hidden; font: 600 27px/1.25 Onest, Arial, "DejaVu Sans", sans-serif; break-inside: avoid; }
.st { position: absolute; left: 576px; top: 14px; width: 906px; height: 576px; transform: rotate(90deg); transform-origin: 0 0; border: 5px solid #000; border-radius: 34px; overflow: hidden; }
.st svg { display: block; }
.u { font-family: Unbounded, Onest, Arial, sans-serif; }
.drop svg { position: absolute; left: 6px; top: 6px; }
.drop div { position: absolute; left: 6px; width: 400px; top: 206px; text-align: center; font-size: 24px; font-weight: 700; }
.drop b { display: block; font-weight: 900; line-height: 64px; letter-spacing: -2px; white-space: nowrap; }
.drop em { font-style: normal; font-size: 25px; font-weight: 800; white-space: nowrap; }
.inf { position: absolute; left: 424px; right: 28px; top: 16px; height: 374px; overflow: hidden; }
.shop { font-weight: 900; line-height: 1.12; max-height: 2.24em; overflow: hidden; overflow-wrap: anywhere; }
.plate { display: flex; height: 88px; border: 6px solid #000; border-radius: 16px; margin: 10px 0 12px; font-weight: 800; line-height: 1; }
.plate > div { display: flex; align-items: center; justify-content: center; }
.plate .reg { width: 86px; border-right: 5px solid #000; font-size: 54px; }
.plate .num { flex: 1; white-space: nowrap; }
.plate .uz { width: 64px; font-size: 26px; }
.rw { display: flex; justify-content: space-between; font-size: 29px; font-weight: 800; white-space: nowrap; border-bottom: 4px solid #000; padding-bottom: 8px; margin-bottom: 8px; }
.wk { font-size: 29px; line-height: 1.33; }
.wk.sm { font-size: 24px; line-height: 1.25; }
.wk div { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 1; overflow: hidden; overflow-wrap: anywhere; }
.wk.sm div { -webkit-line-clamp: 2; }
.wk .o { font-weight: 800; }
.ad { position: absolute; left: 0; right: 0; bottom: 0; height: 172px; background: #000; color: #fff; display: flex; align-items: center; justify-content: space-between; padding: 0 3px 0 32px; }
.ad .l { display: flex; align-items: center; gap: 12px; font-size: 54px; font-weight: 800; line-height: 1; white-space: nowrap; }
.ad .t { font-size: {{ 28 if lang == 'uz' else 26 }}px; font-weight: 700; margin-top: 10px; white-space: nowrap; }
.ad .q { width: 166px; height: 166px; display: flex; align-items: center; justify-content: center; background: #fff; border-radius: 12px 12px 28px 12px; flex: none; }
.qr { width: {{ s.qr_px }}px; height: {{ s.qr_px }}px; shape-rendering: crispEdges; }
.noprint { margin: 14px auto; text-align: center; }
.noprint button { font: 700 15px Arial, sans-serif; padding: 10px 18px; border: 0; border-radius: 10px; background: #1f5cff; color: #fff; cursor: pointer; }
@media print { .noprint { display: none; } }
</style></head>
<body><div class="p"><div class="st">
  <div class="drop">{{ A.drop_s|safe }}<div>{{ s.drop.label }}<b class="u" style="font-size:{{ s.drop_px }}px">{{ s.drop.big }}</b><em>{{ s.drop.sub }}</em></div></div>
  <div class="inf">
    <div class="shop u" style="font-size:{{ s.shop_px }}px">{{ s.shop }}</div>
    {% if s.phone %}<div style="font-weight:700;white-space:nowrap">{{ s.phone }}</div>{% endif %}
    <div class="plate" role="img" aria-label="{{ s.plate }}">{% if s.region %}<div class="reg">{{ s.region }}</div>{% endif %}<div class="num" style="font-size:{{ s.plate_px }}px">{{ s.plate }}</div>{% if s.region %}<div class="uz">UZ</div>{% endif %}</div>
    <div class="rw"><span>{{ s.date }}</span><span>{% if s.km %}{{ s.km }} {{ T.km_short }}{% endif %}</span></div>
    <div class="wk{% if s.small %} sm{% endif %}">
      {% if s.oil %}<div class="o">{{ s.oil }}</div>{% endif %}
      {% if s.done %}<div>{{ s.done }}</div>{% endif %}
      {% if s.atf %}<div>{{ T.rp_atf }}: {{ s.atf }} {{ T.km_short }}</div>{% endif %}
    </div>
  </div>
  <div class="ad"><div><div class="l u">{{ A.logo|safe }}OilBook.uz</div><div class="t">{{ T.st_ad }}</div></div>{% if s.qr %}<div class="q">{{ s.qr|safe }}</div>{% endif %}</div>
</div></div>
  <div class="noprint"><button type="button" onclick="window.print()">{{ T.rp_print }}</button></div>
  {% if auto %}<script>window.addEventListener('load', function () { document.fonts.ready.then(function () { setTimeout(function () { window.print(); }, 150); }); });</script>{% endif %}
</body></html>""".replace("%%FONTS%%", FONTS_HEAD)


@app.route("/print/sticker/<int:oc_id>")
@login_required
def print_sticker(oc_id):
    if not features.enabled(FEATURE, db.get_shop(g.shop_id) or {}):
        abort(404)
    s = sticker_data(oc_id, g.shop_id, g.T)
    if not s:
        abort(404)
    resp = app.make_response(render_template_string(
        PAGE, s=s, A=ART, T=g.T, lang=g.lang, auto=request.args.get("auto") == "1"))
    resp.headers["Cache-Control"] = "no-store"
    return resp
