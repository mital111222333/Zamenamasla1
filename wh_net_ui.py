r"""
Новый «Склад» — интерфейс. Три вкладки: «Склады и филиалы» (каждое место
подписано, со своими цифрами), «Товары» (таблица: сколько чего на каком
складе) и «Перемещения» (откуда, куда, приняли или нет). Дела (приход,
отправка, заказ, списание) идут одинаково: «куда → что и сколько → готово».
Данные — /api/wh/net (wh_net.py). Включается переключателем warehouse_v2;
без него работает прежний вид. Вставляется в панель в webapp.py. Текст
проходит через Jinja, поэтому в JS и CSS нет «{{», «{%» и «{#» (после «{»
всегда пробел), кроме самих вставок.
"""

VIEWS_HTML = r"""
{% if wh_v2 %}
<div id="wnView" class="whh-view wn" style="display:none;"><div class="card whh-skel"></div></div>
{% endif %}
"""

CSS = r"""<style>
/* hsl(): тема перекрашивает hex- и rgb-цвета в яркие системные, а мелкому тексту нужен контраст */
.wn { --wn-line:rgba(120,120,128,.2); --wn-fill:rgba(120,120,128,.12); --wn-mut:#5F5F65; --wn-blue:#0066D6; --wn-red:hsl(352 100% 37%); --wn-org:hsl(29 100% 28%); --wn-grn:hsl(135 62% 27%);
  font-variant-numeric:tabular-nums; }
html.gl .wn { --wn-mut:#A9A9B0; --wn-blue:#6CB4FF; --wn-red:hsl(4 100% 76%); --wn-org:hsl(34 100% 68%); --wn-grn:hsl(136 59% 60%); }
.wn button { font-family:inherit; }
.wn button:focus-visible, .wn select:focus-visible { outline:3px solid var(--wn-blue); outline-offset:2px; }
.wn small, .wn .mut { color:var(--wn-mut); font-size:14px; line-height:1.4; }
.wn .bad { color:var(--wn-red); font-weight:600; } .wn .warn { color:var(--wn-org); font-weight:600; }
.wn h3 { font-size:19px; margin:26px 4px 10px; letter-spacing:-.015em; }
.wn-back { border:0; background:none; color:var(--wn-blue); font-size:16px; font-weight:600; min-height:44px; padding:0 12px 0 4px; cursor:pointer; }
.wn-back i { margin-right:6px; }
.wn h2 { font-size:25px; line-height:1.2; letter-spacing:-.02em; margin:2px 4px 14px; }
.wn h2 + .wn-sub { margin:-10px 4px 14px; font-size:15px; color:var(--wn-mut); }
.wn .wh-search { margin:0 0 12px; } .wn .wh-search input { min-height:52px; font-size:16.5px; }
.wn-sum span { font-size:15px; color:var(--wn-mut); } .wn-sum b { display:block; font-size:34px; line-height:1.15; letter-spacing:-.03em; margin:2px 0 6px; }
.wn-tabs { display:flex; gap:4px; padding:4px; margin-bottom:18px; border-radius:16px; background:var(--wn-fill); }
.wn-tabs button { flex:1 1 0; min-width:0; border:0; background:none; color:var(--text); font-size:15.5px; font-weight:600; min-height:48px; padding:4px 6px; border-radius:12px; cursor:pointer; line-height:1.2; }
.wn-tabs button.on { background:#0066D6; color:#fff; } .wn-tabs i { font-style:normal; background:#C4001A; color:#fff; border-radius:10px; padding:1px 7px; font-size:12.5px; margin-left:4px; }
.wn-pcs { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 330px), 1fr)); gap:12px; align-items:stretch; } .wn-pcs > .card { margin:0 !important; display:flex; flex-direction:column; }
.wn-ph { display:flex; align-items:center; gap:12px; } .wn-ph > i { flex:none; width:44px; height:44px; border-radius:13px; display:flex; align-items:center; justify-content:center; font-size:18px; color:#fff; background:#0066D6; }
.wn-ph b { display:block; font-size:19px; line-height:1.2; letter-spacing:-.01em; } .wn-ph small { display:block; }
.wn-sts { display:grid; grid-template-columns:repeat(auto-fit, minmax(135px, 1fr)); gap:14px; margin:16px 0 12px; }
.wn-sts span { display:block; font-size:13.5px; color:var(--wn-mut); line-height:1.3; } .wn-sts b { display:block; font-size:19px; line-height:1.25; letter-spacing:-.01em; }
.wn-need { border-radius:12px; background:var(--wn-fill); padding:10px 12px; font-size:14.5px; line-height:1.45; margin-bottom:12px; } .wn-need > div + div { margin-top:4px; }
.wn-pa { display:flex; gap:8px; margin-top:auto; flex-wrap:wrap; } .wn-pa .wn-b { flex:1 1 auto; }
.wn-all { display:flex; justify-content:space-between; align-items:center; gap:14px; flex-wrap:wrap; margin-top:12px; } .wn-all b { font-size:21px; letter-spacing:-.02em; } .wn-all span { font-size:15px; } .wn-all small { display:block; }
.wn-sel { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 200px), 1fr)); gap:10px; }
.wn-tb { width:100%; border-collapse:collapse; font-size:15px; } .wn-tb th { font-size:13.5px; font-weight:600; color:var(--wn-mut); text-align:right; padding:8px 10px; vertical-align:bottom; background:none !important; line-height:1.25; }
.wn-tb td { text-align:right; padding:11px 10px; border-top:1px solid var(--wn-line); vertical-align:top; background:none !important; white-space:nowrap; } .wn-tb td b { font-size:16px; } .wn-tb td small { display:block; font-size:13px; }
.wn-tb th:first-child, .wn-tb td:first-child { text-align:left; padding-left:0; white-space:normal; } .wn-tb th:last-child, .wn-tb td:last-child { padding-right:0; }
.wn-tb .nm { all:unset; cursor:pointer; font-weight:600; font-size:16px; line-height:1.3; color:var(--wn-blue); overflow-wrap:anywhere; } .wn-tb .nm:focus-visible { outline:3px solid var(--wn-blue); }
.wn-tb td.out b, .wn-tb td.out small { color:var(--wn-red); } .wn-tb td.low b, .wn-tb td.low small { color:var(--wn-org); } .wn-tb td.no { color:var(--wn-mut); }
@media (max-width:699px) {
  .wn-tb, .wn-tb tbody { display:block; } .wn-tb thead { display:none; } .wn-tb tr { display:block; padding:14px 0; border-top:1px solid var(--wn-line); } .wn-tb tr:first-child { border-top:0; }
  .wn .wn-tb tr td { display:flex; justify-content:space-between; gap:12px; border:0 !important; padding:4px 0 !important; text-align:right; } .wn .wn-tb tr td:first-child { display:block; text-align:left; padding-bottom:6px !important; }
  .wn-tb td[data-l]:before { content:attr(data-l); color:var(--wn-mut); font-size:15px; text-align:left; } .wn-tb td small { display:inline; margin-left:6px; } .wn-tabs button { font-size:14px; }
}
.wn-do { display:grid; grid-template-columns:repeat(2, minmax(0,1fr)); gap:10px; }
.wn-do button { border:0; border-radius:18px; background:var(--card, #fff); color:var(--text); text-align:left; padding:15px; min-height:112px; cursor:pointer; display:flex; flex-direction:column; align-items:flex-start; }
.wn-do i { width:38px; height:38px; border-radius:12px; display:flex; align-items:center; justify-content:center; background:#0066D6; color:#fff; font-size:16px; margin-bottom:10px; }
.wn-do b { font-size:17px; line-height:1.2; letter-spacing:-.01em; } .wn-do span { font-size:13.5px; color:var(--wn-mut); line-height:1.3; margin-top:3px; }
.wn-do.sm button { min-height:0; flex-direction:row; align-items:center; gap:12px; padding:12px 14px; } .wn-do.sm i { margin:0; flex:none; width:34px; height:34px; }
.wn .card.wn-l { padding:2px 16px; }
.wn-li { all:unset; box-sizing:border-box; width:100%; display:flex; align-items:center; gap:12px; padding:14px 0; min-height:60px; }
button.wn-li { cursor:pointer; } button.wn-li:focus-visible { outline:3px solid var(--wn-blue); border-radius:8px; }
.wn-l > * + * { border-top:1px solid var(--wn-line); }
.wn-li .m { flex:1; min-width:0; } .wn-li .m b { display:block; font-size:16.5px; line-height:1.3; overflow-wrap:anywhere; } .wn-li .m small { display:block; }
.wn-li .r { flex:none; text-align:right; } .wn-li .r b { display:block; font-size:17px; white-space:nowrap; } .wn-li .r small { white-space:nowrap; }
.wn-li > i.go { flex:none; color:var(--wn-mut); font-size:13px; } .wn-li > i.ic { flex:none; width:24px; text-align:center; font-size:18px; color:var(--wn-blue); }
.wn-b { border:0; min-height:46px; padding:0 18px; border-radius:13px; background:var(--wn-fill); color:var(--text); font-size:15.5px; font-weight:600; cursor:pointer; }
.wn-b.p { background:#0066D6; color:#fff; } .wn-b.t { color:var(--wn-blue); } .wn-b.r { color:var(--wn-red); }
.wn-b:disabled { opacity:.5; cursor:default; } .wn-b.w { width:100%; min-height:54px; font-size:17px; } .wn-b.w + .wn-b.w { margin-top:10px; }
.wn-ok { display:flex; gap:12px; align-items:center; font-size:16px; } .wn-ok i { color:var(--wn-grn); font-size:22px; }
.wn-chips { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px; }
.wn-chips button { border:0; min-height:44px; padding:0 16px; border-radius:22px; background:var(--card, #fff); color:var(--text); font-size:15px; font-weight:600; cursor:pointer; }
.wn-chips button.on { background:#0066D6; color:#fff; }
.wn select.wn-cat { min-height:48px; margin:0 0 12px; font-size:16px; }
.wn-way { display:grid; grid-template-columns:auto minmax(0,1fr); gap:8px 14px; align-items:center; font-size:16px; } .wn-way span { color:var(--wn-mut); }
.wn-way select { margin:0; min-height:46px; font-size:16px; font-weight:600; }
.wn-pk { padding:14px 0; } .wn-pk .t { display:flex; gap:12px; align-items:center; justify-content:space-between; }
.wn-pk .m { min-width:0; } .wn-pk .m b { display:block; font-size:16.5px; line-height:1.3; overflow-wrap:anywhere; } .wn-pk .m small { display:block; }
.wn-st { flex:none; display:flex; align-items:center; border-radius:14px; background:var(--wn-fill); }
.wn-st button { border:0; background:none; width:44px; height:48px; font-size:22px; line-height:1; color:var(--wn-blue); cursor:pointer; font-weight:600; }
.wn-st input { width:62px !important; height:40px !important; min-height:0 !important; margin:0 !important; padding:0 2px !important; text-align:center; font-size:18px !important; font-weight:700; border:0 !important; border-radius:10px; }
.wn-pk.on .wn-st { box-shadow:0 0 0 2px #0066D6; } .wn-pk.over .wn-st { box-shadow:0 0 0 2px #C4001A; }
.wn-adv { border:0; background:none; color:var(--wn-blue); font-size:15px; font-weight:600; padding:0; min-height:36px; cursor:pointer; text-align:left; }
.wn-pr { display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-top:10px; font-size:14.5px; color:var(--wn-mut); } .wn-pr input { width:130px !important; min-height:44px; margin:0 !important; font-size:16px; }
.wn #wnDock { position:sticky; bottom:12px; z-index:20; margin-top:14px; }
.wn-dock { background:var(--card, #fff); border-radius:20px; padding:12px; box-shadow:0 8px 30px rgba(0,0,0,.24); } html:not(.gl) .wn-dock { background:#fff; } html.gl .wn-dock { background:#2C2C2E; }
.wn-done { text-align:center; padding:34px 20px !important; } .wn-done > i { font-size:54px; color:var(--wn-grn); } .wn-done h2 { margin:16px 0 8px; } .wn-done p { margin:0 0 22px; font-size:16px; color:var(--wn-mut); line-height:1.45; }
.wn-kv { display:flex; justify-content:space-between; gap:14px; padding:13px 0; font-size:16px; } .wn-kv span { color:var(--wn-mut); } .wn-kv b { text-align:right; }
.wn-ev td { font-size:14px; }
.wn .field { margin-bottom:12px; }
@media (max-width:899px) { .wn #wnDock { bottom:calc(84px + env(safe-area-inset-bottom, 0px)); } }
@media (min-width:900px) { .wn-do:not(.sm) { grid-template-columns:repeat(4, minmax(0,1fr)); } .wn-do.two { grid-template-columns:1fr 1fr; } .wn #wnDock { margin-right:190px; } }
</style>"""

