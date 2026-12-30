"""Табло у входа и сканер номеров для каждой точки (по её anpr_token):
приём номера от ANPR-камеры или телефона, состояние табло, страница табло
для телевизора, страница сканера с обычной камеры и архив «агента» для
камеры на компьютере.

Маршруты регистрируются на общем app из webapp.py при импорте этого файла
(webapp.py импортирует его в самом конце). Кто сейчас на табло
(_display_states) хранится в webapp.py: его меняет и форма замены."""
import json
import os
import re
import time

from flask import g, jsonify, redirect, render_template_string, request, send_file

import database as db
import features
import i18n
from webapp import (
    DISPLAY_SHOW_SECONDS, PLATE_DECODE_JS, PUBLIC_URL, _camera_seen, _can_edit_contacts,
    _display_lock, _display_states, app, employee_blocked, login_required,
)

CAMERA_SOURCES = ("webcam", "laptop", "ipcam", "anpr")


# ============ ТАБЛО (для ANPR-камеры + телевизора у входа, своё на каждую точку) ============

def _extract_plate_from_request():
    """→ (номер, [запасные прочтения]). Камера OilBook присылает JSON с
    candidates; ANPR-камеры Hikvision — XML, телефонный сканер — один номер."""
    cands = []
    plate = request.args.get("plate")
    if not plate and request.is_json:
        data = request.get_json(silent=True) or {}
        for key in ("plate", "plateNumber", "licensePlate", "carNumber", "car_number"):
            if data.get(key):
                plate = data[key]
                break
        raw = data.get("candidates")
        if isinstance(raw, list):
            cands = [str(c) for c in raw[:6] if isinstance(c, (str, int))]
    if not plate and request.form.get("plate"):
        plate = request.form.get("plate")
    if not plate:
        for f in request.files.values():
            if (f.mimetype or "").endswith("xml") or (f.filename or "").endswith(".xml"):
                xml_text = f.read().decode("utf-8", errors="ignore")
                m = re.search(r"<(?:licensePlate|plateNumber)>([^<]+)</(?:licensePlate|plateNumber)>", xml_text)
                if m:
                    plate = m.group(1)
                    break
    return plate, cands


# Буквы и цифры, которые камера путает чаще всего (особенно издалека и в
# движении). Если прочтение отличается от машины из базы точки ровно одним
# таким символом — это та самая машина.
_CONFUSABLE = {frozenset(p) for p in (
    "0O", "0D", "OD", "0Q", "OQ", "DQ", "1I", "1T", "IT", "2Z", "5S", "6G", "8B", "3B", "4A", "7T",
    "HM", "HN", "MN", "UV", "CG", "EF", "KX", "PR", "LI", "JI", "YV",
)}
_PLATE_OK = re.compile(r"^[A-Z0-9]{5,12}$")


def _one_confusable_apart(a, b):
    if len(a) != len(b):
        return False
    diff = [(x, y) for x, y in zip(a, b) if x != y]
    return len(diff) == 1 and frozenset(diff[0]) in _CONFUSABLE


def match_plate(shop_id, plate, candidates=()):
    """Номер с камеры → (номер для табло, найден ли в базе точки).
    1) любое из прочтений точно есть в базе — берём его;
    2) ровно одна машина базы отличается от прочтения одним «спорным»
       символом (O↔0, B↔8, …) — исправляем на неё;
    3) иначе — первое прочтение (новый клиент)."""
    order = []
    for p in [plate, *candidates]:
        p = db.normalize_plate(str(p or ""))[:20]
        if _PLATE_OK.match(p) and p not in order:
            order.append(p)
    if not order:
        return db.normalize_plate(str(plate or ""))[:20], False
    with db.get_conn() as conn:
        rows = conn.execute("SELECT plate_number FROM cars WHERE shop_id=?", (shop_id,)).fetchall()
    known = {r["plate_number"] for r in rows}
    for p in order:
        if p in known:
            return p, True
    for p in order:
        near = [k for k in known if _one_confusable_apart(p, k)]
        if len(near) == 1:
            return near[0], True
    return order[0], False


@app.route("/api/anpr/<anpr_token>", methods=["GET", "POST"])
def api_anpr(anpr_token):
    """Сюда камера ОДНОЙ КОНКРЕТНОЙ точки присылает распознанный номер —
    токен в самом адресе однозначно определяет точку, так что табло разных
    точек никогда не пересекаются."""
    shop = db.get_shop_by_anpr_token(anpr_token)
    if not shop or not shop["is_active"]:
        return jsonify({"ok": False, "error": "invalid shop token"}), 403

    plate, cands = _extract_plate_from_request()
    if not plate:
        return jsonify({"ok": False, "error": "no plate found in request"}), 400

    if features.enabled("camera_v2", shop):
        plate, found = match_plate(shop["id"], plate, cands)
    else:
        plate, found = db.normalize_plate(str(plate))[:20], None
    now = time.time()
    with _display_lock:
        _display_states[shop["id"]] = {"plate": plate, "shown_at": now}
        seen = _camera_seen.get(shop["id"]) or {"source": "anpr"}
        _camera_seen[shop["id"]] = {"at": now, "source": seen.get("source") or "anpr", "camera": True}

    name = None
    if found:
        car, _ = db.get_car_history(shop["id"], plate)
        # программе камеры — только имя (для строки в её окне), без фамилии
        name = ((car or {}).get("owner_name") or "").split()[:1] or None
        name = name[0] if name else None
    return jsonify({"ok": True, "plate": plate, "found": found, "name": name})


@app.route("/api/anpr/<anpr_token>/ping", methods=["POST"])
def api_anpr_ping(anpr_token):
    """«Я работаю» от сканера в браузере, ноутбука-табло или программы для
    IP-камеры — раз в минуту. По этому владелец в «Моя точка» видит, жива ли
    камера (camera=false — программа работает, но камера не отвечает)."""
    shop = db.get_shop_by_anpr_token(anpr_token)
    if not shop or not shop["is_active"]:
        return jsonify({"ok": False, "error": "invalid shop token"}), 403
    data = request.get_json(silent=True) or {}
    source = data.get("source") if data.get("source") in CAMERA_SOURCES else "webcam"
    with _display_lock:
        _camera_seen[shop["id"]] = {"at": time.time(), "source": source,
                                    "camera": data.get("camera") is not False}
    return jsonify({"ok": True})


@app.route("/api/display_state/<anpr_token>")
def api_display_state(anpr_token):
    shop = db.get_shop_by_anpr_token(anpr_token)
    if not shop or not shop["is_active"]:
        return jsonify({"active": False})

    with _display_lock:
        state = _display_states.get(shop["id"], {"plate": None, "shown_at": 0})

    if not state["plate"] or (time.time() - state["shown_at"]) > DISPLAY_SHOW_SECONDS:
        return jsonify({"active": False})

    car, history = db.get_car_history(shop["id"], state["plate"])
    if not car:
        return jsonify({"active": True, "found": False, "plate": state["plate"]})

    health = db.car_health(history)
    rec = db.service_recommendation(history, health=health)
    T = i18n.get_texts(shop.get("language") or "ru")

    def pct(ratio):
        return max(0, min(150, round(ratio * 100)))

    # шкалы «Состояние машины»: масло + то, что эта точка уже меняла (и совет,
    # даже если его здесь не меняли) — без «нет данных» по остальному
    bars = []
    if health["oil"] is not None:
        bars.append({"name": T.get("fluid_0"), "pct": pct(health["oil"])})
    extra = sorted(((k, r) for k, (r, here) in health["items"].items() if here or k == rec),
                   key=lambda kr: -kr[1])[:4]
    bars += [{"name": T.get(k) or k, "pct": pct(r)} for k, r in extra]
    last = history[0] if history else {}
    return jsonify({
        "active": True, "found": True, "plate": state["plate"],
        # табло видят все в зале ожидания — только имя, без фамилии
        "owner_name": ((car["owner_name"] or "").split() or [""])[0],
        "car": " ".join(x for x in (car.get("car_brand"), car.get("car_model")) if x),
        "est_km": health["est_km"] or last.get("mileage"),
        "health": bars,
        # прошлая замена — без цен
        "last": db.last_service_summary(history),
        "rec_item": T.get(rec) if rec else None,
        "offer_pct": int(shop.get("offer_pct") or 0) if rec else 0,
    })


