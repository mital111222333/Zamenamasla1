r"""
Склад — интерфейс: вкладки «Обзор · Товары · Движение · Ревизия», окно
приёмки («Принял»), окно ревизии, списание, плашка «Пришёл товар / Идёт
ревизия» на «Главной» и на «Складе». Вставляется в панель в webapp.py
(метки <!--__WH_HUB_*__-->). Текст проходит через Jinja, поэтому в JS и CSS
нет «{{», «{%» и «{#» (после «{» всегда пробел).
"""

# вкладки — сразу под заголовком раздела «Склад»
TOP_HTML = r"""
{% if not is_employee %}
{% if wh_v2 %}
<div id="wnBackBar" class="wn" style="display:none;"><button type="button" class="wn-back" onclick="whhSeg('net')"><i class="fa-solid fa-arrow-left"></i> {{ T.wn_back }}</button></div>
{% else %}
<div class="whh-seg" id="whhSeg">
  {% if not is_branch %}<button type="button" data-s="hub" onclick="whhSeg('hub')"><i class="fa-solid fa-gauge-high"></i><span>{{ T.whh_seg_hub }}</span></button>{% endif %}
  <button type="button" data-s="goods" onclick="whhSeg('goods')"><i class="fa-solid fa-boxes-stacked"></i><span>{{ T.whh_seg_goods }}</span></button>
  <!--__PRICES_SEG__-->
  <button type="button" data-s="journal" onclick="whhSeg('journal')"><i class="fa-solid fa-clock-rotate-left"></i><span>{{ T.whh_seg_journal }}</span></button>
  <button type="button" data-s="rev" onclick="whhSeg('rev')"><i class="fa-solid fa-clipboard-check"></i><span>{{ T.whh_seg_rev }}</span></button>
</div>
<div class="wh-add" id="whAddBar">
  <button type="button" class="wh-tbtn wh-tbtn-primary" onclick="openAddProductModal()"><i class="fa-solid fa-plus"></i> {{ T.wh_add_product }}</button>
  <button type="button" class="wh-tbtn" onclick="openImportModal()"><i class="fa-solid fa-file-excel" style="color:#15803D;"></i> {{ T.wha_excel }}</button>
  <a class="wh-tbtn" href="/api/products/import_template"><i class="fa-solid fa-download"></i> {{ T.wha_tpl }}</a>
</div>
{% endif %}
{% endif %}
<div class="whh-notice" id="whhNoticeWh"></div>
"""

# плашка на «Главной»
NOTICE_HTML = r"""<div class="whh-notice" id="whhNoticeHome"></div>"""

# сами вкладки «Обзор», «Движение», «Ревизия»
VIEWS_HTML = r"""
{% if not is_employee %}
{% if not is_branch %}
<div id="whhHubView" class="whh-view" style="display:none;">
  <div id="whhHub"><div class="card whh-skel"></div><div class="card whh-skel"></div></div>
</div>
{% endif %}
<div id="whhJournalView" class="whh-view" style="display:none;">
  <div class="card whh-jcard">
    {% if not is_branch %}<div class="whh-chips" id="whhJShops"></div>{% endif %}
    <div class="whh-chips whh-chips-sm" id="whhJTypes"></div>
    <div class="whh-chips whh-chips-sm" id="whhJDays"></div>
  </div>
  <div id="whhJList"></div>
</div>
<div id="whhRevView" class="whh-view" style="display:none;">
  {% if not is_branch %}<div class="whh-chips" id="whhRShops"></div>{% endif %}
  <div id="whhRev"></div>
</div>
{% endif %}
"""

MODALS_HTML = r"""
<div class="modal-overlay" id="whhRcModal">
  <div class="modal modal-wide whh-modal">
    <div id="whhRcBody"></div>
    <button class="close-btn" onclick="whhClose('whhRcModal')">{{ T.modal_close }}</button>
  </div>
</div>
<div class="modal-overlay" id="whhRevModal">
  <div class="modal modal-wide whh-modal">
    <div id="whhRvHead"></div>
    <div class="wh-search" style="margin:8px 0;"><i class="fa-solid fa-magnifying-glass"></i><input id="whhRvSearch" placeholder="{{ T.whs_search }}" oninput="whhRvList()" autocomplete="off"></div>
    <div class="whh-chips whh-chips-sm" id="whhRvCats"></div>
    <div id="whhRvList" class="whh-rvlist"></div>
    <div id="whhRvFoot"></div>
    <button class="close-btn" onclick="whhClose('whhRevModal')">{{ T.modal_close }}</button>
  </div>
</div>
<div class="modal-overlay" id="whhListModal">
  <div class="modal modal-wide whh-modal">
    <div id="whhListBody"></div>
    <button class="close-btn" onclick="whhClose('whhListModal')">{{ T.modal_close }}</button>
  </div>
</div>
{% if not is_branch and not is_employee %}
<div class="modal-overlay" id="whhWoModal">
  <div class="modal whh-modal" style="text-align:left;">
    <h3 style="text-align:center; margin-top:0;"><i class="fa-solid fa-trash-can" style="color:#DC2626;"></i> {{ T.whh_wo_title }}</h3>
    <div class="hint-text" style="text-align:center; margin:-6px 0 12px;">{{ T.whh_wo_hint }}</div>
    <div class="field" id="whhWoPickWrap"><label>{{ T.whh_wo_product }}</label><select id="whhWoProduct" onchange="whhWoCalc()"></select></div>
    <div class="whh-wo-name" id="whhWoName"></div>
    <div class="field"><label>{{ T.whh_wo_qty }} <span id="whhWoUnit"></span></label><input id="whhWoQty" type="number" min="0" step="0.5" inputmode="decimal" oninput="whhWoCalc()"></div>
    <div class="field"><label>{{ T.whh_wo_reason }}</label>
      <div class="whh-chips whh-chips-sm" id="whhWoReasons"></div>
    </div>
    <div class="field"><label>{{ T.whh_wo_note }}</label><input id="whhWoNote" maxlength="150" placeholder="{{ T.whh_wo_note_ph }}"></div>
    <div class="whh-wo-sum" id="whhWoSum"></div>
    <button class="submit" style="background:#DC2626;" onclick="whhWoSubmit()"><i class="fa-solid fa-trash-can"></i> {{ T.whh_wo_btn }}</button>
    <button class="close-btn" onclick="whhClose('whhWoModal')">{{ T.modal_close }}</button>
  </div>
</div>
{% endif %}
"""

