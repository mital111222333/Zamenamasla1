"""
Телеграм-бот + веб-панель системы учёта замены масла — мультитенантная версия.

Бот — общий на все точки:
1. АВТОВЛАДЕЛЕЦ (клиент) — переходит по персональной ссылке, жмёт /start —
   и сразу привязан именно к той точке, что выдала ссылку (это определяется
   по самому токену в ссылке, клиенту ничего указывать не нужно). Дальше —
   меню с историей своих машин и информацией именно о СВОЕЙ точке, плюс
   напоминания о замене масла.
2. ХОЗЯИН ТОЧКИ №1 (ADMIN_TELEGRAM_ID, из переменных окружения) — по-прежнему
   может пользоваться командами /add, /find, /broadcast прямо в Телеграме,
   как раньше. Это ЕДИНСТВЕННАЯ точка, управляемая через бота, — все
   остальные точки (добавленные через платформенную админку) работают
   только через сайт со своим логином/паролем, что и есть их основной способ
   администрирования.

Веб-панель (со входом по логину/паролю для каждой точки + отдельная
админ-панель платформы) поднимается в том же процессе (см. webapp.py).
"""

# Точка, которой управляет старый Telegram-админ (ADMIN_TELEGRAM_ID) —
# всегда id=1, потому что именно на неё указывает миграция базы данных.
LEGACY_ADMIN_SHOP_ID = 1

import os
import urllib.parse
import re
import asyncio
import logging
from datetime import datetime, time as dtime, timedelta, timezone

from telegram import (Update, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton,
                      ReplyKeyboardRemove, MenuButtonWebApp, WebAppInfo)
from telegram.error import Forbidden, RetryAfter
from telegram.ext import (
    Application, CommandHandler, MessageHandler, ContextTypes,
    ConversationHandler, filters, CallbackQueryHandler, TypeHandler
)

import database as db
import widgets
import backup_store
import digest
import winback
import full_export
import points
import webapp
import i18n
import sms

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "ВАШ_ТОКЕН_СЮДА")
ADMIN_TELEGRAM_ID = int(os.environ.get("ADMIN_TELEGRAM_ID", "0"))  # Telegram ID хозяина пункта
BOT_USERNAME = os.environ.get("BOT_USERNAME", "")  # username бота без @, нужен для персональных ссылок

# Информация о пункте замены масла — показывается клиенту по кнопке "О пункте"
SHOP_NAME = os.environ.get("SHOP_NAME", "Пункт замены масла")
SHOP_PHONE = os.environ.get("SHOP_PHONE", "")
SHOP_ADDRESS = os.environ.get("SHOP_ADDRESS", "")
SHOP_HOURS = os.environ.get("SHOP_HOURS", "")
SHOP_LAT = os.environ.get("SHOP_LAT", "")
SHOP_LON = os.environ.get("SHOP_LON", "")

DEFAULT_INTERVAL_MONTHS = 3
SERVICE_TYPES = ["Замена масла", "Замена масла + фильтр", "Полное ТО", "Другое"]

def client_menu(lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[KeyboardButton(i18n.t("menu_history", lang)), KeyboardButton(i18n.t("menu_shop_info", lang))]],
        resize_keyboard=True
    )


def miniapp_url():
    """Адрес мини-приложения клиента. Telegram открывает Mini App только по
    https — без PUBLIC_URL на https кнопки просто не показываем."""
    base = (webapp.PUBLIC_URL or "").rstrip("/")
    return f"{base}/m" if base.startswith("https://") else None


def garage_link(plate=None):
    """«Мой гараж» в Mini App, сразу на нужной машине."""
    url = miniapp_url()
    if url and plate:
        url += f"?car={urllib.parse.quote(db.normalize_plate(plate or ''))}"
    return url


async def set_client_menu(bot, chat_id, lang):
    """Кнопка слева от поля ввода у клиента — «Мой гараж», а не панель точки
    (у кого раньше была панель после /panel — меняем на гараж)."""
    url = miniapp_url()
    if not url:
        return
    try:
        await bot.set_chat_menu_button(chat_id=chat_id, menu_button=MenuButtonWebApp(
            text=i18n.t("menu_btn_garage", lang), web_app=WebAppInfo(url=url)))
    except Exception as e:
        logger.warning(f"Не удалось поставить кнопку «Мой гараж» в чате {chat_id}: {e}")


def app_button(lang: str):
    url = miniapp_url()
    if not url:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(i18n.t("bot_app_btn", lang), web_app=WebAppInfo(url=url))]])


def panel_url(lang: str = "ru"):
    """Веб-панель OilBook (для точек) как Telegram Mini App — только по https."""
    base = (webapp.PUBLIC_URL or "").rstrip("/")
    if not base.startswith("https://"):
        return None
    return f"{base}/tg" + ("?lang=uz" if lang == "uz" else "")