@app.route("/api/arrival")
@login_required
def api_arrival():
    """Карточка мастера в панели: последняя машина, которую узнал сканер или
    камера у въезда этой точки (за последние 10 минут), — кто это и что
    предложить. Панель спрашивает раз в несколько секунд с after=<прошлое at>."""
    try:
        after = float(request.args.get("after") or 0)
    except ValueError:
        after = 0.0
    with _display_lock:
        state = _display_states.get(g.shop_id)
    if not state or not state.get("plate") or state["shown_at"] <= after or time.time() - state["shown_at"] > 600:
        return jsonify({"ok": True, "arrival": None})
    car, history = db.get_car_history(g.shop_id, state["plate"])
    rec = db.service_recommendation(history) if car else None
    shop = db.get_shop(g.shop_id) or {}
    return jsonify({"ok": True, "arrival": {
        "at": state["shown_at"], "plate": state["plate"], "found": bool(car),
        "owner_name": car["owner_name"] if car else None,
        "rec_item": g.T.get(rec) if rec else None,
        "offer_pct": int(shop.get("offer_pct") or 0) if rec else 0,
    }})


DISPLAY_PAGE = """
<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, user-scalable=no">
<title>{{ T.app_title }}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Teko:wght@500;600;700&family=Exo+2:wght@400;500;600;700&family=IBM+Plex+Mono:wght@500;600&family=Inter:wght@200;300;400;500;600&display=swap" crossorigin="anonymous" media="print" onload="this.media='all'">
<style>
  * { box-sizing: border-box; margin:0; padding:0; }
  /* Светлая тема: голубой фон, тёмно-синий текст, белые плашки; украшения
     по углам меняются по сезону сами (зима ❄, весна ✿, лето ☀, осень 🍂) */
  body {
    background: #DCEBF7;
    color: #0C447C; font-family: 'Exo 2', -apple-system, sans-serif;
    height: 100vh; display:flex; align-items:center; justify-content:center;
    overflow: hidden; text-align:center;
  }
  .deco { position:fixed; font-size: 3.2vw; color:#85B7EB; line-height:1; pointer-events:none; }
  .deco.tl { top: 3vh; left: 2.5vw; } .deco.br { bottom: 3vh; right: 2.5vw; }
  .idle .shop { font-weight:700; font-size: 4vw; color:#0C447C; }
  .idle .clock { font-family:'IBM Plex Mono', monospace; font-weight:600; font-size: 10vw; margin-top: 2vh; font-variant-numeric: tabular-nums; color:#185FA5; }
  .idle .date { font-size: 2.2vw; color:#378ADD; margin-top:1vh; }
  .hc { width: 90vw; display:flex; flex-direction:column; align-items:center; gap: 2.6vh; animation: fadein .45s ease; }
  .hc .hello { font-weight:700; font-size: 4.6vw; line-height:1.1; color:#0C447C; }
  .hc .sub { font-size: 2.2vw; color:#185FA5; }
  .uzp { display:inline-flex; align-items:stretch; background:#fff; color:#111; border: .3vw solid #111;
    border-radius: .7vw; font-family:'IBM Plex Mono', monospace; font-weight:600; font-size: 3.6vw; letter-spacing: .3vw; line-height:1.25; }
  .uzp .rg { padding: .2vh 1.1vw; border-right: .3vw solid #111; }
  .uzp .rs { padding: .2vh 1.5vw; }
  .rec { background:#fff; border-radius: 1.2vw; padding: 1.6vh 2.4vw; font-size: 2.2vw; color:#0C447C; line-height:1.35; }
  .rec b { font-weight:700; }
  .rec .off { display:inline-block; margin-left: 1vw; background:#FAEEDA; color:#854F0B; border-radius: 2vw; padding: .3vh 1.2vw; font-weight:600; font-size: 1.9vw; }
  .cards { width:100%; display:grid; grid-template-columns: 1fr 1fr; gap: 2vw; text-align:left; }
  .card { background:#fff; border-radius: 1.4vw; padding: 2.6vh 2.2vw; }
  .card h3 { font-size: 1.6vw; font-weight:600; color:#378ADD; letter-spacing: .1vw; text-transform: uppercase; margin-bottom: 1.8vh; }
  .brow { margin-bottom: 1.8vh; }
  .brow:last-child { margin-bottom: 0; }
  .btop { display:flex; justify-content:space-between; font-size: 1.9vw; color:#0C447C; }
  .bar { height: 1.3vh; border-radius: .65vh; background:#E6F1FB; overflow:hidden; margin-top: .7vh; }
  .bar i { display:block; height:100%; border-radius: .65vh; }
  .last .when { font-size: 1.9vw; color:#185FA5; margin-bottom: 1.2vh; }
  .last .chip { display:inline-block; background:#E6F1FB; color:#0C447C; border-radius: .8vw; padding: .5vh 1vw; margin: .5vh .6vw .5vh 0; font-size: 1.8vw; }
  .welcome { animation: fadein .45s ease; display:flex; flex-direction:column; align-items:center; gap: 3vh; }
  .welcome .greet { font-weight:700; font-size: 5vw; color:#0C447C; }
  .welcome .notfound { background:#fff; border-radius: 1.2vw; padding: 1.6vh 2.4vw; font-size: 2.4vw; color:#185FA5; }
  .qwrap { width:92vw; display:grid; grid-template-columns: 1fr 1.25fr; gap: 3vw; align-items:center; text-align:left; }
  .qwrap .idle { text-align:center; }
  .qwrap .idle .clock { font-size: 8vw; }
  .qbox { background:#fff; border-radius: 1.6vw; padding: 2.4vh 2.2vw; }
  .qbox h2 { font-size: 2vw; color:#378ADD; text-transform:uppercase; letter-spacing:.15vw; margin-bottom: 1.4vh; }
  .qrow { display:flex; align-items:center; justify-content:space-between; gap: 1.5vw; padding: 1.3vh 0; border-top: .15vw solid #E6F1FB; }
  .qrow:first-of-type { border-top:0; }
  .qrow .uzp { font-size: 2.4vw; }
  .qst { font-size: 1.9vw; font-weight:700; border-radius: 3vw; padding: .6vh 1.4vw; white-space:nowrap; }
  .qst.wait { background:#E6F1FB; color:#185FA5; }
  .qst.work { background:#FAEEDA; color:#854F0B; }
  .qst.done { background:#E1F5EE; color:#0F6E56; animation: pulse 1.6s ease-in-out infinite; }
  @keyframes pulse { 50% { transform: scale(1.06); } }
  @keyframes fadein { from{opacity:0; transform:scale(.97);} to{opacity:1; transform:scale(1);} }
</style>
</head>
<body>
<div id="screen"></div>
<script>
const T = {{ t_json|safe }};
const SHOP_NAME = {{ shop_name|tojson }};
const ANPR_TOKEN = {{ anpr_token|tojson }};

function pad(n) { return n.toString().padStart(2, '0'); }
// номер приходит от камеры, имя/услуга — из базы: в HTML только экранированными
function esc(s) {
  return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
// перерисовываем экран, только когда данные поменялись — иначе анимация
// появления проигрывалась бы каждую секунду и экран «мигал»
let SCREEN_KEY = '';
function show(key, html) {
  if (key === SCREEN_KEY) return;
  SCREEN_KEY = key;
  document.getElementById('screen').innerHTML = html + decoHtml();
}
// украшения по углам — по сезону: зима ❄, весна ✿, лето ☀, осень 🍂
function decoHtml() {
  const m = new Date().getMonth();
  const d = m === 11 || m <= 1 ? ['❄ ❄', '❄'] : m <= 4 ? ['✿ ✿', '✿'] : m <= 7 ? ['☀', '☀'] : ['🍂', '🍂'];
  return `<div class="deco tl">${d[0]}</div><div class="deco br">${d[1]}</div>`;
}
// очередь машин (только номера и статус) — справа от часов, когда она есть
let QUEUE = [];
async function loadQueue() {
  try { QUEUE = (await (await fetch('/api/display_queue/' + ANPR_TOKEN, { cache: 'no-store' })).json()).items || []; }
  catch (e) { /* остаётся прошлая очередь */ }
}
function queueHtml() {
  const order = { done: 0, work: 1, wait: 2 };
  const rows = QUEUE.slice().sort((a, b) => order[a.status] - order[b.status] || (a.position || 0) - (b.position || 0)).slice(0, 7);
  return `<div class="qbox"><h2>${esc(T.q_tv_title)}</h2>` + rows.map(r => {
    const st = r.status === 'done' ? '✅ ' + T.q_tv_done : (r.status === 'work' ? T.q_tv_work
      : T.q_tv_wait + (r.eta_min ? ' · ~' + r.eta_min + ' ' + T.q_tv_min : ''));
    return `<div class="qrow">${plateHtml(r.plate)}<span class="qst ${esc(r.status)}">${esc(st)}</span></div>`;
  }).join('') + `</div>`;
}
function renderIdle() {
  const now = new Date();
  const days = T.days_of_week;
  const clock = `${pad(now.getHours())}:${pad(now.getMinutes())}`;
  const idle = `
    <div class="idle">
      <div class="shop">${SHOP_NAME ? esc(SHOP_NAME) : '🔧 ' + T.app_title}</div>
      <div class="clock">${clock}</div>
      <div class="date">${days[now.getDay()]}, ${pad(now.getDate())}.${pad(now.getMonth()+1)}.${now.getFullYear()}</div>
    </div>`;
  if (!QUEUE.length) { show('idle' + clock, idle); return; }
  show('idleq' + clock + JSON.stringify(QUEUE), `<div class="qwrap">${idle}${queueHtml()}</div>`);
}

function greetWord() {
  const h = new Date().getHours();
  return h < 12 ? T.display_morning : (h < 18 ? T.display_day : T.display_evening);
}
// номер как настоящая табличка: код региона отдельно (у узбекских номеров)
function plateHtml(p) {
  p = String(p || '');
  let rg = null, rest = p;
  let m = p.match(/^([0-9]{2})([A-Z])([0-9]{3})([A-Z]{2})$/);
  if (m) { rg = m[1]; rest = m[2] + ' ' + m[3] + ' ' + m[4]; }
  else if ((m = p.match(/^([0-9]{2})([0-9]{3})([A-Z]{3})$/))) { rg = m[1]; rest = m[2] + ' ' + m[3]; }
  return `<div class="uzp">${rg ? `<span class="rg">${esc(rg)}</span>` : ''}<span class="rs">${esc(rest)}</span></div>`;
}
function fmtKm(n) { return Math.round(Number(n) || 0).toLocaleString('ru-RU'); }
function fmtDate(s) { s = String(s || ''); return s.length >= 10 ? `${s.slice(8, 10)}.${s.slice(5, 7)}.${s.slice(0, 4)}` : s; }
function barHtml(b) {
  const p = Math.round(Number(b.pct) || 0);
  const color = p >= 100 ? '#E24B4A' : (p >= 80 ? '#BA7517' : '#1D9E75');
  const label = p >= 100 ? T.display_due : p + '%';
  return `<div class="brow"><div class="btop"><span>${esc(b.name)}</span><span style="color:${color}">${esc(label)}</span></div>
    <div class="bar"><i style="width:${Math.min(p, 100)}%; background:${color}"></i></div></div>`;
}
// прошлая замена — без цен: что меняли, марка, литры
function lastHtml(last) {
  if (!last || !last.items || !last.items.length) return '';
  const chips = last.items.map(it => {
    let t = esc(it.name);
    if (it.brand) t += ' · ' + esc(it.brand);
    if (String(it.key || '').startsWith('fluid') && it.qty) t += ' · ' + esc(it.qty) + ' ' + esc(T.display_l);
    return `<span class="chip">${t}</span>`;
  }).join('');
  const when = [fmtDate(last.date), last.mileage ? fmtKm(last.mileage) + ' ' + T.display_km : ''].filter(Boolean).join(' · ');
  return `<div class="card last"><h3>${esc(T.display_last_title)}</h3><div class="when">${esc(when)}</div>${chips}</div>`;
}

function renderActive(d) {
  if (!d.found) {
    show(JSON.stringify(d), `
      <div class="welcome">
        <div class="greet">${esc(T.display_welcome)} 👋</div>
        ${plateHtml(d.plate)}
        <div class="notfound">${esc(T.display_not_client_yet)}</div>
      </div>`);
    return;
  }
  // совет «пора менять …» и скидка точки — то, ради чего табло стоит у входа
  const rec = d.rec_item
    ? `<div class="rec">💡 ${esc(T.display_rec_due)} <b>${esc(d.rec_item)}</b>${d.offer_pct ? `<span class="off">${esc(T.display_rec_discount.replace('{pct}', d.offer_pct))}</span>` : ''}</div>`
    : '';
  const bars = (d.health || []).map(barHtml).join('');
  const health = bars ? `<div class="card"><h3>${esc(T.display_health_title)}</h3>${bars}</div>` : '';
  const last = lastHtml(d.last);
  const cards = health || last
    ? `<div class="cards" style="${health && last ? '' : 'grid-template-columns:1fr; max-width:60vw;'}">${health}${last}</div>`
    : `<div class="rec">${esc(T.display_no_history)}</div>`;
  const sub = [d.car, d.est_km ? T.display_now_km.replace('{km}', fmtKm(d.est_km)) : ''].filter(Boolean).join(' · ');
  show(JSON.stringify(d), `
    <div class="hc">
      <div class="hello">${esc(greetWord())}, ${esc(d.owner_name || '')}</div>
      ${sub ? `<div class="sub">${esc(sub)}</div>` : ''}
      ${plateHtml(d.plate)}
      ${rec}
      ${cards}
    </div>`);
}

async function tick() {
  try {
    const res = await fetch('/api/display_state/' + ANPR_TOKEN);
    const d = await res.json();
    if (d.active) renderActive(d); else renderIdle();
  } catch (e) { renderIdle(); }
}

loadQueue();
setInterval(loadQueue, 5000);
tick();
setInterval(tick, 1000);  // раз в секунду: приветствие появляется почти сразу после распознавания
</script>
</body>
</html>
"""