CSS = r"""<style>
.whh-seg { display:flex; gap:4px; padding:3px; margin:0 0 12px; background:rgba(118,118,128,.12); border-radius:12px; }
.whh-seg button { flex:1 1 0; min-width:0; display:flex; align-items:center; justify-content:center; gap:6px; border:0; background:transparent; color:var(--text); font:inherit; font-size:13px; font-weight:600; padding:9px 4px; border-radius:9px; cursor:pointer; white-space:nowrap; }
.whh-seg button i { font-size:13px; opacity:.75; }
.whh-seg button.on { background:var(--card, #fff); box-shadow:0 1px 3px rgba(0,0,0,.12); }
@media (max-width:420px) { .whh-seg button { flex-direction:column; gap:3px; font-size:11.5px; padding:7px 2px; } }
html.gl .whh-seg { background:rgba(255,255,255,.06); }
html.gl .whh-seg button.on { background:rgba(255,255,255,.14); }
#view-warehouse.whh-x > .subtabs, #view-warehouse.whh-x > #whValues, #view-warehouse.whh-x > #whOwnView,
#view-warehouse.whh-x > #whStoreView, #view-warehouse.whh-x > #whBranchesView, #view-warehouse.whh-x > #whNetworkView { display:none !important; }
.whh-view .card { margin-bottom:12px; }
.whh-skel { height:120px; background:linear-gradient(90deg, rgba(148,163,184,.12), rgba(148,163,184,.22), rgba(148,163,184,.12)); background-size:200% 100%; animation:whhSk 1.2s infinite linear; }
@keyframes whhSk { from { background-position:200% 0; } to { background-position:-200% 0; } }
.whh-hero { background:linear-gradient(135deg,#0F52BA,#1E6FE8) !important; color:#fff; border:0 !important; }
.whh-hero .l { font-size:13px; opacity:.85; }
.whh-hero .v { font-size:32px; font-weight:800; letter-spacing:-.02em; line-height:1.15; margin:2px 0; }
.whh-hero .s { font-size:13px; opacity:.9; }
.whh-bar { display:flex; height:8px; border-radius:6px; overflow:hidden; margin:14px 0 10px; background:rgba(255,255,255,.2); }
.whh-bar i { display:block; height:100%; }
.whh-leg { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 230px), 1fr)); gap:6px 12px; font-size:12.5px; }
.whh-leg button { all:unset; display:flex; align-items:center; gap:6px; cursor:pointer; min-width:0; min-height:30px; }
.whh-leg button:before { content:""; flex:none; width:8px; height:8px; border-radius:3px; background:var(--c); }
.whh-leg span { overflow-wrap:anywhere; opacity:.95; }
.whh-leg b { margin-left:auto; white-space:nowrap; }
.whh-h { font-size:12px; font-weight:700; color:#64748B; text-transform:uppercase; letter-spacing:.05em; margin-bottom:6px; display:flex; align-items:center; gap:8px; }
.whh-h .n { background:#DC2626; color:#fff; border-radius:10px; padding:1px 7px; font-size:11px; letter-spacing:0; }
.whh-h a { margin-left:auto; color:#0F52BA; text-transform:none; letter-spacing:0; font-size:13px; cursor:pointer; }
.whh-row { display:flex; align-items:center; gap:11px; padding:10px 0; }
.whh-row + .whh-row { border-top:1px solid rgba(148,163,184,.18); }
.whh-ic { flex:none; width:36px; height:36px; border-radius:11px; display:flex; align-items:center; justify-content:center; font-size:15px; }
.whh-ic.r { background:rgba(220,38,38,.12); color:#DC2626; } .whh-ic.a { background:rgba(217,119,6,.14); color:#D97706; }
.whh-ic.g { background:rgba(22,163,74,.13); color:#16A34A; } .whh-ic.b { background:rgba(15,82,186,.12); color:#2563EB; }
.whh-ic.s { background:rgba(100,116,139,.13); color:#64748B; } .whh-ic.p { background:rgba(124,58,237,.12); color:#7C3AED; }
.whh-m { flex:1; min-width:0; }
.whh-m b { display:block; font-size:14.5px; line-height:1.3; }
.whh-m span { display:block; font-size:12.5px; color:#64748B; line-height:1.35; margin-top:1px; }
.whh-btn { flex:none; border:0; background:#0F52BA; color:#fff; font:inherit; font-size:12.5px; font-weight:700; padding:8px 12px; border-radius:11px; cursor:pointer; white-space:nowrap; }
.whh-btn.l { background:rgba(15,82,186,.1); color:#0F52BA; }
html.gl .whh-btn.l { background:rgba(255,255,255,.1); color:#9CC3FF; }
.whh-btn.w { width:100%; padding:13px; font-size:15px; margin-top:10px; }
.whh-btn.red { background:#DC2626; }
.whh-btn:disabled { opacity:.5; cursor:default; }
.whh-ok { color:#16A34A; font-weight:600; font-size:14px; padding:6px 0; }
.whh-locs { display:grid; grid-template-columns:1fr; gap:10px; margin-bottom:12px; }
@media (min-width:900px) { .whh-locs { grid-template-columns:1fr 1fr; } }
.whh-loc { display:flex; align-items:center; gap:12px; cursor:pointer; margin:0 !important; }
.whh-ring { flex:none; width:54px; height:54px; border-radius:50%; display:flex; align-items:center; justify-content:center; }
.whh-ring span { width:43px; height:43px; border-radius:50%; background:var(--card, #fff); display:flex; align-items:center; justify-content:center; font-weight:800; font-size:13px; }
html.gl .whh-ring span { background:#141b36; }
.whh-loc .whh-m b { font-size:15.5px; }
.whh-tags { display:flex; gap:5px; flex-wrap:wrap; margin-top:5px; }
.whh-tags em { font-style:normal; font-size:11.5px; font-weight:700; padding:2px 8px; border-radius:8px; }
.whh-tags .r { background:rgba(220,38,38,.12); color:#B91C1C; } .whh-tags .a { background:rgba(217,119,6,.14); color:#B45309; }
.whh-tags .s { background:rgba(100,116,139,.13); color:#475569; } .whh-tags .p { background:rgba(124,58,237,.12); color:#6D28D9; }
.whh-tags .g { background:rgba(22,163,74,.13); color:#15803D; }
.whh-big { flex:none; text-align:right; font-weight:800; font-size:16px; }
.whh-big small { display:block; font-size:11px; color:#94A3B8; font-weight:600; }
.wh-add { display:grid; grid-template-columns:1.3fr 1fr 1fr; gap:8px; margin-bottom:12px; }
.wh-add .wh-tbtn { min-height:46px; display:flex; align-items:center; justify-content:center; gap:7px; font-size:14px; text-decoration:none; }
@media (max-width:600px) { .wh-add { grid-template-columns:1fr 1fr; } .wh-add .wh-tbtn { white-space:normal; line-height:1.2; font-size:13px; } .wh-add .wh-tbtn-primary { grid-column:1 / -1; font-size:15px; } }
.whh-acts { display:grid; grid-auto-flow:column; grid-auto-columns:minmax(0, 1fr); gap:8px; margin-bottom:12px; }
.whh-act { border:0; background:var(--card, #fff); border-radius:16px; padding:12px 4px; display:flex; flex-direction:column; align-items:center; gap:6px; font:inherit; font-size:12px; font-weight:600; color:var(--text); cursor:pointer; box-shadow:0 1px 3px rgba(15,23,42,.06); }
.whh-act i { font-size:18px; color:#0F52BA; }
.whh-act.red i { color:#DC2626; }
html.gl .whh-act { background:rgba(255,255,255,.06); }
.whh-chips { display:flex; gap:6px; overflow-x:auto; padding:2px 0 8px; scrollbar-width:none; }
.whh-chips::-webkit-scrollbar { display:none; }
.whh-chips button { flex:none; border:1px solid var(--border); background:var(--card, #fff); color:var(--text); font:inherit; font-size:13px; font-weight:600; padding:7px 12px; border-radius:18px; cursor:pointer; white-space:nowrap; }
.whh-chips button.on { background:#0F52BA; border-color:#0F52BA; color:#fff; }
.whh-chips-sm button { font-size:12.5px; padding:6px 11px; min-height:32px; }
.whh-chips button.warn { border-color:#FCA5A5; color:#B91C1C; }
.whh-chips button.warn.on { background:#B91C1C; border-color:#B91C1C; color:#fff; }
html.gl .whh-chips button { background:rgba(255,255,255,.05); }
.whh-day { font-size:12px; font-weight:700; color:#94A3B8; padding:4px 4px 6px; text-transform:uppercase; letter-spacing:.04em; }
.whh-q { flex:none; text-align:right; font-weight:800; font-size:14px; white-space:nowrap; }
.whh-q small { display:block; font-size:11px; color:#94A3B8; font-weight:600; }
.whh-q.minus { color:#DC2626; } .whh-q.plus { color:#16A34A; }
.whh-st { display:inline-block; font-size:11.5px; font-weight:700; padding:2px 7px; border-radius:7px; margin-top:4px; }
.whh-st.wait { background:rgba(217,119,6,.14); color:#B45309; }
.whh-st.ok { background:rgba(22,163,74,.13); color:#15803D; }
.whh-st.diff { background:rgba(220,38,38,.12); color:#B91C1C; }
.whh-notice:empty { display:none; }
.whh-notice { margin:0 0 12px; }
.whh-nt { display:flex; align-items:center; gap:12px; padding:13px 14px; border-radius:16px; background:#FFF7E6; border:1px solid #FCD9A8; margin-bottom:8px; color:#7C2D12; }
.whh-nt.rv { background:#EEF4FF; border-color:#C7D7FE; color:#1E3A8A; }
.whh-nt .whh-m span { color:inherit; opacity:.8; }
html.gl .whh-nt { background:rgba(245,158,11,.14); border-color:rgba(245,158,11,.35); color:#FDE68A; }
html.gl .whh-nt.rv { background:rgba(59,130,246,.14); border-color:rgba(59,130,246,.35); color:#BFDBFE; }
.whh-modal { text-align:left !important; max-height:88vh; overflow-y:auto; }
.whh-modal h3 { margin-top:0; }
.whh-more { display:block; width:100%; margin:0 0 12px; }
.whh-rcl { display:flex; align-items:center; gap:10px; padding:10px 0; flex-wrap:wrap; }
.whh-rcl + .whh-rcl { border-top:1px solid rgba(148,163,184,.2); }
.whh-rcl .whh-m { flex:1 1 110px; min-width:0; }
.whh-rcl.bad { background:rgba(220,38,38,.05); }
.whh-qty { flex:none; display:flex; align-items:center; border:1.5px solid #CBD5E1; border-radius:12px; overflow:hidden; background:var(--card, #fff); }
.whh-qty button { width:34px !important; min-width:0 !important; height:38px !important; min-height:0 !important; padding:0 !important; margin:0 !important; border:0 !important; border-radius:0 !important; box-shadow:none !important; background:transparent !important; color:#0F52BA !important; font-size:20px !important; font-weight:800; cursor:pointer; font-family:inherit; line-height:1; }
.whh-qty button:disabled { opacity:.35; }
.whh-qty input { width:52px !important; min-width:0 !important; border:0 !important; border-radius:0 !important; padding:0 !important; margin:0 !important; box-shadow:none !important; text-align:center; font-size:16px !important; font-weight:800; height:38px !important; min-height:0 !important; font-family:inherit; background:transparent !important; color:var(--text); -moz-appearance:textfield; outline:none; }
.whh-qty input::-webkit-outer-spin-button, .whh-qty input::-webkit-inner-spin-button { -webkit-appearance:none; margin:0; }
html.gl .whh-qty { background:rgba(255,255,255,.05); border-color:rgba(255,255,255,.2); }
.whh-lnote { flex:1 1 100%; }
.whh-lnote input { width:100%; box-sizing:border-box; }
.whh-diff { flex:none; width:58px; text-align:right; font-size:12.5px; font-weight:800; }
.whh-sum { background:#0F172A; color:#fff; border-radius:16px; padding:13px 15px; margin:10px 0 4px; }
.whh-sum div { display:flex; justify-content:space-between; font-size:13.5px; padding:2px 0; gap:10px; }
.whh-rvlist { max-height:52vh; overflow-y:auto; }
.whh-prog { height:8px; background:rgba(148,163,184,.25); border-radius:5px; overflow:hidden; margin:8px 0 4px; }
.whh-prog i { display:block; height:100%; background:#0F52BA; }
.whh-wo-name { font-weight:700; font-size:15px; margin:-2px 0 10px; }
.whh-wo-sum { font-size:13.5px; color:#B91C1C; font-weight:700; margin:4px 0 6px; min-height:18px; }
.whh-mut { color:#64748B; font-size:13px; }
.whh-tbl { width:100%; border-collapse:collapse; font-size:13px; }
.whh-tbl td { padding:8px 4px; border-top:1px solid rgba(148,163,184,.2); vertical-align:top; }
.whh-tbl td:last-child { text-align:right; font-weight:700; white-space:nowrap; }
</style>"""

