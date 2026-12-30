"""Полный архив данных точки одной кнопкой + авто-отправка в Telegram.

Что внутри архива (ZIP, обычно 100–500 КБ):
  • OilBook_<точка>_<дата>.xlsx — всё по листам: Сводка, Клиенты, Машины,
    Замены (подробно), Позиции, Склад, Движения склада, Поставщики, Долги,
    Расходы, Команда (касса и зарплаты), Закрытие дня, Отработка, Отзывы,
    Статистика по месяцам, Товары (продажи);
  • data.json — полная копия всех таблиц точки (для восстановления).

Главный аккаунт сети получает архив по всей сети (колонка «Филиал»).
Филиал — только свой, БЕЗ закупочных цен, прибыли, стоимости склада и
поставщиков (как и в его панели). Сотруднику архив недоступен вообще.
Пароли, токены ссылок и файлы чеков в архив не попадают никогда.

Авто-отправка (bot.py): каждую ночь владельцу в Telegram, без звука; по
понедельникам утром — со звуком и сводкой за неделю. Если с прошлой
отправки данные не менялись — ничего не шлём. Архив собирается в памяти и
на диск сервера не пишется.
"""
import hashlib
import io
import json
import logging
import re
import zipfile
from datetime import date, datetime, timedelta

import database as db
import i18n

logger = logging.getLogger(__name__)

FREQS = ("daily", "weekly", "off")
DEFAULT_FREQ = "daily"
TG_MAX_BYTES = 45 * 1024 * 1024   # бот может отправить файл до 50 МБ
STATS_MONTHS = 24                 # статистика по месяцам — за последние 2 года
WALKIN = getattr(db, "WALKIN_PLATE", "#SALE")

# никогда не попадают в архив: пароли, ключи, токены ссылок, файлы чеков
SECRET_COLS = {"password_hash", "password_plain", "eskiz_password", "anpr_token", "link_token",
               "passport_token", "owner_link_token", "token", "code", "receipt_file", "receipt_mime",
               "client_token", "tg_file_id",
               # служебные поля самого архива — иначе отпечаток менялся бы каждую ночь
               "backup_hash", "backup_sent_at"}
# закупка / прибыль / стоимость склада — не для филиала
COST_COLS = {"purchase_price", "cost_price", "purchase_usd_cents", "purchase_currency", "reval_amount",
             "shortage_value", "surplus_value", "usd_products"}

# таблицы с shop_id — выгружаются целиком по точкам сети
SHOP_TABLES = ["clients", "cars", "products", "installment_plans", "expense_entries", "recurring_expenses",
               "stock_restocks", "stock_adjustments", "store_moves", "stock_revisions",
               "stock_requests", "stock_request_lines", "suppliers",
               "supplier_orders", "supplier_payments", "supplier_returns", "supplier_plan", "shop_users", "cash_handovers", "salary_ops",
               "team_settings", "team_terms", "day_closings", "used_oil_checks", "reviews", "car_queue",
               "broadcasts", "call_log", "nudge_log", "action_log", "usd_rate_history",
               "price_log"]
BRANCH_HIDDEN_TABLES = {"suppliers", "supplier_orders", "supplier_order_lines", "supplier_payments",
                        "supplier_returns", "supplier_return_lines", "supplier_plan", "usd_rate_history"}