async def panel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/panel (и ссылка t.me/<бот>?start=panel из панели): кнопка, которая
    открывает панель OilBook прямо в Telegram, + та же кнопка в меню чата
    (слева от поля ввода) — только у этого человека, у клиентов всё как было."""
    user = update.effective_user
    lang = "uz" if (user.language_code or "").lower().startswith("uz") else "ru"
    url = panel_url(lang)
    if not url:
        await update.message.reply_text("Панель в Telegram работает только когда PUBLIC_URL начинается с https://")
        return ConversationHandler.END
    markup = InlineKeyboardMarkup([[InlineKeyboardButton(i18n.t("bot_panel_btn", lang), web_app=WebAppInfo(url=url))]])
    await update.message.reply_text(i18n.t("bot_panel_text", lang), reply_markup=markup)
    try:
        await context.bot.set_chat_menu_button(
            chat_id=update.effective_chat.id,
            menu_button=MenuButtonWebApp(text=i18n.t("bot_panel_btn", lang).split(" ", 1)[-1], web_app=WebAppInfo(url=url)))
    except Exception as e:
        logger.warning(f"Не удалось поставить кнопку панели в меню чата {update.effective_chat.id}: {e}")
    return ConversationHandler.END


async def send_app_intro(update: Update, lang: str):
    """Сообщение с кнопкой «Открыть OilBook» — закрепляем его вверху чата,
    чтобы кнопка не уезжала вверх при переписке; и ставим «Мой гараж» в
    кнопку меню слева от поля ввода."""
    await set_client_menu(update.get_bot(), update.effective_chat.id, lang)
    markup = app_button(lang)
    if markup:
        msg = await update.message.reply_text(i18n.t("bot_app_intro", lang), reply_markup=markup)
        try:
            await msg.pin(disable_notification=True)
        except Exception as e:
            logger.info(f"Не удалось закрепить сообщение с гаражом: {e}")


def get_client_lang(telegram_id: int) -> str:
    """Язык клиента = язык его точки (по последней привязке). Если клиент
    ещё не найден — возвращает русский по умолчанию (используется только
    до момента привязки, когда мы ещё не знаем его точку)."""
    client = db.get_client_by_telegram_id(telegram_id)
    if not client:
        return "ru"
    shop = db.get_shop(client["shop_id"])
    return (shop.get("language") if shop else None) or "ru"

# Состояния диалогов админа
(
    ADMIN_PLATE, ADMIN_OWNER_NAME, ADMIN_OWNER_PHONE, ADMIN_CAR_BRAND_MODEL,
    ADMIN_MILEAGE, ADMIN_NEXT_MILEAGE, ADMIN_SERVICE_TYPE, ADMIN_OIL_BRAND, ADMIN_FILTER, ADMIN_COST,
    ADMIN_INTERVAL, ADMIN_NOTES, SEARCH_PLATE, BROADCAST_TEXT,
) = range(14)


def is_admin(update: Update) -> bool:
    return update.effective_user.id == ADMIN_TELEGRAM_ID


def client_link(token: str) -> str:
    if not BOT_USERNAME:
        return "(ссылка недоступна — не задан BOT_USERNAME)"
    return f"https://t.me/{BOT_USERNAME}?start={token}"


def whatsapp_share_url(phone: str, link: str) -> str:
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if digits and not digits.startswith("998") and len(digits) <= 9:
        digits = "998" + digits
    text = f"Здравствуйте! Вот ваша персональная ссылка для напоминаний о замене масла: {link}"
    from urllib.parse import quote
    return f"https://wa.me/{digits}?text={quote(text)}"


def telegram_share_url(link: str) -> str:
    """Открывает у админа встроенное окно 'Переслать' в Telegram, где он сам
    выбирает получателя (например, клиента из своих контактов/чатов) и
    отправляет готовое сообщение со ссылкой в один клик."""
    from urllib.parse import quote
    text = "Ваша персональная ссылка для напоминаний о замене масла:"
    return f"https://t.me/share/url?url={quote(link)}&text={quote(text)}"


# ============ КЛИЕНТ (автовладелец) ============

async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает отправителю его собственный numeric Telegram ID — чтобы
    можно было сверить с тем, что настроено в ADMIN_TELEGRAM_ID на сервере,
    если, например, резервные копии или уведомления уходят не в тот чат."""
    await update.message.reply_text(f"Telegram ID: {update.effective_user.id}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    token = context.args[0] if context.args else None

    if token and token.startswith("reg_"):
        await registration_bind(update, context, token[len("reg_"):])
        return ConversationHandler.END

    if token == "panel":
        return await panel_command(update, context)

    if is_admin(update) and not (token and token.startswith(("sup_", "owner_"))):
        panel_note = f"\n{i18n.t('bot_panel_note', 'ru')} {webapp.PUBLIC_URL}" if webapp.PUBLIC_URL else ""
        await update.message.reply_text(i18n.t("bot_admin_greeting", "ru") + panel_note)
        return ConversationHandler.END

    if token and token.startswith("sup_"):
        sup = db.link_supplier_by_token(user.id, token[len("sup_"):])
        if sup:
            await update.message.reply_text(
                i18n.t("bot_supplier_linked", sup["language"], shop=sup.get("shop_name") or "")
            )
        else:
            await update.message.reply_text(i18n.t("bot_supplier_link_invalid", user_lang(user)))
        return ConversationHandler.END

    if token and token.startswith("owner_"):
        owner_token = token[len("owner_"):]
        shop = db.link_shop_owner_by_token(user.id, owner_token, user.username)
        if shop:
            lang = shop.get("language") or "ru"
            await update.message.reply_text(
                i18n.t("bot_owner_linked", lang, shop=shop.get("shop_name") or shop["username"])
            )
        else:
            await update.message.reply_text(i18n.t("bot_owner_link_invalid", user_lang(user)))
        return ConversationHandler.END

    if token and token.startswith("st_"):
        # QR с наклейки в машине: висит там годами, его видят посторонние —
        # уже привязанную машину он другому Telegram не отдаёт
        token = token[len("st_"):]
        owner = db.get_client_by_token(token)
        if owner and owner.get("telegram_id") and str(owner["telegram_id"]) != str(user.id):
            await update.message.reply_text(i18n.t("bot_sticker_taken", user_lang(user)))
            return ConversationHandler.END

    if token:
        client = db.link_client_by_token(user.id, token, tg_full_name=user.full_name)
        if client:
            shop = db.get_shop(client["shop_id"])
            shop_name = shop["shop_name"] if shop else SHOP_NAME
            lang = (shop.get("language") if shop else None) or "ru"
            cars = db.get_client_cars(client["id"])
            plates = ", ".join(c["plate_number"] for c in cars) or "—"
            await update.message.reply_text(
                i18n.t("bot_client_linked", lang, name=user.first_name or client['full_name'],
                       shop=shop_name, plates=plates),
                reply_markup=client_menu(lang),
            )
            await send_app_intro(update, lang)
            return ConversationHandler.END

    existing = db.get_client_by_telegram_id(user.id)
    if existing:
        lang = get_client_lang(user.id)
        await update.message.reply_text(i18n.t("bot_welcome_back", lang), reply_markup=client_menu(lang))
        await send_app_intro(update, lang)
        return ConversationHandler.END

    # человека ещё не знаем: язык — по его Telegram, а если он не русский и не
    # узбекский — на обоих сразу
    code = (user.language_code or "").lower()
    langs = ("uz",) if code.startswith("uz") else ("ru",) if code.startswith("ru") else ("uz", "ru")
    await update.message.reply_text("\n\n".join(i18n.t("bot_need_link", x) for x in langs))
    return ConversationHandler.END


HISTORY_PER_CAR = 15      # сколько последних записей показываем в чате
TG_TEXT_MAX = 3900        # Telegram не принимает сообщения длиннее 4096 знаков


def _dmy(day) -> str:
    """2026-12-05 → 05.12.2026; пусто, если даты нет."""
    p = str(day or "")[:10].split("-")
    return f"{p[2]}.{p[1]}.{p[0]}" if len(p) == 3 else ""


def _num(v) -> str:
    return f"{int(v):,}".replace(",", " ")


def user_lang(user) -> str:
    """Язык незнакомого человека — по языку его Telegram."""
    return "uz" if (getattr(user, "language_code", None) or "").lower().startswith("uz") else "ru"


def history_entry(h: dict, lang: str) -> str:
    """Одна запись истории для клиента: только то, что известно (раньше пустые
    поля печатались как «None»)."""
    t = lambda k: i18n.t(k, lang)
    title = h.get("service_type") or t("bot_service_default")
    line = f"📅 {_dmy(h.get('change_date'))} — {title}{t('bot_filter_suffix') if h.get('filter_changed') else ''}\n"
    facts = []
    if h.get("oil_brand"):
        facts.append(f"{t('bot_oil_label')} {h['oil_brand']}")
    if h.get("mileage"):
        facts.append(f"{t('bot_mileage_label')} {_num(h['mileage'])} {t('km_unit')}")
    if h.get("cost"):
        facts.append(f"{_num(h['cost'])} {t('currency')}")
    if facts:
        line += "   " + ", ".join(facts) + "\n"
    nxt = " · ".join(x for x in (_dmy(h.get("next_change_date")),
                                 f"{_num(h['next_mileage'])} {t('km_unit')}" if h.get("next_mileage") else "") if x)
    if nxt:
        line += f"   {t('bot_next_change_label')} {nxt}\n"
    if h.get("notes"):
        line += f"   {t('bot_notes_label')} {h['notes']}\n"
    return line


def split_text(head: str, parts: list, limit: int = TG_TEXT_MAX) -> list:
    """Собирает сообщения не длиннее limit: запись целиком в одном сообщении."""
    out, cur = [], head
    for p in parts:
        p = p[:limit - 10]
        if len(cur) + len(p) + 1 > limit:
            out.append(cur)
            cur = ""
        cur += ("\n" if cur else "") + p
    if cur.strip():
        out.append(cur)
    return out


async def client_history_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if is_admin(update):
        return
    user = update.effective_user
    lang = get_client_lang(user.id)
    data = db.get_client_full_history(user.id)
    if not data:
        await update.message.reply_text(i18n.t("bot_no_cars_yet", lang))
        return

    for item in data:
        car = item["car"]
        model = " ".join(x for x in (car["car_brand"], car["car_model"]) if x)
        head = f"🚗 {car['plate_number']}" + (f" — {model}" if model else "") + "\n"
        history = item["history"]
        parts = [history_entry(h, lang) for h in history[:HISTORY_PER_CAR]] or [i18n.t("bot_no_service_records", lang)]
        if len(history) > HISTORY_PER_CAR:
            parts.append(i18n.t("bot_history_more", lang, n=len(history) - HISTORY_PER_CAR))
        for text in split_text(head, parts):
            await update.message.reply_text(text)


async def shop_info_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if is_admin(update):
        return
    client = db.get_client_by_telegram_id(update.effective_user.id)
    shop = db.get_shop(client["shop_id"]) if client else None
    lang = (shop.get("language") if shop else None) or "ru"
    if not shop:
        await update.message.reply_text(i18n.t("bot_shop_not_found", lang))
        return

    await send_shop_info(update.message, shop, lang)


async def send_shop_info(message, shop, lang):
    """Адрес, телефон, часы и точка на карте — по кнопке «О пункте» и по
    кнопке «📍 Точка» под напоминанием."""
    lines = [f"ℹ️ {shop['shop_name'] or SHOP_NAME}"]
    if shop.get("address"):
        lines.append(f"{i18n.t('bot_shop_address_label', lang)} {shop['address']}")
    if shop.get("phone"):
        lines.append(f"{i18n.t('bot_shop_phone_label', lang)} {shop['phone']}")
    if shop.get("hours"):
        lines.append(f"{i18n.t('bot_shop_hours_label', lang)} {shop['hours']}")
    if not (shop.get("address") or shop.get("phone") or (shop.get("lat") and shop.get("lon"))):
        # раньше клиент видел одно название и думал, что бот сломался
        lines.append("")
        lines.append(i18n.t("bot_shop_info_missing", lang))
    await message.reply_text("\n".join(lines))
    if shop.get("lat") and shop.get("lon"):
        try:
            await message.reply_location(latitude=float(shop["lat"]), longitude=float(shop["lon"]))
        except ValueError:
            pass


async def reminder_button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    # changed:<id>[:o|a|oa] — о чём было напоминание (у старых кнопок — моторное масло)
    parts = query.data.split(":")
    action, oil_change_id = parts[0], int(parts[1])
    kinds = parts[2] if len(parts) > 2 and parts[2] in ("o", "a", "oa") else "o"

    ctx = db.get_oil_change_with_context(oil_change_id)
    lang = (ctx.get("language") if ctx else None) or "ru"
    # кнопку может нажать только сам клиент этой записи — иначе подделанным
    # нажатием можно было бы «закрыть» напоминания чужих клиентов
    if not ctx or str(ctx.get("client_telegram_id") or "") != str(query.from_user.id):
        return

    if action == "snooze":
        db.snooze_reminder(oil_change_id, kinds, days=7)
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text(i18n.t("bot_snoozed", lang))
        return
    if action == "shop":
        shop = db.get_shop(ctx["shop_id"])
        if shop:
            await send_shop_info(query.message, shop, lang)
        return

    if "a" in kinds:
        # масло АКПП — отдельно от моторного: «уже поменял» переносит срок,
        # «записался» — если не приедет, напомним снова через 14 дней
        if action == "changed":
            db.mark_atf_changed_elsewhere(oil_change_id)
        elif action == "book":
            db.snooze_reminder(oil_change_id, "a", days=db.FOLLOWUP_INTERVAL_DAYS)
    if action == "changed":
        if "o" in kinds:
            db.mark_already_changed_elsewhere(oil_change_id)
        await query.edit_message_text(i18n.t("bot_thanks_changed", lang))
    elif action == "book":
        if "o" in kinds:
            db.mark_booked(oil_change_id)
        shop_name_for_msg = ctx["shop_name"] if ctx else SHOP_NAME
        await query.edit_message_text(i18n.t("bot_booked_confirm", lang, shop=shop_name_for_msg))
        if ctx and ctx.get("notify_telegram_id"):
            try:
                await context.bot.send_message(
                    chat_id=int(ctx["notify_telegram_id"]),
                    # точке — на её языке (раньше всегда приходило по-русски)
                    text=(
                        i18n.t("bot_booked_notify", lang, plate=ctx['plate_number'], owner=ctx['owner_name'] or "—")
                        + (f"\n{i18n.t('bot_shop_phone_label', lang)} {ctx['owner_phone']}" if ctx['owner_phone'] else "")
                    ),
                )
            except Exception as e:
                logger.error(f"Не удалось уведомить точку о брони: {e}")


# ============ АДМИН: внесение новой замены (форма пошагово) ============

async def add_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return ConversationHandler.END
    await update.message.reply_text("Введите госномер автомобиля:")
    return ADMIN_PLATE


async def add_plate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    plate = db.normalize_plate(update.message.text)
    context.user_data["plate"] = plate

    existing = db.find_car(LEGACY_ADMIN_SHOP_ID, plate)
    if existing:
        context.user_data["existing_car_id"] = existing["id"]
        context.user_data["client_id"] = existing["client_id"]
        last = db.get_last_service(existing["id"])
        hint = f"\n💡 В прошлый раз: {last['service_type']}, масло {last['oil_brand']}" if last else ""
        await update.message.reply_text(
            f"Машина уже есть в базе.{hint}\n\nВведите текущий пробег (км), можно \"-\" если неизвестен:"
        )
        return ADMIN_MILEAGE

    await update.message.reply_text("Новая машина. Введите имя владельца:")
    return ADMIN_OWNER_NAME


async def add_owner_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["owner_name"] = update.message.text.strip()
    await update.message.reply_text("Телефон владельца (или \"-\", если не нужен):")
    return ADMIN_OWNER_PHONE


async def add_owner_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    phone = update.message.text.strip()
    context.user_data["owner_phone"] = None if phone == "-" else phone
    await update.message.reply_text("Марка и модель авто (например: Chevrolet Cobalt):")
    return ADMIN_CAR_BRAND_MODEL


async def add_car_brand_model(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["car_model"] = update.message.text.strip()
    await update.message.reply_text("Введите текущий пробег (км), можно \"-\" если неизвестен:")
    return ADMIN_MILEAGE


async def add_mileage(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if text == "-":
        context.user_data["mileage"] = None
    else:
        try:
            context.user_data["mileage"] = int(text.replace(" ", ""))
        except ValueError:
            await update.message.reply_text("Введите пробег числом, например: 45000 (или \"-\")")
            return ADMIN_MILEAGE
    await update.message.reply_text("При каком пробеге менять масло в следующий раз? Можно \"-\", если не важно:")
    return ADMIN_NEXT_MILEAGE


async def add_next_mileage(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if text == "-":
        context.user_data["next_mileage"] = None
    else:
        try:
            context.user_data["next_mileage"] = int(text.replace(" ", ""))
        except ValueError:
            await update.message.reply_text("Введите пробег числом, например: 55000 (или \"-\")")
            return ADMIN_NEXT_MILEAGE
    types_list = "\n".join(f"{i+1}. {t}" for i, t in enumerate(SERVICE_TYPES))
    await update.message.reply_text(f"Тип услуги — напишите номер или текст:\n{types_list}")
    return ADMIN_SERVICE_TYPE


async def add_service_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if text.isdigit() and 1 <= int(text) <= len(SERVICE_TYPES):
        context.user_data["service_type"] = SERVICE_TYPES[int(text) - 1]
    else:
        context.user_data["service_type"] = text
    await update.message.reply_text("Какое масло залили (марка)? Можно \"-\", если не меняли масло:")
    return ADMIN_OIL_BRAND


async def add_oil_brand(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    context.user_data["oil_brand"] = None if text == "-" else text
    await update.message.reply_text("Меняли фильтр? (да/нет)")
    return ADMIN_FILTER


async def add_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().lower()
    context.user_data["filter_changed"] = text in ("да", "yes", "+", "ha", "ha", "х")
    await update.message.reply_text("Стоимость (сум)? Можно \"-\", если не нужно фиксировать:")
    return ADMIN_COST


async def add_cost(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().replace(" ", "")
    if text == "-":
        context.user_data["cost"] = None
    else:
        try:
            context.user_data["cost"] = int(text)
        except ValueError:
            await update.message.reply_text("Введите сумму числом, например: 150000 (или \"-\")")
            return ADMIN_COST
    await update.message.reply_text(
        f"Через сколько напомнить о следующей замене? Введите число и, если нужно, слово "
        f"«дней» (например: 10 дней). Без слова — по умолчанию считается в месяцах "
        f"(например: {DEFAULT_INTERVAL_MONTHS} — это {DEFAULT_INTERVAL_MONTHS} месяца)."
    )
    return ADMIN_INTERVAL


def parse_interval(text: str):
    """Разбирает ответ вида '10 дней', '3 месяца' или просто '3' (тогда — месяцы).
    Возвращает (значение, единица) или (None, None), если не удалось разобрать."""
    text = text.strip().lower()
    m = re.match(r"^(\d+)\s*(дн\w*|мес\w*)?$", text)
    if not m:
        return None, None
    value = int(m.group(1))
    unit_word = m.group(2) or ""
    unit = "days" if unit_word.startswith("дн") else "months"
    return value, unit


async def add_interval(update: Update, context: ContextTypes.DEFAULT_TYPE):
    value, unit = parse_interval(update.message.text)
    if value is None:
        await update.message.reply_text("Не понял. Введите, например: 3 (месяца) или 10 дней")
        return ADMIN_INTERVAL
    context.user_data["interval_value"] = value
    context.user_data["interval_unit"] = unit
    await update.message.reply_text("Заметки (или напишите \"-\", если нет):")
    return ADMIN_NOTES


async def add_notes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    notes = update.message.text.strip()
    if notes == "-":
        notes = ""
    d = context.user_data

    if "existing_car_id" in d:
        car_id = d["existing_car_id"]
    else:
        client = db.get_or_create_client(LEGACY_ADMIN_SHOP_ID, d["owner_name"], d.get("owner_phone"))
        car_id = db.create_or_update_car(LEGACY_ADMIN_SHOP_ID, d["plate"], client["id"], car_model=d.get("car_model"))

    _, next_date = db.add_oil_change(
        car_id, d.get("mileage"), d.get("service_type", "Замена масла"), d.get("oil_brand"),
        d.get("filter_changed", False), d.get("cost"), d["interval_value"], d.get("interval_unit", "months"), notes,
        next_mileage=d.get("next_mileage")
    )

    car_after, _ = db.get_car_history(LEGACY_ADMIN_SHOP_ID, d["plate"])
    reply_markup = None
    link_line = ""
    if car_after and not car_after["telegram_id"]:
        link = client_link(car_after["link_token"])
        link_line = f"\n\n🔗 Персональная ссылка для клиента:\n{link}"
        buttons = [InlineKeyboardButton("✈️ Отправить в Telegram", url=telegram_share_url(link))]
        if car_after.get("owner_phone"):
            buttons.append(
                InlineKeyboardButton("📲 Отправить в WhatsApp", url=whatsapp_share_url(car_after["owner_phone"], link))
            )
        reply_markup = InlineKeyboardMarkup([buttons])

    await update.message.reply_text(
        f"✅ Запись сохранена!\n\n"
        f"Госномер: {d['plate']}\n"
        f"Услуга: {d.get('service_type', 'Замена масла')}\n"
        f"Следующая замена ориентировочно: {next_date}"
        f"{link_line}",
        reply_markup=reply_markup,
    )
    context.user_data.clear()
    return ConversationHandler.END


# ============ АДМИН: поиск по госномеру ============

async def find_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return ConversationHandler.END
    await update.message.reply_text("Введите госномер для поиска:")
    return SEARCH_PLATE


async def find_result(update: Update, context: ContextTypes.DEFAULT_TYPE):
    plate = update.message.text.strip()
    car, history = db.get_car_history(LEGACY_ADMIN_SHOP_ID, plate)

    if not car:
        await update.message.reply_text("Машина с таким номером не найдена.")
        return ConversationHandler.END

    linked = "✅ привязан к боту" if car["telegram_id"] else "⚠️ ещё не привязан"
    text = (
        f"🚗 {car['plate_number']} — {car['owner_name']}\n"
        f"Модель: {(car['car_brand'] or '')} {(car['car_model'] or '')}\n"
        f"Клиент: {linked}\n\n"
        "📋 Подробная история:\n"
    )
    parts = []
    if not history:
        parts.append("Пока нет записей.")
    else:
        parts += [history_entry(h, "ru") for h in history[:HISTORY_PER_CAR]]

    if not car["telegram_id"]:
        parts.append(f"🔗 Ссылка для привязки клиента:\n{client_link(car['link_token'])}")

    for chunk in split_text(text, parts):
        await update.message.reply_text(chunk)
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("Отменено.")
    return ConversationHandler.END


# ============ АДМИН: рассылка объявления/акции всем клиентам ============

async def broadcast_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return ConversationHandler.END
    count = len(db.get_all_linked_clients(LEGACY_ADMIN_SHOP_ID))
    await update.message.reply_text(
        f"📢 Рассылка всем клиентам (сейчас привязано: {count} чел.)\n\n"
        "Напишите текст объявления/акции одним сообщением (/cancel — отменить):"
    )
    return BROADCAST_TEXT


async def broadcast_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    context.user_data["broadcast_text"] = text
    count = len(db.get_all_linked_clients(LEGACY_ADMIN_SHOP_ID))
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Отправить всем", callback_data="bc_send"),
        InlineKeyboardButton("❌ Отмена", callback_data="bc_cancel"),
    ]])
    await update.message.reply_text(
        f"Предпросмотр сообщения:\n\n{text}\n\n"
        f"Отправить {count} клиентам?",
        reply_markup=keyboard,
    )
    return ConversationHandler.END


async def broadcast_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data == "bc_cancel":
        context.user_data.pop("broadcast_text", None)
        await query.edit_message_text("Рассылка отменена.")
        return
    text = context.user_data.pop("broadcast_text", None)
    if not text:
        await query.edit_message_text("Не нашёл текст рассылки — попробуйте /broadcast заново.")
        return
    await query.edit_message_text("⏳ Отправляю...")
    sent, failed = await send_broadcast_to_all(context, LEGACY_ADMIN_SHOP_ID, text)
    await query.edit_message_text(f"✅ Готово. Доставлено: {sent}, не удалось: {failed}.")


async def send_broadcast_to_all(context: ContextTypes.DEFAULT_TYPE, shop_id: int, text: str, broadcast: dict = None):
    """Шлёт текст всем привязанным клиентам ОДНОЙ конкретной точки (с небольшой
    паузой между сообщениями — лимиты Telegram). broadcast — рассылка с сайта:
    запоминаем, на ком остановились, чтобы после перезапуска сервера
    продолжить, а не начинать с начала."""
    clients = await asyncio.to_thread(db.get_all_linked_clients, shop_id)
    bc = broadcast or {}
    last, sent, failed = bc.get("last_client_id") or 0, bc.get("total_sent") or 0, bc.get("total_failed") or 0
    for c in clients:
        if c["id"] <= last:
            continue
        try:
            try:
                await context.bot.send_message(chat_id=c["telegram_id"], text=f"📢 {text}")
            except RetryAfter as e:
                # Telegram попросил подождать — ждём и повторяем, а не теряем клиента
                pause = e.retry_after.total_seconds() if hasattr(e.retry_after, "total_seconds") else float(e.retry_after)
                await asyncio.sleep(min(pause, 300) + 1)
                await context.bot.send_message(chat_id=c["telegram_id"], text=f"📢 {text}")
            sent += 1
        except Exception as e:
            failed += 1
            logger.warning(f"Рассылка: не удалось отправить клиенту {c['id']}: {e}")
        if bc.get("id"):
            await asyncio.to_thread(db.broadcast_progress, bc["id"], c["id"], sent, failed)
        await asyncio.sleep(0.05)  # ~20 сообщений/сек — с запасом под лимиты Telegram
    return sent, failed


async def process_pending_broadcasts(context: ContextTypes.DEFAULT_TYPE):
    """Проверяет, не создала ли какая-то точка рассылку с сайта (кнопка
    «Отправить всем»), и если да — отправляет её СТРОГО её собственным
    клиентам, определяемым по shop_id самой рассылки."""
    pending = db.get_pending_broadcast()
    if not pending:
        return
    db.mark_broadcast_sending(pending["id"])
    sent, failed = await send_broadcast_to_all(context, pending["shop_id"], pending["message"], broadcast=pending)
    db.mark_broadcast_done(pending["id"], sent, failed)

    shop = db.get_shop(pending["shop_id"])
    notify_id = shop.get("notify_telegram_id") if shop else None
    if notify_id:
        try:
            await context.bot.send_message(
                chat_id=int(notify_id),
                text=i18n.t("bot_broadcast_done", shop.get("language") or "ru", sent=sent, failed=failed)
            )
        except Exception:
            pass


# ============ ПЛАНИРОВЩИК НАПОМИНАНИЙ ============
# Проверка раз в час, но сообщения клиентам и владельцам уходят только
# днём по Ташкенту (раньше проверка шла раз в 6 часов от момента запуска
# сервера, и напоминание могло прийти клиенту в 2–3 часа ночи).
SEND_FROM_HOUR = 9
SEND_TO_HOUR = 20


def _daytime() -> bool:
    return SEND_FROM_HOUR <= datetime.now().hour < SEND_TO_HOUR


async def check_document_reminders(context: ContextTypes.DEFAULT_TYPE):
    """Сроки документов из мини-приложения: напоминаем за 30, 7 и 1 день.
    Каждый рубеж — один раз (отмечается после отправки)."""
    if not _daytime():
        return
    due = await asyncio.to_thread(db.due_client_document_reminders)
    for doc in due:
        await asyncio.sleep(0.05)
        lang = doc.get("lang") or await asyncio.to_thread(db.client_lang_by_telegram, doc["telegram_id"])
        name = doc["title"] if doc["kind"] == "other" and doc.get("title") else i18n.t(f"ma_doc_{doc['kind']}", lang)
        plate = f" ({doc['plate']})" if doc.get("plate") else ""
        date = "{2}.{1}.{0}".format(*doc["expires_on"].split("-"))
        key = "bot_doc_reminder_today" if doc["days_left"] <= 0 else "bot_doc_reminder"
        text = i18n.t(key, lang, doc=name, plate=plate, date=date, days=doc["days_left"])
        try:
            await context.bot.send_message(chat_id=doc["telegram_id"], text=text, reply_markup=app_button(lang))
        except Forbidden:
            pass  # клиент остановил бота — не пытаемся каждый час заново
        except Exception as e:
            logger.error(f"Не удалось отправить напоминание о документе {doc['id']}: {e}")
            continue
        await asyncio.to_thread(db.mark_client_document_notified, doc["id"], doc["stage"])


async def check_and_send_reminders(context: ContextTypes.DEFAULT_TYPE):
    if not _daytime():
        return
    due = await asyncio.to_thread(db.get_due_reminders)
    sms_creds = {}  # пароль Eskiz хранится зашифрованным — расшифровываем один раз на точку
    for item in due:
        await asyncio.sleep(0.05)  # не упираться в лимиты Telegram
        try:
            await _send_one_reminder(context, item, sms_creds)
        except Exception as e:
            # одна «кривая» запись не должна останавливать напоминания всем остальным
            logger.exception(f"Ошибка напоминания {item.get('id')}: {e}")


def _nudge_sent(item):
    """Напоминание дошло — в журнал «Возврат клиентов» (winback.py)."""
    winback.log_nudge(item.get("shop_id"), item.get("car_id"), "remind", item.get("id"))


async def _send_one_reminder(context, item, sms_creds):
    due_oil, due_atf = item.get("due_oil", True), item.get("due_atf", False)
    # о чём напоминаем: моторное масло, масло АКПП или оба — одним сообщением
    kinds = ("o" if due_oil else "") + ("a" if due_atf else "")
    is_followup = (item["reminder_count"] > 0) if due_oil else ((item.get("atf_reminder_count") or 0) > 0)
    lang = item.get("language") or "ru"
    shop_name = item.get('shop_name') or SHOP_NAME
    what = i18n.t({"o": "rem_what_oil", "a": "rem_what_atf", "oa": "rem_what_both"}[kinds], lang)

    def mark(item=item, due_oil=due_oil, due_atf=due_atf):
        db.mark_reminder_sent(item["id"], oil=due_oil, atf=due_atf)

    if item.get("telegram_id"):
        rows = [
            [
                InlineKeyboardButton(i18n.t("btn_book", lang), callback_data=f"book:{item['id']}:{kinds}"),
                InlineKeyboardButton(i18n.t("btn_changed", lang), callback_data=f"changed:{item['id']}:{kinds}"),
            ],
            [
                InlineKeyboardButton(i18n.t("btn_snooze", lang), callback_data=f"snooze:{item['id']}:{kinds}"),
                InlineKeyboardButton(i18n.t("btn_shop", lang), callback_data=f"shop:{item['id']}:{kinds}"),
            ],
        ]
        garage = garage_link(item["plate_number"])
        if garage:
            # кнопка открывает «Мой гараж» сразу на этой машине
            rows.append([InlineKeyboardButton(i18n.t("btn_open_garage", lang), web_app=WebAppInfo(url=garage))])
        keyboard = InlineKeyboardMarkup(rows)
        if kinds != "o":
            key = "bot_reminder_any_followup" if is_followup else "bot_reminder_any_first"
            text = i18n.t(key, lang, plate=item['plate_number'], what=what, shop=shop_name)
        elif is_followup:
            text = i18n.t("bot_reminder_followup", lang, plate=item['plate_number'], shop=shop_name)
        else:
            service = item.get('service_type') or i18n.t("history_service_fallback", lang)
            text = i18n.t("bot_reminder_first", lang, plate=item['plate_number'], service=service, shop=shop_name)
        # сначала — интерактивная карточка (Bot API 10.4); не принял Telegram —
        # обычное сообщение с кнопками, как раньше
        sent, _err = await asyncio.to_thread(
            widgets.send_reminder_widget, BOT_TOKEN, item["telegram_id"], lang,
            widgets.reminder_data(item, db.reminder_card(item), kinds), text, garage_link(item["plate_number"]))
        if sent:
            mark()
            _nudge_sent(item)
            return
        text += reminder_card_text(item, lang)
        try:
            await context.bot.send_message(chat_id=item["telegram_id"], text=text, reply_markup=keyboard)
            mark()
            _nudge_sent(item)
            return
        except Forbidden:
            # клиент остановил бота: у точки включены SMS — напомним по SMS, иначе
            # отмечаем, чтобы попытка не повторялась каждый час
            if not (item.get("sms_enabled") and item.get("owner_phone")):
                mark()
                return
        except Exception as e:
            logger.error(f"Не удалось отправить напоминание {item['id']}: {e}")
            return

    if item.get("sms_enabled") and item.get("owner_phone"):
        if kinds != "o":
            text = i18n.t("sms_reminder_any", lang, plate=item['plate_number'], what=what, shop=shop_name)
        else:
            key = "sms_reminder_followup" if is_followup else "sms_reminder_first"
            text = i18n.t(key, lang, plate=item['plate_number'], shop=shop_name)
        if item["shop_id"] not in sms_creds:
            sms_creds[item["shop_id"]] = db.get_shop_eskiz_credentials(item["shop_id"])
        eskiz_email, eskiz_password = sms_creds[item["shop_id"]]
        # отправка SMS — обычный сетевой запрос; в отдельном потоке, чтобы бот
        # в это время продолжал отвечать клиентам
        ok, err = await asyncio.to_thread(
            sms.send_sms, item["shop_id"], eskiz_email, eskiz_password, item["owner_phone"], text
        )
        if ok:
            mark()
            _nudge_sent(item)
        else:
            logger.warning(f"Не удалось отправить SMS-напоминание {item['id']}: {err}")
    # иначе — ни Telegram, ни SMS недоступны для этого клиента, пропускаем
    # (не отмечаем как отправленное — вдруг клиент привяжет Telegram позже)


async def widget_query_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Нажатие внутри карточки-напоминания (update «widget_query» из Bot API
    10.4 — python-telegram-bot 21 кладёт его в api_kwargs). Делаем то же, что
    кнопки под обычным напоминанием, и меняем карточку на «готово»."""
    q = (getattr(update, "api_kwargs", None) or {}).get("widget_query")
    if not isinstance(q, dict):
        return
    qid = q.get("id")
    uid = (q.get("from") or {}).get("id")
    chat_id = (q.get("chat") or {}).get("id") or uid
    message_id = q.get("message_id")
    parts = str(q.get("data") or "").split(":")
    try:
        action, oc_id = parts[0], int(parts[1])
    except (IndexError, ValueError):
        await asyncio.to_thread(widgets.answer_query, BOT_TOKEN, qid)
        return
    kinds = parts[2] if len(parts) > 2 and parts[2] in ("o", "a", "oa") else "o"
    demo = len(parts) > 3 and parts[3] == "d"
    item = await asyncio.to_thread(db.reminder_item, oc_id)
    # нажать может только сам клиент этой записи
    if action not in ("book", "changed", "snooze") or not item or str(item.get("telegram_id") or "") != str(uid):
        await asyncio.to_thread(widgets.answer_query, BOT_TOKEN, qid)
        return
    lang = item.get("language") or "ru"
    card = db.reminder_card(item)    # карточку собираем ДО изменения сроков
    if not demo:
        if "a" in kinds and action == "changed":
            db.mark_atf_changed_elsewhere(oc_id)
        elif "a" in kinds and action == "book":
            db.snooze_reminder(oc_id, "a", days=db.FOLLOWUP_INTERVAL_DAYS)
        if action == "changed" and "o" in kinds:
            db.mark_already_changed_elsewhere(oc_id)
        elif action == "book":
            if "o" in kinds:
                db.mark_booked(oc_id)
            if item.get("notify_telegram_id"):
                try:
                    await context.bot.send_message(
                        chat_id=int(item["notify_telegram_id"]),
                        text=i18n.t("bot_booked_notify", lang, plate=item["plate_number"], owner=item.get("owner_name") or "—")
                        + (f"\n{i18n.t('bot_shop_phone_label', lang)} {item['owner_phone']}" if item.get("owner_phone") else ""))
                except Exception as e:
                    logger.warning(f"Не удалось уведомить точку о записи из карточки: {e}")
        elif action == "snooze":
            db.snooze_reminder(oc_id, kinds, days=7)
    await asyncio.to_thread(widgets.answer_query, BOT_TOKEN, qid, "ok")
    data = widgets.reminder_data(item, card, kinds, demo=demo)
    data["st"] = action
    if chat_id and message_id:
        ok, err = await asyncio.to_thread(widgets.set_state, BOT_TOKEN, chat_id, message_id, data)
        if not ok:
            logger.warning(f"Карточка-напоминание не обновлена: {err}")


async def demo_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/demo — пример карточки-напоминания по своей машине. Нажатия в примере
    только меняют вид карточки: запись не трогается, точке ничего не уходит."""
    user = update.effective_user
    lang = get_client_lang(user.id)
    oc_id = await asyncio.to_thread(db.latest_client_change, user.id)
    item = oc_id and await asyncio.to_thread(db.reminder_item, oc_id)
    if not item:
        await update.message.reply_text(i18n.t("bot_demo_no_car", lang))
        return
    caption = i18n.t("bot_demo_caption", lang, plate=item["plate_number"])
    sent, err = await asyncio.to_thread(
        widgets.send_reminder_widget, BOT_TOKEN, user.id, lang,
        widgets.reminder_data(item, db.reminder_card(item), "o", demo=True), caption, garage_link(item["plate_number"]))
    if not sent:
        await update.message.reply_text(i18n.t("bot_demo_failed", lang, err=err or "—"))


def _fmt_km(n):
    return f"{int(n):,}".replace(",", " ")


def reminder_card_text(item, lang):
    """Карточка под текстом напоминания: машина, полоса срока, прошлая
    замена, что заливали и примерный пробег сейчас."""
    card = db.reminder_card(item)
    km = i18n.t("km_unit", lang)
    car = " ".join(x for x in (item.get("car_brand"), item.get("car_model")) if x)
    lines = ["", "━━━━━━━━━━━━", f"🚗 {car + ' · ' if car else ''}{item.get('plate_number') or ''}"]
    if card["ratio"] is not None:
        r = max(0.0, card["ratio"])
        filled = min(10, max(1, round(r * 10)))
        lines.append("▰" * filled + "▱" * (10 - filled) + f"  {min(100, round(r * 100))}%")
    if card["last_date"]:
        y, m, d = (str(card["last_date"])[:10].split("-") + ["", ""])[:3]
        last = f"{d}.{m}.{y}" if d else str(card["last_date"])
        if card["last_mileage"]:
            last += f" · {_fmt_km(card['last_mileage'])} {km}"
        lines.append(f"🛢 {i18n.t('rem_card_last', lang)}: {last}")
    if card["oil"]:
        lines.append(f"🧴 {i18n.t('rem_card_oil', lang)}: {card['oil']}")

    def _due(date_s, km_v):
        parts = []
        if date_s:
            y, m, d = (str(date_s)[:10].split("-") + ["", ""])[:3]
            parts.append(f"{d}.{m}.{y}" if d else str(date_s))
        if km_v:
            parts.append(f"{_fmt_km(km_v)} {km}")
        return " · ".join(parts)
    # когда менять: и по дате, и по пробегу — моторное масло и АКПП
    oil_due = _due(card["next_date"], card["next_mileage"])
    if oil_due:
        lines.append(f"🛢 {i18n.t('rem_card_due_oil', lang)}: {oil_due}")
    atf_due = _due(card["atf_next_date"], card["atf_next_mileage"])
    if atf_due:
        lines.append(f"⚙️ {i18n.t('rem_card_due_atf', lang)}: {atf_due}")
    if card["est_km"]:
        lines.append(f"📍 {i18n.t('rem_card_now', lang)}: ≈ {_fmt_km(card['est_km'])} {km}")
    return "\n".join(lines)


async def check_and_send_installment_reminders(context: ContextTypes.DEFAULT_TYPE):
    """Напоминания о платежах по рассрочке: клиенту (если привязан к боту)
    И владельцу/мастеру точки — в день платежа, потом раз в 3 дня, пока не
    оплатят. Если клиент не получил (не привязан или остановил бота) —
    мастеру пишем «напомните сами»."""
    if not _daytime():
        return
    due = await asyncio.to_thread(db.get_due_installment_reminders)
    fmt = lambda n: f"{int(n or 0):,}".replace(",", " ")
    for plan in due:
        await asyncio.sleep(0.05)
        try:
            lang = plan.get("language") or "ru"
            shop_name = plan.get("shop_name") or SHOP_NAME
            remaining = plan["remaining"]
            # продажа без машины — в базе она лежит на служебной карточке «#SALE»
            car_name = i18n.t("ws_title", lang) if plan["plate_number"] == db.WALKIN_PLATE else plan["plate_number"]
            # последний платёж бывает меньше обычного — не просим больше остатка
            amount = min(plan["installment_amount"] or remaining, remaining)
            client_ok = False
            owner_ok = False

            if plan.get("telegram_id"):
                text = i18n.t("debt_reminder_client", lang, plate=plan["plate_number"], shop=shop_name,
                              amount=fmt(amount), remaining=fmt(remaining))
                try:
                    await context.bot.send_message(chat_id=plan["telegram_id"], text=text)
                    client_ok = True
                    await asyncio.to_thread(winback.log_nudge, plan.get("shop_id"), plan.get("car_id"), "debt")
                except Exception as e:
                    logger.warning(f"Напоминание о рассрочке {plan['id']} клиенту не дошло: {e}")

            if plan.get("notify_telegram_id"):
                key = "debt_reminder_owner_sent" if client_ok else "debt_reminder_owner"
                text = i18n.t(key, lang, plate=car_name, amount=fmt(amount), remaining=fmt(remaining),
                              owner=plan.get("owner_name") or "—", phone=plan.get("owner_phone") or "—",
                              date="{2}.{1}.{0}".format(*plan["next_due_date"].split("-")))
                try:
                    await context.bot.send_message(chat_id=int(plan["notify_telegram_id"]), text=text)
                    owner_ok = True
                except Exception as e:
                    logger.warning(f"Напоминание о рассрочке {plan['id']} точке не дошло: {e}")

            if client_ok or owner_ok:
                await asyncio.to_thread(db.mark_installment_reminded, plan["id"])
            # иначе — никому не дошло, попробуем через час
        except Exception as e:
            # одна «кривая» запись не должна останавливать напоминания всем остальным
            logger.exception(f"Ошибка напоминания о рассрочке {plan.get('id')}: {e}")


async def check_supplier_debts(context: ContextTypes.DEFAULT_TYPE):
    """Просроченный долг поставщику — напоминание владельцу точки (не чаще
    раза в 3 дня по каждому поставщику)."""
    if not _daytime():
        return
    fmt = lambda n: f"{int(n):,}".replace(",", " ")
    import supplier_ledger as sl
    for sup in sl.upcoming():   # платёж по графику сегодня или завтра
        lang, d = sup.get("language") or "ru", sup["debt"]
        due = d["next_due"]
        unit = "" if d["cur"] == "USD" else " " + i18n.t("currency", lang)
        text = i18n.t("bot_supplier_plan", lang, supplier=sup["name"], date=f"{due['date'][8:10]}.{due['date'][5:7]}.{due['date'][:4]}",
                      amount=sl.money(due["cur_amount"], d["cur"]) + unit, balance=sl.money(d["cur_balance"], d["cur"]) + unit)
        try:
            await context.bot.send_message(chat_id=sup["notify_telegram_id"], text=text)
            sl.mark_upcoming(sup["id"], due["date"])
        except Forbidden:
            sl.mark_upcoming(sup["id"], due["date"])
        except Exception as e:
            logger.error(f"Не удалось напомнить о платеже поставщику {sup['id']}: {e}")
    for sup in db.get_overdue_supplier_debts():
        lang, d = sup.get("language") or "ru", sup["debt"]
        if d["cur"] == "USD":
            text = i18n.t("bot_supplier_debt_usd", lang, supplier=sup["name"], overdue=sl.money(d["cur_overdue"], "USD"),
                          balance=sl.money(d["cur_balance"], "USD"))
        else:
            text = i18n.t("bot_supplier_debt", lang, supplier=sup["name"], overdue=fmt(d["overdue"]), balance=fmt(d["balance"]))
        try:
            await context.bot.send_message(chat_id=sup["notify_telegram_id"], text=text)
            db.mark_supplier_debt_reminded(sup["id"])
        except Forbidden:
            db.mark_supplier_debt_reminded(sup["id"])  # владелец остановил бота
        except Exception as e:
            logger.error(f"Не удалось напомнить о долге поставщику {sup['id']}: {e}")


# ============ ЕЖЕДНЕВНАЯ СВОДКА ВЛАДЕЛЬЦУ (8:00 и 22:00) ============
# Узбекистан живёт по UTC+5 без перехода на летнее время
DIGEST_TZ = timezone(timedelta(hours=5))


async def send_digests(context: ContextTypes.DEFAULT_TYPE):
    """Утренняя (data='morning') или вечерняя сводка всем точкам; текст и
    советы собирает digest.py, на языке точки."""
    kind = context.job.data
    shops = await asyncio.to_thread(db.digest_shops)
    sent = 0
    for shop in shops:
        try:
            text = await asyncio.to_thread(digest.build, shop, kind)
        except Exception as e:
            logger.error(f"Сводка для точки {shop['id']} не собрана: {e}")
            continue
        if not text:
            continue
        lang = shop.get("language") if shop.get("language") in digest.TEXT else "ru"
        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(
            digest.TEXT[lang]["off_btn"], callback_data=f"digest:off:{shop['id']}")]])
        try:
            await context.bot.send_message(chat_id=int(shop["notify_telegram_id"]), text=text, reply_markup=keyboard)
            sent += 1
        except Forbidden:
            pass  # владелец остановил бота
        except Exception as e:
            logger.warning(f"Сводка для точки {shop['id']} не отправлена: {e}")
        await asyncio.sleep(0.05)
    logger.info(f"Сводка ({kind}) отправлена: {sent} из {len(shops)} точек")


