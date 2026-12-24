r"""
Новый «Склад» — интерфейс: вкладка «Склад» (сколько товара, на какую сумму и
где лежит — все точки в одной строке) и вкладка «Филиалы» (заявки, готовые
перемещения, сравнение точек, приёмки). Данные — /api/wh/net (wh_net.py).
Включается переключателем warehouse_v2; без него работает прежний вид.
Вставляется в панель в webapp.py. Текст проходит через Jinja, поэтому в JS и
CSS нет «{{», «{%» и «{#» (после «{» всегда пробел), кроме самих вставок.
"""

VIEWS_HTML = r"""
{% if wh_v2 %}
<div id="wnView" class="whh-view wn" style="display:none;"><div class="card whh-skel"></div></div>
{% if not is_branch %}<div id="wnBrView" class="whh-view wn" style="display:none;"><div class="card whh-skel"></div></div>{% endif %}
{% endif %}
"""

CSS = r"""<style>
/* hsl(): тема перекрашивает hex- и rgb-цвета в яркие системные, а мелкому тексту нужен контраст */
.wn { --wn-line:rgba(120,120,128,.22); --wn-fill:rgba(120,120,128,.12); --wn-mut:#636368; --wn-blue:#0066D6; --wn-red:hsl(352 100% 37%); --wn-org:hsl(29 100% 28%); --wn-grn:hsl(135 62% 27%);
  font-variant-numeric:tabular-nums; }
html.gl .wn { --wn-mut:#A9A9B0; --wn-blue:#6CB4FF; --wn-red:hsl(4 100% 76%); --wn-org:hsl(34 100% 68%); --wn-grn:hsl(136 59% 60%); }
.wn button { font-family:inherit; }
.wn button:focus-visible, .wn select:focus-visible { outline:3px solid var(--wn-blue); outline-offset:2px; }
.wn small, .wn .mut { color:var(--wn-mut); font-size:13px; }
.wn-bar { display:flex; gap:8px; margin-bottom:10px; align-items:stretch; }
.wn-bar .wh-search { flex:1; min-width:0; margin:0; }
.wn-ib { flex:none; width:46px; min-height:46px; border:0; border-radius:12px; background:var(--card, #fff); color:var(--wn-blue); font-size:18px; cursor:pointer; }
.wn-ib.p { background:#0066D6; color:#fff; }
.wn-strip { display:flex; gap:8px; overflow-x:auto; padding:2px 2px 10px; margin:0 -2px; scrollbar-width:none; }
.wn-strip::-webkit-scrollbar { display:none; }
.wn-chip { flex:none; border:0; min-height:40px; padding:0 14px; border-radius:20px; background:var(--card, #fff); color:var(--text); font-size:14px; font-weight:600; cursor:pointer; white-space:nowrap; }
.wn-chip i.n { font-style:normal; font-weight:500; color:var(--wn-mut); margin-left:5px; }
.wn-chip.on { background:#0066D6; color:#fff; } .wn-chip.on i.n { color:#fff; }
.wn-chip > i.fa-solid { color:var(--wn-blue); margin-right:6px; } .wn-chip.on > i.fa-solid { color:#fff; }
.wn-loc { flex:none; min-width:136px; border:2px solid transparent; text-align:left; border-radius:16px; background:var(--card, #fff); color:var(--text); padding:10px 12px; cursor:pointer; line-height:1.3; }
.wn-loc.on { border-color:#0066D6; }
.wn-loc span { display:block; font-size:13px; color:var(--wn-mut); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:190px; }
.wn-loc b { display:block; font-size:18px; letter-spacing:-.02em; white-space:nowrap; }
.wn-loc em { font-style:normal; color:var(--wn-red); font-weight:600; }
.wn-kp { display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:14px 12px; }
.wn .card.wn-tight { padding:13px 16px; }
.wn-kp b { display:block; font-size:20px; line-height:1.15; letter-spacing:-.02em; }
.wn-kp span { display:block; font-size:13px; color:var(--wn-mut); line-height:1.3; margin-top:2px; }
.wn-todo summary { cursor:pointer; font-weight:700; font-size:16px; display:flex; align-items:center; gap:10px; list-style:none; min-height:28px; }
.wn-todo summary::-webkit-details-marker { display:none; }
.wn-todo summary i.fa-chevron-down { margin-left:auto; color:var(--wn-mut); font-size:13px; transition:transform .2s; }
.wn-todo[open] summary i.fa-chevron-down { transform:rotate(180deg); }
.wn-n { background:#C4001A; color:#fff; border-radius:11px; padding:1px 8px; font-size:13px; font-style:normal; }
.wn-tools { display:flex; gap:8px; align-items:center; justify-content:space-between; margin-bottom:4px; flex-wrap:wrap; }
.wn-tools select { width:auto; max-width:48%; min-height:40px; padding-top:6px; padding-bottom:6px; font-size:14px; margin:0; }
.wn-row + .wn-row { border-top:1px solid var(--wn-line); }
.wn-top { all:unset; box-sizing:border-box; cursor:pointer; width:100%; padding:11px 0; display:grid; grid-template-columns:minmax(0,1fr); gap:8px 16px; align-items:center; }
.wn-top:focus-visible { outline:3px solid var(--wn-blue); outline-offset:-2px; border-radius:8px; }
.wn-h { display:flex; gap:12px; align-items:flex-start; justify-content:space-between; }
.wn-h > div { min-width:0; } .wn-h b { font-size:15.5px; line-height:1.3; display:block; }
.wn-h .s { flex:none; text-align:right; } .wn-h .s b { white-space:nowrap; }
.wn-qs { display:grid; grid-auto-flow:column; grid-auto-columns:minmax(66px,1fr); gap:6px; overflow-x:auto; scrollbar-width:none; }
.wn-c { border-radius:10px; padding:5px 6px; text-align:center; background:var(--wn-fill); line-height:1.2; min-width:0; }
.wn-c i { display:block; font-style:normal; font-size:11.5px; color:var(--wn-mut); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.wn-c b { font-size:15.5px; } .wn-c u { text-decoration:none; font-size:11.5px; display:block; }
.wn-c.out { background:rgba(255,59,48,.14); } .wn-c.out b, .wn-c.out u { color:var(--wn-red); }
.wn-c.low { background:rgba(255,149,0,.17); } .wn-c.low b, .wn-c.low u { color:var(--wn-org); }
.wn-c.dead { background:none; box-shadow:inset 0 0 0 1px var(--wn-line); }
.wn-c.none b, .wn-c.no b { color:var(--wn-mut); font-weight:500; }
.wn-c.on { box-shadow:inset 0 0 0 2px #0066D6; }
.wn-c input { width:100% !important; min-width:0; height:38px !important; min-height:0 !important; padding:0 2px !important; margin:4px 0 0 !important; text-align:center; font-size:16px !important; font-weight:700; border-radius:8px !important; }
.wn-c input.over { box-shadow:0 0 0 2px #C4001A !important; }
.wn-more { padding:2px 0 16px; }
.wn-pl { padding:11px 0; border-top:1px solid var(--wn-line); }
.wn-pl .wn-h b { font-size:15px; }
.wn-pl p { margin:3px 0 0; font-size:13.5px; color:var(--wn-mut); line-height:1.45; }
.wn-pl p b { color:var(--text); font-weight:600; }
.wn-pl p .r { color:var(--wn-red); font-weight:600; }
.wn-acts { display:flex; gap:8px; flex-wrap:wrap; margin-top:9px; }
.wn-b { border:0; min-height:40px; padding:0 14px; border-radius:11px; background:var(--wn-fill); color:var(--text); font-size:14px; font-weight:600; cursor:pointer; }
.wn-b.p { background:#0066D6; color:#fff; } .wn-b.t { color:var(--wn-blue); } .wn-b.r { color:var(--wn-red); }
.wn-b:disabled { opacity:.5; cursor:default; } .wn-b.w { width:100%; min-height:46px; font-size:15.5px; }
.wn-mv { display:grid; grid-template-columns:1fr 1fr 84px; gap:8px; align-items:end; margin-top:12px; padding:12px; border-radius:14px; background:var(--wn-fill); }
.wn-mv label { display:block; font-size:13px; color:var(--wn-mut); margin:0 0 4px; }
.wn-mv select, .wn-mv input { width:100%; min-height:44px; margin:0; font-size:16px; padding-left:10px; }
.wn-mv .wn-b { grid-column:1 / -1; }
.wn-ln { display:flex; align-items:center; gap:10px; padding:9px 0; border-top:1px solid var(--wn-line); }
.wn-ln > div { flex:1; min-width:0; } .wn-ln b { font-size:15px; display:block; line-height:1.3; }
.wn-ln input { flex:none; width:78px !important; min-height:42px; margin:0; text-align:center; font-size:16px; font-weight:700; padding:0 6px !important; }
.wn-ln input.over { box-shadow:0 0 0 2px #C4001A !important; } .wn-ln > span { flex:none; min-width:20px; color:var(--wn-mut); font-size:13px; }
.wn h3 { font-size:18px; margin:0; letter-spacing:-.015em; } .wn-hh { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; margin:20px 0 10px; }
.wn-cmp { width:100%; border-collapse:collapse; font-size:14.5px; }
.wn-cmp th { text-align:right; font-weight:500; color:var(--wn-mut); font-size:13px; padding:4px 8px 8px; vertical-align:bottom; background:none !important; }
.wn-cmp td { text-align:right; padding:12px 8px; border-top:1px solid var(--wn-line); white-space:nowrap; vertical-align:top; }
.wn-cmp th:first-child, .wn-cmp td:first-child { text-align:left; padding-left:0; white-space:normal; } .wn-cmp th:last-child, .wn-cmp td:last-child { padding-right:0; }
.wn-cmp td small { display:block; } .wn-cmp .r { color:var(--wn-red); font-weight:600; }
.wn-share { display:block; height:6px; border-radius:3px; background:var(--wn-fill); margin-top:6px; min-width:90px; } .wn-share i { display:block; height:6px; border-radius:3px; background:#0066D6; }
.wn #wnDock { position:sticky; bottom:12px; z-index:20; } .wn #wnDock:not(:empty) { margin-top:12px; }
.wn-dock { background:#1D1D1F; color:#fff; border-radius:18px; padding:12px 14px; display:flex; gap:10px; align-items:center; justify-content:space-between; flex-wrap:wrap; box-shadow:0 8px 28px rgba(0,0,0,.28); }
html.gl .wn-dock { background:#3A3A3C; }
.wn-dock > div:first-child { flex:1 1 150px; font-size:14.5px; line-height:1.35; } .wn-dock b { display:block; font-size:16px; }
.wn-dock .wn-acts { margin:0; } .wn-dock .wn-b { background:rgba(255,255,255,.18); color:#fff; } .wn-dock .wn-b.p { background:#0A7AFF; }
.wn-st { padding:12px 14px; border-radius:16px; background:var(--card, #fff); margin-bottom:12px; font-size:14.5px; line-height:1.4; }
.wn-ev td { font-size:13.5px; }
.whh-seg button { position:relative; }
@media (max-width:420px) { .whh-seg .wn-n { position:absolute; top:3px; right:calc(50% - 26px); font-size:11px; padding:0 6px; } }
@media (max-width:899px) { .wn #wnDock { bottom:calc(84px + env(safe-area-inset-bottom, 0px)); } }
@media (max-width:640px) {
  .wn-kp { gap:12px 10px; } .wn-kp b { font-size:16.5px; white-space:nowrap; } .wn-kp span { font-size:12.5px; }
  .wn-cmp, .wn-cmp tbody { display:block; } .wn-cmp thead { display:none; }
  .wn-cmp tr { display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:10px 8px; padding:14px 0; border-top:1px solid var(--wn-line); } .wn-cmp tr:first-child { border:0; padding-top:0; }
  .wn .wn-cmp tr td { display:block; border:0 !important; padding:0 !important; text-align:left; white-space:normal; }
  .wn-cmp td:first-child { grid-column:1 / -1; } .wn-cmp tr.act { border:0; padding-top:0; } .wn-cmp td[data-l]:before { content:attr(data-l); display:block; font-size:12px; color:var(--wn-mut); }
}
@media (min-width:900px) { .wn #wnDock { margin-right:190px; } .wn-cmp tr.act td { border-top:0 !important; padding-top:0; }
 .wn-top.net { grid-template-columns:minmax(0,1fr) minmax(0,1.15fr); } .wn-mv { grid-template-columns:1fr 1fr 100px auto; } .wn-mv .wn-b { grid-column:auto; min-height:44px; } }
@media (prefers-reduced-motion:reduce) { .wn-todo summary i { transition:none; } }
</style>"""

