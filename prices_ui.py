r"""
Экран «Цены» на складе и смена цены нажатием прямо в карточке товара.
Вставляется в панель в webapp.py. Текст проходит через Jinja, поэтому в JS и
CSS нет «{{», «{%» и «{#» (после «{» всегда пробел). Данные — prices.screen().
"""

SEG_HTML = r"""{% if price_edit %}<button type="button" data-s="prices" onclick="whhSeg('prices')"><i class="fa-solid fa-tags"></i><span>{{ T.nc_tab }}</span></button>{% endif %}"""

VIEW_HTML = r"""
{% if price_edit %}
<div id="ncView" class="whh-view" style="display:none;">
  <div id="ncConf"></div>
  <div class="card nc-card">
    <div class="nc-h">{{ T.nc_title }}</div>
    <div class="hint-text" id="ncHint" style="margin-bottom:10px;"></div>
    <div class="whh-chips" id="ncScopes"></div>
    <div class="wh-search" style="margin-bottom:8px;"><i class="fa-solid fa-magnifying-glass"></i><input id="ncSearch" placeholder="{{ T.whs_search }}" oninput="ncRows(true)" autocomplete="off"></div>
    <div class="whh-chips whh-chips-sm" id="ncCats"></div>
    <div id="ncRows"><div class="hint-text">{{ T.stats_loading }}</div></div>
  </div>
  <div class="nc-bar" id="ncBar" style="display:none;">
    <span id="ncBarT"></span>
    <button type="button" class="wh-tbtn" onclick="ncCancel()">{{ T.nc_cancel }}</button>
    <button type="button" class="wh-tbtn wh-tbtn-primary" id="ncSaveBtn" onclick="ncSave()">{{ T.nc_save }}</button>
  </div>
  <div id="ncPerm"></div>
  <div id="ncHist"></div>
</div>
{% endif %}
"""

MODALS_HTML = r"""
{% if price_edit %}
<div class="modal-overlay" id="ncModal">
  <div class="modal modal-wide" style="text-align:left;">
    <h3 style="text-align:center; margin:0 0 4px;" id="ncMName"></h3>
    <div class="hint-text" style="text-align:center; margin-bottom:12px;" id="ncMNow"></div>
    <input id="ncMInput" class="nc-big" type="text" inputmode="numeric" autocomplete="off" aria-label="{{ T.wh_sell_price }}" oninput="ncFmtInput(this); ncMCalc()" onkeydown="if (event.key === 'Enter') ncMSave()">
    <div class="nc-quick" id="ncMQuick"></div>
    <div class="nc-earn" id="ncMEarn"></div>
    <div class="hint-text" id="ncMNote" style="margin:6px 0 12px;"></div>
    <button class="submit" id="ncMBtn" onclick="ncMSave()">{{ T.nc_save }}</button>
    <button class="close-btn" onclick="closeWhModal('ncModal')">{{ T.modal_close }}</button>
  </div>
</div>
<div class="modal-overlay" id="ncAskModal">
  <div class="modal modal-wide" style="text-align:left;">
    <h3 style="text-align:center; margin:0 0 6px;">{{ T.nc_ask_title }}</h3>
    <div class="hint-text" style="text-align:center; margin-bottom:10px;">{{ T.nc_ask_text }}</div>
    <div class="nc-asklist" id="ncAskList"></div>
    <button class="submit" onclick="ncAskDo('head')">{{ T.nc_ask_all }}</button>
    <button class="submit" style="background:#E2E8F0; color:#0F172A;" onclick="ncAskDo('own')">{{ T.nc_ask_own }}</button>
    <button class="close-btn" onclick="closeWhModal('ncAskModal')">{{ T.nc_ask_later }}</button>
  </div>
</div>
{% endif %}
"""