# ============ «OilBook вам вернул»: авто-возврат и отчёт 1-го числа ============

async def send_winbacks(context: ContextTypes.DEFAULT_TYPE):
    """11:00 по Ташкенту: пропавшим клиентам (срок замены прошёл 30/60/120 дней
    назад, визита нет) бот пишет от имени точки. Кто и когда — решает winback.py."""
    items = await asyncio.to_thread(winback.due_winbacks)
    sent = 0
    for it in items:
        lang = it["lang"] if it["lang"] in winback.TEXT else "ru"
        L = winback.TEXT[lang]
        rows = [[InlineKeyboardButton(L["book"], callback_data=f"book:{it['oc_id']}:o"),
                 InlineKeyboardButton(L["changed"], callback_data=f"changed:{it['oc_id']}:o")]]
        garage = garage_link(it["plate"])
        if garage:
            rows.append([InlineKeyboardButton(i18n.t("btn_open_garage", lang), web_app=WebAppInfo(url=garage))])
        try:
            await context.bot.send_message(chat_id=it["telegram_id"], text=winback.client_text(it),
                                           reply_markup=InlineKeyboardMarkup(rows))
            await asyncio.to_thread(winback.log_nudge, it["shop_id"], it["car_id"], f"winback{it['step']}", it["oc_id"],
                                    it.get("discount"))
            sent += 1
        except Forbidden:
            # клиент остановил бота — шаг больше не повторяем
            await asyncio.to_thread(winback.log_nudge, it["shop_id"], it["car_id"], f"failed{it['step']}", it["oc_id"])
        except Exception as e:
            logger.warning(f"Авто-возврат {it['oc_id']} не отправлен: {e}")
        await asyncio.sleep(0.05)
    if items:
        logger.info(f"Авто-возврат: отправлено {sent} из {len(items)}")


