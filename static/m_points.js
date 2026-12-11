// «Мой гараж» → вкладка «Точки»: карта точек OilBook, рейтинг, отзывы, оценка визита.
// Подключается в мини-приложении (/m) перед основным скриптом и пользуется его
// общими функциями: S, T, esc, num, dt, api, haptic, toast, render, car, openLink, tg.
//
// Экраны (S.pt.screen): list — своя точка сверху + мини-карта + «Рекомендуем рядом»;
// map — вся карта; best — «Лучшие точки»; point — точка: маршрут, очередь, отзывы;
// rate — оценка визита. Назад — по стеку S.pt.stack (кнопка Telegram «Назад»).
/* global S, T, esc, num, dt, api, haptic, toast, render, car, openLink, tg, L */
(function () {
  'use strict';
  var LEAFLET_JS = 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js';
  var LEAFLET_CSS = 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css';
  var TILES = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
  var ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';
  var STAR = 'M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01z';
  var GOOD = ['fast', 'polite', 'fair', 'clean', 'explained'];
  var BAD = ['slow', 'pricey', 'rude', 'dirty', 'unclear'];
  var maps = [];
  var leafletP = null;

  function st() {
    if (!S.pt) S.pt = { screen: 'list', stack: [], data: null, loc: null, locTried: false, loading: false,
      err: '', detail: null, sel: null, best: 'near', all: false, rate: null };
    return S.pt;
  }

  // ---------- мелочи ----------
  function star(size, color) {
    return '<svg width="' + size + '" height="' + size + '" viewBox="0 0 24 24" aria-hidden="true" style="flex:none;vertical-align:-2px">' +
      '<path d="' + STAR + '" fill="' + color + '"/></svg>';
  }
  function stars(n, size) {
    var s = '';
    for (var i = 1; i <= 5; i++) s += star(size || 14, i <= Math.round(n || 0) ? '#F5A524' : '#D5DCE6');
    return '<span class="pt-stars">' + s + '</span>';
  }
  function kmText(km) {
    if (km == null) return '';
    if (km < 1) return Math.max(50, Math.round(km * 1000 / 50) * 50) + ' ' + T('pt_m');
    return String(km < 10 ? km.toFixed(1) : Math.round(km)).replace('.', ',') + ' ' + T('km');
  }
  function queuePill(q) {
    if (!q) return '';
    if (!q.cars) return '<span class="pt-q ok"><i></i>' + T('pt_no_queue') + '</span>';
    return '<span class="pt-q warn"><i></i>' + T('pt_queue').replace('{n}', q.cars).replace('{m}', q.eta || 10) + '</span>';
  }
  function topBadge() { return '<span class="pt-top">' + star(11, '#F5A524') + 'Top OilBook</span>'; }
  function ratingText(p) {
    if (!p.n) return '<span class="hint">' + T('pt_no_reviews') + '</span>';
    return '<b>' + star(14, '#F5A524') + ' ' + String(p.rating).replace('.', ',') + '</b> <span class="hint">(' + p.n + ')</span>';
  }
  function tagText(k) { return T('pt_tag_' + k); }
  function plural(n) {
    var m10 = n % 10, m100 = n % 100;
    var k = m10 === 1 && m100 !== 11 ? 'pt_rev_one' : (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? 'pt_rev_few' : 'pt_rev_many');
    return T(k).replace('{n}', n);
  }

  // ---------- геолокация: Telegram LocationManager, иначе браузер ----------
  function getLoc() {
    return new Promise(function (res) {
      var done = false;
      function ok(lat, lon) { if (!done) { done = true; res({ lat: lat, lon: lon }); } }
      function no() { if (!done) { done = true; res(null); } }
      function browser() {
        if (!navigator.geolocation) return no();
        navigator.geolocation.getCurrentPosition(function (p) { ok(p.coords.latitude, p.coords.longitude); }, no,
          { enableHighAccuracy: false, timeout: 9000, maximumAge: 300000 });
      }
      setTimeout(no, 12000);
      var LM = tg && tg.LocationManager;
      if (LM && LM.init) {
        try {
          LM.init(function () {
            if (LM.isLocationAvailable) {
              LM.getLocation(function (d) { if (d && d.latitude != null) ok(d.latitude, d.longitude); else browser(); });
            } else browser();
          });
          return;
        } catch (e) { /* старый Telegram — браузер */ }
      }
      browser();
    });
  }

  function loadLeaflet() {
    if (window.L) return Promise.resolve();
    if (leafletP) return leafletP;
    leafletP = new Promise(function (res, rej) {
      var css = document.createElement('link');
      css.rel = 'stylesheet'; css.href = LEAFLET_CSS;
      document.head.appendChild(css);
      var s = document.createElement('script');
      s.src = LEAFLET_JS; s.onload = function () { res(); }; s.onerror = function () { leafletP = null; rej(new Error('leaflet')); };
      document.head.appendChild(s);
    });
    return leafletP;
  }

  // ---------- данные ----------
  async function loadPoints(askLoc) {
    var P = st();
    P.loading = true; P.err = '';
    render();
    if (askLoc || !P.locTried) { P.locTried = true; P.loc = (await getLoc()) || P.loc; }
    try {
      var q = P.loc ? '?lat=' + P.loc.lat.toFixed(5) + '&lon=' + P.loc.lon.toFixed(5) : '';
      var d = await api('/api/m/points' + q);
      if (!d.ok) throw new Error('x');
      P.data = d;
    } catch (e) { P.err = e.message === 'auth' ? T('open_from_bot') : T('load_error'); }
    P.loading = false;
    if (S.tab === 'points') render();
  }

  function minePoint() {
    var P = st();
    if (!P.data) return null;
    var c = car && S.data && S.data.cars && S.data.cars.length ? car() : null;
    var wantId = c && c.shop ? c.shop.id : null;
    var mine = P.data.points.filter(function (p) { return p.mine; });
    return mine.find(function (p) { return p.id === wantId; }) || mine[0] || null;
  }

  // ---------- навигация ----------
  function open(screen, extra) {
    var P = st();
    haptic();
    P.stack.push({ screen: P.screen, detail: P.detail, sel: P.sel, rate: P.rate });
    P.screen = screen;
    if (extra) Object.keys(extra).forEach(function (k) { P[k] = extra[k]; });
    render(); window.scrollTo(0, 0);
  }
  function back() {
    var P = st();
    var prev = P.stack.pop();
    if (!prev) { P.screen = 'list'; render(); return; }
    P.screen = prev.screen; P.detail = prev.detail; P.sel = prev.sel; P.rate = prev.rate;
    render(); window.scrollTo(0, 0);
  }
  function canBack() { return S.tab === 'points' && st().stack.length > 0; }
  function reset() { var P = st(); P.stack = []; P.screen = 'list'; }

  async function openPoint(id) {
    var P = st();
    open('point', { detail: { id: id, loading: true } });
    try {
      var d = await api('/api/m/point/' + id);
      if (!d.ok) throw new Error('x');
      if (P.screen === 'point' && P.detail && P.detail.id === id) { P.detail = d.point; render(); }
    } catch (e) {
      if (P.screen === 'point') { P.detail = { id: id, err: T('load_error') }; render(); }
    }
  }

  async function openRate(ocId) {
    S.tab = 'points';
    var P = st();
    if (P.screen !== 'rate') open('rate', { rate: { oc: ocId, loading: true } });
    try {
      var d = await api('/api/m/review/' + ocId);
      if (!d.ok) throw new Error('x');
      var r = d.review;
      P.rate = { oc: ocId, visit: d.visit, rating: r ? r.rating : 0, tags: r ? r.tags.slice() : [],
        comment: r ? r.comment : '', had: !!r, busy: false, done: false };
    } catch (e) { P.rate = { oc: ocId, err: T('load_error') }; }
    if (P.screen === 'rate') render();
  }

  // ---------- карты ----------
  function clearMaps() {
    maps.forEach(function (m) { try { m.stop(); m.off(); m.remove(); } catch (e) {} });
    maps = [];
  }
  function pinIcon(p, sel) {
    var cls = sel ? 'sel' : (p.mine ? 'mine' : (p.top ? 'top' : ''));
    var lab = p.n ? String(p.rating).replace('.', ',') : '•';
    var ic = p.mine && !sel ? '🏠' : star(11, sel ? '#fff' : '#F5A524');
    return L.divIcon({ className: 'pt-pin-wrap', html: '<div class="pt-pin ' + cls + '">' + ic + '<span>' + lab + '</span></div>',
      iconSize: [56, 34], iconAnchor: [28, 34] });
  }
  function meIcon() { return L.divIcon({ className: 'pt-pin-wrap', html: '<div class="pt-me"><i></i></div>', iconSize: [36, 36], iconAnchor: [18, 18] }); }
  function makeMap(el, opts) {
    var m = L.map(el, Object.assign({ zoomControl: false, attributionControl: true, fadeAnimation: false }, opts || {}));
    L.tileLayer(TILES, { maxZoom: 19, attribution: ATTR }).addTo(m);
    m.attributionControl.setPrefix(false);
    maps.push(m);
    return m;
  }
  function drawMaps() {
    clearMaps();
    var P = st();
    var mini = document.getElementById('ptMiniMap');
    var full = document.getElementById('ptFullMap');
    var one = document.getElementById('ptPointMap');
    if (!mini && !full && !one) return;
    loadLeaflet().then(function () {
      if (S.tab !== 'points') return;
      var pts = (P.data && P.data.points) || [];
      var bounds = [];
      if (mini && document.body.contains(mini)) {
        var m = makeMap(mini, { dragging: false, scrollWheelZoom: false, doubleClickZoom: false, touchZoom: false, boxZoom: false, keyboard: false, tap: false });
        pts.forEach(function (p) { L.marker([p.lat, p.lon], { icon: pinIcon(p, false), interactive: false }).addTo(m); bounds.push([p.lat, p.lon]); });
        if (P.loc) { L.marker([P.loc.lat, P.loc.lon], { icon: meIcon(), interactive: false }).addTo(m); }
        fit(m, nearBounds(pts), 13);
      }
      if (full && document.body.contains(full)) {
        var f = makeMap(full, {});
        L.control.zoom({ position: 'bottomright' }).addTo(f);
        pts.forEach(function (p) {
          var mk = L.marker([p.lat, p.lon], { icon: pinIcon(p, P.sel === p.id) }).addTo(f);
          mk.on('click', function () { haptic(); P.sel = p.id; render(); });
        });
        if (P.loc) L.marker([P.loc.lat, P.loc.lon], { icon: meIcon(), interactive: false }).addTo(f);
        var selP = pts.find(function (p) { return p.id === P.sel; });
        if (selP && P._keepView) f.setView(P._keepView.c, P._keepView.z);
        else fit(f, nearBounds(pts), 13);
        f.on('moveend', function () { P._keepView = { c: f.getCenter(), z: f.getZoom() }; });
      }
      if (one && document.body.contains(one) && P.detail && P.detail.lat != null) {
        var d = P.detail;
        var o = makeMap(one, { dragging: true, scrollWheelZoom: false });
        L.marker([d.lat, d.lon], { icon: pinIcon(d, true), interactive: false }).addTo(o);
        if (P.loc) {
          L.marker([P.loc.lat, P.loc.lon], { icon: meIcon(), interactive: false }).addTo(o);
          L.polyline([[P.loc.lat, P.loc.lon], [d.lat, d.lon]], { color: '#1F66F2', weight: 4, dashArray: '2 9', lineCap: 'round' }).addTo(o);
          if (km(P.loc, d) < 40) fit(o, [[P.loc.lat, P.loc.lon], [d.lat, d.lon]], 15);
          else o.setView([d.lat, d.lon], 15);
        } else o.setView([d.lat, d.lon], 15);
      }
    }).catch(function () {
      [mini, full, one].forEach(function (el) { if (el) el.innerHTML = '<div class="pt-mapfail">' + T('pt_map_fail') + '</div>'; });
    });
  }
  function km(a, b) {
    var r = 6371, p1 = a.lat * Math.PI / 180, p2 = b.lat * Math.PI / 180;
    var dp = p2 - p1, dl = (b.lon - a.lon) * Math.PI / 180;
    var x = Math.sin(dp / 2) * Math.sin(dp / 2) + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) * Math.sin(dl / 2);
    return 2 * r * Math.asin(Math.sqrt(Math.min(1, x)));
  }
  // рамка карты: я + ближайшие точки (а не весь Узбекистан)
  function nearBounds(pts) {
    var P = st();
    var list = pts.slice();
    if (P.loc) list.sort(function (a, b) { return (a.km || 0) - (b.km || 0); });
    list = list.slice(0, 6);
    var b = list.map(function (p) { return [p.lat, p.lon]; });
    if (P.loc) b.push([P.loc.lat, P.loc.lon]);
    return b;
  }
  function fit(m, b, maxZoom) {
    if (!b.length) { m.setView([41.3, 69.25], 6); return; }
    if (b.length === 1) { m.setView(b[0], maxZoom || 14); return; }
    m.fitBounds(b, { padding: [36, 36], maxZoom: maxZoom || 15 });
  }

  // ---------- маршрут ----------
  function route(lat, lon, how) {
    haptic();
    var P = st();
    if (how === 'google') openLink('https://www.google.com/maps/dir/?api=1&destination=' + lat + ',' + lon);
    else openLink('https://yandex.uz/maps/?rtext=' + (P.loc ? P.loc.lat.toFixed(6) + ',' + P.loc.lon.toFixed(6) : '') + '~' + lat + ',' + lon + '&rtt=auto');
  }
  function telLink(phone) {
    var p = String(phone || '').replace(/[^0-9+]/g, '');
    return p ? 'tel:' + esc(p) : '';
  }

  // ---------- экраны ----------
  function viewList() {
    var P = st(), d = P.data;
    var mine = minePoint();
    var others = d.points.filter(function (p) { return !mine || p.id !== mine.id; })
      .sort(function (a, b) { return b.score - a.score; });
    var shown = P.all ? others : others.slice(0, 5);
    var h = '<h1>' + T('pt_title') + '</h1>';
    if (!P.loc) h += '<div class="g p pt-locask"><div class="line"><div class="ic">📍</div><div class="b"><div class="t">' + T('pt_loc_title') + '</div>' +
      '<div class="hint">' + T('pt_loc_hint') + '</div></div></div><button class="btn ghost mt" onclick="PTS.locate()">' + T('pt_loc_btn') + '</button></div>';
    if (mine) {
      var tel = telLink(mine.phone);
      h += '<div class="pt-mine" onclick="PTS.point(' + mine.id + ')">' +
        '<div class="pt-mine-h"><span>' + T('pt_your_point') + '</span><span>' + kmText(mine.km) + '</span></div>' +
        '<div class="pt-mine-n">' + esc(mine.name) + '</div>' +
        '<div class="pt-mine-r">' + (mine.n ? stars(mine.rating, 15) + ' <b>' + String(mine.rating).replace('.', ',') + '</b><span> · ' + plural(mine.n) + '</span>' : '<span>' + T('pt_no_reviews') + '</span>') + (mine.top ? ' ' + topBadge() : '') + '</div>' +
        (mine.queue ? '<div class="pt-mine-q"><i class="' + (mine.queue.cars ? 'w' : '') + '"></i>' + (mine.queue.cars ? T('pt_queue_long').replace('{n}', mine.queue.cars).replace('{m}', mine.queue.eta || 10) : T('pt_no_queue_long')) + '</div>' : '') +
        '<div class="pt-mine-b"><button class="pt-wbtn" onclick="event.stopPropagation();PTS.route(' + mine.lat + ',' + mine.lon + ')">🧭 ' + T('route') + '</button>' +
        (tel ? '<a class="pt-wbtn2" href="' + tel + '" onclick="event.stopPropagation()">📞 ' + T('call_shop') + '</a>' : '') + '</div></div>';
    }
    h += '<div class="pt-mini"><div id="ptMiniMap" class="pt-mapbox"></div><button class="pt-mapopen" onclick="PTS.open(\'map\')">🗺 ' + T('pt_open_map') + '</button></div>';
    h += '<button class="g p pt-bestlink" onclick="PTS.open(\'best\')"><span class="pt-bl-i">🏆</span><span class="b"><b>' + T('pt_best_title') + '</b><span class="hint">' + T('pt_best_hint') + '</span></span><b class="pt-chev">›</b></button>';
    if (others.length) {
      h += '<div class="pt-sec"><h2>' + T('pt_recommend') + '</h2>' + (others.length > 5 ? '<button class="pt-link" onclick="PTS.toggleAll()">' + (P.all ? T('pt_less') : T('pt_all').replace('{n}', others.length)) + '</button>' : '') + '</div>';
      h += shown.map(rowHtml).join('');
    } else if (!mine) {
      h += '<div class="g p empty"><div class="big">🗺</div><p class="hint">' + T('pt_empty') + '</p></div>';
    }
    return h;
  }
  function rowHtml(p) {
    return '<button class="g pt-row" onclick="PTS.point(' + p.id + ')">' +
      '<span class="pt-score">' + (p.n ? '<b>' + String(p.rating).replace('.', ',') + '</b>' + stars(p.rating, 7) : '<b>—</b>') + '</span>' +
      '<span class="b"><span class="pt-rn">' + esc(p.name) + '</span>' +
      '<span class="hint">' + [kmText(p.km), p.n ? plural(p.n) : T('pt_no_reviews')].filter(Boolean).join(' · ') + '</span>' +
      '<span class="pt-rowtags">' + queuePill(p.queue) + (p.top ? topBadge() : '') + '</span></span><b class="pt-chev">›</b></button>';
  }

  function viewMap() {
    var P = st(), d = P.data;
    var sel = d.points.find(function (p) { return p.id === P.sel; });
    var h = '<div class="pt-fullwrap"><div id="ptFullMap" class="pt-mapbox pt-full"></div></div>';
    if (sel) {
      h += '<div class="g p pt-selcard"><div class="pt-selh"><div class="b"><div class="t">' + esc(sel.name) + '</div>' +
        '<div class="hint">' + [kmText(sel.km), sel.hours].filter(Boolean).map(esc).join(' · ') + '</div></div>' + (sel.top ? topBadge() : '') + '</div>' +
        '<div class="pt-selr">' + ratingText(sel) + ' ' + queuePill(sel.queue) + '</div>' +
        '<div class="two mt"><button class="btn" onclick="PTS.route(' + sel.lat + ',' + sel.lon + ')">🧭 ' + T('route') + '</button>' +
        '<button class="btn ghost" onclick="PTS.point(' + sel.id + ')">' + T('pt_details') + '</button></div></div>';
    } else {
      h += '<p class="hint" style="text-align:center;margin:10px 0 0;">' + T('pt_tap_pin') + '</p>';
    }
    return h;
  }

  function viewBest() {
    var P = st(), d = P.data;
    var near = P.best === 'near';
    var list = d.points.filter(function (p) { return !near || (p.km != null && p.km <= 20) || p.km == null; })
      .sort(function (a, b) { return (b.n ? 1 : 0) - (a.n ? 1 : 0) || b.bayes - a.bayes; });
    var h = '<h1>' + T('pt_best_title') + '</h1>' +
      '<div class="pt-seg"><button class="' + (near ? 'on' : '') + '" onclick="PTS.best(\'near\')">' + T('pt_best_near') + '</button>' +
      '<button class="' + (!near ? 'on' : '') + '" onclick="PTS.best(\'all\')">' + T('pt_best_all') + '</button></div>';
    if (!P.loc && near) h += '<p class="hint" style="margin:0 2px 10px;">' + T('pt_best_noloc') + '</p>';
    var first = list[0];
    if (first && first.n) {
      h += '<div class="pt-hero" onclick="PTS.point(' + first.id + ')"><div class="pt-hero-k">' + star(14, '#F5A524') + ' ' + T('pt_no1') + '</div>' +
        '<div class="pt-hero-m"><div class="b"><div class="pt-hero-n">' + esc(first.name) + '</div><div class="pt-hero-s">' + [kmText(first.km), first.queue ? (first.queue.cars ? T('pt_queue').replace('{n}', first.queue.cars).replace('{m}', first.queue.eta || 10) : T('pt_no_queue')) : ''].filter(Boolean).join(' · ') + '</div></div>' +
        '<div class="pt-hero-r"><b>' + String(first.rating).replace('.', ',') + '</b><span>' + plural(first.n) + '</span></div></div>' +
        '<button class="pt-wbtn" onclick="event.stopPropagation();PTS.route(' + first.lat + ',' + first.lon + ')">🧭 ' + T('route') + '</button></div>';
      list = list.slice(1);
    }
    if (list.length) {
      h += '<div class="g pt-rank">' + list.map(function (p, i) {
        var pct = p.n ? Math.max(4, Math.min(100, Math.round((p.rating - 3) / 2 * 100))) : 0;
        return '<button class="pt-rk" onclick="PTS.point(' + p.id + ')"><span class="pt-rk-i">' + (i + (first && first.n ? 2 : 1)) + '</span>' +
          '<span class="b"><span class="pt-rn">' + esc(p.name) + (p.mine ? ' <em class="pt-mytag">' + T('pt_yours') + '</em>' : '') + (p.top ? ' ' + topBadge() : '') + '</span>' +
          '<span class="pt-bar"><i style="width:' + pct + '%"></i></span><span class="hint">' + [p.n ? plural(p.n) : T('pt_no_reviews'), kmText(p.km)].filter(Boolean).join(' · ') + '</span></span>' +
          '<span class="pt-rk-r">' + (p.n ? star(14, '#F5A524') + String(p.rating).replace('.', ',') : '—') + '</span></button>';
      }).join('') + '</div>';
    }
    if (!first) h += '<div class="g p empty"><p class="hint">' + T('pt_empty') + '</p></div>';
    var tr = d.top_rule || {};
    h += '<p class="hint pt-honest">🛡 ' + T('pt_honest') + ' ' + T('pt_top_rule').replace('{avg}', String(tr.avg || 4.7).replace('.', ',')).replace('{n}', tr.n || 30).replace('{d}', tr.days || 90) + '</p>';
    return h;
  }

  function viewPoint() {
    var P = st(), d = P.detail || {};
    if (d.loading) return '<div class="empty hint">' + T('loading') + '</div>';
    if (d.err) return '<div class="g p empty"><p class="hint">' + esc(d.err) + '</p></div>';
    var tel = telLink(d.phone);
    var listP = (P.data && P.data.points || []).find(function (p) { return p.id === d.id; }) || {};
    var dist = listP.km != null ? kmText(listP.km) : '';
    var h = '<div class="pt-pmap"><div id="ptPointMap" class="pt-mapbox"></div>' + (dist ? '<span class="pt-dist">' + dist + '</span>' : '') + '</div>';
    h += '<div class="g p pt-pcard">' +
      '<div class="pt-selh"><div class="b"><div class="pt-pn">' + esc(d.name) + '</div><div class="hint">' + [d.address, d.hours].filter(Boolean).map(esc).join(' · ') + '</div></div>' + (d.top ? topBadge() : '') + '</div>' +
      '<div class="pt-selr">' + (d.n ? stars(d.rating, 15) + ' <b>' + String(d.rating).replace('.', ',') + '</b> <span class="hint">· ' + plural(d.n) + '</span>' : '<span class="hint">' + T('pt_no_reviews') + '</span>') + '</div>' +
      (d.queue ? '<div class="pt-live ' + (d.queue.cars ? 'w' : '') + '"><span class="pt-dot"></span><span>' + (d.queue.cars ? '<b>' + T('pt_now_cars').replace('{n}', d.queue.cars) + '</b> · ' + T('pt_wait').replace('{m}', d.queue.eta || 10) : '<b>' + T('pt_no_queue_long') + '</b>') + '</span></div>' : '') +
      '<div class="pt-routes"><button class="btn" onclick="PTS.route(' + d.lat + ',' + d.lon + ')">🧭 ' + T('pt_yandex') + '</button>' +
      '<button class="btn ghost" onclick="PTS.route(' + d.lat + ',' + d.lon + ',\'google\')">Google Maps</button>' +
      (tel ? '<a class="btn ghost pt-call" href="' + tel + '" aria-label="' + T('call_shop') + '">📞</a>' : '') + '</div></div>';
    if (d.n) {
      var max = 1;
      [1, 2, 3, 4, 5].forEach(function (k) { max = Math.max(max, d.dist[k] || 0); });
      h += '<div class="g p pt-sum mt"><div class="pt-sum-l"><b>' + String(d.rating).replace('.', ',') + '</b>' + stars(d.rating, 13) + '<span class="hint">' + plural(d.n) + '</span></div><div class="pt-sum-r">' +
        [5, 4, 3, 2, 1].map(function (k) { return '<div class="pt-dl"><span>' + k + '</span><i><b style="width:' + Math.round((d.dist[k] || 0) / d.n * 100) + '%"></b></i></div>'; }).join('') + '</div></div>';
      if (d.tags && d.tags.length) {
        h += '<h2>' + T('pt_drivers_note') + '</h2><div class="pt-tags">' + d.tags.map(function (t) { return '<span>' + esc(tagText(t[0])) + ' <b>' + t[1] + '</b></span>'; }).join('') + '</div>';
      }
      h += '<div class="pt-sec"><h2>' + T('pt_reviews') + '</h2></div><div class="pt-verified">🛡 ' + T('pt_only_real') + '</div>';
      h += d.reviews.map(reviewHtml).join('');
    } else {
      h += '<div class="g p mt empty"><div class="big">⭐</div><p class="hint">' + T('pt_first_review') + '</p></div>';
    }
    return h;
  }
  function reviewHtml(r) {
    var who = r.author || T('pt_driver');
    return '<div class="g p pt-rev"><div class="line"><div class="pt-ava">' + esc(who.charAt(0).toUpperCase()) + '</div><div class="b"><div class="t">' + esc(who) + '</div>' +
      '<div class="hint">' + [r.car, dt(r.date)].filter(Boolean).map(esc).join(' · ') + '</div></div>' + stars(r.rating, 12) + '</div>' +
      (r.tags.length ? '<div class="pt-rtags">' + r.tags.map(function (t) { return '<span>' + esc(tagText(t)) + '</span>'; }).join('') + '</div>' : '') +
      (r.comment ? '<div class="pt-rtext">' + esc(r.comment) + '</div>' : '') +
      '<div class="pt-ok">✓ ' + T('pt_verified') + '</div>' +
      (r.reply ? '<div class="pt-reply"><b>' + T('pt_owner_reply') + '</b>' + esc(r.reply) + '</div>' : '') + '</div>';
  }

  function viewRate() {
    var P = st(), r = P.rate || {};
    if (r.loading) return '<div class="empty hint">' + T('loading') + '</div>';
    if (r.err) return '<div class="g p empty"><p class="hint">' + esc(r.err) + '</p></div>';
    var v = r.visit || {};
    var h = '<div class="g p line pt-visit"><div class="ic pt-okic">✓</div><div class="b"><div class="t">' + T('pt_visit_done') + '</div>' +
      '<div class="hint">' + esc(v.shop || '') + ' · ' + dt(v.date) + '</div></div><span class="pt-plate">' + esc(v.plate || '') + '</span></div>';
    if (r.done) {
      return h + '<div class="g p empty mt"><div class="big">🙏</div><h2>' + T('pt_thanks') + '</h2><p class="hint">' + T(r.rating <= 3 ? 'pt_thanks_low' : 'pt_thanks_hint') + '</p>' +
        '<button class="btn ghost" onclick="PTS.backToList()">' + T('pt_to_points') + '</button></div>';
    }
    if (!v.open) return h + '<div class="g p empty mt"><p class="hint">' + T('pt_rate_closed') + '</p></div>';
    var low = r.rating && r.rating <= 3;
    var words = ['', T('pt_w1'), T('pt_w2'), T('pt_w3'), T('pt_w4'), T('pt_w5')];
    h += '<h1 class="pt-rate-h">' + T('pt_how') + '</h1><p class="hint" style="text-align:center;margin:-8px 0 12px;">' + T('pt_how_hint') + '</p>';
    h += '<div class="pt-bigstars">' + [1, 2, 3, 4, 5].map(function (n) {
      return '<button aria-label="' + n + '/5" onclick="PTS.setRating(' + n + ')">' + star(46, n <= r.rating ? '#F5A524' : '#D5DCE6') + '</button>';
    }).join('') + '</div><div class="pt-word ' + (low ? 'low' : '') + '">' + (words[r.rating] || '&nbsp;') + '</div>';
    if (r.rating) {
      var list = low ? BAD : GOOD;
      h += '<h2>' + T(low ? 'pt_what_bad' : 'pt_what_good') + '</h2><div class="chips">' + list.map(function (t) {
        return '<button class="chip ' + (r.tags.indexOf(t) >= 0 ? 'on' : '') + '" onclick="PTS.toggleTag(\'' + t + '\')">' + esc(tagText(t)) + '</button>';
      }).join('') + '</div>' +
        '<label class="f">' + T('pt_comment') + '</label><textarea id="ptComment" class="pt-ta" rows="3" maxlength="500" placeholder="' + esc(T('pt_comment_ph')) + '">' + esc(r.comment || '') + '</textarea>' +
        (low ? '<div class="pt-lownote">📞 ' + T('pt_low_note') + '</div>' : '') +
        '<div class="mt"><button class="btn" id="ptSend" onclick="PTS.send()" ' + (r.busy ? 'disabled' : '') + '>' + T(r.had ? 'pt_update' : 'pt_send') + '</button></div>' +
        '<p class="hint" style="text-align:center;margin-top:10px;">' + T('pt_public_note') + '</p>';
    }
    return h;
  }

  function view() {
    var P = st();
    if (P.screen === 'rate') return viewRate();
    if (P.loading && !P.data) return '<h1>' + T('pt_title') + '</h1><div class="empty hint">' + T('pt_finding') + '</div>';
    if (P.err && !P.data) return '<h1>' + T('pt_title') + '</h1><div class="g p empty"><p class="hint">' + esc(P.err) + '</p><button class="btn" onclick="PTS.reload()">' + T('retry') + '</button></div>';
    if (!P.data) { setTimeout(function () { loadPoints(false); }, 0); return '<h1>' + T('pt_title') + '</h1><div class="empty hint">' + T('pt_finding') + '</div>'; }
    if (P.screen === 'map') return viewMap();
    if (P.screen === 'best') return viewBest();
    if (P.screen === 'point') return viewPoint();
    return viewList();
  }

  // баннер в «Гараже»: «Оцените визит»
  function pendingBanner() {
    var p = S.data && S.data.pending_reviews && S.data.pending_reviews[0];
    if (!p) return '';
    return '<button class="g p pt-ask" onclick="PTS.rate(' + p.oc_id + ')"><span class="pt-ask-s">' + star(22, '#F5A524') + '</span>' +
      '<span class="b"><b>' + T('pt_ask_title') + '</b><span class="hint">' + esc(T('pt_ask_hint').replace('{shop}', p.shop)) + '</span></span><b class="pt-chev">›</b></button>';
  }

  async function send() {
    var P = st(), r = P.rate;
    var ta = document.getElementById('ptComment');
    if (ta) r.comment = ta.value;
    if (!r.rating) return;
    r.busy = true; render();
    try {
      var d = await api('/api/m/review', { method: 'POST', body: JSON.stringify({ oc_id: r.oc, rating: r.rating, tags: r.tags, comment: r.comment || '' }) });
      if (!d.ok) throw new Error(d.error || 'x');
      haptic('success');
      r.done = true; r.busy = false;
      if (S.data && S.data.pending_reviews) S.data.pending_reviews = S.data.pending_reviews.filter(function (x) { return x.oc_id !== r.oc; });
      st().data = null; // рейтинг изменился — список перечитаем
    } catch (e) {
      r.busy = false;
      toast(e.message === 'too_late' ? T('pt_rate_closed') : (e.message === 'auth' ? T('open_from_bot') : T('err_save')));
    }
    render();
  }

  window.PTS = {
    view: view,
    after: function () { drawMaps(); },
    leave: clearMaps,
    canBack: canBack,
    back: back,
    reset: reset,
    banner: pendingBanner,
    open: function (s) { open(s); },
    point: openPoint,
    rate: openRate,
    route: route,
    locate: function () { loadPoints(true); },
    reload: function () { loadPoints(false); },
    toggleAll: function () { var P = st(); P.all = !P.all; haptic(); render(); },
    best: function (k) { var P = st(); P.best = k; haptic(); render(); },
    setRating: function (n) {
      var r = st().rate; var ta = document.getElementById('ptComment'); if (ta) r.comment = ta.value;
      if ((n <= 3) !== (r.rating <= 3) || !r.rating) r.tags = [];
      r.rating = n; haptic(); render();
    },
    toggleTag: function (t) {
      var r = st().rate; var ta = document.getElementById('ptComment'); if (ta) r.comment = ta.value;
      var i = r.tags.indexOf(t); if (i >= 0) r.tags.splice(i, 1); else r.tags.push(t);
      haptic(); render();
    },
    send: send,
    backToList: function () { reset(); render(); window.scrollTo(0, 0); }
  };
})();