JS = r"""<script>
// ================= Склад: Обзор / Движение / Ревизия / Приёмка =================
const WHH = { seg: null, hub: null, jShop: null, jDays: 7, jShown: 80, jType: 'all', jEvents: [], jSeq: 0,
  rShop: null, rv: null, rvCat: 'all', rvShop: null, rc: null, notice: { receipts: [], revision: null },
  woProducts: [], woReason: 'spill', woShop: null, listItems: [], rvWait: {}, revSeq: 0 };
const WHH_OWNER = !IS_EMPLOYEE && !IS_BRANCH;
function whhEsc(s) { return escapeHtml(String(s == null ? '' : s)); }
function whhQ(q) { return (Math.round((Number(q) || 0) * 1000) / 1000).toLocaleString('ru-RU'); }
function whhU(u) { return whUnit(u); }
function whhMoney(v) { return fmtShort(v) + ' ' + T.currency; }
function whhTime(ts) { ts = String(ts || ''); return ts.length >= 16 ? ts.slice(11, 16) : ''; }
function whhDate(ts) { ts = String(ts || ''); return ts.length >= 10 ? `${ts.slice(8, 10)}.${ts.slice(5, 7)}` : ''; }
function whhDayLabel(d) {
  const t = new Date(); const pad = n => String(n).padStart(2, '0');
  const iso = x => `${x.getFullYear()}-${pad(x.getMonth() + 1)}-${pad(x.getDate())}`;
  if (d === iso(t)) return T.whh_today;
  const y = new Date(t); y.setDate(t.getDate() - 1);
  if (d === iso(y)) return T.whh_yesterday;
  return `${d.slice(8, 10)}.${d.slice(5, 7)}.${d.slice(0, 4)}`;
}
async function whhGet(url) {
  try { const r = await fetch(url); return await r.json(); } catch (e) { return { ok: false, error: 'net' }; }
}
async function whhPost(url, body) {
  try {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
    return await r.json();
  } catch (e) { return { ok: false, error: 'net' }; }
}
function whhErr(d) { return T['whh_err_' + (d && d.error)] || (d && d.error) || T.msg_error; }
function whhOpen(id) { const m = document.getElementById(id); if (m) m.classList.add('open'); }
function whhClose(id) { const m = document.getElementById(id); if (m) m.classList.remove('open'); }

// ---------- вкладки ----------
// «Добавить товар» — вверху «Обзора» и «Товаров»; товар попадает на основной
// склад, поэтому на складах филиалов и магазина кнопок нет
function whAddBarSync() {
  const el = document.getElementById('whAddBar');
  if (el) el.style.display = WHH.seg === 'hub' || (WHH.seg === 'goods' && (WH.sub || 'own') === 'own') ? '' : 'none';
}
function whhSeg(s) {
  const view = document.getElementById('view-warehouse');
  const seg = document.getElementById('whhSeg');
  if (!view || (!seg && !WH_V2)) return;
  // новый «Склад» — без вкладок: свой экран, а «История» и «Ревизия» открываются с него
  if (WH_V2) s = s === 'journal' || s === 'rev' ? s : 'net';
  else if (!seg.querySelector(`[data-s="${s}"]`)) s = 'goods';
  WHH.seg = s;
  try { sessionStorage.setItem('whh_seg', s); } catch (e) {}
  if (seg) seg.querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.s === s));
  view.classList.toggle('whh-x', WH_V2 || s !== 'goods');
  [['hub', 'whhHubView'], ['journal', 'whhJournalView'], ['rev', 'whhRevView'], ['net', 'wnView'], ['prices', 'ncView']].forEach(([k, id]) => {
    const el = document.getElementById(id); if (el) el.style.display = s === k ? 'block' : 'none';
  });
  whAddBarSync();
  const bar = document.getElementById('wnBackBar'); if (bar) bar.style.display = s === 'net' ? 'none' : '';
  if (s === 'hub') whhLoadHub();
  if (s === 'journal') whhLoadJournal();
  if (s === 'rev') whhLoadRev();
  if (s === 'prices') ncLoad();
  if (s === 'net') wnShow();
}
function whhGoods(kind, id) {
  if (WH_V2) { wnGoto(kind === 'store' ? 's' : kind === 'branch' && id ? 'b' + id : kind === 'table' ? 'all' : 'm'); return; }
  whhSeg('goods');
  if (kind === 'store' && document.getElementById('subwh-store')) showWhSubTab('store');
  else if (kind === 'branch') { showWhSubTab('branches'); if (id) selectWhBranch(id); }
  else if (kind === 'table' && document.getElementById('subwh-network')) showWhSubTab('network');
  else showWhSubTab('own');
  whToGoods();
}
function whhInitSeg() {
  if (!WH_V2 && !document.getElementById('whhSeg')) return;
  let s = null;
  try { s = sessionStorage.getItem('whh_seg'); } catch (e) {}
  whhSeg(s || (WHH_OWNER ? 'hub' : 'goods'));
}

// ---------- Обзор ----------
async function whhLoadHub() {
  const box = document.getElementById('whhHub');
  if (!box) return;
  const d = await whhGet('/api/wh/hub');
  if (!d.ok) { box.innerHTML = `<div class="card whh-mut">${whhEsc(whhErr(d))}</div>`; return; }
  WHH.hub = d;
  whhRenderHub();
}
function whhRing(h) {
  const n = h.n || 1;
  const ok = h.ok / n * 100, low = (h.low + h.dead) / n * 100;
  const col = h.pct >= 80 ? '#16A34A' : (h.pct >= 60 ? '#D97706' : '#DC2626');
  return `<div class="whh-ring" style="background:conic-gradient(#22C55E 0 ${ok}%, #F59E0B ${ok}% ${ok + low}%, #EF4444 ${ok + low}% 100%)"><span style="color:${col}">${h.n ? h.pct + '%' : '—'}</span></div>`;
}
function whhLocName(l) {
  if (l.kind === 'main') return WHH.hub.store_on || WHH.hub.has_branches ? T.whh_loc_main : T.whh_loc_my;
  if (l.kind === 'store') return T.st_tab;
  return l.name;
}
function whhRenderHub() {
  const d = WHH.hub, box = document.getElementById('whhHub');
  const tot = d.values.total || {};
  const colors = ['#FFFFFF', '#7DE3F4', '#FCD34D', '#86EFAC', '#F9A8D4', '#C4B5FD', '#FDBA74'];
  const locs = d.locations;
  const sum = locs.reduce((a, l) => a + Math.max(l.value || 0, 0), 0) || 1;
  let html = '';
  // деньги в товаре
  html += `<div class="card whh-hero">
    <div class="l">${T.whh_money_in_goods}</div>
    <div class="v">${whhMoney(tot.value || 0)}</div>
    <div class="s">${USD_RATE > 0 ? '≈ ' + fmtUsdShort(Math.round((tot.value || 0) / USD_RATE)) + ' · ' : ''}${T.whh_can_earn} +${whhMoney(tot.margin || 0)}</div>
    ${locs.length > 1 ? `<div class="whh-bar">${locs.map((l, i) => `<i style="width:${Math.max(l.value || 0, 0) / sum * 100}%;background:${colors[i % colors.length]}"></i>`).join('')}</div>
    <div class="whh-leg">${locs.map((l, i) => `<button type="button" style="--c:${colors[i % colors.length]}" onclick="whhGoods('${l.kind}', ${l.id})"><span>${whhEsc(whhLocName(l))}</span><b>${fmtShort(l.value || 0)}</b></button>`).join('')}</div>` : ''}
  </div>`;
  // быстрые действия
  html += `<div class="whh-acts">
    <button type="button" class="whh-act" onclick="whhOpenOrder()"><i class="fa-solid fa-cart-shopping"></i>${T.whh_act_order}</button>
    ${d.has_branches ? `<button type="button" class="whh-act" onclick="openShipModal()"><i class="fa-solid fa-truck"></i>${T.whh_act_ship}</button>` : (d.store_on ? `<button type="button" class="whh-act" onclick="openStoreMove()"><i class="fa-solid fa-dolly"></i>${T.whh_act_store}</button>` : '')}
    <button type="button" class="whh-act" onclick="whhSeg('rev')"><i class="fa-solid fa-clipboard-check"></i>${T.whh_seg_rev}</button>
    <button type="button" class="whh-act red" onclick="whhOpenWo()"><i class="fa-solid fa-trash-can"></i>${T.whh_act_wo}</button>
  </div>`;
  // требует внимания
  const rows = [];
  const row = (ic, cls, title, sub, btn) => rows.push(`<div class="whh-row"><div class="whh-ic ${cls}"><i class="fa-solid ${ic}"></i></div><div class="whh-m"><b>${title}</b>${sub ? `<span>${sub}</span>` : ''}</div>${btn || ''}</div>`);
  d.diffs.forEach(r => row('fa-triangle-exclamation', 'r', T.whh_att_diff.replace('{shop}', whhEsc(r.to_name)),
    `${whhEsc(r.accepted_by || '')} · ${whhDate(r.accepted_at)} ${whhTime(r.accepted_at)}${r.diff_value ? ' · ' + (r.diff_value < 0 ? '−' : '+') + whhMoney(Math.abs(r.diff_value)) : ''}`,
    `<button class="whh-btn l" onclick="whhOpenReceipt(${r.id})">${T.whh_btn_view}</button>`));
  d.revisions_submitted.forEach(r => row('fa-clipboard-check', 'b', T.whh_att_rev_submitted.replace('{shop}', whhEsc(r.name)), T.whh_att_rev_submitted_sub,
    `<button class="whh-btn" onclick="whhOpenRev(${r.shop_id})">${T.whh_btn_check}</button>`));
  d.pending.filter(p => p.shop_id !== d.locations[0].id).forEach(p => row('fa-box-open', 'a', T.whh_att_pending.replace('{shop}', whhEsc(p.name)).replace('{n}', p.n),
    T.whh_att_pending_sub.replace('{t}', `${whhDate(p.first)} ${whhTime(p.first)}`),
    `<button class="whh-btn l" onclick="whhOpenReceiptsList(${p.shop_id})">${T.whh_btn_view}</button>`));
  if (d.urgent_n) {
    const u = d.urgent[0];
    const where = d.has_branches ? ` · ${whhEsc(u.is_head ? T.whh_loc_main : u.shop)}` : '';
    row('fa-battery-quarter', 'r', T.whh_att_urgent.replace('{n}', d.urgent_n),
      `${whhEsc(u.name)}${where} — ${u.status === 'out' ? T.whh_out : T.whh_days_left.replace('{d}', u.days_left)}`,
      `<button class="whh-btn" onclick="whhOpenUrgent()">${T.whh_btn_list}</button>`);
  }
  d.moves.forEach(m => row('fa-right-left', 'p', T.whh_att_move.replace('{shop}', whhEsc(m.to)),
    m.lines.slice(0, 2).map(l => `${whhEsc(l.name)} ${whhQ(l.qty)} ${whhU(l.unit)}`).join(', ') + (m.lines.length > 2 ? ` ${T.whh_and_more.replace('{n}', m.lines.length - 2)}` : ''),
    `<button class="whh-btn" onclick="openShipModal(${m.to_id})">${T.whh_btn_send}</button>`));
  if (d.store_suggest) row('fa-store', 'b', T.whh_att_store.replace('{n}', d.store_suggest), T.whh_att_store_sub,
    `<button class="whh-btn l" onclick="openStoreMove()">${T.whh_btn_move}</button>`);
  if (d.dead.n) row('fa-snowflake', 's', T.whh_att_dead.replace('{v}', whhMoney(d.dead.value)), T.whh_att_dead_sub.replace('{n}', d.dead.n),
    `<button class="whh-btn l" onclick="whhOpenDead()">${T.whh_btn_list}</button>`);
  if (d.missing_price) row('fa-tag', 'a', T.whh_att_noprice.replace('{n}', d.missing_price), T.whh_att_noprice_sub,
    `<button class="whh-btn l" onclick="whhGoods('main')">${T.whh_btn_fix}</button>`);
  const rvName = r => whhEsc(r.shop_id === d.locations[0].id ? whhLocName(d.locations[0]) : r.name);
  if (d.revisions_due.length === 1) {
    const r = d.revisions_due[0];
    row('fa-clipboard-list', 'b', r.days == null ? T.whh_att_rev_never.replace('{shop}', rvName(r)) : T.whh_att_rev_old.replace('{shop}', rvName(r)).replace('{d}', r.days),
      T.whh_att_rev_sub, `<button class="whh-btn l" onclick="whhOpenRev(${r.shop_id})">${T.whh_btn_start}</button>`);
  } else if (d.revisions_due.length > 1) {
    row('fa-clipboard-list', 'b', T.whh_att_rev_many.replace('{n}', d.revisions_due.length),
      d.revisions_due.map(rvName).join(', '), `<button class="whh-btn l" onclick="whhSeg('rev')">${T.whh_btn_start}</button>`);
  }
  html += `<div class="card"><div class="whh-h">${T.whh_attention}${rows.length ? `<span class="n">${rows.length}</span>` : ''}</div>
    ${rows.length ? rows.join('') : `<div class="whh-ok"><i class="fa-solid fa-circle-check"></i> ${T.whs_att_ok}</div>`}</div>`;
  // склады карточками
  if (locs.length > 1) {
    html += `<div class="whh-h" style="margin:4px 4px 8px;">${T.whh_locations}${d.has_branches ? `<a onclick="whhGoods('table')">${T.whh_table} →</a>` : ''}</div><div class="whh-locs">` + locs.map(l => {
      const h = l.health || {};
      const tags = [];
      if (h.out) tags.push(`<em class="r">${T.whh_tag_out.replace('{n}', h.out)}</em>`);
      if (h.low) tags.push(`<em class="a">${(l.kind === 'store' ? T.whh_tag_take : T.whh_tag_low).replace('{n}', h.low)}</em>`);
      if (h.dead) tags.push(`<em class="s">${T.whh_tag_dead.replace('{n}', h.dead)}</em>`);
      if (l.pending) tags.push(`<em class="a">${T.whh_tag_pending.replace('{n}', l.pending.n)}</em>`);
      if (l.revision && l.revision.shortage_value) tags.push(`<em class="p">${T.whh_tag_short.replace('{v}', fmtShort(l.revision.shortage_value))}</em>`);
      if (!tags.length) tags.push(`<em class="g">${T.whh_tag_ok}</em>`);
      const rev = l.revision ? (l.revision.days == null ? T.whh_rev_never : T.whh_rev_ago.replace('{d}', l.revision.days)) : '';
      return `<div class="card whh-loc" onclick="whhGoods('${l.kind}', ${l.id})">${whhRing(h)}
        <div class="whh-m"><b>${whhEsc(whhLocName(l))}</b><span>${T.whh_items.replace('{n}', h.n || 0)}${rev ? ' · ' + rev : ''}</span><div class="whh-tags">${tags.join('')}</div></div>
        <div class="whh-big">${fmtShort(l.value || 0)}${USD_RATE > 0 ? `<small>${fmtUsdShort(Math.round((l.value || 0) / USD_RATE))}</small>` : ''}</div></div>`;
    }).join('') + '</div>';
  }
  // что заказать
  html += `<div class="card"><div class="whh-h">${T.whh_order_title}${d.order_n ? `<a onclick="whhOpenOrder()">${T.whh_all_list} →</a>` : ''}</div>` +
    (d.order.length ? d.order.slice(0, 5).map(o => `<div class="whh-row"><div class="whh-m"><b>${whhEsc(o.name)}</b><span>${T.whh_sells_per_day.replace('{q}', whhQ(o.per_day) + ' ' + whhU(o.unit))} · ${T.whh_now_have} ${whhQ(o.stock)} ${whhU(o.unit)}</span></div><div class="whh-q">${whhQ(o.qty)} ${whhU(o.unit)}</div></div>`).join('')
      : `<div class="whh-mut">${T.whh_order_empty}</div>`) + `</div>`;
  box.innerHTML = html;
}
function whhOpenList(title, bodyHtml) {
  document.getElementById('whhListBody').innerHTML = `<h3 style="text-align:center;">${title}</h3>${bodyHtml}`;
  whhOpen('whhListModal');
}
function whhOpenUrgent() {
  const d = WHH.hub; if (!d) return;
  whhOpenList(T.whh_att_urgent.replace('{n}', d.urgent_n), `<table class="whh-tbl">${d.urgent.map(u => `<tr><td><b>${whhEsc(u.name)}</b>${d.has_branches ? `<br><span class="whh-mut">${whhEsc(u.is_head ? T.whh_loc_main : u.shop)}</span>` : ''}</td><td>${whhQ(u.qty)} ${whhU(u.unit)}<br><span class="whh-mut" style="font-weight:600">${u.status === 'out' ? T.whh_out : T.whh_days_left.replace('{d}', u.days_left)}</span></td></tr>`).join('')}</table>
    <button class="whh-btn w" onclick="whhClose('whhListModal'); whhOpenOrder();"><i class="fa-solid fa-cart-shopping"></i> ${T.whh_act_order}</button>`);
}
function whhOpenDead() {
  const d = WHH.hub; if (!d) return;
  whhOpenList(T.whh_att_dead.replace('{v}', whhMoney(d.dead.value)), `<div class="hint-text" style="margin-bottom:8px;">${T.whh_dead_hint}</div><table class="whh-tbl">${d.dead.top.map(x => `<tr><td><b>${whhEsc(x.name)}</b>${d.has_branches ? `<br><span class="whh-mut">${whhEsc(x.shop)}</span>` : ''}</td><td>${whhQ(x.qty)} ${whhU(x.unit)}<br><span class="whh-mut">${whhMoney(x.value)}</span></td></tr>`).join('')}</table>`);
}
// общий заказ на всю сеть — то же окно «Список закупки» (Telegram / копировать / заказ поставщику)
function whhOpenOrder() {
  const d = WHH.hub;
  if (!d) { whhLoadHub().then(() => WHH.hub && whhOpenOrder()); return; }
  const items = d.order.map((o, i) => ({ id: 'n' + i, pid: o.product_id, name: o.name, unit: o.unit, stock_qty: o.stock, per_day: o.per_day,
    reorder_qty: o.qty, supplier_id: o.supplier_id }));
  document.getElementById('purchaseListBody').innerHTML = (d.has_branches ? `<div class="hint-text" style="margin-bottom:8px;">${T.whh_order_net_hint}</div>` : '') +
    (items.length ? items.map(p => `
    <div class="pl-row">
      <input type="checkbox" id="pl_on_${p.id}" checked>
      <div class="pl-name"><b>${whhEsc(p.name)}</b><span>${T.whs_now} ${whhQ(p.stock_qty)} ${whhU(p.unit)} · ~${whhQ(p.per_day)}${T.whs_per_day}</span></div>
      <input type="number" id="pl_qty_${p.id}" value="${p.reorder_qty || ''}" placeholder="${T.whn_qty}" min="0">
      <span style="font-size:12px; color:#64748B;">${whhU(p.unit)}</span>
    </div>`).join('') : `<div class="hint-text" style="padding:10px 0;">${T.whs_purchase_empty}</div>`);
  WH.purchaseItems = items;
  WH.purchaseShopName = ((document.querySelector('.side-shop') || {}).textContent || '').trim();
  const orderBtn = document.getElementById('plOrderBtn');
  if (orderBtn) orderBtn.style.display = '';
  document.getElementById('purchaseListModal').classList.add('open');
}

// ---------- приёмка ----------
async function whhOpenReceiptsList(shopId) {
  const d = await whhGet('/api/wh/receipts');
  if (!d.ok) { showMsg(whhErr(d), false); return; }
  const list = d.receipts.filter(r => !shopId || r.to_id === shopId);
  whhOpenList(T.whh_receipts, list.length ? list.map(r => whhRcCard(r)).join('') : `<div class="whh-mut">${T.whh_nothing}</div>`);
}
function whhRcStatus(r) {
  if (r.status === 'pending') return `<span class="whh-st wait">⚠ ${T.whh_rc_wait}</span>`;
  if (r.status === 'diff') return `<span class="whh-st diff">≠ ${T.whh_rc_diff_by.replace('{who}', whhEsc(r.accepted_by || ''))} · ${whhDate(r.accepted_at)} ${whhTime(r.accepted_at)}</span>`;
  return `<span class="whh-st ok">✓ ${T.whh_rc_ok_by.replace('{who}', whhEsc(r.accepted_by || ''))} · ${whhDate(r.accepted_at)} ${whhTime(r.accepted_at)}</span>`;
}
function whhRcCard(r) {
  return `<div class="whh-row" style="cursor:pointer" onclick="whhOpenReceipt(${r.id})"><div class="whh-ic ${r.status === 'pending' ? 'a' : (r.status === 'diff' ? 'r' : 'g')}"><i class="fa-solid fa-box-open"></i></div>
    <div class="whh-m"><b>№${r.id} · ${whhEsc(r.from_name)} → ${whhEsc(r.to_name)}</b><span>${T.whh_positions.replace('{n}', r.positions)} · ${T.whh_sent} ${whhDate(r.created_at)} ${whhTime(r.created_at)}${r.created_by ? ' · ' + whhEsc(r.created_by) : ''}</span>${whhRcStatus(r)}</div>
    ${r.diff_value ? `<div class="whh-q ${r.diff_value < 0 ? 'minus' : 'plus'}">${r.diff_value < 0 ? '−' : '+'}${fmtShort(Math.abs(r.diff_value))}</div>` : ''}</div>`;
}
async function whhOpenReceipt(id) {
  const d = await whhGet('/api/wh/receipts/' + id);
  if (!d.ok) { showMsg(whhErr(d), false); return; }
  WHH.rc = d.receipt;
  whhClose('whhListModal');
  whhClose('whhRcModal');
  whhRenderReceipt();
  whhOpen('whhRcModal');
}
function whhWho() {
  let w = '';
  try { w = localStorage.getItem('whh_who') || ''; } catch (e) {}
  return w;
}
function whhRenderReceipt() {
  const r = WHH.rc, body = document.getElementById('whhRcBody');
  const pending = r.status === 'pending';
  const head = `<h3 style="text-align:center;"><i class="fa-solid fa-box-open" style="color:#D97706;"></i> ${T.whh_rc_title.replace('{n}', r.id)}</h3>
    <div class="hint-text" style="text-align:center; margin:-6px 0 10px;">${whhEsc(r.from_name)} → <b>${whhEsc(r.to_name)}</b> · ${whhDate(r.created_at)} ${whhTime(r.created_at)}${r.created_by ? ' · ' + T.whh_sent_by.replace('{who}', whhEsc(r.created_by)) : ''}</div>`;
  if (!pending || !r.can_accept) {
    body.innerHTML = head + `<div style="text-align:center; margin-bottom:8px;">${whhRcStatus(r)}</div>` +
      (pending ? `<div class="hint-text" style="text-align:center; margin-bottom:6px;">${T.whh_rc_wait_branch}</div>` : '') +
      r.lines.map(l => {
        const got = l.recv_qty == null ? l.qty : l.recv_qty, diff = got - l.qty;
        return `<div class="whh-rcl ${Math.abs(diff) > 1e-9 ? 'bad' : ''}"><div class="whh-m"><b>${whhEsc(l.name)}</b><span>${T.whh_rc_sent_qty.replace('{q}', whhQ(l.qty) + ' ' + whhU(l.unit))} · ${T.whh_rc_got_qty.replace('{q}', whhQ(got) + ' ' + whhU(l.unit))}${l.note ? ' · «' + whhEsc(l.note) + '»' : ''}</span></div>
          <div class="whh-diff" style="color:${Math.abs(diff) > 1e-9 ? '#DC2626' : '#16A34A'}">${Math.abs(diff) > 1e-9 ? (diff > 0 ? '+' : '−') + whhQ(Math.abs(diff)) + ' ' + whhU(l.unit) : '✓'}</div></div>`;
      }).join('') + (r.note ? `<div class="whh-sum"><div><span>${T.whh_rc_note}</span></div><div><b>${whhEsc(r.note)}</b></div></div>` : '') +
      (r.diff_value ? `<div class="whh-sum"><div><span>${T.whh_rc_diff_sum}</span><b>${r.diff_value < 0 ? '−' : '+'}${whhMoney(Math.abs(r.diff_value))}</b></div></div>` : '');
    return;
  }
  body.innerHTML = head + `<div class="hint-text" style="margin-bottom:6px;">${T.whh_rc_hint}</div>` +
    r.lines.map((l, i) => `<div class="whh-rcl" id="whhRcl${i}"><div class="whh-m"><b>${whhEsc(l.name)}</b><span>${T.whh_rc_sent_qty.replace('{q}', whhQ(l.qty) + ' ' + whhU(l.unit))}</span></div>
      <div class="whh-qty"><button type="button" onclick="whhRcStep(${i}, -1)">−</button><input type="number" inputmode="decimal" min="0" step="any" id="whhRcQ${i}" value="${l.qty}" oninput="whhRcDiff(${i})"><button type="button" onclick="whhRcStep(${i}, 1)">+</button></div>
      <div class="whh-diff" id="whhRcD${i}" style="color:#16A34A">✓</div>
      <div class="whh-lnote" id="whhRcNW${i}" style="display:none;"><input id="whhRcN${i}" maxlength="200" placeholder="${T.whh_rc_line_note_ph}"></div></div>`).join('') +
    `<div class="field" style="margin-top:10px;"><label>${T.whh_rc_who}</label><input id="whhRcWho" maxlength="60" value="${whhEsc(whhWho())}" placeholder="${T.whh_rc_who_ph}"></div>
     <div class="field"><label>${T.whh_rc_note_label}</label><input id="whhRcNote" maxlength="300" placeholder="${T.whh_rc_note_ph}"></div>
     <div id="whhRcSum"></div>
     <button class="whh-btn w" id="whhRcBtn" onclick="whhRcAccept()"><i class="fa-solid fa-check"></i> ${T.whh_rc_accept}</button>`;
}
function whhRcStep(i, s) {
  const el = document.getElementById('whhRcQ' + i);
  const step = WHH.rc.lines[i].unit === 'l' ? 0.5 : 1;
  el.value = Math.max(0, Math.round(((parseFloat(el.value) || 0) + s * step) * 1000) / 1000);
  whhRcDiff(i);
}
function whhRcDiff(i) {
  const l = WHH.rc.lines[i];
  const q = parseFloat(document.getElementById('whhRcQ' + i).value);
  const d = (isNaN(q) ? 0 : q) - l.qty;
  const bad = Math.abs(d) > 1e-9;
  const el = document.getElementById('whhRcD' + i);
  el.textContent = bad ? (d > 0 ? '+' : '−') + whhQ(Math.abs(d)) + ' ' + whhU(l.unit) : '✓';
  el.style.color = bad ? '#DC2626' : '#16A34A';
  document.getElementById('whhRcl' + i).classList.toggle('bad', bad);
  document.getElementById('whhRcNW' + i).style.display = bad ? '' : 'none';
  const anyBad = WHH.rc.lines.some((x, k) => { const v = parseFloat(document.getElementById('whhRcQ' + k).value); return Math.abs((isNaN(v) ? 0 : v) - x.qty) > 1e-9; });
  const btn = document.getElementById('whhRcBtn');
  if (btn) btn.innerHTML = anyBad ? `<i class="fa-solid fa-triangle-exclamation"></i> ${T.whh_rc_accept_diff}` : `<i class="fa-solid fa-check"></i> ${T.whh_rc_accept}`;
  if (btn) btn.classList.toggle('red', anyBad);
}
async function whhRcAccept() {
  const r = WHH.rc;
  const who = (document.getElementById('whhRcWho').value || '').trim();
  if (!who) { showMsg(T.whh_err_who, false); document.getElementById('whhRcWho').focus(); return; }
  const lines = [];
  for (let i = 0; i < r.lines.length; i++) {
    const v = parseFloat(document.getElementById('whhRcQ' + i).value);
    if (isNaN(v) || v < 0) { showMsg(T.whh_err_bad_qty, false); return; }
    const note = (document.getElementById('whhRcN' + i).value || '').trim();
    if (Math.abs(v - r.lines[i].qty) > 1e-9 && !note) { showMsg(T.whh_rc_need_line_note, false); document.getElementById('whhRcN' + i).focus(); return; }
    lines.push({ transfer_id: r.lines[i].transfer_id, qty: v, note });
  }
  const btn = document.getElementById('whhRcBtn'); if (btn) btn.disabled = true;
  const d = await whhPost(`/api/wh/receipts/${r.id}/accept`, { who, note: document.getElementById('whhRcNote').value, lines });
  if (btn) btn.disabled = false;
  if (!d.ok) { showMsg(whhErr(d), false); return; }
  try { localStorage.setItem('whh_who', who); } catch (e) {}
  whhClose('whhRcModal');
  showMsg(d.status === 'ok' ? T.whh_rc_done_ok : WH_V2 ? T.wn_rc_diff : T.whh_rc_done_diff, true);
  whhNoticeLoad();
  if (typeof loadWarehouse === 'function' && CURRENT_TAB === 'warehouse') loadWarehouse();
  if (WHH.seg === 'journal') whhLoadJournal();
}

// ---------- плашка «Пришёл товар» / «Идёт ревизия» ----------
async function whhNoticeLoad() {
  const d = await whhGet('/api/wh/receipts/pending');
  if (!d.ok) return;
  WHH.notice = { receipts: d.receipts || [], revision: d.revision || null, requests: WH_V2 && d.requests || [] };
  whhNoticeRender();
}
function whhNoticeRender() {
  const n = WHH.notice;
  let html = n.receipts.map(r => `<div class="whh-nt"><div class="whh-ic a"><i class="fa-solid fa-box-open"></i></div>
    <div class="whh-m"><b>${T.whh_nt_rc.replace('{from}', whhEsc(r.from_name)).replace('{n}', r.positions)}</b><span>${T.whh_nt_rc_sub.replace('{t}', whhDate(r.created_at) + ' ' + whhTime(r.created_at))}</span></div>
    <button class="whh-btn" onclick="whhOpenReceipt(${r.id})">${T.whh_btn_check}</button></div>`).join('');
  // в самом «Складе» заявка и так видна («Что нужно сделать»)
  const reqs = (n.requests || []).map(r => `<div class="whh-nt rv"><div class="whh-ic b"><i class="fa-solid fa-hand"></i></div>
    <div class="whh-m"><b>${wnT('td_req', { shop: whhEsc(r.shop), g: wnGoods(r.n) })}</b><span>${whhDate(r.created_at)} ${whhTime(r.created_at)}</span></div>
    <button class="whh-btn" onclick="wnOpenReq(${r.id})">${T.wn_open}</button></div>`).join('');
  if (n.revision && n.revision.status === 'open') {
    html += `<div class="whh-nt rv"><div class="whh-ic b"><i class="fa-solid fa-clipboard-check"></i></div>
      <div class="whh-m"><b>${T.whh_nt_rev}</b><span>${T.whh_nt_rev_sub.replace('{n}', n.revision.counted).replace('{t}', n.revision.total)}</span></div>
      <button class="whh-btn" onclick="whhOpenRev(null, true)">${T.whh_btn_count}</button></div>`;
  }
  ['whhNoticeHome', 'whhNoticeWh'].forEach(id => { const el = document.getElementById(id); if (el) el.innerHTML = id === 'whhNoticeHome' ? reqs + html : html; });
}

// ---------- Движение (журнал) ----------
const WHH_JTYPES = [['all', 'whh_jt_all'], ['sale', 'whh_jt_sale'], ['in', 'whh_jt_in'], ['move', 'whh_jt_move'],
  ['manual', 'whh_jt_manual', 'warn'], ['writeoff', 'whh_jt_writeoff'], ['revision', 'whh_jt_revision'], ['bonus', 'whh_jt_bonus'], ['receipts', 'whh_jt_receipts']];
const WHH_JMATCH = {
  sale: e => e.type === 'sale', bonus: e => e.type === 'bonus', writeoff: e => e.type === 'writeoff',
  revision: e => e.type === 'revision', manual: e => e.type === 'manual',
  in: e => e.type === 'restock' || e.type === 'transfer_in', move: e => ['transfer_in', 'transfer_out', 'to_store', 'from_store'].includes(e.type),
};
async function whhBranches() {
  if (!WHH_OWNER) return [];
  if (!WH.branches || !WH.branches.length) {
    if (WHH.brLoaded) return WH.branches || [];
    WHH.brLoaded = true;
    const b = await whhGet('/api/my_branches');
    if (Array.isArray(b)) WH.branches = b;
  }
  return WH.branches || [];
}
async function whhLoadJournal() {
  await whhBranches();
  if (WHH_OWNER && WH.branches && WH.branches.length) {
    const shops = [{ id: null, name: T.whh_loc_main }].concat(WH.branches.map(b => ({ id: b.id, name: b.shop_name || b.username })));
    document.getElementById('whhJShops').innerHTML = shops.map(s => `<button type="button" class="${(WHH.jShop || null) === s.id ? 'on' : ''}" onclick="WHH.jShop=${s.id}; whhLoadJournal()">${whhEsc(s.name)}</button>`).join('');
  } else if (document.getElementById('whhJShops')) document.getElementById('whhJShops').innerHTML = '';
  document.getElementById('whhJTypes').innerHTML = WHH_JTYPES.map(([k, key, cls]) => `<button type="button" class="${cls || ''} ${WHH.jType === k ? 'on' : ''}" onclick="WHH.jType='${k}'; whhLoadJournal()">${T[key]}</button>`).join('');
  document.getElementById('whhJDays').innerHTML = [7, 14, 30, 90].map(n => `<button type="button" class="${WHH.jDays === n ? 'on' : ''}" onclick="WHH.jDays=${n}; whhLoadJournal()">${T.whh_days_n.replace('{n}', n)}</button>`).join('');
  const list = document.getElementById('whhJList');
  list.innerHTML = `<div class="card whh-skel"></div>`;
  const seq = ++WHH.jSeq;
  if (WHH.jType === 'receipts') {
    const d = await whhGet('/api/wh/receipts');
    if (seq !== WHH.jSeq) return;
    if (!d.ok) { list.innerHTML = `<div class="card whh-mut">${whhEsc(whhErr(d))}</div>`; return; }
    const rs = d.receipts.filter(r => !WHH.jShop || r.to_id === WHH.jShop || r.from_id === WHH.jShop);
    list.innerHTML = `<div class="card">${rs.length ? rs.map(whhRcCard).join('') : `<div class="whh-mut">${T.whh_nothing}</div>`}</div>`;
    return;
  }
  const q = `/api/wh/journal?days=${WHH.jDays}${WHH.jShop ? '&shop=' + WHH.jShop : ''}`;
  const d = await whhGet(q);
  if (seq !== WHH.jSeq) return;
  if (!d.ok) { list.innerHTML = `<div class="card whh-mut">${whhEsc(whhErr(d))}</div>`; return; }
  const f = WHH_JMATCH[WHH.jType];
  const ev = f ? d.events.filter(f) : d.events;
  if (!ev.length) { list.innerHTML = `<div class="card whh-mut">${T.whh_nothing}</div>`; return; }
  WHH.jEvents = ev;
  whhJRender(WHH.jShown = 80);
}
function whhJRender(n) {
  const ev = WHH.jEvents, list = document.getElementById('whhJList');
  let html = '', day = null;
  ev.slice(0, n).forEach(e => {
    const dd = String(e.ts || '').slice(0, 10);
    if (dd !== day) { if (day !== null) html += '</div>'; day = dd; html += `<div class="whh-day">${whhDayLabel(dd)}</div><div class="card" style="padding-top:4px;padding-bottom:4px;">`; }
    html += whhJRow(e);
  });
  html += '</div>';
  if (ev.length > n) html += `<button type="button" class="wh-tbtn whh-more" onclick="whhJRender(WHH.jShown += 120)">${T.whh_show_more.replace('{n}', ev.length - n)}</button>`;
  list.innerHTML = html;
}
function whhJRow(e) {
  const u = whhU(e.unit);
  const M = {
    sale: ['fa-cart-shopping', 'g', T.whh_j_sale], bonus: ['fa-gift', 'p', T.whh_j_bonus], restock: ['fa-truck-ramp-box', 'b', T.whh_j_restock],
    transfer_in: ['fa-right-to-bracket', 'b', T.whh_j_tin], transfer_out: ['fa-right-from-bracket', 's', T.whh_j_tout],
    to_store: ['fa-store', 's', T.whh_j_tostore], from_store: ['fa-warehouse', 's', T.whh_j_fromstore],
    manual: ['fa-hand', 'a', T.whh_j_manual], revision: ['fa-clipboard-check', 'b', T.whh_j_revision],
    writeoff: ['fa-trash-can', 'r', T.whh_j_writeoff], sup_return: ['fa-rotate-left', 'a', T.sv_return], receipt: ['fa-triangle-exclamation', 'r', T.whh_j_receipt],
  };
  const m = M[e.type] || ['fa-circle', 's', e.type];
  const sub = [whhTime(e.ts)];
  if (e.actor) sub.push(whhEsc(e.actor));
  if (e.plate) sub.push(whhEsc(e.plate));
  if (e.type === 'restock' && e.order) sub.push(T.whh_j_order.replace('{n}', e.order));
  if (e.type === 'transfer_in') sub.push(T.whh_j_from.replace('{s}', whhEsc(e.other)));
  if (e.type === 'transfer_out') sub.push(T.whh_j_to.replace('{s}', whhEsc(e.other)));
  if (e.type === 'manual' && e.reason) sub.push('«' + whhEsc(e.reason) + '»');
  if (e.type === 'writeoff') sub.push((T['wo_r_' + e.reason] || whhEsc(e.reason)) + (e.note ? ' · «' + whhEsc(e.note) + '»' : ''));
  if (e.type === 'revision' && e.ref) sub.push(T.whh_j_rev_n.replace('{n}', e.ref));
  if (e.type === 'receipt') sub.push(T.whh_j_rc_n.replace('{n}', e.ref) + (e.reason ? ' · «' + whhEsc(e.reason) + '»' : ''));
  let st = '';
  if (e.receipt && (e.type === 'transfer_in' || e.type === 'transfer_out')) {
    if (e.rstatus === 'pending') st = `<span class="whh-st wait">⚠ ${T.whh_rc_wait}</span>`;
    else if (e.recv_qty != null && Math.abs(e.recv_qty - Math.abs(e.qty)) > 1e-9) st = `<span class="whh-st diff">≠ ${T.whh_j_got.replace('{q}', whhQ(e.recv_qty) + ' ' + u).replace('{who}', whhEsc(e.accepted_by || ''))}${e.recv_note ? ' · «' + whhEsc(e.recv_note) + '»' : ''}</span>`;
    else st = `<span class="whh-st ok">✓ ${T.whh_rc_ok_by.replace('{who}', whhEsc(e.accepted_by || ''))} ${whhTime(e.accepted_at)}</span>`;
  }
  let qty = '';
  if (e.type === 'manual' || e.type === 'revision' || e.type === 'receipt') qty = `${whhQ(e.old)} → ${whhQ(e.new)}`;
  else qty = (e.qty > 0 ? '+' : (e.qty < 0 ? '−' : '')) + whhQ(Math.abs(e.qty)) + ' ' + u;
  if (e.type === 'to_store' || e.type === 'from_store') qty = whhQ(Math.abs(e.qty)) + ' ' + u;
  const cls = (e.type === 'to_store' || e.type === 'from_store') ? '' : (e.qty < 0 ? 'minus' : (e.qty > 0 ? 'plus' : ''));
  const val = e.value ? `<small>${whhMoney(e.value)}</small>` : '';
  const click = e.receipt ? ` style="cursor:pointer" onclick="whhOpenReceipt(${e.receipt})"` : '';
  return `<div class="whh-row"${click}><div class="whh-ic ${m[1]}"><i class="fa-solid ${m[0]}"></i></div>
    <div class="whh-m"><b>${m[2]} · ${whhEsc(e.name)}</b><span>${sub.join(' · ')}</span>${st}</div>
    <div class="whh-q ${cls}">${qty}${val}</div></div>`;
}

// ---------- Ревизия ----------
function whhRevShopParam(sid) { return sid ? '?shop=' + sid : ''; }
async function whhLoadRev() {
  await whhBranches();
  if (WHH_OWNER && document.getElementById('whhRShops')) {
    const shops = WH.branches && WH.branches.length ? [{ id: null, name: T.whh_loc_main }].concat(WH.branches.map(b => ({ id: b.id, name: b.shop_name || b.username }))) : [];
    document.getElementById('whhRShops').innerHTML = shops.map(s => `<button type="button" class="${(WHH.rShop || null) === s.id ? 'on' : ''}" onclick="WHH.rShop=${s.id}; whhLoadRev()">${whhEsc(s.name)}</button>`).join('');
  }
  const box = document.getElementById('whhRev');
  box.innerHTML = `<div class="card whh-skel"></div>`;
  const seq = ++WHH.revSeq;
  const d = await whhGet('/api/wh/revision' + whhRevShopParam(WHH.rShop));
  if (seq !== WHH.revSeq) return;
  if (!d.ok) { box.innerHTML = `<div class="card whh-mut">${whhEsc(whhErr(d))}</div>`; return; }
  const r = d.revision, last = d.last;
  let html = '<div class="card">';
  if (!r) {
    html += `<div class="whh-row"><div class="whh-ic b"><i class="fa-solid fa-clipboard-check"></i></div><div class="whh-m"><b>${T.whh_rev_none}</b><span>${T.whh_rev_none_sub}</span></div></div>
      <button class="whh-btn w" onclick="whhRevStart(${WHH.rShop || 'null'})"><i class="fa-solid fa-play"></i> ${T.whh_rev_start}</button>`;
  } else {
    const pct = r.total ? Math.round(r.counted / r.total * 100) : 0;
    html += `<div class="whh-row"><div class="whh-ic ${r.status === 'submitted' ? 'g' : 'b'}"><i class="fa-solid ${r.status === 'submitted' ? 'fa-flag-checkered' : 'fa-clipboard-check'}"></i></div>
      <div class="whh-m"><b>${(r.status === 'submitted' ? T.whh_rev_submitted : T.whh_rev_open).replace('{n}', r.id)}</b>
      <span>${T.whh_rev_started.replace('{t}', whhDate(r.started_at) + ' ' + whhTime(r.started_at)).replace('{who}', whhEsc(r.started_by || ''))}${r.submitted_by ? ' · ' + T.whh_rev_submitted_by.replace('{who}', whhEsc(r.submitted_by)) : ''}</span></div></div>
      <div class="whh-prog"><i style="width:${pct}%"></i></div><div class="whh-mut">${T.whh_rev_counted.replace('{n}', r.counted).replace('{t}', r.total)}</div>`;
    if (r.shortage_value !== undefined) {
      html += `<div class="whh-sum"><div><span>${T.whh_rev_short}</span><b style="color:#FCA5A5">${r.shortage_n}${r.shortage_value ? ' · −' + whhMoney(r.shortage_value) : ''}</b></div>
        <div><span>${T.whh_rev_surplus}</span><b style="color:#86EFAC">${r.surplus_n}${r.surplus_value ? ' · +' + whhMoney(r.surplus_value) : ''}</b></div>
        <div><span>${T.whh_rev_total}</span><b>${(r.surplus_value - r.shortage_value) < 0 ? '−' : '+'}${whhMoney(Math.abs(r.surplus_value - r.shortage_value))}</b></div></div>`;
    } else if (r.shortage_n !== undefined) {
      html += `<div class="whh-mut" style="margin-top:6px;">${T.whh_rev_diffs_n.replace('{a}', r.shortage_n).replace('{b}', r.surplus_n)}</div>`;
    }
    html += `<button class="whh-btn w" onclick="whhOpenRev(${WHH.rShop || 'null'})"><i class="fa-solid fa-list-check"></i> ${r.status === 'submitted' && d.can_apply ? T.whh_btn_check : T.whh_rev_continue}</button>`;
    if (d.can_apply) html += `<button class="whh-btn w l" onclick="whhRevCancel(${r.id})">${T.whh_rev_cancel}</button>`;
  }
  html += '</div>';
  if (last) {
    html += `<div class="card"><div class="whh-h">${T.whh_rev_last}</div><div class="whh-row"><div class="whh-ic s"><i class="fa-solid fa-clock-rotate-left"></i></div>
      <div class="whh-m"><b>№${last.id} · ${whhDate(last.done_at)}.${String(last.done_at || '').slice(0, 4)}</b><span>${whhEsc(last.done_by || '')} · ${T.whh_rev_diffs_n.replace('{a}', last.shortage_n || 0).replace('{b}', last.surplus_n || 0)}</span></div>
      ${last.shortage_value != null ? `<div class="whh-q ${last.shortage_value ? 'minus' : ''}">${last.shortage_value ? '−' + fmtShort(last.shortage_value) : '✓'}</div>` : ''}</div>
      <div class="hint-text">${T.whh_rev_journal_hint}</div></div>`;
  }
  html += `<div class="hint-text" style="margin:0 4px 12px;">${d.can_apply ? T.whh_rev_how_owner : T.whh_rev_how}</div>`;
  box.innerHTML = html;
}
async function whhRevStart(shop) {
  const d = await whhPost('/api/wh/revision/start', { shop });
  if (!d.ok) { showMsg(whhErr(d), false); return; }
  whhNoticeLoad();
  whhOpenRev(shop);
}
async function whhRevCancel(id) {
  if (!confirm(T.whh_rev_cancel_q)) return;
  const d = await whhPost('/api/wh/revision/cancel', { shop: WHH.rShop, id });
  if (!d.ok) { showMsg(whhErr(d), false); return; }
  whhNoticeLoad(); whhLoadRev();
}
async function whhOpenRev(shop, fromNotice) {
  if (Object.keys(WHH.rvWait).length && !(await whhRvFlush())) return;
  WHH.rvShop = shop || null;
  if (fromNotice) WHH.rvShop = null;
  let d = await whhGet('/api/wh/revision' + whhRevShopParam(WHH.rvShop));
  if (!d.ok) { showMsg(whhErr(d), false); return; }
  if (!d.revision) {
    const s = await whhPost('/api/wh/revision/start', { shop: WHH.rvShop });
    if (!s.ok) { showMsg(whhErr(s), false); return; }
    d = await whhGet('/api/wh/revision' + whhRevShopParam(WHH.rvShop));
    if (!d.ok) return;
  }
  WHH.rv = d;
  WHH.rvWait = {};
  WHH.rvCat = 'all';
  document.getElementById('whhRvSearch').value = '';
  whhRvRender();
  whhOpen('whhRevModal');
}
function whhRvRender() {
  const d = WHH.rv, r = d.revision;
  document.getElementById('whhRvHead').innerHTML = `<h3 style="text-align:center;"><i class="fa-solid fa-clipboard-check" style="color:#0F52BA;"></i> ${T.whh_rev_title.replace('{n}', r.id)}</h3>
    <div class="hint-text" style="text-align:center; margin:-6px 0 4px;">${r.status === 'submitted' ? T.whh_rev_submitted_hint : T.whh_rev_count_hint}</div>`;
  const cats = {};
  d.items.forEach(i => { cats[i.category] = (cats[i.category] || 0) + 1; });
  const order = Object.keys(cats);
  const catName = c => c === 'other' ? T.wh_category_other : (T[c] || c);
  document.getElementById('whhRvCats').innerHTML = [`<button type="button" class="${WHH.rvCat === 'all' ? 'on' : ''}" onclick="WHH.rvCat='all'; whhRvList()">${T.whs_all} ${d.items.length}</button>`,
    `<button type="button" class="${WHH.rvCat === 'left' ? 'on' : ''}" onclick="WHH.rvCat='left'; whhRvList()">${T.whh_rev_left}</button>`]
    .concat(order.map(c => `<button type="button" class="${WHH.rvCat === c ? 'on' : ''}" onclick="WHH.rvCat='${c}'; whhRvList()">${whhEsc(catName(c))} ${cats[c]}</button>`)).join('');
  whhRvList();
}
function whhRvList() {
  const d = WHH.rv, r = d.revision;
  const qv = (document.getElementById('whhRvSearch').value || '').trim().toLowerCase();
  document.querySelectorAll('#whhRvCats button').forEach(b => {
    const k = (b.getAttribute('onclick') || '').match(/rvCat='([^']+)'/);
    b.classList.toggle('on', !!k && k[1] === WHH.rvCat);
  });
  const ro = r.status !== 'open';
  const items = d.items.map((it, idx) => ({ it, idx })).filter(({ it }) =>
    (WHH.rvCat === 'all' || (WHH.rvCat === 'left' ? it.counted == null : it.category === WHH.rvCat)) &&
    (!qv || String(it.name).toLowerCase().includes(qv)));
  document.getElementById('whhRvList').innerHTML = items.length ? items.map(({ it, idx }) => {
    return `<div class="whh-rcl"><div class="whh-m"><b>${whhEsc(it.name)}</b><span id="whhRvS${idx}">${whhRvSub(it)}</span></div>
      <div class="whh-qty"><button type="button" ${ro ? 'disabled' : ''} onclick="whhRvStep(${idx}, -1)">−</button><input type="number" inputmode="decimal" min="0" step="any" id="whhRvQ${idx}" value="${it.counted == null ? '' : it.counted}" placeholder="?" ${ro ? 'disabled' : ''} onchange="whhRvSave(${idx})"><button type="button" ${ro ? 'disabled' : ''} onclick="whhRvStep(${idx}, 1)">+</button></div>
      <div class="whh-diff" id="whhRvD${idx}">${whhRvDiff(it)}</div></div>`;
  }).join('') : `<div class="whh-mut" style="padding:12px 0;">${T.whh_nothing}</div>`;
  whhRvFoot();
}
function whhRvSub(it) {
  const sys = it.system !== undefined ? `${T.whh_rev_in_system} ${whhQ(it.system)} ${whhU(it.unit)}` : '';
  return `${sys}${it.counted_by ? (sys ? ' · ' : '') + whhEsc(it.counted_by) : ''}`;
}
function whhRvDiff(it) {
  const q = WHH.rvWait[it.product_id];
  if (q && q.fail) return `<span style="color:#D97706" title="${whhEsc(whhErr({ error: 'net' }))}"><i class="fa-solid fa-triangle-exclamation"></i></span>`;
  if (it.counted == null) return '<span style="color:#94A3B8">—</span>';
  if (it.diff === undefined || Math.abs(it.diff) < 1e-9) return '<span style="color:#16A34A">✓</span>';
  return `<span style="color:${it.diff < 0 ? '#DC2626' : '#2563EB'}">${it.diff > 0 ? '+' : '−'}${whhQ(Math.abs(it.diff))} ${whhU(it.unit)}${it.diff_value ? `<br><small>${it.diff < 0 ? '−' : '+'}${fmtShort(Math.abs(it.diff_value))}</small>` : ''}</span>`;
}
// ответ сервера вносим в строки на месте: список не перерисовываем, иначе у
// того, кто уже печатает следующее число, поле «сбрасывалось» под пальцами
function whhRvPaint() {
  WHH.rv.items.forEach((it, idx) => {
    const inp = document.getElementById('whhRvQ' + idx);
    if (!inp) return;
    document.getElementById('whhRvS' + idx).innerHTML = whhRvSub(it);
    document.getElementById('whhRvD' + idx).innerHTML = whhRvDiff(it);
    if (document.activeElement !== inp) inp.value = it.counted == null ? '' : it.counted;
  });
  whhRvFoot();
}
function whhRvFoot() {
  const d = WHH.rv, r = d.revision;
  const counted = d.items.filter(i => i.counted != null).length;
  let html = `<div class="whh-prog"><i style="width:${d.items.length ? counted / d.items.length * 100 : 0}%"></i></div><div class="whh-mut">${T.whh_rev_counted.replace('{n}', counted).replace('{t}', d.items.length)}</div>`;
  if (d.can_apply) {
    let sv = 0, pv = 0, sn = 0, pn = 0;
    d.items.forEach(i => { if (i.counted == null || i.diff === undefined) return; if (i.diff < -1e-9) { sn++; sv += -(i.diff_value || 0); } else if (i.diff > 1e-9) { pn++; pv += (i.diff_value || 0); } });
    html += `<div class="whh-sum"><div><span>${T.whh_rev_short}</span><b style="color:#FCA5A5">${sn}${sv ? ' · −' + whhMoney(sv) : ''}</b></div><div><span>${T.whh_rev_surplus}</span><b style="color:#86EFAC">${pn}${pv ? ' · +' + whhMoney(pv) : ''}</b></div></div>
      <button class="whh-btn w" ${counted ? '' : 'disabled'} onclick="whhRvApply()"><i class="fa-solid fa-check-double"></i> ${T.whh_rev_apply}</button>`;
    if (r.status === 'submitted') html += `<button class="whh-btn w l" onclick="whhRvReopen()">${T.whh_rev_reopen}</button>`;
  } else if (r.status === 'open') {
    html += `<button class="whh-btn w" ${counted ? '' : 'disabled'} onclick="whhRvSubmit()"><i class="fa-solid fa-flag-checkered"></i> ${T.whh_rev_submit}</button>`;
  } else {
    html += `<div class="hint-text" style="margin-top:8px;">${T.whh_rev_wait_owner}</div>`;
  }
  document.getElementById('whhRvFoot').innerHTML = html;
}
function whhRvStep(idx, s) {
  const el = document.getElementById('whhRvQ' + idx);
  const it = WHH.rv.items[idx];
  const step = it.unit === 'l' ? 0.5 : 1;
  const base = el.value === '' ? (it.system !== undefined ? it.system : 0) : (parseFloat(el.value) || 0);
  el.value = Math.max(0, Math.round((base + (el.value === '' ? 0 : s * step)) * 1000) / 1000);
  whhRvSave(idx, true);
}
// Число запоминаем сразу, на сервер уходит последнее: раньше при медленной
// сети ответ на первое нажатие «+» возвращал в поле старое число, и
// следующие нажатия считались от него
function whhRvSave(idx, quick) {
  const it = WHH.rv.items[idx];
  const el = document.getElementById('whhRvQ' + idx);
  const raw = el.value.trim();
  const qty = raw === '' ? null : parseFloat(raw);
  if (qty !== null && (isNaN(qty) || qty < 0)) { showMsg(T.whh_err_bad_qty, false); return; }
  it.counted = qty;
  if (it.system !== undefined) {
    const per = it.diff ? (it.diff_value || 0) / it.diff : null;
    it.diff = qty === null ? undefined : Math.round((qty - it.system) * 1000) / 1000;
    it.diff_value = per === null ? null : Math.round(per * (it.diff || 0));
  }
  const q = WHH.rvWait[it.product_id] || (WHH.rvWait[it.product_id] = {});
  q.qty = qty; q.shop = WHH.rvShop; q.rid = WHH.rv.revision.id; q.fail = false;
  clearTimeout(q.t);
  q.t = setTimeout(() => whhRvSend(it.product_id), quick ? 500 : 0);
  whhRvPaint();
}
async function whhRvSend(pid) {
  const wait = WHH.rvWait, q = wait[pid];
  if (!q || q.busy) return;  // уже отправляется: новое число уйдёт следом
  q.busy = true; q.fail = false;
  const sent = q.qty;
  const d = await whhPost('/api/wh/revision/count', { shop: q.shop, id: q.rid, product_id: Number(pid), qty: sent });
  q.busy = false;
  if (q.qty !== sent) { whhRvSend(pid); return; }
  if (!d.ok && (d.error === 'net' || !T['whh_err_' + d.error])) {
    // не дошло (нет связи): число ждёт в очереди и уйдёт со следующим
    // подсчётом, при сдаче ревизии или когда вернётся интернет
    q.fail = true;
    showMsg(whhErr(d), false);
    if (WHH.rv) whhRvPaint();
    return;
  }
  delete wait[pid];
  if (!d.ok) showMsg(whhErr(d), false);
  else Object.keys(wait).forEach(k => { if (wait[k].fail) whhRvSend(k); });
  if (wait !== WHH.rvWait || Object.keys(wait).length) return;
  const fresh = await whhGet('/api/wh/revision' + whhRevShopParam(q.shop));
  if (wait !== WHH.rvWait || Object.keys(wait).length || !fresh.ok || !fresh.revision || !WHH.rv) return;
  const same = fresh.items.length === WHH.rv.items.length && fresh.revision.status === WHH.rv.revision.status
    && fresh.items.every((x, i) => x.product_id === WHH.rv.items[i].product_id);
  WHH.rv = fresh;
  if (same) whhRvPaint(); else whhRvList();
}
// перед сдачей и применением дожидаемся, пока уйдут все введённые числа
async function whhRvFlush() {
  const act = document.activeElement;
  if (act && /^whhRvQ/.test(act.id || '')) act.blur();
  Object.keys(WHH.rvWait).forEach(pid => { clearTimeout(WHH.rvWait[pid].t); whhRvSend(pid); });
  for (let i = 0; i < 500 && Object.values(WHH.rvWait).some(q => q.busy); i++) await new Promise(r => setTimeout(r, 100));
  if (!Object.keys(WHH.rvWait).length) return true;
  showMsg(whhErr({ error: 'net' }), false);
  return false;
}
async function whhRvSubmit() {
  if (!(await whhRvFlush())) return;
  if (!confirm(T.whh_rev_submit_q)) return;
  const d = await whhPost('/api/wh/revision/submit', { shop: WHH.rvShop, id: WHH.rv.revision.id });
  if (!d.ok) { showMsg(whhErr(d), false); return; }
  whhClose('whhRevModal'); showMsg(T.whh_rev_submitted_ok, true);
  whhNoticeLoad(); if (WHH.seg === 'rev') whhLoadRev();
}
async function whhRvReopen() {
  const d = await whhPost('/api/wh/revision/reopen', { shop: WHH.rvShop, id: WHH.rv.revision.id });
  if (!d.ok) { showMsg(whhErr(d), false); return; }
  whhOpenRev(WHH.rvShop);
}
async function whhRvApply() {
  if (!(await whhRvFlush())) return;
  if (!confirm(T.whh_rev_apply_q)) return;
  const d = await whhPost('/api/wh/revision/apply', { shop: WHH.rvShop, id: WHH.rv.revision.id });
  if (!d.ok) { showMsg(whhErr(d), false); return; }
  whhClose('whhRevModal');
  showMsg(T.whh_rev_applied.replace('{a}', d.shortage_n).replace('{b}', d.surplus_n), true);
  whhNoticeLoad();
  if (WHH.seg === 'rev') { WHH.rShop = WHH.rvShop; whhLoadRev(); }
  if (WHH.seg === 'hub') whhLoadHub();
  if (typeof loadWarehouse === 'function') loadWarehouse();
}

// ---------- Списание ----------
const WHH_WO_REASONS = ['spill', 'defect', 'expired', 'own_use', 'other'];
function whhOpenWo(shopId, product) {
  if (!document.getElementById('whhWoModal')) return;
  WHH.woShop = shopId || null;
  WHH.woProducts = product ? [product] : (WHCTX.own.products || []).filter(p => (p.stock_qty || 0) > 0);
  const sel = document.getElementById('whhWoProduct');
  sel.innerHTML = WHH.woProducts.map((p, i) => `<option value="${i}">${whhEsc(p.name)} — ${whhQ(p.stock_qty)} ${whhU(p.unit)}</option>`).join('');
  document.getElementById('whhWoPickWrap').style.display = product ? 'none' : '';
  document.getElementById('whhWoName').textContent = product ? product.name : '';
  document.getElementById('whhWoName').style.display = product ? '' : 'none';
  document.getElementById('whhWoQty').value = '';
  document.getElementById('whhWoNote').value = '';
  WHH.woReason = 'spill';
  whhWoReasons();
  whhWoCalc();
  whhOpen('whhWoModal');
}
function whhWoReasons() {
  document.getElementById('whhWoReasons').innerHTML = WHH_WO_REASONS.map(r => `<button type="button" class="${WHH.woReason === r ? 'on' : ''}" onclick="WHH.woReason='${r}'; whhWoReasons()">${T['wo_r_' + r]}</button>`).join('');
}
function whhWoCalc() {
  const p = WHH.woProducts[parseInt(document.getElementById('whhWoProduct').value || '0', 10)];
  const q = parseFloat(document.getElementById('whhWoQty').value);
  document.getElementById('whhWoUnit').textContent = p ? '(' + whhU(p.unit) + ')' : '';
  const sum = document.getElementById('whhWoSum');
  sum.textContent = p && q > 0 && p.purchase_price ? T.whh_wo_to_expense.replace('{v}', whhMoney(q * p.purchase_price)) : '';
}
async function whhWoSubmit() {
  const p = WHH.woProducts[parseInt(document.getElementById('whhWoProduct').value || '0', 10)];
  const q = parseFloat(document.getElementById('whhWoQty').value);
  if (!p) return;
  if (!(q > 0)) { showMsg(T.whh_err_bad_qty, false); return; }
  if (WHH.woReason === 'other' && !document.getElementById('whhWoNote').value.trim()) { showMsg(T.whh_wo_need_note, false); return; }
  const d = await whhPost('/api/wh/writeoff', { shop: WHH.woShop, product_id: p.id, qty: q, reason: WHH.woReason, note: document.getElementById('whhWoNote').value });
  if (!d.ok) { showMsg(whhErr(d) + (d.available != null ? ` (${whhQ(d.available)})` : ''), false); return; }
  whhClose('whhWoModal');
  if (document.getElementById('editProductModal')) closeWhModal('editProductModal');
  showMsg(d.amount ? T.whh_wo_done_sum.replace('{v}', whhMoney(d.amount)) : T.whh_wo_done, true);
  loadWarehouse();
  if (WHH.woShop && WH.branchId === WHH.woShop && typeof selectWhBranch === 'function') selectWhBranch(WHH.woShop);
  if (WHH.seg === 'hub') whhLoadHub();
}
function whhWoFromEdit() {
  if (!editingProduct) return;
  whhOpenWo(editingProduct.key === 'br' ? editingProduct.shopId : null, editingProduct.p);
}

window.addEventListener('online', () => Object.keys(WHH.rvWait).forEach(pid => whhRvSend(pid)));
document.addEventListener('DOMContentLoaded', () => {
  whhNoticeLoad();
  if (typeof CURRENT_TAB !== 'undefined' && CURRENT_TAB === 'warehouse') whhInitSeg();
  setInterval(() => { if (!document.hidden) whhNoticeLoad(); }, 120000);
  if (typeof showTab === 'function') {
    const _st = showTab;
    showTab = function (t, keepScroll) {
      const was = CURRENT_TAB, r = _st.apply(this, arguments);
      // повторное нажатие на «Склад» — на его главную; начатое дело при уходе в другой раздел не теряем
      if (t === 'warehouse' && WH_V2 && !IS_EMPLOYEE && (was === 'warehouse' || !WN.fl)) { WN.fl = null; WN.st = [{ s: 'home' }]; if (was === 'warehouse') WHH.seg = 'net'; }
      if (t === 'warehouse') { if (!WHH.seg) whhInitSeg(); else if (WHH.seg !== 'goods') whhSeg(WHH.seg); }
      if (t === 'home' || t === 'warehouse') whhNoticeLoad();
      return r;
    };
  }
});
</script>"""
