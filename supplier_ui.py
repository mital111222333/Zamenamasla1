r"""
Карточка фирмы: долг и товар на складе рядом, возврат товара, график оплаты,
вопрос «вы ещё должны за этот товар?». Вставляется в панель в webapp.py; текст
проходит через Jinja, поэтому в JS и CSS нет «{{», «{%» и «{#».
"""

MODALS_HTML = r"""
{% if supplier_v2 %}
<div class="modal-overlay{% if supplier_look %} sp-sheet-ov{% endif %}" id="svRetModal">
  <div class="modal modal-wide{% if supplier_look %} sp-sheet sx-form{% endif %}" style="text-align:left;"><div class="sx-body">
    <h3 style="text-align:center; margin:0 0 4px;">{{ T.sv_ret_title }}</h3>
    <div class="hint-text" style="text-align:center; margin-bottom:10px;">{{ T.sv_ret_hint }}</div>
    <div class="wh-search" style="margin-bottom:8px;"><i class="fa-solid fa-magnifying-glass"></i><input id="svRetSearch" placeholder="{{ T.whs_search }}" oninput="svRetRows()" autocomplete="off"></div>
    <div id="svRetList" class="sv-list"></div>
    <div class="ord-recv-grid" style="margin-top:10px;">
      <label>{{ T.sd_date }}<input type="date" id="svRetDate"></label>
      <label>{{ T.sd_note }}<input id="svRetNote" maxlength="200" placeholder="{{ T.sv_ret_note_ph }}"></label>
    </div>
    </div><div class="sx-foot"><div id="svRetSum"></div>
    <button class="submit" id="svRetBtn" onclick="svRetSave()">{{ T.sv_ret_save }}</button>
    <button class="close-btn" onclick="closeWhModal('svRetModal')">{{ T.sp_cancel_form }}</button></div>
  </div>
</div>
<div class="modal-overlay{% if supplier_look %} sp-sheet-ov{% endif %}" id="svPlanModal">
  <div class="modal modal-wide{% if supplier_look %} sp-sheet sx-form{% endif %}" style="text-align:left;"><div class="sx-body">
    <h3 style="text-align:center; margin:0 0 4px;">{{ T.sv_plan_title }}</h3>
    <div class="hint-text" style="text-align:center; margin-bottom:10px;" id="svPlanDebt"></div>
    <div class="sv-gen">
      <div class="ord-recv-grid">
        <label><span id="svGenAmtL"></span><input id="svGenAmt" type="number" inputmode="decimal" min="0" step="any"></label>
        <label><span id="svGenStepL"></span><input id="svGenStep" type="number" inputmode="decimal" step="any" placeholder="0"></label>
        <label>{{ T.sv_plan_first }}<input id="svGenFrom" type="date"></label>
        <label>{{ T.sv_plan_every }}<select id="svGenEvery"><option value="m">{{ T.sv_every_m }}</option><option value="14">{{ T.sv_every_2w }}</option><option value="7">{{ T.sv_every_w }}</option></select></label>
      </div>
      <div class="hint-text" style="margin:6px 0 0;">{{ T.sv_plan_step_hint }}</div>
      <button type="button" class="wh-tbtn wh-tbtn-wide" onclick="svPlanGen()">{{ T.sv_plan_gen }}</button>
    </div>
    <div id="svPlanRows"></div>
    <button type="button" class="wh-tbtn wh-tbtn-wide" onclick="svPlanAdd()"><i class="fa-solid fa-plus"></i> {{ T.sv_plan_add }}</button>
    <button class="close-btn" id="svPlanDel" style="color:#B91C1C;" onclick="svPlanDelete()">{{ T.sv_plan_del }}</button>
    </div><div class="sx-foot"><div id="svPlanSum" class="sv-sum"></div>
    <button class="submit" onclick="svPlanSave()">{{ T.sv_plan_save }}</button>
    <button class="close-btn" onclick="closeWhModal('svPlanModal')">{{ T.sp_cancel_form }}</button></div>
  </div>
</div>
<div class="modal-overlay" id="svAskModal">
  <div class="modal" style="text-align:left;">
    <h3 style="text-align:center; margin:0 0 8px;" id="svAskT"></h3>
    <div class="hint-text" style="text-align:center; margin-bottom:12px;" id="svAskD"></div>
    <button class="submit" id="svAskYes"></button>
    <button class="wh-tbtn wh-tbtn-wide" id="svAskPaid" style="min-height:46px;"></button>
    <button class="close-btn" id="svAskNo" onclick="closeWhModal('svAskModal')"></button>
  </div>
</div>
{% endif %}
"""