TEXT = {
    "ru": {
        "sh_summary": "Сводка", "sh_clients": "Клиенты", "sh_cars": "Машины", "sh_changes": "Замены",
        "sh_items": "Позиции", "sh_stock": "Склад", "sh_moves": "Движения склада", "sh_suppliers": "Поставщики",
        "sh_sup_ops": "Поставщики — операции", "sh_debts": "Долги", "sh_debt_pays": "Долги — оплаты",
        "sh_expenses": "Расходы", "sh_team": "Команда", "sh_cash": "Касса и зарплаты",
        "sh_closings": "Закрытие дня", "sh_used_oil": "Отработка", "sh_reviews": "Отзывы",
        "sh_stats": "Статистика по месяцам", "sh_top": "Товары (продажи)",
        "branch": "Филиал", "date": "Дата", "name": "Имя", "phone": "Телефон", "telegram": "Telegram",
        "cars_n": "Машин", "visits": "Визитов", "spent": "Потратил всего, сум", "first": "Первый визит",
        "last": "Последний визит", "debt_now": "Долг сейчас, сум", "plate": "Госномер", "brand": "Марка",
        "model": "Модель", "vin": "VIN", "owner": "Владелец", "mileage": "Пробег, км",
        "next_km": "След. замена, км", "next_date": "След. замена, дата", "atf_next_km": "АКПП след., км",
        "atf_next_date": "АКПП след., дата", "service": "Услуга", "oil": "Масло", "filter": "Фильтр",
        "items": "Что сделано / продано", "total": "Сумма, сум", "cash": "Наличные", "card": "Карта",
        "pay_how": "Чем оплатил", "day_svc": "Мелкие услуги за день",
        "discount": "Скидка", "on_debt": "В долг", "master": "Мастер", "notes": "Заметки",
        "category": "Категория", "product": "Товар", "qty": "Кол-во", "price": "Цена", "cost": "Закупка",
        "profit": "Прибыль", "bonus": "Бонус клиенту", "unit": "Ед.", "stock_main": "Остаток (основной)",
        "stock_shop": "В магазине", "sell_price": "Цена продажи", "currency": "Валюта закупки",
        "stock_value": "Стоимость (закупка)", "supplier": "Поставщик", "active": "Активен",
        "kind": "Тип", "from": "Откуда", "to": "Куда", "who": "Кто", "reason": "Причина / комментарий",
        "status": "Статус", "amount": "Сумма", "paid": "Оплачено", "left": "Осталось", "due": "Срок оплаты",
        "contact": "Контакт", "number": "Номер", "role": "Роль", "position": "Должность",
        "salary": "Оклад", "pct_goods": "% с товара", "pct_work": "% с работы", "employee": "Сотрудник",
        "period": "Период", "expected": "Ожидалось", "counted": "Посчитано", "diff": "Разница",
        "revenue": "Выручка", "measured": "Замерено, л", "rating": "Оценка", "comment": "Отзыв",
        "reply": "Ответ", "month": "Месяц", "changes_n": "Замен", "new_clients": "Новых клиентов",
        "goods_profit": "Прибыль товары", "services": "Работа и услуги", "expenses": "Расходы",
        "net": "Чистая прибыль", "unpriced": "Без цены закупки", "sold_qty": "Продано", "sales_n": "Продаж",
        "yes": "Да", "no": "Нет", "walkin": "Продажа без машины",
        "k_restock": "Приход", "k_transfer": "Перемещение", "k_adjust": "Корректировка",
        "k_store": "На склад магазина", "k_order": "Заказ поставщику", "k_payment": "Оплата поставщику",
        "s_shop": "Точка", "s_network": "Точек в сети", "s_exported": "Дата выгрузки",
        "s_clients": "Клиентов", "s_cars": "Машин", "s_changes": "Замен и продаж всего",
        "s_revenue": "Выручка за всё время, сум", "s_products": "Товаров на складе",
        "s_debts": "Клиенты должны сейчас, сум", "s_range": "Данные с … по", "s_json":
        "Полная копия всех данных — в файле data.json рядом с этой таблицей. Храните архив: по нему "
        "данные можно восстановить через поддержку OilBook.",
        "s_hidden": "Закупочные цены, прибыль и поставщики видны только главному аккаунту.",
        "caption_daily": "🗂 Архив данных «{shop}» за {day}\n{size}. Внутри: Excel со всеми данными + полная копия.",
        "caption_weekly": "🗂 Еженедельный архив данных «{shop}»\n{size}\n\nЗа 7 дней: {changes} замен, "
                          "выручка {revenue} сум, новых клиентов: {new}.\n\nВнутри: Excel со всеми данными "
                          "(клиенты, замены, склад, долги, статистика) + полная копия. Сохраните его — это ваша "
                          "страховка.",
        "btn_settings": "⚙️ Настроить архив",
        "kb": "КБ", "mb": "МБ",
    },
    "uz": {
        "sh_summary": "Umumiy", "sh_clients": "Mijozlar", "sh_cars": "Mashinalar", "sh_changes": "Almashtirishlar",
        "sh_items": "Pozitsiyalar", "sh_stock": "Ombor", "sh_moves": "Ombor harakati", "sh_suppliers": "Yetkazuvchilar",
        "sh_sup_ops": "Yetkazuvchilar — amallar", "sh_debts": "Qarzlar", "sh_debt_pays": "Qarzlar — to'lovlar",
        "sh_expenses": "Xarajatlar", "sh_team": "Jamoa", "sh_cash": "Kassa va maoshlar",
        "sh_closings": "Kunni yopish", "sh_used_oil": "Ishlatilgan moy", "sh_reviews": "Sharhlar",
        "sh_stats": "Oylar bo'yicha statistika", "sh_top": "Tovarlar (sotuv)",
        "branch": "Filial", "date": "Sana", "name": "Ism", "phone": "Telefon", "telegram": "Telegram",
        "cars_n": "Mashinalar", "visits": "Tashriflar", "spent": "Jami sarfladi, so'm", "first": "Birinchi tashrif",
        "last": "Oxirgi tashrif", "debt_now": "Hozirgi qarz, so'm", "plate": "Davlat raqami", "brand": "Marka",
        "model": "Model", "vin": "VIN", "owner": "Egasi", "mileage": "Probeg, km",
        "next_km": "Keyingi almashtirish, km", "next_date": "Keyingi almashtirish, sana",
        "atf_next_km": "AKPP keyingi, km", "atf_next_date": "AKPP keyingi, sana", "service": "Xizmat",
        "oil": "Moy", "filter": "Filtr", "items": "Nima qilindi / sotildi", "total": "Summa, so'm",
        "cash": "Naqd", "card": "Karta", "pay_how": "Qanday to'ladi",
        "day_svc": "Kunlik mayda xizmatlar", "discount": "Chegirma", "on_debt": "Qarzga",
        "master": "Usta",
        "notes": "Izohlar", "category": "Kategoriya", "product": "Tovar", "qty": "Miqdori", "price": "Narxi",
        "cost": "Kelish narxi", "profit": "Foyda", "bonus": "Mijozga bonus", "unit": "O'lch.",
        "stock_main": "Qoldiq (asosiy)", "stock_shop": "Do'konda", "sell_price": "Sotish narxi",
        "currency": "Kelish valyutasi", "stock_value": "Qiymati (kelish)", "supplier": "Yetkazuvchi",
        "active": "Faol", "kind": "Turi", "from": "Qayerdan", "to": "Qayerga", "who": "Kim",
        "reason": "Sabab / izoh", "status": "Holati", "amount": "Summa", "paid": "To'langan",
        "left": "Qoldi", "due": "To'lov muddati", "contact": "Aloqa", "number": "Raqam", "role": "Rol",
        "position": "Lavozim", "salary": "Oklad", "pct_goods": "Tovardan %", "pct_work": "Ishdan %",
        "employee": "Xodim", "period": "Davr", "expected": "Kutilgan", "counted": "Sanalgan",
        "diff": "Farq", "revenue": "Tushum", "measured": "O'lchangan, l", "rating": "Baho", "comment": "Sharh",
        "reply": "Javob", "month": "Oy", "changes_n": "Almashtirishlar", "new_clients": "Yangi mijozlar",
        "goods_profit": "Tovar foydasi", "services": "Ish va xizmatlar", "expenses": "Xarajatlar",
        "net": "Sof foyda", "unpriced": "Kelish narxisiz", "sold_qty": "Sotildi", "sales_n": "Sotuvlar",
        "yes": "Ha", "no": "Yo'q", "walkin": "Mashinasiz sotuv",
        "k_restock": "Kirim", "k_transfer": "Ko'chirish", "k_adjust": "Tuzatish",
        "k_store": "Do'kon omboriga", "k_order": "Yetkazuvchiga buyurtma", "k_payment": "Yetkazuvchiga to'lov",
        "s_shop": "Nuqta", "s_network": "Tarmoqdagi nuqtalar", "s_exported": "Yuklab olingan sana",
        "s_clients": "Mijozlar", "s_cars": "Mashinalar", "s_changes": "Jami almashtirish va sotuvlar",
        "s_revenue": "Butun davr tushumi, so'm", "s_products": "Ombordagi tovarlar",
        "s_debts": "Mijozlar hozir qarz, so'm", "s_range": "Ma'lumotlar … dan … gacha", "s_json":
        "Barcha ma'lumotlarning to'liq nusxasi — shu jadval yonidagi data.json faylida. Arxivni saqlang: "
        "u orqali ma'lumotlarni OilBook yordami orqali tiklash mumkin.",
        "s_hidden": "Kelish narxlari, foyda va yetkazuvchilar faqat bosh akkauntga ko'rinadi.",
        "caption_daily": "🗂 «{shop}» ma'lumotlar arxivi, {day}\n{size}. Ichida: barcha ma'lumotlar Excelda + to'liq nusxa.",
        "caption_weekly": "🗂 «{shop}» haftalik ma'lumotlar arxivi\n{size}\n\n7 kunda: {changes} ta almashtirish, "
                          "tushum {revenue} so'm, yangi mijozlar: {new}.\n\nIchida: barcha ma'lumotlar Excelda "
                          "(mijozlar, almashtirishlar, ombor, qarzlar, statistika) + to'liq nusxa. Saqlab qo'ying — "
                          "bu sizning sug'urtangiz.",
        "btn_settings": "⚙️ Arxivni sozlash",
        "kb": "KB", "mb": "MB",
    },
}


