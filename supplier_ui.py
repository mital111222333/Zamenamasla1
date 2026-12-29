r"""
Карточка фирмы: долг и товар на складе рядом, возврат товара, график оплаты,
вопрос «вы ещё должны за этот товар?». Вставляется в панель в webapp.py; текст
проходит через Jinja, поэтому в JS и CSS нет «{{», «{%» и «{#».
"""

MODALS_HTML = r"""
{% if supplier_v2 %}
<div class="modal-overlay" id="svRetModal">
  <div class="modal modal-wide" style="text-align:left;">
    <h3 style="text-align:center; margin:0 0 4px;">{{ T.sv_ret_title }}</h3>
    <div class="hint-text" style="text-align:center; margin-bottom:10px;">{{ T.sv_ret_hint }}</div>
    <div class="wh-search" style="margin-bottom:8px;"><i class="fa-solid fa-magnifying-glass"></i><input id="svRetSearch" placeholder="{{ T.whs_search }}" oninput="svRetRows()" autocomplete="off"></div>
    <div id="svRetList" class="sv-list"></div>
    <div class="ord-recv-grid" style="margin-top:10px;">
      <label>{{ T.sd_date }}<input type="date" id="svRetDate"></label>
      <label>{{ T.sd_note }}<input id="svRetNote" maxlength="200" placeholder="{{ T.sv_ret_note_ph }}"></label>
    </div>
    <div id="svRetSum"></div>
    <button class="submit" id="svRetBtn" onclick="svRetSave()">{{ T.sv_ret_save }}</button>
    <button class="close-btn" onclick="closeWhModal('svRetModal')">{{ T.sp_cancel_form }}</button>
  </div>
</div>
<div class="modal-overlay" id="svPlanModal">
  <div class="modal modal-wide" style="text-align:left;">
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
    <div id="svPlanSum" class="sv-sum"></div>
    <button class="submit" onclick="svPlanSave()">{{ T.sv_plan_save }}</button>
    <button class="close-btn" id="svPlanDel" style="color:#B91C1C;" onclick="svPlanDelete()">{{ T.sv_plan_del }}</button>
    <button class="close-btn" onclick="closeWhModal('svPlanModal')">{{ T.sp_cancel_form }}</button>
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
      ${i.have > 0 ? `<div class="c"><button type="button" onclick="svRetStep(${i.id}, -1)" aria-label="−">−</button><input type="number" inputmode="decimal" min="0" step="any" id="sv_q${i.id}" value="${n || ''}" placeholder="0" oninput="svRetQty(${i.id}, this.value)" aria-label="${T.sv_qty}"><button type="button" onclick="svRetStep(${i.id}, 1)" aria-label="+">+</button><button type="button" class="all" onclick="svRetAll(${i.id})">${T.sv_all}</button>
        <label>${cur === 'USD' ? T.sv_price_usd : T.sv_price}<input type="number" inputmode="decimal" min="0" step="any" value="${pr == null ? '' : pr}" oninput="svRetPrice(${i.id}, this.value)"></label></div>` : ''}</div>`;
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