CSS = r"""<style>
.nc-h { font-size:16px; font-weight:700; margin-bottom:4px; }
.nc-row { padding:11px 0; border-top:1px solid rgba(148,163,184,.22); display:flex; align-items:center; gap:10px; }
.nc-row.ch { background:rgba(15,82,186,.07); margin:0 -8px; padding:11px 8px; border-radius:12px; }
.nc-n { flex:1; min-width:0; }
.nc-n b { display:block; font-size:14.5px; line-height:1.25; overflow-wrap:anywhere; }
.nc-n span { display:block; font-size:12.5px; color:#64748B; margin-top:2px; }
.nc-n .g { color:#15803D; font-weight:700; display:inline; }
.nc-n .r { color:#B91C1C; font-weight:700; display:inline; }
.nc-n .own { color:#B45309; }
.nc-n .own button, .nc-link { border:0; background:none; padding:4px 0; font:inherit; font-weight:700; color:#0F52BA; cursor:pointer; }
.nc-st { flex:none; display:flex; align-items:center; gap:4px; }
.nc-st button { width:36px; height:42px; border:1px solid var(--border); background:var(--card, #fff); color:var(--text); border-radius:11px; font-size:20px; font-weight:600; line-height:1; padding:0; cursor:pointer; }
.nc-st input { width:88px !important; height:42px; box-sizing:border-box; text-align:center; font-weight:700; font-size:16px !important; padding:4px !important; margin:0 !important; }
.nc-bar { position:sticky; bottom:calc(84px + env(safe-area-inset-bottom)); z-index:20; display:flex; align-items:center; gap:8px; margin:10px 0; padding:10px 12px; background:#0F172A; color:#fff; border-radius:16px; box-shadow:0 10px 26px rgba(15,23,42,.3); }
.nc-bar span { flex:1; font-size:14px; font-weight:700; }
@media (min-width:900px) { .nc-bar { bottom:16px; } .nc-st input { width:110px !important; } }
.nc-conf { border:1.5px solid #F59E0B !important; }
.nc-conf .c { padding:10px 0; border-top:1px solid rgba(148,163,184,.22); font-size:13.5px; }
.nc-conf .c b { display:block; }
.nc-conf .btns { display:flex; gap:8px; margin-top:7px; flex-wrap:wrap; }
.nc-perm { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:9px 0; border-top:1px solid rgba(148,163,184,.22); font-size:14.5px; font-weight:600; cursor:pointer; text-transform:none; letter-spacing:0; color:var(--text); margin:0; }
.nc-perm input { appearance:none; -webkit-appearance:none; flex:none; width:50px !important; height:30px; border-radius:15px; background:#CBD5E1; position:relative; margin:0; padding:0 !important; border:0 !important; cursor:pointer; transition:background .2s; }
.nc-perm input::after { content:''; position:absolute; top:3px; left:3px; width:24px; height:24px; border-radius:50%; background:#fff; transition:left .2s; }
.nc-perm input:checked { background:#16A34A; }
.nc-perm input:checked::after { left:23px; }
.nc-hist { padding:10px 0; border-top:1px solid rgba(148,163,184,.22); font-size:13.5px; }
.nc-hist .t { display:flex; justify-content:space-between; gap:8px; color:#64748B; font-size:12.5px; }
.nc-hist .l { margin-top:3px; }
.nc-big { width:100%; box-sizing:border-box; text-align:center; font-size:28px !important; font-weight:800; height:62px; }
.nc-quick { display:grid; grid-template-columns:repeat(4, 1fr); gap:6px; margin:10px 0; }
.nc-quick button { border:1px solid var(--border); background:var(--card, #fff); color:var(--text); border-radius:12px; padding:12px 2px; font:inherit; font-size:13.5px; font-weight:700; cursor:pointer; white-space:nowrap; }
.nc-earn { text-align:center; font-size:14px; font-weight:700; min-height:20px; }
.nc-asklist { max-height:38vh; overflow-y:auto; margin-bottom:12px; font-size:14px; }
.nc-asklist div { display:flex; justify-content:space-between; gap:10px; padding:8px 0; border-top:1px solid rgba(148,163,184,.22); }
.nc-tap { border:1px solid #BFD4F5; background:#EFF5FF; color:#0F52BA; border-radius:10px; padding:7px 10px; font:inherit; font-size:14px; font-weight:800; cursor:pointer; white-space:nowrap; }
.nc-tap i { font-size:11px; margin-left:4px; opacity:.75; }
html.gl .nc-tap { background:rgba(255,255,255,.08); border-color:rgba(255,255,255,.2); color:#8FC1FF; }
</style>"""