def texts(lang: str) -> dict:
    return TEXT.get(lang) or TEXT["ru"]


def service_label(service_type, lang: str) -> str:
    """Название услуги для человека: у служебных записей в базе лежит код."""
    L = texts(lang)
    return {"used_oil": L["sh_used_oil"], "sale": L["walkin"], "day_svc": L["day_svc"]}.get(service_type or "",
                                                                                        service_type or "")


def money(n) -> str:
    return f"{int(round(n or 0)):,}".replace(",", " ")


def size_label(n_bytes: int, lang: str) -> str:
    L = texts(lang)
    if n_bytes < 1024 * 1024:
        return f"{max(1, round(n_bytes / 1024))} {L['kb']}"
    return f"{n_bytes / 1024 / 1024:.1f} {L['mb']}"


def safe_name(name: str) -> str:
    """Название точки для имени файла: только буквы (любого языка), цифры, _ и -."""
    s = re.sub(r"\s+", "_", (name or "").strip())
    s = "".join(ch for ch in s if ch.isalnum() or ch in "_-")
    return s[:40] or "shop"


# ---------------------------------------------------------------- данные

def network_ids(shop: dict) -> list:
    """Главный аккаунт — он и все его филиалы; филиал и отдельная точка — только сама точка."""
    ids = [shop["id"]]
    if shop.get("role") == "shop":
        ids += [b["id"] for b in db.get_branches(shop["id"]) if b.get("id")]
    return ids


def _clean(row: dict, hide_costs: bool) -> dict:
    out = {}
    for k, v in row.items():
        if k in SECRET_COLS or (hide_costs and k in COST_COLS):
            continue
        if isinstance(v, (bytes, bytearray, memoryview)):
            continue
        out[k] = v
    return out


def _items(raw, hide_costs: bool = False) -> list:
    if not raw:
        return []
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return []
    if not isinstance(items, list):
        return []
    res = []
    for it in items:
        if isinstance(it, dict):
            res.append({k: v for k, v in it.items() if not (hide_costs and k in COST_COLS)})
    return res


def collect(shop_ids: list, hide_costs: bool) -> dict:
    """Все строки всех таблиц для этих точек: {таблица: [строки]}."""
    ph = ",".join("?" * len(shop_ids))
    data = {}
    with db.get_conn() as conn:
        existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

        def q(sql, params):
            return [_clean(dict(r), hide_costs) for r in conn.execute(sql, params).fetchall()]

        shops = q(f"SELECT * FROM shops WHERE id IN ({ph}) ORDER BY id", shop_ids)
        data["shops"] = shops
        for t in SHOP_TABLES:
            if t not in existing or (hide_costs and t in BRANCH_HIDDEN_TABLES):
                continue
            data[t] = q(f"SELECT * FROM {t} WHERE shop_id IN ({ph}) ORDER BY rowid", shop_ids)
        if "oil_changes" in existing:
            rows = q(f"""SELECT oc.* FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                         WHERE c.shop_id IN ({ph}) ORDER BY oc.change_date, oc.id""", shop_ids)
            if hide_costs:
                for r in rows:
                    if r.get("items_json"):
                        r["items_json"] = json.dumps(_items(r["items_json"], True), ensure_ascii=False)
            data["oil_changes"] = rows
        if "installment_payments" in existing:
            data["installment_payments"] = q(f"""SELECT p.* FROM installment_payments p
                JOIN installment_plans ip ON ip.id = p.plan_id WHERE ip.shop_id IN ({ph}) ORDER BY p.id""", shop_ids)
        if "supplier_order_lines" in existing and not hide_costs:
            data["supplier_order_lines"] = q(f"""SELECT l.* FROM supplier_order_lines l
                JOIN supplier_orders o ON o.id = l.order_id WHERE o.shop_id IN ({ph}) ORDER BY l.id""", shop_ids)
        if "supplier_return_lines" in existing and not hide_costs:
            data["supplier_return_lines"] = q(f"""SELECT l.* FROM supplier_return_lines l
                JOIN supplier_returns r ON r.id = l.return_id WHERE r.shop_id IN ({ph}) ORDER BY l.id""", shop_ids)
        if "stock_revision_lines" in existing:
            data["stock_revision_lines"] = q(f"""SELECT l.* FROM stock_revision_lines l
                JOIN stock_revisions r ON r.id = l.revision_id WHERE r.shop_id IN ({ph})""", shop_ids)
        for t in ("stock_transfers", "stock_receipts"):
            if t in existing:
                data[t] = q(f"""SELECT * FROM {t} WHERE from_shop_id IN ({ph}) OR to_shop_id IN ({ph})
                                ORDER BY id""", shop_ids + shop_ids)
    return data


def fingerprint(data: dict) -> str:
    """Отпечаток данных — если с прошлой отправки он тот же, архив не шлём."""
    body = json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- Excel

def _num(v):
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return int(f) if f == int(f) else round(f, 3)


class _Book:
    """Excel в режиме write_only — быстро и мало памяти даже на больших точках."""

    def __init__(self):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        self.wb = Workbook(write_only=True)
        self.hfont = Font(name="Arial", bold=True, color="FFFFFF")
        self.hfill = PatternFill(start_color="1E5BD8", end_color="1E5BD8", fill_type="solid")
        self.halign = Alignment(horizontal="center", vertical="center", wrap_text=True)
        self.bold = Font(name="Arial", bold=True)

    def sheet(self, title, headers, rows, money_cols=(), widths=None):
        from openpyxl.cell import WriteOnlyCell
        from openpyxl.utils import get_column_letter
        ws = self.wb.create_sheet(title=re.sub(r"[\[\]:*?/\\]", "", title)[:31])
        ws.freeze_panes = "A2"
        for i, h in enumerate(headers, 1):
            w = (widths or {}).get(h) or min(40, max(10, len(str(h)) + 4))
            ws.column_dimensions[get_column_letter(i)].width = w
        head = []
        for h in headers:
            c = WriteOnlyCell(ws, value=h)
            c.font, c.fill, c.alignment = self.hfont, self.hfill, self.halign
            head.append(c)
        ws.append(head)
        mset = {headers.index(h) for h in money_cols if h in headers}
        for r in rows:
            line = []
            for i, v in enumerate(r):
                if i in mset and isinstance(v, (int, float)):
                    c = WriteOnlyCell(ws, value=v)
                    c.number_format = "#,##0"
                    line.append(c)
                else:
                    line.append(v)
            ws.append(line)

    def kv_sheet(self, title, pairs):
        from openpyxl.cell import WriteOnlyCell
        ws = self.wb.create_sheet(title=title[:31])
        ws.column_dimensions["A"].width = 34
        ws.column_dimensions["B"].width = 60
        for k, v in pairs:
            kc = WriteOnlyCell(ws, value=k)
            kc.font = self.bold
            vc = WriteOnlyCell(ws, value=v)
            if isinstance(v, (int, float)):
                vc.number_format = "#,##0"
            ws.append([kc, vc])

    def to_bytes(self) -> bytes:
        buf = io.BytesIO()
        self.wb.save(buf)
        return buf.getvalue()