@app.route("/display/<anpr_token>")
def display_page(anpr_token):
    import json as _json
    shop = db.get_shop_by_anpr_token(anpr_token)
    if not shop or not shop["is_active"]:
        return "Табло не найдено — проверьте ссылку.", 404
    T = i18n.get_texts(shop.get("language") or "ru")
    return render_template_string(
        DISPLAY_PAGE, shop_name=shop.get("shop_name") or "", anpr_token=anpr_token,
        T=T, t_json=_json.dumps(T, ensure_ascii=False),
    )


# ============ СКАНЕР НОМЕРОВ С ОБЫЧНОЙ КАМЕРЫ (замена дорогой ANPR-камере) ============
# Телефон или веб-камера у въезда открывает /scanner/<токен табло>: номер
# распознаётся прямо в браузере той же моделью, что и сканер в панели, и
# уходит на /api/anpr/<токен> — дальше всё как с настоящей ANPR-камерой.
# Модель читает уже вырезанный номер, поэтому владелец один раз обводит
# «зону номера» — место, где оказывается номер машины на месте остановки.
# Кадры никуда не отправляются, на сервер уходит только текст номера.

SCANNER_PAGE = """
<!DOCTYPE html>
<html lang="{{ lang }}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, user-scalable=no">
<meta name="robots" content="noindex">
<title>{{ T.scn_title }}</title>
<style>
  * { box-sizing:border-box; margin:0; padding:0; }
  html, body { height:100%; background:#000; color:#F5F5F2; font-family:-apple-system, 'Segoe UI', Roboto, sans-serif; overflow:hidden; }
  #wrap { position:fixed; inset:0; touch-action:none; }
  video { position:absolute; inset:0; width:100%; height:100%; object-fit:contain; background:#000; }
  #zone { position:absolute; border:3px solid #3FBE7E; border-radius:6px; box-shadow:0 0 0 9999px rgba(0,0,0,.35); pointer-events:none; }
  #zone.hit { border-color:#FFD23F; }
  #zone.edit { border-style:dashed; border-color:#00A8E8; }
  #zone.lock { border-width:4px; border-color:#3FBE7E; background:rgba(63,190,126,.14); }
  #live.lock { color:#3FBE7E; font-weight:600; }
  #nextBtn { background:#3FBE7E; border-color:#3FBE7E; color:#001018; font-weight:600; }
  #hint { position:absolute; top:12px; left:12px; right:12px; padding:10px 14px; border-radius:10px; background:rgba(0,168,232,.92); color:#001018; font-size:14px; line-height:1.4; display:none; }
  #bar { position:absolute; left:0; right:0; bottom:0; padding:12px 16px calc(12px + env(safe-area-inset-bottom)); background:rgba(10,10,11,.85); display:flex; flex-wrap:wrap; gap:10px; align-items:center; }
  #info { flex:1 1 220px; min-width:0; }
  #status { font-size:15px; line-height:1.4; }
  #status b { font-family:ui-monospace, Menlo, Consolas, monospace; font-size:18px; letter-spacing:2px; }
  #status.err { color:#FF8A80; }
  #live { font-size:13px; line-height:1.4; margin-top:2px; min-height:18px; }
  #live.good { color:#3FBE7E; }
  #live.weak { color:#FFB74D; }
  #live.none { color:#9AA3B2; }
  button, select { height:40px; padding:0 14px; border-radius:10px; border:1px solid #444; background:#1E1E22; color:#F5F5F2; font-size:14px; font-family:inherit; max-width:100%; }
  button.on { background:#00A8E8; border-color:#00A8E8; color:#001018; }
  #c { display:none; }
  #peekBox { flex:none; text-align:center; font-size:11px; color:#9AA3B2; }
  #peek { display:block; width:128px; height:64px; border:1px solid #444; border-radius:4px; background:#000; margin-top:2px; }
{% if kiosk %}
  /* Ноутбук-табло: на весь экран — табло (его же страница во фрейме), камера
     работает в маленьком окошке в углу. Нажали на окошко — открываются
     настройки сканера (выбор камеры, «что видит модель»), «Табло» — обратно. */
  #tv { position:fixed; inset:0; width:100%; height:100%; border:0; background:#DCEBF7; }
  #shield { position:fixed; inset:0; z-index:1; }
  body.kiosk:not(.big) #wrap { inset:auto; right:1.2vw; bottom:1.6vh; width:17vw; min-width:170px; height:auto; aspect-ratio:16/9;
    border-radius:10px; overflow:hidden; z-index:5; box-shadow:0 4px 18px rgba(0,0,0,.3); cursor:pointer; background:#000; touch-action:auto; }
  body.kiosk:not(.big) #bar, body.kiosk:not(.big) #zone, body.kiosk:not(.big) #hint { display:none; }
  body.kiosk.big #wrap { z-index:10; }
  #mini { position:absolute; left:0; right:0; bottom:0; padding:3px 7px; font-size:11px; line-height:1.35; background:rgba(0,0,0,.62);
    white-space:nowrap; overflow:hidden; text-overflow:ellipsis; pointer-events:none; }
  #mini b { font-family:ui-monospace, Menlo, Consolas, monospace; letter-spacing:1px; }
  body.big #mini { display:none; }
  /* «Скрыть камеру»: вместо окошка — зелёная точка (видео продолжает работать) */
  body.kiosk.hidecam:not(.big) #wrap { width:16px; min-width:0; aspect-ratio:1; border-radius:50%; background:#3FBE7E; opacity:.7; }
  body.kiosk.hidecam:not(.big) #wrap > * { opacity:0; }
  #fsTip { position:fixed; left:50%; top:50%; transform:translate(-50%,-50%); z-index:20; height:auto; padding:22px 34px;
    font-size:22px; font-weight:700; border-radius:16px; background:#185FA5; border:0; color:#fff; box-shadow:0 10px 40px rgba(0,0,0,.3); cursor:pointer; }
{% endif %}
</style>
</head>
<body{% if kiosk %} class="kiosk"{% endif %}>
{% if kiosk %}<iframe id="tv" src="/display/{{ anpr_token }}" title="tablo"></iframe><div id="shield"></div>
<button type="button" id="fsTip">⛶ {{ T.scn_fs_tip }}</button>{% endif %}
<div id="wrap">
  <video id="v" playsinline muted autoplay></video>
  {% if kiosk %}<div id="mini"></div>{% endif %}
  <div id="zone"></div>
  <div id="hint">{{ T.scn_zone_hint }}</div>
  <div id="bar">
    <div id="peekBox">{{ T.scn_peek }}<canvas id="peek" width="128" height="64"></canvas></div>
    <div id="info"><div id="status">{{ T.scn_loading }}</div><div id="live"></div></div>
    <select id="cam" hidden aria-label="{{ T.scn_camera }}"></select>
    <button type="button" id="nextBtn" hidden>{{ T.scn_next_btn }}</button>
    <button type="button" id="zoneBtn">{{ T.scn_zone_btn }}</button>
    {% if kiosk %}<button type="button" id="hideBtn"></button>
    <button type="button" id="tvBtn" class="on">📺 {{ T.scn_back_tv }}</button>{% endif %}
    <button type="button" id="fsBtn" aria-label="fullscreen">⛶</button>
  </div>
</div>
<canvas id="c" width="128" height="64"></canvas>
<canvas id="dc" width="256" height="256" style="display:none"></canvas>
<script>
const T = {{ t_json|safe }};
const TOKEN = {{ anpr_token|tojson }};
const KIOSK = {{ 'true' if kiosk else 'false' }};
const ZONE_KEY = 'oilbook_scn_zone_' + TOKEN.slice(0, 8);
const CAM_KEY = 'oilbook_scn_cam_' + TOKEN.slice(0, 8);
// «Один раз прочитал — и всё»: после отправки номер фиксируется, сканер
// не перечитывает ту же машину и не перескакивает на ошибочные прочтения.
// Ждёт, пока номер уйдёт из кадра (машина уехала/встала на подъёмник).
const LOCK_ON = {{ 'true' if lock_on else 'false' }};
// распознавание — как у сканера в панели (psDecode): модель читает вырезанный
// номер 128×64, ответ — 10 позиций × 37 символов
/*__PLATE_DECODE_JS__*/
const MIN_CONF = 0.6;      // кадр учитываем при такой уверенности
const INSTANT_CONF = 0.95; // при такой уверенности хватает одного кадра
const PAIR_CONF = 0.9;     // два независимых прочтения одного номера с такой уверенностью — сразу на табло
const HIT_WINDOW_MS = 2000; // прочтения должны идти подряд, без долгих пауз
const RESEND_MS = 90000;   // тот же номер повторно на табло не шлём полторы минуты
const FRAME_MS = 60;        // запасная пауза между кадрами (если браузер не сообщает о новых кадрах)
const LEAVE_MS = 15000;    // принятого номера нет в кадре 15 с — машина уехала, ждём следующую
const NEXT_GAP_MS = 2500;  // другая машина сразу за первой: старый номер не виден столько…
const NEXT_FRAMES = 6;     // …а новый прочитан столько раз подряд…
const NEXT_CONF = 0.85;    // …с такой уверенностью — принимаем новую, не дожидаясь 15 с
const LOCK_IDLE_MS = 120;  // пока номер принят — кадры реже: телефон не греется, батарея целее

const S = { session: null, stream: null, zone: null, editing: false, hits: {}, lastHitAt: 0,
            lastSent: {}, tickN: 0, wake: null, lockIdx: 0, lockMiss: 0 };

function esc(s) {
  return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function status(html, err) {
  const el = document.getElementById('status');
  el.classList.toggle('err', !!err);
  el.innerHTML = html;
  const mini = document.getElementById('mini');
  if (mini) { mini.innerHTML = html; mini.style.color = err ? '#FF8A80' : ''; }
}
function pretty(p) { return platePretty(p); }

// ---- зона номера: хранится в долях кадра камеры, на этом устройстве ----
function loadZone() {
  try {
    const z = JSON.parse(localStorage.getItem(ZONE_KEY) || 'null');
    if (z && z.w > 0.02 && z.h > 0.01) return z;
  } catch (e) {}
  return { x: 0.3, y: 0.55, w: 0.4, h: 0.13 };
}
function saveZone(z) { try { localStorage.setItem(ZONE_KEY, JSON.stringify(z)); } catch (e) {} }
// видео вписано в экран с полями (object-fit: contain) — где именно кадр
function videoBox() {
  const v = document.getElementById('v');
  const vw = v.videoWidth || 16, vh = v.videoHeight || 9;
  const ew = v.clientWidth, eh = v.clientHeight;
  const sc = Math.min(ew / vw, eh / vh);
  return { x: (ew - vw * sc) / 2, y: (eh - vh * sc) / 2, w: vw * sc, h: vh * sc };
}
function drawZone() {
  const b = videoBox(), z = S.zone, el = document.getElementById('zone');
  el.style.left = (b.x + z.x * b.w) + 'px';
  el.style.top = (b.y + z.y * b.h) + 'px';
  el.style.width = (z.w * b.w) + 'px';
  el.style.height = (z.h * b.h) + 'px';
}
function setupZoneEditing() {
  const wrap = document.getElementById('wrap');
  let start = null;
  const pt = e => {
    const b = videoBox(), r = wrap.getBoundingClientRect();
    const cl = n => Math.min(1, Math.max(0, n));
    return { x: cl((e.clientX - r.left - b.x) / b.w), y: cl((e.clientY - r.top - b.y) / b.h) };
  };
  wrap.addEventListener('pointerdown', e => {
    if (!S.editing || e.target.closest('#bar')) return;
    start = pt(e);
    e.preventDefault();
  });
  wrap.addEventListener('pointermove', e => {
    if (!start) return;
    const p = pt(e);
    S.zone = { x: Math.min(start.x, p.x), y: Math.min(start.y, p.y), w: Math.abs(p.x - start.x), h: Math.abs(p.y - start.y) };
    drawZone();
  });
  const end = () => {
    if (!start) return;
    start = null;
    if (S.zone.w > 0.02 && S.zone.h > 0.01) saveZone(S.zone);
    else { S.zone = loadZone(); drawZone(); }
  };
  wrap.addEventListener('pointerup', end);
  wrap.addEventListener('pointercancel', end);
  document.getElementById('zoneBtn').onclick = () => {
    S.editing = !S.editing;
    const btn = document.getElementById('zoneBtn');
    btn.classList.toggle('on', S.editing);
    btn.textContent = S.editing ? T.scn_zone_done : T.scn_zone_btn;
    document.getElementById('zone').classList.toggle('edit', S.editing);
    document.getElementById('hint').style.display = S.editing ? 'block' : 'none';
  };
}

// ---- камера ----
async function startCamera(deviceId) {
  if (S.stream) S.stream.getTracks().forEach(t => t.stop());
  S.stream = null;
  // для неподвижной камеры важно разрешение: номер в зоне должен быть крупным
  const size = { width: { ideal: 1920 }, height: { ideal: 1080 } };
  const video = deviceId ? Object.assign({ deviceId: { exact: deviceId } }, size)
                         : Object.assign({ facingMode: { ideal: 'environment' } }, size);
  S.stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: video });
  const v = document.getElementById('v');
  v.srcObject = S.stream;
  try { await v.play(); } catch (e) {}
  if (!v.videoWidth) await new Promise(r => v.addEventListener('loadedmetadata', r, { once: true }));
  drawZone();
}
async function fillCameras() {
  try {
    const list = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'videoinput');
    if (list.length < 2) return;
    const sel = document.getElementById('cam');
    sel.innerHTML = list.map((d, i) => `<option value="${esc(d.deviceId)}">${esc(d.label || (T.scn_camera + ' ' + (i + 1)))}</option>`).join('');
    const track = S.stream && S.stream.getVideoTracks()[0];
    let cur = track && track.getSettings ? track.getSettings().deviceId : null;
    // ноутбук: камера, подключённая по USB, обычно и есть та, что смотрит на
    // въезд, — берём её сама, если владелец ещё не выбирал камеру вручную
    let saved = null;
    try { saved = localStorage.getItem(CAM_KEY); } catch (e) {}
    if (KIOSK && !saved) {
      const ext = list.find(d => /usb|logi|external/i.test(d.label))
        || list.filter(d => d.label && !/integrated|built-?in|facetime|front|ir camera|встроен/i.test(d.label)).pop();
      if (ext && ext.deviceId !== cur) {
        try { await startCamera(ext.deviceId); cur = ext.deviceId; } catch (e) {}
      }
    }
    if (cur) sel.value = cur;
    sel.hidden = false;
    sel.onchange = async () => {
      try {
        await startCamera(sel.value);
        try { localStorage.setItem(CAM_KEY, sel.value); } catch (e) {}
      } catch (e) { status(esc(T.scn_no_camera), true); }
    };
  } catch (e) {}
}
// экран телефона у въезда не должен гаснуть
async function keepAwake() {
  try { if ('wakeLock' in navigator) S.wake = await navigator.wakeLock.request('screen'); } catch (e) {}
}

// ---- распознавание ----
function loadScript(src) {
  return new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = src; s.onload = resolve; s.onerror = () => reject(new Error('load ' + src));
    document.head.appendChild(s);
  });
}
async function loadModel() {
  if (!window.ort) await loadScript('/ocr/v1/ort.wasm.min.js');
  ort.env.wasm.wasmPaths = '/ocr/v1/';
  ort.env.wasm.numThreads = 1;
  const sess = await ort.InferenceSession.create('/ocr/v1/plate_ocr_uz.onnx', { executionProviders: ['wasm'] });
  try { await sess.run({ [sess.inputNames[0]]: new ort.Tensor('uint8', new Uint8Array(64 * 128 * 3), [1, 64, 128, 3]) }); } catch (e) {}
  return sess;
}
// Окна поиска номера вокруг зоны. Геометрия — как у рамки сканера в панели
// (там номер читается за доли секунды): ширина рамки = ширина номера,
// высота = ширина / 3.2, то есть с запасом сверху и снизу. Зона задаёт только
// где номер и какой он ширины. Машина не всегда встаёт точно — поэтому, кроме
// основной рамки, по очереди пробуем рамки крупнее/мельче и со сдвигом.
const WIN_SCALES = [1, 1.3, 0.8];
const WIN_SHIFTS = [0, -0.25, 0.25];
const WIN_INSETS = [[0, 0], [0.06, 0.14]];
const LOCK_MISSES = 15;  // столько кадров подряд без номера — отпускаем «удачную» рамку
function searchWindows() {
  const v = document.getElementById('v');
  const vw = v.videoWidth, vh = v.videoHeight;
  if (!vw || !vh) return [];
  const z = S.zone;
  const zw = z.w * vw, cx = (z.x + z.w / 2) * vw, cy = (z.y + z.h / 2) * vh;
  const list = [];
  for (const s of WIN_SCALES) for (const dx of WIN_SHIFTS) for (const ins of WIN_INSETS) {
    let w = zw * s, h = w / 3.2;
    let x = cx - w / 2 + dx * zw, y = cy - h / 2;
    x += w * ins[0]; w *= 1 - 2 * ins[0];
    y += h * ins[1]; h *= 1 - 2 * ins[1];
    // окно, вылезающее за кадр, прижимаем к краю (размер не меняем)
    x = Math.min(Math.max(0, x), Math.max(0, vw - w));
    y = Math.min(Math.max(0, y), Math.max(0, vh - h));
    list.push({ x: x, y: y, w: Math.min(w, vw), h: Math.min(h, vh) });
  }
  return list;  // [0] — основная рамка по центру зоны
}
function cropTensor(win) {
  if (!win) return null;
  return plateCropTensor(document.getElementById('v'), document.getElementById('c'), win.x, win.y, win.w, win.h);
}
function decode(probs) { return plateDecode(probs); }
async function readWindow(win) {
  const t = cropTensor(win);
  if (!t) return null;
  const out = await S.session.run({ [S.session.inputNames[0]]: t });
  const probs = out[S.session.outputNames[0]].data;
  const r = decode(probs);
  if (r) r.probs = probs;
  return r;
}
// «Искатель» номера — общий движок со сканером в «Замене» (PLATE_ENGINE_JS).
// Отличие табло: телефон/ноутбук стоит далеко и номер в кадре маленький,
// поэтому здесь работает «лупа»: та же модель смотрит не
// на весь кадр сразу (там номер сжимается в пятно), а на увеличенный участок —
// вокруг найденной машины, на зелёную зону и, раз в три прохода, на весь кадр.
const DET = 256, DET_MODEL = 'plate_det_s256.onnx', DET_MAX_UP = 2.5;
const DET_OPT = { min: 0.35, minW: 22, minH: 6, aspect: [1.6, 7.5] };
const BOX_FRESH_MS = 900;  // столько после находки читаем место номера
function startDetector() {
  try {
    S.detWorker = plateDetWorker(DET_MODEL, DET, m => {
      if (m.type === 'ready') { S.det = true; detPump(); }
      else if (m.type === 'fail') { S.det = false; }
      else if (m.type === 'boxes') {
        S.detBusy = false;
        if (S.detMap && m.id === S.detMap.id) onBoxes(m.boxes, S.detMap);
        setTimeout(detPump, S.locked ? 250 : 0);  // номер принят — искатель работает вполсилы
      }
    }, () => { S.det = false; });
  } catch (e) { S.det = false; }
}
function boxFresh() { return S.det && S.box && Date.now() - (S.boxAt || 0) < BOX_FRESH_MS; }
// где искать на этом проходе (участок в пикселях видео; null — весь кадр).
// Зона и место вокруг неё делятся на квадраты-«плитки» ~260 px (для кадра
// 1920): в такой плитке даже далёкий номер шириной 40–60 px для модели
// крупный. Плитки проверяются по очереди, раз в 4 прохода — весь кадр
// (номер крупный или машина встала не там). Нашли номер — следим за ним.
function zoneTiles(vw, vh) {
  const T = Math.max(160, Math.round(260 * Math.max(vw, vh) / 1920));
  const z = S.zone;
  const x0 = Math.max(0, (z.x - z.w * 0.15) * vw), x1 = Math.min(vw, (z.x + z.w * 1.15) * vw);
  const y0 = Math.max(0, (z.y - z.h * 0.5) * vh), y1 = Math.min(vh, (z.y + z.h * 1.5) * vh);
  const step = T * 0.7, out = [];
  const nx = Math.max(1, Math.ceil((x1 - x0 - T) / step) + 1), ny = Math.max(1, Math.ceil((y1 - y0 - T) / step) + 1);
  for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
    const cx = nx === 1 ? (x0 + x1) / 2 : x0 + T / 2 + (x1 - x0 - T) * i / (nx - 1);
    const cy = ny === 1 ? (y0 + y1) / 2 : y0 + T / 2 + (y1 - y0 - T) * j / (ny - 1);
    out.push(plateSquareAround(cx, cy, T, vw, vh));
  }
  return out;
}
function detRegion(vw, vh) {
  S.detN = (S.detN || 0) + 1;
  if (boxFresh() && S.detN % 4 !== 0) {  // машина найдена — следим за ней крупным планом
    const b = S.box;
    return plateSquareAround((b.x1 + b.x2) / 2, (b.y1 + b.y2) / 2, Math.max((b.x2 - b.x1) * 3.4, 160), vw, vh);
  }
  const idle = !S.boxAt || Date.now() - S.boxAt > 3000;  // давно ничего не видно — чаще смотрим весь кадр
  if (S.detN % (idle ? 2 : 4) === 0) {  // по очереди: весь кадр и крупные плитки всего кадра
    S.globN = (S.globN || 0) + 1;
    if (S.globN % 2) return null;
    const G = Math.max(320, Math.round(520 * Math.max(vw, vh) / 1920)), list = [];
    for (let y = 0; y < vh; y += G * 0.7) for (let x = 0; x < vw; x += G * 0.7) list.push(plateSquareAround(x + G / 2, y + G / 2, G, vw, vh));
    return list[(S.globN >> 1) % list.length];
  }
  const tiles = zoneTiles(vw, vh);
  S.tileN = ((S.tileN || 0) + 1) % tiles.length;
  return tiles[S.tileN];
}
function detPump() {
  if (!S.det || S.detBusy || !S.detWorker) return;
  const v = document.getElementById('v');
  const vw = v.videoWidth, vh = v.videoHeight;
  if (!vw || !vh || S.editing) { setTimeout(detPump, 150); return; }
  const fr = plateDetFrame(v, document.getElementById('dc'), DET, detRegion(vw, vh), DET_MAX_UP);
  if (!fr) { setTimeout(detPump, 100); return; }
  S.detSeq = (S.detSeq || 0) + 1;
  S.detMap = Object.assign({ id: S.detSeq }, fr.map);
  S.detBusy = true;
  S.detWorker.postMessage({ type: 'frame', id: S.detSeq, buf: fr.buf }, [fr.buf]);
}
// самый уверенный и крупный номер; номер возле зелёной зоны — в приоритете
function onBoxes(boxes, map) {
  const z = S.zone;
  let best = null, bestRank = 0;
  for (const b of plateDetBoxes(boxes, map, DET_OPT)) {
    const area = (b.x2 - b.x1) * (b.y2 - b.y1) / (map.vw * map.vh);
    const cx = (b.x1 + b.x2) / 2 / map.vw, cy = (b.y1 + b.y2) / 2 / map.vh;
    const nearZone = cx >= z.x && cx <= z.x + z.w && cy >= z.y - z.h && cy <= z.y + 2 * z.h;
    const rank = b.score + Math.min(area * 4, 0.15) + (nearZone ? 0.1 : 0);
    if (rank > bestRank) { bestRank = rank; best = b; }
  }
  if (best) { S.box = best; S.boxAt = Date.now(); }
}
// найденный номер с запасом вокруг → окно для модели чтения
function boxWindow(b, pad) {
  const v = document.getElementById('v');
  const w = b.x2 - b.x1, h = b.y2 - b.y1;
  const x = Math.max(0, b.x1 - w * pad[0]), y = Math.max(0, b.y1 - h * pad[1]);
  return { x: x, y: y, w: Math.min(v.videoWidth, b.x2 + w * pad[0]) - x, h: Math.min(v.videoHeight, b.y2 + h * pad[1]) - y };
}
// прочтение лучше: сначала то, что подходит под формат номера, потом уверенность
function better(a, b) {
  if (!b) return true;
  if (!!a.fmt !== !!b.fmt) return !!a.fmt;
  return a.conf > b.conf;
}
// за кадр — два прочтения, как у сканера в «Замене». «Искатель» нашёл
// номер — читаем его место с двумя разными запасами вокруг. Не нашёл —
// читаем зелёную зону («удачную» рамку и следующую по очереди): так номер
// прочитается, даже если искатель его пропустил.
const BOX_PADS = [[0.03, 0.1], [0.08, 0.2], [0.05, 0.15]];
async function recognize() {
  const wins = searchWindows();
  if (!wins.length) return null;
  S.tickN++;
  const list = [];
  if (boxFresh()) {
    list.push({ win: boxWindow(S.box, BOX_PADS[S.tickN % 3]), idx: -1 });
    list.push({ win: boxWindow(S.box, BOX_PADS[(S.tickN + 1) % 3]), idx: -1 });
  } else {
    const lock = S.lockIdx < wins.length ? S.lockIdx : 0;
    let rot = S.tickN % wins.length;
    if (rot === lock) rot = (rot + 1) % wins.length;
    list.push({ win: wins[lock], idx: lock }, { win: wins[rot], idx: rot });
  }
  let best = null, bestWin = null, bestIdx = -1;
  const reads = [];
  for (const it of list) {
    if (!(it.win.w > 4 && it.win.h > 2)) continue;
    const r = await readWindow(it.win);
    if (!r) continue;
    reads.push(r);
    if (better(r, best)) { best = r; bestWin = it.win; bestIdx = it.idx; }
  }
  if (bestIdx >= 0) {
    if (best.fmt && best.conf >= MIN_CONF) { S.lockIdx = bestIdx; S.lockMiss = 0; }
    else if (++S.lockMiss > LOCK_MISSES) { S.lockIdx = 0; S.lockMiss = 0; }
  }
  if (bestWin) peek(bestWin);
  if (best) best.reads = reads;
  return best;
}
// маленькое окошко «что видит модель» — сразу видно, попал ли номер в рамку
function peek(win) {
  if (S.locked) return;  // оставляем картинку того номера, что принят
  const v = document.getElementById('v');
  const ctx = document.getElementById('peek').getContext('2d');
  try { ctx.drawImage(v, win.x, win.y, win.w, win.h, 0, 0, 128, 64); } catch (e) {}
}
async function send(plate, candidates) {
  const now = Date.now();
  if (S.lastSent[plate] && now - S.lastSent[plate] < RESEND_MS) return;
  S.lastSent[plate] = now;
  try {
    const r = await fetch('/api/anpr/' + encodeURIComponent(TOKEN), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ plate: plate, candidates: candidates || [plate] })
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = new Date();
    status(`${esc(T.scn_sent)} <b>${esc(pretty(plate))}</b> · ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`);
  } catch (e) {
    delete S.lastSent[plate];
    status(esc(T.scn_send_fail), true);
    if (S.locked && S.locked.plate === plate) unlock();
  }
}
// живая подсказка при настройке: что модель читает в рамке прямо сейчас и
// насколько уверенно — сразу видно, мешает рамка, расстояние или свет
const NOTHING_CONF = 0.2;
function showLive(r) {
  const el = document.getElementById('live');
  if (!r || r.conf < NOTHING_CONF) { el.className = 'none'; el.textContent = T.scn_nothing; return; }
  el.className = r.conf >= MIN_CONF ? 'good' : 'weak';
  el.textContent = T.scn_seeing + ' ' + pretty(r.plate) + ' · ' + Math.round(r.conf * 100) + '%';
}
// Итог по нескольким кадрам, как у профессиональных систем (и у программы
// для IP-камеры): вероятности букв по кадрам складываются с весом
// уверенности, номер — по сумме. Одна смазанная буква в одном кадре итог не
// портит. Кадры должны идти подряд (пауза > HIT_WINDOW_MS — новая машина).
const FUSE_MIN_READ = 0.3;  // совсем мусорное прочтение в сумму не берём
const FUSE_FRAMES = 4;      // минимум прочтений в сумме (2 кадра × 2 рамки)
const FUSE_CONF = 0.7;      // уверенность итога для отправки (сервер ещё сверит
                            // итог и запасные прочтения с базой точки)
function fuseAdd(r, now) {
  if (!S.fz || now - S.fz.at > HIT_WINDOW_MS || S.fz.sum.length !== r.probs.length) {
    S.fz = { sum: new Float64Array(r.probs.length), n: 0, at: now, seen: {} };
  }
  const w = r.conf * (r.fmt ? 1 : 0.5);
  for (let i = 0; i < r.probs.length; i++) S.fz.sum[i] += w * r.probs[i];
  S.fz.n++; S.fz.at = now;
  if (r.fmt) S.fz.seen[r.plate] = (S.fz.seen[r.plate] || 0) + w;
  let tot = 0;
  for (let i = 0; i < S.fz.sum.length; i++) tot += S.fz.sum[i];
  const avg = new Float32Array(S.fz.sum.length);
  const k = tot > 0 ? 10 / tot : 0;  // 10 позиций — в каждой сумма вероятностей 1
  for (let i = 0; i < avg.length; i++) avg[i] = S.fz.sum[i] * k;
  return plateDecode(avg);
}
// запасные прочтения для сервера (он сверит их с базой точки)
function fuseCandidates(main) {
  const seen = (S.fz && S.fz.seen) || {};
  return [main].concat(Object.keys(seen).filter(p => p !== main).sort((a, b) => seen[b] - seen[a])).slice(0, 4);
}
// ---- фиксация принятого номера ----
// тот же номер, прочитанный с 1–2 спорными символами (0↔O, 8↔B), — та же машина
function samePlate(a, b) {
  if (!a || !b) return false;
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1) return false;
  const n = Math.max(a.length, b.length);
  let d = Math.abs(a.length - b.length);
  for (let i = 0; i < Math.min(a.length, b.length); i++) if (a[i] !== b[i]) d++;
  return d <= 2 && n >= 6;
}
function lockOn(plate, now) {
  S.locked = { plate: plate, at: now, sameAt: now };
  S.fz = null; S.inst = null;
  const zone = document.getElementById('zone');
  zone.classList.remove('hit'); zone.classList.add('lock');
  const el = document.getElementById('live');
  el.className = 'lock'; el.textContent = T.scn_locked;
  document.getElementById('nextBtn').hidden = false;
}
function unlock() {
  S.locked = null; S.fz = null; S.inst = null;
  document.getElementById('zone').classList.remove('lock');
  document.getElementById('live').textContent = '';
  document.getElementById('nextBtn').hidden = true;
}
// пока номер принят: на экране ничего не прыгает, сканер только следит,
// здесь ли ещё ЭТА машина (её номер, даже с 1–2 спорными символами).
// Её номера нет LEAVE_MS (15 с) — снова ждём машину. Если сразу за ней
// встала другая (старый номер не читается NEXT_GAP_MS, а новый уверенно
// читается несколько кадров подряд) — принимаем новую, не дожидаясь 15 с.
// Прочтения старой машины для новой не считаются.
function lockedTick(r, now) {
  const L = S.locked;
  for (const x of (r && r.reads) || []) {
    if (x.fmt && samePlate(x.plate, L.plate) && x.conf >= FUSE_MIN_READ) { L.sameAt = now; continue; }
    if (!x.fmt || x.conf < NEXT_CONF) continue;
    // другой номер: считаем, сколько раз подряд он читается уверенно
    if (L.cand && samePlate(L.cand.plate, x.plate)) {
      L.cand.n++;
      if (x.conf > L.cand.conf) { L.cand.plate = x.plate; L.cand.conf = x.conf; }
      L.cand.seen[x.plate] = (L.cand.seen[x.plate] || 0) + 1;
    } else {
      L.cand = { plate: x.plate, conf: x.conf, n: 1, seen: { [x.plate]: 1 } };
    }
  }
  if (now - L.sameAt > LEAVE_MS) { unlock(); return; }
  const c = L.cand;
  if (c && c.n >= NEXT_FRAMES && now - L.sameAt > NEXT_GAP_MS) {
    // самое частое прочтение новой машины — главное, остальные — запасные для сервера
    const order = Object.keys(c.seen).sort((a, b) => c.seen[b] - c.seen[a]);
    const p = order[0];
    lockOn(p, now);
    send(p, order.slice(0, 4));
  }
}
// «мгновенный» номер — только если подтвердился дважды (два прочтения одного
// кадра или два кадра подряд), чтобы одна случайная ошибка не ушла на табло
function instantPlate(r, now) {
  const reads = ((r && r.reads) || []).filter(x => x.fmt);
  if (!LOCK_ON) {
    const s = reads.find(x => x.conf >= INSTANT_CONF);
    return s ? s.plate : null;
  }
  const good = reads.filter(x => x.conf >= PAIR_CONF).sort((a, b) => b.conf - a.conf);
  if (!good.length) return null;
  const p = good[0].plate;
  // обе рамки этого кадра прочитали одно и то же — отправляем сразу
  if (good.filter(x => x.plate === p).length >= 2) return p;
  // или тот же номер уверенно был в предыдущем кадре
  if (S.inst && S.inst.plate === p && now - S.inst.at < 1500) return p;
  S.inst = { plate: p, at: now };
  return null;
}
async function tick() {
  if (S.editing) document.getElementById('live').textContent = '';
  if (!S.editing && S.session) {
    let r = null;
    try { r = await recognize(); } catch (e) { r = null; }
    const zone = document.getElementById('zone');
    const now = Date.now();
    if (S.locked) { lockedTick(r, now); nextTick(); return; }
    let fused = null;
    for (const x of (r && r.reads) || []) if (x.probs && x.conf >= FUSE_MIN_READ) fused = fuseAdd(x, now);
    showLive(fused && S.fz.n >= 2 ? fused : r);
    if (r && r.fmt && r.conf >= MIN_CONF) {
      S.lastHitAt = now;
      zone.classList.add('hit');
    } else {
      zone.classList.remove('hit');
    }
    let plate = instantPlate(r, now);  // чёткий крупный номер, подтверждён дважды
    // итог по кадрам; при фиксации — только если такой номер хоть раз прочитан целиком
    if (!plate && fused && fused.fmt && S.fz.n >= FUSE_FRAMES && fused.conf >= FUSE_CONF
        && (!LOCK_ON || S.fz.seen[fused.plate])) plate = fused.plate;
    if (plate) {
      const cand = fuseCandidates(plate);
      if (LOCK_ON) lockOn(plate, now); else S.fz = null;
      send(plate, cand);
    }
  }
  nextTick();
}
// следующий кадр — как только камера даст новый (как у сканера в «Замене»)
function nextTick() {
  const v = document.getElementById('v');
  if (S.locked) { setTimeout(tick, LOCK_IDLE_MS); return; }
  if (v.requestVideoFrameCallback && !S.editing) v.requestVideoFrameCallback(() => setTimeout(tick, 0));
  else setTimeout(tick, FRAME_MS);
}

// раз в минуту «я работаю» — владелец видит в «Моя точка», что камера жива
async function ping() {
  const track = S.stream && S.stream.getVideoTracks()[0];
  try {
    await fetch('/api/anpr/' + encodeURIComponent(TOKEN) + '/ping', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source: KIOSK ? 'laptop' : 'webcam', camera: !!(track && track.readyState === 'live') })
    });
  } catch (e) {}
}
function setupKiosk() {
  const body = document.body;
  const HIDE_KEY = 'oilbook_kiosk_hide_' + TOKEN.slice(0, 8);
  const hideBtn = document.getElementById('hideBtn');
  const applyHide = on => {
    body.classList.toggle('hidecam', on);
    hideBtn.textContent = on ? T.scn_show_cam : T.scn_hide_cam;
    try { localStorage.setItem(HIDE_KEY, on ? '1' : ''); } catch (e) {}
  };
  let hidden = false;
  try { hidden = localStorage.getItem(HIDE_KEY) === '1'; } catch (e) {}
  applyHide(hidden);
  hideBtn.onclick = () => applyHide(!body.classList.contains('hidecam'));
  document.getElementById('wrap').addEventListener('click', e => {
    if (body.classList.contains('big')) return;
    body.classList.add('big');
    setTimeout(drawZone, 50);
  });
  document.getElementById('tvBtn').onclick = e => {
    e.stopPropagation();
    if (S.editing) document.getElementById('zoneBtn').click();
    body.classList.remove('big');
  };
  const fs = () => { const d = document.documentElement; if (d.requestFullscreen) d.requestFullscreen().catch(() => {}); };
  const tip = document.getElementById('fsTip');
  const hideTip = () => { tip.style.display = 'none'; };
  tip.onclick = () => { fs(); hideTip(); };
  // уже на весь экран (ярлык открывает браузер сразу во весь экран) — кнопка не нужна
  if (window.innerHeight >= screen.height - 2) hideTip();
  setTimeout(hideTip, 30000);
  document.getElementById('shield').addEventListener('dblclick', () => {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {}); else fs();
  });
}

(async function init() {
  if (KIOSK) setupKiosk();
  S.zone = loadZone();
  setupZoneEditing();
  window.addEventListener('resize', drawZone);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') keepAwake(); });
  document.getElementById('nextBtn').onclick = unlock;
  document.getElementById('fsBtn').onclick = () => {
    const d = document.documentElement;
    if (d.requestFullscreen) d.requestFullscreen().catch(() => {});
  };
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { status(esc(T.scn_no_camera), true); return; }
  const modelP = loadModel();
  let savedCam = null;
  try { savedCam = localStorage.getItem(CAM_KEY); } catch (e) {}
  try {
    await startCamera(savedCam);
  } catch (e) {
    let err = e;
    if (savedCam) { try { await startCamera(null); err = null; } catch (e2) { err = e2; } }
    if (err) {
      const denied = err.name === 'NotAllowedError' || err.name === 'SecurityError';
      status(esc(denied ? T.scn_denied : T.scn_no_camera), true);
      return;
    }
  }
  fillCameras();
  keepAwake();
  try { S.session = await modelP; } catch (e) { status(esc(T.scn_load_fail), true); return; }
  startDetector();
  status(esc(T.scn_waiting));
  tick();
  ping();
  setInterval(ping, 60000);
})();
</script>
</body>
</html>
"""