JS = r"""<script>
// ================= Новый «Склад»: главная → точка → товар, дела по шагам =================
const WH_V2 = {{ 'true' if wh_v2 else 'false' }};
const WN = { d: null, seq: 0, busy: null, st: [{ s: 'home' }], fl: null, rq: {}, sending: false };
const WN_TR = { 'а':'a','б':'b','в':'v','г':'g','д':'d','е':'e','ё':'e','ж':'j','з':'z','и':'i','й':'i','к':'k','л':'l','м':'m','н':'n','о':'o','п':'p','р':'r','с':'s','т':'t','у':'u','ф':'f','х':'h','ц':'s','ч':'ch','ш':'sh','щ':'sh','ъ':'','ы':'i','ь':'','э':'e','ю':'yu','я':'ya','ў':'o','қ':'q','ғ':'g','ҳ':'h' };
// «5в30» = «5W-30», «мобил» = «MOBIL»: ищем без знаков и без разницы кириллица / латиница
function wnNorm(s) { return String(s || '').toLowerCase().replace(/[а-яёўқғҳ]/g, c => WN_TR[c] == null ? c : WN_TR[c]).replace(/x/g, 'ks').replace(/w/g, 'v').replace(/y/g, 'i').replace(/c(?!h)/g, 'k').replace(/[^a-z0-9]/g, ''); }
const wnEl = id => document.getElementById(id);
const wnT = (k, o) => Object.entries(o || {}).reduce((s, e) => s.split('{' + e[0] + '}').join(e[1]), T['wn_' + k] || k);
const wnQU = (q, u) => whhQ(q) + '\u00a0' + whhU(u);
const wnSum = v => v == null ? '—' : fmtNum(Math.round(v)) + ' ' + T.currency;
const wnShortSum = v => fmtShort(v) + ' ' + T.currency;
const wnNum = v => { const n = parseFloat(String(v).replace(/\s/g, '').replace(',', '.')); return n > 0 && isFinite(n) ? Math.round(n * 1000) / 1000 : 0; };
// «1 товар, 2 товара, 5 товаров»; в узбекском форма одна
function wnPl(n, key) { const f = T['wn_pl_' + key].split('|'), a = Math.abs(n) % 100, b = a % 10; return n + '\u00a0' + (f.length < 3 ? f[0] : a > 10 && a < 20 ? f[2] : b === 1 ? f[0] : b > 1 && b < 5 ? f[1] : f[2]); }
const wnGoods = n => wnPl(n, 'goods');
const wnOwner = () => WN.d && WN.d.role === 'owner';
const wnTop = () => WN.st[WN.st.length - 1];
function wnLocName(l) { return l.kind === 'store' ? T.wn_store : (l.kind === 'main' ? (WN.d.locations.length > 1 ? T.wn_main : T.wn_my) : l.name); }
function wnShort(l) { return l.kind === 'store' ? T.wn_store : l.kind === 'main' ? T.wn_main : (l.name.replace(/^(филиал|filial)\s+/i, '') || l.name); }
function wnLoc(key) { return WN.d.locations.find(l => l.key === key); }
function wnLocById(id) { return WN.d.locations.find(l => l.id === id && l.kind !== 'store'); }
function wnCat(c) { return c === 'other' ? T.wh_category_other : (T[c] || c); }
function wnErr(d) {
  if (d && d.problems) return d.problems.map(p => `${p.name || ''}: ${T.whh_err_not_enough}${p.available != null ? ' (' + whhQ(p.available) + ')' : ''}`).join('; ');
  return (d && (T['wn_err_' + d.error] || T['whh_err_' + d.error] || T['whn_err_' + d.error] || T['ord_err_' + d.error] || d.error)) || T.msg_error;
}

async function wnLoad(force) {
  if (!WH_V2 || IS_EMPLOYEE) return;
  if (!force && WN.busy) return WN.busy;
  const seq = ++WN.seq;
  WN.busy = whhGet('/api/wh/net').then(d => {
    if (seq !== WN.seq) return;
    WN.busy = null;
    if (!d.ok) { const v = wnEl('wnView'); if (v && !WN.d) v.innerHTML = `<div class="card">${whhEsc(whhErr(d))}</div><button class="wn-b p w" onclick="wnLoad(true)">${T.wn_retry}</button>`; else showMsg(whhErr(d), false); return; }
    WN.d = d;
    d.goods.forEach(r => { r.z = wnNorm(r.n + ' ' + wnCat(r.c)); r.k = Object.keys(r.cells).map(k => k + r.cells[k].id).join(); r.ids = new Set(Object.values(r.cells).map(c => c.id)); });
    WN.rq = {}; WN.rcs = null;
    if (wnOwner()) WHH.hub = d;
    // точка или товар могли исчезнуть, пока экран был открыт
    WN.st = WN.st.filter(f => !(f.s === 'place' && !wnLoc(f.key)) && !(f.s === 'good' && !wnRowBy(f.k)));
    if (WN.fl && WN.fl.only && !wnRowBy(WN.fl.only)) { WN.fl = null; WN.st = [{ s: 'home' }]; }
    // человек сейчас печатает количество: не сбиваем, список обновится при следующем действии
    const a = document.activeElement;
    if (wnTop().s === 'flow' && a && a.tagName === 'INPUT' && wnEl('wnView').contains(a)) return;
    wnRender();
  });
  return WN.busy;
}
function wnRowBy(k) { return WN.d.goods.find(r => r.k === k) || WN.d.goods.find(r => String(k).split(',').some(x => r.k.split(',').includes(x))); }
function wnRowByPid(pid) { return WN.d.goods.find(r => r.ids.has(pid)); }

// ---------- переходы: вперёд, назад, на главную ----------
function wnGo(s, o) { wnTop().y = window.scrollY; WN.st.push(Object.assign({ s, q: '', f: 'all', cat: 'all', shown: 50 }, o)); wnRender(); window.scrollTo(0, 0); }
function wnBack() { if (WN.st.length > 1) WN.st.pop(); if (!WN.st.some(f => f.s === 'flow')) WN.fl = null; wnRender(); window.scrollTo(0, wnTop().y || 0); }
function wnHome() { WN.st = [{ s: 'home' }]; WN.fl = null; whhSeg('net'); window.scrollTo(0, 0); }
function wnShow() { if (WN.d) wnRender(); wnLoad(); }
function wnGoto(key) { WN.st = [{ s: 'home' }]; WN.fl = null; whhSeg('net'); if (WN.d && key === 'all') wnTab('goods'); else if (WN.d && key) wnGo('place', { key }); }
function wnRender() {
  const v = wnEl('wnView'); if (!v || !WN.d || WHH.seg !== 'net') return;
  const f = wnTop();
  v.innerHTML = (WN.st.length === 1 && f.s !== 'done' ? wnTabs(f.s) : '') + (WN.st.length > 1 && f.s !== 'done' ? `<button class="wn-back" onclick="wnBack()"><i class="fa-solid fa-arrow-left"></i> ${T.wn_back}</button>` : '') + { home: wnVHome, goods: wnVGoods, moves: wnVMoves, place: wnVPlace, good: wnVGood, flow: wnVFlow, req: wnVReq, done: wnVDone }[f.s](f);
  if (wnEl('wnList')) wnList();
  if (f.s === 'moves') wnReceipts();
}
const wnLi = (o) => `<button class="wn-li" onclick="${o.f}">${o.ic ? `<i class="ic fa-solid ${o.ic}"></i>` : ''}<span class="m"><b>${o.t}</b>${o.s ? `<small>${o.s}</small>` : ''}</span>${o.r ? `<span class="r"><b>${o.r}</b></span>` : ''}<i class="go fa-solid fa-chevron-right"></i></button>`;
const wnDo = (ic, t, s, f) => `<button onclick="${f}"><i class="fa-solid ${ic}"></i><b>${t}</b>${s ? `<span>${s}</span>` : ''}</button>`;

// ---------- что с остатком: обычными словами ----------
function wnDays(c) {
  if (c.st === 'out') return `<span class="bad">${T.wn_d_out}</span>`;
  if (c.st === 'none') return T.wn_d_none;
  if (c.st === 'dead') return T.wn_d_dead;
  if (c.dl != null) return c.st === 'low' ? `<span class="warn">${c.dl < 1 ? T.wn_d_today : wnT('d_left', { d: wnPl(c.dl, 'days') })}</span>` : wnT('d_left', { d: wnPl(c.dl, 'days') });
  return T.wn_d_new;
}
// основной склад пуст, но в магазине ещё есть: «хватит на 4 дня» рядом с нулём сбивало бы
const wnDaysAt = (r, key) => key === 'm' && r.cells.s && r.cells.m.q <= 0 && r.cells.s.q > 0 ? T.wn_d_in_store : wnDays(r.cells[key]);
function wnCells(r, key) { return key ? (r.cells[key] ? [r.cells[key]] : []) : Object.values(r.cells); }
function wnStat(r, key) {
  // по всей сети магазин отдельно не судим: он пополняется со своего же основного склада
  const cs = wnCells(r, key), judge = key ? cs : cs.filter(c => c !== r.cells.s), has = x => judge.some(c => c.st === x);
  const sum = k => cs.reduce((a, c) => a + (c[k] || 0), 0);
  return { q: sum('q'), v: sum('v'), few: has('low'), out: has('out'), dead: has('dead'), noprice: cs.some(c => c.q > 0 && c.buy == null) };
}
const WN_F = { all: () => true, out: s => s.out, low: s => s.few, dead: s => s.dead, noprice: s => s.noprice };
function wnCount(key, f) { return WN.d.goods.filter(r => wnCells(r, key).length && WN_F[f](wnStat(r, key))).length; }
function wnFindRows(f, rows) { const w = f.q.trim().split(/\s+/).map(wnNorm).filter(Boolean); return rows.filter(r => w.every(x => r.z.includes(x))); }

// ---------- вкладки ----------
const wnHasMoves = () => WN.d.locations.length > 1 || !wnOwner();
function wnTabs(cur) {
  const n = wnOwner() ? WN.d.requests.length : 0, t = [['home', WN.d.has_branches ? T.wn_tab_br : T.wn_tab_one], ['goods', T.wn_tab_goods]].concat(wnHasMoves() ? [['moves', T.wn_tab_moves]] : []);
  return `<div class="wn-tabs">${t.map(([k, x]) => `<button class="${k === cur ? 'on' : ''}" aria-pressed="${k === cur}" onclick="wnTab('${k}')">${x}${k === 'moves' && n ? `<i>${n}</i>` : ''}</button>`).join('')}</div>`;
}
function wnTab(s, f) { WN.fl = null; WN.st = [{ s, q: '', f: f || 'all', cat: 'all', sort: 'name', shown: 50 }]; wnRender(); window.scrollTo(0, 0); }

// ---------- «Склады и филиалы»: каждое место подписано, со своими цифрами ----------
const wnKind = l => l.kind === 'store' ? T.wn_kind_store : l.kind === 'branch' ? T.wn_kind_branch : l.name;
const wnIcon = l => l.kind === 'store' ? 'fa-store' : l.kind === 'branch' ? 'fa-code-branch' : 'fa-warehouse';
const wnSt = (t, v, c) => `<div><span>${t}</span><b class="${c || ''}">${v}</b></div>`;
function wnUnits(l) { return [l.l ? whhQ(Math.round(l.l)) + '\u00a0' + T.unit_l : '', l.pc ? whhQ(Math.round(l.pc)) + '\u00a0' + T.unit_pc : ''].filter(Boolean).join(' + ') || '0'; }
// чего именно не хватает — названиями, а не только числом
function wnNeed(l) {
  const of = st => WN.d.goods.filter(r => r.cells[l.key] && r.cells[l.key].st === st), names = L => L.slice(0, 3).map(r => whhEsc(r.n)).join(', ') + (L.length > 3 ? ' ' + wnT('and_more', { n: L.length - 3 }) : '');
  const o = of('out'), w = of('low');
  return o.length || w.length ? `<div class="wn-need">${o.length ? `<div><span class="bad">${T.wn_f_out} (${o.length}):</span> ${names(o)}</div>` : ''}${w.length ? `<div><span class="warn">${T.wn_f_low} (${w.length}):</span> ${names(w)}</div>` : ''}</div>` : `<div class="wn-need">${l.items ? T.wn_w_ok : T.wn_none}</div>`;
}
function wnStats(l) {
  const own = wnOwner(), st = l.kind === 'store';
  return `<div class="wn-sts">${own ? wnSt(T.wn_s_sum, wnShortSum(l.value)) : ''}${wnSt(T.wn_s_items, wnGoods(l.items))}${wnSt(T.wn_s_vol, wnUnits(l))}${own && !st ? wnSt(T.wn_k_sales, wnShortSum(l.rev)) + wnSt(T.wn_k_profit, wnShortSum(l.profit)) : ''}</div>`;
}
function wnPlaceCard(l) {
  const many = WN.d.locations.length > 1, st = l.kind === 'store', br = l.kind === 'branch';
  const send = !many ? '' : st ? `<button class="wn-b t" onclick="wnStart('send', { from: 'm', to: 's' })">${T.wn_p_carry}</button>` : br ? (l.on ? `<button class="wn-b t" onclick="wnStart('send', { to: '${l.key}' })">${T.wn_p_to}</button>` : '') : `<button class="wn-b t" onclick="wnStart('send', { from: 'm' })">${T.wn_p_out}</button>`;
  return `<div class="card"><div class="wn-ph"><i class="fa-solid ${wnIcon(l)}"></i><div><b>${whhEsc(wnLocName(l))}</b><small>${whhEsc(wnKind(l))}</small></div></div>
    ${br && !l.on ? `<div class="wn-need" style="margin-top:14px">${T.wn_wh_off}</div>` : wnStats(l) + wnNeed(l)}${l.pending ? `<div class="wn-need"><span class="warn">${wnT('not_accepted', { g: wnGoods(l.pending.n) })}</span></div>` : ''}
    <div class="wn-pa"><button class="wn-b p" onclick="wnGo('place', { key: '${l.key}' })">${T.wn_p_open}</button>${send}</div></div>`;
}
function wnVHome() {
  const d = WN.d, own = wnOwner(), many = d.locations.length > 1, nb = d.locations.filter(l => l.kind === 'branch').length;
  let h = many ? `<h2>${T.wn_h_places}</h2><div class="wn-sub">${T.wn_main}${d.store_on ? ', ' + T.wn_store.toLowerCase() : ''}${nb ? ` ${T.wn_and} ${wnPl(nb, 'br')}` : ''}. ${T.wn_h_places_s}</div>` : '';
  h += `<div class="wn-pcs">${d.locations.map(wnPlaceCard).join('')}</div>`;
  if (many) h += `<div class="card wn-all"><span>${T.wn_all_sum}<small>${T.wn_all_sum_s}</small></span><b>${wnShortSum(d.total.value)}</b></div>`;
  h += `<h3>${T.wn_h_do}</h3>` + (own ? `<div class="wn-do">${wnDo('fa-arrow-down', T.wn_do_in, T.wn_do_in_s, `wnStart('in')`)}${many ? wnDo('fa-truck', T.wn_do_send, T.wn_do_send_s, `wnStart('send')`) : ''}${wnDo('fa-cart-shopping', T.wn_do_order, T.wn_do_order_s, `wnStart('order')`)}${wnDo('fa-trash-can', T.wn_do_wo, T.wn_do_wo_s, `wnStart('wo')`)}${many ? '' : wnDo('fa-clipboard-check', T.wn_do_count, T.wn_do_count_s, `wnRev(null)`)}</div>`
    : `<div class="wn-do two">${wnDo('fa-hand', T.wn_do_ask, T.wn_do_ask_s, `wnStart('ask')`)}${wnDo('fa-arrow-down', T.wn_do_in, T.wn_do_in_s, `wnStart('in')`)}</div>`);
  h += `<h3>${T.wn_h_todo}</h3>` + (own ? wnTodo() : wnAskState());
  return h + `<h3>${T.wn_h_more}</h3><div class="card wn-l">${many || !own ? wnLi({ ic: 'fa-clipboard-check', t: T.wn_do_count, s: T.wn_do_count_s, f: 'wnRev(null)' }) : ''}${wnLi({ ic: 'fa-clock-rotate-left', t: T.wn_hist_all, s: T.wn_hist_all_s, f: `whhSeg('journal')` })}
    ${wnLi({ ic: 'fa-plus', t: T.wn_new, s: T.wn_new_s, f: 'openAddProductModal()' })}${wnLi({ ic: 'fa-file-excel', t: T.wn_excel, f: 'openImportModal()' })}${d.has_branches ? wnLi({ ic: 'fa-copy', t: T.cat_title, f: 'openCatalogModal()' }) : ''}</div>`;
}
function wnTodo() {
  const d = WN.d, rows = [];
  const add = (t, s, btn, f) => rows.push(`<div class="wn-li"><span class="m"><b>${t}</b>${s ? `<small>${s}</small>` : ''}</span><button class="wn-b ${rows.length ? 't' : 'p'}" onclick="${f}">${btn}</button></div>`);
  d.requests.forEach(r => add(wnT('td_req', { shop: whhEsc(r.shop), g: wnGoods(r.lines.length) }), r.note ? '«' + whhEsc(r.note) + '»' : '', T.wn_open, `wnOpenReq(${r.id})`));
  d.diffs.forEach(r => add(T.whh_att_diff.replace('{shop}', whhEsc(r.to_name)), '№' + r.id, T.wn_open, `whhOpenReceipt(${r.id})`));
  d.revisions_submitted.forEach(r => add(T.whh_att_rev_submitted.replace('{shop}', whhEsc(r.name)), T.whh_att_rev_submitted_sub, T.wn_open, `whhOpenRev(${r.shop_id === d.head ? 'null' : r.shop_id})`));
  const carry = d.goods.filter(r => r.cells.s && r.cells.s.sug > 0).length;
  if (carry) add(wnT('td_low_at', { p: T.wn_store, g: wnGoods(carry) }), T.wn_td_have, T.wn_a_carry, `wnStart('send', { from: 'm', to: 's', fill: 1 })`);
  d.moves.forEach((m, i) => add(wnT('td_low_at', { p: whhEsc(m.to_id === d.head ? T.wn_main : m.to), g: wnGoods(m.lines.length) }), wnT('td_have_at', { p: whhEsc(m.from_id === d.head ? T.wn_main : m.from) }), T.wn_send, `wnStartMove(${i})`));
  if (d.order_n) add(wnT('td_order', { g: wnGoods(d.order_n) }), T.wn_td_order_s, T.wn_a_order, `wnStart('order', { fill: 1 })`);
  const np = wnCount(null, 'noprice');
  if (np) add(wnT('td_noprice', { g: wnGoods(np) }), T.wn_td_noprice_s, T.wn_look, `wnTab('goods', 'noprice')`);
  const s = WHCTX.own.summary;
  if (s && s.usd_setup_done === false && USD_RATE > 0) add(T.usd_wh_banner, '', T.wn_open, `showTab('rate')`);
  if (!rows.length) return `<div class="card wn-ok"><i class="fa-solid fa-circle-check"></i> ${T.wn_td_none}</div>`;
  const cut = WN.allTodo || rows.length <= 4 ? rows : rows.slice(0, 3);
  return `<div class="card wn-l">${cut.join('')}${cut.length < rows.length ? `<button class="wn-li" onclick="WN.allTodo=true; wnRender()"><span class="m"><b style="color:var(--wn-blue)">${wnT('show_more', { n: rows.length - cut.length })}</b></span></button>` : ''}</div>`;
}
function wnRev(id) { WHH.rShop = id; whhSeg('rev'); }

// ---------- список товаров (вся сеть или одна точка) ----------
function wnSearchBox(f) { return `<div class="wh-search"><i class="fa-solid fa-magnifying-glass"></i><input id="wnQ" type="search" value="${whhEsc(f.q)}" placeholder="${T.wn_search}" aria-label="${T.wn_search}" autocomplete="off" oninput="wnTop().q=this.value; wnTop().shown=50; wnList()"></div>`; }
function wnFilters(f) {
  const cats = [...new Set(WN.d.goods.filter(r => wnCells(r, f.key).length).map(r => r.c))], order = FLUID_KEYS.concat(FILTER_KEYS, ['other']).filter(k => cats.includes(k));
  const ch = [['all', T.wn_f_all], ['out', T.wn_f_out], ['low', T.wn_f_low], ['dead', T.wn_f_dead]].concat(f.f === 'noprice' ? [['noprice', T.wn_f_noprice]] : []);
  const so = [['name', T.wn_s_name], ['qty', T.wn_s_qty]].concat(wnOwner() ? [['sum', T.wn_s_bysum]] : []);
  return `<div class="wn-chips">${ch.map(([k, t]) => `<button class="${f.f === k ? 'on' : ''}" aria-pressed="${f.f === k}" onclick="wnTop().f='${k}'; wnTop().shown=50; wnRender()">${t}: ${wnCount(f.key, k)}</button>`).join('')}</div><div class="wn-sel">${order.length > 1 ? `<select class="wn-cat" aria-label="${T.wn_cat_all}" onchange="wnTop().cat=this.value; wnTop().shown=50; wnList()"><option value="all">${T.wn_cat_all}</option>${order.map(k => `<option value="${k}" ${f.cat === k ? 'selected' : ''}>${whhEsc(wnCat(k))}</option>`).join('')}</select>` : ''}<select class="wn-cat" aria-label="${T.wn_sort}" onchange="wnTop().sort=this.value; wnList()">${so.map(([k, t]) => `<option value="${k}" ${(f.sort || 'name') === k ? 'selected' : ''}>${T.wn_sort}: ${t}</option>`).join('')}</select></div>`;
}
function wnVGoods(f) { const many = WN.d.locations.length > 1; return `<h2>${many ? T.wn_g_title : T.wn_tab_goods}</h2>${many ? `<div class="wn-sub">${T.wn_g_title_s}</div>` : ''}${wnSearchBox(f)}${wnFilters(f)}<div id="wnList"></div>`; }
function wnList() {
  const f = wnTop(), box = wnEl('wnList');
  if (f.s === 'flow') { wnFlowList(f); return; }
  let L = wnFindRows(f, WN.d.goods.filter(r => wnCells(r, f.key).length && (f.cat === 'all' || r.c === f.cat))).map(r => ({ r, s: wnStat(r, f.key) })).filter(x => WN_F[f.f](x.s));
  const nm = (a, b) => a.r.n.localeCompare(b.r.n);
  L.sort((f.sort || 'name') === 'sum' ? (a, b) => b.s.v - a.s.v || nm(a, b) : f.sort === 'qty' ? (a, b) => b.s.q - a.s.q || nm(a, b) : nm);
  if (!L.length) { box.innerHTML = `<div class="card mut" style="text-align:center; padding:28px 16px;">${f.q ? T.wn_nothing : WN.d.goods.length ? T.wn_empty_lens : T.wn_none}</div>`; return; }
  const rows = L.slice(0, f.shown), one = f.key || (WN.d.locations.length === 1 ? 'm' : null);
  box.innerHTML = `<div class="card">${one ? wnTableOne(rows, one) : wnTableNet(rows, f.q || f.f !== 'all' || f.cat !== 'all')}</div>${L.length > f.shown ? `<button class="wn-b t w" onclick="wnTop().shown+=100; wnList()">${wnT('show_more', { n: L.length - f.shown })}</button>` : ''}`;
}
const wnName = r => `<td><button class="nm" onclick="wnGo('good', { k: '${r.k}' })">${whhEsc(r.n)}</button><small>${whhEsc(wnCat(r.c))}</small></td>`;
// товар × склад: сколько чего на каждом складе
function wnTableNet(rows, part) {
  const L = WN.d.locations, dead = wnTop().f === 'dead';
  const cell = (r, l) => { const c = r.cells[l.key], n = whhEsc(wnShort(l));
    if (!c) return `<td class="no" data-l="${n}"><span>—</span></td>`;
    const inStore = l.key === 'm' && c.q <= 0 && r.cells.s && r.cells.s.q > 0;
    const cls = inStore ? '' : c.st === 'out' ? 'out' : c.st === 'low' ? 'low' : '', note = inStore ? T.wn_c_in_store : c.st === 'out' ? T.wn_c_out : c.st === 'low' ? T.wn_c_low : dead && c.st === 'dead' ? T.wn_c_dead : '';
    return `<td class="${cls}" data-l="${n}"><span><b>${wnQU(c.q, r.u)}</b>${note ? `<small>${note}</small>` : ''}</span></td>`; };
  return `<table class="wn-tb"><thead><tr><th>${T.wn_c_name}</th>${L.map(l => `<th>${whhEsc(wnShort(l))}</th>`).join('')}<th>${T.wn_c_total}</th></tr></thead><tbody>
    ${part ? '' : `<tr><td><b>${T.wn_c_sum}</b></td>${L.map(l => `<td data-l="${whhEsc(wnShort(l))}"><span>${wnShortSum(l.value)}</span></td>`).join('')}<td data-l="${T.wn_c_total}"><b>${wnShortSum(WN.d.total.value)}</b></td></tr>`}
    ${rows.map(({ r, s }) => `<tr>${wnName(r)}${L.map(l => cell(r, l)).join('')}<td data-l="${T.wn_c_total}"><span><b>${wnQU(s.q, r.u)}</b><small>${s.noprice && !s.v ? T.wn_no_buy : wnShortSum(s.v)}</small></span></td></tr>`).join('')}</tbody></table>`;
}
// один склад: остаток, на сколько хватит, цены, сумма, продажи
function wnTableOne(rows, key) {
  const own = wnOwner(), st = key === 's', H = [[T.wn_c_left], [T.wn_c_days]].concat(own ? [[T.wn_buy]] : [], [[T.wn_sell]], own ? [[T.wn_c_sum1]] : [], st ? [] : [[T.wn_sold30]]);
  const td = (l, v, c) => `<td class="${c || ''}" data-l="${l}"><span>${v}</span></td>`;
  return `<table class="wn-tb"><thead><tr><th>${T.wn_c_name}</th>${H.map(x => `<th>${x[0]}</th>`).join('')}</tr></thead><tbody>${rows.map(({ r }) => { const c = r.cells[key];
    return `<tr>${wnName(r)}${td(T.wn_c_left, `<b>${wnQU(c.q, r.u)}</b>`, c.st)}${td(T.wn_c_days, wnDaysAt(r, key))}${own ? td(T.wn_buy, c.buy != null ? fmtNum(c.buy) : '—') : ''}${td(T.wn_sell, c.sell ? fmtNum(c.sell) : '—')}${own ? td(T.wn_c_sum1, c.v == null ? '—' : fmtNum(c.v)) : ''}${st ? '' : td(T.wn_sold30, wnQU(c.sold || 0, r.u))}</tr>`; }).join('')}</tbody></table>`;
}

// ---------- одна точка ----------
function wnVPlace(f) {
  const l = wnLoc(f.key), d = WN.d, st = l.kind === 'store', br = l.kind === 'branch', n = l.low + l.out, b = [], rv = l.revision;
  if (br && !l.on) return `<h2>${whhEsc(wnLocName(l))}</h2><div class="card">${T.wn_wh_off}</div>`;
  if (st) b.push(wnDo('fa-arrow-down', T.wn_p_carry, '', `wnStart('send', { from: 'm', to: 's' })`), wnDo('fa-arrow-up', T.wn_p_back, '', `wnStart('send', { from: 's', to: 'm' })`));
  else {
    if (br) b.push(wnDo('fa-truck', T.wn_p_to, '', `wnStart('send', { to: '${l.key}' })`), wnDo('fa-arrow-up', T.wn_p_from, '', `wnStart('send', { from: '${l.key}' })`));
    else b.push(wnDo('fa-truck', T.wn_do_send, '', `wnStart('send', { from: 'm' })`));
    b.push(wnDo('fa-arrow-down', T.wn_do_in, '', `wnStart('in', { to: '${l.key}' })`), wnDo('fa-clipboard-check', T.wn_do_count, '', `wnRev(${br ? l.id : 'null'})`));
    if (!br) b.push(wnDo('fa-trash-can', T.wn_do_wo, '', `wnStart('wo', { from: 'm' })`));
  }
  const rvT = !rv || st ? '' : rv.active ? T.wn_rv_now : rv.days == null ? T.wn_rv_never : wnT('rv_days', { d: wnPl(rv.days, 'days') });
  const sw = d.locations.length > 1 ? `<div class="wn-chips" role="group" aria-label="${T.wn_h_places}">${d.locations.map(x => `<button class="${x.key === l.key ? 'on' : ''}" aria-pressed="${x.key === l.key}" onclick="Object.assign(wnTop(), { key: '${x.key}', q: '', f: 'all', cat: 'all', shown: 50 }); wnRender()">${whhEsc(wnShort(x))}</button>`).join('')}</div>` : '';
  return `${sw}<div class="card"><div class="wn-ph"><i class="fa-solid ${wnIcon(l)}"></i><div><b>${whhEsc(wnLocName(l))}</b><small>${whhEsc(wnKind(l))}${rvT ? ` · ${T.wn_rv_last.toLowerCase()}: ${rvT}` : ''}</small></div></div>${wnStats(l)}${wnNeed(l)}${l.pending ? `<button class="wn-b w" onclick="wnTab('moves')"><span class="warn">${wnT('not_accepted', { g: wnGoods(l.pending.n) })}</span></button>` : ''}</div>
    <div class="wn-do sm">${b.join('')}</div><h3>${wnT('p_goods_at', { p: whhEsc(wnLocName(l)) })}</h3>${wnSearchBox(f)}${wnFilters(f)}<div id="wnList"></div>`;
}

// ---------- «Перемещения»: откуда, куда, что и приняли ли ----------
function wnVMoves() {
  const d = WN.d, own = wnOwner();
  return `<h2>${T.wn_m_title}</h2><div class="wn-sub">${T.wn_m_title_s}</div>${own ? `<button class="wn-b p w" onclick="wnStart('send')">${T.wn_m_send}</button>` : `<button class="wn-b p w" onclick="wnStart('ask')">${T.wn_do_ask}</button>`}
    ${own && d.requests.length ? `<h3>${T.wn_m_req}</h3><div class="card wn-l">${d.requests.map(r => wnLi({ ic: 'fa-hand', t: wnT('td_req', { shop: whhEsc(r.shop), g: wnGoods(r.lines.length) }), s: r.lines.map(l => `${whhEsc(l.name)} — ${wnQU(l.qty, l.unit)}`).join(', '), f: `wnOpenReq(${r.id})` })).join('')}</div>` : ''}<div id="wnRcs"><div class="card whh-skel" style="margin-top:14px"></div></div>`;
}
async function wnReceipts() {
  if (!WN.rcs) { const d = await whhGet('/api/wh/receipts'); if (!d.ok) { const e = wnEl('wnRcs'); if (e) e.innerHTML = `<div class="card">${whhEsc(whhErr(d))}</div>`; return; } WN.rcs = d.receipts; }
  const box = wnEl('wnRcs'); if (!box) return;
  const nm = (id, n) => { const l = wnLocById(id); return whhEsc(l && wnOwner() ? wnLocName(l) : n); };
  const row = r => `<button class="wn-li" onclick="whhOpenReceipt(${r.id})"><span class="m"><b>${nm(r.from_id, r.from_name)} → ${nm(r.to_id, r.to_name)}</b><small>${r.lines.slice(0, 4).map(l => `${whhEsc(l.name)} — ${wnQU(l.qty, l.unit)}`).join(', ')}${r.lines.length > 4 ? ' ' + wnT('and_more', { n: r.lines.length - 4 }) : ''}<br>${whhDate(r.created_at)}, ${whhTime(r.created_at)} · <span class="${r.status === 'pending' ? 'warn' : r.status === 'diff' ? 'bad' : ''}">${T['wn_m_' + r.status] || r.status}</span></small></span><i class="go fa-solid fa-chevron-right"></i></button>`;
  const sec = (t, L) => L.length ? `<h3>${t}: ${L.length}</h3><div class="card wn-l">${L.map(row).join('')}</div>` : '';
  const L = WN.rcs.slice().sort((a, b) => b.id - a.id);
  box.innerHTML = sec(T.wn_m_way, L.filter(r => r.status === 'pending')) + sec(T.wn_m_past, L.filter(r => r.status !== 'pending').slice(0, 30)) || `<div class="card mut" style="margin-top:14px">${T.wn_m_none}</div>`;
}

// ---------- один товар ----------
function wnVGood(f) {
  const r = wnRowBy(f.k), d = WN.d, own = wnOwner(), L = d.locations.filter(l => r.cells[l.key]), s = wnStat(r), main = r.cells.m, k = `{ only: '${r.k}' }`;
  const sum = x => L.reduce((a, l) => a + (r.cells[l.key][x] || 0), 0), kv = (a, v) => `<div class="wn-kv"><span>${a}</span><b>${v}</b></div>`;
  const uniq = x => { const v = [...new Set(L.map(l => r.cells[l.key][x]).filter(y => y != null))]; return !v.length ? '—' : v.length === 1 ? wnSum(v[0]) : fmtNum(Math.min(...v)) + ' – ' + wnSum(Math.max(...v)); };
  const acts = own ? [wnDo('fa-arrow-down', T.wn_do_in, '', `wnStart('in', ${k})`), d.locations.length > 1 && s.q > 0 ? wnDo('fa-truck', T.wn_do_send, '', `wnStart('send', ${k})`) : '', main ? wnDo('fa-cart-shopping', T.wn_do_order, '', `wnStart('order', ${k})`) : '', s.q > 0 ? wnDo('fa-trash-can', T.wn_do_wo, '', `wnStart('wo', ${k})`) : '']
    : [wnDo('fa-hand', T.wn_do_ask, '', `wnStart('ask', ${k})`), wnDo('fa-arrow-down', T.wn_do_in, '', `wnStart('in', ${k})`)];
  return `<h2>${whhEsc(r.n)}</h2><div class="wn-sub">${whhEsc(wnCat(r.c))}</div>
    <div class="card wn-sum"><span>${L.length > 1 ? T.wn_g_total : T.wn_g_now}</span><b>${wnQU(s.q, r.u)}</b><span>${own ? wnT('g_for', { v: wnSum(s.v) }) : wnDays(main)}</span></div>
    <div class="wn-do sm">${acts.join('')}</div>
    <h3>${L.length > 1 ? T.wn_h_places : T.wn_g_stock}</h3><div class="card wn-l">${L.map(l => { const c = r.cells[l.key];
      return `<div class="wn-li"><span class="m"><b>${whhEsc(wnLocName(l))}: ${wnQU(c.q, r.u)}</b><small>${wnDaysAt(r, l.key)}</small></span><button class="wn-b t" onclick="wnFix('${r.k}', '${l.key}')">${T.wn_fix}</button></div>`; }).join('')}</div>
    <h3>${T.wn_g_money}</h3><div class="card wn-l">${own ? kv(T.wn_buy, uniq('buy')) : ''}${kv(T.wn_sell, uniq('sell'))}${kv(T.wn_sold30, wnQU(sum('sold'), r.u))}${own ? kv(T.wn_k_profit, wnSum(sum('profit'))) : ''}</div>
    <div class="card wn-l">${wnLi({ ic: 'fa-clock-rotate-left', t: T.wn_history, s: T.wn_history_s, f: `wnHistory('${r.k}')` })}${main ? `<button class="wn-li" onclick="wnDel('${r.k}')"><i class="ic fa-solid fa-trash-can" style="color:var(--wn-red)"></i><span class="m"><b class="bad">${T.wh_delete_action}</b></span></button>` : ''}</div>`;
}
function wnDel(k) { const r = wnRowBy(k); return deleteProduct(r.cells.m.id, r.n, Object.keys(r.cells).some(x => x[0] === 'b') ? T.wn_del_main : null); }
// «Исправить»: количество и цены именно этой точки
async function wnFix(k, key) {
  const c = wnRowBy(k).cells[key], l = wnLoc(key), br = l.kind === 'branch' ? l.id : null;
  if (l.kind === 'store') { ST.products = WHCTX.own.products || []; return openStoreQty('count', c.id); }
  if (await wnBr(br)) openEditProductModal(br ? 'br' : 'own', c.id);
}
async function wnBr(br) {
  if (br && WHCTX.br.shopId !== br) await selectWhBranch(br);
  if (br && WHCTX.br.shopId !== br) { showMsg(T.whh_err_net, false); return false; }
  return true;
}
async function wnHistory(k) {
  const r = wnRowBy(k), items = WN.d.locations.filter(l => l.kind !== 'store' && r.cells[l.key]).map(l => l.id + ':' + r.cells[l.key].id), many = items.length > 1;
  whhOpenList(whhEsc(r.n), `<div class="mut">${T.stats_loading}</div>`);
  const d = await whhGet('/api/wh/net/history?items=' + items.join(','));
  whhOpenList(whhEsc(r.n), !d.ok ? whhEsc(wnErr(d)) : `<div class="wn">${d.events.length ? `<table class="whh-tbl wn-ev">${d.events.map(e => `<tr><td><b>${T['wn_ev_' + e.type] || e.type}</b>${e.other ? ' · ' + whhEsc(e.other) : ''}${e.plate ? ' · ' + whhEsc(e.plate) : ''}${e.order ? ' · №' + whhEsc(e.order) : ''}<br><small>${whhDate(e.ts)} ${whhTime(e.ts)}${many ? ' · ' + whhEsc(e.shop) : ''}${e.actor ? ' · ' + whhEsc(e.actor) : ''}</small></td><td class="${e.qty < 0 ? 'bad' : ''}">${e.qty > 0 ? '+' : ''}${wnQU(e.qty, r.u)}</td></tr>`).join('')}</table>` : `<p>${T.whh_nothing}</p>`}</div>`);
}

// ================= Дела: «куда → что и сколько → готово» =================
// t: in — пришёл товар, send — отправить, order — заказать, wo — списать, ask — филиал просит
function wnStart(t, o) {
  const d = WN.d, fl = WN.fl = Object.assign({ t, from: null, to: null, q: {}, pr: {}, only: null, reason: 'spill', note: '' }, o);
  fl.lock = !!fl.from;
  const pts = d.locations.filter(l => l.kind !== 'store' && l.on), only = fl.only && wnRowBy(fl.only), at = pts.filter(l => !only || only.cells[l.key]);
  if (t === 'in' && !fl.to && at.length === 1) fl.to = at[0].key;
  if (t === 'wo' && !fl.from) { const have = at.filter(l => !only || only.cells[l.key].q > 0); if (have.length === 1) fl.from = have[0].key; }
  if (t === 'ask' || t === 'order') fl.to = 'm';
  if (t === 'send' && !fl.to) { const L = wnToOpts(); if (L.length === 1) fl.to = L[0].key; }
  const ask = t === 'wo' ? !fl.from : !fl.to;
  if (!ask) wnPrep();
  wnGo('flow', { step: ask ? 'where' : 'pick' });
}
function wnStartMove(i) { const m = WN.d.moves[i]; wnStart('send', { from: wnLocById(m.from_id).key, to: wnLocById(m.to_id).key, fill: 1 }); }
// куда и откуда вообще можно: магазин пополняется только со своего склада
function wnToOpts() { const fl = WN.fl; const L = WN.d.locations.filter(l => l.on && l.key !== fl.from && (fl.from === 's' ? l.key === 'm' : l.key !== 's' || !fl.from || fl.from === 'm') && wnFromOpts(l.key).length); return L.filter(l => l.key !== 'm').concat(L.filter(l => l.key === 'm')); }  // на основной возвращают редко — он последний
function wnFromOpts(to) {
  const r = WN.fl.only && wnRowBy(WN.fl.only);
  return WN.d.locations.filter(l => l.on && l.key !== to && (to === 's' ? l.key === 'm' : l.key !== 's' || to === 'm') && (r ? r.cells[l.key] && r.cells[l.key].q > 0 : l.items > 0));
}
function wnWhere1(key) { const fl = WN.fl; if (fl.t === 'wo') fl.from = key; else fl.to = key; wnPrep(); wnGo('flow', { step: 'pick' }); }
function wnPrep() {
  const fl = WN.fl;
  if (fl.t === 'send') {
    const L = wnFromOpts(fl.to), pid = WN.d.moves.filter(m => wnLoc(fl.to) && m.to_id === wnLoc(fl.to).id && fl.to !== 's').map(m => wnLocById(m.from_id).key);
    if (!fl.lock || (fl.to === 's' && fl.from !== 'm')) if (!L.some(l => l.key === fl.from)) fl.from = (L.find(l => pid.includes(l.key)) || L.find(l => l.key === 'm') || L[0] || {}).key || null;
  }
  if (fl.fill) { wnFill(); fl.fill = 0; }
  else if (fl.only && !Object.keys(fl.q).length) { const r = wnRowBy(fl.only), a = wnAdv(r); if (a) fl.q[r.k] = a; }
}
// сколько советуем (посчитано на сервере: дающий сам не останется без товара)
function wnAdv(r) {
  const fl = WN.fl, d = WN.d;
  if (fl.t === 'order') { const o = r.cells.m && d.order.find(x => x.product_id === r.cells.m.id); return o ? o.qty : 0; }
  if (fl.t === 'ask') return ['out', 'low'].includes(r.cells.m.st) ? r.cells.m.ro || 0 : 0;
  if (fl.t !== 'send' || !r.cells[fl.from]) return 0;
  if (fl.to === 's') return r.cells.s ? r.cells.s.sug || 0 : 0;
  if (fl.from === 's') return 0;
  const a = wnLoc(fl.from).id, b = wnLoc(fl.to).id; let q = 0;
  d.moves.forEach(m => { if (m.from_id === a && m.to_id === b) m.lines.forEach(l => { if (l.product_id === r.cells[fl.from].id) q = l.qty; }); });
  return q;
}
function wnPlaceKey() { const t = WN.fl.t; return t === 'send' || t === 'wo' ? WN.fl.from : WN.fl.to; }
function wnFlowRows() {
  const fl = WN.fl, key = wnPlaceKey(), out = fl.t === 'send' || fl.t === 'wo';
  if (fl.only) return [wnRowBy(fl.only)].filter(r => r && r.cells[key]);
  return WN.d.goods.filter(r => r.cells[key] && (!out || r.cells[key].q > 0) && (fl.t !== 'send' || fl.to !== 's' || r.cells.s));
}
function wnFill() { wnFlowRows().forEach(r => { const a = wnAdv(r); if (a) WN.fl.q[r.k] = a; }); }
function wnMax(r) { const t = WN.fl.t; return t === 'send' || t === 'wo' ? r.cells[wnPlaceKey()].q : Infinity; }
const wnPicked = () => wnFlowRows().filter(r => WN.fl.q[r.k] > 0);

function wnVFlow(f) {
  const fl = WN.fl, d = WN.d;
  if (f.step === 'where') {
    const L = fl.t === 'send' ? wnToOpts() : d.locations.filter(l => l.kind !== 'store' && l.on && (!fl.only || (c => c && (fl.t !== 'wo' || c.q > 0))(wnRowBy(fl.only).cells[l.key])));
    const need = l => { const n = l.low + l.out; return fl.t === 'send' ? (n ? `<span class="warn">${wnT('n_low', { n })}</span>` : T.wn_w_ok) : wnGoods(l.items); };
    return `<h2>${T['wn_w_' + fl.t]}</h2><div class="card wn-l">${L.map(l => wnLi({ t: whhEsc(wnLocName(l)), s: need(l), f: `wnWhere1('${l.key}')` })).join('')}</div>`;
  }
  if (f.step === 'why') return `<h2>${T.wn_why}</h2><div class="card wn-l">${WHH_WO_REASONS.map(x => wnLi({ t: T['wo_r_' + x], f: `WN.fl.reason='${x}'; wnDoWo()` })).join('')}</div>`;
  let way = '';
  if (fl.t === 'send') { const L = wnFromOpts(fl.to);
    way = `<div class="card wn-way"><span>${T.wn_from}</span>${L.length > 1 && !fl.lock ? `<select aria-label="${T.wn_from}" onchange="WN.fl.from=this.value; WN.fl.q={}; wnRender()">${L.map(l => `<option value="${l.key}" ${l.key === fl.from ? 'selected' : ''}>${whhEsc(wnLocName(l))}</option>`).join('')}</select>` : `<b>${whhEsc(wnLocName(wnLoc(fl.from)))}</b>`}<span>${T.wn_to}</span><b>${whhEsc(wnLocName(wnLoc(fl.to)))}</b></div>`;
  } else if (d.locations.filter(l => l.kind !== 'store').length > 1 && fl.t !== 'order') way = `<div class="wn-sub">${whhEsc(wnLocName(wnLoc(wnPlaceKey())))}</div>`;
  return `<h2>${T['wn_p_' + fl.t]}</h2>${fl.t === 'order' ? `<div class="wn-sub">${T.wn_order_hint}</div>` : ''}${way}${fl.only ? '' : wnSearchBox(f)}<div id="wnList"></div>
    ${fl.t === 'ask' ? `<div class="field" style="margin-top:14px"><label for="wnNote">${T.wn_note}</label><input id="wnNote" maxlength="200" placeholder="${T.wn_note_ph}" value="${whhEsc(fl.note)}" oninput="WN.fl.note=this.value"></div>` : ''}<div id="wnDock"></div>`;
}
function wnFlowList(f) {
  const fl = WN.fl, box = wnEl('wnList'), all = wnFlowRows(), key = wnPlaceKey(), nm = (a, b) => a.n.localeCompare(b.n);
  const rows = f.pick ? all.filter(r => fl.q[r.k] > 0) : wnFindRows(f, all), adv = rows.filter(wnAdv).sort(nm), rest = rows.filter(r => !wnAdv(r)).sort(nm);
  const card = L => `<div class="card wn-l">${L.map(r => wnPk(r, key)).join('')}</div>`, left = adv.filter(r => !(fl.q[r.k] > 0)).length;
  let h = '';
  if (fl.only || f.pick) h = card(rows);
  else {
    if (adv.length) h += `<h3>${T['wn_adv_' + fl.t]}</h3>${left > 1 && !f.q ? `<button class="wn-b t w" style="margin-bottom:12px" onclick="wnFill(); wnList()">${wnT('adv_all', { g: wnGoods(adv.length) })}</button>` : ''}${card(adv)}`;
    const shown = rest.slice(0, f.shown);
    if (rest.length) h += (adv.length ? `<h3>${T.wn_rest}</h3>` : '') + card(shown) + (rest.length > shown.length ? `<button class="wn-b w" onclick="wnTop().shown+=100; wnList()">${wnT('show_more', { n: rest.length - shown.length })}</button>` : '');
  }
  if (!rows.length) h = `<div class="card mut" style="text-align:center; padding:28px 16px;">${f.q ? T.wn_nothing : fl.t === 'send' || fl.t === 'wo' ? T.wn_empty_here : T.wn_none}</div>`;
  if (fl.only) h += `<button class="wn-b t w" onclick="WN.fl.only=null; wnRender()">${T.wn_add_more}</button>`;
  else if (fl.t === 'in' && key === 'm' && !f.pick) h += `<button class="wn-b t w" onclick="openAddProductModal()">${T.wn_not_in_list}</button>`;
  box.innerHTML = h; wnDock();
}
function wnPk(r, key) {
  const fl = WN.fl, c = r.cells[key], q = fl.q[r.k] || '', a = wnAdv(r), to = fl.t === 'send' && r.cells[fl.to], over = q > wnMax(r);
  const sub = fl.t === 'send' ? `${whhEsc(wnShort(wnLoc(key)))} ${wnQU(c.q, r.u)} · ${whhEsc(wnShort(wnLoc(fl.to)))} ${to ? wnQU(to.q, r.u) : T.wn_no_there}` : fl.t === 'in' || fl.t === 'wo' ? `${T.wn_g_now} ${wnQU(c.q, r.u)}` : `${T.wn_g_now} ${wnQU(c.q + (r.cells.s ? r.cells.s.q : 0), r.u)} · ${wnDays(c)}`;
  const i = `'${r.k}'`;
  return `<div class="wn-pk ${q ? 'on' : ''} ${over ? 'over' : ''}" data-k="${r.k}"><div class="t"><div class="m"><b>${whhEsc(r.n)}</b><small>${sub}</small></div>
    <div class="wn-st"><button aria-label="${T.wn_minus}" onclick="wnStep(${i}, -1)">−</button><input inputmode="decimal" aria-label="${whhEsc(r.n)}, ${whhU(r.u)}" placeholder="0" value="${q}" oninput="wnSetQ(${i}, this.value)"><button aria-label="${T.wn_plus}" onclick="wnStep(${i}, 1)">+</button></div></div>
    <div class="x">${wnPkX(r, a, q, over)}</div></div>`;
}
function wnPkX(r, a, q, over) {
  const fl = WN.fl, i = `'${r.k}'`;
  if (over) return `<small class="bad">${wnT('only', { q: wnQU(wnMax(r), r.u) })}</small>`;
  if (a && !q) return `<button class="wn-adv" onclick="wnSetQ(${i}, ${a}, 1)">${wnT('adv', { q: wnQU(a, r.u) })}</button>`;
  if (fl.t === 'in' && q && wnOwner()) return `<div class="wn-pr"><span>${wnT('buy_for', { u: whhU(r.u) })}</span><input inputmode="numeric" aria-label="${T.wn_buy}" placeholder="${r.cells[fl.to].buy != null ? fmtNum(r.cells[fl.to].buy) : T.wn_buy_ph}" value="${fl.pr[r.k] || ''}" oninput="WN.fl.pr['${r.k}']=this.value"><button class="wn-adv" onclick="wnOldIn(${i})">${T.wn_in_pack}</button></div>`;
  return '';
}
function wnSetQ(k, v, draw) {
  const fl = WN.fl, r = wnRowBy(k), q = wnNum(v), was = fl.q[k] > 0, wasOver = fl.q[k] > wnMax(r);
  if (q) fl.q[k] = q; else delete fl.q[k];
  const el = [...document.querySelectorAll('#wnList .wn-pk')].find(x => x.dataset.k === k), over = q > wnMax(r);
  if (el) {
    el.classList.toggle('on', !!q); el.classList.toggle('over', over);
    if (draw) el.querySelector('.wn-st input').value = q || '';
    if (draw || was !== !!q || wasOver !== over) el.querySelector('.x').innerHTML = wnPkX(r, wnAdv(r), q, over);
  }
  wnDock();
}
function wnStep(k, n) { wnSetQ(k, Math.max(0, (WN.fl.q[k] || 0) + n), 1); }
// бочки, канистры, цена в долларах — прежнее подробное окно прихода
async function wnOldIn(k) { const r = wnRowBy(k), l = wnLoc(WN.fl.to), br = l.kind === 'branch' ? l.id : null; if (await wnBr(br)) { delete WN.fl.q[k]; wnList(); openRestockModal(r.cells[l.key].id, r.n, br); } }
function wnDock() {
  const el = wnEl('wnDock'); if (!el || !WN.fl) return;
  const fl = WN.fl, f = wnTop(), n = wnPicked().length;
  if (!n && !(fl.t === 'ask' && fl.note.trim())) { el.innerHTML = ''; if (f.pick) { f.pick = 0; wnList(); } return; }
  el.innerHTML = `<div class="wn-dock">${!fl.only && n ? `<button class="wn-adv" style="width:100%; text-align:center" onclick="wnTop().pick=wnTop().pick ? 0 : 1; wnList(); window.scrollTo(0, 0)">${f.pick ? T.wn_pick_all : T.wn_pick_mine}</button>` : ''}<button class="wn-b p w" id="wnGoBtn" ${WN.sending ? 'disabled' : ''} onclick="wnSubmit()">${wnT('go_' + fl.t, { g: wnGoods(n) })}</button></div>`;
}
async function wnSubmit() {
  const fl = WN.fl, rows = wnPicked(), key = wnPlaceKey();
  if (WN.sending) return;
  if (rows.some(r => fl.q[r.k] > wnMax(r))) { showMsg(T.wn_err_over, false); return; }
  if (fl.t === 'wo') { wnGo('flow', { step: 'why' }); return; }
  WN.sending = true; wnDock();
  try {
    if (fl.t === 'send') await wnDoSend(rows, key);
    else if (fl.t === 'in') await wnEach(rows, async r => { const l = wnLoc(key), c = r.cells[key], p = wnNum(fl.pr[r.k]);
      return whhPost(l.kind === 'branch' ? `/api/branches/${l.id}/products/${c.id}/restock` : `/api/products/${c.id}/restock`, { quantity: fl.q[r.k], purchase_price: p ? Math.round(p) : null }); }, n => wnT('ok_in', { g: wnGoods(n), p: wnLocName(wnLoc(key)) }), '');
    else if (fl.t === 'order') { if (await whhDraftOrders(rows.map(r => ({ product_id: r.cells.m.id, qty: fl.q[r.k] })))) { WN.st = [{ s: 'home' }]; WN.fl = null; } }
    else if (fl.t === 'ask') { const d = await whhPost('/api/wh/requests', { lines: rows.map(r => ({ product_id: r.cells.m.id, qty: fl.q[r.k] })), note: fl.note });
      if (d.ok) wnFinish(T.wn_req_sent, T.wn_req_sent_s); else showMsg(wnErr(d), false); }
  } finally { WN.sending = false; wnDock(); }
}
async function wnDoSend(rows, key) {
  const fl = WN.fl, a = wnLoc(key), b = wnLoc(fl.to), st = key === 's' || fl.to === 's';
  const d = st ? await whhPost('/api/store/move', { back: key === 's', lines: rows.map(r => ({ product_id: r.cells[key].id, qty: fl.q[r.k] })) })
    : await whhPost('/api/wh/net/send', { moves: [{ from_shop_id: a.id, to_shop_id: b.id, lines: rows.map(r => ({ product_id: r.cells[key].id, quantity: fl.q[r.k] })) }], request_id: null });
  if (!d.ok) { showMsg(wnErr(d), false); wnLoad(true); return; }
  wnFinish(wnT('ok_send', { g: wnGoods(rows.length), p: wnLocName(b) }), st ? '' : T.wn_ok_send_s);
}
async function wnDoWo() {
  if (WN.sending) return;
  WN.sending = true;
  const fl = WN.fl, l = wnLoc(fl.from), rows = wnPicked();
  try { await wnEach(rows, r => whhPost('/api/wh/writeoff', { shop: l.kind === 'branch' ? l.id : null, product_id: r.cells[l.key].id, qty: fl.q[r.k], reason: fl.reason, note: '' }), n => wnT('ok_wo', { g: wnGoods(n) }), T.wn_ok_wo_s); } finally { WN.sending = false; }
}
// по одному товару: что прошло — убираем из списка, чтобы повтор не записал его второй раз
async function wnEach(rows, post, title, sub) {
  let n = 0;
  for (const r of rows) {
    const d = await post(r);
    if (!d.ok) { showMsg(`${r.n}: ${wnErr(d)}${n ? '. ' + wnT('part', { g: wnGoods(n) }) : ''}`, false); if (wnTop().step === 'why') wnBack(); else wnList(); if (n) loadWarehouse(); return; }
    delete WN.fl.q[r.k]; n++;
  }
  wnFinish(title(n), sub);
}
function wnFinish(t, s) { const again = WN.fl && WN.fl.t; WN.fl = null; WN.st = [{ s: 'home' }, { s: 'done', t, sub: s, again }]; WH.net = null; wnRender(); window.scrollTo(0, 0); whhNoticeLoad(); loadWarehouse(); }
function wnVDone(f) { return `<div class="card wn-done"><i class="fa-solid fa-circle-check"></i><h2>${whhEsc(f.t)}</h2><p>${whhEsc(f.sub || '')}</p><button class="wn-b p w" onclick="wnHome()">${T.wn_to_home}</button>${f.again ? `<button class="wn-b w" onclick="WN.st=[{ s: 'home' }]; wnStart('${f.again}')">${T.wn_again}</button>` : ''}</div>`; }

// отмеченные товары → черновики заказов, по одному на поставщика, с теми же количествами
async function whhDraftOrders(lines) {
  if (!lines.length) { showMsg(T.whs_purchase_pick, false); return false; }
  const d = await whhPost('/api/wh/net/order', { lines });
  if (!d.ok) { showMsg(wnErr(d), false); return false; }
  showTab('suppliers');
  if (typeof loadOrders === 'function') loadOrders();
  if (d.ids.length === 1) openOrder(d.ids[0]); else showMsg(wnT('orders_made', { n: d.ids.length }), true);
  return true;
}

// ---------- заявка филиала: собрать и отправить ----------
async function wnOpenReq(id) {
  if (CURRENT_TAB !== 'warehouse') showTab('warehouse');
  whhSeg('net'); if (WN.busy) await WN.busy; if (!WN.d) return;
  if (!WN.d.requests.some(r => r.id === id)) await wnLoad(true);
  WN.fl = null; WN.st = [{ s: 'home' }]; wnGo('req', { id });
}
function wnVReq(f) {
  const r = WN.d.requests.find(x => x.id === f.id);
  if (!r) return `<div class="card">${T.wn_err_request_closed}</div>`;
  const st = WN.rq[r.id] || (WN.rq[r.id] = Object.fromEntries(r.lines.map(l => [l.id, l.give || 0])));
  return `<h2>${whhEsc(r.shop)}</h2><div class="wn-sub">${wnT('asked_at', { g: wnGoods(r.lines.length), t: whhDate(r.created_at) + ' ' + whhTime(r.created_at) })}</div>${r.note ? `<div class="card">«${whhEsc(r.note)}»</div>` : ''}
    <div class="card wn-l">${r.lines.map(l => `<div class="wn-pk ${st[l.id] ? 'on' : ''}" id="wnR${l.id}"><div class="t"><div class="m"><b>${whhEsc(l.name)}</b><small>${wnT('asks', { q: wnQU(l.qty, l.unit) })}<br>${l.from_id ? `${whhEsc(l.from_id === WN.d.head ? T.wn_main : l.from)}: ${wnQU(l.from_qty, l.unit)}${l.give ? '' : `<br><span class="warn">${T.wn_no_spare}</span>`}` : `<span class="bad">${T.wn_nowhere}</span>`}</small></div>
      ${l.from_id ? `<div class="wn-st"><button aria-label="${T.wn_minus}" onclick="wnReqQ(${r.id}, ${l.id}, wnNum(WN.rq[${r.id}][${l.id}]) - 1, 1)">−</button><input inputmode="decimal" aria-label="${whhEsc(l.name)}" placeholder="0" value="${st[l.id] || ''}" oninput="wnReqQ(${r.id}, ${l.id}, this.value)"><button aria-label="${T.wn_plus}" onclick="wnReqQ(${r.id}, ${l.id}, wnNum(WN.rq[${r.id}][${l.id}]) + 1, 1)">+</button></div>` : ''}</div></div>`).join('')}</div>
    <button class="wn-b p w" onclick="wnReqSend(${r.id}, this)">${T.wn_send}</button><button class="wn-b r w" onclick="wnReqClose(${r.id})">${T.wn_decline}</button>`;
}
function wnReqQ(id, lid, v, draw) {
  const q = wnNum(v), l = WN.d.requests.find(x => x.id === id).lines.find(x => x.id === lid), el = wnEl('wnR' + lid);
  WN.rq[id][lid] = q; el.classList.toggle('on', q > 0); el.classList.toggle('over', q > l.from_qty);
  if (draw) el.querySelector('input').value = q || '';
}
async function wnReqSend(id, btn) {
  const r = WN.d.requests.find(x => x.id === id), by = {}; let n = 0;
  if (r.lines.some(l => WN.rq[id][l.id] > l.from_qty)) { showMsg(T.wn_err_over, false); return; }
  r.lines.forEach(l => { const q = wnNum(WN.rq[id][l.id]); if (q && l.from_id) { n++; (by[l.from_id] || (by[l.from_id] = [])).push({ product_id: l.from_pid, quantity: q }); } });
  if (!n) { showMsg(T.wn_err_empty, false); return; }
  btn.disabled = true;
  const d = await whhPost('/api/wh/net/send', { moves: Object.entries(by).map(([s, lines]) => ({ from_shop_id: +s, to_shop_id: r.shop_id, lines })), request_id: id });
  if (!d.ok) { btn.disabled = false; showMsg(wnErr(d), false); wnLoad(true); return; }
  wnFinish(wnT('ok_send', { g: wnGoods(n), p: r.shop }), T.wn_ok_send_s);
}
async function wnReqClose(id) {
  if (!confirm(wnOwner() ? T.wn_decline_q : T.wn_cancel_q)) return;
  const d = await whhPost(`/api/wh/requests/${id}/close`);
  if (!d.ok) showMsg(wnErr(d), false); else if (wnTop().s === 'req') wnBack();
  whhNoticeLoad(); wnLoad(true);
}

// ---------- филиал: что с моей заявкой ----------
function wnAskState() {
  const r = (WN.d.requests || []).find(x => x.status === 'new'), low = WN.d.goods.filter(g => g.cells.m.ro > 0 && ['out', 'low'].includes(g.cells.m.st)).length;
  if (r) return `<div class="card"><b style="font-size:16.5px">${wnT('req_wait', { g: wnGoods(r.lines.length) })}</b><br><small>${whhDate(r.created_at)} ${whhTime(r.created_at)}${r.note ? ' · «' + whhEsc(r.note) + '»' : ''}</small><div style="display:flex; gap:10px; margin-top:12px; flex-wrap:wrap"><button class="wn-b t" onclick="wnReqEdit()">${T.wn_edit}</button><button class="wn-b r" onclick="wnReqClose(${r.id})">${T.wn_cancel}</button></div></div>`;
  const last = (WN.d.requests || [])[0]; let h = '';
  // что просили, но не получили (совсем или частично) — иначе позиции пропадают молча
  const miss = last && last.status === 'done' ? last.lines.filter(l => (l.sent_qty || 0) < l.qty - 1e-9) : [];
  const missT = miss.map(l => `${whhEsc(l.name)} — ${wnQU(Math.round((l.qty - (l.sent_qty || 0)) * 1000) / 1000, l.unit)}`).join('; ');
  if (last && last.status !== 'cancelled') h += `<div class="card">${wnT(last.status === 'done' ? 'req_done' : 'req_declined', { t: whhDate(last.closed_at) })}${missT ? `<br><b class="warn">${T.wn_req_miss}</b> ${missT}` : ''}</div>`;
  if (low) return h + `<div class="card wn-l"><div class="wn-li"><span class="m"><b>${wnT('td_order', { g: wnGoods(low) })}</b><small>${T.wn_td_ask_s}</small></span><button class="wn-b p" onclick="wnStart('ask', { fill: 1 })">${T.wn_a_ask}</button></div></div>`;
  return h || `<div class="card wn-ok"><i class="fa-solid fa-circle-check"></i> ${T.wn_td_none}</div>`;
}
function wnReqEdit() {
  const r = WN.d.requests.find(x => x.status === 'new'), q = {};
  r.lines.forEach(l => { const g = wnRowByPid(l.product_id); if (g) q[g.k] = l.qty; });
  wnStart('ask', { q, note: r.note || '' });
}

// после любого прихода, правки, списания, отправки старый код зовёт loadWarehouse() — обновляем и новый экран
if (WH_V2 && !IS_EMPLOYEE && typeof loadWarehouse === 'function') {
  const _lw = loadWarehouse;
  loadWarehouse = function () { const p = _lw.apply(this, arguments); if (WHH.seg === 'net') wnLoad(true); else { WN.seq++; WN.busy = null; WN.d = null; } return p; };
}
</script>"""