# ============ Карта точек и отзывы: «Оцените обслуживание» (points.py) ============

def _rate_link(oc_id):
    url = miniapp_url()
    return f"{url}?oc={int(oc_id)}" if url else None


def _review_keyboard(oc_id, lang):
    rows = [[InlineKeyboardButton(f"{n}⭐", callback_data=f"rv:{int(oc_id)}:{n}") for n in range(1, 6)]]
    link = _rate_link(oc_id)
    if link:
        rows.append([InlineKeyboardButton(i18n.t("bot_rv_more", lang), web_app=WebAppInfo(url=link))])
    return InlineKeyboardMarkup(rows)


async def send_review_asks(context: ContextTypes.DEFAULT_TYPE):
    """Каждые 10 минут: через час после замены — «Оцените обслуживание»
    (один раз на визит). Ночью не пишем: только 9:00–21:00 по Ташкенту."""
    hour = datetime.now(DIGEST_TZ).hour
    if not 9 <= hour < 21:
        return
    items = await asyncio.to_thread(points.due_asks)
    for it in items:
        lang = it["lang"] if it["lang"] in ("ru", "uz") else "ru"
        try:
            await context.bot.send_message(chat_id=it["telegram_id"],
                                           text=i18n.t("bot_rv_ask", lang, shop=it["shop_name"] or "", plate=it["plate"]),
                                           reply_markup=_review_keyboard(it["oc_id"], lang))
        except Forbidden:
            pass  # клиент остановил бота — больше не спрашиваем
        except Exception as e:
            logger.warning(f"Просьба оценить визит {it['oc_id']} не отправлена: {e}")
            continue
        await asyncio.to_thread(points.mark_asked, it["oc_id"], it["telegram_id"])
        await asyncio.sleep(0.05)