# Программа для IP-камеры (tools/plate_agent): отдаём архивом прямо из панели,
# чтобы владельцу не ходить на GitHub. .bat — всегда с CRLF, иначе Windows
# ломается на метках/goto, как бы файлы ни лежали на сервере.
PLATE_AGENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools", "plate_agent")
PLATE_AGENT_FILES = ("plate_agent.py", "plate_engine.py", "requirements.txt", "install.bat", "setup.bat", "start.bat", "README.md")


def _public_origin():
    origin = (PUBLIC_URL or request.host_url).rstrip("/")
    # за прокси хостинга запрос приходит как http — программе нужен https
    # (POST на http перенаправляется и теряет номер)
    if origin.startswith("http://") and not re.match(r"^http://(localhost|127\.|192\.168\.|10\.)", origin):
        origin = "https://" + origin[len("http://"):]
    return origin


def _download_shop():
    """Точка, для которой скачивают: ?shop=<id> — своя или свой филиал."""
    try:
        shop_id = int(request.args.get("shop") or g.shop_id)
    except ValueError:
        shop_id = g.shop_id
    if not _can_edit_contacts(shop_id):
        shop_id = g.shop_id
    return db.get_shop(shop_id)


@app.route("/download/plate-agent.zip")
@login_required
@employee_blocked
def download_plate_agent():
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in PLATE_AGENT_FILES:
            with open(os.path.join(PLATE_AGENT_DIR, name), "rb") as f:
                data = f.read()
            if name.endswith(".bat"):
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            zf.writestr("OilBook-camera/" + name, data)
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name="OilBook-camera.zip")


