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