async def review_button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Звёзды под сообщением «Оцените обслуживание»: сохраняем оценку сразу,
    дальше — кнопка «Добавить пару слов» (метки и комментарий в «Мой гараж»)."""
    query = update.callback_query
    try:
        _, oc, n = query.data.split(":")
        oc_id, rating = int(oc), int(n)
    except (ValueError, AttributeError):
        await query.answer()
        return
    lang = await asyncio.to_thread(db.client_lang_by_telegram, query.from_user.id)
    res = await asyncio.to_thread(points.save_review, query.from_user.id, oc_id, rating)
    if not res.get("ok"):
        await query.answer(i18n.t("bot_rv_late" if res.get("error") == "too_late" else "bot_rv_fail", lang), show_alert=True)
        return
    await query.answer("⭐" * rating)
    await asyncio.to_thread(webapp_notify_low, res)
    text = i18n.t("bot_rv_thanks_low" if rating <= 3 else "bot_rv_thanks", lang, stars="⭐" * rating)
    link = _rate_link(oc_id)
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(i18n.t("bot_rv_words", lang), web_app=WebAppInfo(url=link))]]) if link else None
    try:
        await query.edit_message_text(text, reply_markup=kb)
    except Exception:
        pass


def webapp_notify_low(res):
    import points_routes
    points_routes.notify_low(res)


def _returned_keyboard(lang):
    base = (webapp.PUBLIC_URL or "").rstrip("/")
    if not base.startswith("https://"):
        return None
    L = winback.TEXT.get(lang) or winback.TEXT["ru"]
    return InlineKeyboardMarkup([[InlineKeyboardButton(L["r_btn"], url=f"{base}/?tab=returned")]])


async def send_returned_reports(context: ContextTypes.DEFAULT_TYPE):
    """9:00 по Ташкенту 1-го числа: владельцу — «OilBook вам вернул» за прошлый месяц."""
    if datetime.now(DIGEST_TZ).day != 1:
        return
    shops, ym = await asyncio.to_thread(winback.report_shops)
    for shop in shops:
        try:
            text = await asyncio.to_thread(winback.owner_report_text, shop, ym)
            lang = shop.get("language") if shop.get("language") in winback.TEXT else "ru"
            await context.bot.send_message(chat_id=int(shop["notify_telegram_id"]), text=text,
                                           reply_markup=_returned_keyboard(lang))
            await asyncio.to_thread(winback.mark_report_sent, shop["id"], ym)
        except Forbidden:
            await asyncio.to_thread(winback.mark_report_sent, shop["id"], ym)
        except Exception as e:
            logger.warning(f"Отчёт «OilBook вернул» для точки {shop['id']} не отправлен: {e}")
        await asyncio.sleep(0.05)


# ============ ПОЛНЫЙ АРХИВ ДАННЫХ ВЛАДЕЛЬЦУ (full_export.py) ============

async def send_full_archives(context: ContextTypes.DEFAULT_TYPE):
    """Архив всех данных точки — владельцу в Telegram. data='daily': ночью
    (3:00), без звука, кроме понедельника; data='weekly': понедельник 9:30,
    со звуком и итогами недели — и тем, у кого «каждый день», и тем, у кого
    «раз в неделю». Данные с прошлой отправки не менялись — не шлём.
    Архив собирается в памяти по одной точке, на диск не пишется."""
    kind = context.job.data
    monday = datetime.now(DIGEST_TZ).weekday() == 0
    if (kind == "daily" and monday) or (kind == "weekly" and not monday):
        return
    shops = await asyncio.to_thread(full_export.due_shops, kind)
    base = (webapp.PUBLIC_URL or "").rstrip("/")
    sent = skipped = failed = 0
    for shop in shops:
        lang = shop.get("language") if shop.get("language") in full_export.TEXT else "ru"
        try:
            arch = await asyncio.to_thread(full_export.build_archive, shop, lang)
        except Exception as e:
            failed += 1
            logger.error(f"Архив для точки {shop['id']} не собран: {e}")
            continue
        if arch["hash"] == (shop.get("backup_hash") or ""):
            skipped += 1
            continue
        markup = None
        if base.startswith("https://"):
            markup = InlineKeyboardMarkup([[InlineKeyboardButton(
                full_export.texts(lang)["btn_settings"], url=f"{base}/?tab=export")]])
        try:
            await context.bot.send_document(
                chat_id=int(shop["notify_telegram_id"]), document=arch["bytes"], filename=arch["filename"],
                caption=full_export.caption(shop, arch, kind, lang), reply_markup=markup,
                disable_notification=(kind == "daily"), read_timeout=120, write_timeout=120)
            await asyncio.to_thread(full_export.mark_sent, shop["id"], arch["hash"])
            sent += 1
        except Forbidden:
            skipped += 1  # владелец остановил бота
        except Exception as e:
            failed += 1
            logger.warning(f"Архив для точки {shop['id']} не отправлен: {e}")
        del arch
        await asyncio.sleep(0.5)
    logger.info(f"Архивы данных ({kind}): отправлено {sent}, без изменений/недоступно {skipped}, "
                f"ошибок {failed}, всего точек {len(shops)}")
    if failed and ADMIN_TELEGRAM_ID:
        try:
            await context.bot.send_message(
                chat_id=ADMIN_TELEGRAM_ID,
                text=f"⚠️ Архивы данных точкам ({kind}): ошибок {failed} из {len(shops)}. Подробности — в логах Render.")
        except Exception:
            pass


async def digest_off_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Кнопка «Не присылать сводки» — отключить может только чат самой точки."""
    query = update.callback_query
    try:
        shop_id = int(query.data.split(":")[2])
    except (IndexError, ValueError):
        await query.answer()
        return
    shop = db.get_shop(shop_id)
    if not shop or str(shop.get("notify_telegram_id") or "") != str(query.message.chat_id):
        await query.answer()
        return
    await asyncio.to_thread(db.set_digest_off, shop_id, True)
    lang = shop.get("language") if shop.get("language") in digest.TEXT else "ru"
    await query.answer(digest.TEXT[lang]["off_done"], show_alert=True)
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass


async def digest_on_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/svodka — снова включить сводки для точек, чьи уведомления идут в этот чат."""
    shops = await asyncio.to_thread(db.shops_by_notify_chat, update.effective_chat.id)
    lang = (shops[0].get("language") if shops else None) or "ru"
    T = digest.TEXT.get(lang) or digest.TEXT["ru"]
    if not shops:
        await update.message.reply_text(T["on_none"])
        return
    for s in shops:
        await asyncio.to_thread(db.set_digest_off, s["id"], False)
    await update.message.reply_text(T["on_done"])


async def sub_payment_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Кнопки ✅/❌ под чеком об оплате подписки — нажимать может только
    администратор платформы (ADMIN_TELEGRAM_ID)."""
    query = update.callback_query
    if not ADMIN_TELEGRAM_ID or query.from_user.id != ADMIN_TELEGRAM_ID:
        await query.answer("Недоступно", show_alert=True)
        return
    try:
        _, action, pid = query.data.split(":")
        pid = int(pid)
    except ValueError:
        await query.answer()
        return
    p = await asyncio.to_thread(webapp.sub_decide, pid, action == "ok")
    if not p:
        await query.answer("Этот чек уже обработан", show_alert=True)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        return
    if action == "ok":
        await query.answer(f"Подтверждено — до {webapp._fmt_day(p.get('new_until'))}")
    else:
        await query.answer("Чек отклонён")


# ============ САМОСТОЯТЕЛЬНАЯ РЕГИСТРАЦИЯ ТОЧКИ ============
# Владелец заполнил форму на сайте → пришёл сюда по ссылке (или прислал
# 8-значный код) → делится своим номером → отправляет локацию точки →
# заявка уходит администратору.

