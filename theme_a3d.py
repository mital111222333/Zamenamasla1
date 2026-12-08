"""
Вариант A «Светлый 3D» — слой поверх светлой темы Apple (apple_theme.py).

Что меняет (только светлый режим, html.ap:not(.gl); тёмный режим не трогаем):
- Фон: светло-серый #F2F4F8 с двумя мягкими неподвижными пятнами.
- Карточки: сплошные белые, крупное скругление (26px), мягкая «парящая» тень.
  Без прозрачности — цифры всегда на чистом белом.
- Значки: объёмные «3D-плитки» (градиент + блик сверху + цветная тень).
  В меню «Ещё», на компьютере в боковом меню и в заголовках разделов.
- Нижняя панель: белая «капсула», крупная красная круглая кнопка «Замена»
  приподнята над панелью и мягко «дышит» кольцом.
- Кнопки и поля крупнее (как на iPhone): поля 50px, кнопки 54px.
- Анимации: разделы появляются каскадом, кнопки «вдавливаются».

Скорость: размытие только у шапки и нижней панели (как было); анимации —
только transform/opacity; кольцо у кнопки «Замена» — отдельный слой
(::after), без перерисовки страницы. При «уменьшить движение» и на слабых
телефонах (html.gl-lite) анимации выключены.
"""

L = "html.ap:not(.gl)"

# объёмная плитка: свой цвет элемента + блик и тень поверх
_TILE = ("background-image:linear-gradient(150deg,rgba(255,255,255,.38) 0%,rgba(255,255,255,0) 46%,rgba(0,0,0,.16) 100%);"
         "box-shadow:inset 0 1.5px 0 rgba(255,255,255,.5),inset 0 -2px 4px rgba(0,0,0,.12),0 6px 14px -4px rgba(15,40,90,.35);")

# цвета значков бокового меню (компьютер) — как в меню «Ещё» на телефоне
_SIDE = {
    "queue": "#007AFF", "table": "#007AFF", "debts": "#FF3B30", "dayclose": "#5856D6", "usedoil": "#FF9500",
    "cash": "#34C759", "team": "#FF2D55", "broadcast": "#007AFF", "sms": "#30B0C7", "stats": "#34C759",
    "warehouse": "#FF9500", "suppliers": "#30B0C7", "expenses": "#FF3B30", "rate": "#34C759", "export": "#8E8E93",
    "staff": "#007AFF", "myshop": "#5856D6", "course": "#AF52DE", "help": "#007AFF", "sale": "#FF9500",
}