CSS = r"""
<style>
  .sv-tiles { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:8px; margin-top:10px; }
  .sv-tile { border-radius:16px; padding:13px 14px; border:1px solid var(--border); background:#F8FAFC; min-width:0; }
  .sv-tile .l { font-size:12.5px; font-weight:700; color:#475569; }
  .sv-tile .x { font-family:var(--font-display); font-size:24px; font-weight:800; line-height:1.2; margin:2px 0; overflow-wrap:anywhere; }
  .sv-tile .s { font-size:12px; color:#475569; line-height:1.4; }
  .sv-tile.r { background:#FEF2F2; border-color:#FECACA; } .sv-tile.r .x { color:#B91C1C; }
  .sv-tile.g { background:#F0FDF4; border-color:#BBF7D0; } .sv-tile.g .x { color:#15803D; }
  .sv-tile.b { background:#EFF6FF; border-color:#BFDBFE; } .sv-tile.b .x { color:#1D4ED8; }
  .sv-note { border-radius:12px; padding:10px 12px; margin-top:8px; font-size:13px; line-height:1.45; background:#FFFBEB; color:#92400E; border:1px solid #FDE68A; }
  .sv-ask { border-radius:16px; padding:14px; margin-top:10px; background:#EFF6FF; border:1px solid #BFDBFE; color:#1E3A5F; font-size:13.5px; line-height:1.45; }
  .sv-ask b { display:block; font-size:15px; margin-bottom:2px; }
  .sv-btns { display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; }
  .sv-btns button { flex:1 1 130px; min-height:44px; }
  .sv-pr { display:grid; grid-template-columns:22px minmax(0, 1fr) auto; gap:8px; align-items:center; padding:9px 0; border-top:1px solid var(--border); font-size:13.5px; }
  .sv-pr:first-child { border-top:0; }
  .sv-pr i { font-size:15px; color:#94A3B8; } .sv-pr.paid i { color:#15803D; } .sv-pr.overdue i, .sv-pr.overdue b { color:#B91C1C; } .sv-pr.today i, .sv-pr.next i { color:#B45309; }
  .sv-pr span small { display:block; font-size:12px; color:#64748B; } .sv-pr.paid span, .sv-pr.paid b { color:#64748B; } .sv-pr b { white-space:nowrap; }
  .sv-list { max-height:46vh; overflow-y:auto; }
  .sv-it { padding:10px 0; border-top:1px solid var(--border); } .sv-it:first-child { border-top:0; }
  .sv-it .n b { display:block; font-size:14px; } .sv-it .n span { font-size:12.5px; color:#64748B; }
  .sv-it .c { display:flex; align-items:center; gap:6px; margin-top:8px; flex-wrap:wrap; }
  .sv-it .c button { width:44px; height:44px; border:1px solid var(--border); border-radius:12px; background:#fff; font-size:18px; font-weight:700; cursor:pointer; color:var(--text); }
  .sv-it .c button.all { width:auto; padding:0 12px; font-size:13px; font-family:inherit; }
  .sv-it .c input { height:44px; width:84px; text-align:center; margin:0; }
  .sv-it .c label { font-size:12px; color:#64748B; margin-left:auto; display:flex; align-items:center; gap:6px; } .sv-it .c label input { width:104px; }
  .sv-it.on { background:#F8FAFC; border-radius:12px; padding:10px; }
  .sv-sum { margin:12px 0; border-radius:14px; background:#F8FAFC; border:1px solid var(--border); padding:12px 14px; font-size:13.5px; }
  .sv-sum div { display:flex; justify-content:space-between; gap:10px; padding:3px 0; } .sv-sum b { white-space:nowrap; }
  .sv-ch { display:flex; gap:8px; margin:0 0 12px; } .sv-ch button { flex:1; min-height:44px; border:1px solid var(--border); border-radius:12px; background:#fff; font:inherit; font-size:13px; font-weight:700; padding:8px; cursor:pointer; color:var(--text); }
  .sv-ch button.on { background:#0F52BA; border-color:#0F52BA; color:#fff; }
  .sv-gen { border:1px solid var(--border); border-radius:14px; padding:12px; margin-bottom:10px; }
  .sv-row { display:grid; grid-template-columns:minmax(0, 1.35fr) minmax(0, 1fr) 40px; gap:8px; margin-top:8px; align-items:center; }
  .sv-row input { margin:0; height:44px; min-width:0; } .sv-row button { height:44px; border:0; background:none; color:#94A3B8; font-size:17px; cursor:pointer; }
  .sv-it .c .st { display:contents; }

  /* ===== вид «как во всех разделах» (supplier_look): синяя карточка, плитки действий, две колонки на широком экране ===== */
  html.sx #view-suppliers { max-width:none; }
  html.sx .sup-stk-h { display:flex; justify-content:space-between; gap:12px; }
  html.sx .sup-stk-h b { white-space:nowrap; }
  html.sx .sp-row { padding:14px 0; }
  html.sx .sp-sheet-body { padding:6px 16px 20px; }
  html.sx .sp-head { padding:8px 48px 14px 0; }
  html.sx .sp-head .t { font-size:20px; font-weight:700; overflow-wrap:anywhere; }
  html.sx .sp-head .c { font-size:13px; line-height:1.45; margin-top:3px; }
  html.sx .sp-head .c a { color:#0F52BA !important; text-decoration:none; }
  html.sx .sp-x { width:36px; height:36px; top:16px; right:14px; }
  html.sx .sx-col > * { margin:0 0 12px; } html.sx .sx-col > *:empty { display:none; }
  html.sx .sx-hero { padding:18px; border-radius:20px; }
  html.sx .sx-hero .v { white-space:nowrap; } html.sx .sx-hero .v small { font-size:16px; font-weight:600; opacity:.85; margin-left:5px; letter-spacing:0; }
  html.sx .sx-hero .whh-bar { margin:14px 0 0; } html.sx .sx-hero .whh-bar i { background:#fff; }
  html.sx .sx-pills { display:flex; flex-wrap:wrap; gap:6px; margin-top:12px; }
  html.sx .sx-pills span { font-size:12.5px; font-weight:600; line-height:1.3; padding:5px 11px; border-radius:999px; background:rgba(255,255,255,.18); color:#fff; }
  html.sx .sx-pills .late { background:#FF3B30; }
  html.sx .sx-acts { display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:8px; }
  html.sx .sx-acts .whh-act { min-height:70px; padding:12px 6px; line-height:1.2; }
  html.sx .sx-stats { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:8px; }
  html.sx .sx-st { background:rgba(118,118,128,.07); border-radius:14px; padding:11px 12px; min-width:0; }
  html.sx .sx-st:last-child:nth-child(odd) { grid-column:1 / -1; }
  html.sx .sx-st .l { font-size:12.5px; color:var(--hint); line-height:1.3; }
  html.sx .sx-st .v { font-size:18px; font-weight:700; letter-spacing:-.01em; color:var(--text); white-space:nowrap; line-height:1.3; margin-top:2px; }
  html.sx .sx-st .v small { font-size:12.5px; font-weight:600; color:var(--hint); margin-left:3px; letter-spacing:0; }
  html.sx .sx-st.g .v { color:#248A3D; } html.gl.sx .sx-st.g .v { color:#8CE99A; }
  html.sx .sx-st .s { font-size:12px; color:var(--hint); }
  html.sx .sv-note { margin:0 0 12px; border:0; border-radius:14px; padding:12px 14px; font-size:13.5px; text-align:left; background:rgba(255,149,0,.14); color:#8A4B00; } html.gl.sx .sv-note { color:#FFC876; }
  html.sx .sx-gap { margin:8px 0 0; }
  html.sx .sv-ask { border:0; border-radius:18px; padding:16px; margin:0; background:rgba(0,122,255,.1); color:var(--text); font-size:14px; } html.sx .sv-ask b { font-size:16px; margin-bottom:4px; }
  html.sx .sv-btns button { border-radius:13px; font-size:14px; }
  html.sx .sp-det { margin:0 0 12px; border-radius:18px; }
  html.sx .sp-det > summary { padding:12px 14px; gap:11px; font-size:15px; font-weight:600; min-height:60px; box-sizing:border-box; }
  html.sx .sp-det > summary .whh-ic { margin:0; } html.sx .sp-det > summary > span { font-size:13px; font-weight:500; text-align:right; margin-right:4px; }
  html.sx .sp-det-in { padding:0 14px 14px; }
  html.sx .sps-total { background:rgba(118,118,128,.12); } html.sx .sps-total .x { font-size:22px; }
  html.sx .sps-cat { text-transform:none; letter-spacing:0; font-size:13px; font-weight:600; }
  html.sx .sv-pr { font-size:14.5px; padding:11px 0; } html.sx .sv-pr i { font-size:17px; }
  html.sx .sp-form { margin:0; border:0; border-radius:18px; padding:16px; }
  html.sx .sp-foot { padding:12px 16px calc(12px + env(safe-area-inset-bottom)); } html.sx .sp-foot .main { font-size:16px; font-weight:600; min-height:50px; }

  /* окна «Возврат» и «График»: шторка, кнопка всегда видна */
  html.sx .sx-form .sx-body { overflow-y:auto; padding:18px 16px 14px; -webkit-overflow-scrolling:touch; }
  html.sx .sx-form .sx-foot { padding:12px 16px calc(8px + env(safe-area-inset-bottom)); border-top:1px solid var(--border); background:var(--card); }
  html.sx .sx-form h3 { font-size:20px; font-weight:700; } html.sx .sx-foot .submit { margin:0; min-height:50px; } html.sx .sx-foot .close-btn { margin:4px 0 0; min-height:40px; }
  html.sx .sx-foot .sv-sum { margin:0 0 10px; border:0; background:rgba(118,118,128,.12); font-size:14.5px; } html.sx .sx-foot .sv-ch { margin-bottom:10px; }
  html.sx .sv-list { max-height:none; overflow:visible; }
  html.sx .sv-it, html.sx .sv-it.on { padding:14px 0; border-radius:0; background:none; }
  html.sx .sv-it .n b { font-size:15px; font-weight:600; } html.sx .sv-it .n span { font-size:13px; }
  html.sx .sv-it .c { flex-wrap:nowrap; align-items:flex-end; gap:8px; margin-top:10px; }
  html.sx .sv-it .c .st { display:flex; background:rgba(118,118,128,.14); border-radius:13px; overflow:hidden; flex:none; }
  html.sx .sv-it .c .st button { width:42px; height:44px; border:0; background:none; border-radius:0; font-size:20px; font-weight:500; color:#0F52BA; }
  html.sx .sv-it .c .st input { width:56px; height:44px; padding:0; border:0; background:none; font-size:16px; font-weight:700; border-radius:0; box-shadow:none; }
  html.sx .sv-it.on .c .st { background:rgba(0,122,255,.16); }
  html.sx .sv-it .c button.all { flex:none; border:0; background:rgba(118,118,128,.14); font-weight:600; border-radius:13px; }
  html.sx .sv-it .c label { flex:0 1 128px; min-width:0; flex-direction:column; align-items:stretch; gap:3px; font-size:11.5px; text-transform:none; letter-spacing:0; margin-bottom:0; }
  html.sx .sv-it .c label input { width:100%; height:44px; font-size:16px; box-sizing:border-box; }
  html.sx input[type=number]::-webkit-inner-spin-button { -webkit-appearance:none; margin:0; } html.sx .sx-form input[type=number] { -moz-appearance:textfield; appearance:textfield; }
  html.sx .sv-gen { border:0; background:rgba(118,118,128,.08); border-radius:18px; padding:14px; } html.sx .sv-gen .wh-tbtn { min-height:44px; }
  html.sx .sv-row input { font-size:16px; } html.sx .sx-form .wh-tbtn-wide { min-height:44px; }

  html.gl.sx .sx-st { background:rgba(255,255,255,.055); }
  html.gl.sx .sx-pills span { background:rgba(255,255,255,.18) !important; } html.gl.sx .sx-pills .late { background:#FF3B30 !important; }
  html.gl.sx .sx-hero .whh-bar { background:rgba(255,255,255,.22) !important; } html.gl.sx .sx-hero .whh-bar i { background:#fff !important; }
  html.sx .sp-hero:not(.zero) { background:linear-gradient(135deg,#0F52BA,#1E6FE8); } html.gl.sx .sp-hero:not(.zero) { background:linear-gradient(135deg,#0F52BA,#1E6FE8) !important; border:0; }
  html.sx .sp-hero .sp-bar .k, html.gl.sx .sp-hero .sp-bar .k { background:#fff !important; }
  html.sx .sp-hero .sp-bar .o, html.gl.sx .sp-hero .sp-bar .o { background:#FF5A50 !important; }
  html.sx .sp-hero .sp-leg .k::before, html.gl.sx .sp-hero .sp-leg .k::before { background:#fff !important; } html.sx .sp-hero .sp-leg .o::before, html.gl.sx .sp-hero .sp-leg .o::before { background:#FF5A50 !important; }
  html.gl.sx .sp-foot .main { background:#0A84FF !important; border-color:transparent; }
  html.sx .sx-form .sv-it input, html.sx .sx-form .sv-row input, html.sx .sx-form .sv-row button { margin:0 !important; }
  html.sx:not(.gl) .sp-sheet, html.sx:not(.gl) .sp-foot { background:#F2F2F7 !important; }
  html.sx:not(.gl) .sp-sheet.sx-form, html.sx:not(.gl) .sx-form .sx-foot { background:#fff !important; }
  html.sx:not(.gl) :is(.sx-st, .sp-det, .sx-cols .sp-form, .sx-acts .whh-act) { background:#fff !important; box-shadow:0 1px 2px rgba(0,0,0,.04) !important; }
  html.sx:not(.gl) :is(.sps-total, .sx-form .sv-sum, .sx-form .sv-gen, .sv-it:not(.on) .st, .sv-it .c button.all) { background:#F2F2F7 !important; }
  html.sx:not(.gl) .sx-form .sx-body { background:#fff; }
  html.sx .sp-head { position:sticky; top:-6px; z-index:3; background:#F2F2F7; } html.gl.sx .sp-head { background:#1C1C1E; }
  html.sx .sp-x { z-index:4; } @media (min-width:700px) { html.sx .sp-head { top:-16px; } }
  html.sx .sp-det-in input[type=date] { min-width:0; width:100%; box-sizing:border-box; } html.sx .sp-det-in label { min-width:0; }
  html.sx .sv-it .c button { min-height:44px !important; height:44px !important; } html.sx .sv-it .c .st { align-items:center; height:44px; }
  html.sx .sx-foot .sv-sum b { min-width:0; text-align:right; white-space:normal; }
  html.sx .sp-det-in, html.sx .sps-cat { min-width:0; overflow-wrap:anywhere; }
  html.sx body:has(.sp-sheet-ov.open) .demo-tg { display:none; }
  @media (max-width:360px) { html.sx .sv-it .c button.all { padding:0 9px; } html.sx .sv-it .c .st button { width:36px; } html.sx .sv-it .c .st input { width:46px; } html.sx .sx-hero .v { font-size:28px; } }
  @media (min-width:700px) {
    html.sx .modal-overlay.sp-sheet-ov { align-items:center; padding:20px; box-sizing:border-box; }
    html.sx .sp-sheet { width:100% !important; max-width:960px !important; max-height:calc(100vh - 40px) !important; border-radius:26px !important; }
    html.sx .sp-sheet.sx-form { max-width:600px !important; }
    html.sx .sp-grab { display:none; }
    html.sx .sp-sheet-body { padding:16px 22px 14px; }
    html.sx .sx-cols { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); gap:16px; align-items:start; }
    html.sx .sp-foot { padding:14px 22px; justify-content:flex-end; } html.sx .sp-foot .main { flex:0 1 calc(50% - 8px); }
    html.sx .sx-form .sx-body { padding:22px 22px 14px; } html.sx .sx-form .sx-foot { padding:14px 22px 10px; }
    html.sx .sv-it .c label { flex-basis:170px; }
  }
</style>
"""