JS = r"""<script>
// ================= Цены: одна цена продажи на сеть =================
const PRICE_EDIT = {{ (price_edit or false)|tojson }};
const NC = { d: null, scope: 'net', cat: 'all', edit: {}, shown: 60, seq: 0, m: null, ask: [], busy: false, confOpen: false };
function ncNum(v) { const s = String(v == null ? '' : v).replace(/[^0-9]/g, ''); return s ? Number(s) : null; }
function ncF(v) { return v == null ? '—' : fmtNum(v); }
function ncFmtInput(el) { const n = ncNum(el.value); el.value = n == null ? '' : fmtNum(n); }
function ncFill(s, o) { return String(s).replace(/\{(\w+)\}/g, (m, k) => o[k] == null ? '' : o[k]); }
function ncBranch() { return NC.d && NC.scope !== 'net' ? NC.d.branches.find(b => b.id === NC.scope) : null; }
function ncList() { const b = ncBranch(); return b ? b.products : (NC.d ? NC.d.products : []); }
function ncFind(id) {
  if (!NC.d) return null;
  for (const l of [NC.d.products, ...NC.d.branches.map(b => b.products)]) { const p = l.find(x => x.id === id); if (p) return p; }
  return null;
}
function ncEarn(sell, buy, unit) {
  if (buy == null || !buy || sell == null) return '';
  const e = sell - buy;
  return `<span class="${e < 0 ? 'r' : 'g'}">${e < 0 ? '−' : '+'}${fmtNum(Math.abs(e))} ${T.nc_per} ${whUnit(unit)}${e < 0 ? ' · ' + T.whs_below_cost : ''}</span>`;
}

async function ncLoad() {
  const seq = ++NC.seq;
  const d = await whhGet('/api/prices');
  if (seq !== NC.seq) return;
  if (!d.ok) { document.getElementById('ncRows').innerHTML = `<div class="hint-text">${whhEsc(whhErr(d))}</div>`; return; }
  NC.d = d;
  if (NC.scope !== 'net' && !ncBranch()) NC.scope = 'net';
  ncRender();
}
function ncRender() {
  const d = NC.d, sc = document.getElementById('ncScopes');
  sc.style.display = d.branches.length ? '' : 'none';
  sc.innerHTML = [`<button type="button" class="${NC.scope === 'net' ? 'on' : ''}" onclick="ncScope('net')">${T.nc_all_net}</button>`]
    .concat(d.branches.map(b => `<button type="button" class="${NC.scope === b.id ? 'on' : ''}" onclick="ncScope(${b.id})">${whhEsc(b.name)}</button>`)).join('');
  document.getElementById('ncHint').textContent = d.is_branch || !d.branches.length ? T.nc_hint_one : (ncBranch() ? T.nc_hint_branch : T.nc_hint_net);
  ncConfRender();
  ncRows();
  const pm = document.getElementById('ncPerm');
  pm.innerHTML = d.branches.length ? `<div class="card" style="margin-top:14px;"><div class="nc-h">${T.nc_perm_title}</div><div class="hint-text" style="margin-bottom:8px;">${T.nc_perm_hint}</div>${
    d.branches.map(b => `<label class="nc-perm"><span>${whhEsc(b.name)}</span><input type="checkbox" role="switch" ${b.can_price ? 'checked' : ''} onchange="ncPerm(${b.id}, this)"></label>`).join('')}</div>` : '';
  const hs = document.getElementById('ncHist');
  hs.innerHTML = d.history.length ? `<div class="card" style="margin-top:14px;"><div class="nc-h">${T.nc_hist}</div>${d.history.map(h => `
    <div class="nc-hist"><div class="t"><span>${whhDate(h.at)} ${whhTime(h.at)}${h.actor ? ' · ' + whhEsc(h.actor) : ''}</span>${
      h.undone ? `<span>${T.nc_undone}</span>` : (h.can_undo ? `<button type="button" class="nc-link" onclick="ncUndo('${h.batch}', this)">${T.nc_undo}</button>` : '')}</div>${
      h.lines.slice(0, 3).map(l => `<div class="l"><b>${whhEsc(l.name)}</b> ${ncF(l.old)} → <b>${ncF(l.new)}</b>${d.branches.length ? ` <span class="whh-mut">· ${whhEsc(l.shops.length > 2 ? ncFill(T.nc_n_points, { n: l.shops.length }) : l.shops.join(', '))}</span>` : ''}</div>`).join('')}${
      h.lines.length > 3 ? `<details><summary class="whh-mut">${ncFill(T.nc_more, { n: h.lines.length - 3 })}</summary>${h.lines.slice(3).map(l => `<div class="l"><b>${whhEsc(l.name)}</b> ${ncF(l.old)} → <b>${ncF(l.new)}</b></div>`).join('')}</details>` : ''}</div>`).join('')}</div>` : '';
}
function ncScope(s) { NC.scope = s; NC.cat = 'all'; NC.shown = 60; ncRender(); }
function ncCat(c) { NC.cat = c; ncRows(true); }
function ncRows(reset) {
  if (!NC.d) return;
  if (reset) NC.shown = 60;
  const all = ncList(), counts = {};
  all.forEach(p => { counts[p.category] = (counts[p.category] || 0) + 1; });
  const order = FLUID_KEYS.concat(FILTER_KEYS).filter(k => counts[k]).concat(Object.keys(counts).filter(k => !FLUID_KEYS.includes(k) && !FILTER_KEYS.includes(k)));
  if (NC.cat !== 'all' && !counts[NC.cat]) NC.cat = 'all';
  const chips = document.getElementById('ncCats');
  chips.style.display = order.length > 1 ? '' : 'none';
  chips.innerHTML = ['all'].concat(order).map(k => `<button type="button" class="${NC.cat === k ? 'on' : ''}" onclick="ncCat('${k}')">${k === 'all' ? T.whs_all : whhEsc(whCatName(k))}</button>`).join('');
  const q = (document.getElementById('ncSearch').value || '').trim().toLowerCase();
  const list = all.filter(p => (NC.cat === 'all' || p.category === NC.cat) && (!q || p.name.toLowerCase().includes(q)))
    .sort((a, b) => order.indexOf(a.category) - order.indexOf(b.category) || a.name.localeCompare(b.name));
  document.getElementById('ncRows').innerHTML = (list.slice(0, NC.shown).map(p => `<div class="nc-row" id="nc_r${p.id}">${ncRowHtml(p)}</div>`).join('')
    || `<div class="hint-text" style="padding:12px 0;">${all.length ? T.whs_nothing_found : T.wh_no_products}</div>`)
    + (list.length > NC.shown ? `<button type="button" class="wh-tbtn wh-tbtn-wide" onclick="NC.shown += 60; ncRows()">${T.sp_show_more} (${list.length - NC.shown})</button>` : '');
  list.slice(0, NC.shown).forEach(p => ncMark(p));
  ncBar();
}
function ncRowHtml(p) {
  const v = NC.edit[p.id] !== undefined ? NC.edit[p.id] : p.sell;
  return `<div class="nc-n"><b>${whhEsc(p.name)}</b><div id="nc_s${p.id}">${ncSub(p)}</div></div>
    <div class="nc-st"><button type="button" aria-label="−1 000" onclick="ncStep(${p.id}, -1000)">−</button>
    <input id="nc_i${p.id}" type="text" inputmode="numeric" autocomplete="off" value="${v == null ? '' : fmtNum(v)}" placeholder="0" aria-label="${whhEsc(p.name)}" onfocus="this.select()" oninput="ncFmtInput(this); ncEdit(${p.id})" onblur="ncBlur(${p.id})">
    <button type="button" aria-label="+1 000" onclick="ncStep(${p.id}, 1000)">+</button></div>`;
}
function ncSub(p) {
  const e = NC.edit[p.id], v = e !== undefined ? e : p.sell, b = ncBranch();
  let s = '';
  if (p.buy != null) s += `<span>${T.nc_buy} ${fmtNum(p.buy)} · ${ncEarn(v, p.buy, p.unit)}</span>`;
  else if (!NC.d.is_branch) s += `<span>${T.nc_nobuy}</span>`;
  if (e !== undefined) s += `<span>${T.nc_was} ${ncF(p.sell)}</span>`;
  if (b) {
    const h = NC.d.products.find(x => x.id === p.head_id);
    if (!h) s += `<span>${T.nc_only_here}</span>`;
    else if (h.sell != null && p.sell !== h.sell) s += `<span class="own">${p.own ? T.nc_own : T.nc_diff} · ${T.nc_main} ${fmtNum(h.sell)} · <button type="button" onclick="ncResolve([${p.id}], 'head')">${T.nc_as_main}</button></span>`;
  } else {
    NC.d.branches.forEach(br => {
      const x = br.products.find(y => y.head_id === p.id);
      if (x && x.own && x.sell !== p.sell) s += `<span class="own">${whhEsc(br.name)}: ${T.nc_own_l} ${ncF(x.sell)}</span>`;
    });
  }
  return s;
}
function ncMark(p) {
  const r = document.getElementById('nc_r' + p.id);
  if (r) r.classList.toggle('ch', NC.edit[p.id] !== undefined);
}
function ncSet(id, v) {
  const p = ncFind(id); if (!p) return;
  if (v == null || v === p.sell) delete NC.edit[id]; else NC.edit[id] = v;
  const s = document.getElementById('nc_s' + id); if (s) s.innerHTML = ncSub(p);
  ncMark(p); ncBar();
}
function ncEdit(id) { ncSet(id, ncNum(document.getElementById('nc_i' + id).value)); }
function ncBlur(id) {   // пустое поле — это «не менял», а не «цена 0»
  const el = document.getElementById('nc_i' + id), p = ncFind(id);
  if (el && p && ncNum(el.value) == null) el.value = p.sell == null ? '' : fmtNum(p.sell);
}
function ncStep(id, d) {
  const el = document.getElementById('nc_i' + id), v = Math.max(0, (ncNum(el.value) || 0) + d);
  el.value = fmtNum(v); ncSet(id, v);
}
function ncBar() {
  const n = Object.keys(NC.edit).length, bar = document.getElementById('ncBar');
  bar.style.display = n ? '' : 'none';
  document.getElementById('ncBarT').textContent = ncFill(T.nc_changed, { n });
}
function ncCancel() { NC.edit = {}; ncRows(); }
async function ncSend(items) {
  if (NC.busy) return null;
  NC.busy = true;
  const d = await whhPost('/api/prices', { items });
  NC.busy = false;
  if (!d.ok) { showMsg(T.msg_error + ' ' + whhEsc(whhErr(d)), false); return null; }
  showMsg(d.branch_rows ? ncFill(T.nc_saved_net, { n: d.branch_rows }) : T.nc_saved, true);
  return d;
}
async function ncSave() {
  const items = Object.keys(NC.edit).map(id => ({ product_id: Number(id), sell_price: NC.edit[id] }));
  if (!items.length) return;
  const d = await ncSend(items);
  if (!d) return;
  NC.edit = {};
  ncAfter(d.conflicts);
}
// цены поменялись: обновить экран, карточки склада и списки в форме замены
async function ncAfter(conf) {
  WH.net = null;
  loadWarehouse();
  if (WHCTX.br.shopId) selectWhBranch(WHCTX.br.shopId);
  if (WHH.seg === 'prices') ncLoad();
  if (conf && conf.length) ncAsk(conf);
}

// ---------- в филиалах другая цена ----------
function ncConfRender() {
  const box = document.getElementById('ncConf'), c = NC.d.conflicts;
  if (!c.length) { box.innerHTML = ''; return; }
  const n = NC.confOpen ? c.length : 3;
  box.innerHTML = `<div class="card nc-conf" style="margin-bottom:14px;"><div class="nc-h">${ncFill(T.nc_conf_title, { n: c.length })}</div>
    <div class="hint-text">${T.nc_conf_hint}</div>
    <button type="button" class="wh-tbtn wh-tbtn-primary wh-tbtn-wide" style="margin-bottom:10px;" onclick="ncAllHead()">${T.nc_conf_all}</button>${
    c.slice(0, n).map(x => `<div class="c"><b>${whhEsc(x.name)}</b>${T.nc_main} ${fmtNum(x.head_price)} · ${whhEsc(x.shop_name)} <b style="display:inline;">${fmtNum(x.price)}</b>
      <div class="btns"><button type="button" class="wh-tbtn wh-tbtn-sm" onclick="ncResolve([${x.product_id}], 'head')">${T.nc_as_main}</button><button type="button" class="wh-tbtn wh-tbtn-sm" onclick="ncResolve([${x.product_id}], 'own')">${T.nc_keep}</button></div></div>`).join('')}${
    c.length > n ? `<button type="button" class="wh-tbtn wh-tbtn-wide" onclick="NC.confOpen = true; ncConfRender()">${T.sp_show_more} (${c.length - n})</button>` : ''}</div>`;
}
function ncAllHead() {
  if (confirm(ncFill(T.nc_conf_sure, { n: NC.d.conflicts.length }))) ncResolve(NC.d.conflicts.map(x => x.product_id), 'head');
}
async function ncResolve(ids, mode) {
  const d = await whhPost('/api/prices/resolve', { product_ids: ids, mode });
  if (!d.ok) { showMsg(T.msg_error + ' ' + whhEsc(whhErr(d)), false); return false; }
  ids.forEach(i => { delete NC.edit[i]; });
  showMsg(mode === 'head' ? T.nc_saved : T.nc_kept, true);
  ncAfter();
  return true;
}
function ncAsk(list) {
  if (!document.getElementById('ncAskModal')) return;
  NC.ask = list;
  document.getElementById('ncAskList').innerHTML = list.map(x => `<div><span><b>${whhEsc(x.name)}</b><br><span class="whh-mut">${whhEsc(x.shop_name)}</span></span><span style="white-space:nowrap;">${fmtNum(x.price)} → <b>${fmtNum(x.head_price)}</b></span></div>`).join('');
  whhOpen('ncAskModal');
}
async function ncAskDo(mode) { if (await ncResolve(NC.ask.map(x => x.product_id), mode)) whhClose('ncAskModal'); }

async function ncPerm(id, el) {
  const on = el.checked, d = await whhPost('/api/prices/branch/' + id, { on });
  if (!d.ok) { el.checked = !on; showMsg(T.msg_error + ' ' + whhEsc(whhErr(d)), false); return; }
  const b = NC.d.branches.find(x => x.id === id); if (b) b.can_price = on;
  showMsg(on ? T.nc_perm_on : T.nc_perm_off, true);
}
async function ncUndo(batch, btn) {
  if (!confirm(T.nc_undo_sure)) return;
  btn.disabled = true;
  const d = await whhPost('/api/prices/undo', { batch });
  if (!d.ok) { btn.disabled = false; showMsg(T.msg_error + ' ' + whhEsc(whhErr(d)), false); return; }
  showMsg(d.skipped ? ncFill(T.nc_undo_part, { n: d.n, s: d.skipped }) : T.nc_undo_ok, true);
  ncAfter();
}

// ---------- нажал на цену в карточке склада ----------
function ncTap(key, id) {
  const ctx = WHCTX[key], p = ctx.products.find(x => x.id === id);
  if (!p) return;
  NC.m = { key, p };
  document.getElementById('ncMName').textContent = p.name;
  document.getElementById('ncMNow').textContent = `${T.nc_now} ${ncF(p.sell_price)} · ${whUnit(p.unit)}`;
  document.getElementById('ncMInput').value = p.sell_price == null ? '' : fmtNum(p.sell_price);
  document.getElementById('ncMQuick').innerHTML = [-1000, 1000, 5000, 10000].map(d => `<button type="button" onclick="ncMStep(${d})">${d < 0 ? '−' : '+'}${fmtNum(Math.abs(d))}</button>`).join('');
  document.getElementById('ncMNote').textContent = key === 'br' ? ncFill(T.nc_note_br, { p: ctx.name || '' }) : (!IS_BRANCH && WH.hasBranches ? T.nc_note_net : '');
  ncMCalc();
  whhOpen('ncModal');
}
function ncMStep(d) {
  const el = document.getElementById('ncMInput');
  el.value = fmtNum(Math.max(0, (ncNum(el.value) || 0) + d)); ncMCalc();
}
function ncMCalc() {
  const v = ncNum(document.getElementById('ncMInput').value), p = NC.m.p;
  document.getElementById('ncMEarn').innerHTML = `<span class="nc-n">${ncEarn(v, p.purchase_price, p.unit)}</span>`;
  document.getElementById('ncMBtn').disabled = v == null;
}
async function ncMSave() {
  const v = ncNum(document.getElementById('ncMInput').value), p = NC.m.p;
  if (v == null) return;
  const d = await ncSend([{ product_id: p.id, sell_price: v }]);
  if (!d) return;
  whhClose('ncModal');
  ncAfter(d.conflicts);
}
</script>"""