# Ноутбук-табло одним файлом: открывает /kiosk/<токен> в Edge или Chrome на
# весь экран и сам добавляет себя в автозапуск — после включения ноутбука
# табло и камера заработают без единого нажатия.
TV_BAT = r"""@echo off
chcp 65001 >nul
title OilBook tablo
set "URL=__URL__"
set "AUTO=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\OilBook-tablo.bat"
if /i not "%~f0"=="%AUTO%" (
  copy /y "%~f0" "%AUTO%" >nul 2>nul && echo Avtoyuklash yoqildi: kompyuter yonganda tablo o'zi ochiladi.
)
rem Internet va Wi-Fi ulanishini kutamiz (kompyuter endi yongan bo'lsa)
timeout /t 5 >nul
set "EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not exist "%EDGE%" set "EDGE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%LocalAppData%\Google\Chrome\Application\chrome.exe"
if exist "%CHROME%" (
  start "" "%CHROME%" --app="%URL%" --start-fullscreen --autoplay-policy=no-user-gesture-required
) else if exist "%EDGE%" (
  start "" "%EDGE%" --app="%URL%" --start-fullscreen --autoplay-policy=no-user-gesture-required
) else (
  start "" "%URL%"
)
"""


@app.route("/download/oilbook-tv.bat")
@login_required
@employee_blocked
def download_tv_bat():
    import io
    shop = _download_shop()
    if not shop or not shop.get("anpr_token"):
        return "Табло не найдено", 404
    url = f"{_public_origin()}/kiosk/{shop['anpr_token']}"
    data = TV_BAT.replace("__URL__", url).replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")
    return send_file(io.BytesIO(data), mimetype="application/octet-stream", as_attachment=True,
                     download_name="OilBook-tablo.bat")