JS = r"""
<script>
const SV = { op: null, ret: null, plan: null };
const SV_NEED_RATE = 'no_rate';
function svNum(v, cur) {
  v = Number(v || 0);
  if (cur !== 'USD') return fmtNum(Math.round(v));
  return v.toLocaleString('ru-RU', { minimumFractionDigits: Math.abs(v - Math.round(v)) > 0.004 ? 2 : 0, maximumFractionDigits: 2 });
}
function svM(v, cur) { return cur === 'USD' ? '$' + svNum(v, cur) : svNum(v, cur) + ' ' + T.currency; }
// на плитках крупные сумы — коротко («6,2 млн»), доллары целиком
function svBig(v, cur) { return cur === 'USD' ? svM(v, cur) : supShort(v) + ' ' + T.currency; }
function svOther(v, cur) {   // та же сумма во второй валюте — для справки
  if (!(USD_RATE > 0) || !v) return '';
  return '≈ ' + (cur === 'USD' ? fmtShort(Math.round(v * USD_RATE)) + ' ' + T.currency : fmtUsd(v / USD_RATE));
}
function svRound(v, cur) { return cur === 'USD' ? Math.round(v * 100) / 100 : Math.round(v); }

// ---------- карточка фирмы ----------
function svCard() {
  if (SUP_LOOK) return sxCard();
  const c = SUP.card, act = !!c.supplier.is_active, bal = document.querySelector('#supCardBody .sp-bal');
  if (!bal) return;
  const chips = bal.querySelector('.chips'), warn = [...bal.querySelectorAll('.sd-note')].map(x => x.outerHTML).join('');
  const box = document.createElement('div');
  box.innerHTML = `<div id="svTop"></div>${chips ? '<div class="chips" style="margin-top:8px; display:flex; flex-wrap:wrap; gap:6px;">' + chips.innerHTML + '</div>' : ''}${warn}
    <div id="svOpen"></div>
    ${act ? `<div class="sv-btns"><button type="button" class="wh-tbtn" onclick="svRetOpen()"><i class="fa-solid fa-rotate-left"></i> ${T.sv_return_btn}</button>
      ${c.debt.cur_balance < 0 ? `<button type="button" class="wh-tbtn" onclick="openSupPayForm('refund')"><i class="fa-solid fa-hand-holding-dollar"></i> ${T.sv_refund_btn}</button>` : `<button type="button" class="wh-tbtn" onclick="svPlanOpen()"><i class="fa-regular fa-calendar"></i> ${c.debt.plan ? T.sv_plan_edit : T.sv_plan_btn}</button>`}</div>` : ''}
    <div id="svPlanBox"></div>`;
  bal.replaceWith(box);
  svTiles();
  svPlanBox();
  svOpening();
}
function svTiles() {
  if (SUP_LOOK) return sxMoney();
  const el = document.getElementById('svTop');
  if (!el || !SUP.card) return;
  const d = SUP.card.debt, cur = d.cur, b = d.cur_balance, st = SUP.stock && !SUP.stock.error ? SUP.stock.totals : null;
  const stock = st ? svRound(cur === 'USD' ? st.value / (USD_RATE || d.rate) : st.value, cur) : null;
  const paid = [d.cur_paid ? `${T.sp_tot_paid} ${svBig(d.cur_paid, cur)}` : '', d.cur_returned ? `${T.sv_returned} ${svBig(d.cur_returned, cur)}` : ''].filter(Boolean).join('<br>');
  // сколько уже продано — оценка: взяли − вернули − лежит сейчас (по цене закупки)
  const sold = st && d.cur_charged ? svRound(d.cur_charged - d.cur_returned - stock, cur) : 0;
  el.innerHTML = `<div class="sv-tiles">
    <div class="sv-tile ${b > 0 ? 'r' : b < 0 ? 'b' : 'g'}"><div class="l">${b < 0 ? T.sv_they_owe : T.sv_you_owe}</div><div class="x">${svBig(Math.abs(b), cur)}</div>
      <div class="s">${[svOther(Math.abs(b), cur), paid].filter(Boolean).join('<br>') || T.sd_no_debt}</div></div>
    <div class="sv-tile g"><div class="l">${T.sv_stock}</div><div class="x">${stock == null ? '…' : svBig(stock, cur)}</div>
      <div class="s">${stock == null ? '' : [svOther(stock, cur), sold > 0 ? T.sv_sold.replace('{sum}', svBig(sold, cur)) : ''].filter(Boolean).join('<br>')}</div></div></div>
    ${stock != null && b > 0 && b - stock > (cur === 'USD' ? 1 : 1000) && d.cur_charged ? `<div class="sv-note">${T.sv_gap.replace('{sum}', svBig(svRound(b - stock, cur), cur))}</div>` : ''}`;
}
function svPlanBox() {
  const el = document.getElementById('svPlanBox'), d = SUP.card.debt, p = d.plan;
  if (!el) return;
  if (!p || !p.rows.length) { el.innerHTML = ''; return; }
  let next = false;
  const rows = p.rows.map(r => {
    const first = r.state === 'wait' && !next; if (first) next = true;
    const sub = r.state === 'paid' ? T.sv_st_paid : r.state === 'overdue' ? T.sv_st_late : r.state === 'today' ? T.sp_chip_today : first ? T.sv_st_next : '';
    const part = r.paid && r.rest ? T.sv_st_part.replace('{sum}', svM(r.paid, d.cur)) : '';
    const ic = r.state === 'paid' ? 'fa-circle-check' : r.state === 'overdue' ? 'fa-circle-exclamation' : first || r.state === 'today' ? 'fa-clock' : 'fa-circle';
    return `<div class="sv-pr ${first ? 'next' : r.state}"><i class="${ic === 'fa-circle' ? 'fa-regular' : 'fa-solid'} ${ic}"></i><span>${ordDate(r.due)}<small>${[sub, part].filter(Boolean).join(' · ')}</small></span><b>${svM(r.rest || r.amount, d.cur)}</b></div>`;
  }).join('');
  const paid = p.rows.filter(r => r.state === 'paid').length;
  el.innerHTML = `<details class="sp-det" open><summary>${T.sv_plan_title}<span>${T.sv_plan_done.replace('{n}', paid).replace('{m}', p.rows.length)}</span></summary><div class="sp-det-in">${rows}
    ${p.unplanned > 0 ? `<div class="sv-note">${T.sv_unplanned.replace('{sum}', svM(p.unplanned, d.cur))}</div>` : ''}</div></details>`;
}

// ---------- вид «как во всех разделах» ----------
if (SUP_LOOK) document.documentElement.classList.add('sx');
function sxV(v, cur) {   // крупная цифра и маленькая единица, всегда в одну строку
  return cur === 'USD' ? svM(v, cur) : `${supShort(v)}<small>${T.currency}</small>`;
}
function sxCard() {
  const c = SUP.card, s = c.supplier, d = c.debt, act = !!s.is_active, body = document.getElementById('supCardBody');
  const bal = body.querySelector('.sp-bal'), form = document.getElementById('supPayForm'), det = [...body.querySelectorAll(':scope > .sp-det')];
  if (!bal) return;
  const warn = [...bal.querySelectorAll('.sd-note')].map(x => x.outerHTML).join('');
  const hc = body.querySelector('.sp-head .c');
  if (hc) {
    const link = [s.phone ? `<a href="tel:${escapeHtml(s.phone.replace(/[^+0-9]/g, ''))}">${escapeHtml(s.phone)}</a>` : '',
      s.telegram ? `<a href="https://t.me/${escapeHtml(s.telegram)}" target="_blank" rel="noopener">@${escapeHtml(s.telegram)}</a>` : ''].filter(Boolean).join(' · ');
    const who = [s.contact, s.delivery_days].filter(Boolean).map(escapeHtml).join(' · ');
    hc.innerHTML = [link, who].filter(Boolean).map(x => `<div>${x}</div>`).join('');
  }
  const go = f => `closeWhModal('supCardModal'); ${f}(${s.id})`;
  const tile = (ic, t, f) => `<button type="button" class="whh-act" onclick="${f}"><i class="${ic}"></i>${t}</button>`;
  const cols = document.createElement('div');
  cols.className = 'sx-cols';
  cols.innerHTML = `<div class="sx-col"><div id="sxHero"></div><div id="sxWarn">${warn}</div>
    ${act ? `<div class="sx-acts">${tile('fa-solid fa-cart-plus', T.sx_order, go('openNewOrder'))}${tile('fa-solid fa-rotate-left', T.sx_return, 'svRetOpen()')}${
      d.cur_balance < 0 ? tile('fa-solid fa-hand-holding-dollar', T.sx_refund, "openSupPayForm('refund')") : tile('fa-solid fa-calendar-days', T.sx_plan, 'svPlanOpen()')}${
      tile('fa-solid fa-boxes-stacked', T.sup_assign_short, go('openSupProducts'))}${tile('fa-solid fa-file-invoice', T.sp_charge_btn, "openSupPayForm('charge')")}${tile('fa-solid fa-pen', T.sup_edit_short, go('openSupplierModal'))}</div>` : ''}
    <div id="svOpen"></div><div id="sxForm"></div><div id="sxStats"></div><div id="svPlanBox"></div></div><div class="sx-col"></div>`;
  bal.replaceWith(cols);
  const old = body.querySelector('.sp-acts'); if (old) old.remove();
  document.getElementById('sxForm').replaceWith(form);
  const wide = window.innerWidth >= 700, icons = STOCK_VALUES ? [['fa-boxes-stacked', 'b'], ['fa-clock-rotate-left', 's'], ['fa-tags', 'p'], ['fa-file-excel', 'g']] : [['fa-clock-rotate-left', 's'], ['fa-tags', 'p'], ['fa-file-excel', 'g']];
  det.forEach((x, i) => {
    const ic = icons[i] || icons[1];
    x.querySelector('summary').insertAdjacentHTML('afterbegin', `<i class="whh-ic ${ic[1]} fa-solid ${ic[0]}"></i>`);
    x.open = wide ? i === 0 : false;
    cols.lastElementChild.appendChild(x);
  });
  sxMoney(); svPlanBox();
  const ps = document.querySelector('#svPlanBox summary');
  if (ps) ps.insertAdjacentHTML('afterbegin', '<i class="whh-ic a fa-solid fa-calendar-days"></i>');
  svOpening();
}
function sxMoney() {
  const hero = document.getElementById('sxHero'), box = document.getElementById('sxStats');
  if (!hero || !SUP.card) return;
  const s = SUP.card.supplier, d = SUP.card.debt, cur = d.cur, b = d.cur_balance, st = SUP.stock && !SUP.stock.error ? SUP.stock.totals : null;
  const stock = st ? svRound(cur === 'USD' ? st.value / (USD_RATE || d.rate) : st.value, cur) : null, closed = d.cur_paid + d.cur_returned;
  const pct = d.cur_charged > 0 ? Math.max(0, Math.min(100, Math.round(closed / d.cur_charged * 100))) : 0;
  const pills = [d.cur_overdue > 0 ? `<span class="late">${supStatus(null, d).t} · ${svBig(d.cur_overdue, cur)}</span>` : '',
    d.next_due && b > 0 ? `<span>${T.sx_next.replace('{sum}', svBig(d.next_due.cur_amount, cur)).replace('{date}', ordDate(d.next_due.date).slice(0, 5))}</span>` : '',
    s.pay_days != null && !d.plan ? `<span>${T.sx_terms.replace('{n}', s.pay_days)}</span>` : ''].join('');
  hero.className = 'card whh-hero sx-hero';
  hero.innerHTML = `<div class="l">${b < 0 ? T.sv_they_owe : T.sv_you_owe}</div><div class="v">${b ? sxV(Math.abs(b), cur) : cur === 'USD' ? '$0' : `0<small>${T.currency}</small>`}</div>
    <div class="s">${b ? svOther(Math.abs(b), cur) : T.sd_no_debt}${d.cur_charged ? `${b && svOther(1, cur) ? ' · ' : ' '}${T.sx_paid_pct.replace('{n}', pct)}` : ''}</div>
    ${d.cur_charged ? `<div class="whh-bar"><i style="width:${pct}%"></i></div>` : ''}${pills ? `<div class="sx-pills">${pills}</div>` : ''}`;
  const sold = st && d.cur_charged ? svRound(d.cur_charged - d.cur_returned - stock, cur) : 0;
  const t = (l, v, k, sub) => `<div class="sx-st ${k || ''}"><div class="l">${l}</div><div class="v">${v}</div>${sub ? `<div class="s">${sub}</div>` : ''}</div>`;
  box.innerHTML = `<div class="sx-stats">${t(T.sv_stock, stock == null ? '…' : stock ? sxV(stock, cur) : '0', 'g', stock ? svOther(stock, cur) : '')}${
    t(T.sp_tot_bought, d.cur_charged ? sxV(d.cur_charged, cur) : '0', '', svOther(d.cur_charged, cur))}${t(T.sp_tot_paid, d.cur_paid ? sxV(d.cur_paid, cur) : '0', '', svOther(d.cur_paid, cur))}${
    sold > 0 ? t(T.sx_sold, sxV(sold, cur), '', svOther(sold, cur)) : ''}${d.cur_returned ? t(T.sv_returned, sxV(d.cur_returned, cur), '', svOther(d.cur_returned, cur)) : ''}</div>${
    stock != null && b > 0 && b - stock > (cur === 'USD' ? 1 : 1000) && d.cur_charged ? `<div class="sv-note sx-gap">${T.sv_gap.replace('{sum}', svBig(svRound(b - stock, cur), cur))}</div>` : ''}`;
}

// ---------- «вы ещё должны за этот товар?» ----------
function svDismissed(id) { try { return localStorage.getItem('sv_open_' + id) === '1'; } catch (e) { return false; } }
async function svOpening() {
  const id = SUP.cardId, el = document.getElementById('svOpen');
  if (!el || !SUP.card.supplier.is_active) return;
  let o = SV.op && SV.op.id === id ? SV.op : null;
  if (!o && !SUP.card.debt.cur_charged && !svDismissed(id)) {   // товар есть, а долга никто не записывал
    const d = await ordFetch(`/api/suppliers/${id}/opening`);
    if (SUP.cardId !== id || !d.ok) return;
    o = { id, ...d };
  }
  const box = document.getElementById('svOpen');
  if (!box) return;
  if (!o || !(o.amount > 0)) { box.innerHTML = ''; return; }
  SV.op = o;
  box.innerHTML = `<div class="sv-ask"><b>${T.sv_open_q}</b>${T.sv_open_d.replace('{sum}', svM(o.amount, o.cur)).replace('{n}', o.n)}${o.missing ? ' ' + T.sv_open_missing.replace('{n}', o.missing) : ''}
    <div class="sv-btns"><button type="button" class="wh-tbtn wh-tbtn-primary" onclick="svOpenAll(this)">${T.sv_open_all}</button><button type="button" class="wh-tbtn" onclick="svOpenPart()">${T.sv_open_part}</button><button type="button" class="wh-tbtn" onclick="svOpenNo()">${T.sv_open_no}</button></div></div>`;
}
function svOpenDone() { SV.op = null; const el = document.getElementById('svOpen'); if (el) el.innerHTML = ''; }
async function svCharge(id, amount, cur, note, kind) {
  const body = { kind: kind || 'charge', currency: cur, rate: USD_RATE || null, note, method: kind === 'payment' ? 'cash' : null, token: supNewToken() };
  if (cur === 'USD') body.amount_usd = amount; else body.amount = amount;
  const d = await ordFetch(`/api/suppliers/${id}/payments`, 'POST', body);
  if (!d.ok) { showMsg(ordErr(d), false); return false; }
  showMsg(kind === 'payment' ? T.sd_payment_saved : T.sd_charge_saved, true);
  return true;
}
async function svOpenAll(btn) {
  const o = SV.op; if (!o) return;
  btn.disabled = true;
  if (!await svCharge(o.id, o.amount, o.cur, T.sv_open_note)) { btn.disabled = false; return; }
  svOpenDone(); loadSuppliers(); reloadSupplierCard();
}
function svOpenPart() {
  const o = SV.op; svOpenDone(); openSupPayForm('charge');
  spSetCur(o.cur); document.getElementById('sp_amount').value = o.amount; document.getElementById('sp_note').value = T.sv_open_note; spRecalc();
}
function svOpenNo() { try { localStorage.setItem('sv_open_' + SV.op.id, '1'); } catch (e) {} svOpenDone(); }

// пополнили склад товаром фирмы без заказа — это тоже долг?
function svAfterRestock(p, qty, price, usd) {
  const s = p && p.supplier_id ? SUP.list.find(x => x.id === p.supplier_id) : null;
  if (!s || !(qty > 0)) return;
  const cur = s.cur || 'UZS', sum = qty * (price || p.purchase_price || 0);
  const amount = svRound(cur === 'USD' ? (usd > 0 ? qty * usd : USD_RATE > 0 ? sum / USD_RATE : 0) : sum, cur);
  if (!(amount > 0)) return;
  document.getElementById('svAskT').textContent = T.sv_rs_q;
  document.getElementById('svAskD').textContent = T.sv_rs_d.replace('{name}', s.name).replace('{sum}', svM(amount, cur)).replace('{p}', p.name);
  const y = document.getElementById('svAskYes');
  y.textContent = T.sv_rs_yes; y.disabled = false;
  document.getElementById('svAskNo').textContent = T.sv_rs_no;
  const paid = document.getElementById('svAskPaid'), note = `${T.whs_mv_restock}: ${p.name}, ${whQty(qty)} ${whUnit(p.unit)}`.slice(0, 200);
  paid.textContent = T.sv_rs_paid; paid.disabled = false;
  // «оплатил сразу» — приход и оплата вместе: долг не меняется, а покупка остаётся в истории фирмы
  const go = async withPay => {
    y.disabled = paid.disabled = true;
    if (!await svCharge(s.id, amount, cur, note)) { y.disabled = paid.disabled = false; return; }
    if (withPay) await svCharge(s.id, amount, cur, note, 'payment');
    closeWhModal('svAskModal'); loadSuppliers();
  };
  y.onclick = () => go(false);
  paid.onclick = () => go(true);
  document.getElementById('svAskModal').classList.add('open');
}

// ---------- возврат товара фирме ----------
async function svRetOpen() {
  const id = SUP.cardId, d = await ordFetch(`/api/suppliers/${id}/returnable`);
  if (!d.ok) { showMsg(ordErr(d), false); return; }
  SV.ret = { id, d, q: {}, p: {}, excess: 'credit', token: supNewToken(), busy: false };
  document.getElementById('svRetSearch').value = '';
  document.getElementById('svRetNote').value = '';
  const dt = document.getElementById('svRetDate'); dt.value = dt.max = fmtDate(new Date());
  svRetRows(); svRetSum();
  document.getElementById('svRetModal').classList.add('open');
}
function svRetRows() {
  const r = SV.ret, q = document.getElementById('svRetSearch').value.trim().toLowerCase(), cur = r.d.cur;
  const list = r.d.items.filter(i => !q || i.name.toLowerCase().includes(q));
  document.getElementById('svRetList').innerHTML = list.length ? list.map(i => {
    const n = r.q[i.id] || 0, pr = r.p[i.id] !== undefined ? r.p[i.id] : i.price;
    const br = i.branch_qty ? ` · ${T.sv_in_branches.replace('{n}', whQty(i.branch_qty) + ' ' + whUnit(i.unit))}` : '';
    return `<div class="sv-it ${n ? 'on' : ''}" id="sv_i${i.id}"><div class="n"><b>${escapeHtml(i.name)}</b><span>${T.sv_have} ${whQty(i.have)} ${whUnit(i.unit)}${br}</span></div>
      ${i.have > 0 ? `<div class="c"><span class="st"><button type="button" onclick="svRetStep(${i.id}, -1)" aria-label="−">−</button><input type="number" inputmode="decimal" min="0" step="any" id="sv_q${i.id}" value="${n || ''}" placeholder="0" oninput="svRetQty(${i.id}, this.value)" aria-label="${T.sv_qty}"><button type="button" onclick="svRetStep(${i.id}, 1)" aria-label="+">+</button></span><button type="button" class="all" onclick="svRetAll(${i.id})">${T.sv_all}</button>
        <label><span>${cur === 'USD' ? T.sv_price_usd : T.sv_price}</span><input type="number" inputmode="decimal" min="0" step="any" value="${pr == null ? '' : pr}" oninput="svRetPrice(${i.id}, this.value)"></label></div>` : ''}</div>`;
  }).join('') : `<div class="hint-text" style="padding:12px 0;">${r.d.items.length ? T.whs_nothing_found : T.sv_ret_empty}</div>`;
}
function svRetItem(id) { return SV.ret.d.items.find(i => i.id === id); }
function svRetQty(id, v) {
  const i = svRetItem(id), n = Math.max(0, Math.round((parseFloat(v) || 0) * 1000) / 1000);
  SV.ret.q[id] = Math.min(n, i.have);
  if (n > i.have) document.getElementById('sv_q' + id).value = i.have;
  document.getElementById('sv_i' + id).classList.toggle('on', n > 0);
  svRetSum();
}
function svRetStep(id, d) { const el = document.getElementById('sv_q' + id); el.value = Math.min(svRetItem(id).have, Math.max(0, Math.round(((parseFloat(el.value) || 0) + d) * 1000) / 1000)) || ''; svRetQty(id, el.value); }
function svRetAll(id) { const el = document.getElementById('sv_q' + id); el.value = svRetItem(id).have; svRetQty(id, el.value); }
function svRetPrice(id, v) { SV.ret.p[id] = v === '' ? null : Math.max(0, parseFloat(v) || 0); svRetSum(); }
function svRetLines() {
  const r = SV.ret;
  return r.d.items.filter(i => r.q[i.id] > 0).map(i => ({ product_id: i.id, qty: r.q[i.id], price: r.p[i.id] !== undefined ? r.p[i.id] : i.price }));
}
function svRetTotal() { const c = SV.ret.d.cur; return svRound(svRetLines().reduce((a, l) => a + svRound(l.qty * (l.price || 0), c), 0), c); }
function svRetSum() {
  const r = SV.ret, cur = r.d.cur, t = svRetTotal(), b = r.d.balance, over = svRound(t - Math.max(0, b), cur), el = document.getElementById('svRetSum');
  document.getElementById('svRetBtn').disabled = !(t > 0);
  if (!(t > 0)) { el.innerHTML = ''; return; }
  const after = svRound(b - t + (over > 0 && r.excess === 'cash' ? over : 0), cur);
  const say = v => v < 0 ? `${T.sv_they_owe_s} ${svM(-v, cur)}` : svM(v, cur);
  el.innerHTML = `<div class="sv-sum"><div><span>${T.sv_ret_total}</span><b>${svM(t, cur)}</b></div><div><span>${T.sv_owe_firm}</span><b>${say(b)} → ${say(after)}</b></div></div>
    ${over > 0 ? `<div class="hint-text" style="margin-bottom:6px;">${T.sv_over_q.replace('{sum}', svM(over, cur))}</div><div class="sv-ch"><button type="button" class="${r.excess === 'credit' ? 'on' : ''}" onclick="svRetExcess('credit')">${T.sv_over_credit}</button><button type="button" class="${r.excess === 'cash' ? 'on' : ''}" onclick="svRetExcess('cash')">${T.sv_over_cash}</button></div>` : ''}`;
}
function svRetExcess(v) { SV.ret.excess = v; svRetSum(); }
async function svRetSave() {
  const r = SV.ret, lines = svRetLines();
  if (r.busy || !lines.length) return;
  if (lines.some(l => l.price == null)) { showMsg(T.sv_need_price, false); return; }
  if (!confirm(T.sv_ret_sure.replace('{n}', lines.length).replace('{sum}', svM(svRetTotal(), r.d.cur)))) return;
  r.busy = true;
  const d = await ordFetch(`/api/suppliers/${r.id}/returns`, 'POST', { lines, excess: r.excess, token: r.token,
    date: document.getElementById('svRetDate').value, note: document.getElementById('svRetNote').value });
  r.busy = false;
  if (!d.ok) { showMsg(d.error === 'not_enough' ? T.sv_err_enough.replace('{name}', escapeHtml(d.name)).replace('{n}', whQty(d.have)) : ordErr(d), false); return; }
  closeWhModal('svRetModal');
  showMsg(T.sv_ret_ok, true);
  svRefresh();
}
function svRefresh() { WH.net = null; loadWarehouse(); loadSuppliers(); if (SUP.cardId) { loadSupStock(SUP.cardId); reloadSupplierCard(); } }
async function svRetCancel(id) {
  const reason = prompt(T.sv_ret_cancel, '');
  if (reason === null) return;
  const d = await ordFetch(`/api/suppliers/${SUP.cardId}/returns/${id}/cancel`, 'POST', { reason });
  if (!d.ok) { showMsg(ordErr(d), false); return; }
  showMsg(T.sv_ret_cancelled, true);
  svRefresh();
}
async function svRetInfo(id, el) {
  const old = el.querySelector('.sv-lines');
  if (old) { old.remove(); return; }
  const d = await ordFetch(`/api/suppliers/${SUP.cardId}/returns/${id}`);
  if (!d.ok || el.querySelector('.sv-lines')) return;
  const cur = SUP.card.debt.cur, box = document.createElement('span');
  box.className = 'sv-lines';
  box.innerHTML = d.ret.lines.map(l => `${escapeHtml(l.name)} · ${whQty(l.qty)} ${whUnit(l.unit)} × ${svM(cur === 'USD' && l.price_usd != null ? l.price_usd : l.price, cur === 'USD' && l.price_usd != null ? 'USD' : 'UZS')}`).join('<br>');
  el.querySelector('.pl-name').appendChild(box);
}

// ---------- график оплаты ----------
function svIso(d) { return fmtDate(d); }
function svNextDate(iso, every, n) {
  const [y, m, d] = iso.split('-').map(Number);
  if (every !== 'm') return svIso(new Date(y, m - 1, d + n * Number(every)));
  const last = new Date(y, m - 1 + n + 1, 0).getDate();   // 31-е число → последний день короткого месяца
  return svIso(new Date(y, m - 1 + n, Math.min(d, last)));
}
function svPlanOpen() {
  const d = SUP.card.debt, cur = d.cur;
  if (!(d.cur_balance > 0)) { showMsg(T.sv_plan_nodebt, false); return; }
  const rows = d.plan ? d.plan.rows.filter(r => r.rest > 0).map(r => ({ due: r.due, amount: r.rest })) : [];
  SV.plan = { rows, had: !!(d.plan && d.plan.rows.length) };
  const u = cur === 'USD' ? '$' : T.currency;
  document.getElementById('svPlanDebt').textContent = `${T.sv_owe_firm}: ${svM(d.cur_balance, cur)}`;
  document.getElementById('svGenAmtL').textContent = `${T.sv_plan_amt}, ${u}`;
  document.getElementById('svGenStepL').textContent = `${T.sv_plan_step}, ${u}`;
  document.getElementById('svGenAmt').value = '';
  document.getElementById('svGenStep').value = '';
  document.getElementById('svGenFrom').value = svNextDate(fmtDate(new Date()), 'm', 1);
  document.getElementById('svPlanDel').style.display = SV.plan.had ? '' : 'none';
  svPlanDraw();
  document.getElementById('svPlanModal').classList.add('open');
}
function svPlanGen() {
  const cur = SUP.card.debt.cur, a = parseFloat(document.getElementById('svGenAmt').value), step = parseFloat(document.getElementById('svGenStep').value) || 0;
  const from = document.getElementById('svGenFrom').value, every = document.getElementById('svGenEvery').value;
  if (!(a > 0)) { showMsg(T.sd_err_amount, false); return; }
  if (!from) { showMsg(T.sv_err_date, false); return; }
  const rows = [];
  let left = SUP.card.debt.cur_balance;
  for (let n = 0; left > 0.004 && n < 120; n++) {
    const want = svRound(a + step * n, cur);
    if (!(want > 0)) break;   // убывающий платёж дошёл до нуля раньше долга
    // хвост меньше десятой части платежа — не отдельная строка, а прибавка к последней
    const x = left - want <= want * 0.1 ? left : svRound(want, cur);
    rows.push({ due: svNextDate(from, every, n), amount: x });
    left = svRound(left - x, cur);
  }
  SV.plan.rows = rows;
  svPlanDraw();
}
function svPlanDraw() {
  const cur = SUP.card.debt.cur;
  document.getElementById('svPlanRows').innerHTML = SV.plan.rows.map((r, i) => `<div class="sv-row"><input type="date" value="${r.due}" onchange="SV.plan.rows[${i}].due = this.value" aria-label="${T.sd_date}"><input type="number" inputmode="decimal" min="0" step="any" value="${r.amount || ''}" oninput="SV.plan.rows[${i}].amount = parseFloat(this.value) || 0; svPlanSum()" aria-label="${T.sv_plan_amt}"><button type="button" onclick="SV.plan.rows.splice(${i}, 1); svPlanDraw()" aria-label="${T.sp_cancel}"><i class="fa-solid fa-xmark"></i></button></div>`).join('');
  svPlanSum(cur);
}
function svPlanSum() {
  const cur = SUP.card.debt.cur, t = svRound(SV.plan.rows.reduce((a, r) => a + (r.amount || 0), 0), cur), left = svRound(SUP.card.debt.cur_balance - t, cur);
  document.getElementById('svPlanSum').innerHTML = `<div><span>${T.sv_plan_total.replace('{n}', SV.plan.rows.length)}</span><b>${svM(t, cur)}</b></div>
    <div><span>${left > 0 ? T.sv_plan_left : left < 0 ? T.sv_plan_over : T.sv_plan_even}</span><b style="color:${left ? '#B45309' : '#15803D'};">${left ? svM(Math.abs(left), cur) : '✓'}</b></div>`;
}
function svPlanAdd() {
  const l = SV.plan.rows[SV.plan.rows.length - 1], left = SUP.card.debt.cur_balance - SV.plan.rows.reduce((a, r) => a + (r.amount || 0), 0);
  SV.plan.rows.push({ due: svNextDate(l && l.due ? l.due : fmtDate(new Date()), 'm', 1), amount: left > 0 ? svRound(left, SUP.card.debt.cur) : 0 });
  svPlanDraw();
}
async function svPlanSend(rows) {
  const d = await ordFetch(`/api/suppliers/${SUP.cardId}/plan`, 'POST', { rows });
  if (!d.ok) { showMsg(d.error === 'bad_date' ? T.sv_err_date : d.error === 'bad_amount' ? T.sd_err_amount : ordErr(d), false); return; }
  closeWhModal('svPlanModal');
  showMsg(rows.length ? T.sv_plan_ok : T.sv_plan_gone, true);
  loadSuppliers(); reloadSupplierCard();
}
function svPlanSave() { if (!SV.plan.rows.length) { showMsg(T.sv_plan_empty, false); return; } svPlanSend(SV.plan.rows); }
function svPlanDelete() { if (confirm(T.sv_plan_del_sure)) svPlanSend([]); }
</script>
"""