def _register_url(lang: str = "ru") -> str:
    base = (webapp.PUBLIC_URL.rstrip("/") + "/register") if webapp.PUBLIC_URL else "/register"
    return base + ("?lang=uz" if lang == "uz" else "")


async def registration_bind(update: Update, context: ContextTypes.DEFAULT_TYPE, code: str):
    user = update.effective_user
    if ADMIN_TELEGRAM_ID and user.id == ADMIN_TELEGRAM_ID:
        await update.message.reply_text(i18n.t("reg_bot_admin_self", "ru"))
        return
    r = await asyncio.to_thread(db.reg_bind_telegram, code, user.id, user.username, user.full_name)
    lang = ((r.get("req") or {}).get("language")) or "ru"
    if not r["ok"]:
        key = "reg_bot_tg_used" if r["error"] == "tg_used" else "reg_bot_invalid"
        await update.message.reply_text(i18n.t(key, lang, link=_register_url(lang)))
        return
    kb = ReplyKeyboardMarkup([[KeyboardButton(i18n.t("reg_bot_share_btn", lang), request_contact=True)]],
                             resize_keyboard=True, one_time_keyboard=True)
    await update.message.reply_text(i18n.t("reg_bot_share", lang, shop=r["req"]["shop_name"]), reply_markup=kb)


async def registration_code_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Запасной путь: ссылка не открылась — человек прислал код с сайта."""
    await registration_bind(update, context, (update.message.text or "").strip())


async def registration_contact(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    contact = update.message.contact
    if not contact:
        return
    if contact.user_id != user.id:
        await update.message.reply_text(i18n.t("reg_bot_not_own", "ru"))
        return
    r = await asyncio.to_thread(db.reg_set_contact, user.id, contact.phone_number)
    if not r["ok"] and r["error"] == "no_request":
        return  # номер прислали не в рамках регистрации — молча пропускаем
    lang = ((r.get("req") or {}).get("language")) or "ru"
    if not r["ok"]:
        key = "reg_bot_phone_used" if r["error"] == "phone_used" else "reg_bot_tg_used"
        await update.message.reply_text(i18n.t(key, lang), reply_markup=ReplyKeyboardRemove())
        return
    # Номер подтверждён — это последний обязательный шаг: точка подключается
    # сразу (форма + Telegram + свой номер). Локацию просим уже после, по желанию.
    if not await _reg_auto_connect(update, r["req"], lang):
        return
    kb = ReplyKeyboardMarkup([[KeyboardButton(i18n.t("reg_bot_location_btn", lang), request_location=True)]],
                             resize_keyboard=True, one_time_keyboard=True)
    await update.message.reply_text(i18n.t("reg_bot_location_later", lang), reply_markup=kb)


async def _reg_auto_connect(update: Update, req: dict, lang: str) -> bool:
    """Создаёт точку по подтверждённой заявке; логин, пароль и ссылку входа
    reg_decide присылает человеку сам. False — не вышло, заявка ждёт администратора."""
    try:
        await asyncio.to_thread(webapp.reg_notify_admin, req, True)
    except Exception as e:
        logger.error(f"Не удалось уведомить администратора о заявке {req['id']}: {e}")
    dec = await asyncio.to_thread(webapp.reg_decide, req["id"], True, True)
    if not dec.get("ok"):
        # например, логин успел занять кто-то другой — заявка остаётся на ручное решение
        await update.message.reply_text(i18n.t("reg_bot_sent", lang), reply_markup=ReplyKeyboardRemove())
        logger.error(f"Автоподключение заявки {req['id']} не удалось: {dec.get('error')}")
        return False
    return True


async def registration_location(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Локация точки — кнопкой (где человек сейчас) или через 📎 → Геопозиция.
    Обычно приходит уже после подключения (по желанию) и пишется в точку."""
    msg = update.message
    loc = msg.location if msg else None
    if not loc:
        return
    user = update.effective_user
    r = await asyncio.to_thread(db.reg_set_location, user.id, loc.latitude, loc.longitude)
    if not r["ok"] and r["error"] == "no_request":
        shop = await asyncio.to_thread(db.shop_location_from_tg, user.id, loc.latitude, loc.longitude)
        if shop:
            lang = shop.get("language") or "ru"
            await msg.reply_text(i18n.t("reg_bot_location_saved", lang), reply_markup=ReplyKeyboardRemove())
            try:
                await asyncio.to_thread(webapp.reg_notify_location, shop, loc.latitude, loc.longitude)
            except Exception as e:
                logger.warning(f"Не удалось сообщить администратору о локации точки {shop['id']}: {e}")
        return  # иначе локацию прислали не в рамках регистрации — молча пропускаем
    if not r["ok"] and r["error"] == "bad_location":
        return
    lang = ((r.get("req") or {}).get("language")) or "ru"
    if not r["ok"]:
        if r["error"] == "need_phone":
            kb = ReplyKeyboardMarkup([[KeyboardButton(i18n.t("reg_bot_share_btn", lang), request_contact=True)]],
                                     resize_keyboard=True, one_time_keyboard=True)
            await msg.reply_text(i18n.t("reg_bot_need_phone", lang), reply_markup=kb)
        else:
            await msg.reply_text(i18n.t("reg_bot_tg_used", lang), reply_markup=ReplyKeyboardRemove())
        return
    # старая заявка (номер прислан до обновления, ждала локацию) — подключаем
    await _reg_auto_connect(update, r["req"], lang)


async def check_stalled_registrations(context: ContextTypes.DEFAULT_TYPE):
    """Каждые 5 минут: кто заполнил форму, но не подтвердил Telegram — администратору."""
    try:
        await asyncio.to_thread(webapp.reg_notify_stalled)
    except Exception as e:
        logger.warning(f"Незаконченные регистрации: {e}")


