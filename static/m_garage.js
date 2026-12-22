// «Мой гараж» в стиле iOS: большая карточка машины с кольцом ресурса масла,
// плитки-виджеты, «Последняя замена» и список действий. Включается флагом
// garage_ios (S.data.garage_ios). Пользуется общими функциями мини-приложения:
// S, T, esc, num, dt, car, forecast, go, book, openPassport, sharePassport,
// openSell, openRoute, itemsText, haptic, PTS.
/* global S, T, esc, num, dt, car, forecast, go, itemsText, PTS */
(function () {
  'use strict';
  var P = 'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"';
  var IC = {
    car: '<path d="M5 17h14M6 17v2M18 17v2M4 13l2-5.5h12l2 5.5v4H4z"/><circle cx="8" cy="14.5" r=".9"/><circle cx="16" cy="14.5" r=".9"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    hist: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 2"/>',
    pin: '<path d="M12 21s-7-6.1-7-11.5A7 7 0 0 1 19 9.5C19 14.9 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/>',
    doc: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
    cal: '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    check: '<path d="M20 6L9 17l-5-5"/>',
    book: '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 19V5M8 7h7M8 11h5"/>',
    share: '<path d="M12 3v13M7 8l5-5 5 5"/><path d="M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6"/>',
    tag: '<path d="M20.6 13.4l-7.2 7.2a2 2 0 0 1-2.8 0L3 13V3h10l7.6 7.6a2 2 0 0 1 0 2.8z"/><circle cx="7.5" cy="7.5" r="1.5"/>',
    tool: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/>',
    map: '<path d="M9 4L3 6v14l6-2 6 2 6-2V4l-6 2-6-2z"/><path d="M9 4v14M15 6v14"/>',
    phone: '<path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L8 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2z"/>',
    nav: '<path d="M3 11l19-9-9 19-2-8-8-2z"/>',
    star: '<path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01z" fill="currentColor" stroke="none"/>',
    drop: '<path d="M12 3s6 6.4 6 11a6 6 0 0 1-12 0c0-4.6 6-11 6-11z"/>',
    chev: '<path d="M9 6l6 6-6 6"/>'
  };
  function ic(name, size) {
    return '<svg width="' + (size || 20) + '" height="' + (size || 20) + '" viewBox="0 0 24 24" ' + P + ' aria-hidden="true">' + IC[name] + '</svg>';
  }

  // кольцо «ресурс масла»: сколько осталось (1 − доля срока)
  function ring(left, color, size, stroke) {
    size = size || 92; stroke = stroke || 10;
    var r = (size - stroke) / 2, c = 2 * Math.PI * r;
    var off = c * (1 - Math.max(0, Math.min(1, left)));
    return '<svg class="gi-ring" width="' + size + '" height="' + size + '" viewBox="0 0 ' + size + ' ' + size + '" aria-hidden="true">' +
      '<circle cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r + '" fill="none" stroke="currentColor" stroke-opacity=".22" stroke-width="' + stroke + '"/>' +
      '<circle cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r + '" fill="none" stroke="' + color + '" stroke-width="' + stroke + '" stroke-linecap="round" ' +
      'stroke-dasharray="' + c.toFixed(1) + '" stroke-dashoffset="' + off.toFixed(1) + '" transform="rotate(-90 ' + size / 2 + ' ' + size / 2 + ')"/></svg>';
  }
  function status(c) {
    var f = forecast(c);
    var r = c.oil_ratio;
    var left = r != null ? 1 - Math.min(1, r) : null;
    var col = f.cls === 'bad' ? '#FF453A' : (f.cls === 'warn' ? '#FF9F0A' : '#30D158');
    return { f: f, left: left, col: col };
  }

  // дата ещё впереди, а менять пора: машина уже накатала свои километры
  function dueByKm(c) { return c.km_left != null && c.km_left <= 0 && c.est_km && !(c.days_left != null && c.days_left <= 0); }
  function whenText(c) {
    if (dueByKm(c)) return T('gi_by_km').replace('{n}', num(c.est_km)).replace('{m}', num(c.next_mileage));
    return [c.next_date ? dt(c.next_date) : '', c.next_mileage ? num(c.next_mileage) + ' ' + T('km') : ''].filter(Boolean).join(' · ');
  }

  function carCard(c, i) {
    var s = status(c);
    var pct = s.left != null ? Math.round(s.left * 100) : null;
    var main = s.f.cls === 'bad' ? T('change_now') : (c.km_left != null ? num(c.km_left) + ' ' + T('km') : (c.days_left != null ? c.days_left + ' ' + T('days') : '—'));
    return '<div class="slot"><div class="gi-car gi-c' + (i % 4) + '" onclick="openPassport(' + i + ')">' +
      '<div class="gi-car-l"><div class="gi-car-m">' + esc([c.brand, c.model].filter(Boolean).join(' ') || T('car')) + '</div>' +
      '<div class="gi-car-p">' + esc(c.plate) + '</div>' +
      '<div class="gi-car-k">' + T('until_oil') + '</div><div class="gi-car-v">' + main + '</div>' +
      '<div class="gi-car-s">' + whenText(c) + '</div></div>' +
      '<div class="gi-car-r">' + ring(s.left != null ? s.left : 0, s.col, 104, 11) +
      '<div class="gi-ring-t"><b>' + (pct != null ? pct + '%' : '—') + '</b><span>' + T('gi_oil_left') + '</span></div></div>' +
      '<div class="gi-wm">Oil<span>Book</span></div></div></div>';
  }

  function tile(opts) {
    return '<button class="gi-w ' + (opts.cls || '') + '"' + (opts.id ? ' id="' + opts.id + '"' : '') + ' onclick="' + opts.on + '">' +
      '<span class="gi-w-h"><span class="gi-ic" style="background:' + opts.bg + ';color:' + (opts.fg || '#fff') + '">' + ic(opts.icon, 17) + '</span>' +
      (opts.badge || '') + '</span>' +
      '<span class="gi-w-t">' + opts.title + '</span>' +
      '<span class="gi-w-v">' + opts.value + '</span>' +
      (opts.sub ? '<span class="gi-w-s">' + opts.sub + '</span>' : '') + '</button>';
  }

  function view() {
    var d = S.data;
    var head = '<div class="gi-top"><h1 class="gi-h1">' + T('garage_title') + '</h1>' +
      (d.owner ? '<button class="gi-chip" onclick="location.href=\'/tg\'">' + ic('tool', 15) + T('owner_panel') + '</button>' : '') + '</div>';
    if (!d.cars.length) {
      return head + '<div class="gi-empty"><div class="gi-empty-i">' + ic('car', 40) + '</div><h2>' + T('garage_empty_title') + '</h2><p class="hint">' + T('garage_empty') + '</p></div>' +
        '<div class="gi-grid">' + docsTile(d) + (d.points_on ? pointsTile(null) : '') + '</div>';
    }
    var many = d.cars.length > 1;
    var c = car();
    var s = status(c);
    var booked = S.booked[c.plate] || c.booked;
    var last = (c.history || [])[0];
    var h = head;
    if (window.PTS && d.points_on) h += PTS.banner();
    h += '<div class="wallet ' + (many ? 'many' : '') + '" id="wallet">' + d.cars.map(carCard).join('') + '</div>';
    if (many) h += '<div class="dots">' + d.cars.map(function (_, i) { return '<i class="' + (i === S.idx ? 'on' : '') + '"></i>'; }).join('') + '</div>';
    h += '<div class="gi-grid">';
    // 1. замена масла
    var due = s.f.cls === 'bad';
    h += tile({ icon: 'drop', bg: s.col, title: T('gi_next_change'),
      value: due ? T('change_now') : (c.days_left != null ? T('gi_in_days').replace('{n}', c.days_left) : (c.km_left != null ? num(c.km_left) + ' ' + T('km') : '—')),
      sub: dueByKm(c) ? T('gi_by_km_s') : (whenText(c) || T('no_forecast')),
      on: "go('history')", cls: due ? 'gi-alert' : '' });
    // 1б. масло АКПП — если по машине есть его срок
    if (c.atf) {
      var a = c.atf;
      var aDue = (a.ratio != null && a.ratio >= 1) || (a.days_left != null && a.days_left <= 0) || (a.km_left != null && a.km_left <= 0);
      var aCol = aDue ? '#FF453A' : ((a.ratio || 0) >= 0.8 ? '#FF9F0A' : '#64D2FF');
      h += tile({ icon: 'drop', bg: aCol, title: T('atf_title'),
        value: aDue ? T('change_now') : (a.km_left != null ? '≈ ' + num(a.km_left) + ' ' + T('km') : (a.days_left != null ? T('gi_in_days').replace('{n}', a.days_left) : '—')),
        sub: [a.next_date ? dt(a.next_date) : '', a.next_mileage ? num(a.next_mileage) + ' ' + T('km') : ''].filter(Boolean).join(' · '),
        on: "go('history')", cls: aDue ? 'gi-alert' : '' });
    }
    // 2. записаться
    h += tile({ icon: booked ? 'check' : 'cal', bg: booked ? '#30D158' : '#0A84FF', title: T('gi_book_t'),
      value: booked ? T('booked') : T('gi_book_v'), sub: booked ? '' : esc((c.shop || {}).name || ''),
      on: booked ? '' : 'GIOS.book()', cls: 'gi-accent' + (booked ? ' gi-done' : ''), id: 'bookBtn' });
    // 3. ваша точка
    h += pointsTile(c);
    // 4. паспорт
    h += tile({ icon: 'book', bg: '#5E5CE6', title: T('gi_passport_t'), value: T('gi_visits').replace('{n}', (c.history || []).length),
      sub: c.passport ? T('gi_open') : '', on: c.passport ? 'openPassport(' + S.idx + ')' : "go('history')" });
    // 5. история
    var total = (c.history || []).reduce(function (a, x) { return a + (Number(x.cost) || 0); }, 0);
    h += tile({ icon: 'hist', bg: '#FF9F0A', title: T('tab_history'), value: total ? num(total) + ' ' + T('sum') : T('gi_visits').replace('{n}', (c.history || []).length),
      sub: total ? T('spent_total') : '', on: "go('history')" });
    // 6. документы
    h += docsTile(d);
    h += '</div>';
    // последняя замена
    if (last) {
      h += '<div class="gi-sec">' + T('last_visit') + '</div><div class="gi-card gi-last" onclick="go(\'history\')">' +
        '<div class="gi-last-h"><span class="gi-ic" style="background:#30D158;color:#fff">' + ic('check', 16) + '</span><div class="b"><b>' + dt(last.date) + '</b>' +
        '<span>' + esc(last.shop || '') + (last.mileage ? ' · ' + num(last.mileage) + ' ' + T('km') : '') + '</span></div>' + ic('chev', 18) + '</div>' +
        '<div class="gi-last-i">' + itemsText(last) + '</div></div>';
    }
    // действия
    var rows = [];
    if (c.passport) rows.push(row('share', '#0A84FF', T('share_passport'), 'sharePassport()'));
    if (c.sale_ok) rows.push(row('tag', '#FF375F', T('sell_btn'), 'openSell()'));
    var shop = c.shop || {};
    var phone = (shop.phone || '').replace(/[^0-9+]/g, '');
    if (phone) rows.push('<a class="gi-row" href="tel:' + esc(phone) + '"><span class="gi-ic" style="background:#30D158;color:#fff">' + ic('phone', 16) + '</span><span class="b">' + T('call_shop') + '</span>' + ic('chev', 18) + '</a>');
    if (shop.lat && shop.lon) rows.push(row('nav', '#64D2FF', T('route'), 'openRoute(' + Number(shop.lat) + ',' + Number(shop.lon) + ')'));
    if (rows.length) h += '<div class="gi-sec">' + T('gi_actions') + '</div><div class="gi-card gi-list">' + rows.join('') + '</div>';
    return h;
  }
  function row(icon, color, text, on) {
    return '<button class="gi-row" onclick="' + on + '"><span class="gi-ic" style="background:' + color + ';color:#fff">' + ic(icon, 16) + '</span><span class="b">' + text + '</span>' + ic('chev', 18) + '</button>';
  }
  function pointsTile(c) {
    var d = S.data;
    var shop = (c && c.shop) || d.shop || {};
    var b = c && c.shop_brief;
    var badge = b && b.n ? '<span class="gi-rate">' + ic('star', 12) + String(b.rating).replace('.', ',') + '</span>' : '';
    var sub = '';
    if (b && b.queue) sub = b.queue.cars ? '<i class="gi-dot w"></i>' + T('gi_queue').replace('{n}', b.queue.cars) : '<i class="gi-dot"></i>' + T('pt_no_queue');
    else if (shop.hours) sub = esc(shop.hours);
    var on = d.points_on ? (shop.id ? 'GIOS.point(' + shop.id + ')' : "go('points')") : (shop.lat && shop.lon ? 'openRoute(' + Number(shop.lat) + ',' + Number(shop.lon) + ')' : '');
    return tile({ icon: 'pin', bg: '#FF375F', title: T('your_shop'), value: esc(shop.name || T('gi_find_point')), sub: sub, badge: badge, on: on, cls: 'gi-shop' });
  }
  function docsTile(d) {
    var docs = d.docs || [];
    var soon = docs.filter(function (x) { return x.days_left <= 30; });
    return tile({ icon: 'doc', bg: soon.length ? '#FF453A' : '#8E8E93', title: T('docs_title'),
      value: soon.length ? T('gi_docs_soon').replace('{n}', soon.length) : (docs.length ? T('gi_docs_ok') : T('gi_docs_add')),
      sub: docs.length ? T('gi_docs_n').replace('{n}', docs.length) : '', on: "go('docs')" });
  }

  // иконки нижней панели — как в iOS
  function navIcons() {
    var map = { garage: 'car', history: 'hist', points: 'map', docs: 'doc' };
    Object.keys(map).forEach(function (k) {
      var b = document.querySelector('#nav-' + k + ' b');
      if (b && !b.dataset.ios) { b.innerHTML = ic(map[k], 24); b.dataset.ios = '1'; }
    });
  }

  window.GIOS = {
    on: function () { return !!(S.data && S.data.garage_ios); },
    view: view,
    prepare: function () {
      var on = window.GIOS.on();
      document.body.classList.toggle('gi', on);
      if (on) navIcons();
    },
    book: function () {
      var c = car();
      if (S.booked[c.plate] || c.booked) return;
      window.book();
    },
    point: function (id) {
      if (!window.PTS) { go('points'); return; }
      S.tab = 'points';
      PTS.reset();
      PTS.point(id);
    }
  };
})();