JS = r"""<script>
// ================= Новый «Склад»: товары всех точек + «Филиалы» =================
const WH_V2 = {{ 'true' if wh_v2 else 'false' }};
const WN = { d: null, seq: 0, busy: null, loc: 'all', lens: 'all', q: '', cat: 'all', sort: 'urgent', open: null, shown: 60,
  menu: false, todo: false, bulk: false, ship: {}, cart: {}, mv: {}, rq: {}, rt: {}, rtOpen: {}, rcs: null, sending: false };
const WN_TR = { 'а':'a','б':'b','в':'v','г':'g','д':'d','е':'e','ё':'e','ж':'j','з':'z','и':'i','й':'i','к':'k','л':'l','м':'m','н':'n','о':'o','п':'p','р':'r','с':'s','т':'t','у':'u','ф':'f','х':'h','ц':'s','ч':'ch','ш':'sh','щ':'sh','ъ':'','ы':'i','ь':'','э':'e','ю':'yu','я':'ya','ў':'o','қ':'q','ғ':'g','ҳ':'h' };
// «5в30» = «5W-30», «мобил» = «MOBIL»: ищем без знаков и без разницы кириллица / латиница
function wnNorm(s) { return String(s || '').toLowerCase().replace(/[а-яёўқғҳ]/g, c => WN_TR[c] == null ? c : WN_TR[c]).replace(/x/g, 'ks').replace(/w/g, 'v').replace(/y/g, 'i').replace(/c(?!h)/g, 'k').replace(/[^a-z0-9]/g, ''); }
const wnEl = id => document.getElementById(id);
const wnT = (k, o) => Object.entries(o || {}).reduce((s, e) => s.split('{' + e[0] + '}').join(e[1]), T['wn_' + k] || k);
const wnQU = (q, u) => whhQ(q) + ' ' + whhU(u);
const wnSum = v => v == null ? '—' : fmtNum(Math.round(v)) + ' ' + T.currency;
const wnUsd = v => USD_RATE > 0 && v ? '≈ ' + fmtUsdShort(Math.round(v / USD_RATE)) : '';
const wnNum = v => { const n = parseFloat(String(v).replace(',', '.')); return n > 0 && isFinite(n) ? Math.round(n * 1000) / 1000 : 0; };
const wnOwner = () => WN.d && WN.d.role === 'owner';
function wnLocName(l) { return l.kind === 'store' ? T.st_tab : (l.kind === 'main' ? (WN.d.has_branches || WN.d.store_on ? T.whh_loc_main : T.whh_loc_my) : l.name); }
// короткое имя для узкой клетки: «Филиал Чиланзар» → «Чиланзар»
function wnShort(l) { return l.kind === 'store' ? T.wn_sh_store : l.kind === 'main' ? T.wn_sh_main : (l.name.replace(/^(филиал|filial)\s+/i, '') || l.name); }
function wnLoc(key) { return WN.d.locations.find(l => l.key === key); }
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
    if (!d.ok) { const v = wnEl('wnView'); if (v && !WN.d) v.innerHTML = `<div class="card">${whhEsc(whhErr(d))}</div><button class="wn-b p" onclick="wnLoad(true)">${T.wn_retry}</button>`; else showMsg(whhErr(d), false); return; }
    WN.d = d;
    d.goods.forEach(r => { r.z = wnNorm(r.n + ' ' + wnCat(r.c)); });
    WN.moveIds = new Set(); d.moves.forEach(m => m.lines.forEach(l => WN.moveIds.add(l.product_id)));
    if (WN.loc !== 'all' && !wnLoc(WN.loc)) WN.loc = 'all';
    WN.rq = {}; WN.rt = {};
    if (wnOwner()) WHH.hub = d;
    const tab = document.querySelector('#whhSeg [data-s="br"]');
    if (tab) { tab.style.display = d.has_branches ? '' : 'none'; const n = d.requests.length; const b = tab.querySelector('.wn-n'); if (b) { b.textContent = n; b.style.display = n ? '' : 'none'; } }
    wnRender();
  });
  return WN.busy;
}
function wnRender() { if (!WN.d) return; if (WHH.seg === 'br') wnRenderBr(); else if (WHH.seg === 'net') wnRenderNet(); }
function wnShow() { if (WN.d) wnRender(); wnLoad(); }
function wnGoto(key, lens) { WN.loc = key || 'all'; WN.lens = lens || 'all'; WN.open = null; WN.shown = 60; whhSeg('net'); window.scrollTo({ top: 0, behavior: 'smooth' }); }

// ---------- отбор ----------
function wnCells(r, loc) { loc = loc || WN.loc; return loc === 'all' ? Object.values(r.cells) : (r.cells[loc] ? [r.cells[loc]] : []); }
function wnStat(r, loc) {
  loc = loc || WN.loc;
  const cs = wnCells(r, loc), s = { q: 0, v: 0, profit: 0, st: 'ok', noprice: false };
  // по всей сети магазин отдельно не судим: он пополняется со своего же основного склада
  const judge = loc === 'all' && r.cells.s ? cs.filter(c => c !== r.cells.s) : cs, has = x => judge.some(c => c.st === x);
  cs.forEach(c => { s.q += c.q; s.v += c.v || 0; s.profit += c.profit || 0; if (c.q > 0 && c.buy == null) s.noprice = true; });
  s.st = has('out') ? 'out' : has('low') ? 'low' : (s.q <= 0 ? 'none' : (has('dead') ? 'dead' : 'ok'));
  s.dead = has('dead'); s.zero = s.q <= 0;
  return s;
}
const WN_LENS = {
  all: () => true, low: s => s.st === 'out' || s.st === 'low', zero: s => s.zero,
  move: (s, r) => Object.values(r.cells).some(c => WN.moveIds.has(c.id)), dead: s => s.dead, profit: s => s.profit > 0, noprice: s => s.noprice,
};
// сколько РАЗНЫХ товаров кончается — те же числа, что в отборах
function wnCount(loc, k) { return WN.d.goods.filter(r => { if (!wnCells(r, loc).length) return false; return WN_LENS[k](wnStat(r, loc), r); }).length; }
function wnList() {
  const words = WN.q.trim().split(/\s+/).map(wnNorm).filter(Boolean);
  const base = WN.d.goods.map((r, i) => ({ r, i, s: wnStat(r) })).filter(x => wnCells(x.r).length && (WN.cat === 'all' || x.r.c === WN.cat) && words.every(w => x.r.z.includes(w)));
  const counts = {};
  Object.keys(WN_LENS).forEach(k => { counts[k] = base.filter(x => WN_LENS[k](x.s, x.r)).length; });
  const rank = { out: 0, low: 1, ok: 2, dead: 3, none: 4 }, byName = (a, b) => a.r.n.localeCompare(b.r.n);
  const sort = WN.lens === 'profit' ? 'profit' : (WN.lens === 'dead' && WN.sort === 'urgent' ? (wnOwner() ? 'sum' : 'qty') : WN.sort);
  const f = { urgent: (a, b) => rank[a.s.st] - rank[b.s.st] || b.s.v - a.s.v, sum: (a, b) => b.s.v - a.s.v, qty: (a, b) => b.s.q - a.s.q,
    profit: (a, b) => b.s.profit - a.s.profit, name: byName }[sort];
  const deadV = base.reduce((a, x) => a + (x.s.dead ? wnCells(x.r).reduce((b, c) => b + (c.st === 'dead' ? c.v || 0 : 0), 0) : 0), 0);
  return { deadV, list: base.filter(x => WN_LENS[WN.lens](x.s, x.r)).sort((a, b) => f(a, b) || byName(a, b)), counts };
}

// ---------- вкладка «Склад» ----------
function wnRenderNet() {
  const box = wnEl('wnView'); if (!box) return;
  if (!wnEl('wnBody')) {
    box.innerHTML = `<div class="wn-bar"><div class="wh-search"><i class="fa-solid fa-magnifying-glass"></i><input id="wnQ" type="search" placeholder="${T.wn_search}" aria-label="${T.wn_search}" autocomplete="off" oninput="WN.q=this.value; WN.shown=60; WN.open=null; wnBody()"></div>
      <button class="wn-ib p" onclick="openAddProductModal()" aria-label="${T.whs_add_short}" title="${T.whs_add_short}"><i class="fa-solid fa-plus"></i></button>
      <button class="wn-ib" onclick="WN.menu=!WN.menu; wnHead()" aria-label="${T.wn_more}" title="${T.wn_more}"><i class="fa-solid fa-ellipsis"></i></button></div>
      <div id="wnHead"></div><div id="wnBody"></div><div id="wnDock"></div>`;
  }
  wnHead(); wnBody();
}
function wnHead() {
  const d = WN.d, own = wnOwner(), L = d.locations; let h = '';
  if (WN.menu) {
    const b = (ic, t, f) => `<button class="wn-chip" onclick="${f}"><i class="fa-solid ${ic}"></i>${t}</button>`;
    h += `<div class="wn-strip">${b('fa-file-excel', T.wn_excel, 'openImportModal()')}${own ? b('fa-cart-shopping', T.wn_order_all, 'whhOpenOrder()') + b('fa-trash-can', T.whh_act_wo, 'whhOpenWo(null)') : ''}${own && d.store_on ? b('fa-store', T.whh_act_store, 'openStoreMove()') : ''}${own && d.has_branches ? b('fa-truck', T.shp_title, 'openShipModal()') + b('fa-copy', T.cat_title, 'openCatalogModal()') : ''}</div>`;
  }
  if (own && L.length > 1) {
    const all = { items: d.goods.filter(r => Object.values(r.cells).some(c => c.q > 0)).length, l: 0, pc: 0 };
    L.forEach(l => { all.l += l.l; all.pc += l.pc; });
    const units = x => [x.l ? whhQ(Math.round(x.l)) + ' ' + T.unit_l : '', x.pc ? whhQ(Math.round(x.pc)) + ' ' + T.unit_pc : ''].filter(Boolean).join(' · ') || '0';
    const card = (key, name, v, x, bad) => `<button class="wn-loc ${WN.loc === key ? 'on' : ''}" aria-pressed="${WN.loc === key}" onclick="WN.loc='${key}'; WN.open=null; WN.shown=60; wnRenderNet()"><span>${whhEsc(name)}</span><b>${fmtShort(v)}</b><span>${wnT('n_goods', { n: x.items })}${bad ? ` · <em>${wnT('n_low', { n: bad })}</em>` : ''}</span><span>${units(x)}</span></button>`;
    h += `<div class="wn-strip" role="group" aria-label="${T.wn_where}">${card('all', d.has_branches ? T.wn_all_net : T.wn_all_two, d.total.value, all, wnCount('all', 'low'))}${L.map(l => card(l.key, wnLocName(l), l.value, l, l.low + l.out)).join('')}</div>`;
  }
  h += wnKpi() + (own ? wnTodo() : wnReqState());
  wnEl('wnHead').innerHTML = h;
}
function wnKpi() {
  const d = WN.d, L = WN.loc === 'all' ? d.locations : [wnLoc(WN.loc)], store = WN.loc === 's';
  const sum = k => L.reduce((a, l) => a + (l[k] || 0), 0), cell = (v, t) => `<div><b>${v}</b><span>${t}</span></div>`;
  let c;
  if (wnOwner()) {
    const v = sum('value'), mg = sum('margin');
    c = cell(fmtShort(v), T.wn_k_money + (wnUsd(v) ? '<br>' + wnUsd(v) : '')) + cell((mg < 0 ? '−' : '+') + fmtShort(Math.abs(mg)), T.wn_k_margin) + cell(store ? '—' : fmtShort(sum('profit')), T.wn_k_profit);
  } else c = cell(sum('items'), T.wn_k_items) + cell(wnCount('all', 'low'), T.wn_k_low) + cell(wnCount('all', 'dead'), T.wn_k_dead_n);
  const name = d.locations.length > 1 && WN.loc !== 'all' ? `<div class="whh-h">${whhEsc(wnLocName(L[0]))}</div>` : '';
  return `<div class="card wn-tight">${name}<div class="wn-kp">${c}</div></div>`;
}
function wnCarryIds() { return WN.d.goods.filter(r => r.cells.s && r.cells.s.sug > 0).map(r => r.cells.s.id); }
function wnTodo() {
  const d = WN.d, rows = [];
  const add = (ic, col, t, s, btn, f) => rows.push(`<div class="whh-row"><div class="whh-ic ${col}"><i class="fa-solid ${ic}"></i></div><div class="whh-m"><b>${t}</b><span>${s}</span></div><button class="wn-b t" onclick="${f}">${btn}</button></div>`);
  d.requests.forEach(r => add('fa-hand', 'b', wnT('td_req', { shop: whhEsc(r.shop) }), wnT('n_goods', { n: r.lines.length }) + (r.note ? ' · ' + whhEsc(r.note) : ''), T.wn_open, `whhSeg('br')`));
  d.diffs.forEach(r => add('fa-not-equal', 'r', T.whh_att_diff.replace('{shop}', whhEsc(r.to_name)), `№${r.id}`, T.wn_open, `whhOpenReceipt(${r.id})`));
  d.revisions_submitted.forEach(r => add('fa-clipboard-check', 'b', T.whh_att_rev_submitted.replace('{shop}', whhEsc(r.name)), T.whh_att_rev_submitted_sub, T.wn_open, `whhOpenRev(${r.shop_id === d.head ? 'null' : r.shop_id})`));
  if (d.moves.length) { const n = d.moves.reduce((a, m) => a + m.lines.length, 0); add('fa-right-left', 'g', wnT('td_move', { n }), wnT('td_move_sub', { v: fmtShort(d.moves.reduce((a, m) => a + m.value, 0)) + ' ' + T.currency }), T.wn_look, `whhSeg('br')`); }
  if (d.order_n) add('fa-cart-shopping', 'a', wnT('td_order', { n: d.order_n }), T.wn_td_order_sub, T.wn_order, 'whhOpenOrder()');
  const st = d.locations.find(l => l.kind === 'store'), carry = wnCarryIds().length;
  if (st && carry) add('fa-store', 'b', wnT('td_store', { n: carry }), T.wn_td_store_sub, T.wn_carry, 'openStoreMove(wnCarryIds())');
  const s = WHCTX.own.summary;
  if (s && s.usd_setup_done === false && USD_RATE > 0) add('fa-dollar-sign', 's', T.usd_wh_banner, '', T.wn_open, `showTab('rate')`);
  if (!rows.length) return `<div class="wn-st"><i class="fa-solid fa-circle-check" style="color:var(--wn-grn)"></i> ${T.wn_td_none}</div>`;
  return `<details class="card wn-todo wn-tight" ${WN.todo ? 'open' : ''} ontoggle="WN.todo=this.open"><summary><i class="wn-n">${rows.length}</i> ${T.wn_td_title}<i class="fa-solid fa-chevron-down"></i></summary>${rows.join('')}</details>`;
}

function wnBody() {
  const box = wnEl('wnBody'); if (!box) return;
  const d = WN.d, own = wnOwner(), { list, counts, deadV } = wnList();
  const lens = [['all', T.wn_l_all], ['low', T.wn_l_low], ['zero', T.wn_l_zero]].concat(own && d.has_branches ? [['move', T.wn_l_move]] : [], [['dead', T.wn_l_dead]], own ? [['profit', T.wn_l_profit]] : [], own && (counts.noprice || WN.lens === 'noprice') ? [['noprice', T.wn_l_noprice]] : []);
  const cats = {}; d.goods.forEach(r => { cats[r.c] = 1; });
  const order = FLUID_KEYS.concat(FILTER_KEYS, ['other']).filter(k => cats[k]), sorts = ['urgent'].concat(own ? ['sum'] : [], ['qty', 'name']);
  const shown = list.slice(0, WN.shown), sumV = list.reduce((a, x) => a + x.s.v, 0);
  const canBulk = own && d.locations.some(l => l.kind === 'branch' && l.on);
  box.innerHTML = `<div class="wn-strip" id="wnLens" role="group">${lens.map(([k, t]) => `<button class="wn-chip ${WN.lens === k ? 'on' : ''}" aria-pressed="${WN.lens === k}" onclick="WN.lens='${k}'; WN.open=null; WN.shown=60; wnBody()">${t}<i class="n">${counts[k]}${k === 'dead' && deadV ? ' · ' + fmtShort(deadV) : ''}</i></button>`).join('')}</div>
  <div class="card"><div class="wn-tools">
    <select aria-label="${T.wn_cat}" onchange="WN.cat=this.value; WN.shown=60; WN.open=null; wnBody()"><option value="all">${T.wn_cat_all}</option>${order.map(k => `<option value="${k}" ${WN.cat === k ? 'selected' : ''}>${whhEsc(wnCat(k))}</option>`).join('')}</select>
    <select aria-label="${T.wn_sort}" onchange="WN.sort=this.value; wnBody()">${sorts.map(k => `<option value="${k}" ${WN.sort === k ? 'selected' : ''}>${T['wn_s_' + k]}</option>`).join('')}</select>
    <small>${wnT('n_goods', { n: list.length })}${own ? ` · <b style="color:var(--text)">${fmtShort(sumV)} ${T.currency}</b>` : ''}</small>
    ${canBulk ? `<button class="wn-b ${WN.bulk ? 'p' : 't'}" aria-pressed="${WN.bulk}" onclick="WN.bulk=!WN.bulk; WN.open=null; wnBody()">${WN.bulk ? T.wn_bulk_off : T.wn_bulk_on}</button>` : ''}</div>
    ${WN.bulk ? `<small>${T.wn_bulk_hint}</small>` : ''}
    ${shown.map(x => wnRow(x)).join('') || `<div style="padding:22px 0; text-align:center;" class="mut">${WN.q ? T.whs_nothing_found : (d.goods.length ? T.wn_empty_lens : T.wh_no_products)}</div>`}
    ${list.length > WN.shown ? `<button class="wn-b w" style="margin-top:10px" onclick="WN.shown+=100; wnBody()">${wnT('show_more', { n: list.length - WN.shown })}</button>` : ''}</div>`;
  wnDock();
}
function wnCellHtml(l, c, r) {
  const nm = `<i title="${whhEsc(wnLocName(l))}">${whhEsc(wnShort(l))}</i>`;
  if (!c) return `<span class="wn-c no">${nm}<b>—</b></span>`;
  const carry = l.kind === 'store' && ['out', 'low'].includes(c.st) && r.cells.m && r.cells.m.q > 0;
  const note = carry ? T.wn_c_carry : c.st === 'out' ? T.wn_c_out : c.st === 'low' && c.dl != null ? wnT('c_days', { n: c.dl }) : c.st === 'dead' ? T.wn_c_dead : '';
  return `<span class="wn-c ${carry ? 'low' : c.st} ${WN.loc === l.key ? 'on' : ''}">${nm}<b>${whhQ(c.q)}</b>${note ? `<u>${note}</u>` : ''}</span>`;
}
function wnRow(x) {
  const { r, i, s } = x, d = WN.d, own = wnOwner(), one = d.locations.length === 1, open = WN.open === i;
  const cs = wnCells(r), c = cs.length === 1 ? cs[0] : null;
  const price = [...new Set(Object.values(r.cells).map(z => z.sell).filter(Boolean))];
  const sub = [wnCat(r.c), price.length ? (price.length > 1 ? T.wn_from + ' ' : '') + fmtNum(Math.min(...price)) + ' ' + T.currency : ''].filter(Boolean).join(' · ');
  const right = WN.lens === 'profit' ? `<b>+${fmtShort(s.profit)}</b><small>${T.wn_30d}</small>` : `<b>${wnQU(s.q, r.u)}</b><small>${own ? (s.noprice && !s.v ? T.wn_no_buy : fmtShort(s.v) + ' ' + T.currency) : ''}</small>`;
  const days = one && c ? `<small class="mut">${wnDays(c)}</small>` : '';
  if (WN.bulk && own) return `<div class="wn-row" style="padding:11px 0"><div class="wn-h"><div><b>${whhEsc(r.n)}</b></div></div>${wnBulkCells(r, i)}</div>`;
  return `<div class="wn-row"><button class="wn-top ${one ? '' : 'net'}" aria-expanded="${open}" onclick="wnOpen(${i})"><span class="wn-h"><div><b>${whhEsc(r.n)}</b><small>${whhEsc(sub)}</small>${days ? '<br>' + days : ''}</div><div class="s">${right}</div></span>
    ${one ? '' : `<span class="wn-qs">${d.locations.map(l => wnCellHtml(l, r.cells[l.key], r)).join('')}</span>`}</button>${open ? wnMore(r, i) : ''}</div>`;
}
function wnDays(c) {
  if (c.st === 'out') return `<span class="r" style="color:var(--wn-red)">${T.wn_d_out}</span>`;
  if (c.st === 'none') return T.wn_d_none;
  if (c.st === 'dead') return T.wn_d_dead;
  if (c.dl != null) return c.st === 'low' ? `<span class="r" style="color:var(--wn-red)">${wnT('d_left', { n: c.dl })}</span>` : wnT('d_left', { n: c.dl });
  return T.wn_d_new;
}
function wnOpen(i) { WN.open = WN.open === i ? null : i; WN.mv = {}; wnBody(); }

// ---------- карточка товара: по каждому месту всё подробно ----------
function wnMore(r, i) {
  const d = WN.d, own = wnOwner(), L = d.locations.filter(l => r.cells[l.key]);
  const tot = L.reduce((a, l) => { const c = r.cells[l.key]; a.q += c.q; a.v += c.v || 0; a.p += c.profit || 0; a.s += c.sold || 0; return a; }, { q: 0, v: 0, p: 0, s: 0 });
  const places = L.map(l => {
    const c = r.cells[l.key], mg = c.buy && c.sell ? Math.round((c.sell - c.buy) / c.buy * 100) : null;
    const facts = [own ? (c.buy != null ? `${T.wn_buy} <b>${fmtNum(c.buy)}</b>` : `<span class="r">${T.wn_no_buy}</span>`) : '', c.sell ? `${T.wn_sell} <b>${fmtNum(c.sell)}</b>${own && mg != null ? ` (${mg > 0 ? '+' : ''}${mg}%)` : ''}` : '',
      wnDays(c), c.sold ? wnT('sold30', { q: wnQU(c.sold, r.u) }) : '', c.ls ? `${T.wn_last_sale} ${whhDate(c.ls)}` : ''].filter(Boolean).join(' · ');
    const act = (f, t, cls) => `<button class="wn-b ${cls || ''}" onclick="wnAct('${f}', ${i}, '${l.key}')">${t}</button>`;
    const acts = l.kind === 'store' ? (c.sug > 0 || r.cells.m.q > 0 ? act('tostore', T.whh_act_store, 't') : '') + (c.q > 0 ? act('back', T.st_back) : '') + act('count', T.st_count)
      : act('in', T.wn_a_in, 't') + act('edit', T.wn_a_edit) + (own && c.q > 0 ? act('wo', T.wn_a_wo) : '');
    return `<div class="wn-pl"><div class="wn-h"><div><b>${whhEsc(wnLocName(l))}</b></div><div class="s"><b>${wnQU(c.q, r.u)}</b>${own ? `<small>${c.v == null ? '—' : wnSum(c.v)}</small>` : ''}</div></div><p>${facts}</p><div class="wn-acts">${acts}</div></div>`;
  }).join('');
  const total = own ? `<div class="wn-pl"><div class="wn-h"><div><b>${T.wn_total}</b><small>${wnT('sold30', { q: wnQU(tot.s, r.u) })} · ${T.wn_profit30} ${wnSum(tot.p)}</small></div><div class="s"><b>${wnQU(tot.q, r.u)}</b><small>${wnSum(tot.v)}</small></div></div></div>` : '';
  const key = own ? (r.cells.m || {}).id : (r.cells.m || {}).id, inCart = key && WN.cart[key];
  const bottom = `<div class="wn-acts">${key ? `<button class="wn-b ${inCart ? 'p' : 't'}" onclick="wnCart(${i})">${inCart ? T.wn_in_cart : (own ? T.wn_to_order : T.wn_to_req)}</button>` : ''}<button class="wn-b" onclick="wnHistory(${i})">${T.wn_history}</button>${key ? `<button class="wn-b r" onclick="wnAct('del', ${i}, 'm')">${T.wh_delete_action}</button>` : ''}</div>`;
  return `<div class="wn-more">${places}${L.length > 1 ? total : (own ? `<p class="mut" style="margin:8px 0 0">${T.wn_profit30} ${wnSum(tot.p)}</p>` : '')}${own && d.has_branches ? wnMvForm(r, i) : ''}${bottom}</div>`;
}
async function wnAct(f, i, key) {
  const r = WN.d.goods[i], c = r.cells[key], l = wnLoc(key), br = l.kind === 'branch' ? l.id : null;
  if (f === 'tostore') return openStoreMove(c.id);
  if (f === 'back' || f === 'count') { ST.products = WHCTX.own.products || []; return openStoreQty(f, c.id); }
  if (f === 'del') {
    const left = Object.keys(r.cells).some(k => k[0] === 'b');
    return deleteProduct(c.id, r.n, left ? T.wn_del_main : null);
  }
  if (f === 'wo') return whhOpenWo(br, { id: c.id, name: r.n, unit: r.u, stock_qty: c.q + (key === 'm' && r.cells.s ? r.cells.s.q : 0), purchase_price: c.buy });
  if (br && WHCTX.br.shopId !== br) await selectWhBranch(br);
  if (br && WHCTX.br.shopId !== br) { showMsg(T.whh_err_net, false); return; }
  if (f === 'in') openRestockModal(c.id, r.n, br); else openEditProductModal(br ? 'br' : 'own', c.id);
}

// ---------- перекинуть один товар ----------
function wnMvForm(r, i) {
  const pts = WN.d.locations.filter(l => l.kind !== 'store'), have = l => (r.cells[l.key] || {}).q || 0;
  const total = l => have(l) + (l.kind === 'main' && r.cells.s ? r.cells.s.q : 0), from = pts.filter(l => total(l) > 0);
  if (!from.length) return '';
  const m = WN.mv;
  if (m.i !== i) {
    let hit = null; WN.d.moves.forEach(x => x.lines.forEach(ln => { if (!hit && Object.values(r.cells).some(c => c.id === ln.product_id)) hit = [x, ln]; }));
    const kid = id => (pts.find(l => l.id === id) || {}).key;
    m.i = i; m.from = hit ? kid(hit[0].from_id) : from[0].key; m.qty = hit ? hit[1].qty : '';
    m.to = hit ? kid(hit[0].to_id) : (pts.filter(l => l.key !== m.from && l.on).sort((a, b) => have(a) - have(b))[0] || {}).key;
  }
  const opt = (L, v) => L.map(l => `<option value="${l.key}" ${l.key === v ? 'selected' : ''}>${whhEsc(wnLocName(l))} (${whhQ(total(l))})</option>`).join('');
  return `<div class="wn-mv"><div><label for="wnMf">${T.wn_from_where}</label><select id="wnMf" onchange="WN.mv.from=this.value">${opt(from, m.from)}</select></div><div><label for="wnMt">${T.wn_to_where}</label><select id="wnMt" onchange="WN.mv.to=this.value">${opt(pts.filter(l => l.on), m.to)}</select></div>
    <div><label for="wnMq">${T.wn_qty}, ${whhU(r.u)}</label><input id="wnMq" inputmode="decimal" value="${m.qty}" oninput="WN.mv.qty=this.value"></div><button class="wn-b p" onclick="wnMvSend(${i})">${T.wn_send}</button></div>`;
}
async function wnMvSend(i) {
  const r = WN.d.goods[i], m = WN.mv, q = wnNum(m.qty), a = wnLoc(m.from), b = wnLoc(m.to);
  if (!q) { showMsg(T.whh_err_bad_qty, false); return; }
  if (!a || !b || a === b) { showMsg(T.whn_err_same, false); return; }
  await wnSend([{ from_shop_id: a.id, to_shop_id: b.id, lines: [{ product_id: r.cells[a.key].id, quantity: q }] }]);
}
async function wnSend(moves, requestId) {
  if (WN.sending) return false;
  WN.sending = true;
  let d;
  try { d = await whhPost('/api/wh/net/send', { moves, request_id: requestId == null ? null : requestId }); } finally { WN.sending = false; }
  if (!d.ok) { showMsg(wnErr(d), false); if (d.error === 'problems' || d.error === 'request_closed') wnLoad(true); return false; }
  showMsg(wnT('sent', { n: d.lines }), true);
  WN.mv = {}; WN.rcs = null; WH.net = null;
  whhNoticeLoad(); loadWarehouse();
  return true;
}

// ---------- режим «Раскидать по точкам» ----------
function wnBulkCells(r, i) {
  const d = WN.d, m = r.cells.m, L = d.locations.filter(l => l.kind === 'branch' && l.on);
  if (!m || m.q <= 0) return `<small>${T.wn_bulk_none}</small>`;
  const s = WN.ship[m.id] || {}, over = Object.values(s).reduce((a, b) => a + b, 0) > m.q;
  return `<div class="wn-qs" style="margin-top:8px"><span class="wn-c"><i>${T.wn_sh_main}</i><b id="wnLeft${m.id}">${whhQ(m.q - Object.values(s).reduce((a, b) => a + b, 0))}</b><u>${T.wn_left}</u></span>${L.map(l => { const c = r.cells[l.key];
    return `<span class="wn-c ${c ? c.st : 'no'}"><i>${whhEsc(wnShort(l))}: ${c ? whhQ(c.q) : '—'}</i><input class="${over ? 'over' : ''}" data-p="${m.id}" inputmode="decimal" aria-label="${whhEsc(r.n + ' → ' + l.name)}" placeholder="${c && c.ro ? c.ro : 0}" value="${s[l.id] || ''}" oninput="wnShipSet(${i}, ${l.id}, this)"></span>`; }).join('')}</div>`;
}
function wnShipSet(i, bid, el) {
  const m = WN.d.goods[i].cells.m, s = WN.ship[m.id] || (WN.ship[m.id] = {}), q = wnNum(el.value);
  if (q) s[bid] = q; else delete s[bid];
  const left = m.q - Object.values(s).reduce((a, b) => a + b, 0), le = wnEl('wnLeft' + m.id);
  if (!Object.keys(s).length) delete WN.ship[m.id];
  if (le) le.textContent = whhQ(left);
  document.querySelectorAll(`#wnBody input[data-p="${m.id}"]`).forEach(x => x.classList.toggle('over', left < 0));
  wnDock();
}
function wnShipFill() {
  let n = 0; WN.ship = {};
  WN.d.moves.filter(m => m.from_id === WN.d.head).forEach(m => m.lines.forEach(l => { (WN.ship[l.product_id] || (WN.ship[l.product_id] = {}))[m.to_id] = l.qty; n++; }));
  showMsg(n ? wnT('filled', { n }) : T.wn_fill_none, !!n);
  wnBody();
}
async function wnShipSend() {
  const by = {}; let over = false;
  WN.d.goods.forEach(r => { const m = r.cells.m, s = m && WN.ship[m.id]; if (!s) return;
    if (Object.values(s).reduce((a, b) => a + b, 0) > m.q) over = true;
    Object.entries(s).forEach(([b, q]) => (by[b] || (by[b] = [])).push({ product_id: m.id, quantity: q })); });
  if (over) { showMsg(T.shp_fix_over, false); return; }
  if (await wnSend(Object.entries(by).map(([b, lines]) => ({ from_shop_id: WN.d.head, to_shop_id: +b, lines })))) { WN.ship = {}; WN.bulk = false; }
}

// ---------- корзина: заказ поставщику (владелец) или заявка (филиал) ----------
function wnCart(i) {
  const r = WN.d.goods[i], id = r.cells.m.id;
  if (WN.cart[id]) delete WN.cart[id];
  else {
    const o = wnOwner() && WN.d.order.find(x => x.product_id === id);
    WN.cart[id] = { name: r.n, unit: r.u, qty: (o ? o.qty : r.cells.m.ro) || 1, have: r.cells.m.q };
  }
  wnBody();
}
function wnDock() {
  const el = wnEl('wnDock'); if (!el) return;
  const n = Object.keys(WN.cart).length, own = wnOwner(); let h = '';
  if (WN.bulk) {
    const pos = Object.values(WN.ship).reduce((a, s) => a + Object.keys(s).length, 0);
    h = `<div class="wn-dock"><div><b>${wnT('picked', { n: pos })}</b>${T.wn_bulk_from}</div><div class="wn-acts"><button class="wn-b" onclick="wnShipFill()">${T.wn_fill}</button><button class="wn-b p" ${pos ? '' : 'disabled'} onclick="wnShipSend()">${T.wn_send_all}</button></div></div>`;
  } else if (n) {
    h = `<div class="wn-dock"><div><b>${own ? T.wn_cart_order : T.wn_cart_req}: ${n}</b></div><div class="wn-acts"><button class="wn-b" onclick="WN.cart={}; wnBody()">${T.wn_clear}</button><button class="wn-b p" onclick="wnCartOpen()">${T.wn_check}</button></div></div>`;
  }
  el.innerHTML = h;
}
function wnCartOpen() {
  const own = wnOwner(), ids = Object.keys(WN.cart);
  whhOpenList(own ? T.wn_cart_order : T.wn_req_title, `<div class="wn"><div class="hint-text">${own ? T.wn_order_hint : T.wn_req_hint}</div>${ids.map(id => { const x = WN.cart[id];
    return `<div class="wn-ln"><div><b>${whhEsc(x.name)}</b><small>${T.whs_now} ${wnQU(x.have, x.unit)}</small></div><input inputmode="decimal" aria-label="${whhEsc(x.name)}" value="${x.qty}" oninput="WN.cart[${id}].qty=wnNum(this.value)"><span>${whhU(x.unit)}</span></div>`; }).join('')}
    ${own ? '' : `<div class="field" style="margin-top:12px"><label for="wnNote">${T.wn_note}</label><input id="wnNote" maxlength="200" placeholder="${T.wn_note_ph}" value="${whhEsc((wnMyReq() || {}).note || '')}"></div>`}
    <button class="wn-b p w" style="margin-top:12px" onclick="wnCartSend(this)">${own ? T.wn_make_order : T.wn_send_req}</button></div>`);
}
async function wnCartSend(btn) {
  const lines = Object.entries(WN.cart).map(([id, x]) => ({ product_id: +id, qty: x.qty })).filter(l => l.qty > 0), own = wnOwner();
  btn.disabled = true;
  if (own) { const ok = await whhDraftOrders(lines); btn.disabled = false; if (ok) { WN.cart = {}; whhClose('whhListModal'); wnDock(); } return; }
  const d = await whhPost('/api/wh/requests', { lines, note: wnEl('wnNote').value });
  btn.disabled = false;
  if (!d.ok) { showMsg(wnErr(d), false); return; }
  WN.cart = {}; whhClose('whhListModal'); showMsg(T.wn_req_sent, true); wnLoad(true);
}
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

// ---------- история товара ----------
async function wnHistory(i) {
  const r = WN.d.goods[i], items = WN.d.locations.filter(l => l.kind !== 'store' && r.cells[l.key]).map(l => l.id + ':' + r.cells[l.key].id);
  whhOpenList(whhEsc(r.n), `<div class="mut">${T.stats_loading}</div>`);
  const d = await whhGet('/api/wh/net/history?items=' + items.join(','));
  const many = items.length > 1;
  whhOpenList(whhEsc(r.n), !d.ok ? whhEsc(wnErr(d)) : `<div class="wn"><div class="hint-text">${T.wn_hist_hint}</div>${d.events.length ? `<table class="whh-tbl wn-ev">${d.events.map(e => `<tr><td><b>${T['wn_ev_' + e.type] || e.type}</b>${e.other ? ' · ' + whhEsc(e.other) : ''}${e.plate ? ' · ' + whhEsc(e.plate) : ''}${e.order ? ' · №' + whhEsc(e.order) : ''}<br><small>${whhDate(e.ts)} ${whhTime(e.ts)}${many ? ' · ' + whhEsc(e.shop) : ''}${e.actor ? ' · ' + whhEsc(e.actor) : ''}</small></td><td style="color:var(--wn-${e.qty < 0 ? 'red' : 'grn'})">${e.qty > 0 ? '+' : ''}${wnQU(e.qty, r.u)}</td></tr>`).join('')}</table>` : `<p>${T.whh_nothing}</p>`}</div>`);
}

// ---------- филиал: заявка главному ----------
function wnMyReq() { return (WN.d.requests || []).find(r => r.status === 'new'); }
function wnReqState() {
  const r = wnMyReq(), low = WN.d.goods.filter(g => g.cells.m.ro > 0 && ['out', 'low'].includes(g.cells.m.st)).length;
  let h = '';
  if (r) h = `<div class="wn-st"><b>${wnT('req_wait', { n: r.lines.length })}</b><br><span class="mut">${whhDate(r.created_at)} ${whhTime(r.created_at)}${r.note ? ' · ' + whhEsc(r.note) : ''}</span><div class="wn-acts"><button class="wn-b t" onclick="wnReqEdit()">${T.wn_a_edit}</button><button class="wn-b r" onclick="wnReqClose(${r.id})">${T.wn_cancel}</button></div></div>`;
  else {
    const last = WN.d.requests[0];
    // что просили, но не получили (совсем или частично) — иначе позиции пропадают молча
    const miss = last && last.status === 'done' ? last.lines.filter(l => (l.sent_qty || 0) < l.qty - 1e-9) : [];
    const missT = miss.map(l => `${whhEsc(l.name)} — ${wnQU(Math.round((l.qty - (l.sent_qty || 0)) * 1000) / 1000, l.unit)}`).join('; ');
    if (last && last.status !== 'cancelled') h = `<div class="wn-st">${last.status === 'done' ? wnT('req_done', { t: whhDate(last.closed_at) }) : wnT('req_declined', { t: whhDate(last.closed_at) })}${missT ? `<br><b style="color:var(--wn-org)">${T.wn_req_miss}</b> ${missT}` : ''}</div>`;
    if (low) h += `<button class="wn-b p w" style="margin-bottom:12px" onclick="wnReqAll()">${wnT('req_all', { n: low })}</button>`;
  }
  return h;
}
function wnReqAll() {
  WN.d.goods.forEach(g => { const c = g.cells.m; if (c.ro > 0 && ['out', 'low'].includes(c.st) && !WN.cart[c.id]) WN.cart[c.id] = { name: g.n, unit: g.u, qty: c.ro, have: c.q }; });
  wnBody(); wnCartOpen();
}
function wnReqEdit() {
  WN.cart = {}; const by = {}; WN.d.goods.forEach(g => { by[g.cells.m.id] = g.cells.m.q; });
  wnMyReq().lines.forEach(l => { if (l.product_id in by) WN.cart[l.product_id] = { name: l.name, unit: l.unit, qty: l.qty, have: by[l.product_id] }; });
  wnBody(); wnCartOpen();
}
async function wnReqClose(id) {
  if (!confirm(wnOwner() ? T.wn_decline_q : T.wn_cancel_q)) return;
  const d = await whhPost(`/api/wh/requests/${id}/close`);
  if (!d.ok) showMsg(wnErr(d), false);
  whhNoticeLoad(); wnLoad(true);
}

// ---------- вкладка «Филиалы» ----------
function wnRenderBr() {
  const box = wnEl('wnBrView'); if (!box) return;
  const d = WN.d; let h = '';
  if (d.requests.length) h += `<div class="wn-hh" style="margin-top:4px"><h3>${T.wn_b_req} <i class="wn-n">${d.requests.length}</i></h3></div>` + d.requests.map(wnReqCard).join('');
  h += `<div class="wn-hh"><h3>${T.wn_b_cmp}</h3><button class="wn-b t" onclick="openShipModal()"><i class="fa-solid fa-truck"></i> ${T.shp_title}</button></div><div class="card">${wnCompare()}</div>`;
  h += `<div class="wn-hh"><h3>${T.wn_b_moves}</h3>${d.moves.length > 1 ? `<button class="wn-b p" onclick="wnRoutesSend(this)">${wnT('send_routes', { n: d.moves.length })}</button>` : ''}</div>`;
  h += d.moves.length ? `<div class="mut" style="margin:-4px 0 10px">${T.wn_b_moves_hint}</div>` + d.moves.map(wnRoute).join('') : `<div class="wn-st">${T.wn_b_moves_none}</div>`;
  h += `<div class="wn-hh"><h3>${T.whh_receipts}</h3><button class="wn-b t" onclick="whhOpenReceiptsList()">${T.wn_all}</button></div><div class="card" id="wnRcs">${T.stats_loading}</div>`;
  box.innerHTML = h;
  wnReceipts();
}
async function wnReceipts() {
  if (!WN.rcs) { const d = await whhGet('/api/wh/receipts'); if (!d.ok) { const e = wnEl('wnRcs'); if (e) e.textContent = whhErr(d); return; } WN.rcs = d.receipts; }
  const el = wnEl('wnRcs'); if (!el) return;
  const list = WN.rcs.slice().sort((a, b) => (a.status === 'pending' ? 0 : 1) - (b.status === 'pending' ? 0 : 1) || b.id - a.id).slice(0, 6);
  el.innerHTML = list.length ? list.map(whhRcCard).join('') : `<span class="mut">${T.wn_b_rc_none}</span>`;
}
function wnReqCard(r) {
  const st = WN.rq[r.id] || (WN.rq[r.id] = Object.fromEntries(r.lines.map(l => [l.id, l.give || ''])));
  return `<div class="card"><div class="wn-h"><div><b style="font-size:17px">${whhEsc(r.shop)}</b><small>${whhDate(r.created_at)} ${whhTime(r.created_at)}${r.created_by && r.created_by !== r.shop ? ' · ' + whhEsc(r.created_by) : ''}</small></div></div>${r.note ? `<p style="margin:8px 0">«${whhEsc(r.note)}»</p>` : ''}
    ${r.lines.map(l => `<div class="wn-ln"><div><b>${whhEsc(l.name)}</b><small>${wnT('asks', { q: wnQU(l.qty, l.unit) })} · ${l.from_id ? `${whhEsc(l.from_id === WN.d.head ? T.whh_loc_main : l.from)}: ${wnQU(l.from_qty, l.unit)}` : `<span style="color:var(--wn-red)">${T.wn_nowhere}</span>`}${l.from_id && !l.give ? ` · <span style="color:var(--wn-org)">${T.wn_no_spare}</span>` : ''}</small></div>${l.from_id ? `<input inputmode="decimal" aria-label="${whhEsc(l.name)}" value="${st[l.id]}" oninput="WN.rq[${r.id}][${l.id}]=this.value; this.classList.toggle('over', wnNum(this.value) > ${l.from_qty})"><span>${whhU(l.unit)}</span>` : ''}</div>`).join('')}
    <div class="wn-acts"><button class="wn-b p" onclick="wnReqSend(${r.id}, this)">${T.wn_send}</button><button class="wn-b r" onclick="wnReqClose(${r.id})">${T.wn_decline}</button></div></div>`;
}
async function wnReqSend(id, btn) {
  const r = WN.d.requests.find(x => x.id === id), by = {};
  r.lines.forEach(l => { const q = wnNum(WN.rq[id][l.id]); if (q && l.from_id) (by[l.from_id] || (by[l.from_id] = [])).push({ product_id: l.from_pid, quantity: q }); });
  const moves = Object.entries(by).map(([s, lines]) => ({ from_shop_id: +s, to_shop_id: r.shop_id, lines }));
  if (!moves.length) { showMsg(T.wn_err_empty, false); return; }
  btn.disabled = true; if (!(await wnSend(moves, id))) btn.disabled = false;
}
function wnRouteQty(k, m) { return WN.rt[k] || (WN.rt[k] = m.lines.map(l => l.qty)); }
function wnRoute(m, k) {
  const q = wnRouteQty(k, m), from = m.from_id === WN.d.head ? T.whh_loc_main : m.from;
  return `<details class="card wn-todo" ${WN.rtOpen[k] ? 'open' : ''} ontoggle="WN.rtOpen[${k}]=this.open"><summary><span>${whhEsc(from)} → ${whhEsc(m.to_id === WN.d.head ? T.whh_loc_main : m.to)}<br><small style="font-weight:500">${wnT('n_goods', { n: m.lines.length })} · ${fmtShort(m.value)} ${T.currency}</small></span><i class="fa-solid fa-chevron-down"></i></summary>
    ${m.lines.map((l, j) => `<div class="wn-ln"><div><b>${whhEsc(l.name)}</b><small>${wnT('route_sub', { a: wnQU(l.to_qty, l.unit), b: wnQU(l.from_qty, l.unit) })}</small></div><input inputmode="decimal" aria-label="${whhEsc(l.name)}" value="${q[j]}" oninput="WN.rt[${k}][${j}]=this.value; this.classList.toggle('over', wnNum(this.value) > ${l.from_qty})"><span>${whhU(l.unit)}</span></div>`).join('')}
    <button class="wn-b p w" style="margin-top:10px" onclick="wnRoutesSend(this, ${k})">${T.wn_send}</button></details>`;
}
async function wnRoutesSend(btn, k) {
  const pick = k == null ? WN.d.moves.map((m, i) => i) : [k];
  const moves = pick.map(i => { const m = WN.d.moves[i], q = wnRouteQty(i, m); return { from_shop_id: m.from_id, to_shop_id: m.to_id, lines: m.lines.map((l, j) => ({ product_id: l.product_id, quantity: wnNum(q[j]) })).filter(l => l.quantity > 0) }; }).filter(m => m.lines.length);
  if (!moves.length) { showMsg(T.wn_err_empty, false); return; }
  if (k == null && !confirm(wnT('send_q', { n: moves.reduce((a, m) => a + m.lines.length, 0), r: moves.length }))) return;
  btn.disabled = true; if (!(await wnSend(moves))) btn.disabled = false;
}
function wnCompare() {
  const L = WN.d.locations, max = Math.max(1, ...L.map(l => l.value)), tot = WN.d.total.value || 1;
  const rows = L.map(l => {
    const st = l.kind === 'store', cost = (l.rev - l.profit) / 30, rest = l.kind === 'main' ? l.value + ((L.find(x => x.kind === 'store') || {}).value || 0) : l.value, days = cost > 0 ? Math.round(rest / cost) : null;
    const rv = l.revision, rvT = !rv ? '' : rv.active ? T.wn_rv_now : rv.days == null ? T.wn_rv_never : wnT('rv_days', { n: rv.days }), id = l.kind === 'branch' ? l.id : 'null';
    return `<tr><td><b>${whhEsc(wnLocName(l))}</b>${l.pending ? `<small style="color:var(--wn-org)">${wnT('not_accepted', { n: l.pending.n })}</small>` : ''}<span class="wn-share"><i style="width:${Math.max(0, l.value / max * 100)}%"></i></span></td>
      <td data-l="${T.wn_t_money}"><b>${fmtShort(l.value)}</b><small>${Math.round(l.value / tot * 100)}%${wnUsd(l.value) ? ' · ' + wnUsd(l.value) : ''}</small></td>
      <td data-l="${T.wn_t_goods}">${whhQ(l.items)}<small>${whhQ(Math.round(l.l))} ${T.unit_l} · ${whhQ(Math.round(l.pc))} ${T.unit_pc}</small></td>
      <td data-l="${T.wn_t_sales}">${st ? '—' : fmtShort(l.rev)}<small>${st ? '' : '+' + fmtShort(l.profit)}</small></td>
      <td data-l="${T.wn_t_days}">${st || days == null ? '—' : wnT('days', { n: days })}</td>
      <td data-l="${T.wn_t_low}"><span class="${l.low + l.out ? 'r' : ''}">${l.low + l.out}</span></td>
      <td data-l="${T.wn_t_dead}">${fmtShort(l.dead_v)}<small>${wnT('n_goods', { n: l.dead })}</small></td>
    </tr><tr class="act"><td colspan="7"><div class="wn-acts" style="margin:0; align-items:center;"><button class="wn-b t" onclick="wnGoto('${l.key}')">${T.wn_goods}</button>${l.kind === 'branch' && l.on ? `<button class="wn-b" onclick="openShipModal(${l.id})">${T.wn_send}</button>` : ''}${st ? '' : `<button class="wn-b" onclick="wnRev(${id})">${T.whh_seg_rev}</button>`}${rvT ? `<small style="display:inline">${rvT}</small>` : ''}</div></td></tr>`;
  }).join('');
  return `<div style="overflow-x:auto"><table class="wn-cmp"><thead><tr><th>${T.wn_t_place}</th><th>${T.wn_t_money}</th><th>${T.wn_t_goods}</th><th>${T.wn_t_sales}</th><th>${T.wn_t_days}</th><th>${T.wn_t_low}</th><th>${T.wn_t_dead}</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}
function wnRev(id) { WHH.rShop = id; whhSeg('rev'); }

// после любого прихода, правки, списания, отправки старый код зовёт loadWarehouse() — обновляем и новый экран
if (WH_V2 && !IS_EMPLOYEE && typeof loadWarehouse === 'function') {
  const _lw = loadWarehouse;
  loadWarehouse = function () { const p = _lw.apply(this, arguments); if (WHH.seg === 'net' || WHH.seg === 'br') { WN.rcs = null; wnLoad(true); } else { WN.seq++; WN.busy = null; WN.d = null; }
    Promise.resolve(p).then(() => { if (WHH.seg === 'net' && WN.d && wnEl('wnHead')) wnHead(); });
    return p;
  };
}
</script>"""