async def registration_decide_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Кнопки ✅/❌ под заявкой — только администратор платформы."""
    query = update.callback_query
    if not ADMIN_TELEGRAM_ID or query.from_user.id != ADMIN_TELEGRAM_ID:
        await query.answer("Недоступно", show_alert=True)
        return
    try:
        _, action, rid = query.data.split(":")
        rid = int(rid)
    except ValueError:
        await query.answer()
        return
    r = await asyncio.to_thread(webapp.reg_decide, rid, action == "ok")
    if r["ok"]:
        if action == "ok":
            await query.answer(f"Точка создана — пробный период до {webapp._fmt_day(r['shop'].get('paid_until'))}")
        else:
            await query.answer("Заявка отклонена")
        return
    if r.get("error") == "username_taken":
        await query.answer("Логин уже занят другой точкой — отклоните заявку", show_alert=True)
        return
    await query.answer("Эта заявка уже обработана", show_alert=True)
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass


async def check_subscription_notices(context: ContextTypes.DEFAULT_TYPE):
    """Напоминания владельцам: подписка заканчивается через 5, 3, 1 день;
    сообщение о режиме просмотра (и копия администратору платформы); после
    пробного периода — ещё напоминания со скидкой на первый месяц."""
    if not _daytime():
        return
    link = webapp._sub_owner_link()
    for item in await asyncio.to_thread(db.get_due_sub_notices):
        shop = item["shop"]
        lang = shop.get("language") or "ru"
        date = webapp._fmt_day(shop.get("paid_until"))
        trial = bool(shop.get("trial"))
        offer = {}
        if trial and (item["code"] == "blocked" or item["code"].startswith("t")):
            # после пробного периода — напоминаем о скидке на первый месяц
            try:
                q = await asyncio.to_thread(db.sub_quote, shop["id"])
                if q.get("first_disc") and q.get("first_amount"):
                    offer = {"d": q["first_disc"], "sum": webapp._fmt_sum(q["first_amount"]),
                             "full": webapp._fmt_sum(q["monthly"])}
            except Exception as e:
                logger.warning(f"Скидка первого месяца для точки {shop['id']}: {e}")
        if item["code"] == "blocked":
            if trial and offer:
                text = i18n.t("trial_bot_blocked_offer", lang, date=date, link=link, **offer)
            else:
                text = i18n.t("trial_bot_blocked" if trial else "sub_bot_blocked", lang, date=date, link=link)
        elif item["code"].startswith("t"):
            text = (i18n.t("trial_bot_t_offer", lang, link=link, **offer) if offer
                    else i18n.t("trial_bot_t", lang, link=link))
        else:
            text = i18n.t("trial_bot_d" if trial else "sub_bot_d", lang, n=item["days_left"], date=date, link=link)
        if shop.get("notify_telegram_id"):
            try:
                await context.bot.send_message(chat_id=shop["notify_telegram_id"], text=text)
            except Exception as e:
                logger.warning(f"Не удалось напомнить о подписке точке {shop['id']}: {e}")
        if item["code"] == "blocked" and ADMIN_TELEGRAM_ID:
            try:
                await context.bot.send_message(
                    chat_id=ADMIN_TELEGRAM_ID,
                    text=(f"🔒 У точки «{shop.get('shop_name') or shop['username']}» закончился пробный период "
                          f"({date}), оплаты нет — включён режим просмотра." if trial else
                          f"🔒 Точка «{shop.get('shop_name') or shop['username']}» не продлила подписку "
                          f"(оплачено было до {date}) — включён режим просмотра."))
            except Exception as e:
                logger.warning(f"Не удалось сообщить администратору о блокировке: {e}")
        db.mark_sub_notice(shop["id"], item["key"])
        await asyncio.sleep(0.05)


async def send_weekly_data_check(context: ContextTypes.DEFAULT_TYPE):
    """По понедельникам (утро по Ташкенту) — админу платформы: сколько
    названий товаров ждут «Сопоставления» и сколько подозрительных цен.
    Если проверять нечего — ничего не присылаем."""
    if not ADMIN_TELEGRAM_ID or datetime.now().weekday() != 0:
        return
    try:
        info = await asyncio.to_thread(db.get_name_review_summary)
    except Exception as e:
        logger.error(f"Не удалось посчитать проверку названий: {e}")
        return
    # только названия товаров: цены точек админ платформы не видит (соглашение, 5.2)
    if not info["count"]:
        return
    lines = ["🔎 Проверка данных OilBook за неделю"]
    new = f" (новых за неделю: {info['new']})" if info["new"] else ""
    lines.append(f"• Нераспознанных названий: {info['count']}{new} — {info['pct']}% продаж")
    if webapp.PUBLIC_URL:
        lines.append(f"\nОткрыть: {webapp.PUBLIC_URL.rstrip('/')}/admin#analytics → «Сопоставление»")
    try:
        await context.bot.send_message(chat_id=ADMIN_TELEGRAM_ID, text="\n".join(lines))
    except Exception as e:
        logger.error(f"Не удалось отправить проверку данных: {e}")


async def send_daily_backup(context: ContextTypes.DEFAULT_TYPE):
    """Ежедневная резервная копия базы данных — отправляется в Telegram
    владельцу платформы (ADMIN_TELEGRAM_ID). Копия делается через
    встроенный backup API SQLite (а не простым копированием файла), чтобы
    не захватить повреждённый снимок, если в этот момент идёт запись —
    безопасно даже пока бот и сайт продолжают работать."""
    if not ADMIN_TELEGRAM_ID:
        logger.warning("ADMIN_TELEGRAM_ID не задан — резервную копию некому отправить")
        return
    today_str = datetime.now().strftime("%Y-%m-%d")
    paths = ()
    try:
        # снимок и сжатие — в отдельном потоке, бот в это время не «замирает»
        paths = await asyncio.to_thread(db.make_compressed_backup, today_str)
        gz_path = paths[1]
        size_mb = os.path.getsize(gz_path) / 1024 / 1024
        # шифруем паролем (если задан) — в копии телефоны клиентов всех точек
        path, name, enc = await asyncio.to_thread(
            backup_store.prepare, gz_path, f"oilbot_backup_{today_str}.db.gz")
        lock = "🔒 зашифрована" if enc else "⚠️ без шифрования — задайте BACKUP_PASSWORD"
        # больше лимита Telegram (50 МБ) — шлём частями; раньше в этом случае
        # копия не отправлялась совсем
        parts = await asyncio.to_thread(db.split_backup, path)
        paths = tuple({*paths, path, *parts})
        for i, part in enumerate(parts, 1):
            caption = f"📦 Резервная копия базы данных за {today_str} ({size_mb:.1f} МБ, сжатая, {lock})"
            if len(parts) > 1:
                caption += f"\nЧасть {i} из {len(parts)} — для восстановления выберите все части сразу"
            with open(part, "rb") as f:
                await context.bot.send_document(
                    chat_id=ADMIN_TELEGRAM_ID,
                    document=f,
                    filename=name if len(parts) == 1 else f"{name}.part{i:02d}",
                    caption=caption,
                    read_timeout=300, write_timeout=300,
                )
        logger.info(f"Резервная копия базы отправлена ({size_mb:.1f} МБ, частей: {len(parts)})")
        # вторая копия — в Google Диск (если настроен); старше 30 дней удаляются там сами
        gd_ok, gd_err = await asyncio.to_thread(backup_store.to_gdrive, path, name)
        if gd_ok is False:
            await context.bot.send_message(chat_id=ADMIN_TELEGRAM_ID,
                                           text=f"⚠️ Ночная копия НЕ загружена в Google Диск: {gd_err}")
    except Exception as e:
        logger.error(f"Не удалось создать/отправить резервную копию базы: {e}")
        # раньше ошибка была видна только в логах сервера — теперь сразу сообщаем
        try:
            await context.bot.send_message(
                chat_id=ADMIN_TELEGRAM_ID,
                text=f"⚠️ Ночная резервная копия НЕ отправлена: {e}\n"
                     f"Сделайте копию вручную: админка → Резервная копия → «Отправить сейчас».",
            )
        except Exception:
            pass
    finally:
        for pth in paths:
            if os.path.exists(pth):
                os.remove(pth)


async def on_error(update, context: ContextTypes.DEFAULT_TYPE):
    """Ошибка в любом обработчике: пишем в лог и отвечаем человеку, а не
    молчим (раньше клиент нажимал кнопку и не видел вообще ничего)."""
    logger.error("Ошибка в обработчике бота", exc_info=context.error)
    msg = update.effective_message if isinstance(update, Update) else None
    if msg is None:
        return
    try:
        lang = get_client_lang(update.effective_user.id) if update.effective_user else "ru"
    except Exception:
        lang = "ru"
    try:
        await msg.reply_text(i18n.t("bot_error", lang))
    except Exception:
        pass


async def setup_menu_button(application):
    """Кнопка «OilBook» слева от поля ввода — открывает мини-приложение."""
    url = miniapp_url()
    if not url:
        logger.info("Мини-приложение: PUBLIC_URL не на https — кнопка OilBook в меню не включена")
        return
    try:
        await application.bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="OilBook", web_app=WebAppInfo(url=url)))
    except Exception as e:
        logger.warning(f"Не удалось включить кнопку OilBook в меню бота: {e}")


def main():
    db.init_db()
    n = db.resume_interrupted_broadcasts()
    if n:
        logger.info(f"Продолжаем рассылки, прерванные перезапуском: {n}")
    webapp.run_webapp_in_thread()  # веб-панель поднимается в этом же процессе

    app = Application.builder().token(BOT_TOKEN).post_init(setup_menu_button).build()

    add_conv = ConversationHandler(
        entry_points=[CommandHandler("add", add_start)],
        states={
            ADMIN_PLATE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_plate)],
            ADMIN_OWNER_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_owner_name)],
            ADMIN_OWNER_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_owner_phone)],
            ADMIN_CAR_BRAND_MODEL: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_car_brand_model)],
            ADMIN_MILEAGE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_mileage)],
            ADMIN_NEXT_MILEAGE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_next_mileage)],
            ADMIN_SERVICE_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_service_type)],
            ADMIN_OIL_BRAND: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_oil_brand)],
            ADMIN_FILTER: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_filter)],
            ADMIN_COST: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_cost)],
            ADMIN_INTERVAL: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_interval)],
            ADMIN_NOTES: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_notes)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    find_conv = ConversationHandler(
        entry_points=[CommandHandler("find", find_start)],
        states={
            SEARCH_PLATE: [MessageHandler(filters.TEXT & ~filters.COMMAND, find_result)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    broadcast_conv = ConversationHandler(
        entry_points=[CommandHandler("broadcast", broadcast_start)],
        states={
            BROADCAST_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, broadcast_text)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("myid", myid))
    app.add_handler(CommandHandler("panel", panel_command))
    app.add_handler(CommandHandler("demo", demo_command))
    # нажатия в карточках-напоминаниях (widget_query) — до остальных обработчиков
    app.add_handler(TypeHandler(Update, widget_query_handler, block=False), group=-1)
    app.add_handler(CommandHandler("info", shop_info_button))  # то же, что кнопка «О пункте», если кнопок нет
    app.add_handler(add_conv)
    app.add_handler(find_conv)
    app.add_handler(broadcast_conv)
    history_pattern = "^(" + "|".join(re.escape(i18n.t("menu_history", l)) for l in ("ru", "uz")) + ")$"
    shop_info_pattern = "^(" + "|".join(re.escape(i18n.t("menu_shop_info", l)) for l in ("ru", "uz")) + ")$"
    app.add_handler(MessageHandler(filters.Regex(history_pattern), client_history_button))
    app.add_handler(MessageHandler(filters.Regex(shop_info_pattern), shop_info_button))
    app.add_handler(CallbackQueryHandler(broadcast_confirm_callback, pattern="^bc_"))
    app.add_handler(CallbackQueryHandler(sub_payment_callback, pattern="^subpay:"))
    app.add_handler(CallbackQueryHandler(registration_decide_callback, pattern="^reg:"))
    app.add_handler(CallbackQueryHandler(digest_off_callback, pattern="^digest:"))
    app.add_handler(CallbackQueryHandler(review_button_callback, pattern="^rv:"))
    app.add_handler(CommandHandler("svodka", digest_on_command))
    app.add_handler(MessageHandler(filters.CONTACT, registration_contact))
    app.add_handler(MessageHandler(filters.LOCATION, registration_location))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r"^\s*\d{8}\s*$"),
                                   registration_code_text))
    app.add_handler(CallbackQueryHandler(reminder_button_callback))

    job_queue = app.job_queue
    job_queue.run_repeating(check_and_send_reminders, interval=3600, first=60)
    job_queue.run_repeating(check_and_send_installment_reminders, interval=3600, first=90)
    job_queue.run_repeating(check_supplier_debts, interval=3600, first=120)
    job_queue.run_repeating(check_subscription_notices, interval=3600, first=150)
    job_queue.run_repeating(check_document_reminders, interval=3600, first=180)
    job_queue.run_repeating(check_stalled_registrations, interval=300, first=200)
    # 1:00 по времени сервера (обычно UTC) — около 6 утра в Узбекистане, тихий час
    job_queue.run_daily(send_daily_backup, time=dtime(hour=1, minute=0))
    # 4:00 UTC = 9:00 по Ташкенту; внутри проверяется, что сегодня понедельник
    job_queue.run_daily(send_weekly_data_check, time=dtime(hour=4, minute=0))
    job_queue.run_repeating(process_pending_broadcasts, interval=15, first=15)
    # сводка владельцу: 8:00 и 22:00 по Ташкенту (часовой пояс указан явно)
    job_queue.run_daily(send_digests, time=dtime(hour=8, minute=0, tzinfo=DIGEST_TZ), data="morning")
    job_queue.run_daily(send_digests, time=dtime(hour=22, minute=0, tzinfo=DIGEST_TZ), data="evening")
    # «OilBook вам вернул»: авто-возврат пропавших — 11:00, отчёт за месяц — 1-го числа в 9:00
    job_queue.run_daily(send_winbacks, time=dtime(hour=11, minute=0, tzinfo=DIGEST_TZ))
    job_queue.run_daily(send_returned_reports, time=dtime(hour=9, minute=0, tzinfo=DIGEST_TZ))
    # полный архив данных владельцу: каждую ночь в 3:00 без звука, по понедельникам в 9:30 — со звуком
    job_queue.run_daily(send_full_archives, time=dtime(hour=3, minute=0, tzinfo=DIGEST_TZ), data="daily")
    job_queue.run_daily(send_full_archives, time=dtime(hour=9, minute=30, tzinfo=DIGEST_TZ), data="weekly")
    # карта точек: через час после замены — «Оцените обслуживание» (9:00–21:00)
    job_queue.run_repeating(send_review_asks, interval=600, first=240)

    app.add_error_handler(on_error)

    logger.info("Бот и веб-панель запущены...")
    # widget_query (Bot API 10.4) нужно запросить явно, иначе Telegram его не пришлёт
    app.run_polling(allowed_updates=list(Update.ALL_TYPES) + ["widget_query"])


if __name__ == "__main__":
    main()