# Та же программа одним файлом (OilBookCamera.exe, без Python): собирается на
# серверах GitHub (.github/workflows/camera_exe.yml) и лежит в релизе
# camera-latest. Отдаём через свой адрес, чтобы место хранения можно было
# поменять, не трогая панель.
CAMERA_EXE_URL = os.environ.get(
    "CAMERA_EXE_URL",
    "https://github.com/mital111222333/Zamenamasla1/releases/download/camera-latest/OilBookCamera.exe")
# Новая версия (camera_v2) собирается с ветки main в релиз camera-beta и
# отдаётся тем точкам, у которых включена функция camera_v2.
CAMERA_EXE_BETA_URL = os.environ.get(
    "CAMERA_EXE_BETA_URL",
    "https://github.com/mital111222333/Zamenamasla1/releases/download/camera-beta/OilBookCamera.exe")


@app.route("/download/camera.exe")
@login_required
@employee_blocked
def download_camera_exe():
    shop = db.get_shop(g.shop_id)
    return redirect(CAMERA_EXE_BETA_URL if shop and features.enabled("camera_v2", shop) else CAMERA_EXE_URL)


SCANNER_PAGE = SCANNER_PAGE.replace("/*__PLATE_DECODE_JS__*/", PLATE_DECODE_JS)


def _scanner(anpr_token, kiosk):
    shop = db.get_shop_by_anpr_token(anpr_token)
    if not shop or not shop["is_active"]:
        return "Сканер не найден — проверьте ссылку.", 404
    lang = shop.get("language") or "ru"
    T = i18n.get_texts(lang)
    t_scn = {k: v for k, v in T.items() if k.startswith("scn_")}
    return render_template_string(SCANNER_PAGE, T=T, lang=lang, anpr_token=anpr_token, kiosk=kiosk,
                                  lock_on=features.enabled("scanner_lock", shop),
                                  t_json=json.dumps(t_scn, ensure_ascii=False))


@app.route("/scanner/<anpr_token>")
def scanner_page(anpr_token):
    """Телефон или веб-камера у въезда: только распознаёт и шлёт номер."""
    return _scanner(anpr_token, kiosk=False)


@app.route("/kiosk/<anpr_token>")
def kiosk_page(anpr_token):
    """Ноутбук + веб-камера: и распознаёт номер, и сам показывает табло на
    своём экране (или на телевизоре, подключённом к ноутбуку по HDMI).
    Одна ссылка — ничего устанавливать не нужно."""
    return _scanner(anpr_token, kiosk=True)