def _cat(key, lang, fallback=None):
    """Название категории по ключу (fluid_0 → «Моторное масло»). Ключа нет в
    словаре (своя категория, «work») — fallback или сам текст."""
    if not key:
        return fallback or ""
    label = i18n.t(key, lang)
    if label != key:
        return label
    return fallback if fallback is not None else key


def _unit(u, lang):
    if u in ("l", "pc"):
        return i18n.t(f"unit_{u}", lang)
    return u or ""


STATUS = {
    "ru": {"active": "Активен", "completed": "Закрыт", "closed": "Закрыт", "written_off": "Списан",
           "cancelled": "Отменён", "confirmed": "Подтверждён", "pending": "Ожидает", "draft": "Черновик",
           "sent": "Отправлен", "received": "Получен", "done": "Готово", "distributed": "Распределён",
           "accepted": "Принят", "rejected": "Отклонён"},
    "uz": {"active": "Faol", "completed": "Yopilgan", "closed": "Yopilgan", "written_off": "Hisobdan chiqarilgan",
           "cancelled": "Bekor qilingan", "confirmed": "Tasdiqlangan", "pending": "Kutilmoqda", "draft": "Qoralama",
           "sent": "Yuborilgan", "received": "Qabul qilingan", "done": "Tayyor", "distributed": "Taqsimlangan",
           "accepted": "Qabul qilingan", "rejected": "Rad etilgan"},
}


def _st(v, lang):
    return (STATUS.get(lang) or STATUS["ru"]).get(v, v or "")


def _item_text(it: dict, lang: str) -> str:
    name = it.get("brand") or it.get("name") or ""
    cat = it.get("name") if it.get("brand") else ""
    qty = it.get("qty")
    q = ""
    if qty not in (None, "", 1, 1.0):
        q = f" × {_num(qty)}"
    total = it.get("total")
    t = f" = {money(total)}" if total else ""
    return (f"{cat}: " if cat and cat != name else "") + f"{name}{q}{t}"


