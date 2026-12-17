"""
OilBook — новый дизайн в стиле iOS 27 «Стекло» (бета, переключатель design_a3d).

Только светлый режим (html.ap:not(.gl)); тёмный режим не меняется.
- Карточки — «стекло» без живого размытия (скорость на слабых Android),
  размытие (backdrop-filter) — только у шапки, нижней панели, меню «Ещё» и бокового меню.
- Палитра спокойная: один синий акцент #0A6CFF, графитовые значки,
  приглушённые статусы (зелёный — рост, оранжевый — мало, красный — просрочено).
- Тёплый золотой — только у 3D-объектов: капля масла, бутылка на складе, монеты в долгах.
- Анимации — только transform/opacity, выключаются при «уменьшить движение» и на слабых телефонах.
(Прежний стиль «Светлый 3D» заменён этим; он остаётся в истории git.)
"""

CSS = r"""
/* ================= OilBook — дизайн iOS 27 «Стекло» (бета) ================= */
html.ap:not(.gl){--q-ink:#0B0F1C;--q-2:#5B6478;--q-3:#3A4256;--q-acc:#0A6CFF;--q-acc2:#0A5CE6;--q-ok:#2F8558;--q-warn:#A9741F;--q-bad:#B5483F;
  --q-glass:linear-gradient(155deg,rgba(255,255,255,.80),rgba(255,255,255,.56));--q-edge:1px solid rgba(255,255,255,.85);
  --q-sh:inset 0 1.5px 0 rgba(255,255,255,.95),inset 0 -1px 1px rgba(255,255,255,.3),0 12px 32px rgba(24,38,88,.10);
  --q-lens:linear-gradient(155deg,rgba(255,255,255,.98),rgba(255,255,255,.62));--q-tile:rgba(30,40,70,.06);
  --q-spring:cubic-bezier(.34,1.4,.64,1);--btn:#0A6CFF;background:#E9EEF8;}
html.ap:not(.gl) :is(.nav-badge,.af-queue b){background:#E5484D!important;color:#fff!important;}
html.ap:not(.gl) :is(.q-btn.go,.q-btn.red,.q-btn.ok,.ds-go){background:linear-gradient(160deg,#3D8BFF,#0A5CE6)!important;color:#fff!important;border:0!important;box-shadow:inset 0 1px 0 rgba(255,255,255,.5),0 8px 18px rgba(10,92,230,.28);}
html.ap:not(.gl) .q-btn:not(.go):not(.red):not(.ok){background:var(--q-glass);border:var(--q-edge);box-shadow:var(--q-sh);}
html.gl-lite.ap .bottom-bar, html.gl-lite.ap .more-sheet{background:rgba(247,249,253,.97)!important;}
html.gl-lite.ap:not(.gl) .topbar{background:rgba(238,242,250,.97)!important;}
html.ap:not(.gl) body{color:var(--q-ink);font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",var(--ap-font);}
/* фон: мягкие спокойные пятна, неподвижные (без размытия — быстро) */
html.ap:not(.gl) body::before{background:
  radial-gradient(42vmax 36vmax at 105% -8%,rgba(160,190,240,.75),transparent 62%),
  radial-gradient(36vmax 32vmax at -12% 42%,rgba(200,204,226,.8),transparent 62%),
  radial-gradient(34vmax 30vmax at 108% 92%,rgba(190,214,228,.8),transparent 62%),
  radial-gradient(26vmax 22vmax at 40% 18%,rgba(234,224,208,.55),transparent 62%),
  linear-gradient(180deg,#EEF2FA,#E6ECF8);}

/* --- стекло карточек: без размытия (скорость), с кромкой и бликом --- */
html.ap:not(.gl) :is(.card,.af-sec,.af-rcpt,.dp,.st-card,.st-today,.bd-card,.car-card,.debt-card,.pr-card,.dc-card,.uo-tile,.known-client,
  .cross-network-card,.q-col,.q-add,.an-card,.ws-cart,.ws-sale,.whc,.sp-list,.sp-orders,.sp-det,.sp-form,.cash-card,.tm-card,.tm-tile,.sv-card,.oc-list,
  .dsum,.hm-hero,.hm-tile,.hm-row,.hm-last,.table-wrap){
  background:var(--q-glass)!important;border:var(--q-edge)!important;border-radius:26px;box-shadow:var(--q-sh)!important;}
html.ap:not(.gl) :is(.st-today,.st-card,.dp) :is(.st-card){background:rgba(255,255,255,.5)!important;box-shadow:none!important;}
html.ap:not(.gl) .a3-title, html.ap:not(.gl) .af-title .af-t{font-size:34px;font-weight:800;letter-spacing:-.035em;color:var(--q-ink);margin:6px 2px 12px;}
html.ap:not(.gl) .af-title .dot{display:none;}
html.ap:not(.gl) .card-header h3, html.ap:not(.gl) .af-h{color:var(--q-ink);font-weight:700;}

/* --- значки: графит на светлом стекле, без разноцветных плиток --- */
html.ap:not(.gl) :is(.card-header > i:first-child,.af-h > i:first-child,.bd-head b i){width:34px;height:34px;border-radius:11px;display:inline-flex;
  align-items:center;justify-content:center;font-size:15px;color:#2B3140!important;background:var(--q-tile)!important;border:1px solid rgba(255,255,255,.85);box-shadow:inset 0 1px 0 #fff;}
html.ap:not(.gl) .mi-ic{background:var(--q-tile)!important;color:#2B3140!important;border:1px solid rgba(255,255,255,.85);box-shadow:inset 0 1px 0 #fff!important;}
html.ap:not(.gl) .mi-ic i{color:#2B3140!important;}

/* --- логотип: золотая капля --- */
html.ap:not(.gl) .logo-badge{border-radius:13px;color:#fff;background:radial-gradient(circle at 30% 26%,#FFF6D6,#FFD45C 24%,#F2A516 55%,#8A4B00)!important;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.7),0 8px 18px rgba(200,120,0,.3)!important;}
html.ap:not(.gl) .wordmark .wm-oil{color:var(--q-acc);}
html.ap:not(.gl) .wordmark .wm-book{color:var(--q-ink);}

/* --- поля и кнопки --- */
html.ap:not(.gl) :is(input,select,textarea):not([type=checkbox]):not([type=radio]):not([type=range]):not([type=file]){min-height:50px;border-radius:16px;}
html.ap:not(.gl) :is(.card,.af-sec,.dc-card,.pr-card,.sp-form,.debt-card) :is(input,select,textarea):not([type=checkbox]):not([type=radio]){
  background-color:rgba(255,255,255,.7);border:1px solid rgba(20,30,60,.08);}
html.ap:not(.gl) :is(input,select,textarea):focus{background-color:#fff!important;border-color:var(--q-acc)!important;box-shadow:0 0 0 4px rgba(10,108,255,.14)!important;}
html.ap:not(.gl) :is(button.submit,.af-save,.sv-next,.wh-tbtn-primary,.dc-pay-row .badge.active){position:relative;overflow:hidden;min-height:52px;border-radius:26px;border:1px solid rgba(255,255,255,.5)!important;
  color:#fff!important;font-weight:700;background:linear-gradient(160deg,#3D8BFF,#0A5CE6)!important;box-shadow:inset 0 1.5px 0 rgba(255,255,255,.6),0 12px 26px rgba(10,92,230,.32)!important;}
html.ap:not(.gl) :is(button,.bd-b,.af-price,.subtab,.qm-chip,.cat-tile){transition:transform .3s var(--q-spring);}
html.ap:not(.gl) :is(button,.bd-b,.af-price,.subtab,.qm-chip,.cat-tile):active{transform:scale(.95);}
html.ap:not(.gl) :is(.af-price,.lang-btn,.bd-r,.wh-tbtn:not(.wh-tbtn-primary)){background:var(--q-glass)!important;border:var(--q-edge)!important;color:var(--q-ink)!important;box-shadow:var(--q-sh)!important;border-radius:20px;}

/* --- переключатели: стеклянная дорожка + «линза» --- */
html.ap:not(.gl) :is(.subtabs,.pc-tabs,.dtabs){display:flex;gap:3px;padding:3px;border-radius:22px;background:rgba(255,255,255,.5);border:var(--q-edge);box-shadow:var(--q-sh);}
html.ap:not(.gl) :is(.subtab,.pc-tabs button,.dtabs button){flex:1;min-height:38px;border-radius:19px;border:0;background:transparent;color:var(--q-3);font-weight:600;}
html.ap:not(.gl) :is(.subtab.active,.pc-tabs button.on,.dtabs button.on){background:var(--q-lens)!important;color:var(--q-ink);font-weight:700;box-shadow:inset 0 1px 0 #fff,0 4px 12px rgba(24,38,88,.14);}
html.ap:not(.gl) .bd-tabs{display:flex;flex-wrap:nowrap;overflow-x:auto;gap:6px;padding:3px;border-radius:22px;background:rgba(255,255,255,.5);border:var(--q-edge);scrollbar-width:none;}
html.ap:not(.gl) .bd-tabs button{flex:none;height:36px;padding:0 14px;border-radius:18px;border:0;background:transparent;color:var(--q-3);font-weight:600;box-shadow:none;}
html.ap:not(.gl) .bd-tabs button.on{background:var(--q-lens);color:var(--q-ink);font-weight:700;box-shadow:inset 0 1px 0 #fff,0 4px 12px rgba(24,38,88,.14);}
html.ap:not(.gl) .bd-tabs button em{font-style:normal;font-size:12px;margin-left:5px;color:var(--q-2);background:none;}
html.ap:not(.gl) .bd-tabs button.warn em{color:var(--q-bad);}

/* --- Замена: настоящий номер, стеклянная камера, модели, «Итого» --- */
html.ap:not(.gl) .plate-wrap{display:flex;align-items:center;height:68px;border:2.5px solid #12161F;border-radius:12px;background:linear-gradient(180deg,#fff,#F3F5F9);
  box-shadow:inset 0 -3px 0 rgba(0,0,0,.06),0 8px 18px rgba(24,38,88,.12);padding:0 6px 0 0;overflow:visible;}
html.ap:not(.gl) .plate-wrap:focus-within{box-shadow:0 0 0 4px rgba(10,108,255,.16),0 8px 18px rgba(24,38,88,.12);}
html.ap:not(.gl) .plate-chip{position:relative;flex:none;width:44px;height:100%;display:flex;align-items:flex-end;justify-content:center;padding:0 0 12px;background:transparent;border:0;
  border-right:2.5px solid #12161F;border-radius:0;color:var(--q-acc);font-size:11px;font-weight:800;box-sizing:border-box;}
html.ap:not(.gl) .plate-chip::before{content:"";position:absolute;top:13px;left:12px;width:20px;height:13px;border-radius:2px;background:linear-gradient(#1EB5E8 0 33%,#fff 33% 66%,#2BB24C 66%);box-shadow:0 0 0 1px rgba(0,0,0,.12);}
html.ap:not(.gl) #plate{flex:1;min-width:0;height:100%;min-height:0;border:0!important;background:transparent!important;box-shadow:none!important;font-size:27px;font-weight:800;
  letter-spacing:.06em;text-transform:uppercase;color:#12161F;padding:0 12px;font-variant-numeric:tabular-nums;}
html.ap:not(.gl) #plate::placeholder{color:#B8C0D0;}
html.ap:not(.gl) .ps-cam-btn{position:static;transform:none;flex:none;width:52px;height:52px;border-radius:18px;color:var(--q-acc);font-size:20px;background:var(--q-glass);border:var(--q-edge);box-shadow:var(--q-sh);}
html.ap:not(.gl) .qm-row{gap:8px;}
html.ap:not(.gl) .qm-chip{height:40px;padding:0 16px;border-radius:20px;border:var(--q-edge);background:var(--q-glass);font-weight:600;color:var(--q-ink);box-shadow:var(--q-sh);}
html.ap:not(.gl) .qm-chip.on{background:linear-gradient(160deg,#3D8BFF,#0A5CE6);color:#fff;box-shadow:inset 0 1px 0 rgba(255,255,255,.5),0 8px 18px rgba(10,92,230,.3);}
html.ap:not(.gl) .cat-tile{background:var(--q-glass);border:var(--q-edge);border-radius:22px;box-shadow:var(--q-sh);}
html.ap:not(.gl) .cat-tile .ci{width:44px;height:44px;border-radius:14px;display:inline-flex;align-items:center;justify-content:center;font-size:18px;color:#2B3140;background:var(--q-tile);border:1px solid rgba(255,255,255,.85);}
html.ap:not(.gl) .cat-tile .ci i{color:#2B3140;}
html.ap:not(.gl) .af-bar{border-radius:34px;}
html.ap:not(.gl) .modal{border-radius:30px;background:rgba(250,251,254,.96);}

/* --- База: поиск сверху, «Кому пора», строки машин --- */
html.ap:not(.gl) #view-table[style*="block"]{display:flex!important;flex-direction:column;}
html.ap:not(.gl) #view-table > .a3-title{order:-4;margin-bottom:0;}
html.ap:not(.gl) #baseClientCount{order:-3;margin:0 2px 12px!important;}
html.ap:not(.gl) #view-table > div:has(> #search){order:-2;margin-bottom:12px;}
html.ap:not(.gl) #search{height:50px;border-radius:25px;border:var(--q-edge)!important;background:rgba(255,255,255,.7) url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%2024%2024%22%20fill%3D%22none%22%20stroke%3D%22%235B6478%22%20stroke-width%3D%222.2%22%20stroke-linecap%3D%22round%22%3E%3Ccircle%20cx%3D%2211%22%20cy%3D%2211%22%20r%3D%227%22/%3E%3Cpath%20d%3D%22M21%2021l-4.3-4.3%22/%3E%3C/svg%3E") no-repeat 16px 50%/19px!important;padding-left:44px;font-size:16px;box-shadow:var(--q-sh)!important;}
html.ap:not(.gl) .bd-card{padding:16px;}
html.ap:not(.gl) .bd-head b{display:flex;align-items:center;gap:10px;font-size:20px;font-weight:800;letter-spacing:-.02em;color:var(--q-ink);}
html.ap:not(.gl) .bd-row{background:rgba(255,255,255,.55);border:var(--q-edge);border-radius:20px;padding:14px;margin-top:10px;}
html.ap:not(.gl) .bd-name{font-size:16px;font-weight:700;}
html.ap:not(.gl) .bd-act{gap:8px;}
html.ap:not(.gl) .bd-b{height:40px;border-radius:20px;border:var(--q-edge)!important;background:var(--q-glass)!important;box-shadow:var(--q-sh);font-weight:600;}
html.ap:not(.gl) .bd-b.call{color:var(--q-ok)!important;}
html.ap:not(.gl) .bd-b.wa{color:var(--q-3)!important;}
html.ap:not(.gl) .bd-b.tg{color:var(--q-acc)!important;}
html.ap:not(.gl) .cc-plate{display:inline-flex;align-items:center;height:24px;padding:0 8px;border:1.5px solid #12161F;border-radius:6px;background:#fff;color:#12161F;font-weight:800;font-size:13px;letter-spacing:.04em;font-variant-numeric:tabular-nums;}
html.ap:not(.gl) .car-card{position:relative;padding:16px 16px 14px 74px;margin-bottom:12px;}
html.ap:not(.gl) .car-card::before{content:"\f1b9";font-family:"Font Awesome 6 Free";font-weight:900;position:absolute;left:16px;top:18px;width:44px;height:44px;border-radius:22px;
  display:flex;align-items:center;justify-content:center;font-size:17px;color:#fff;background:linear-gradient(140deg,#8A93A6,#545D70);box-shadow:inset 0 1px 0 rgba(255,255,255,.4);}
html.ap:not(.gl) .cc-owner{font-size:16px;font-weight:700;}
html.ap:not(.gl) .cc-bottom{border-top:1px solid rgba(20,30,60,.08);}
html.ap:not(.gl) .cc-cost{color:var(--q-ink);font-weight:700;}
html.ap:not(.gl) .cc-linkbtn{border-radius:12px;font-size:12px;}

/* --- Отчёты: стекло, крупные цифры, синий график, без лишних цветов --- */
html.ap:not(.gl) #stPulse .dp-amount, html.ap:not(.gl) .st-money-v{font-size:38px;font-weight:800;letter-spacing:-.035em;font-variant-numeric:tabular-nums;color:var(--q-ink);}
html.ap:not(.gl) .dp-tile{background:rgba(255,255,255,.55);border:var(--q-edge);border-radius:20px;padding:12px 14px;box-shadow:none;}
html.ap:not(.gl) .dp-tile .k{font-size:12.5px;font-weight:600;color:var(--q-2);}
html.ap:not(.gl) .dp-tile .v{font-size:22px;font-weight:700;letter-spacing:-.03em;}
html.ap:not(.gl) .st-money{background:transparent!important;border:0;box-shadow:none;padding:4px 2px;}
html.ap:not(.gl) .st-day-btn{border-radius:18px;background:var(--q-glass);border:var(--q-edge);color:var(--q-acc);box-shadow:var(--q-sh);}
html.ap:not(.gl) .pc-bars .pc-b i{border-radius:8px 8px 4px 4px;background:linear-gradient(#7FB0FF,#0A6CFF)!important;}
html.ap:not(.gl) .pc-bars .pc-b.cur i{background:linear-gradient(#3D8BFF,#0A4FCC)!important;box-shadow:0 6px 14px rgba(10,92,230,.3);}
html.ap:not(.gl) .pc-bars .pc-b.fut i{background:rgba(20,30,60,.08)!important;}
html.ap:not(.gl) :is(.st-badge.up){background:rgba(47,133,88,.12);color:var(--q-ok);}
html.ap:not(.gl) :is(.st-badge.down){background:rgba(181,72,63,.1);color:var(--q-bad);}

/* --- Склад: золотая бутылка, спокойные счётчики --- */
html.ap:not(.gl) #whSummaryCard{position:relative;overflow:hidden;}
html.ap:not(.gl) #whSummaryCard::after{content:"";position:absolute;right:16px;top:12px;width:62px;height:86px;background:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%2080%20110%22%3E%3Cdefs%3E%3ClinearGradient%20id%3D%22o%22%20x1%3D%220%22%20y1%3D%220%22%20x2%3D%220%22%20y2%3D%221%22%3E%3Cstop%20offset%3D%220%22%20stop-color%3D%22%23FFD15C%22/%3E%3Cstop%20offset%3D%22.6%22%20stop-color%3D%22%23E8920A%22/%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%23A85E00%22/%3E%3C/linearGradient%3E%3ClinearGradient%20id%3D%22g%22%20x1%3D%220%22%20y1%3D%220%22%20x2%3D%221%22%20y2%3D%220%22%3E%3Cstop%20offset%3D%220%22%20stop-color%3D%22%23fff%22%20stop-opacity%3D%22.75%22/%3E%3Cstop%20offset%3D%22.45%22%20stop-color%3D%22%23fff%22%20stop-opacity%3D%22.2%22/%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%23fff%22%20stop-opacity%3D%22.55%22/%3E%3C/linearGradient%3E%3CclipPath%20id%3D%22c%22%3E%3Crect%20x%3D%227%22%20y%3D%2216%22%20width%3D%2266%22%20height%3D%2288%22%20rx%3D%2220%22/%3E%3C/clipPath%3E%3C/defs%3E%3Crect%20x%3D%2227%22%20y%3D%223%22%20width%3D%2226%22%20height%3D%2215%22%20rx%3D%225%22%20fill%3D%22%231C2130%22/%3E%3Cg%20clip-path%3D%22url%28%23c%29%22%3E%3Crect%20x%3D%227%22%20y%3D%2216%22%20width%3D%2266%22%20height%3D%2288%22%20fill%3D%22url%28%23g%29%22/%3E%3Crect%20x%3D%220%22%20y%3D%2248%22%20width%3D%2280%22%20height%3D%2260%22%20fill%3D%22url%28%23o%29%22/%3E%3Cellipse%20cx%3D%2240%22%20cy%3D%2248%22%20rx%3D%2240%22%20ry%3D%226%22%20fill%3D%22%23FFE08A%22/%3E%3Crect%20x%3D%2215%22%20y%3D%2224%22%20width%3D%227%22%20height%3D%2272%22%20rx%3D%223.5%22%20fill%3D%22%23fff%22%20fill-opacity%3D%22.8%22/%3E%3C/g%3E%3Crect%20x%3D%227%22%20y%3D%2216%22%20width%3D%2266%22%20height%3D%2288%22%20rx%3D%2220%22%20fill%3D%22none%22%20stroke%3D%22%23fff%22%20stroke-width%3D%222%22/%3E%3C/svg%3E") no-repeat center/contain;
  filter:drop-shadow(0 12px 14px rgba(200,120,0,.25));animation:q-float 6s ease-in-out infinite;pointer-events:none;}
html.ap:not(.gl) #whSummaryCard > label{font-size:20px!important;font-weight:800!important;min-height:76px;display:flex!important;align-items:center;padding-right:84px;margin-bottom:4px!important;}
html.ap:not(.gl) .wh-kpi{background:rgba(255,255,255,.55);border:var(--q-edge);border-radius:20px;}
html.ap:not(.gl) .wh-kpi b{font-size:22px;font-weight:700;letter-spacing:-.03em;color:var(--q-ink);}
html.ap:not(.gl) .wh-kpi.good b{color:var(--q-ok);} html.ap:not(.gl) .wh-kpi.bad b{color:var(--q-bad);}
html.ap:not(.gl) .ig-bar{height:8px;border-radius:4px;overflow:hidden;}
html.ap:not(.gl) .whc-qty{font-weight:700;border-radius:9px;padding:3px 9px;background:rgba(47,133,88,.12);color:var(--q-ok);}
html.ap:not(.gl) :is(.whc.st-out,.whc.out) .whc-qty{background:rgba(181,72,63,.1);color:var(--q-bad);}
html.ap:not(.gl) .whc.low .whc-qty{background:rgba(201,138,43,.14);color:var(--q-warn);}
html.ap:not(.gl) .whc-bar{height:6px;border-radius:3px;overflow:hidden;background:rgba(20,30,60,.08);}

/* --- Долги: стеклянная карточка с золотыми монетами --- */
html.ap:not(.gl) .dsum{position:relative;overflow:hidden;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 16px;padding:20px;}
html.ap:not(.gl) .dsum::after{content:"";position:absolute;right:14px;top:10px;width:82px;height:82px;background:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%20100%20100%22%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2281%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23A86B00%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2276%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23F2B635%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2270%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23A86B00%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2265%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23F2B635%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2259%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23A86B00%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2254%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23F2B635%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2248%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23A86B00%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2243%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23F2B635%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2237%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23A86B00%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2232%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23F2B635%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2232%22%20rx%3D%2238%22%20ry%3D%2212%22%20fill%3D%22%23FFE07A%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2232%22%20rx%3D%2221%22%20ry%3D%226%22%20fill%3D%22none%22%20stroke%3D%22%23C98300%22%20stroke-opacity%3D%22.6%22%20stroke-width%3D%222.5%22/%3E%3C/svg%3E") no-repeat center/contain;
  filter:drop-shadow(0 10px 12px rgba(160,100,0,.25));animation:q-float 6s ease-in-out infinite;pointer-events:none;}
html.ap:not(.gl) .dsum > div{background:transparent!important;border:0!important;box-shadow:none!important;padding:0!important;}
html.ap:not(.gl) .dsum > div:first-child{grid-column:1 / -1;}
html.ap:not(.gl) .dsum .k{color:var(--q-2)!important;font-weight:600;}
html.ap:not(.gl) .dsum .v{color:var(--q-ink)!important;font-size:20px;font-weight:700;}
html.ap:not(.gl) .dsum > div:first-child .v{font-size:36px;font-weight:800;letter-spacing:-.035em;}
html.ap:not(.gl) .dsum .v.ok{color:var(--q-ok)!important;}
html.ap:not(.gl) .debt-card{padding:16px;}
html.ap:not(.gl) .dc-owner{font-size:16px;font-weight:700;}
html.ap:not(.gl) .dc-remaining{font-size:19px;font-weight:700;letter-spacing:-.02em;}
html.ap:not(.gl) .dc-due.overdue-text{display:inline-block;margin-top:4px;padding:3px 8px;border-radius:8px;background:rgba(181,72,63,.1);color:var(--q-bad);font-size:12px;font-weight:600;white-space:nowrap;}
html.ap:not(.gl) .dc-prog .bar{height:6px;border-radius:3px;background:rgba(20,30,60,.08);overflow:hidden;}
html.ap:not(.gl) .dc-prog .bar i{background:var(--q-acc);border-radius:3px;}

/* --- «Главная» --- */
html.ap:not(.gl) .hm-title{font-size:34px;font-weight:800;letter-spacing:-.035em;color:var(--q-ink);}
html.ap:not(.gl) .hm-date{color:var(--q-2);}
html.ap:not(.gl) .hm-hero{border-radius:30px!important;}
html.ap:not(.gl) .hm-sum b{font-size:38px;font-weight:800;letter-spacing:-.035em;font-variant-numeric:tabular-nums;}
html.ap:not(.gl) .hm-pill{background:rgba(47,133,88,.12);color:var(--q-ok);}
html.ap:not(.gl) .hm-pill.down{background:rgba(181,72,63,.1);color:var(--q-bad);}
html.ap:not(.gl) .hm-drop{perspective:500px;}
html.ap:not(.gl) .hm-drop-b{background:radial-gradient(circle at 30% 30%,#FFF6D6 0%,#FFD45C 18%,#F2A516 46%,#B86A00 78%,#6B3A00 100%)!important;
  box-shadow:inset -10px -12px 22px rgba(80,30,0,.45),inset 10px 8px 16px rgba(255,255,255,.55),0 18px 30px rgba(200,120,0,.3)!important;}
html.ap:not(.gl) .hm-ic{width:46px;height:46px;border-radius:15px;background:var(--q-tile)!important;color:#2B3140!important;border:1px solid rgba(255,255,255,.85);box-shadow:inset 0 1px 0 #fff!important;font-size:19px;}
html.ap:not(.gl) .hm-ic-s{background:var(--q-tile)!important;color:#2B3140!important;border:1px solid rgba(255,255,255,.85);}
html.ap:not(.gl) .hm-tile{min-height:120px;}
html.ap:not(.gl) .hm-link{color:var(--q-acc);}
html.ap:not(.gl) .hm-li{border-top-color:rgba(20,30,60,.08);}

/* --- телефон: стеклянная шапка, плавающая панель, отдельная кнопка «+» --- */
@media (max-width:899px){
  html.ap:not(.gl) .topbar{background:rgba(238,242,250,.72);backdrop-filter:blur(20px) saturate(180%);-webkit-backdrop-filter:blur(20px) saturate(180%);box-shadow:none;border:0;}
  html.ap:not(.gl) .topbar h1{font-size:20px;font-weight:700;color:var(--q-ink);}
  html.ap.ap .bottom-bar{left:14px;right:92px;bottom:calc(14px + env(safe-area-inset-bottom,0px));height:64px;border-radius:32px;padding:0 5px;overflow:visible;gap:2px;
    background:linear-gradient(155deg,rgba(255,255,255,.84),rgba(255,255,255,.62))!important;backdrop-filter:blur(26px) saturate(190%);-webkit-backdrop-filter:blur(26px) saturate(190%);
    border:1px solid rgba(255,255,255,.7)!important;box-shadow:inset 0 1px 0 rgba(255,255,255,.9),0 18px 44px rgba(24,38,88,.18)!important;}
  html.ap:not(.gl) .bb-item{flex:1;height:54px;min-height:0;border-radius:27px;color:var(--q-3);font-size:10.5px;font-weight:600;gap:2px;transition:background .3s,transform .3s var(--q-spring);}
  html.ap:not(.gl) .bb-item i{font-size:20px;}
  html.ap:not(.gl) .bb-item::before{display:none!important;}
  html.ap:not(.gl) .bb-item.active:not(.bb-add){background:var(--q-lens)!important;color:var(--q-acc)!important;box-shadow:inset 0 1px 0 #fff,0 4px 14px rgba(24,38,88,.14);}
  html.ap.ap .bb-add{position:absolute;right:-78px;top:0;width:64px;height:64px;flex:none;padding:0;}
  html.ap.ap .bb-add span{display:none;}
  html.ap.ap .bb-plus{width:64px;height:64px;margin:0;border-radius:32px;border:1px solid rgba(255,255,255,.55);font-size:24px;color:#fff;
    background:radial-gradient(circle at 32% 25%,rgba(255,255,255,.5),rgba(255,255,255,0) 45%),linear-gradient(160deg,#3D8BFF,#0A5CE6)!important;
    box-shadow:inset 0 1.5px 0 rgba(255,255,255,.7),0 14px 30px rgba(10,92,230,.42)!important;}
  html.ap.ap .bb-plus i{font-size:24px;}
  html.ap.ap .container{padding-bottom:calc(112px + env(safe-area-inset-bottom,0px));}
  html.ap.ap .af-bar{bottom:calc(90px + env(safe-area-inset-bottom,0px));}
  /* Ещё: стеклянный лист, разделы иконками по группам */
  html.ap:not(.gl) .more-sheet{background:rgba(238,242,250,.86);backdrop-filter:blur(26px) saturate(180%);-webkit-backdrop-filter:blur(26px) saturate(180%);border-radius:32px 32px 0 0;}
  html.ap:not(.gl) :is(.more-head,.more-gl){background:var(--q-glass);border:var(--q-edge);border-radius:26px;box-shadow:var(--q-sh);}
  html.ap:not(.gl) .more-gh{font-size:13px;font-weight:600;color:var(--q-2);margin:14px 8px 7px;}
  html.ap:not(.gl) .more-gl{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px 2px;padding:14px 6px 12px;}
  html.ap:not(.gl) .more-item:not(.hidden-in-more){position:relative;display:flex;flex-direction:column;align-items:center;justify-content:flex-start;gap:6px;min-height:0;padding:2px;
    border:0;background:transparent;text-align:center;font-size:11.5px;}
  html.ap:not(.gl) .more-item::after, html.ap:not(.gl) .more-item::before{display:none!important;}
  html.ap:not(.gl) .more-item .mi-ic{width:56px;height:56px;border-radius:18px;font-size:22px;margin:0;}
  html.ap:not(.gl) .more-item .mi-t{font-size:11.5px;font-weight:600;line-height:1.15;white-space:normal;color:var(--q-ink);}
  html.ap:not(.gl) .more-item .mi-chev{display:none;}
  html.ap:not(.gl) .more-item .nav-badge{position:absolute;top:-2px;right:calc(50% - 34px);margin:0;}
}

/* --- компьютер: стеклянное боковое меню --- */
@media (min-width:900px){
  html.ap:not(.gl) .side-nav{background:linear-gradient(155deg,rgba(255,255,255,.66),rgba(255,255,255,.4));backdrop-filter:blur(26px) saturate(180%);-webkit-backdrop-filter:blur(26px) saturate(180%);
    border:1px solid rgba(255,255,255,.75);border-radius:30px;box-shadow:inset 0 1px 0 rgba(255,255,255,.9),0 18px 44px rgba(24,38,88,.12);}
  html.ap:not(.gl) .side-item{padding:7px 10px;border-radius:16px;font-size:14.5px;font-weight:600;color:var(--q-ink);}
  html.ap:not(.gl) .side-item i{width:30px;height:30px;border-radius:10px;display:inline-flex;align-items:center;justify-content:center;font-size:14px;color:#2B3140;background:var(--q-tile);}
  html.ap:not(.gl) .side-item:hover{background:rgba(255,255,255,.5);}
  html.ap:not(.gl) .side-item.active{background:var(--q-lens);color:var(--q-acc);box-shadow:inset 0 1px 0 #fff,0 4px 14px rgba(24,38,88,.12);}
  html.ap:not(.gl) .side-item.active i{color:var(--q-acc);background:rgba(10,108,255,.1);}
  html.ap:not(.gl) .side-add, html.ap:not(.gl) .side-add.active{padding:12px 14px;border-radius:24px;color:#fff;background:linear-gradient(160deg,#3D8BFF,#0A5CE6)!important;
    box-shadow:inset 0 1.5px 0 rgba(255,255,255,.6),0 12px 26px rgba(10,92,230,.32);}
  html.ap:not(.gl) .side-add i{background:rgba(255,255,255,.2);color:#fff;}
}

/* --- движение: мягкое появление с размытием, парение 3D-объектов --- */
@keyframes q-in{from{opacity:0;transform:translate3d(0,18px,0) scale(.985)}to{opacity:1;transform:none}}
@keyframes q-float{0%,100%{transform:translateY(0) rotate(-2deg)}50%{transform:translateY(-6px) rotate(2deg)}}
html.ap:not(.gl) .gl-enter > *{animation:q-in .6s cubic-bezier(.2,.9,.25,1) both;}
html.ap:not(.gl) .gl-enter > *:nth-child(2){animation-delay:.06s}
html.ap:not(.gl) .gl-enter > *:nth-child(3){animation-delay:.12s}
html.ap:not(.gl) .gl-enter > *:nth-child(n+4){animation-delay:.18s}
@media (prefers-reduced-motion:reduce){html.ap .gl-enter > *, html.ap #whSummaryCard::after, html.ap .dsum::after{animation:none!important;}}
html.gl-lite .gl-enter > *, html.gl-lite #whSummaryCard::after, html.gl-lite .dsum::after{animation:none!important;}
"""