CSS = r"""
/* ======================= Вариант A «Светлый 3D» ======================= */
html.ap:not(.gl){--a3-bg:#F2F4F8;--a3-ink:#0B1B3F;--a3-2:#55627A;--a3-blue:#1D5BDB;--a3-red:#E11D2E;
  --a3-shadow:0 2px 6px rgba(15,40,90,.04),0 16px 36px rgba(15,40,90,.08);
  --a3-shadow-up:0 4px 10px rgba(15,40,90,.06),0 22px 44px rgba(15,40,90,.12);
  --a3-spring:cubic-bezier(.34,1.45,.64,1);background:var(--a3-bg);}
html.ap:not(.gl) body{color:var(--a3-ink);}
html.ap:not(.gl) body::before{background:
  radial-gradient(38vmax 34vmax at 100% -6%, rgba(147,190,255,.45), transparent 66%),
  radial-gradient(30vmax 28vmax at -8% 46%, rgba(255,196,190,.38), transparent 66%),
  #F2F4F8;}

/* --- логотип: объёмная капля масла --- */
html.ap:not(.gl) .logo-badge{border-radius:14px;color:#fff;
  background:radial-gradient(circle at 30% 26%,#B9DCFF 0%,#3B8BFF 40%,#0B3FB3 100%);
  box-shadow:inset 0 2px 0 rgba(255,255,255,.55),inset -3px -4px 8px rgba(0,10,60,.3),0 8px 18px -4px rgba(37,99,235,.55);}
html.ap:not(.gl) .logo-badge i{filter:drop-shadow(0 1px 1px rgba(0,0,40,.35));}
html.ap:not(.gl) .wordmark{font-family:Sora,var(--ap-font);font-weight:800;letter-spacing:-.02em;}
html.ap:not(.gl) .wordmark .wm-oil{color:#2F7CF6;}
html.ap:not(.gl) .wordmark .wm-book{color:#0B2A6B;}

/* --- карточки: белые, «парят» --- */
html.ap:not(.gl) :is(.card,.af-sec,.af-rcpt,.dp,.st-card,.st-today,.bd-card,.car-card,.debt-card,.pr-card,.dc-card,
  .uo-tile,.known-client,.cross-network-card,.q-col,.q-add,.an-card,.ws-cart,.whc,.sp-list,.sp-orders,.sp-det,.sp-form,
  .cash-card,.tm-card,.tm-tile,.sv-card,.oc-list){
  background-color:#fff;background-image:none;border:0;border-radius:26px;box-shadow:var(--a3-shadow);}
html.ap:not(.gl) :is(.st-today,.st-card) :is(.st-card){box-shadow:none;}
html.ap:not(.gl) .table-wrap{border-radius:20px;box-shadow:var(--a3-shadow);}
html.ap:not(.gl) .card-header h3, html.ap:not(.gl) .af-h{color:var(--a3-ink);}

/* --- заголовки разделов: значок — 3D-плитка --- */
html.ap:not(.gl) .card-header > i:first-child, html.ap:not(.gl) .af-h > i:first-child{
  width:38px;height:38px;border-radius:12px;display:inline-flex;align-items:center;justify-content:center;font-size:17px;
  color:#fff;background-color:#2F7CF6;__TILE__}

/* --- меню «Ещё» (телефон): крупные строки и 3D-плитки --- */
html.ap:not(.gl) .more-sheet{background:rgba(242,244,248,.94);border-radius:30px 30px 0 0;}
html.ap:not(.gl) :is(.more-head,.more-gl){background:#fff;border-radius:22px;box-shadow:var(--a3-shadow);}
html.ap:not(.gl) .more-item{min-height:58px;font-size:17px;}
html.ap:not(.gl) .mi-ic{width:38px;height:38px;border-radius:12px;font-size:17px;background-color:var(--mi,#007AFF);__TILE__}
html.ap:not(.gl) .more-item:active{transform:scale(.98);}

/* --- поля ввода: крупные, мягкие --- */
html.ap:not(.gl) :is(input,select,textarea):not([type=checkbox]):not([type=radio]):not([type=range]):not([type=file]){
  min-height:50px;border-radius:14px;}
html.ap:not(.gl) :is(.card,.af-sec,.dc-card,.pr-card,.sp-form) :is(input,select,textarea):not([type=checkbox]):not([type=radio]){
  background-color:#F5F7FB;border:1.5px solid #E3E8F2;}
html.ap:not(.gl) :is(input,select,textarea):focus{background-color:#fff!important;border-color:#2F7CF6!important;
  box-shadow:0 0 0 4px rgba(47,124,246,.16)!important;}

/* --- кнопки: объёмные, «вдавливаются» --- */
html.ap:not(.gl) button.submit{min-height:54px;border-radius:18px;font-size:17px;font-weight:700;
  background:linear-gradient(150deg,#5B9BFF,#1D5BDB);
  box-shadow:inset 0 1.5px 0 rgba(255,255,255,.4),0 10px 22px -6px rgba(29,91,219,.55);}
html.ap:not(.gl) :is(.af-save,.sv-next){border-radius:18px;background:linear-gradient(150deg,#FF6B5E,#DC1A2B);
  box-shadow:inset 0 1.5px 0 rgba(255,255,255,.4),0 10px 22px -6px rgba(220,26,43,.55);}
html.ap:not(.gl) :is(button,.bd-b,.af-price,.lang-btn,.subtab){transition:transform .25s var(--a3-spring),filter .15s;}
html.ap:not(.gl) :is(button,.bd-b,.af-price,.lang-btn,.subtab):active{transform:scale(.95);}
html.ap:not(.gl) :is(.af-price,.lang-btn){background:#fff;color:var(--a3-blue);box-shadow:0 4px 12px rgba(15,40,90,.08);}

/* --- переключатели (Неделя / Месяц / Год и подвкладки) --- */
html.ap:not(.gl) :is(.subtabs,.pc-tabs){background:#E6EAF2;border-radius:16px;padding:4px;box-shadow:inset 0 1px 2px rgba(15,40,90,.06);}
html.ap:not(.gl) :is(.subtab,.pc-tabs button){min-height:40px;border-radius:12px;}
html.ap:not(.gl) :is(.subtab.active,.pc-tabs button.on){background:#fff;color:var(--a3-ink);
  box-shadow:0 4px 12px rgba(15,40,90,.12),0 1px 0 rgba(255,255,255,.9) inset;}

/* --- «Итого» в форме замены --- */
html.ap:not(.gl) .af-bar{border-radius:24px;box-shadow:var(--a3-shadow-up);}

/* --- окна --- */
html.ap:not(.gl) .modal{border-radius:28px;background:#fff;}

/* --- телефон: шапка и нижняя панель --- */
@media (max-width:899px){
  html.ap:not(.gl) .topbar{background:rgba(242,244,248,.82);box-shadow:none;}
  html.ap:not(.gl) .topbar .logo-badge{width:40px;height:40px;border-radius:13px;}
  html.ap:not(.gl) .topbar h1{font-size:23px;font-weight:800;color:var(--a3-ink);}
  html.ap.ap .bottom-bar{left:12px;right:12px;bottom:calc(10px + env(safe-area-inset-bottom,0px));border-radius:30px;padding:8px 6px;
    overflow:visible;}
  html.ap:not(.gl) .bottom-bar{background:#fff!important;border:0;box-shadow:0 14px 34px rgba(15,40,90,.16),0 1px 2px rgba(15,40,90,.06);}
  html.ap:not(.gl) .bb-item{color:var(--a3-2);font-weight:600;min-height:54px;}
  html.ap:not(.gl) .bb-item i{font-size:22px;}
  html.ap:not(.gl) .bb-item.active:not(.bb-add){color:var(--a3-blue);background:transparent;}
  html.ap:not(.gl) .bb-item.active:not(.bb-add) i{transform:translateY(-1px) scale(1.08);transition:transform .3s var(--a3-spring);}
  html.ap.ap .bb-plus{position:relative;width:62px;height:62px;margin-top:-34px;border-radius:50%;font-size:24px;}
  html.ap.ap .bb-plus i{font-size:24px;}
  html.ap:not(.gl) .bb-plus{background:linear-gradient(150deg,#FF6B5E,#DC1A2B);
    box-shadow:inset 0 2px 0 rgba(255,255,255,.4),0 12px 24px -4px rgba(220,26,43,.55),0 0 0 5px rgba(255,255,255,.9);}
  html.ap:not(.gl) .bb-plus::after{content:"";position:absolute;inset:0;border-radius:50%;border:2px solid rgba(239,68,68,.55);
    animation:a3ring 2.2s ease-out infinite;pointer-events:none;}
  html.ap:not(.gl) .bb-add span, html.ap:not(.gl) .bb-add.active span{color:var(--a3-red);font-weight:700;}
  html.ap.ap .container{padding-bottom:calc(118px + env(safe-area-inset-bottom,0px));}
  html.ap.ap .af-bar{bottom:calc(94px + env(safe-area-inset-bottom,0px));}
}
@media (min-width:600px) and (max-width:899px){
  html.ap.ap .bottom-bar{left:50%;right:auto;width:min(540px,calc(100% - 48px));transform:translateX(-50%);}
}
@keyframes a3ring{0%{transform:scale(1);opacity:.9}100%{transform:scale(1.55);opacity:0}}

/* --- компьютер: боковое меню — белая панель с цветными 3D-значками --- */
@media (min-width:900px){
  html.ap:not(.gl) .side-nav{background:#fff;border:0;border-radius:28px;box-shadow:var(--a3-shadow-up);}
  html.ap:not(.gl) .side-item{padding:6px 10px;border-radius:14px;font-size:14.5px;font-weight:600;color:var(--a3-ink);}
  html.ap:not(.gl) .side-item i{width:30px;height:30px;border-radius:10px;display:inline-flex;align-items:center;justify-content:center;
    font-size:14px;color:#fff;background-color:#007AFF;__TILE__}
  html.ap:not(.gl) .side-item:hover{background:#F2F5FB;}
  html.ap:not(.gl) .side-item.active{background:linear-gradient(150deg,#EAF2FF,#DCE8FF);color:var(--a3-blue);box-shadow:none;}
  html.ap:not(.gl) .side-item.active i{color:#fff;}
  html.ap:not(.gl) .side-add, html.ap:not(.gl) .side-add.active{padding:12px 14px;border-radius:18px;color:#fff;
    background:linear-gradient(150deg,#FF6B5E,#DC1A2B);box-shadow:inset 0 1.5px 0 rgba(255,255,255,.4),0 12px 24px -6px rgba(220,26,43,.55);}
  html.ap:not(.gl) .side-add i{background:rgba(255,255,255,.22);box-shadow:none;}
  html.ap:not(.gl) .side-add:hover{filter:brightness(1.05);}
__SIDE__
}


/* --- «Главная»: точные 3D-цвета (авто-слой Apple делает их плоскими) --- */
html.ap:not(.gl) .hm-red{background:linear-gradient(145deg,#FF7A6B,#E11D2E);}
html.ap:not(.gl) .hm-blue{background:linear-gradient(145deg,#6AA8FF,#1D5BDB);}
html.ap:not(.gl) .hm-orange{background:linear-gradient(145deg,#FFC067,#EA7A0B);}
html.ap:not(.gl) .hm-purple{background:linear-gradient(145deg,#B49CFF,#6D3FE0);}
html.ap:not(.gl) .hm-green{background:linear-gradient(145deg,#5EE0A0,#0E9F6E);}
html.ap:not(.gl) .hm-drop-b{background:radial-gradient(circle at 32% 30%,#B9DCFF 0%,#3B8BFF 38%,#0B3FB3 100%);}
html.ap:not(.gl) :is(.hm-hero,.hm-tile,.hm-row,.hm-last){background:#fff;}

/* --- форма замены: плитки товаров с 3D-значками --- */
html.ap:not(.gl) .cat-tile{background:#fff;border:0;border-radius:22px;box-shadow:0 2px 6px rgba(15,40,90,.04),0 10px 24px rgba(15,40,90,.08);
  transition:transform .25s var(--a3-spring);}
html.ap:not(.gl) .cat-tile:active{transform:scale(.96);}
html.ap:not(.gl) .cat-tile .ci{width:48px;height:48px;border-radius:15px;color:#fff;font-size:20px;display:inline-flex;align-items:center;justify-content:center;
  background-color:#2F7CF6;__TILE__}
html.ap:not(.gl) .cat-tile:nth-child(6n+2) .ci{background-color:#EA7A0B;}
html.ap:not(.gl) .cat-tile:nth-child(6n+3) .ci{background-color:#0E9F6E;}
html.ap:not(.gl) .cat-tile:nth-child(6n+4) .ci{background-color:#22A3C4;}
html.ap:not(.gl) .cat-tile:nth-child(6n+5) .ci{background-color:#E11D2E;}
html.ap:not(.gl) .cat-tile:nth-child(6n+6) .ci{background-color:#6D3FE0;}
html.ap:not(.gl) .cat-tile .ci i{color:#fff;}

/* --- статистика: крупные белые плитки, мягкий график --- */
html.ap:not(.gl) .dp-amount{font-size:40px;font-weight:800;letter-spacing:-.03em;color:var(--a3-ink);}
html.ap:not(.gl) :is(.dp-chart,.pc-chart){background:#F5F7FB;border-radius:22px;}
html.ap:not(.gl) .dp-tile{background:#fff;border-radius:20px;box-shadow:0 2px 6px rgba(15,40,90,.05),0 8px 20px rgba(15,40,90,.07);}
html.ap:not(.gl) .dp-tile .v{font-size:26px;font-weight:800;letter-spacing:-.02em;}
html.ap:not(.gl) :is(.dp-mixbar,.st-split){border-radius:999px;overflow:hidden;}
html.ap:not(.gl) .st-money{background:#F5F7FB;border-radius:20px;}
html.ap:not(.gl) .st-day-btn{border-radius:14px;background:#EEF4FF;color:var(--a3-blue);border:0;}

/* --- база: карточки машин как строки iPhone --- */
html.ap:not(.gl) .bd-tabs button{min-height:40px;border-radius:14px;}
html.ap:not(.gl) .bd-tabs button.on{background:linear-gradient(150deg,#5B9BFF,#1D5BDB);box-shadow:0 8px 18px -6px rgba(29,91,219,.55);}


/* ===================== Разделы по макетам A ===================== */
html.ap:not(.gl) .a3-title{font-size:30px;font-weight:800;letter-spacing:-.025em;margin:6px 2px 12px;color:var(--a3-ink);}

/* --- Замена: настоящий узбекский номер, камера, постоянный клиент, модели --- */
html.ap:not(.gl) .af-title .af-t{font-size:28px;font-weight:800;letter-spacing:-.02em;}
html.ap:not(.gl) .af-title .dot{display:none;}
html.ap:not(.gl) .plate-wrap{display:flex;align-items:center;gap:0;height:66px;border:2.5px solid #0B1B3F;border-radius:14px;background:#fff;
  box-shadow:inset 0 -3px 0 rgba(11,27,63,.06),0 10px 22px rgba(15,40,90,.08);padding:0 6px 0 0;overflow:visible;}
html.ap:not(.gl) .plate-wrap:focus-within{box-shadow:0 0 0 4px rgba(47,124,246,.18),0 10px 22px rgba(15,40,90,.08);}
html.ap:not(.gl) .plate-chip{position:relative;flex:none;width:44px;height:100%;display:flex;align-items:flex-end;justify-content:center;padding:0 0 12px;
  background:transparent;border:0;border-right:2.5px solid #0B1B3F;border-radius:0;color:#1D5BDB;font-size:11px;font-weight:800;box-sizing:border-box;}
html.ap:not(.gl) .plate-chip::before{content:"";position:absolute;top:13px;left:12px;width:20px;height:13px;border-radius:2px;
  background:linear-gradient(#1EB5E8 0 33%,#fff 33% 66%,#2BB24C 66%);box-shadow:0 0 0 1px rgba(0,0,0,.12);}
html.ap:not(.gl) #plate{flex:1;min-width:0;height:100%;min-height:0;border:0!important;background:transparent!important;box-shadow:none!important;
  font-family:Sora,var(--ap-font);font-size:26px;font-weight:800;letter-spacing:2px;text-transform:uppercase;color:#0B1B3F;padding:0 12px;}
html.ap:not(.gl) #plate::placeholder{color:#B8C0D0;}
html.ap:not(.gl) .ps-cam-btn{position:static;transform:none;flex:none;width:52px;height:52px;border-radius:16px;color:#fff;font-size:20px;
  background:linear-gradient(145deg,#FF7A6B,#E11D2E);box-shadow:inset 0 2px 0 rgba(255,255,255,.45),0 10px 18px -4px rgba(225,29,46,.5);}
html.ap:not(.gl) #knownClientPanel :is(.known-client,.kc-card,.cross-network-card){background:#ECFDF3;border:0;border-radius:18px;box-shadow:none;}
html.ap:not(.gl) .qm-row{gap:8px;}
html.ap:not(.gl) .qm-chip{height:44px;padding:0 16px;border-radius:22px;border:0;background:#fff;font-size:15px;font-weight:600;color:var(--a3-ink);
  box-shadow:0 4px 12px rgba(15,40,90,.08);}
html.ap:not(.gl) .qm-chip.on{background:linear-gradient(150deg,#5B9BFF,#1D5BDB);color:#fff;box-shadow:0 8px 18px -6px rgba(29,91,219,.55);}
html.ap:not(.gl) .af-bar{background:#fff;}

/* --- База: поиск сверху, «Кому пора», машины строками с 3D-кружком --- */
html.ap:not(.gl) #view-table{flex-direction:column;}
html.ap:not(.gl) #view-table[style*="block"]{display:flex!important;}
html.ap:not(.gl) #view-table > .a3-title{order:-4;margin-bottom:0;}
html.ap:not(.gl) #baseClientCount{order:-3;margin:0 2px 12px!important;font-size:14px!important;}
html.ap:not(.gl) #view-table > div:has(> #search){order:-2;margin-bottom:14px;}
html.ap:not(.gl) #search{height:54px;border-radius:18px;border:0!important;background:#fff url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%2024%2024%22%20fill%3D%22none%22%20stroke%3D%22%2355627A%22%20stroke-width%3D%222.2%22%20stroke-linecap%3D%22round%22%3E%3Ccircle%20cx%3D%2211%22%20cy%3D%2211%22%20r%3D%227%22/%3E%3Cpath%20d%3D%22M21%2021l-4.3-4.3%22/%3E%3C/svg%3E") no-repeat 16px 50%/20px!important;padding-left:46px;font-size:16px;
  box-shadow:0 8px 20px rgba(15,40,90,.07)!important;}
html.ap:not(.gl) .bd-card{padding:16px;}
html.ap:not(.gl) .bd-head b{display:flex;align-items:center;gap:10px;font-size:19px;font-weight:800;color:var(--a3-ink);}
html.ap:not(.gl) .bd-head b i{width:34px;height:34px;border-radius:11px;display:inline-flex;align-items:center;justify-content:center;font-size:15px;color:#fff;
  background-color:#E11D2E;__TILE__}
html.ap:not(.gl) .bd-tabs{display:flex;flex-wrap:nowrap;overflow-x:auto;gap:8px;padding:2px 2px 8px;scrollbar-width:none;}
html.ap:not(.gl) .bd-tabs button{flex:none;height:40px;padding:0 14px;border-radius:20px;border:0;background:#F2F5FA;color:var(--a3-ink);font-weight:600;box-shadow:none;}
html.ap:not(.gl) .bd-tabs button.on{background:#0B1B3F;color:#fff;box-shadow:0 8px 16px -6px rgba(11,27,63,.5);}
html.ap:not(.gl) .bd-tabs button em{background:rgba(127,140,170,.18);border-radius:9px;padding:1px 7px;margin-left:6px;font-style:normal;font-size:12px;}
html.ap:not(.gl) .bd-tabs button.on em{background:rgba(255,255,255,.22);color:#fff;}
html.ap:not(.gl) .bd-row{background:#F7F9FC;border:0;border-radius:20px;padding:14px;margin-top:10px;}
html.ap:not(.gl) .bd-name{font-size:16px;font-weight:700;color:var(--a3-ink);}
html.ap:not(.gl) .bd-act{gap:8px;}
html.ap:not(.gl) .bd-b{height:42px;border-radius:14px;border:0;font-weight:700;}
html.ap:not(.gl) .bd-b.call{background:linear-gradient(145deg,#5EE0A0,#0E9F6E);color:#fff;box-shadow:inset 0 2px 0 rgba(255,255,255,.4),0 8px 16px -6px rgba(14,159,110,.55);}
html.ap:not(.gl) .bd-b.wa{background:#E8FBF1;color:#0E7A55;}
html.ap:not(.gl) .bd-b.tg{background:linear-gradient(145deg,#6AA8FF,#1D5BDB);color:#fff;box-shadow:inset 0 2px 0 rgba(255,255,255,.4),0 8px 16px -6px rgba(29,91,219,.55);}
html.ap:not(.gl) .bd-r{border-radius:12px;background:#fff;border:1px solid #E3E8F2;}
html.ap:not(.gl) .cc-plate{display:inline-flex;align-items:center;height:26px;padding:0 9px;border:1.5px solid #0B1B3F;border-radius:7px;background:#fff;
  color:#0B1B3F;font-family:Sora,var(--ap-font);font-weight:800;font-size:13.5px;letter-spacing:.6px;}
html.ap:not(.gl) .car-card{position:relative;padding:16px 16px 14px 76px;margin-bottom:12px;}
html.ap:not(.gl) .car-card::before{content:"\f1b9";font-family:"Font Awesome 6 Free";font-weight:900;position:absolute;left:16px;top:18px;width:46px;height:46px;
  border-radius:23px;display:flex;align-items:center;justify-content:center;font-size:19px;color:#fff;background:linear-gradient(145deg,#6AA8FF,#1D5BDB);
  box-shadow:inset 0 2px 0 rgba(255,255,255,.4),0 6px 12px -4px rgba(15,40,90,.35);}
html.ap:not(.gl) .car-card:nth-child(4n+2)::before{background:linear-gradient(145deg,#FFC067,#EA7A0B);}
html.ap:not(.gl) .car-card:nth-child(4n+3)::before{background:linear-gradient(145deg,#B49CFF,#6D3FE0);}
html.ap:not(.gl) .car-card:nth-child(4n+4)::before{background:linear-gradient(145deg,#5EE0A0,#0E9F6E);}
html.ap:not(.gl) .cc-owner{font-size:16px;font-weight:700;}
html.ap:not(.gl) .cc-linkbtn{border-radius:10px;font-size:12px;}
html.ap:not(.gl) .cc-bottom{border-top:1px solid #EEF0F4;}
html.ap:not(.gl) .cc-cost{color:#1D5BDB;font-weight:800;}

/* --- Отчёты: белая «Сегодня», 3D-значки на плитках, синяя карточка периода --- */
html.ap:not(.gl) #stPulse .dp-amount{font-size:36px;}
html.ap:not(.gl) .dp-tiles{gap:10px;}
html.ap:not(.gl) .dp-tile{background:#fff;border:0;border-radius:22px;padding:14px;box-shadow:0 2px 6px rgba(15,40,90,.05),0 10px 22px rgba(15,40,90,.08);}
html.ap:not(.gl) .dp-tile::before{content:"\f1b9";font-family:"Font Awesome 6 Free";font-weight:900;display:flex;align-items:center;justify-content:center;
  width:34px;height:34px;border-radius:11px;margin-bottom:8px;font-size:15px;color:#fff;background-color:#2F7CF6;__TILE__}
html.ap:not(.gl) .dp-tile:nth-child(2)::before{content:"\f543";background-color:#EA7A0B;}
html.ap:not(.gl) .dp-tile:nth-child(3)::before{content:"\f0c0";background-color:#6D3FE0;}
html.ap:not(.gl) .dp-tile:nth-child(4)::before{content:"\f201";background-color:#0E9F6E;}
html.ap:not(.gl) .dp-tile .k{font-size:13px;font-weight:600;color:var(--a3-2);}
html.ap:not(.gl) .st-money{position:relative;overflow:hidden;border-radius:26px;padding:20px;color:#fff;
  background:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%20170%2070%22%3E%3Cpath%20d%3D%22M0%2060%20L25%2048%20L50%2052%20L75%2030%20L100%2036%20L125%2014%20L150%2022%20L170%206%20V70%20H0Z%22%20fill%3D%22%23fff%22%20fill-opacity%3D%22.14%22/%3E%3Cpath%20d%3D%22M0%2060%20L25%2048%20L50%2052%20L75%2030%20L100%2036%20L125%2014%20L150%2022%20L170%206%22%20fill%3D%22none%22%20stroke%3D%22%23fff%22%20stroke-opacity%3D%22.9%22%20stroke-width%3D%223%22%20stroke-linecap%3D%22round%22%20stroke-linejoin%3D%22round%22/%3E%3C/svg%3E") no-repeat right 0 bottom 8px/170px 70px,linear-gradient(140deg,#4F93FF 0%,#1D5BDB 55%,#173E9E 100%)!important;
  box-shadow:inset 0 1.5px 0 rgba(255,255,255,.35),0 20px 40px -12px rgba(29,91,219,.55);}
html.ap:not(.gl) .st-money .st-money-k{color:rgba(255,255,255,.85)!important;}
html.ap:not(.gl) .st-money .st-money-v, html.ap:not(.gl) .st-money .st-money-v small{color:#fff!important;}
html.ap:not(.gl) .pc-bars .pc-b i{border-radius:9px 9px 5px 5px;background:linear-gradient(#8DBBFF,#2F7CF6)!important;box-shadow:inset 0 2px 0 rgba(255,255,255,.4);}
html.ap:not(.gl) .pc-bars .pc-b.cur i{background:linear-gradient(#FF8A7E,#E11D2E)!important;}
html.ap:not(.gl) .pc-bars .pc-b.fut i{background:#E3E8F2!important;box-shadow:none;}
html.ap:not(.gl) .st-row{padding:12px 2px;}

/* --- Склад: 3D-коробка, плитки-счётчики, полоска остатка --- */
html.ap:not(.gl) #whSummaryCard{position:relative;overflow:hidden;}
html.ap:not(.gl) #whSummaryCard::after{content:"";position:absolute;right:14px;top:10px;width:76px;height:76px;background:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%20100%20100%22%3E%3Cdefs%3E%3ClinearGradient%20id%3D%22t%22%20x1%3D%220%22%20y1%3D%220%22%20x2%3D%221%22%20y2%3D%221%22%3E%3Cstop%20offset%3D%220%22%20stop-color%3D%22%23FFE7B8%22/%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%23FFB54D%22/%3E%3C/linearGradient%3E%3ClinearGradient%20id%3D%22l%22%20x1%3D%220%22%20y1%3D%220%22%20x2%3D%220%22%20y2%3D%221%22%3E%3Cstop%20offset%3D%220%22%20stop-color%3D%22%23F59E0B%22/%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%23C76A05%22/%3E%3C/linearGradient%3E%3ClinearGradient%20id%3D%22r%22%20x1%3D%220%22%20y1%3D%220%22%20x2%3D%220%22%20y2%3D%221%22%3E%3Cstop%20offset%3D%220%22%20stop-color%3D%22%23FDBA4D%22/%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%23E8870C%22/%3E%3C/linearGradient%3E%3C/defs%3E%3Cpolygon%20points%3D%2250%2C6%2094%2C28%2050%2C50%206%2C28%22%20fill%3D%22url%28%23t%29%22/%3E%3Cpolygon%20points%3D%226%2C28%2050%2C50%2050%2C96%206%2C74%22%20fill%3D%22url%28%23l%29%22/%3E%3Cpolygon%20points%3D%2250%2C50%2094%2C28%2094%2C74%2050%2C96%22%20fill%3D%22url%28%23r%29%22/%3E%3Cpolygon%20points%3D%2244%2C9%2056%2C9%2056%2C50%2044%2C47%22%20fill%3D%22%23fff%22%20fill-opacity%3D%22.5%22/%3E%3C/svg%3E") no-repeat center/contain;
  filter:drop-shadow(0 12px 14px rgba(234,122,11,.35));animation:a3float 4s ease-in-out infinite;pointer-events:none;}
html.ap:not(.gl) #whSummaryCard > label{font-size:19px!important;font-weight:800!important;min-height:70px;display:flex!important;align-items:center;padding-right:96px;margin-bottom:6px!important;}
html.ap:not(.gl) .wh-kpis{gap:10px;}
html.ap:not(.gl) .wh-kpi{background:#F5F7FB;border:0;border-radius:20px;padding:14px;}
html.ap:not(.gl) .wh-kpi b{font-size:24px;font-weight:800;letter-spacing:-.02em;}
html.ap:not(.gl) .ig-bar{height:12px;border-radius:6px;overflow:hidden;}
html.ap:not(.gl) .wh-att{border-radius:16px;}
html.ap:not(.gl) .whc{border:0;border-radius:22px;box-shadow:0 2px 6px rgba(15,40,90,.05),0 10px 24px rgba(15,40,90,.08);}
html.ap:not(.gl) .whc-name b{font-size:16px;}
html.ap:not(.gl) .whc-qty{font-weight:800;border-radius:11px;padding:5px 10px;background:#ECFDF3;color:#166534;}
html.ap:not(.gl) .whc.st-out .whc-qty, html.ap:not(.gl) .whc.out .whc-qty{background:#FEE2E2;color:#B91C1C;}
html.ap:not(.gl) .whc.low .whc-qty{background:#FFEDD5;color:#9A3412;}
html.ap:not(.gl) .whc-bar{height:8px;border-radius:4px;overflow:hidden;background:#EEF0F4;}
html.ap:not(.gl) .whc-bar i{border-radius:4px;}
html.ap:not(.gl) .wh-tbtn{border-radius:14px;}
html.ap:not(.gl) .wh-tbtn-primary{background:linear-gradient(150deg,#5B9BFF,#1D5BDB);color:#fff;border:0;box-shadow:0 8px 18px -6px rgba(29,91,219,.55);}
@keyframes a3float{0%,100%{transform:translateY(0)}50%{transform:translateY(-7px)}}

/* --- Долги: фиолетовая карточка с 3D-монетами, карточки с полоской оплаты --- */
html.ap:not(.gl) .dsum{position:relative;overflow:hidden;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px 16px;padding:20px;border:0;border-radius:28px;color:#fff;
  background:linear-gradient(140deg,#8B6CFF 0%,#6D3FE0 50%,#4C1D95 100%);box-shadow:inset 0 1.5px 0 rgba(255,255,255,.35),0 20px 40px -12px rgba(109,63,224,.55);}
html.ap:not(.gl) .dsum::after{content:"";position:absolute;right:16px;top:12px;width:80px;height:80px;background:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%20100%20100%22%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2274%22%20rx%3D%2238%22%20ry%3D%2213%22%20fill%3D%22%23B45309%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2268%22%20rx%3D%2238%22%20ry%3D%2213%22%20fill%3D%22%23F59E0B%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2258%22%20rx%3D%2238%22%20ry%3D%2213%22%20fill%3D%22%23C2410C%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2252%22%20rx%3D%2238%22%20ry%3D%2213%22%20fill%3D%22%23FBBF24%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2242%22%20rx%3D%2238%22%20ry%3D%2213%22%20fill%3D%22%23D97706%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2236%22%20rx%3D%2238%22%20ry%3D%2213%22%20fill%3D%22%23FDE68A%22/%3E%3Cellipse%20cx%3D%2250%22%20cy%3D%2236%22%20rx%3D%2222%22%20ry%3D%227%22%20fill%3D%22none%22%20stroke%3D%22%23F59E0B%22%20stroke-width%3D%223%22/%3E%3C/svg%3E") no-repeat center/contain;
  filter:drop-shadow(0 10px 12px rgba(0,0,0,.25));animation:a3float 4s ease-in-out infinite;pointer-events:none;}
html.ap:not(.gl) .dsum > div{background:transparent!important;border:0!important;box-shadow:none!important;padding:0!important;}
html.ap:not(.gl) .dsum > div:first-child{grid-column:1 / -1;}
html.ap:not(.gl) .dsum .k{color:rgba(255,255,255,.85)!important;font-weight:600;}
html.ap:not(.gl) .dsum .v{color:#fff!important;font-size:22px;font-weight:800;}
html.ap:not(.gl) .dsum > div:first-child .v{font-size:36px;letter-spacing:-.03em;}
html.ap:not(.gl) .dsum .v.ok{color:#A7F3D0!important;}
html.ap:not(.gl) .dtabs{display:inline-flex;gap:4px;background:#E6EAF2;border-radius:16px;padding:4px;}
html.ap:not(.gl) .dtabs button{height:38px;padding:0 16px;border-radius:12px;border:0;background:transparent;font-weight:600;}
html.ap:not(.gl) .dtabs button.on{background:#fff;color:var(--a3-ink);box-shadow:0 4px 12px rgba(15,40,90,.12);}
html.ap:not(.gl) .debt-card{border:0;border-radius:24px;padding:16px;}
html.ap:not(.gl) .dc-owner{font-size:16px;font-weight:700;}
html.ap:not(.gl) .dc-remaining{font-size:19px;font-weight:800;letter-spacing:-.02em;}
html.ap:not(.gl) .dc-due.overdue-text{display:inline-block;margin-top:4px;padding:3px 8px;border-radius:9px;background:#FEE2E2;color:#B91C1C;font-size:12px;font-weight:700;white-space:nowrap;}
html.ap:not(.gl) .dc-prog .bar{height:8px;border-radius:4px;background:#EEF0F4;overflow:hidden;}
html.ap:not(.gl) .dc-prog .bar i{background:linear-gradient(90deg,#5EE0A0,#0E9F6E);border-radius:4px;}
html.ap:not(.gl) .dc-pay-row .badge.active{height:46px;padding:0 18px;border-radius:15px;border:0;color:#fff;font-size:15px;font-weight:700;
  background:linear-gradient(145deg,#5EE0A0,#0E9F6E);box-shadow:inset 0 2px 0 rgba(255,255,255,.4),0 8px 16px -6px rgba(14,159,110,.55);}

/* --- Ещё (телефон): разделы 3D-иконками по группам, как на экране iPhone --- */
@media (max-width:899px){
  html.ap:not(.gl) .more-gh{font-size:14px;font-weight:700;color:var(--a3-2);margin:14px 6px 8px;}
  html.ap:not(.gl) .more-gl{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px 4px;padding:14px 8px;}
  html.ap:not(.gl) .more-item:not(.hidden-in-more){position:relative;display:flex;flex-direction:column;align-items:center;justify-content:flex-start;gap:7px;
    min-height:0;padding:4px 2px;border:0;background:transparent;text-align:center;font-size:12px;}
  html.ap:not(.gl) .more-item::after, html.ap:not(.gl) .more-item::before{display:none!important;}
  html.ap:not(.gl) .more-item .mi-ic{width:56px;height:56px;border-radius:18px;font-size:23px;margin:0;}
  html.ap:not(.gl) .more-item .mi-t{font-size:12px;font-weight:600;line-height:1.2;white-space:normal;color:var(--a3-ink);}
  html.ap:not(.gl) .more-item .mi-chev{display:none;}
  html.ap:not(.gl) .more-item .nav-badge{position:absolute;top:0;right:calc(50% - 34px);margin:0;}
}

/* --- движение: разделы появляются каскадом --- */
@keyframes a3in{from{opacity:0;transform:translate3d(0,16px,0) scale(.985)}to{opacity:1;transform:none}}
html.ap:not(.gl) .gl-enter > *{animation:a3in .5s cubic-bezier(.2,.8,.2,1) both;}
html.ap:not(.gl) .gl-enter > *:nth-child(2){animation-delay:.05s}
html.ap:not(.gl) .gl-enter > *:nth-child(3){animation-delay:.1s}
html.ap:not(.gl) .gl-enter > *:nth-child(n+4){animation-delay:.15s}
@media (prefers-reduced-motion:reduce){
  html.ap .gl-enter > *, html.ap .bb-plus::after{animation:none!important;}
}
html.gl-lite .bb-plus::after, html.gl-lite .gl-enter > *{animation:none!important;}
"""

_side = "\n".join("  %s .side-item[data-tab=%s] i{background-color:%s;}" % (L, k, v) for k, v in _SIDE.items())
CSS = CSS.replace("__TILE__", _TILE).replace("__SIDE__", _side)