def build_workbook(data: dict, lang: str, hide_costs: bool, today: date = None) -> tuple:
    """Excel со всеми листами. Возвращает (bytes, сводка за 7 дней)."""
    L = texts(lang)
    today = today or date.today()
    shops = {s["id"]: s for s in data.get("shops") or []}
    multi = len(shops) > 1

    def sname(sid):
        s = shops.get(sid) or {}
        return s.get("shop_name") or s.get("username") or ""

    yn = (L["no"], L["yes"])
    clients = {c["id"]: c for c in data.get("clients") or []}
    cars = {c["id"]: c for c in data.get("cars") or []}
    staff = {u["id"]: (u.get("full_name") or u.get("username") or "") for u in data.get("shop_users") or []}
    products = {p["id"]: p for p in data.get("products") or []}
    suppliers = {s["id"]: s.get("name") or "" for s in data.get("suppliers") or []}
    changes = data.get("oil_changes") or []
    plans = data.get("installment_plans") or []

    debt_by_client = {}
    debt_total = 0
    for p in plans:
        if p.get("status") == "active":
            left = (p.get("total_amount") or 0) - (p.get("paid_amount") or 0)
            debt_total += left
            car = cars.get(p.get("car_id")) or {}
            debt_by_client[car.get("client_id")] = debt_by_client.get(car.get("client_id"), 0) + left

    car_stats, cl_stats = {}, {}
    for oc in changes:
        cs = car_stats.setdefault(oc["car_id"], {"n": 0, "sum": 0, "last": None})
        cs["n"] += 1
        cs["sum"] += oc.get("cost") or 0
        cs["last"] = oc
        car = cars.get(oc["car_id"]) or {}
        st = cl_stats.setdefault(car.get("client_id"), {"n": 0, "sum": 0, "first": None, "last": None})
        st["n"] += 1
        st["sum"] += oc.get("cost") or 0
        d = oc.get("change_date") or ""
        if d and (not st["first"] or d < st["first"]):
            st["first"] = d
        if d and (not st["last"] or d > st["last"]):
            st["last"] = d

    bk = _Book()
    br = [L["branch"]] if multi else []

    def brv(sid):
        return [sname(sid)] if multi else []

    # --- Сводка
    real = [oc for oc in changes if oc.get("cost") is not None]
    dates = sorted(oc["change_date"] for oc in changes if oc.get("change_date"))
    walkin_cars = {cid for cid, c in cars.items() if c.get("plate_number") == WALKIN}
    walkin_clients = {cars[x].get("client_id") for x in walkin_cars}
    cars_per_client = {}
    for x in cars.values():
        if x["id"] not in walkin_cars:
            cars_per_client[x.get("client_id")] = cars_per_client.get(x.get("client_id"), 0) + 1
    head = next(iter(shops.values()), {})
    pairs = [
        (L["s_shop"], head.get("shop_name") or head.get("username") or ""),
        (L["s_exported"], datetime.now().strftime("%Y-%m-%d %H:%M")),
    ]
    if multi:
        pairs.append((L["s_network"], ", ".join(sname(s) for s in shops)))
    pairs += [
        (L["s_clients"], sum(1 for cid in clients if cid not in walkin_clients)),
        (L["s_cars"], len(cars) - len(walkin_cars)),
        (L["s_changes"], len(changes)),
        (L["s_revenue"], sum(oc["cost"] for oc in real)),
        (L["s_products"], sum(1 for p in products.values() if p.get("is_active", 1))),
        (L["s_debts"], debt_total),
        (L["s_range"], f"{dates[0]} — {dates[-1]}" if dates else "—"),
        ("", ""),
        (L["s_json"], ""),
    ]
    if hide_costs:
        pairs.append((L["s_hidden"], ""))
    bk.kv_sheet(L["sh_summary"], pairs)

    # --- Клиенты
    rows = []
    for c in clients.values():
        if c["id"] in walkin_clients:
            continue
        st = cl_stats.get(c["id"]) or {}
        ncars = cars_per_client.get(c["id"], 0)
        rows.append(brv(c["shop_id"]) + [c.get("full_name") or "", c.get("phone") or "", yn[bool(c.get("telegram_id"))],
                    ncars, st.get("n", 0), st.get("sum", 0), st.get("first"), st.get("last"),
                    debt_by_client.get(c["id"], 0) or None])
    rows.sort(key=lambda r: r[-3] or "", reverse=True)
    h = br + [L["name"], L["phone"], L["telegram"], L["cars_n"], L["visits"], L["spent"], L["first"], L["last"],
              L["debt_now"]]
    bk.sheet(L["sh_clients"], h, rows, money_cols=(L["spent"], L["debt_now"]),
             widths={L["name"]: 24, L["phone"]: 16, L["spent"]: 16})

    # --- Машины
    rows = []
    for car in cars.values():
        if car["id"] in walkin_cars:
            continue
        cl = clients.get(car.get("client_id")) or {}
        cs = car_stats.get(car["id"]) or {}
        last = cs.get("last") or {}
        rows.append(brv(car["shop_id"]) + [car.get("plate_number"), car.get("car_brand") or "", car.get("car_model") or "",
                    car.get("vin") or "", cl.get("full_name") or "", cl.get("phone") or "", _num(last.get("mileage")),
                    _num(last.get("next_mileage")), last.get("next_change_date"), cs.get("n", 0), cs.get("sum", 0)])
    rows.sort(key=lambda r: str(r[len(br)] or ""))
    h = br + [L["plate"], L["brand"], L["model"], L["vin"], L["owner"], L["phone"], L["mileage"], L["next_km"],
              L["next_date"], L["visits"], L["spent"]]
    bk.sheet(L["sh_cars"], h, rows, money_cols=(L["spent"],), widths={L["plate"]: 14, L["owner"]: 22})

    # --- Замены (подробно) и Позиции
    rows, irows = [], []
    for oc in reversed(changes):
        car = cars.get(oc["car_id"]) or {}
        cl = clients.get(car.get("client_id")) or {}
        items = _items(oc.get("items_json"), hide_costs)
        cost = oc.get("cost")
        cash, card = oc.get("cash_amount"), oc.get("card_amount")
        debt = None
        if cost is not None and (cash is not None or card is not None):
            debt = max(0, (cost or 0) - (cash or 0) - (card or 0)) or None
        plate = car.get("plate_number") or ""
        if plate == WALKIN:
            plate = L["walkin"]
        svc = service_label(oc.get("service_type"), lang)
        master = staff.get(oc.get("master_id")) or staff.get(oc.get("employee_id")) or ""
        rows.append(brv(car.get("shop_id")) + [
            oc.get("change_date"), plate, " ".join(x for x in (car.get("car_brand"), car.get("car_model")) if x),
            cl.get("full_name") or "", cl.get("phone") or "", _num(oc.get("mileage")), svc, oc.get("oil_brand") or "",
            yn[bool(oc.get("filter_changed"))], "; ".join(_item_text(i, lang) for i in items),
            cost, cash, card, oc.get("discount_amount") or None, debt, _num(oc.get("next_mileage")),
            oc.get("next_change_date"), _num(oc.get("atf_next_mileage")), oc.get("atf_next_date"), master,
            oc.get("notes") or ""])
        for it in items:
            qty = it.get("qty")
            line = brv(car.get("shop_id")) + [oc.get("change_date"), plate, _cat(it.get("key"), lang, it.get("name") or ""),
                                              it.get("brand") or it.get("name") or "", _num(qty),
                                              it.get("unit_price"), it.get("total")]
            if not hide_costs:
                cp = it.get("cost_price")
                prof = None
                if cp is not None and qty is not None:
                    prof = round((it.get("total") or 0) - qty * cp)
                line += [cp, prof]
            line.append(yn[bool(it.get("bonus"))] if it.get("bonus") else "")
            irows.append(line)
    h = br + [L["date"], L["plate"], L["brand"] + " / " + L["model"], L["owner"], L["phone"], L["mileage"], L["service"],
              L["oil"], L["filter"], L["items"], L["total"], L["cash"], L["card"], L["discount"], L["on_debt"],
              L["next_km"], L["next_date"], L["atf_next_km"], L["atf_next_date"], L["master"], L["notes"]]
    bk.sheet(L["sh_changes"], h, rows,
             money_cols=(L["total"], L["cash"], L["card"], L["discount"], L["on_debt"]),
             widths={L["date"]: 12, L["plate"]: 14, L["owner"]: 22, L["items"]: 60, L["notes"]: 30})
    h = br + [L["date"], L["plate"], L["category"], L["product"], L["qty"], L["price"], L["total"]]
    if not hide_costs:
        h += [L["cost"], L["profit"]]
    h.append(L["bonus"])
    bk.sheet(L["sh_items"], h, irows, money_cols=(L["price"], L["total"], L["cost"], L["profit"]),
             widths={L["product"]: 30, L["category"]: 18})

    # --- Склад
    rows = []
    for p in sorted(products.values(), key=lambda x: (x.get("shop_id") or 0, x.get("category") or "", x.get("name") or "")):
        qty = p.get("stock_qty") or 0
        line = brv(p["shop_id"]) + [_cat(p.get("category"), lang), p.get("name"), _unit(p.get("unit"), lang),
                                    _num(qty), _num(p.get("shop_qty")), p.get("sell_price")]
        if not hide_costs:
            pp = p.get("purchase_price")
            line += [pp, p.get("purchase_currency") or "", round(qty * pp) if pp is not None and qty > 0 else None,
                     suppliers.get(p.get("supplier_id")) or ""]
        line.append(yn[bool(p.get("is_active", 1))])
        rows.append(line)
    h = br + [L["category"], L["product"], L["unit"], L["stock_main"], L["stock_shop"], L["sell_price"]]
    if not hide_costs:
        h += [L["cost"], L["currency"], L["stock_value"], L["supplier"]]
    h.append(L["active"])
    bk.sheet(L["sh_stock"], h, rows, money_cols=(L["sell_price"], L["cost"], L["stock_value"]),
             widths={L["product"]: 32, L["category"]: 18})

    # --- Движения склада
    def pname(pid):
        return (products.get(pid) or {}).get("name") or (f"#{pid}" if pid else "")

    rows = []
    for r in data.get("stock_restocks") or []:
        line = [r.get("restock_date") or r.get("created_at"), L["k_restock"], sname(r.get("shop_id")), pname(r.get("product_id")),
                _num(r.get("quantity")), "", sname(r.get("shop_id")), r.get("actor") or ""]
        line.append(r.get("purchase_price") if not hide_costs else None)
        rows.append(line)
    for r in data.get("stock_transfers") or []:
        rows.append([r.get("transfer_date") or r.get("created_at"), L["k_transfer"], sname(r.get("to_shop_id")) or "",
                     pname(r.get("from_product_id")) or pname(r.get("to_product_id")), _num(r.get("quantity")),
                     sname(r.get("from_shop_id")) or f"#{r.get('from_shop_id')}",
                     sname(r.get("to_shop_id")) or f"#{r.get('to_shop_id')}", r.get("actor") or "", None])
    for r in data.get("stock_adjustments") or []:
        delta = None
        if r.get("new_qty") is not None and r.get("old_qty") is not None:
            delta = _num((r["new_qty"] or 0) - (r["old_qty"] or 0))
        rows.append([r.get("adjust_date") or r.get("created_at"), L["k_adjust"] + (f" ({r['reason']})" if r.get("reason") else ""),
                     sname(r.get("shop_id")), pname(r.get("product_id")), delta,
                     _num(r.get("old_qty")), _num(r.get("new_qty")), r.get("actor") or "", None])
    for r in data.get("store_moves") or []:
        rows.append([r.get("move_date") or r.get("created_at"), L["k_store"], sname(r.get("shop_id")),
                     pname(r.get("product_id")), _num(r.get("quantity")), "", "", r.get("actor") or "", None])
    rows.sort(key=lambda x: str(x[0] or ""), reverse=True)
    h = [L["date"], L["kind"], L["branch"] if multi else L["s_shop"], L["product"], L["qty"], L["from"], L["to"],
         L["who"]]
    if not hide_costs:
        h.append(L["cost"])
    else:
        rows = [r[:-1] for r in rows]
    bk.sheet(L["sh_moves"], h, rows, money_cols=(L["cost"],), widths={L["product"]: 30, L["kind"]: 22})

    # --- Поставщики (только главный / отдельная точка)
    if not hide_costs:
        rows = [brv(s["shop_id"]) + [s.get("name"), s.get("phone") or "", s.get("contact") or "", s.get("telegram") or "",
                s.get("delivery_days") or "", s.get("note") or "", yn[bool(s.get("is_active", 1)) and not s.get("archived_at")]]
                for s in data.get("suppliers") or []]
        bk.sheet(L["sh_suppliers"], br + [L["supplier"], L["phone"], L["contact"], L["telegram"], "Дни поставки" if lang == "ru"
                 else "Yetkazish kunlari", L["notes"], L["active"]], rows, widths={L["supplier"]: 26})
        lines_by_order = {}
        for ln in data.get("supplier_order_lines") or []:
            lines_by_order.setdefault(ln["order_id"], []).append(ln)
        rows = []
        for o in data.get("supplier_orders") or []:
            lines = lines_by_order.get(o["id"]) or []
            total = sum((ln.get("qty_received") or ln.get("qty_ordered") or 0) * (ln.get("purchase_price") or 0) for ln in lines)
            text = "; ".join(f"{ln.get('name')} × {_num(ln.get('qty_received') or ln.get('qty_ordered'))}" for ln in lines)
            rows.append([o.get("received_at") or o.get("sent_at") or o.get("created_at"), L["k_order"] + f" №{o.get('number') or o['id']}",
                         suppliers.get(o.get("supplier_id")) or "", _st(o.get("status"), lang), round(total) or None, text,
                         o.get("note") or ""])
        for p in data.get("supplier_payments") or []:
            rows.append([p.get("pay_date") or p.get("created_at"), L["k_payment"] + (f" ({p['kind']})" if p.get("kind") else ""),
                         suppliers.get(p.get("supplier_id")) or "", _st(p.get("status"), lang), p.get("amount"),
                         p.get("method") or "", p.get("note") or ""])
        ret_lines = {}
        for ln in data.get("supplier_return_lines") or []:
            ret_lines.setdefault(ln["return_id"], []).append(f"{ln.get('name')} × {_num(ln.get('qty'))}")
        for r in data.get("supplier_returns") or []:
            rows.append([r.get("return_date"), "Возврат фирме" if lang == "ru" else "Firmaga qaytarish",
                         suppliers.get(r.get("supplier_id")) or "", _st(r.get("status"), lang), r.get("amount"),
                         "; ".join(ret_lines.get(r["id"]) or []), r.get("note") or ""])
        rows.sort(key=lambda x: str(x[0] or ""), reverse=True)
        bk.sheet(L["sh_sup_ops"], [L["date"], L["kind"], L["supplier"], L["status"], L["amount"], L["items"], L["notes"]],
                 rows, money_cols=(L["amount"],), widths={L["items"]: 50, L["supplier"]: 24, L["kind"]: 26})

    # --- Долги
    rows = []
    for p in plans:
        car = cars.get(p.get("car_id")) or {}
        cl = clients.get(car.get("client_id")) or {}
        plate = car.get("plate_number") or ""
        if plate == WALKIN:
            plate = L["walkin"]
        tot, paid = p.get("total_amount") or 0, p.get("paid_amount") or 0
        rows.append(brv(p["shop_id"]) + [(p.get("created_at") or "")[:10], p.get("debtor_name") or cl.get("full_name") or "",
                    p.get("debtor_phone") or cl.get("phone") or "", plate, tot, paid,
                    (tot - paid) if p.get("status") == "active" else 0, p.get("next_due_date"), _st(p.get("status"), lang)])
    rows.sort(key=lambda r: str(r[len(br)] or ""), reverse=True)
    bk.sheet(L["sh_debts"], br + [L["date"], L["name"], L["phone"], L["plate"], L["amount"], L["paid"], L["left"], L["due"],
             L["status"]], rows, money_cols=(L["amount"], L["paid"], L["left"]), widths={L["name"]: 22})
    plan_by_id = {p["id"]: p for p in plans}
    rows = []
    for pay in data.get("installment_payments") or []:
        p = plan_by_id.get(pay.get("plan_id")) or {}
        car = cars.get(p.get("car_id")) or {}
        cl = clients.get(car.get("client_id")) or {}
        rows.append([pay.get("paid_date") or pay.get("created_at"), p.get("debtor_name") or cl.get("full_name") or "",
                     car.get("plate_number") if car.get("plate_number") != WALKIN else L["walkin"], pay.get("amount"),
                     L["card"] if pay.get("method") == "card" else L["cash"],
                     _st(pay.get("status"), lang), staff.get(pay.get("employee_id")) or ""])
    rows.sort(key=lambda x: str(x[0] or ""), reverse=True)
    bk.sheet(L["sh_debt_pays"], [L["date"], L["name"], L["plate"], L["amount"], L["pay_how"], L["status"], L["who"]], rows,
             money_cols=(L["amount"],), widths={L["name"]: 22})

    # --- Расходы
    rows = [brv(e["shop_id"]) + [e.get("expense_date"), e.get("category") or "", e.get("name") or "", e.get("amount")]
            for e in data.get("expense_entries") or []]
    rows.sort(key=lambda r: str(r[len(br)] or ""), reverse=True)
    bk.sheet(L["sh_expenses"], br + [L["date"], L["category"], L["name"], L["amount"]], rows, money_cols=(L["amount"],),
             widths={L["name"]: 30, L["category"]: 18})

    # --- Команда, касса и зарплаты
    rows = [brv(u["shop_id"]) + [u.get("full_name") or "", u.get("username") or "", u.get("role") or "", u.get("position") or "",
            u.get("salary_fixed"), _num(u.get("pct_goods")), _num(u.get("pct_work")), yn[bool(u.get("is_active", 1))]]
            for u in data.get("shop_users") or []]
    bk.sheet(L["sh_team"], br + [L["name"], "Логин" if lang == "ru" else "Login", L["role"], L["position"], L["salary"],
             L["pct_goods"], L["pct_work"], L["active"]], rows, money_cols=(L["salary"],), widths={L["name"]: 22})
    rows = []
    for c in data.get("cash_handovers") or []:
        rows.append([c.get("created_at"), "Касса" if lang == "ru" else "Kassa", c.get("employee_name") or staff.get(c.get("employee_id")) or "",
                     c.get("amount"), c.get("expected"), _st(c.get("status"), lang), c.get("note") or ""])
    for s in data.get("salary_ops") or []:
        rows.append([s.get("created_at"), (s.get("kind") or "") + (f" · {s['period']}" if s.get("period") else ""),
                     s.get("employee_name") or staff.get(s.get("employee_id")) or "", s.get("amount"), None,
                     _st(s.get("status"), lang), s.get("note") or ""])
    rows.sort(key=lambda x: str(x[0] or ""), reverse=True)
    bk.sheet(L["sh_cash"], [L["date"], L["kind"], L["employee"], L["amount"], L["expected"], L["status"], L["notes"]], rows,
             money_cols=(L["amount"], L["expected"]), widths={L["employee"]: 22})

    # --- Закрытие дня
    rows = [brv(d["shop_id"]) + [d.get("day"), d.get("revenue"), d.get("cash"), d.get("card"), d.get("expenses"),
            d.get("expected"), d.get("counted"), d.get("diff"), d.get("closed_by") or "", d.get("note") or ""]
            for d in data.get("day_closings") or []]
    rows.sort(key=lambda r: str(r[len(br)] or ""), reverse=True)
    bk.sheet(L["sh_closings"], br + [L["date"], L["revenue"], L["cash"], L["card"], L["expenses"], L["expected"],
             L["counted"], L["diff"], L["who"], L["notes"]], rows,
             money_cols=(L["revenue"], L["cash"], L["card"], L["expenses"], L["expected"], L["counted"], L["diff"]))

    # --- Отработка (замеры; продажи отработки — на листе «Замены»)
    rows = [brv(u["shop_id"]) + [u.get("day"), _num(u.get("measured")), _num(u.get("expected")), _num(u.get("delta")),
            u.get("by_name") or "", u.get("note") or ""] for u in data.get("used_oil_checks") or []]
    rows.sort(key=lambda r: str(r[len(br)] or ""), reverse=True)
    bk.sheet(L["sh_used_oil"], br + [L["date"], L["measured"], L["expected"], L["diff"], L["who"], L["notes"]], rows)

    # --- Отзывы
    rows = [brv(r["shop_id"]) + [(r.get("created_at") or "")[:10], _num(r.get("rating")), r.get("car_label") or "",
            r.get("author") or "", r.get("tags") or "", r.get("comment") or "", r.get("reply") or ""]
            for r in data.get("reviews") or []]
    rows.sort(key=lambda r: str(r[len(br)] or ""), reverse=True)
    bk.sheet(L["sh_reviews"], br + [L["date"], L["rating"], L["model"], L["name"], "Теги" if lang == "ru" else "Teglar",
             L["comment"], L["reply"]], rows, widths={L["comment"]: 40})

    # --- Статистика по месяцам (те же формулы, что в разделе «Отчёты»)
    first_seen = {}
    for oc in changes:
        car = cars.get(oc["car_id"]) or {}
        if car.get("plate_number") == WALKIN or not oc.get("change_date"):
            continue
        key = (car.get("shop_id"), car.get("client_id"))
        if key not in first_seen or oc["change_date"] < first_seen[key]:
            first_seen[key] = oc["change_date"]
    months = []
    y, m = today.year, today.month
    for _ in range(STATS_MONTHS):
        months.append((y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    first_month = dates[0][:7] if dates else today.strftime("%Y-%m")
    by_month = {}
    for oc in changes:
        k = ((oc.get("change_date") or "")[:7], (cars.get(oc["car_id"]) or {}).get("shop_id"))
        by_month.setdefault(k, []).append(oc)
    exp_month = {}
    for e in data.get("expense_entries") or []:
        k = ((e.get("expense_date") or "")[:7], e.get("shop_id"))
        exp_month[k] = exp_month.get(k, 0) + (e.get("amount") or 0)
    new_month = {}
    for (s_id, _c), d in first_seen.items():
        new_month[(d[:7], s_id)] = new_month.get((d[:7], s_id), 0) + 1
    rows = []
    for (y, m) in months:
        ym = f"{y:04d}-{m:02d}"
        if ym < first_month:
            break
        d_from = f"{ym}-01"
        d_to = f"{ym}-31"
        for sid in shops:
            sub = by_month.get((ym, sid)) or []
            money_rows = [oc for oc in sub if oc.get("cost") is not None]
            revenue = sum(oc["cost"] for oc in money_rows)
            # как в «Отчётах»: машины и продажи без машины — отдельно, чек — по машинам
            visits = [oc for oc in money_rows if oc.get("car_id") not in walkin_cars]
            cnt = sum(1 for oc in sub if oc.get("car_id") not in walkin_cars)
            sales_n = sum(1 for oc in sub if oc.get("car_id") in walkin_cars and oc.get("service_type") == "sale")
            # средний чек — без бесплатных визитов
            avg = db._avg_check(sum(oc["cost"] for oc in visits), sum(1 for oc in visits if oc["cost"] > 0))
            cash = sum(oc.get("cash_amount") or 0 for oc in money_rows)
            card = sum(oc.get("card_amount") or 0 for oc in money_rows)
            new = new_month.get((ym, sid), 0)
            exp = exp_month.get((ym, sid), 0)
            line = ([ym] + ([sname(sid)] if multi else []) + [cnt, sales_n, revenue, cash, card,
                    avg or None, new, exp])
            if not hide_costs:
                pb = db.get_profit_breakdown(sid, d_from, d_to)
                line += [pb["goods_profit"], pb["services"], pb["profit"] - exp, pb["unpriced"] or None]
            rows.append(line)
    h = [L["month"]] + br + [L["changes_n"], L["walkin"], L["revenue"], L["cash"], L["card"],
                             "Средний чек" if lang == "ru" else "O'rtacha chek", L["new_clients"], L["expenses"]]
    if not hide_costs:
        h += [L["goods_profit"], L["services"], L["net"], L["unpriced"]]
    bk.sheet(L["sh_stats"], h, rows, money_cols=tuple(h[1 + len(br) + 2:]),
             widths={L["month"]: 10})

    # --- Товары (продажи за всё время и за 30 дней)
    agg = {}
    d30 = (today - timedelta(days=29)).isoformat()
    for oc in changes:
        for it in _items(oc.get("items_json"), hide_costs):
            name = it.get("brand") or it.get("name") or ""
            if not name or it.get("own"):   # своё масло клиента точка не продавала
                continue
            key = (_cat(it.get("key"), lang, it.get("name") or ""), name)
            a = agg.setdefault(key, {"n": 0, "qty": 0, "sum": 0, "profit": 0, "q30": 0, "s30": 0})
            q = it.get("qty") or 0
            a["n"] += 1
            a["qty"] += q
            a["sum"] += it.get("total") or 0
            if (oc.get("change_date") or "") >= d30:
                a["q30"] += q
                a["s30"] += it.get("total") or 0
            if not hide_costs and it.get("cost_price") is not None:
                a["profit"] += (it.get("total") or 0) - q * it["cost_price"]
    rows = []
    for (cat, name), a in sorted(agg.items(), key=lambda kv: -kv[1]["sum"]):
        line = [cat, name, a["n"], _num(round(a["qty"], 2)), round(a["sum"]), _num(round(a["q30"], 2)), round(a["s30"])]
        if not hide_costs:
            line.append(round(a["profit"]))
        rows.append(line)
    s30 = "30 дней" if lang == "ru" else "30 kun"
    h = [L["category"], L["product"], L["sales_n"], L["sold_qty"], L["revenue"], f"{L['sold_qty']} ({s30})",
         f"{L['revenue']} ({s30})"]
    if not hide_costs:
        h.append(L["profit"])
    bk.sheet(L["sh_top"], h, rows, money_cols=(L["revenue"], f"{L['revenue']} ({s30})", L["profit"]),
             widths={L["product"]: 32, L["category"]: 18})

    # сводка за 7 дней — для еженедельного сообщения
    d7 = (today - timedelta(days=6)).isoformat()
    week = [oc for oc in changes if (oc.get("change_date") or "") >= d7]
    summary = {
        "changes": sum(1 for oc in week if (oc.get("service_type") or "") != "used_oil"
                       and (cars.get(oc["car_id"]) or {}).get("plate_number") != WALKIN),
        "revenue": sum(oc.get("cost") or 0 for oc in week),
        "new": sum(1 for d in first_seen.values() if d >= d7),
    }
    return bk.to_bytes(), summary


# ---------------------------------------------------------------- архив

def build_archive(shop: dict, lang: str = None, hide_costs: bool = None, today: date = None) -> dict:
    """Собрать ZIP для точки. shop — строка shops. Возвращает
    {bytes, filename, size, hash, summary}. Ничего не пишет на диск."""
    lang = lang or (shop.get("language") if shop.get("language") in TEXT else "ru")
    if hide_costs is None:
        hide_costs = shop.get("role") == "branch"
    today = today or date.today()
    ids = network_ids(shop)
    data = collect(ids, hide_costs)
    fp = fingerprint(data)
    xlsx, summary = build_workbook(data, lang, hide_costs, today)
    base = f"OilBook_{safe_name(shop.get('shop_name') or shop.get('username'))}_{today.isoformat()}"
    payload = {"format": "oilbook-full-export", "version": 1, "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "shop_id": shop["id"], "network_ids": ids, "costs_hidden": bool(hide_costs), "tables": data}
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr(f"{base}.xlsx", xlsx)
        z.writestr("data.json", body)
    out = buf.getvalue()
    if len(out) > TG_MAX_BYTES:
        # очень большая сеть: оставляем только Excel (он сам уже сжат)
        logger.warning(f"Архив точки {shop['id']} больше лимита ({len(out)} байт) — без data.json")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{base}.xlsx", xlsx)
        out = buf.getvalue()
    return {"bytes": out, "filename": f"{base}.zip", "size": len(out), "hash": fp, "summary": summary}


# ---------------------------------------------------------------- авто-отправка

def freq_of(shop: dict) -> str:
    f = shop.get("backup_freq") or DEFAULT_FREQ
    return f if f in FREQS else DEFAULT_FREQ


def due_shops(kind: str) -> list:
    """Кому слать сейчас. kind='daily' — ночная тихая копия (кроме
    понедельника), kind='weekly' — понедельник утром, со звуком."""
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT * FROM shops WHERE role='shop' AND is_active=1 AND COALESCE(is_demo, 0)=0
              AND COALESCE(notify_telegram_id, '') != '' ORDER BY id
        """).fetchall()
    out = []
    for r in rows:
        s = dict(r)
        f = freq_of(s)
        if f == "off":
            continue
        if kind == "daily" and f != "daily":
            continue
        out.append(s)
    return out


def caption(shop: dict, arch: dict, kind: str, lang: str) -> str:
    L = texts(lang)
    name = shop.get("shop_name") or shop.get("username") or "OilBook"
    size = size_label(arch["size"], lang)
    if kind == "weekly":
        s = arch["summary"]
        return L["caption_weekly"].format(shop=name, size=size, changes=s["changes"],
                                          revenue=money(s["revenue"]), new=s["new"])
    return L["caption_daily"].format(shop=name, size=size, day=date.today().strftime("%d.%m.%Y"))


@db._serialized
def mark_sent(shop_id: int, fp: str):
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET backup_hash=?, backup_sent_at=? WHERE id=?",
                     (fp, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), shop_id))
        conn.commit()


@db._serialized
def set_freq(shop_id: int, freq: str) -> bool:
    if freq not in FREQS:
        return False
    with db.get_conn() as conn:
        cur = conn.execute("UPDATE shops SET backup_freq=? WHERE id=?", (freq, shop_id))
        conn.commit()
        return cur.rowcount > 0
