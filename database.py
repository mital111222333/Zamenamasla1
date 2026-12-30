"""
База данных системы учёта замены масла — мультитенантная версия.

Каждая точка замены масла (shop) — отдельный аккаунт с логином/паролем.
Все клиенты, машины, история и рассылки помечены shop_id и физически не
пересекаются между точками: КАЖДЫЙ запрос ниже, читающий или пишущий
клиентские данные, фильтруется по shop_id — это единственная гарантия
изоляции (не интерфейс, а сама база).

Роли:
- 'admin' — платформенный администратор: создаёт/включает/выключает точки,
  не видит клиентских данных ни одной точки.
- 'shop'  — обычная точка замены масла: видит и редактирует только свои
  данные.
"""

import os
import time as _time

# Серверы (Render, Railway) живут по UTC, а точки — по Ташкенту (UTC+5). Без
# этого с 00:00 до 05:00 «сегодня» на сервере было бы ещё вчера: записи и
# статистика «Сегодня/неделя» уезжали бы на предыдущий день. Переопределить
# можно переменной окружения TZ.
os.environ.setdefault("TZ", "Asia/Tashkent")
try:
    _time.tzset()
except AttributeError:  # Windows — tzset нет; для локального запуска не критично
    pass

import json
import re
import math
import sqlite3
import threading
import functools
import secrets
import hashlib
import base64
from datetime import datetime, timedelta
from contextlib import contextmanager
from dateutil.relativedelta import relativedelta
from werkzeug.security import generate_password_hash, check_password_hash
from cryptography.fernet import Fernet, InvalidToken

DB_PATH = os.environ.get("DB_PATH", "oil_bot.db")

# Пароли точек хранятся ДВАЖДЫ: как необратимый хэш (для проверки входа —
# это правильный, безопасный способ) и отдельно в обратимо зашифрованном виде
# (чтобы ты, как платформенный админ, мог посмотреть пароль в /admin, если
# точка его забудет). Ключ шифрования выводится из SECRET_KEY — той же
# переменной окружения, что уже используется для входа на сайт, отдельно
# задавать ничего не нужно.
_fernet_key = base64.urlsafe_b64encode(
    hashlib.sha256((os.environ.get("SECRET_KEY") or "insecure-dev-key").encode()).digest()
)
_cipher = Fernet(_fernet_key)


def _encrypt_password(password: str) -> str:
    return _cipher.encrypt(password.encode()).decode()


def _decrypt_password(token: str):
    if not token:
        return None
    try:
        return _cipher.decrypt(token.encode()).decode()
    except (InvalidToken, ValueError, TypeError):
        return None

MAX_FOLLOWUP_REMINDERS = 6
FOLLOWUP_INTERVAL_DAYS = 14
# долг по рассрочке: напоминание в день платежа, потом раз в N дней, пока не оплатят
DEBT_REPEAT_DAYS = 3
# масло АКПП/КПП: срок следующей замены по умолчанию (мастер может поменять)
ATF_DEFAULT_MONTHS = 6
ATF_DEFAULT_KM = 40000
ATF_FIELDS = ("atf_next_date", "atf_next_mileage", "atf_interval_months", "atf_reminder_count",
              "atf_last_reminder_date")

# Аккаунт-бутстрап при самом первом запуске (создаётся один раз, если таблица
# shops ещё пуста) — чтобы не потерять уже работавшую точку при обновлении.
BOOTSTRAP_ADMIN_USERNAME = os.environ.get("PLATFORM_ADMIN_USERNAME", "admin")
BOOTSTRAP_ADMIN_PASSWORD = os.environ.get("PLATFORM_ADMIN_PASSWORD", "")
BOOTSTRAP_SHOP_USERNAME = os.environ.get("SITE_USERNAME", "shop1")
BOOTSTRAP_SHOP_PASSWORD = os.environ.get("SITE_PASSWORD", "")
BOOTSTRAP_SHOP_NAME = os.environ.get("SHOP_NAME", "Пункт замены масла")
BOOTSTRAP_SHOP_PHONE = os.environ.get("SHOP_PHONE", "")
BOOTSTRAP_SHOP_ADDRESS = os.environ.get("SHOP_ADDRESS", "")
BOOTSTRAP_SHOP_HOURS = os.environ.get("SHOP_HOURS", "")
BOOTSTRAP_SHOP_LAT = os.environ.get("SHOP_LAT", "")
BOOTSTRAP_SHOP_LON = os.environ.get("SHOP_LON", "")
BOOTSTRAP_NOTIFY_TELEGRAM_ID = os.environ.get("ADMIN_TELEGRAM_ID", "")


def init_db():
    with get_conn() as conn:
        # WAL: чтение (статистика, списки) больше не блокирует запись и наоборот
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        cur = conn.cursor()

        cur.execute("""
        CREATE TABLE IF NOT EXISTS shops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'shop',
            shop_name TEXT,
            phone TEXT,
            address TEXT,
            hours TEXT,
            lat REAL,
            lon REAL,
            anpr_token TEXT UNIQUE,
            notify_telegram_id TEXT,
            language TEXT DEFAULT 'ru',
            password_plain TEXT,
            sms_enabled INTEGER DEFAULT 0,
            eskiz_email TEXT,
            eskiz_password TEXT,
            warehouse_enabled INTEGER DEFAULT 0,
            client_group TEXT,
            parent_shop_id INTEGER,
            usd_rate REAL,
            card_number TEXT,
            owner_link_token TEXT UNIQUE,
            is_active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT (datetime('now'))
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS clients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL DEFAULT 1,
            telegram_id INTEGER,
            phone TEXT,
            full_name TEXT,
            link_token TEXT UNIQUE NOT NULL,
            linked_at TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS cars (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL DEFAULT 1,
            plate_number TEXT NOT NULL,
            client_id INTEGER NOT NULL,
            car_brand TEXT,
            car_model TEXT,
            passport_token TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (client_id) REFERENCES clients(id),
            UNIQUE (shop_id, plate_number)
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS oil_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            car_id INTEGER NOT NULL,
            change_date TEXT NOT NULL,
            mileage INTEGER,
            service_type TEXT DEFAULT 'Замена масла',
            oil_brand TEXT,
            filter_changed INTEGER DEFAULT 0,
            cost INTEGER,
            cash_amount INTEGER,
            card_amount INTEGER,
            interval_months INTEGER,
            interval_unit TEXT DEFAULT 'months',
            next_mileage INTEGER,
            items_json TEXT,
            next_change_date TEXT,
            notes TEXT,
            reminder_count INTEGER DEFAULT 0,
            last_reminder_date TEXT,
            status TEXT DEFAULT 'active',
            FOREIGN KEY (car_id) REFERENCES cars(id)
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS broadcasts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL DEFAULT 1,
            message TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            total_sent INTEGER DEFAULT 0,
            total_failed INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now')),
            finished_at TEXT
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS shop_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            password_plain TEXT,
            full_name TEXT,
            role TEXT NOT NULL DEFAULT 'employee',
            is_active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT (datetime('now'))
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS installment_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            car_id INTEGER NOT NULL,
            oil_change_id INTEGER,
            total_amount INTEGER NOT NULL,
            paid_amount INTEGER NOT NULL DEFAULT 0,
            installment_amount INTEGER NOT NULL,
            interval_days INTEGER NOT NULL,
            next_due_date TEXT NOT NULL,
            last_reminder_date TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (car_id) REFERENCES cars(id)
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS installment_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            paid_date TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (plan_id) REFERENCES installment_plans(id)
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS password_reset_codes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            code TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now'))
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS recurring_expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            name TEXT,
            amount INTEGER NOT NULL,
            day_of_month INTEGER NOT NULL,
            next_due_date TEXT NOT NULL,
            last_reminder_date TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT DEFAULT (datetime('now'))
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS expense_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            recurring_expense_id INTEGER,
            category TEXT NOT NULL,
            name TEXT,
            amount INTEGER NOT NULL,
            expense_date TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now'))
        )
        """)

        # --- индексы на часто используемые поля — чтобы поиск оставался
        # быстрым по мере роста числа точек, клиентов и записей. Безопасно
        # выполнять при каждом запуске (IF NOT EXISTS) и на уже существующих
        # базах — данные не трогаются, только ускоряется поиск. ---
        cur.execute("CREATE INDEX IF NOT EXISTS idx_clients_shop ON clients(shop_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_cars_shop ON cars(shop_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_cars_plate_only ON cars(plate_number)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_cars_client ON cars(client_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_oil_changes_car ON oil_changes(car_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_oil_changes_car_date ON oil_changes(car_id, change_date, id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_oil_changes_status_next ON oil_changes(status, next_change_date)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_broadcasts_shop ON broadcasts(shop_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_shop_users_shop ON shop_users(shop_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_installment_plans_shop ON installment_plans(shop_id, status)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_installment_plans_due ON installment_plans(status, next_due_date)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_installment_payments_plan ON installment_payments(plan_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_reset_codes_shop ON password_reset_codes(shop_id, used, expires_at)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_recurring_expenses_shop ON recurring_expenses(shop_id, status)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_recurring_expenses_due ON recurring_expenses(status, next_due_date)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_expense_entries_shop ON expense_entries(shop_id, expense_date)")

        conn.commit()
        _migrate(conn)
        _migrate_subscription(conn)
        _migrate_name_aliases(conn)
        _migrate_daily_km(conn)
        _migrate_client_documents(conn)
        _migrate_course(conn)
        _migrate_registration(conn)
        _migrate_referral(conn)
        _migrate_vin(conn)
        _migrate_debts(conn)
        _migrate_usd(conn)
        _migrate_cash(conn)
        _migrate_team(conn)
        _migrate_action_log(conn)
        _migrate_digest(conn)
        _migrate_calls(conn)
        _migrate_day_close(conn)
        _migrate_car_queue(conn)
        _migrate_stats_next(conn)
        _migrate_used_oil(conn)
        _migrate_winback(conn)
        _migrate_carhist(conn)
        _migrate_points(conn)
        _migrate_wh_hub(conn)
        _migrate_trial14(conn)
        import prices
        prices.migrate(conn)
        import supplier_ledger
        supplier_ledger.migrate(conn)
        _migrate_noncash_expenses(conn)
        _repair_writeoff_cash(conn)
        _migrate_plate_letters(conn)
        _oc_cols = {r[1] for r in conn.execute("PRAGMA table_info(oil_changes)").fetchall()}
        if "offline_saved" not in _oc_cols:
            # 1 — замену внесли без интернета, на сервер она пришла позже
            conn.execute("ALTER TABLE oil_changes ADD COLUMN offline_saved INTEGER")
            conn.commit()
        _bootstrap_accounts(conn)
    # у филиалов пустые цены закупки берём у главного (тот же товар) — один раз
    # заполняет пропуски в уже существующих данных, дальше это пустая проверка
    try:
        with get_conn() as conn:
            branch_ids = [r["id"] for r in conn.execute(
                "SELECT id FROM shops WHERE role='branch' AND parent_shop_id IS NOT NULL").fetchall()]
        for bid in branch_ids:
            sync_network_purchase(bid)
    except Exception:
        pass  # синхронизация цен не должна мешать запуску


def _migrate(conn):
    """Аккуратно доводит уже существующую (более старую) базу до текущей
    схемы, ничего не удаляя. Безопасно вызывать многократно."""

    # --- восстановление после возможного сбоя посреди прошлой миграции cars
    # (например, процесс перезапустился ровно между RENAME и DROP) ---
    leftover = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='cars_old'"
    ).fetchone()
    if leftover:
        cars_count = conn.execute("SELECT COUNT(*) as c FROM cars").fetchone()["c"]
        old_count = conn.execute("SELECT COUNT(*) as c FROM cars_old").fetchone()["c"]
        if cars_count == 0 and old_count > 0:
            conn.execute("DROP TABLE cars")
            conn.execute("ALTER TABLE cars_old RENAME TO cars")
        else:
            conn.execute("DROP TABLE cars_old")

    # --- shops: добавляем language, если его ещё нет (старые точки получают 'ru') ---
    shop_cols = {row["name"] for row in conn.execute("PRAGMA table_info(shops)").fetchall()}
    if "language" not in shop_cols:
        conn.execute("ALTER TABLE shops ADD COLUMN language TEXT DEFAULT 'ru'")
    shop_cols.add("language")
    # обучение для мастеров: у точек, зарегистрированных ДО появления этой
    # колонки, — 0 (курс открыт, как и раньше). Новые точки с саморегистрации
    # получают 1: курс (кроме 1-го модуля) открывается в подарок после оплаты
    # 12 месяцев или «Безлимита» — и остаётся навсегда
    if "course_gate" not in shop_cols:
        conn.execute("ALTER TABLE shops ADD COLUMN course_gate INTEGER DEFAULT 0")
    shop_cols.add("course_gate")

    new_shop_cols = {
        "password_plain": "TEXT",
        "sms_enabled": "INTEGER DEFAULT 0",
        "eskiz_email": "TEXT",
        "eskiz_password": "TEXT",
        "warehouse_enabled": "INTEGER DEFAULT 0",
        "client_group": "TEXT",
        "parent_shop_id": "INTEGER",
        "usd_rate": "REAL",
        "card_number": "TEXT",
        "owner_link_token": "TEXT",
        # скидка (%) на расходник, который табло у входа советует поменять
        "offer_pct": "INTEGER DEFAULT 0",
        # «Склад магазина»: основной склад + витрина/магазин в одном аккаунте
        "store_enabled": "INTEGER DEFAULT 0",
        # направления точки, кроме масла: шиномонтаж и автозапчасти
        "tire_enabled": "INTEGER DEFAULT 0",
        "parts_enabled": "INTEGER DEFAULT 0",
        # бета-тест: точка видит новые функции раньше всех (features.py)
        "is_beta": "INTEGER DEFAULT 0",
        # пробная точка с демо-данными (создаётся в админке, не настоящий клиент)
        "is_demo": "INTEGER DEFAULT 0",
        # Telegram-никнейм владельца (без @) — кнопка «написать» в админке
        "tg_username": "TEXT",
        # 1 = показать новой точке подсказки «С чего начать» (до «Tushunarli»)
        "start_tips": "INTEGER DEFAULT 0",
        # полный архив данных в Telegram владельцу (full_export.py):
        # daily / weekly / off; отпечаток и время последней отправки
        "backup_freq": "TEXT DEFAULT 'daily'",
        "backup_hash": "TEXT",
        "backup_sent_at": "TEXT",
    }
    for col, ddl in new_shop_cols.items():
        if col not in shop_cols:
            conn.execute(f"ALTER TABLE shops ADD COLUMN {col} {ddl}")
    if "start_tips" not in shop_cols:
        # уже работающим точкам подсказки не нужны; пробной (бета) — показать,
        # чтобы владелец платформы проверил, как их увидит новая точка
        conn.execute("UPDATE shops SET start_tips=1 WHERE COALESCE(is_beta, 0)=1")

    # --- новые функции включаются переключателем: off / beta / all (features.py)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS feature_flags (
            key TEXT PRIMARY KEY,
            mode TEXT NOT NULL DEFAULT 'off',
            updated_at TEXT
        )
    """)
    # --- раскладка виджетов «Главной»: у каждой точки и каждого сотрудника своя
    conn.execute("""
        CREATE TABLE IF NOT EXISTS home_layouts (
            owner_key TEXT PRIMARY KEY,
            ids TEXT NOT NULL,
            updated_at TEXT
        )
    """)

    # --- у каждой точки должен быть токен для самостоятельной привязки
    # владельца к боту (взамен ручного ввода Telegram ID платформенным
    # админом) — генерируем недостающие, безопасно на каждом запуске
    rows_needing_token = conn.execute("SELECT id FROM shops WHERE owner_link_token IS NULL").fetchall()
    for row in rows_needing_token:
        conn.execute(
            "UPDATE shops SET owner_link_token=? WHERE id=?",
            (secrets.token_urlsafe(12), row["id"])
        )

    # --- склад: товары точки и история пополнений ---
    conn.execute("""
    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        category TEXT NOT NULL,
        name TEXT NOT NULL,
        unit TEXT NOT NULL DEFAULT 'l',
        stock_qty REAL NOT NULL DEFAULT 0,
        sell_price INTEGER,
        purchase_price INTEGER,
        is_active INTEGER DEFAULT 1,
        created_at TEXT DEFAULT (datetime('now'))
    )
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS stock_restocks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER NOT NULL,
        shop_id INTEGER NOT NULL,
        quantity REAL NOT NULL,
        purchase_price INTEGER,
        restock_date TEXT NOT NULL,
        created_at TEXT DEFAULT (datetime('now'))
    )
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS stock_transfers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        parent_shop_id INTEGER NOT NULL,
        from_shop_id INTEGER NOT NULL,
        to_shop_id INTEGER NOT NULL,
        from_product_id INTEGER NOT NULL,
        to_product_id INTEGER NOT NULL,
        quantity REAL NOT NULL,
        transfer_date TEXT NOT NULL,
        created_at TEXT DEFAULT (datetime('now'))
    )
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS stock_adjustments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        old_qty REAL NOT NULL,
        new_qty REAL NOT NULL,
        reason TEXT,
        adjust_date TEXT NOT NULL,
        created_at TEXT DEFAULT (datetime('now'))
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_adjustments_shop ON stock_adjustments(shop_id)")
    # --- «Склад магазина»: stock_qty — ВСЕГО товара у точки (как раньше),
    # shop_qty — сколько из этого лежит в магазине/на витрине. Основной склад
    # = stock_qty - shop_qty. Так стоимость склада, прибыль, перемещения в
    # филиалы и всё старое считается по-прежнему от общего остатка.
    prod_cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "shop_qty" not in prod_cols:
        conn.execute("ALTER TABLE products ADD COLUMN shop_qty REAL NOT NULL DEFAULT 0")
    # направление товара из «Прочих товаров»: '' — масло/общее, tire — шины
    # и диски, part — автозапчасти. Тип товара (category) не меняется.
    if "dir" not in prod_cols:
        conn.execute("ALTER TABLE products ADD COLUMN dir TEXT NOT NULL DEFAULT ''")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS store_moves (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        quantity REAL NOT NULL,
        batch TEXT,
        move_date TEXT NOT NULL,
        created_at TEXT DEFAULT (datetime('now'))
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_store_moves_shop ON store_moves(shop_id)")
    # в магазине не может лежать больше, чем всего есть у точки — что бы ни
    # уменьшило общий остаток (корректировка, перемещение в филиал и т.п.)
    conn.execute("""
    CREATE TRIGGER IF NOT EXISTS trg_products_shop_qty_clamp
    AFTER UPDATE OF stock_qty ON products
    WHEN NEW.shop_qty > MAX(NEW.stock_qty, 0)
    BEGIN
        UPDATE products SET shop_qty = MAX(NEW.stock_qty, 0) WHERE id = NEW.id;
    END
    """)

    # остатки — дробные (литры): после сотен списаний 4.5 + 3.8 + … в базе
    # копилась «хвостовая» ошибка (-419.30000000000024, 0.0000000001 вместо 0),
    # и товар с остатком «почти ноль» не считался закончившимся. Округляем до
    # тысячных при каждом изменении и один раз — всё, что уже накопилось.
    conn.execute("""
    CREATE TRIGGER IF NOT EXISTS trg_products_qty_round
    AFTER UPDATE OF stock_qty, shop_qty ON products
    WHEN NEW.stock_qty <> ROUND(NEW.stock_qty, 3) OR NEW.shop_qty <> ROUND(NEW.shop_qty, 3)
    BEGIN
        UPDATE products SET stock_qty = ROUND(NEW.stock_qty, 3), shop_qty = ROUND(NEW.shop_qty, 3) WHERE id = NEW.id;
    END
    """)
    conn.execute("UPDATE products SET stock_qty = ROUND(stock_qty, 3) WHERE stock_qty <> ROUND(stock_qty, 3)")
    conn.execute("UPDATE products SET shop_qty = ROUND(shop_qty, 3) WHERE shop_qty <> ROUND(shop_qty, 3)")

    tr_cols = [r[1] for r in conn.execute("PRAGMA table_info(stock_transfers)").fetchall()]
    if "batch" not in tr_cols:
        conn.execute("ALTER TABLE stock_transfers ADD COLUMN batch TEXT")

    # --- коды восстановления пароля: счётчик неверных попыток ---
    rc_cols = {r[1] for r in conn.execute("PRAGMA table_info(password_reset_codes)").fetchall()}
    if "attempts" not in rc_cols:
        conn.execute("ALTER TABLE password_reset_codes ADD COLUMN attempts INTEGER DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_transfers_from ON stock_transfers(from_shop_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_transfers_to ON stock_transfers(to_shop_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_products_shop ON products(shop_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_products_shop_category ON products(shop_id, category)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_restocks_shop ON stock_restocks(shop_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_restocks_product ON stock_restocks(product_id)")

    # --- поставщики и заказы поставщику ---
    conn.execute("""
    CREATE TABLE IF NOT EXISTS suppliers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        phone TEXT,
        telegram TEXT,
        contact TEXT,
        delivery_days TEXT,
        note TEXT,
        is_active INTEGER DEFAULT 1,
        created_at TEXT DEFAULT (datetime('now'))
    )
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS supplier_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        supplier_id INTEGER,
        number INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'draft',
        note TEXT,
        created_at TEXT DEFAULT (datetime('now', 'localtime')),
        sent_at TEXT,
        received_at TEXT,
        done_at TEXT
    )
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS supplier_order_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        unit TEXT NOT NULL DEFAULT 'l',
        qty_ordered REAL NOT NULL DEFAULT 0,
        qty_received REAL,
        purchase_price INTEGER,
        alloc_json TEXT,
        dist_json TEXT
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_suppliers_shop ON suppliers(shop_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_supplier_orders_shop ON supplier_orders(shop_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_supplier_order_lines_order ON supplier_order_lines(order_id)")
    pr_cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "supplier_id" not in pr_cols:
        conn.execute("ALTER TABLE products ADD COLUMN supplier_id INTEGER")
    sup_cols = {r[1] for r in conn.execute("PRAGMA table_info(suppliers)").fetchall()}
    if "tg_chat_id" not in sup_cols:
        conn.execute("ALTER TABLE suppliers ADD COLUMN tg_chat_id TEXT")
    if "link_token" not in sup_cols:
        conn.execute("ALTER TABLE suppliers ADD COLUMN link_token TEXT")
    if "pay_days" not in sup_cols:
        conn.execute("ALTER TABLE suppliers ADD COLUMN pay_days INTEGER")
    if "debt_reminded_at" not in sup_cols:
        conn.execute("ALTER TABLE suppliers ADD COLUMN debt_reminded_at TEXT")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS supplier_payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        supplier_id INTEGER NOT NULL,
        kind TEXT NOT NULL DEFAULT 'payment',
        amount INTEGER NOT NULL,
        pay_date TEXT NOT NULL,
        note TEXT,
        order_id INTEGER,
        created_at TEXT DEFAULT (datetime('now'))
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_supplier_payments_sup ON supplier_payments(supplier_id)")
    # --- расчёты с поставщиком: курс доллара фиксируется в каждой операции,
    # чтобы эквивалент в $ через годы оставался тем, что был в день операции ---
    sp_cols = {r[1] for r in conn.execute("PRAGMA table_info(supplier_payments)").fetchall()}
    if "usd_rate" not in sp_cols:
        conn.execute("ALTER TABLE supplier_payments ADD COLUMN usd_rate REAL")
        # старые записи (до этой версии) — курс точки на момент обновления
        conn.execute("""UPDATE supplier_payments SET usd_rate =
                        (SELECT usd_rate FROM shops WHERE shops.id = supplier_payments.shop_id)
                        WHERE usd_rate IS NULL""")
    for col, ddl in (("currency", "TEXT DEFAULT 'UZS'"), ("amount_usd_cents", "INTEGER"), ("method", "TEXT"),
                     ("status", "TEXT DEFAULT 'active'"), ("cancel_reason", "TEXT"), ("cancelled_at", "TEXT"),
                     ("client_token", "TEXT")):
        if col not in sp_cols:
            conn.execute(f"ALTER TABLE supplier_payments ADD COLUMN {col} {ddl}")
    conn.execute("UPDATE supplier_payments SET status='active' WHERE status IS NULL")
    conn.execute("UPDATE supplier_payments SET currency='UZS' WHERE currency IS NULL")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_supplier_payments_token "
                 "ON supplier_payments(shop_id, client_token) WHERE client_token IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_supplier_payments_shop_date ON supplier_payments(shop_id, supplier_id, pay_date)")
    so_cols = {r[1] for r in conn.execute("PRAGMA table_info(supplier_orders)").fetchall()}
    if "usd_rate" not in so_cols:
        conn.execute("ALTER TABLE supplier_orders ADD COLUMN usd_rate REAL")
        conn.execute("""UPDATE supplier_orders SET usd_rate =
                        (SELECT usd_rate FROM shops WHERE shops.id = supplier_orders.shop_id)
                        WHERE usd_rate IS NULL AND status IN ('received', 'done')""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_supplier_orders_sup ON supplier_orders(shop_id, supplier_id)")
    sup_cols2 = {r[1] for r in conn.execute("PRAGMA table_info(suppliers)").fetchall()}
    if "archived_at" not in sup_cols2:
        conn.execute("ALTER TABLE suppliers ADD COLUMN archived_at TEXT")
    rs_cols = {r[1] for r in conn.execute("PRAGMA table_info(stock_restocks)").fetchall()}
    if "order_id" not in rs_cols:
        conn.execute("ALTER TABLE stock_restocks ADD COLUMN order_id INTEGER")

    # --- защита от двойного сохранения замены при повторной отправке ---
    conn.execute("""CREATE TABLE IF NOT EXISTS add_request_tokens (
        shop_id INTEGER NOT NULL,
        token TEXT NOT NULL,
        result TEXT,
        created_at TEXT,
        PRIMARY KEY (shop_id, token)
    )""")

    # --- oil_changes: добавляем недостающие колонки (из более ранних версий) ---
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(oil_changes)").fetchall()}
    to_add = {
        "service_type": "TEXT DEFAULT 'Замена масла'",
        "filter_changed": "INTEGER DEFAULT 0",
        "cost": "INTEGER",
        "reminder_count": "INTEGER DEFAULT 0",
        "last_reminder_date": "TEXT",
        "interval_unit": "TEXT DEFAULT 'months'",
        "next_mileage": "INTEGER",
        "items_json": "TEXT",
        "cash_amount": "INTEGER",
        "card_amount": "INTEGER",
        # скидка клиенту: сумма в сумах (cost = позиции − скидка) и процент,
        # если скидку давали процентом (иначе NULL — «своя сумма»)
        "discount_amount": "INTEGER DEFAULT 0",
        "discount_pct": "REAL",
        # своё напоминание о масле АКПП/КПП (fluid_1): дата и пробег следующей
        # замены, счётчик напоминаний. Хранится в последней записи машины, как
        # и напоминание о моторном масле (next_change_date / next_mileage)
        "atf_next_date": "TEXT",
        "atf_next_mileage": "INTEGER",
        "atf_interval_months": "INTEGER",
        "atf_reminder_count": "INTEGER DEFAULT 0",
        "atf_last_reminder_date": "TEXT",
    }
    for col, ddl in to_add.items():
        if col not in cols:
            conn.execute(f"ALTER TABLE oil_changes ADD COLUMN {col} {ddl}")
    if "reminder_sent" in cols and "reminder_count" not in cols:
        conn.execute("UPDATE oil_changes SET reminder_count=reminder_sent WHERE reminder_count=0")
    if "cash_amount" not in cols:
        # старые записи (до появления разбивки нал/карта) считаем полностью
        # наличными — это было единственным способом оплаты на тот момент
        conn.execute("UPDATE oil_changes SET cash_amount=cost, card_amount=0 WHERE cost IS NOT NULL AND cash_amount IS NULL")

    # --- пароли больше нигде не хранятся в расшифровываемом виде (раньше
    # шифровались обратимо, чтобы платформенный админ мог их посмотреть).
    # Чистим то, что уже успело сохраниться раньше — идемпотентно, безопасно
    # выполнять на каждом запуске.
    conn.execute("UPDATE shops SET password_plain=NULL WHERE password_plain IS NOT NULL")
    conn.execute("UPDATE shop_users SET password_plain=NULL WHERE password_plain IS NOT NULL")

    # --- clients: старая схема имела UNIQUE(telegram_id) без учёта shop_id.
    # Это ломается, если один и тот же человек — клиент ДВУХ РАЗНЫХ,
    # независимых точек на этой платформе (обычное дело): второй раз
    # привязать тот же Telegram-аккаунт стало бы невозможно (ошибка базы).
    # Пересоздаём без ограничения на telegram_id: один Telegram может быть
    # привязан к разным точкам и к нескольким карточкам одной точки (своя
    # машина, жены, отца). linked_at нужен, чтобы понимать, к какой точке
    # клиент привязывался последней (это и показывается по кнопкам бота).
    client_cols = {row["name"] for row in conn.execute("PRAGMA table_info(clients)").fetchall()}
    if "shop_id" not in client_cols:
        conn.execute("ALTER TABLE clients ADD COLUMN shop_id INTEGER NOT NULL DEFAULT 1")
        client_cols.add("shop_id")

    if "linked_at" not in client_cols:
        conn.execute("ALTER TABLE clients RENAME TO clients_old")
        conn.execute("""
        CREATE TABLE clients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL DEFAULT 1,
            telegram_id INTEGER,
            phone TEXT,
            full_name TEXT,
            link_token TEXT UNIQUE NOT NULL,
            linked_at TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        )
        """)
        old_client_cols = {row["name"] for row in conn.execute("PRAGMA table_info(clients_old)").fetchall()}
        common = [c for c in ["id", "shop_id", "telegram_id", "phone", "full_name", "link_token", "created_at"]
                  if c in old_client_cols]
        conn.execute(f"INSERT INTO clients ({', '.join(common)}) SELECT {', '.join(common)} FROM clients_old")
        # У кого telegram_id уже был проставлен раньше — считаем, что он и был "последней" привязкой
        conn.execute("UPDATE clients SET linked_at=created_at WHERE telegram_id IS NOT NULL")
        conn.execute("DROP TABLE clients_old")

    _migrate_family_garage(conn)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_clients_tg ON clients(telegram_id)")

    bc_cols = {row["name"] for row in conn.execute("PRAGMA table_info(broadcasts)").fetchall()}
    if "shop_id" not in bc_cols:
        conn.execute("ALTER TABLE broadcasts ADD COLUMN shop_id INTEGER NOT NULL DEFAULT 1")
    if "last_client_id" not in bc_cols:
        conn.execute("ALTER TABLE broadcasts ADD COLUMN last_client_id INTEGER NOT NULL DEFAULT 0")

    # --- cars: старая схема имела UNIQUE(plate_number) без shop_id — номер
    # мог принадлежать только одной точке во всей системе, что для
    # мультитенантности неверно (у двух разных точек может быть клиент с
    # одинаковым госномером). Пересоздаём таблицу с UNIQUE(shop_id, plate_number),
    # если ещё не сделано.
    car_cols = {row["name"] for row in conn.execute("PRAGMA table_info(cars)").fetchall()}
    if "shop_id" not in car_cols:
        conn.execute("ALTER TABLE cars RENAME TO cars_old")
        conn.execute("""
        CREATE TABLE cars (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL DEFAULT 1,
            plate_number TEXT NOT NULL,
            client_id INTEGER NOT NULL,
            car_brand TEXT,
            car_model TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (client_id) REFERENCES clients(id),
            UNIQUE (shop_id, plate_number)
        )
        """)
        old_cols = {row["name"] for row in conn.execute("PRAGMA table_info(cars_old)").fetchall()}
        common = [c for c in ["id", "plate_number", "client_id", "car_brand", "car_model", "created_at"] if c in old_cols]
        conn.execute(f"INSERT INTO cars (shop_id, {', '.join(common)}) SELECT 1, {', '.join(common)} FROM cars_old")
        conn.execute("DROP TABLE cars_old")

    # --- у каждой машины должен быть токен для публичной ссылки на
    # сервисный паспорт — проверяем заново (не по возможно устаревшему
    # car_cols выше, если только что была полная пересборка таблицы)
    car_cols_now = {row["name"] for row in conn.execute("PRAGMA table_info(cars)").fetchall()}
    if "passport_token" not in car_cols_now:
        conn.execute("ALTER TABLE cars ADD COLUMN passport_token TEXT")
    rows_needing_passport_token = conn.execute("SELECT id FROM cars WHERE passport_token IS NULL").fetchall()
    for row in rows_needing_passport_token:
        conn.execute("UPDATE cars SET passport_token=? WHERE id=?", (secrets.token_urlsafe(16), row["id"]))

    conn.commit()


def _bootstrap_accounts(conn):
    """При самом первом запуске (таблица shops ещё пуста) создаёт платформенного
    админа и точку №1 — так, чтобы уже работавшая (до мультитенантности) точка
    не потеряла доступ и продолжила использовать старые переменные окружения
    (SITE_USERNAME/SITE_PASSWORD/SHOP_NAME и т.д.) как логин своей точки."""
    existing = conn.execute("SELECT COUNT(*) as c FROM shops").fetchone()["c"]
    if existing > 0:
        return

    # ВАЖНО: точка №1 создаётся ПЕРВОЙ, чтобы получить id=1 — именно на
    # shop_id=1 миграция выше переносит все данные, созданные до перехода
    # на мультитенантность. Если поменять порядок местами, старые данные
    # окажутся привязаны не к той точке.
    shop_password = BOOTSTRAP_SHOP_PASSWORD or secrets.token_urlsafe(9)
    admin_password = BOOTSTRAP_ADMIN_PASSWORD or secrets.token_urlsafe(9)

    try:
        conn.execute("""
            INSERT INTO shops (username, password_hash, password_plain, role, shop_name, phone, address, hours, lat, lon,
                                anpr_token, notify_telegram_id, is_active, warehouse_enabled, store_enabled)
            VALUES (?, ?, NULL, 'shop', ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 1)
        """, (
            BOOTSTRAP_SHOP_USERNAME, generate_password_hash(shop_password),
            BOOTSTRAP_SHOP_NAME, BOOTSTRAP_SHOP_PHONE or None, BOOTSTRAP_SHOP_ADDRESS or None, BOOTSTRAP_SHOP_HOURS or None,
            float(BOOTSTRAP_SHOP_LAT) if BOOTSTRAP_SHOP_LAT else None,
            float(BOOTSTRAP_SHOP_LON) if BOOTSTRAP_SHOP_LON else None,
            secrets.token_urlsafe(8), BOOTSTRAP_NOTIFY_TELEGRAM_ID or None,
        ))
        conn.commit()
    except sqlite3.IntegrityError as e:
        print(f"ВНИМАНИЕ: не удалось создать точку №1 (логин уже занят?): {e}")

    try:
        conn.execute(
            "INSERT INTO shops (username, password_hash, password_plain, role, shop_name, is_active) "
            "VALUES (?, ?, NULL, 'admin', 'Платформа', 1)",
            (BOOTSTRAP_ADMIN_USERNAME, generate_password_hash(admin_password))
        )
        conn.commit()
    except sqlite3.IntegrityError as e:
        print(f"ВНИМАНИЕ: не удалось создать платформенного админа (логин совпадает с логином точки №1? "
              f"PLATFORM_ADMIN_USERNAME и SITE_USERNAME должны различаться): {e}")

    if not BOOTSTRAP_ADMIN_PASSWORD or not BOOTSTRAP_SHOP_PASSWORD:
        # Печатаем в лог Railway один раз — если пароли не заданы явно через
        # переменные окружения, иначе их будет неоткуда узнать.
        print("=" * 60)
        print("СОЗДАНЫ ПЕРВЫЕ АККАУНТЫ (сохраните эти данные!):")
        if not BOOTSTRAP_ADMIN_PASSWORD:
            print(f"  Платформенный админ: {BOOTSTRAP_ADMIN_USERNAME} / {admin_password}")
        if not BOOTSTRAP_SHOP_PASSWORD:
            print(f"  Точка №1:            {BOOTSTRAP_SHOP_USERNAME} / {shop_password}")
        print("=" * 60)


def make_compressed_backup(tag: str):
    """Снимок базы через backup API SQLite (безопасно во время работы) и
    сжатие gzip — копия становится в 4–6 раз меньше, поэтому в лимит
    Telegram (50 МБ на файл) база влезает намного дольше. Возвращает
    (путь_к_снимку, путь_к_сжатому_файлу); удалить оба — забота вызывающего."""
    import gzip
    import shutil
    raw = f"/tmp/oilbot_backup_{tag}.db"
    gz = raw + ".gz"
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(raw)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    with open(raw, "rb") as fi, gzip.open(gz, "wb", compresslevel=6) as fo:
        shutil.copyfileobj(fi, fo, 1024 * 1024)
    return raw, gz


BACKUP_PART_BYTES = 45 * 1024 * 1024  # Telegram принимает от бота файлы до 50 МБ


def split_backup(gz_path: str, part_bytes: int = BACKUP_PART_BYTES) -> list:
    """Копия больше лимита Telegram — режем её на части по part_bytes (просто
    кусками файла), иначе с ростом базы ночные копии перестали бы приходить
    вообще. Восстановить: в админке выбрать все части разом — сервер склеит
    их по порядку имён. Маленькая копия возвращается как есть ([gz_path]).
    Удалить части — забота вызывающего."""
    if os.path.getsize(gz_path) <= part_bytes:
        return [gz_path]
    parts = []
    with open(gz_path, "rb") as f:
        while True:
            chunk = f.read(part_bytes)
            if not chunk:
                break
            part = f"{gz_path}.part{len(parts) + 1:02d}"
            with open(part, "wb") as out:
                out.write(chunk)
            parts.append(part)
    return parts


# Один общий замок на все ЗАПИСИ в базу. Бот и веб-панель работают в одном
# процессе (разными потоками), поэтому замок надёжно выстраивает в очередь
# одновременные «прочитал — проверил — записал» с разных телефонов: без него
# два одновременных удаления одной записи возвращали товар на склад дважды,
# два платежа по долгу затирали друг друга, а склад мог уйти в минус.
# RLock — можно вызывать одну защищённую функцию из другой.
WRITE_LOCK = threading.RLock()


def _serialized(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        with WRITE_LOCK:
            return fn(*args, **kwargs)
    return wrapped


def get_add_token_result(shop_id, token):
    """Если замена с таким номером уже сохранена — вернуть её ответ (dict), иначе None."""
    if not token:
        return None
    with get_conn() as conn:
        row = conn.execute("SELECT result FROM add_request_tokens WHERE shop_id=? AND token=?",
                           (shop_id, str(token)[:64])).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["result"] or "{}")
    except Exception:
        return {}


def save_add_token_result(shop_id, token, result):
    """Запоминает номер отправки и ответ; заодно чистит записи старше 3 дней."""
    if not token:
        return
    with WRITE_LOCK, get_conn() as conn:
        conn.execute("INSERT OR REPLACE INTO add_request_tokens (shop_id, token, result, created_at) "
                     "VALUES (?, ?, ?, datetime('now'))",
                     (shop_id, str(token)[:64], json.dumps(result, ensure_ascii=False)))
        # 30 дней: замена, внесённая без интернета, может уйти на сервер через
        # несколько дней — повтор с тем же номером всё равно не создаст дубль
        conn.execute("DELETE FROM add_request_tokens WHERE created_at < datetime('now', '-30 days')")
        conn.commit()


def _ulower(v):
    return v.lower() if isinstance(v, str) else v


@contextmanager
def get_conn():
    # timeout/busy_timeout: если база на мгновение занята (резервная копия,
    # фоновая задача бота) — подождать до 30 с, а не сразу падать с ошибкой
    # «database is locked», как это было под нагрузкой.
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    # lower() в SQLite понимает только латиницу: «НЕКСИЯ» и «Нексия» для него разные
    conn.create_function("ulower", 1, _ulower, deterministic=True)
    try:
        yield conn
    finally:
        conn.close()


# Буквы, одинаковые на вид в кириллице и латинице. «01А123ВС», набранный русской
# клавиатурой, — та же машина, что «01A123BC»: раньше это были две разные
# карточки, и история, напоминания, очередь и камера у входа друг друга не видели.
_PLATE_LOOKALIKE = str.maketrans("АВЕКМНОРСТУХ", "ABEKMHOPCTYX")
# настоящие номера UZ (частные и юрлица), RU, KZ, KG, TJ — в них убираем и тире
_PLATE_REAL = re.compile(r"\d{2}[A-Z]\d{3}[A-Z]{2}|\d{5}[A-Z]{3}|[A-Z]\d{3}[A-Z]{2}\d{2,3}"
                         r"|\d{3}[A-Z]{2,3}\d{2}|\d{2}KG\d{3}[A-Z]{2,3}|\d{4}[A-Z]{2}\d{2}")


def plate_raw(plate) -> str:
    """Номер как набран: заглавные буквы, без пробелов."""
    return "".join(str(plate or "").upper().split())


def normalize_plate(plate) -> str:
    """Один вид для одного и того же номера, как бы его ни набрали. Пометки
    словами вместо номера («БЕЗ НОМЕРА», «ТРАКТОР-1») остаются как есть."""
    raw = plate_raw(plate)
    lat = raw.translate(_PLATE_LOOKALIKE)
    if not lat.isascii() or sum(ch.isdigit() for ch in lat) < 2:
        return raw
    solid = re.sub(r"[-._/|]", "", lat)
    return solid if _PLATE_REAL.fullmatch(solid) else lat


def _stored_plate(conn, shop_id: int, plate) -> str:
    """Под каким номером машина записана в этой точке. Обычно это общий вид, но
    если есть и старая карточка с русскими буквами (у другого владельца, сама не
    объединилась) — обращение к ней попадает в неё, а не в соседнюю."""
    raw, norm = plate_raw(plate), normalize_plate(plate)
    if raw != norm and conn.execute("SELECT 1 FROM cars WHERE shop_id=? AND plate_number=?",
                                    (shop_id, raw)).fetchone():
        return raw
    return norm


def _merge_same_car(conn, keep_id: int, dup_id: int) -> None:
    """Две карточки одной машины одного владельца → одна: вся история, долги,
    звонки и отзывы переходят в keep; напоминания остаются у последней записи."""
    for t in ("oil_changes", "installment_plans", "call_log", "nudge_log", "reviews"):
        conn.execute(f"UPDATE {t} SET car_id=? WHERE car_id=?", (keep_id, dup_id))
    dup = dict(conn.execute("SELECT * FROM cars WHERE id=?", (dup_id,)).fetchone())
    conn.execute("""UPDATE cars SET car_brand=COALESCE(NULLIF(car_brand, ''), ?), car_model=COALESCE(NULLIF(car_model, ''), ?),
                    vin=COALESCE(NULLIF(vin, ''), ?), passport_alias=COALESCE(passport_alias, ?) WHERE id=?""",
                 (dup["car_brand"], dup["car_model"], dup.get("vin"), dup["passport_token"], keep_id))
    conn.execute("DELETE FROM cars WHERE id=?", (dup_id,))
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM oil_changes WHERE car_id=? ORDER BY change_date DESC, id DESC", (keep_id,)).fetchall()]
    if not rows:
        return
    last, sets = rows[0], {}
    for key, cols, probe in (("fluid_0", OIL_REMINDER_FIELDS, "next_change_date"), ("fluid_1", ATF_FIELDS, "atf_next_date")):
        # масло меняли в записи другой карточки — срок замены берём оттуда
        if key not in _record_keys(last):
            src = next((r for r in rows if key in _record_keys(r)), None)
            if src and src.get(probe):
                sets.update({c: src.get(c) for c in cols})
    if last["status"] == "done" and any(r["status"] in ("active", "booked") for r in rows):
        sets["status"] = "active"
    conn.execute("UPDATE oil_changes SET status='done' WHERE car_id=? AND id<>? AND status IN ('active', 'booked')",
                 (keep_id, last["id"]))
    if sets:
        conn.execute(f"UPDATE oil_changes SET {', '.join(k + '=?' for k in sets)} WHERE id=?",
                     (*sets.values(), last["id"]))


def _migrate_plate_letters(conn) -> dict:
    """Номера, набранные русскими буквами или с тире, — к общему виду. Если в той
    же точке уже есть карточка с правильным номером: у того же клиента —
    объединяем, у другого — не трогаем (это решает владелец)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(cars)").fetchall()}
    if "passport_alias" not in cols:
        # ссылка на паспорт карточки, которую объединили, — чтобы старый QR работал
        conn.execute("ALTER TABLE cars ADD COLUMN passport_alias TEXT")
    out = {"renamed": 0, "merged": 0, "left": 0}
    odd = "plate_number GLOB '*[^A-Z0-9]*' AND plate_number <> ?"
    for r in conn.execute(f"SELECT id, shop_id, client_id, plate_number FROM cars WHERE {odd}", (WALKIN_PLATE,)).fetchall():
        norm = normalize_plate(r["plate_number"])
        if norm == r["plate_number"]:
            continue
        twin = conn.execute("SELECT id, client_id FROM cars WHERE shop_id=? AND plate_number=?",
                            (r["shop_id"], norm)).fetchone()
        if not twin:
            conn.execute("UPDATE cars SET plate_number=? WHERE id=?", (norm, r["id"]))
            out["renamed"] += 1
        elif twin["client_id"] == r["client_id"]:
            _merge_same_car(conn, twin["id"], r["id"])
            out["merged"] += 1
        else:
            out["left"] += 1
    for table in ("client_documents", "car_queue", "sale_links"):
        for r in conn.execute(f"SELECT id, plate FROM {table} WHERE plate GLOB '*[^A-Z0-9]*'").fetchall():
            norm = normalize_plate(r["plate"])
            if norm != r["plate"]:
                conn.execute(f"UPDATE {table} SET plate=? WHERE id=?", (norm, r["id"]))
    conn.commit()
    return out


# Направления точки, кроме масла (масло — без пометки): шиномонтаж и запчасти.
# Направление позиции чека: у товара — от товара на складе, у услуги
# шиномонтажа (key tire_svc) — tire.
ITEM_DIRS = ("tire", "part")
USED_OIL_KEY = "used_oil"   # продажа отработки (служебная запись #SALE, kind used_oil)


def item_dir(item: dict) -> str:
    """oil / tire / part — к какому направлению относится позиция."""
    d = (item or {}).get("dir")
    if d in ITEM_DIRS:
        return d
    key = (item or {}).get("key")
    if key == USED_OIL_KEY:
        return "used"
    return "tire" if key == "tire_svc" else "oil"


def _stamp_item_dir(item: dict, product) -> None:
    """Позиция со склада получает направление своего товара."""
    pd = (product or {}).get("dir") or ""
    if pd in ITEM_DIRS:
        item["dir"] = pd
    else:
        item.pop("dir", None)


_ITEM_STR_LIMITS = {"key": 40, "name": 120, "brand": 80, "unit": 20}
# list_price — обычная цена позиции (для товара со склада сервер ставит её сам
# по цене продажи на складе); разница с unit_price — наценка в «Статистике»
_ITEM_NUM_LIMITS = {"qty": 100000, "unit_price": 10 ** 10, "total": 10 ** 12, "list_price": 10 ** 10}


def sanitize_items(items):
    """Позиции замены приходят из браузера — до сохранения приводим их к
    ожидаемому виду: числа — числами, строки — строками разумной длины,
    лишние поля (в т.ч. cost_price — его ставит только сервер) отбрасываем.
    Раньше в qty/total можно было записать HTML, и он выполнялся в браузере
    другой точки, открывшей ту же машину («история по сети»).
    Бросает ValueError, если позиция явно испорчена."""
    if not items:
        return []
    if not isinstance(items, list) or len(items) > 50:
        raise ValueError("неверный список позиций")
    out = []
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("неверная позиция")
        clean = {}
        for k, limit in _ITEM_STR_LIMITS.items():
            v = it.get(k)
            if v is None or v == "":
                continue
            if isinstance(v, bool) or not isinstance(v, (str, int, float)):
                raise ValueError("неверная позиция")
            v = " ".join(str(v).split())[:limit]
            if v:
                clean[k] = v
        if not clean.get("name"):
            raise ValueError("у позиции нет названия")
        for k, limit in _ITEM_NUM_LIMITS.items():
            v = it.get(k)
            if v is None or v == "":
                continue
            if isinstance(v, bool):
                raise ValueError("неверное число в позиции")
            try:
                num = float(v)
            except (TypeError, ValueError):
                raise ValueError("неверное число в позиции")
            if not math.isfinite(num) or num < 0 or num > limit:
                raise ValueError("неверное число в позиции")
            clean[k] = int(num) if num.is_integer() else round(num, 3)
        if it.get("dir") in ITEM_DIRS:
            clean["dir"] = it["dir"]
        pid = it.get("product_id")
        if pid not in (None, ""):
            if isinstance(pid, bool):
                raise ValueError("неверный товар в позиции")
            try:
                clean["product_id"] = int(pid)
            except (TypeError, ValueError):
                raise ValueError("неверный товар в позиции")
        if it.get("bonus") in (True, 1, "1"):
            # бонус клиенту: товар со склада бесплатно. В чеке 0, со склада
            # списывается, из прибыли уходит по цене ЗАКУПКИ (cost_price)
            if not clean.get("product_id") or not (clean.get("qty") or 0) > 0:
                raise ValueError("бонус — только товар со склада")
            clean.update({"key": "bonus", "bonus": 1, "unit_price": 0, "total": 0})
            clean.pop("list_price", None)
        elif it.get("own") in (True, 1, "1") and str(clean.get("key") or "").startswith(("fluid_", "filter_")):
            # клиент привёз своё масло / фильтр: в чеке 0, склад не трогаем, но
            # замена записана (напоминание, паспорт). В «что продаётся» не входит
            clean.update({"own": 1, "unit_price": 0, "total": 0})
            clean.pop("list_price", None)
            clean.pop("product_id", None)
        out.append(clean)
    return out


def check_items(items, shop_id: int) -> None:
    """Проверка позиций ДО любых изменений в базе (клиент, новый владелец):
    если что-то не так, не должно остаться наполовину сделанного."""
    for it in items or []:
        if it.get("bonus") and not (it.get("product_id") and get_product(it["product_id"], shop_id)):
            raise ValueError("бонус — только товар со склада этой точки")


def _check_bonus_items(items) -> None:
    """Бонус без товара на складе точки — ошибка (а не тихое «бесплатно»)."""
    for it in items or []:
        if it.get("bonus") and not it.get("product_id"):
            raise ValueError("бонус — только товар со склада этой точки")


def generate_token() -> str:
    return secrets.token_urlsafe(6)


# ---------- Аккаунты точек (shops) ----------

@_serialized
def create_shop(username: str, password: str, shop_name: str = None, phone: str = None,
                 address: str = None, hours: str = None, lat: float = None, lon: float = None,
                 notify_telegram_id: str = None, role: str = "shop", client_group: str = None) -> dict:
    with get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO shops (username, password_hash, password_plain, role, shop_name, phone, address, hours, lat, lon,
                                anpr_token, notify_telegram_id, is_active, client_group, owner_link_token,
                                warehouse_enabled, store_enabled)
            VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
        """, (username, generate_password_hash(password), role, shop_name,
              phone, address, hours, lat, lon, secrets.token_urlsafe(8), notify_telegram_id, client_group or None,
              secrets.token_urlsafe(12),
              # у новой точки «Склад» и «Магазин» включены сразу; SMS и филиалы подключает админ
              1 if role == "shop" else 0, 1 if role == "shop" else 0))
        # новая точка при первом входе видит подсказки «С чего начать»
        conn.execute("UPDATE shops SET start_tips=1 WHERE id=?", (cur.lastrowid,))
        conn.commit()
        return get_shop(cur.lastrowid)


@_serialized
def set_start_tips(shop_id: int, on: bool):
    with get_conn() as conn:
        conn.execute("UPDATE shops SET start_tips=? WHERE id=?", (1 if on else 0, shop_id))
        conn.commit()


@_serialized
def set_shop_client_group(shop_id: int, client_group: str):
    """Платформенный админ объединяет точку с остальными филиалами того же
    клиента — просто текстовая метка, по которой /admin группирует список.
    Пустая строка снимает группировку (точка снова отдельная)."""
    with get_conn() as conn:
        conn.execute("UPDATE shops SET client_group=? WHERE id=?", (client_group or None, shop_id))
        conn.commit()


@_serialized
def set_shop_usd_rate(shop_id: int, rate):
    """Владелец точки (или главный аккаунт) сам выставляет свой курс доллара
    — используется только для перевода при вводе цены закупки в $, ничего
    не пересчитывает задним числом для уже сохранённых товаров."""
    with get_conn() as conn:
        conn.execute("UPDATE shops SET usd_rate=? WHERE id=?", (rate, shop_id))
        conn.commit()


@_serialized
def reset_shop_password(shop_id: int, new_password: str):
    """Сбрасывает пароль точки — обновляет только хэш (для входа). Пароль
    нигде не сохраняется в расшифровываемом виде: платформенный админ видит
    новый пароль один раз, сразу после сброса, в ответе на само действие —
    а не хранящимся где-либо для повторного просмотра."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE shops SET password_hash=?, password_plain=NULL WHERE id=?",
            (generate_password_hash(new_password), shop_id)
        )
        conn.commit()


@_serialized
def set_shop_notify_telegram_id(shop_id: int, notify_telegram_id):
    """Привязывает (или меняет) Telegram ID точки для уведомлений и
    восстановления пароля. Пустое значение снимает привязку."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE shops SET notify_telegram_id=? WHERE id=?",
            (notify_telegram_id or None, shop_id)
        )
        conn.commit()


@_serialized
def set_shop_tg_username(shop_id: int, tg_username):
    """Telegram-никнейм владельца точки (для кнопки «написать» в админке)."""
    v = (tg_username or "").strip().lstrip("@").strip()
    if v.lower().startswith(("https://t.me/", "http://t.me/", "t.me/")):
        v = v.split("t.me/", 1)[1].strip("/")
    with get_conn() as conn:
        conn.execute("UPDATE shops SET tg_username=? WHERE id=?", (v or None, shop_id))
        conn.commit()
    return v or None


def find_shop_by_username(username: str):
    """Точка (владелец или филиал) по логину, без проверки пароля — для
    восстановления доступа. Сотрудники и платформенные админы сюда не входят."""
    with get_conn() as conn:
        row = _login_row(conn, "shops", username)
        return dict(row) if row and row["role"] in ("shop", "branch") else None


@_serialized
def link_shop_owner_by_token(telegram_id: int, token: str, tg_username: str = None):
    """Владелец точки (или филиала) сам привязывает свой Telegram, перейдя
    по персональной ссылке — вместо того чтобы платформенный админ вручную
    вписывал ID. Раз владелец сам переходит по ссылке и пишет боту, Telegram
    после этого разрешает боту писать ему первым (это и была причина, по
    которой 'ручной' ID часто не срабатывал). Возвращает точку при успехе,
    None — если токен не найден."""
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM shops WHERE owner_link_token=?", (token,)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE shops SET notify_telegram_id=? WHERE id=?", (str(telegram_id), row["id"]))
        if tg_username:
            conn.execute("UPDATE shops SET tg_username=? WHERE id=?", (tg_username.lstrip("@"), row["id"]))
        conn.commit()
        return get_shop(row["id"])


@_serialized
def create_password_reset_code(shop_id: int) -> str:
    """Генерирует 6-значный код для восстановления пароля через Telegram,
    действует 10 минут. Прошлые неиспользованные коды этой точки становятся
    недействительными — чтобы старый запрос нельзя было использовать после
    того, как запросили новый код."""
    code = f"{secrets.randbelow(1000000):06d}"
    expires_at = (datetime.now() + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        conn.execute("UPDATE password_reset_codes SET used=1 WHERE shop_id=? AND used=0", (shop_id,))
        conn.execute(
            "INSERT INTO password_reset_codes (shop_id, code, expires_at) VALUES (?, ?, ?)",
            (shop_id, code, expires_at)
        )
        conn.commit()
    return code


@_serialized
def reset_password_with_code(username: str, code: str, new_password: str) -> bool:
    """Проверяет код восстановления (не просрочен, не использован, совпадает)
    и, если всё верно, меняет пароль точки. Возвращает True при успехе,
    False — если логин, код или срок не подошли (без уточнения, что именно,
    чтобы не подсказывать посторонним, какие логины существуют)."""
    shop = find_shop_by_username(username)
    if not shop:
        return False
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM password_reset_codes WHERE shop_id=? AND code=? AND used=0 AND expires_at >= ? "
            "ORDER BY id DESC LIMIT 1",
            (shop["id"], code, now)
        ).fetchone()
        if not row:
            # неверный код — считаем попытку; после 5 ошибок все коды точки
            # сгорают и нужно запрашивать новый (защита от подбора 6 цифр)
            latest = conn.execute(
                "SELECT id, attempts FROM password_reset_codes WHERE shop_id=? AND used=0 "
                "ORDER BY id DESC LIMIT 1", (shop["id"],)
            ).fetchone()
            if latest:
                if (latest["attempts"] or 0) + 1 >= 5:
                    conn.execute("UPDATE password_reset_codes SET used=1 WHERE shop_id=? AND used=0", (shop["id"],))
                else:
                    conn.execute("UPDATE password_reset_codes SET attempts=COALESCE(attempts,0)+1 WHERE id=?",
                                 (latest["id"],))
                conn.commit()
            return False
        conn.execute("UPDATE password_reset_codes SET used=1 WHERE id=?", (row["id"],))
        conn.execute(
            "UPDATE shops SET password_hash=?, password_plain=NULL WHERE id=?",
            (generate_password_hash(new_password), shop["id"])
        )
        conn.commit()
    return True


def _login_row(conn, table: str, username: str):
    """Строка по логину: сначала точное совпадение, потом без учёта больших и
    маленьких букв — телефон сам ставит заглавную в начале, и «Avtomoy» вместо
    «avtomoy» не пускал. Если подходят двое — только точное совпадение."""
    row = conn.execute(f"SELECT * FROM {table} WHERE username=?", (username,)).fetchone()
    if row:
        return row
    rows = conn.execute(f"SELECT * FROM {table} WHERE ulower(username)=? LIMIT 2", (username.lower(),)).fetchall()
    return rows[0] if len(rows) == 1 else None


def authenticate_shop(username: str, password: str):
    with get_conn() as conn:
        row = _login_row(conn, "shops", username)
        if not row or not row["is_active"]:
            return None
        if not check_password_hash(row["password_hash"], password):
            return None
        return dict(row)


def authenticate_shop_employee(username: str, password: str):
    """Логин сотрудника (ограниченный доступ) — своя таблица shop_users,
    не путать с владельцем точки в shops."""
    with get_conn() as conn:
        row = _login_row(conn, "shop_users", username)
        if not row or not row["is_active"]:
            return None
        if not check_password_hash(row["password_hash"], password):
            return None
        return dict(row)


@_serialized
def create_shop_employee(shop_id: int, username: str, password: str = None, full_name: str = None):
    """Логин сотрудника для точки — создаёт платформенный админ или сам
    владелец точки (главная или филиал — себе). Ограниченный доступ (без
    прибыли, цен закупки, статистики, экспорта). Пароль возвращается один раз
    в ответе — нигде не сохраняется в расшифровываемом виде. None — логин занят
    (сотрудником, точкой или заявкой на регистрацию)."""
    if not password:
        password = secrets.token_urlsafe(9)
    with get_conn() as conn:
        # вход сначала проверяет точки — сотрудник с логином точки не смог бы войти
        if conn.execute("SELECT 1 FROM shops WHERE lower(username)=lower(?)", (username,)).fetchone():
            return None
        if conn.execute("SELECT 1 FROM shop_users WHERE lower(username)=lower(?)", (username,)).fetchone():
            return None
        reg = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='registration_requests'").fetchone()
        if reg and conn.execute("SELECT 1 FROM registration_requests WHERE lower(username)=lower(?) "
                                "AND status IN ('new', 'pending')", (username,)).fetchone():
            return None
        try:
            conn.execute(
                "INSERT INTO shop_users (shop_id, username, password_hash, password_plain, full_name, role) "
                "VALUES (?, ?, ?, NULL, ?, 'employee')",
                (shop_id, username, generate_password_hash(password), full_name)
            )
            conn.commit()
        except sqlite3.IntegrityError:
            return None
        return {"username": username, "password": password}


def get_active_employee(username: str, shop_id: int):
    """Логин сотрудника, только если он ещё существует, включён и относится
    к этой точке — проверяется при КАЖДОМ запросе, чтобы удалённый
    сотрудник сразу терял доступ, а не через месяц, когда истечёт вход."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, shop_id, is_active, password_hash, full_name, username FROM shop_users WHERE username=? AND shop_id=?",
            (username, shop_id)
        ).fetchone()
        return dict(row) if row and row["is_active"] else None


def list_shop_employees(shop_id: int):
    """Список сотрудников точки — без пароля: он нигде не хранится в
    расшифровываемом виде, только виден один раз сразу после создания/сброса."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, username, full_name, is_active, created_at FROM shop_users "
            "WHERE shop_id=? ORDER BY created_at DESC, id DESC", (shop_id,)
        ).fetchall()
        return [dict(r) for r in rows]


@_serialized
def delete_shop_employee(employee_id: int, shop_id: int):
    """Удаляет логин сотрудника — только если он реально принадлежит этой точке.
    "has_cash" — у сотрудника в кассе остались несданные деньги: сначала
    принять кассу (иначе деньги «пропали» бы вместе с ним)."""
    with get_conn() as conn:
        if conn.execute("SELECT 1 FROM shop_users WHERE id=? AND shop_id=?", (employee_id, shop_id)).fetchone():
            if _cash_state(conn, shop_id, employee_id)["balance"] > 0:
                return "has_cash"
        cur = conn.execute("DELETE FROM shop_users WHERE id=? AND shop_id=?", (employee_id, shop_id))
        conn.commit()
        return cur.rowcount > 0


@_serialized
def set_shop_employee_active(employee_id: int, shop_id: int, active: bool) -> bool:
    """Временно выключает (или снова включает) сотрудника — без удаления.
    Выключенный теряет доступ сразу: вход проверяется при каждом запросе."""
    with get_conn() as conn:
        cur = conn.execute("UPDATE shop_users SET is_active=? WHERE id=? AND shop_id=?",
                           (1 if active else 0, employee_id, shop_id))
        conn.commit()
        return cur.rowcount > 0


@_serialized
def reset_shop_employee_password(employee_id: int, shop_id: int):
    new_password = secrets.token_urlsafe(9)
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE shop_users SET password_hash=?, password_plain=NULL WHERE id=? AND shop_id=?",
            (generate_password_hash(new_password), employee_id, shop_id)
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
        return new_password


def get_shop(shop_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM shops WHERE id=?", (shop_id,)).fetchone()
        return dict(row) if row else None


def get_shop_by_anpr_token(token: str):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM shops WHERE anpr_token=?", (token,)).fetchone()
        return dict(row) if row else None


def list_shops():
    """Все точки (без платформенных админов) + число их клиентов — для админ-панели.
    Пароль нигде не хранится в расшифровываемом виде — только виден один раз
    сразу после создания или сброса, в ответе на само действие."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT s.*, (SELECT COUNT(*) FROM clients WHERE shop_id = s.id) as client_count,
                   (SELECT r.tg_username FROM registration_requests r
                     WHERE r.shop_id = s.id AND r.tg_username IS NOT NULL AND r.tg_username != ''
                     ORDER BY r.id DESC LIMIT 1) AS reg_tg_username
            FROM shops s WHERE s.role='shop' ORDER BY s.created_at DESC
        """).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            # никнейм: сохранённый у точки, иначе — из заявки на регистрацию
            d["tg_username"] = (d.get("tg_username") or d.pop("reg_tg_username", None) or None)
            d.pop("reg_tg_username", None)
            del d["password_hash"]  # хэш не нужен на клиенте, чтобы не путать с настоящим паролем
            del d["password_plain"]
            result.append(d)
        return result


@_serialized
def set_shop_active(shop_id: int, active: bool):
    with get_conn() as conn:
        conn.execute("UPDATE shops SET is_active=? WHERE id=?", (1 if active else 0, shop_id))
        conn.commit()


@_serialized
def set_shop_language(shop_id: int, language: str):
    if language not in ("ru", "uz"):
        language = "ru"
    with get_conn() as conn:
        conn.execute("UPDATE shops SET language=? WHERE id=?", (language, shop_id))
        conn.commit()


@_serialized
def set_shop_sms_enabled(shop_id: int, enabled: bool):
    """Платформенный админ включает/выключает саму ВОЗМОЖНОСТЬ SMS для точки.
    Даже при включении SMS не заработают, пока точка сама не впишет свои
    данные Eskiz в своих настройках — это её собственный договор/аккаунт."""
    with get_conn() as conn:
        conn.execute("UPDATE shops SET sms_enabled=? WHERE id=?", (1 if enabled else 0, shop_id))
        conn.commit()


@_serialized
def set_shop_eskiz_credentials(shop_id: int, email: str, password: str):
    """Точка сама вписывает свои логин/пароль от своего аккаунта Eskiz.uz.
    Пароль от Eskiz хранится так же, обратимо зашифрованным — он нужен боту,
    чтобы самому логиниться в Eskiz и получать токен для отправки SMS."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE shops SET eskiz_email=?, eskiz_password=? WHERE id=?",
            (email or None, _encrypt_password(password) if password else None, shop_id)
        )
        conn.commit()


def get_shop_eskiz_credentials(shop_id: int):
    """Возвращает (email, пароль_в_открытом_виде) для отправки SMS, или (None, None)."""
    shop = get_shop(shop_id)
    if not shop or not shop.get("eskiz_email") or not shop.get("eskiz_password"):
        return None, None
    return shop["eskiz_email"], _decrypt_password(shop["eskiz_password"])


@_serialized
def set_shop_warehouse_enabled(shop_id: int, enabled: bool):
    """Платформенный админ включает/выключает вкладку «Склад» для точки."""
    with get_conn() as conn:
        conn.execute("UPDATE shops SET warehouse_enabled=? WHERE id=?", (1 if enabled else 0, shop_id))
        conn.commit()


@_serialized
def set_shop_dir_enabled(shop_id: int, which: str, enabled: bool):
    """Платформенный админ включает точке направление: tire — шиномонтаж,
    part — автозапчасти."""
    col = {"tire": "tire_enabled", "part": "parts_enabled"}[which]
    with get_conn() as conn:
        conn.execute(f"UPDATE shops SET {col}=? WHERE id=?", (1 if enabled else 0, shop_id))
        conn.commit()


def shop_dirs(shop) -> dict:
    """Какие направления включены точке. Филиал получает их и от главной."""
    out = {"tire": bool((shop or {}).get("tire_enabled")), "part": bool((shop or {}).get("parts_enabled"))}
    if shop and shop.get("parent_shop_id") and not all(out.values()):
        head = get_shop(shop["parent_shop_id"]) or {}
        out["tire"] = out["tire"] or bool(head.get("tire_enabled"))
        out["part"] = out["part"] or bool(head.get("parts_enabled"))
    return out


@_serialized
def set_shop_store_enabled(shop_id: int, enabled: bool):
    """Платформенный админ включает/выключает «Склад магазина» (основной
    склад + магазин в одном аккаунте). При выключении остатки магазина
    просто перестают учитываться отдельно — общий остаток не меняется."""
    with get_conn() as conn:
        conn.execute("UPDATE shops SET store_enabled=? WHERE id=?", (1 if enabled else 0, shop_id))
        if not enabled:
            conn.execute("UPDATE products SET shop_qty=0 WHERE shop_id=?", (shop_id,))
        conn.commit()


@_serialized
def move_to_store(shop_id: int, lines: list, back: bool = False) -> dict:
    """Перенос товара с основного склада в магазин (или обратно при back=True).
    lines = [(product_id, qty), ...]. Одна транзакция: всё или ничего.
    Возвращает {"ok": True, "batch": ..., "count": n} или {"error": код, ...}."""
    if not lines:
        return {"error": "empty"}
    merged = {}
    for pid, qty in lines:
        try:
            pid, qty = int(pid), float(qty)
        except (TypeError, ValueError):
            return {"error": "bad_qty"}
        if qty <= 0:
            return {"error": "bad_qty"}
        merged[pid] = merged.get(pid, 0) + qty
    today = datetime.now().strftime("%Y-%m-%d")
    batch = datetime.now().strftime("M%y%m%d-%H%M") + "-" + secrets.token_hex(2).upper()
    with get_conn() as conn:
        for pid, qty in merged.items():
            row = conn.execute("SELECT * FROM products WHERE id=? AND shop_id=? AND is_active=1",
                               (pid, shop_id)).fetchone()
            if not row:
                return {"error": "not_found", "product_id": pid}
            total = max(row["stock_qty"] or 0, 0)
            in_store = row["shop_qty"] or 0
            available = in_store if back else total - in_store
            if qty > available + 1e-9:
                return {"error": "not_enough", "product_id": pid, "name": row["name"],
                        "available": round(available, 3)}
        for pid, qty in merged.items():
            sign = -1 if back else 1
            conn.execute("UPDATE products SET shop_qty = shop_qty + ? WHERE id=?", (sign * qty, pid))
            conn.execute("INSERT INTO store_moves (shop_id, product_id, quantity, batch, move_date, actor) VALUES (?,?,?,?,?,?)",
                         (shop_id, pid, sign * qty, batch, today, current_actor()))
        conn.commit()
    return {"ok": True, "batch": batch, "count": len(merged)}


@_serialized
def set_store_count(product_id: int, shop_id: int, new_qty: float, reason: str = None):
    """Пересчёт магазина по факту. Разница — это реально найденный/пропавший
    товар, поэтому общий остаток меняется на ту же разницу (основной склад
    не трогаем) и пишется корректировка в историю."""
    existing = get_product(product_id, shop_id)
    if not existing:
        return False, "not_found"
    if new_qty is None or not 0 <= new_qty < 10 ** 7:
        return False, "bad_qty"
    old_shop = existing.get("shop_qty") or 0
    diff = new_qty - old_shop
    if abs(diff) < 1e-9:
        return True, None
    old_total = existing["stock_qty"] or 0
    # в магазине не может лежать больше, чем всего: если основной склад успел уйти
    # в минус (продали раньше, чем внесли приход), пересчёт магазина его обнуляет
    new_total = max(old_total + diff, new_qty)
    note = "Магазин: " + ((reason or "").strip() or "пересчёт")
    with get_conn() as conn:
        conn.execute("UPDATE products SET stock_qty=?, shop_qty=? WHERE id=?", (new_total, new_qty, product_id))
        conn.execute("""
            INSERT INTO stock_adjustments (shop_id, product_id, old_qty, new_qty, reason, adjust_date, actor)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (shop_id, product_id, old_total, new_total, note[:200], datetime.now().strftime("%Y-%m-%d"), current_actor()))
        conn.commit()
    return True, None


# ============ СКЛАД: товары и остатки ============

def find_product(shop_id: int, category: str, name: str):
    """Товар точки с таким же типом и названием (без учёта регистра и лишних пробелов)."""
    key = _norm_key(category, name)
    return next((p for p in list_products(shop_id) if _norm_key(p["category"], p["name"]) == key), None)


@_serialized
def create_product(shop_id: int, category: str, name: str, unit: str = "l",
                    sell_price=None, purchase_price=None, initial_stock: float = 0,
                    purchase_currency=None, purchase_usd=None, dir: str = "") -> dict:
    dir = dir if category == "other" and dir in ITEM_DIRS else ""
    with get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price, is_active, dir)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
        """, (shop_id, category, name, unit, initial_stock, sell_price, purchase_price, dir))
        if purchase_currency == "USD":
            set_product_currency(conn, cur.lastrowid, shop_id, "USD", purchase_usd, purchase_price)
        conn.commit()
        new_id = cur.lastrowid
    # главный завёл товар с ценой — она у филиалов; филиал завёл — берёт цену главного
    sync_network_purchase(shop_id, [new_id])
    import prices
    prices.fill(shop_id, [new_id])
    return get_product(new_id, shop_id)


@_serialized
def set_product_dir(product_id: int, shop_id: int, dir: str) -> bool:
    """Направление товара («Прочие товары»): '' / tire / part. Прошлые
    продажи не меняются — направление в них записано на момент продажи."""
    dir = dir if dir in ITEM_DIRS else ""
    with get_conn() as conn:
        cur = conn.execute("UPDATE products SET dir=? WHERE id=? AND shop_id=? AND category='other'",
                           (dir, product_id, shop_id))
        conn.commit()
        return cur.rowcount > 0


def get_product(product_id: int, shop_id: int, active_only: bool = True):
    """Только если товар принадлежит указанной точке — проверка прав.
    По умолчанию не находит «удалённые» (is_active=0) товары — на них больше
    нельзя ссылаться в новых/редактируемых записях о замене, даже если их id
    ещё где-то передаётся. Уже сохранённые старые записи это не затрагивает —
    там название/марка уже сохранены как обычный текст в items_json."""
    query = "SELECT * FROM products WHERE id=? AND shop_id=?"
    params = [product_id, shop_id]
    if active_only:
        query += " AND is_active=1"
    with get_conn() as conn:
        row = conn.execute(query, params).fetchone()
        return dict(row) if row else None


def list_products(shop_id: int, category: str = None, active_only: bool = True):
    query = "SELECT * FROM products WHERE shop_id=?"
    params = [shop_id]
    if category:
        query += " AND category=?"
        params.append(category)
    if active_only:
        query += " AND is_active=1"
    query += " ORDER BY category, name"
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(query, params).fetchall()]


@_serialized
def update_product(product_id: int, shop_id: int, name=None, sell_price=None, purchase_price=None,
                   clear_purchase_price=False, purchase_currency=None, purchase_usd=None, by_shop_id=None):
    """Меняет название и цены товара. Возвращает (ok, error).
    Важно: прошлые продажи НЕ пересчитываются — в каждой записи о замене
    уже сохранена цена закупки на момент продажи (cost_price), поэтому
    прибыль за прошлые дни остаётся честной. Новые цены действуют с этого
    момента. Тип и единицу измерения не меняем — иначе поехала бы вся
    статистика по литрам/штукам."""
    existing = get_product(product_id, shop_id)
    if not existing:
        return False, "not_found"
    fields = {}
    if name is not None:
        name = " ".join(name.split())
        if not name:
            return False, "empty_name"
        key = (existing["category"], name.upper())
        for p in list_products(shop_id):
            if p["id"] != product_id and (p["category"], " ".join((p["name"] or "").upper().split())) == key:
                return False, "duplicate"
        fields["name"] = name
    if sell_price is not None:
        if sell_price < 0:
            return False, "bad_price"
        if sell_price == existing.get("sell_price"):
            sell_price = None
    if purchase_price is not None:
        if purchase_price < 0:
            return False, "bad_price"
        fields["purchase_price"] = purchase_price
    elif clear_purchase_price:
        fields["purchase_price"] = None
    if purchase_currency == "USD" and purchase_usd not in (None, ""):
        try:
            if float(purchase_usd) < 0:
                return False, "bad_price"
        except (TypeError, ValueError):
            return False, "bad_price"
    if not fields and sell_price is None and purchase_currency not in ("USD", "UZS"):
        return True, None
    with get_conn() as conn:
        if fields:
            set_clause = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE products SET {set_clause} WHERE id=?", (*fields.values(), product_id))
        if purchase_currency in ("USD", "UZS"):
            price = set_product_currency(conn, product_id, shop_id, purchase_currency, purchase_usd,
                                         fields.get("purchase_price"))
            if price is not None:
                fields["purchase_price"] = price
        conn.commit()
    import prices
    if "name" in fields:   # главная переименовала — филиалы не теряют связь с товаром
        prices.rename(shop_id, existing, fields["name"])
    if existing.get("purchase_price") is None and fields.get("purchase_price") is not None:
        backfill_cost_price(shop_id, product_id, fields["purchase_price"])
    if "purchase_price" in fields or purchase_currency in ("USD", "UZS") or "name" in fields:
        sync_network_purchase(shop_id, [product_id])
    # цена продажи — через prices: уходит в филиалы и пишется в историю цен
    if "name" in fields:
        prices.fill(shop_id)
    if sell_price is not None:
        prices.change(by_shop_id or shop_id, [(product_id, sell_price)])
    return True, None


@_serialized
def set_stock_count(product_id: int, shop_id: int, new_qty: float, reason: str = None):
    """Корректировка остатка по факту (после пересчёта на складе). Не молча
    перезаписывает число, а пишет запись в историю движения: было → стало,
    кто бы ни поменял — всегда видно, откуда взялась разница."""
    existing = get_product(product_id, shop_id)
    if not existing:
        return False, "not_found"
    if new_qty is None or not 0 <= new_qty < 10 ** 7:
        return False, "bad_qty"
    old_qty = existing["stock_qty"] or 0
    if abs(old_qty - new_qty) < 1e-9:
        return True, None
    with get_conn() as conn:
        conn.execute("UPDATE products SET stock_qty=? WHERE id=?", (new_qty, product_id))
        conn.execute("""
            INSERT INTO stock_adjustments (shop_id, product_id, old_qty, new_qty, reason, adjust_date, actor)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (shop_id, product_id, old_qty, new_qty, (reason or "").strip()[:200] or None,
              datetime.now().strftime("%Y-%m-%d"), current_actor()))
        conn.commit()
    return True, None


@_serialized
def delete_product(product_id: int, shop_id: int):
    """«Удаление» товара — мягкое (is_active=0), чтобы старые записи о заменах,
    которые уже на него ссылались, не потеряли название/историю."""
    existing = get_product(product_id, shop_id)
    if not existing:
        return False
    with get_conn() as conn:
        conn.execute("UPDATE products SET is_active=0 WHERE id=?", (product_id,))
        conn.commit()
    return True


@_serialized
def restock_product(product_id: int, shop_id: int, quantity: float, purchase_price=None, restock_date: str = None,
                    purchase_usd=None):
    """Пополнение склада — увеличивает остаток и пишет запись в историю
    пополнений (дата, количество, цена закупки на тот момент). Если указана
    цена закупки — обновляет её и в самой карточке товара (для будущих продаж)."""
    existing = get_product(product_id, shop_id)
    if not existing:
        return False
    try:
        if not (math.isfinite(float(quantity)) and float(quantity) > 0):
            return False  # пополнение только положительным количеством
    except (TypeError, ValueError):
        return False
    if not restock_date:
        restock_date = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        conn.execute("UPDATE products SET stock_qty = stock_qty + ? WHERE id=?", (quantity, product_id))
        if existing.get("purchase_currency") == "USD" and purchase_usd not in (None, ""):
            # долларовый товар пополнили с ценой в $ — храним ровно введённые $
            price = set_product_currency(conn, product_id, shop_id, "USD", purchase_usd, purchase_price)
            purchase_price = price if price is not None else purchase_price
        elif purchase_price is not None:
            conn.execute("UPDATE products SET purchase_price=? WHERE id=?", (purchase_price, product_id))
        conn.execute("""
            INSERT INTO stock_restocks (product_id, shop_id, quantity, purchase_price, restock_date, actor)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (product_id, shop_id, quantity, purchase_price, restock_date, current_actor()))
        conn.commit()
    if existing.get("purchase_price") is None and purchase_price is not None:
        backfill_cost_price(shop_id, product_id, purchase_price)
    if purchase_price is not None:
        sync_network_purchase(shop_id, [product_id])
    return True


def get_restock_history(shop_id: int, limit: int = 50):
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT r.*, p.name as product_name, p.category, p.unit, o.number as order_number
            FROM stock_restocks r JOIN products p ON p.id = r.product_id
            LEFT JOIN supplier_orders o ON o.id = r.order_id
            WHERE r.shop_id=? ORDER BY r.restock_date DESC, r.id DESC LIMIT ?
        """, (shop_id, limit)).fetchall()
        return [dict(r) for r in rows]


# Продажа (qty > 0) или возврат (qty < 0). Если у точки включён «Склад
# магазина» — продажа сначала берёт из магазина, нехватку автоматически
# добирает с основного склада; возврат кладётся обратно в магазин.
_SALE_SQL = """UPDATE products SET
    shop_qty = CASE WHEN COALESCE((SELECT s.store_enabled FROM shops s WHERE s.id = products.shop_id), 0) = 1
                    THEN MAX(0, shop_qty - ?) ELSE shop_qty END,
    stock_qty = stock_qty - ?
    WHERE id=?"""


def _sale_take(conn, product_id: int, qty: float) -> float:
    """Списывает qty товара в ТЕКУЩЕЙ транзакции и возвращает, сколько из
    этого взято из магазина (остальное — с основного склада). Это число
    сохраняется в позиции замены, чтобы при удалении/исправлении записи
    товар вернулся туда же, откуда был взят (раньше всё возвращалось в
    магазин, и там появлялся товар, которого физически нет)."""
    row = conn.execute("""SELECT p.shop_qty, COALESCE(s.store_enabled, 0) AS store_on
                          FROM products p LEFT JOIN shops s ON s.id = p.shop_id WHERE p.id=?""",
                       (product_id,)).fetchone()
    store_part = 0.0
    if row and row["store_on"] and qty > 0:
        store_part = min(max(row["shop_qty"] or 0, 0), qty)
    conn.execute("UPDATE products SET shop_qty = MAX(0, shop_qty - ?), stock_qty = stock_qty - ? WHERE id=?",
                 (store_part, qty, product_id))
    return round(store_part, 3)


def _sale_return(conn, product_id: int, qty: float, store_part=None):
    """Возврат на склад товара удалённой/исправленной продажи. store_part —
    сколько было взято из магазина (если запись старая и этого не знает —
    как раньше: всё в магазин, если он включён)."""
    if store_part is None:
        conn.execute(_SALE_SQL, (-qty, -qty, product_id))
        return
    row = conn.execute("""SELECT COALESCE(s.store_enabled, 0) AS store_on FROM products p
                          LEFT JOIN shops s ON s.id = p.shop_id WHERE p.id=?""", (product_id,)).fetchone()
    back_to_store = min(max(store_part, 0), qty) if row and row["store_on"] else 0
    conn.execute("UPDATE products SET shop_qty = shop_qty + ?, stock_qty = stock_qty + ? WHERE id=?",
                 (back_to_store, qty, product_id))


def reconcile_payment(cost, cash, card, with_debt: bool = False):
    """Приводит оплату в соответствие с суммой замены: нал + карта (+ долг)
    всегда = сумма. Раньше, если после ввода оплаты добавляли/меняли позиции,
    разница никуда не попадала — ни в нал, ни в карту, ни в долг (выручка
    была больше, чем пришло денег), а переплата завышала наличные.
    Без долга недостающее считается наличными; переплата срезается
    (сначала с наличных). Возвращает (cash, card, debt)."""
    cost = max(int(round(cost or 0)), 0)
    cash = max(int(round(cash or 0)), 0)
    card = max(int(round(card or 0)), 0)
    if cash + card > cost:
        extra = cash + card - cost
        cut = min(extra, cash)
        cash -= cut
        card -= extra - cut
    debt = cost - cash - card
    if debt > 0 and not with_debt:
        cash += debt
        debt = 0
    return cash, card, debt


@_serialized
def adjust_stock(product_id: int, delta: float):
    """Внутренняя функция — сдвигает остаток товара на delta (может быть
    отрицательным при продаже или положительным при отмене/удалении записи,
    которая его расходовала). Не проверяет принадлежность точке — вызывается
    только изнутри add/update/delete_oil_change, где принадлежность уже
    проверена на уровне самой записи о замене."""
    with get_conn() as conn:
        conn.execute(_SALE_SQL, (delta, delta, product_id))
        conn.commit()


def username_taken(username: str, except_shop_id: int = None) -> bool:
    """Занят ли логин точкой, сотрудником или заявкой на регистрацию (без учёта
    регистра). except_shop_id — сама точка, если ей меняют логин."""
    low = (username or "").lower()
    with get_conn() as conn:
        if conn.execute("SELECT 1 FROM shops WHERE ulower(username)=? AND id IS NOT ?", (low, except_shop_id)).fetchone():
            return True
        if conn.execute("SELECT 1 FROM shop_users WHERE ulower(username)=?", (low,)).fetchone():
            return True
        return conn.execute("SELECT 1 FROM registration_requests WHERE ulower(username)=? AND status IN ('new', 'pending')",
                            (low,)).fetchone() is not None


@_serialized
def update_shop_identity(shop_id: int, shop_name: str, username: str) -> bool:
    """Меняет название точки и логин — то, что нельзя было поправить после
    создания. Уникальность логина проверяется на уровне вызывающего кода
    (webapp.py), здесь — только само обновление."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE shops SET shop_name=?, username=? WHERE id=?",
            (shop_name, username, shop_id)
        )
        conn.commit()
        return cur.rowcount > 0


# ---------- Клиенты ----------

def _migrate_family_garage(conn):
    """Семейный гараж: раньше на clients стояло UNIQUE(shop_id, telegram_id) —
    один Telegram нельзя было привязать ко второй карточке той же точки, и
    вторая машина клиента (записанная на другой телефон) не появлялась в
    «Моём гараже». Снимаем ограничение: пересобираем таблицу одной транзакцией
    (все строки, id и токены те же) и один раз подключаем карточки с тем же
    телефоном. Когда ограничения уже нет — ничего не делает."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='clients'").fetchone()
    pattern = r",\s*UNIQUE\s*\(\s*shop_id\s*,\s*telegram_id\s*\)"
    if not row or not re.search(pattern, row["sql"], re.I):
        return
    body = re.sub(pattern, "", row["sql"], flags=re.I)
    body = body[body.index("("):]
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cols = ", ".join('"%s"' % r["name"] for r in conn.execute("PRAGMA table_info(clients)").fetchall())
        indexes = [r["sql"] for r in conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='clients' AND sql IS NOT NULL").fetchall()]
        seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name='clients'").fetchone()
        before = conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
        conn.execute("CREATE TABLE clients_new " + body)
        conn.execute(f"INSERT INTO clients_new ({cols}) SELECT {cols} FROM clients")
        if conn.execute("SELECT COUNT(*) FROM clients_new").fetchone()[0] != before:
            raise RuntimeError("clients: число строк после переноса не совпало")
        conn.execute("DROP TABLE clients")
        conn.execute("ALTER TABLE clients_new RENAME TO clients")
        if seq:
            conn.execute("UPDATE sqlite_sequence SET seq=? WHERE name='clients'", (seq["seq"],))
        for sql in indexes:
            conn.execute(sql)
        groups = {}
        for r in conn.execute("SELECT id, shop_id, phone, telegram_id, linked_at FROM clients "
                              "WHERE phone IS NOT NULL ORDER BY id").fetchall():
            key = _family_key(r["phone"])
            if key:
                groups.setdefault((r["shop_id"], key), []).append(r)
        for rows in groups.values():
            _share_telegram(conn, rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _family_key(phone) -> str:
    """Ключ «один и тот же телефон»: «+998 90 123-45-67», «998901234567» и
    «901234567» — один номер. Разные страны не путаем: +7 999 123-45-67 и
    +998 99 123-45-67 заканчиваются одинаково, но это разные люди. Номера-
    заглушки (000000000, 900000000…) ключом не считаются: по ним нельзя
    объединять машины разных людей."""
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if len(digits) < 9 or len(set(digits[-9:])) <= 2:
        return ""
    if len(digits) == 12 and digits.startswith("998"):
        return digits[3:]
    if len(digits) == 11 and digits[0] in "78":   # Россия и Казахстан: 8 999… и +7 999…
        return "7" + digits[1:]
    return digits


def _clients_same_phone(conn, shop_id: int, phone) -> list:
    """Карточки ЭТОЙ точки с тем же телефоном, как бы он ни был записан
    (+998 90 123-45-67 = 901234567). Привязанные к Telegram — первыми."""
    phone = (phone or "").strip()
    if not phone:
        return []
    key = _family_key(phone)
    rows = conn.execute("SELECT * FROM clients WHERE shop_id=? AND phone IS NOT NULL AND phone<>'' "
                        "ORDER BY telegram_id IS NULL, id", (shop_id,)).fetchall()
    return [r for r in rows if r["phone"].strip() == phone or (key and _family_key(r["phone"]) == key)]


def _share_telegram_by_phone(conn, shop_id: int, phone):
    """Один телефон в точке = один гараж: если карточка с этим телефоном уже
    привязана к Telegram, остальные карточки с тем же телефоном подключаются
    к нему же. Если по телефону нашлись два разных Telegram — ничего не трогаем."""
    if not _family_key(phone):
        return
    _share_telegram(conn, _clients_same_phone(conn, shop_id, phone))


def _share_telegram(conn, rows):
    linked = [r for r in rows if r["telegram_id"] is not None]
    if len({r["telegram_id"] for r in linked}) != 1:
        return
    for r in rows:
        if r["telegram_id"] is None:
            conn.execute("UPDATE clients SET telegram_id=?, linked_at=? WHERE id=?",
                         (linked[0]["telegram_id"], linked[0]["linked_at"], r["id"]))


@_serialized
def get_or_create_client(shop_id: int, owner_name: str, phone: str = None):
    """Находит клиента ЭТОЙ ЖЕ точки по телефону (если указан, в любом формате)
    или создаёт нового с новым персональным токеном для ссылки/QR. На один
    телефон можно записать сколько угодно машин. Имя уже известного клиента не
    меняем: иначе, записав на свой номер машину жены, клиент переименовал бы
    владельца и у всех прежних машин."""
    phone = (phone or "").strip() or None
    with get_conn() as conn:
        same = _clients_same_phone(conn, shop_id, phone)
        if same:
            existing = dict(same[0])
            if owner_name and not (existing["full_name"] or "").strip():
                conn.execute("UPDATE clients SET full_name=? WHERE id=?", (owner_name, existing["id"]))
                conn.commit()
                existing["full_name"] = owner_name
            return existing

        token = generate_token()
        cur = conn.execute(
            "INSERT INTO clients (shop_id, phone, full_name, link_token) VALUES (?, ?, ?, ?)",
            (shop_id, phone, owner_name, token)
        )
        conn.commit()
        return {"id": cur.lastrowid, "shop_id": shop_id, "telegram_id": None, "phone": phone,
                "full_name": owner_name, "link_token": token}


def get_client_by_token(token: str):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM clients WHERE link_token=?", (token,)).fetchone()
        return dict(row) if row else None


@_serialized
def link_client_by_token(telegram_id: int, token: str, tg_full_name: str = None):
    """Привязывает Telegram-аккаунт клиента к его записи по персональному токену.
    Токен уникален глобально, поэтому сам определяет нужную точку (shop_id
    берётся из записи клиента) — участнику не нужно ничего дополнительно указывать.
    Один и тот же человек может быть привязан сразу к нескольким независимым
    точкам и к нескольким карточкам одной точки (машины записаны на разные
    телефоны) — все они видны в его «Моём гараже»."""
    with get_conn() as conn:
        client = conn.execute("SELECT * FROM clients WHERE link_token=?", (token,)).fetchone()
        if not client:
            return None
        full_name = client["full_name"] or tg_full_name
        conn.execute(
            "UPDATE clients SET telegram_id=?, full_name=?, linked_at=datetime('now') WHERE id=?",
            (telegram_id, full_name, client["id"])
        )
        _share_telegram_by_phone(conn, client["shop_id"], client["phone"])
        conn.commit()
        return get_client_by_token(token)


def get_client_by_telegram_id(telegram_id: int):
    """Если этот Telegram-аккаунт привязан сразу к нескольким точкам (клиент —
    общий покупатель нескольких независимых точек на этой платформе),
    возвращает запись САМОЙ НЕДАВНО привязанной точки — её и показывают
    кнопки бота «Моя история» / «О пункте»."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM clients WHERE telegram_id=? ORDER BY linked_at DESC, id DESC LIMIT 1",
            (telegram_id,)
        ).fetchone()
        return dict(row) if row else None


def get_client_cars(client_id: int):
    """Машины клиента в его точке — со всех его карточек (один Telegram может
    быть привязан к нескольким: своя машина, жены, отца)."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT c.* FROM cars c JOIN clients cl ON cl.id = c.client_id
            JOIN clients me ON me.id = ?
            WHERE c.plate_number <> '#SALE'
              AND (cl.id = me.id OR (cl.shop_id = me.shop_id AND cl.telegram_id = me.telegram_id))
            ORDER BY c.id
        """, (client_id,)).fetchall()
        return [dict(r) for r in rows]


def get_client_full_history(telegram_id: int):
    """Вся история по всем машинам клиента (для просмотра в боте самим клиентом).
    Строго в рамках ОДНОЙ (самой недавно привязанной) точки — see
    get_client_by_telegram_id — чтобы у клиента, привязанного сразу к
    нескольким независимым точкам, машины разных точек не перемешивались
    в одном списке."""
    client = get_client_by_telegram_id(telegram_id)
    if not client:
        return []
    cars = get_client_cars(client["id"])
    with get_conn() as conn:
        result = []
        for car in cars:
            history = conn.execute(
                "SELECT * FROM oil_changes WHERE car_id=? ORDER BY change_date DESC, id DESC",
                (car["id"],)
            ).fetchall()
            result.append({"car": car, "history": [dict(h) for h in history]})
        return result


# ---------- Машины (всегда со shop_id — это и есть изоляция) ----------

def find_car(shop_id: int, plate_number: str):
    with get_conn() as conn:
        plate_number = _stored_plate(conn, shop_id, plate_number)
        car = conn.execute(
            "SELECT * FROM cars WHERE shop_id=? AND plate_number=?", (shop_id, plate_number)
        ).fetchone()
        return dict(car) if car else None


@_serialized
def update_car_and_client(shop_id: int, plate: str, new_plate: str, owner_name: str, owner_phone: str,
                           car_brand: str, car_model: str):
    """Редактирование данных клиента и машины целиком — имя, телефон,
    госномер, марка/модель. Возвращает True при успехе; False, если машина
    не найдена у этой точки, или новый госномер уже занят другой машиной
    этой же точки."""
    car = find_car(shop_id, plate)
    if not car:
        return False
    new_plate = normalize_plate(new_plate)
    if new_plate != car["plate_number"]:
        clash = find_car(shop_id, new_plate)
        if clash:
            return False
    with get_conn() as conn:
        conn.execute(
            "UPDATE clients SET full_name=?, phone=? WHERE id=?",
            (owner_name, owner_phone, car["client_id"])
        )
        _share_telegram_by_phone(conn, shop_id, owner_phone)
        conn.execute(
            "UPDATE cars SET plate_number=?, car_brand=?, car_model=? WHERE id=? AND shop_id=?",
            (new_plate, car_brand, car_model, car["id"], shop_id)
        )
        conn.commit()
    return True


@_serialized
def change_car_owner(shop_id: int, plate: str, owner_name: str, owner_phone: str = None) -> dict:
    """Машину продали: переводит её на нового владельца. История обслуживания
    остаётся у машины (она нужна и новому владельцу), а прежний владелец
    остаётся в базе со своими другими машинами и своим Telegram — напоминания
    по этой машине ему больше не приходят.
    Возвращает {"ok": True} или {"ok": False, "error": код}:
    not_found — машины нет у этой точки; same_owner — указан телефон
    нынешнего владельца; has_debt — у машины непогашенный долг прежнего
    владельца (напоминания о нём ушли бы новому — сначала закрыть долг)."""
    car = find_car(shop_id, plate)
    if not car:
        return {"ok": False, "error": "not_found"}
    owner_phone = (owner_phone or "").strip() or None
    with get_conn() as conn:
        old = conn.execute("SELECT phone FROM clients WHERE id=?", (car["client_id"],)).fetchone()
        debt = conn.execute(
            "SELECT 1 FROM installment_plans WHERE car_id=? AND shop_id=? AND status='active'",
            (car["id"], shop_id)
        ).fetchone()
    if owner_phone and old and ((old["phone"] or "").strip() == owner_phone
                                or (_family_key(owner_phone) and _family_key(old["phone"]) == _family_key(owner_phone))):
        return {"ok": False, "error": "same_owner"}
    if debt:
        return {"ok": False, "error": "has_debt"}
    client = get_or_create_client(shop_id, owner_name, owner_phone)
    with get_conn() as conn:
        conn.execute("UPDATE cars SET client_id=? WHERE id=? AND shop_id=?", (client["id"], car["id"], shop_id))
        # счётчик напоминаний начинаем заново — новому владельцу ещё ничего не слали
        conn.execute("UPDATE oil_changes SET reminder_count=0, last_reminder_date=NULL, "
                     "atf_reminder_count=0, atf_last_reminder_date=NULL "
                     "WHERE car_id=? AND status='active'", (car["id"],))
        conn.commit()
    return {"ok": True}


@_serialized
def delete_car_completely(shop_id: int, plate: str) -> bool:
    """Полностью удаляет машину этой точки: саму машину, всю её историю
    замен, и связанные с ней планы рассрочки вместе с платежами по ним.
    Клиент (владелец) не удаляется — у него может быть другая машина.
    Товары возвращаются на склад только из СЕГОДНЯШНИХ записей (внесли по
    ошибке); масло из старых замен давно залито — его на склад не прибавляем."""
    car = find_car(shop_id, plate)
    if not car:
        return False
    with get_conn() as conn:
        returns = []
        for r in conn.execute("SELECT items_json FROM oil_changes WHERE car_id=? AND change_date=? AND items_json IS NOT NULL",
                              (car["id"], datetime.now().strftime("%Y-%m-%d"))).fetchall():
            try:
                items = json.loads(r["items_json"]) or []
            except (TypeError, ValueError):
                items = []
            returns += [(i["product_id"], i.get("qty") or 0, i.get("store_qty"))
                        for i in items if isinstance(i, dict) and i.get("product_id")]
        # списанный долг исчезает вместе с машиной — и его расход тоже, иначе
        # прибыль уменьшалась бы дважды (нет ни выручки, ни товара)
        conn.execute("""DELETE FROM expense_entries WHERE shop_id=? AND id IN (
                            SELECT writeoff_expense_id FROM installment_plans
                            WHERE car_id=? AND shop_id=? AND writeoff_expense_id IS NOT NULL)""",
                     (shop_id, car["id"], shop_id))
        plan_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM installment_plans WHERE car_id=? AND shop_id=?", (car["id"], shop_id)
        ).fetchall()]
        for pid in plan_ids:
            conn.execute("DELETE FROM installment_payments WHERE plan_id=?", (pid,))
        conn.execute("DELETE FROM installment_plans WHERE car_id=? AND shop_id=?", (car["id"], shop_id))
        conn.execute("DELETE FROM oil_changes WHERE car_id=?", (car["id"],))
        for table in ("call_log", "nudge_log"):   # отзывы остаются: рейтинг точки не меняется от удаления машины
            conn.execute(f"DELETE FROM {table} WHERE car_id=? AND shop_id=?", (car["id"], shop_id))
        conn.execute("DELETE FROM cars WHERE id=? AND shop_id=?", (car["id"], shop_id))
        for pid, qty, store_part in returns:
            if conn.execute("SELECT 1 FROM products WHERE id=? AND shop_id=?", (pid, shop_id)).fetchone():
                _sale_return(conn, pid, qty, store_part)
        conn.commit()
    return True


@_serialized
def create_or_update_car(shop_id: int, plate_number: str, client_id: int, car_brand: str = None, car_model: str = None,
                         vin: str = None):
    vin = normalize_vin(vin)
    with get_conn() as conn:
        plate_number = _stored_plate(conn, shop_id, plate_number)
        existing = conn.execute(
            "SELECT id FROM cars WHERE shop_id=? AND plate_number=?", (shop_id, plate_number)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE cars SET car_brand=COALESCE(?, car_brand), car_model=COALESCE(?, car_model), "
                "vin=COALESCE(?, vin) WHERE id=?",
                (car_brand, car_model, vin, existing["id"])
            )
            conn.commit()
            return existing["id"]
        else:
            cur = conn.execute(
                "INSERT INTO cars (shop_id, plate_number, client_id, car_brand, car_model, passport_token, vin) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (shop_id, plate_number, client_id, car_brand, car_model, secrets.token_urlsafe(16), vin)
            )
            conn.commit()
            return cur.lastrowid


def _phone_tail(phone) -> str:
    """Последние 9 цифр телефона — чтобы +998 90 123-45-67 и 901234567 были
    одним номером. Короче 9 цифр — не ключ (пусто)."""
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    return digits[-9:] if len(digits) >= 9 else ""


_DUE_RANK = {"over": 0, "soon": 1, "ok": 2, "none": 3}


def _car_due_status(history, today=None) -> dict:
    """Когда машине пора на замену — по плану последней записи: моторное масло
    и масло коробки. over — срок вышел, soon — до 1000 км или 14 дней, ok —
    есть запас, none — плана нет. Деньги и закупка тут не участвуют."""
    today = today or datetime.now().date()
    out = {"state": "none", "km_left": None, "days_left": None, "what": None}
    if not history:
        return out
    last = history[0]
    est_km = car_health(history, today).get("est_km")
    best = None
    for what, km_key, date_key in (("oil", "next_mileage", "next_change_date"),
                                   ("atf", "atf_next_mileage", "atf_next_date")):
        km_plan, date_plan = last.get(km_key), _day(last.get(date_key))
        if not km_plan and not date_plan:
            continue
        km_left = (km_plan - est_km) if (km_plan and est_km is not None) else None
        days_left = (date_plan - today).days if date_plan else None
        if (km_left is not None and km_left < 0) or (days_left is not None and days_left < 0):
            state = "over"
        elif (km_left is not None and km_left <= 1000) or (days_left is not None and days_left <= 14):
            state = "soon"
        elif km_left is None and days_left is None:
            continue
        else:
            state = "ok"
        cand = {"state": state, "km_left": km_left, "days_left": days_left, "what": what}
        if best is None or _DUE_RANK[state] < _DUE_RANK[best["state"]]:
            best = cand
    return best or out


def get_owner_cars(shop_id: int, plate: str, limit_other: int = 10) -> list:
    """Все машины владельца этой машины: свои на точке + машины с тем же
    телефоном на ДРУГИХ точках OilBook. Для каждой — номер, модель, статус
    «когда менять», последний визит. Без цен, без телефона, без закупки —
    только то, что и так видно в общей истории машины."""
    today = datetime.now().date()
    with get_conn() as conn:
        plate = _stored_plate(conn, shop_id, plate)
        cur = conn.execute(
            "SELECT c.client_id, cl.phone, cl.telegram_id FROM cars c JOIN clients cl ON cl.id=c.client_id "
            "WHERE c.shop_id=? AND c.plate_number=?", (shop_id, plate)).fetchone()
        if not cur:
            return []
        # карточки этого же человека на точке: та же, тот же телефон, тот же Telegram
        ids = {cur["client_id"]}
        if _family_key(cur["phone"]):
            ids.update(r["id"] for r in _clients_same_phone(conn, shop_id, cur["phone"]))
        if cur["telegram_id"] is not None:
            ids.update(r["id"] for r in conn.execute("SELECT id FROM clients WHERE shop_id=? AND telegram_id=?",
                                                     (shop_id, cur["telegram_id"])).fetchall())
        rows = [(dict(r), None) for r in conn.execute(
            "SELECT id, plate_number, car_brand, car_model FROM cars WHERE shop_id=? AND client_id IN "
            f"({','.join('?' * len(ids))}) LIMIT 30", (shop_id, *ids)).fetchall()]
        own_plates = {r["plate_number"] for r, _ in rows}
        key = _phone_tail(cur["phone"])
        if key:
            norm = ("REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(cl.phone,'+',''),' ',''),'-',''),'(',''),')','')")
            seen = set()
            for r in conn.execute(
                    "SELECT c.id, c.plate_number, c.car_brand, c.car_model, s.shop_name "
                    "FROM clients cl JOIN cars c ON c.client_id=cl.id JOIN shops s ON s.id=cl.shop_id "
                    f"WHERE cl.shop_id != ? AND s.is_active=1 AND {norm} LIKE ? "
                    "ORDER BY c.id DESC LIMIT 60", (shop_id, "%" + key)).fetchall():
                pl = r["plate_number"]
                if pl in own_plates or pl in seen or pl == plate:
                    continue
                seen.add(pl)
                rows.append((dict(r), r["shop_name"] or ""))
                if len(seen) >= limit_other:
                    break
        out = []
        for car, shop_name in rows:
            hist = [dict(h) for h in conn.execute(
                "SELECT * FROM oil_changes WHERE car_id=? ORDER BY change_date DESC, id DESC LIMIT 30",
                (car["id"],)).fetchall()]
            st = _car_due_status(hist, today)
            out.append({
                "plate": car["plate_number"], "brand": car.get("car_brand"), "model": car.get("car_model"),
                "current": car["plate_number"] == plate, "shop": shop_name,
                "state": st["state"], "what": st["what"], "km_left": st["km_left"], "days_left": st["days_left"],
                "last_date": hist[0].get("change_date") if hist else None,
                "last_mileage": hist[0].get("mileage") if hist else None,
            })
    out.sort(key=lambda c: (_DUE_RANK[c["state"]], c["km_left"] if c["km_left"] is not None else 10 ** 9))
    return out


def get_car_history(shop_id: int, plate_number: str):
    with get_conn() as conn:
        plate_number = _stored_plate(conn, shop_id, plate_number)
        row = conn.execute("""
            SELECT c.*, cl.full_name as owner_name, cl.phone as owner_phone,
                   cl.link_token, cl.telegram_id
            FROM cars c JOIN clients cl ON cl.id = c.client_id
            WHERE c.shop_id=? AND c.plate_number=?
        """, (shop_id, plate_number)).fetchone()
        if not row:
            return None, []
        history = conn.execute(
            "SELECT * FROM oil_changes WHERE car_id=? ORDER BY change_date DESC, id DESC",
            (row["id"],)
        ).fetchall()
        return dict(row), [dict(h) for h in history]


def get_popular_item_sets(shop_id: int, car_model: str, limit: int = 3, days: int = 365):
    """«Готовые наборы» для быстрого ввода: самые частые сочетания масла и
    фильтров, которые эта точка ставила на такую же модель машины за год.
    Ничего настраивать не нужно — наборы появляются сами из истории.
    Наружу отдаём только то, что нужно для заполнения формы (без закупки)."""
    model = (car_model or "").strip().lower()
    if len(model) < 2:
        return []
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.items_json, oc.change_date, oc.id
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND ulower(trim(c.car_model))=? AND oc.change_date>=?
              AND oc.items_json IS NOT NULL AND oc.items_json<>''
            ORDER BY oc.change_date DESC, oc.id DESC
            LIMIT 400
        """, (shop_id, model, since)).fetchall()
    groups = {}
    for r in rows:
        try:
            items = json.loads(r["items_json"] or "[]") or []
        except (TypeError, ValueError):
            continue
        picked = []
        for it in items:
            if not isinstance(it, dict):
                continue
            key = str(it.get("key") or "")
            if it.get("own") or not (key.startswith("fluid_") or key.startswith("filter_")):
                continue
            try:
                qty = float(it.get("qty") or 0)
            except (TypeError, ValueError):
                qty = 0
            if qty <= 0:
                continue
            ident = str(it.get("product_id") or "") or str(it.get("brand") or "").strip().upper()
            if not ident:
                continue
            picked.append((key, ident, round(qty, 2) if key.startswith("fluid_") else 1, it))
        if not picked or not any(p[0].startswith("fluid_") for p in picked):
            continue
        picked.sort(key=lambda p: (p[0], p[1]))
        sig = tuple((p[0], p[1], p[2]) for p in picked)
        g = groups.get(sig)
        if g is None:
            clean = []
            for key, _ident, qty, it in picked:
                try:
                    price = float(it.get("unit_price") or 0)
                except (TypeError, ValueError):
                    price = 0
                clean.append({
                    "key": key, "name": str(it.get("name") or "")[:120],
                    "brand": str(it.get("brand") or "")[:80] or None,
                    "product_id": it.get("product_id"),
                    "qty": qty, "unit_price": price, "total": round(price * qty),
                })
            groups[sig] = {"count": 1, "items": clean}
        else:
            g["count"] += 1
    sets = [g for g in groups.values() if g["count"] >= 2]
    sets.sort(key=lambda g: -g["count"])
    return sets[:limit]


# Интервалы замены расходников (км, месяцев) — для подсказки «пора менять»
# на табло у входа и мастеру. Моторное масло и масляный фильтр сюда не входят:
# их срок уже посчитан в самой записи (next_change_date / next_mileage).
SERVICE_INTERVALS = {
    "filter_1": (15000, 12),  # воздушный фильтр
    "filter_2": (15000, 12),  # салонный фильтр
    "filter_3": (30000, 24),  # топливный фильтр
    "fluid_3": (40000, 24),   # тормозная жидкость
    "fluid_2": (60000, 36),   # антифриз
    "fluid_1": (60000, 48),   # масло КПП
    "fluid_4": (60000, 48),   # масло редуктора
}


def _day(s):
    try:
        return datetime.strptime(str(s or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _service_items(h):
    try:
        items = json.loads(h.get("items_json") or "[]") or []
    except (TypeError, ValueError):
        return []
    return [i for i in items if isinstance(i, dict)]


def _has_engine_oil(h) -> bool:
    """В записи меняли моторное масло (старые записи без позиций — это замена масла)."""
    items = _service_items(h)
    return not items or any(i.get("key") == "fluid_0" for i in items)


def _has_atf(h) -> bool:
    return any(i.get("key") == "fluid_1" for i in _service_items(h))


def car_daily_km(history):
    """Сколько машина проезжает в день: что указал мастер, а если не указывал —
    по пробегам в истории самой машины (самый старый и самый свежий визит,
    между ними хотя бы 14 дней). None — оценить нельзя."""
    daily = next((h.get("daily_km") for h in history if h.get("daily_km")), None)
    if daily:
        return daily
    pts = sorted(((d, h["mileage"]) for h in history
                  if h.get("mileage") and (d := _day(h.get("change_date")))), key=lambda x: x[0])
    if len(pts) < 2:
        return None
    (d0, km0), (d1, km1) = pts[0], pts[-1]
    days, km = (d1 - d0).days, km1 - km0
    if days < 14 or km <= 0:
        return None
    v = round(km / days)
    return v if 1 <= v <= 2000 else None


def estimate_km_now(history, today=None):
    """Примерный пробег на сегодня: последний известный пробег + пробег в день
    × прошедшие дни. None — если пробег в день не известен и не оценивается."""
    today = today or datetime.now().date()
    daily = car_daily_km(history)
    if not daily:
        return None
    last = max((h for h in history if h.get("mileage") and _day(h.get("change_date"))),
               key=lambda h: (_day(h.get("change_date")), h.get("id") or 0), default=None)
    if not last:
        return None
    return int(last["mileage"] + daily * max(0, (today - _day(last["change_date"])).days))


def _due_ratio(start, next_date, next_km, today, est_km):
    """Доля срока (1.0 = пора менять) от записи start до срока по дате и/или пробегу."""
    ratio = None
    d0, d1 = _day(start.get("change_date")) if start else None, _day(next_date)
    if d0 and d1 and d1 > d0:
        ratio = (today - d0).days / (d1 - d0).days
    km0 = (start or {}).get("mileage")
    if est_km is not None and next_km and km0 and next_km > km0:
        r2 = (est_km - km0) / (next_km - km0)
        ratio = r2 if ratio is None else max(ratio, r2)
    return ratio


def car_health(history, today=None):
    """Износ расходников машины: {"est_km": пробег сейчас или None,
    "oil": доля срока масла или None, "items": {ключ: (доля, меняли_здесь)}}.
    Доля 1.0 = срок вышел. Пробег на сегодня оценивается по последней записи и
    пробегу в день; без него считаем только по времени. Позицию, которую на
    этой точке ещё не меняли, отсчитываем от первого визита."""
    if not history:
        return {"est_km": None, "oil": None, "items": {}}
    today = today or datetime.now().date()
    last, first = history[0], history[-1]
    est_km = estimate_km_now(history, today)

    items = {}
    for key, (km_int, months_int) in SERVICE_INTERVALS.items():
        done = next((h for h in history if any(i.get("key") == key for i in _service_items(h))), None)
        base = done or first
        d = _day(base.get("change_date"))
        if not d:
            continue
        ratio = ((today - d).days / 30.4) / months_int
        if est_km is not None and base.get("mileage"):
            ratio = max(ratio, (est_km - base["mileage"]) / km_int)
        items[key] = (ratio, done is not None)

    # масло: его срок посчитан в записи (next_change_date / next_mileage) и
    # переносится в последнюю запись; отсчёт — от визита, где масло МЕНЯЛИ
    # (если после него заезжали только за АКПП, срок не «сжимается»)
    oil_base = next((h for h in history if _has_engine_oil(h)), last)
    oil = _due_ratio(oil_base, last.get("next_change_date"), last.get("next_mileage"), today, est_km)
    atf_base = next((h for h in history if _has_atf(h)), None)
    atf = _due_ratio(atf_base, last.get("atf_next_date"), last.get("atf_next_mileage"), today, est_km) \
        if atf_base else None
    return {"est_km": est_km, "oil": oil, "atf": atf, "items": items}


def service_recommendation(history, today=None, health=None):
    """Что этой машине больше всего пора поменять — ключ позиции (filter_1,
    fluid_3…) или None. history — записи из get_car_history (свежие первыми).
    Если из дополнительного ничего не просрочено, но вышел срок масла —
    советуем масло (fluid_0)."""
    health = health or car_health(history, today)
    best, best_ratio = None, 0.0
    for key, (ratio, changed_here) in health["items"].items():
        if not changed_here:
            # на этой точке ещё не меняли — возможно, меняли в другом месте:
            # советуем с запасом, а не ровно по сроку от первого визита
            ratio *= 0.85
        if ratio >= 1.0 and ratio > best_ratio:
            best, best_ratio = key, ratio
    if best:
        return best
    if health["oil"] is not None and health["oil"] >= 1.0:
        return "fluid_0"
    return None


def last_service_summary(history):
    """Прошлая замена для табло у входа — БЕЗ цен: дата, пробег и что
    меняли (позиция, марка, литры). У старых записей без позиций — тип
    услуги и марка масла."""
    if not history:
        return None
    last = history[0]
    items = [{"key": i.get("key") or "", "name": i.get("name") or "", "brand": i.get("brand") or "",
              "qty": i.get("qty")} for i in _service_items(last) if i.get("name")]
    if not items and last.get("service_type"):
        items = [{"key": "", "name": last["service_type"], "brand": last.get("oil_brand") or "", "qty": None}]
    return {"date": last.get("change_date"), "mileage": last.get("mileage"), "items": items}


def get_cross_network_history(plate: str, exclude_shop_id: int):
    """История этой машины на ДРУГИХ точках платформы (не текущей) — по
    госномеру, между вообще всеми точками, независимо от владельца.
    Сознательно БЕЗ цены — только дата, пробег, что делали: стоимость
    услуги остаётся внутренним делом каждой отдельной точки, а факт и
    состав обслуживания — общая история самой машины. Доступно
    автоматически всем ролям точки (владелец/филиал/сотрудник), явного
    согласия клиента не требуется — решение принято осознанно, риск
    минимален, раз не передаются ни телефон, ни деньги."""
    plate = normalize_plate(plate)
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT s.shop_name, oc.change_date, oc.mileage, oc.service_type, oc.items_json, oc.notes
            FROM oil_changes oc
            JOIN cars c ON c.id = oc.car_id
            JOIN shops s ON s.id = c.shop_id
            WHERE c.plate_number = ? AND c.shop_id != ?
            ORDER BY oc.change_date DESC, oc.id DESC
        """, (plate, exclude_shop_id)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        # заметки мастера (состояние двигателя, коробки и т.п.) видны и
        # другим точкам — чтобы следующий мастер знал, на что смотреть.
        # Под полем «Заметки» точку предупреждают, что их видят все мастера
        n = " ".join(str(d.get("notes") or "").split())[:500]
        d["notes"] = n or None
        # в items_json чужой точки лежат её цены продажи и закупки — наружу
        # отдаём только ЧТО делали (позиция, марка, количество), без денег
        if d.get("items_json"):
            try:
                items = json.loads(d["items_json"]) or []
                d["items_json"] = json.dumps([
                    {k: it.get(k) for k in ("key", "name", "brand", "qty", "unit") if it.get(k) is not None}
                    for it in items
                ], ensure_ascii=False)
            except (TypeError, ValueError):
                d["items_json"] = None
        out.append(d)
    return out


def get_car_by_passport_token(token: str):
    """Машина по токену сервисного паспорта — для публичной страницы, без
    входа в систему. Специально НЕ отдаёт телефон владельца и внутренние
    ID — это публичная ссылка, её может открыть кто угодно (например,
    покупатель машины), только то, что нужно для подтверждения истории
    обслуживания."""
    with get_conn() as conn:
        row = conn.execute("""
            SELECT c.plate_number, c.car_brand, c.car_model, c.passport_token,
                   cl.full_name as owner_name, s.shop_name, s.id as shop_id, c.id as car_id
            FROM cars c
            JOIN clients cl ON cl.id = c.client_id
            JOIN shops s ON s.id = c.shop_id
            WHERE c.passport_token=? OR c.passport_alias=?
        """, (token, token)).fetchone()
        if not row:
            return None, []
        history = conn.execute(
            "SELECT change_date, mileage, service_type, cost, items_json, notes, "
            "COALESCE(discount_amount, 0) AS discount_amount FROM oil_changes "
            "WHERE car_id=? ORDER BY change_date DESC, id DESC",
            (row["car_id"],)
        ).fetchall()
        return dict(row), [dict(h) for h in history]


def get_last_service(car_id: int):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM oil_changes WHERE car_id=? ORDER BY change_date DESC, id DESC LIMIT 1",
            (car_id,)
        ).fetchone()
        return dict(row) if row else None


def get_all_cars_overview(shop_id: int):
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT
                c.id as car_id, c.plate_number, c.car_brand, c.car_model,
                cl.full_name as owner_name, cl.phone as owner_phone,
                cl.link_token, cl.telegram_id, cl.id as client_id,
                oc.change_date, oc.mileage, oc.service_type, oc.oil_brand,
                oc.next_change_date, oc.next_mileage, oc.cost,
                oc.atf_next_date, oc.atf_next_mileage
            FROM cars c JOIN clients cl ON cl.id = c.client_id
            LEFT JOIN oil_changes oc ON oc.id = (
                SELECT id FROM oil_changes WHERE car_id=c.id ORDER BY change_date DESC, id DESC LIMIT 1)
            WHERE c.shop_id=? AND c.plate_number <> '#SALE'
            ORDER BY c.created_at DESC
        """, (shop_id,)).fetchall()
        return [dict(r) for r in rows]


# ---------- Замены масла / обслуживание ----------

def normalize_discount(subtotal, discount, discount_pct=None):
    """Скидка не может быть меньше 0 и больше суммы позиций. Процент
    сохраняем только если он разумный (0 < % ≤ 100)."""
    try:
        d = int(round(float(discount or 0)))
    except (TypeError, ValueError):
        raise ValueError("неверная скидка")
    subtotal = int(round(subtotal or 0))
    d = max(0, min(d, subtotal))
    pct = None
    if d > 0 and discount_pct not in (None, ""):
        try:
            pct = float(discount_pct)
        except (TypeError, ValueError):
            pct = None
        if pct is not None and not (0 < pct <= 100):
            pct = None
        if pct is not None:
            pct = round(pct, 2)
    return d, pct


@_serialized
def add_oil_change(car_id: int, mileage, service_type: str, oil_brand: str, filter_changed: bool,
                    cost, interval_value: int, interval_unit: str = "months", notes: str = "",
                    next_mileage=None, items=None, cash_amount=None, card_amount=None,
                    allow_debt=False, discount=0, discount_pct=None, employee_id=None, master_id=None,
                    atf=None):
    """atf — напоминание о масле АКПП, если оно в этом визите:
    {"interval_value": месяцев, "next_mileage": км}. Напоминания хранятся в
    последней записи машины: если в визите нет моторного масла (или масла
    АКПП), его напоминание переносится с прошлой записи, а не пропадает.
    master_id — кто из сотрудников ДЕЛАЛ замену (для зарплаты и рейтинга);
    если не указан — тот, кто внёс (employee_id).
    employee_id — кто из сотрудников внёс запись (None — владелец/бот):
    наличные этой записи попадают в «кассу» сотрудника до сдачи владельцу.
    items (необязательно) — детализированный список позиций вида
    [{"name": "Моторное масло", "brand": "MITANOL", "unit_price": 45000, "qty": 4, "total": 180000}, ...]
    Если передан — стоимость и итоговое описание считаются по нему, а service_type/oil_brand/cost
    выше игнорируются (оставлены для обратной совместимости со старым простым способом внесения,
    которым по-прежнему пользуется бот в Telegram).
    cash_amount/card_amount — разбивка оплаты (сколько наличными, сколько картой). Если не переданы —
    вся сумма считается наличными (обратная совместимость со старыми вызовами и ботом)."""
    change_date = datetime.now().strftime("%Y-%m-%d")
    if interval_value:
        if interval_unit == "days":
            next_date = (datetime.now() + timedelta(days=interval_value)).strftime("%Y-%m-%d")
        else:
            next_date = (datetime.now() + relativedelta(months=interval_value)).strftime("%Y-%m-%d")
    else:
        next_date = None

    items_json = None
    if not items:
        discount, discount_pct = 0, None  # без позиций (бот) скидки нет
    stock_moves = []  # (product_id, qty) — списываются ниже в ОДНОЙ транзакции с самой записью
    items = sanitize_items(items)
    if items:
        with get_conn() as _conn:
            car_row = _conn.execute("SELECT shop_id FROM cars WHERE id=?", (car_id,)).fetchone()
        item_shop_id = car_row["shop_id"] if car_row else None
        for item in items:
            pid = item.get("product_id")
            if pid and item_shop_id:
                product = get_product(pid, item_shop_id)
                if product:
                    # цена закупки — всегда со склада на момент продажи, не из запроса
                    item["cost_price"] = product.get("purchase_price")
                    _stamp_item_dir(item, product)
                    # обычная цена — со склада; продали дороже — это наценка
                    if product.get("sell_price") and not item.get("bonus"):
                        item["list_price"] = product["sell_price"]
                    if product.get("unit"):  # литры или штуки — как на складе (для чека и истории)
                        item["unit"] = str(product["unit"])[:20]
                    stock_moves.append((pid, item.get("qty") or 0))
                else:
                    item["product_id"] = None  # товар не принадлежит этой точке — не связываем со складом
            elif pid:
                item["product_id"] = None
        _check_bonus_items(items)
        items_json = json.dumps(items, ensure_ascii=False)
        cost = round(sum(i.get("total", 0) for i in items))
        # скидка: клиент платит сумму позиций минус скидку
        discount, discount_pct = normalize_discount(cost, discount, discount_pct)
        cost -= discount
        names = [i["name"] for i in items]
        service_type = ", ".join(names) if names else "Обслуживание"
        motor_oil = next((i for i in items if i.get("key") == "fluid_0"), None)
        oil_brand = motor_oil["brand"] if motor_oil and motor_oil.get("brand") else None
        filter_changed = any((i.get("key") or "").startswith("filter_") for i in items)

    if cash_amount is None and card_amount is None and not allow_debt:
        # «в долг» без предоплаты — оплата 0, а не «всё наличными»: иначе долг
        # получался нулевым и не попадал ни в «Долги», ни в статистику
        cash_amount, card_amount = cost, 0
    else:
        cash_amount = cash_amount or 0
        card_amount = card_amount or 0
    if items:
        # без долга нал + карта = сумма (долг, если есть, — сумма минус оплата;
        # его оформляет вызывающий код по reconcile_payment)
        cash_amount, card_amount, _debt = reconcile_payment(cost, cash_amount, card_amount, with_debt=allow_debt)

    with get_conn() as conn:
        # всё ниже — одна транзакция: либо сохранится и запись, и списание
        # со склада, либо ничего (раньше склад списывался отдельно и при сбое
        # сохранения записи товар «пропадал»)
        if stock_moves:
            for item in items:
                pid = item.get("product_id")
                if pid and any(pid == m[0] for m in stock_moves):
                    item["store_qty"] = _sale_take(conn, pid, item.get("qty") or 0)
            items_json = json.dumps(items, ensure_ascii=False)
        keys = {i.get("key") for i in items} if items else {"fluid_0"}  # без позиций (бот) — замена масла
        prev = conn.execute("SELECT * FROM oil_changes WHERE car_id=? ORDER BY id DESC LIMIT 1",
                            (car_id,)).fetchone()
        prev = dict(prev) if prev else {}
        rem_count, rem_last = 0, None
        if "fluid_0" not in keys:
            # моторное масло не меняли — его напоминание остаётся прежним (в том
            # числе у тех, кто «записался»: приехал за фильтром, а масло ещё впереди)
            live = prev.get("status") in ("active", "booked")
            next_date = prev.get("next_change_date") if live else None
            next_mileage = prev.get("next_mileage") if live else None
            interval_value = prev.get("interval_months") if live else None
            interval_unit = (prev.get("interval_unit") if live else None) or interval_unit
            rem_count, rem_last = (prev.get("reminder_count") or 0, prev.get("last_reminder_date")) if live else (0, None)
        if "fluid_1" in keys:
            months = int((atf or {}).get("interval_value") or ATF_DEFAULT_MONTHS)
            atf_row = {
                "atf_next_date": (datetime.now() + relativedelta(months=months)).strftime("%Y-%m-%d"),
                "atf_next_mileage": (atf or {}).get("next_mileage")
                or (int(mileage) + ATF_DEFAULT_KM if str(mileage or "").isdigit() else None),
                "atf_interval_months": months, "atf_reminder_count": 0, "atf_last_reminder_date": None,
            }
        else:
            atf_row = {k: prev.get(k) for k in ATF_FIELDS}
            atf_row["atf_reminder_count"] = atf_row["atf_reminder_count"] or 0
        # «записался» и приехал — старая запись тоже закрыта, иначе машина
        # так и числилась бы просроченной в «Базе»
        conn.execute("UPDATE oil_changes SET status='done' WHERE car_id=? AND status IN ('active', 'booked')", (car_id,))
        cur = conn.execute("""
            INSERT INTO oil_changes
                (car_id, change_date, mileage, service_type, oil_brand, filter_changed, cost,
                 cash_amount, card_amount, interval_months, interval_unit, next_change_date,
                 next_mileage, items_json, notes, status, discount_amount, discount_pct, employee_id, master_id,
                 reminder_count, last_reminder_date, atf_next_date, atf_next_mileage, atf_interval_months,
                 atf_reminder_count, atf_last_reminder_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (car_id, change_date, mileage, service_type, oil_brand, int(bool(filter_changed)), cost,
              cash_amount, card_amount, interval_value, interval_unit, next_date, next_mileage, items_json, notes,
              discount, discount_pct, employee_id, master_id, rem_count, rem_last,
              *[atf_row[k] for k in ATF_FIELDS]))
        # время визита — для «загрузки по часам» в статистике
        conn.execute("UPDATE oil_changes SET created_at=? WHERE id=?", (_now_s(), cur.lastrowid))
        conn.commit()
        return cur.lastrowid, next_date


# ---------- Продажа без машины и «Мелкие услуги за день» ----------
# Хранятся обычными записями (oil_changes) на служебной «машине» точки с
# номером WALKIN_PLATE — так выручка, прибыль, касса сотрудника, закрытие дня,
# склад и статистика считаются сами. Из базы машин, клиентов, напоминаний и
# сводок служебная машина исключена.
WALKIN_PLATE = "#SALE"
WALKIN_KINDS = ("sale", "day_svc", "used_oil")


def get_walkin_car(shop_id: int) -> int:
    with WRITE_LOCK, get_conn() as conn:
        row = conn.execute("SELECT id FROM cars WHERE shop_id=? AND plate_number=?",
                           (shop_id, WALKIN_PLATE)).fetchone()
        if row:
            return row["id"]
        cur = conn.execute("INSERT INTO clients (shop_id, full_name, link_token) VALUES (?, ?, ?)",
                           (shop_id, "—", generate_token()))
        car = conn.execute("INSERT INTO cars (shop_id, plate_number, client_id) VALUES (?, ?, ?)",
                           (shop_id, WALKIN_PLATE, cur.lastrowid))
        conn.commit()
        return car.lastrowid


def add_walkin(shop_id: int, kind: str, items, cash_amount=None, card_amount=None,
               employee_id=None, day: str = None, allow_debt: bool = False,
               discount=0, discount_pct=None):
    """kind: sale — продажа без машины (товары склада, списываются), day_svc —
    мелкие услуги одной суммой за день (подкачка и т.п.). discount — скидка
    покупателю суммой (discount_pct — если давали процентом). Возвращает id записи."""
    if kind not in WALKIN_KINDS:
        raise ValueError("bad kind")
    with WRITE_LOCK:
        car_id = get_walkin_car(shop_id)
        oc_id, _ = add_oil_change(car_id, None, kind, None, False, None, 0, "months", "",
                                  items=items, cash_amount=cash_amount, card_amount=card_amount,
                                  employee_id=employee_id, allow_debt=allow_debt,
                                  discount=discount or 0, discount_pct=discount_pct)
        with get_conn() as conn:
            fields, vals = ["service_type=?", "status='done'"], [kind]
            if day and day != datetime.now().strftime("%Y-%m-%d"):
                fields.append("change_date=?")
                vals.append(day)
            conn.execute(f"UPDATE oil_changes SET {', '.join(fields)} WHERE id=?", (*vals, oc_id))
            conn.commit()
    return oc_id


def list_walkin(shop_id: int, day: str, kind: str) -> list:
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.id, oc.cost, oc.cash_amount, oc.card_amount, oc.items_json, oc.employee_id
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND c.plate_number=? AND oc.change_date=? AND oc.service_type=?
            ORDER BY oc.id
        """, (shop_id, WALKIN_PLATE, day, kind)).fetchall()
    out = []
    for r in rows:
        try:
            items = json.loads(r["items_json"] or "[]") or []
        except (TypeError, ValueError):
            items = []
        out.append({"id": r["id"], "total": r["cost"] or 0, "employee_id": r["employee_id"],
                    "items": [{"name": i.get("brand") or i.get("name"), "qty": i.get("qty"), "total": i.get("total")}
                              for i in items if isinstance(i, dict)]})
    return out


def list_walkin_sales(shop_id: int, day: str) -> list:
    """Продажи без машины за день — полностью, для «Изменить / Возврат /
    Удалить»: позиции с товаром склада, скидка, оплата и долг."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.id, oc.cost, oc.cash_amount, oc.card_amount, oc.items_json, oc.employee_id,
                   oc.discount_amount, oc.discount_pct, oc.created_at, oc.change_date,
                   (SELECT COALESCE(SUM(ip.total_amount), 0) FROM installment_plans ip
                    WHERE ip.oil_change_id = oc.id AND ip.shop_id = c.shop_id) AS debt,
                   (SELECT ip.debtor_name FROM installment_plans ip
                    WHERE ip.oil_change_id = oc.id AND ip.shop_id = c.shop_id ORDER BY ip.id DESC LIMIT 1) AS debtor
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND c.plate_number=? AND oc.change_date=? AND oc.service_type='sale'
            ORDER BY oc.id DESC
        """, (shop_id, WALKIN_PLATE, day)).fetchall()
    keep = ("key", "name", "brand", "unit", "product_id", "qty", "unit_price", "total", "bonus", "list_price")
    out = []
    for r in rows:
        try:
            items = json.loads(r["items_json"] or "[]") or []
        except (TypeError, ValueError):
            items = []
        out.append({"id": r["id"], "total": r["cost"] or 0, "cash": r["cash_amount"] or 0,
                    "card": r["card_amount"] or 0, "debt": r["debt"] or 0, "debtor": r["debtor"],
                    "discount": r["discount_amount"] or 0, "discount_pct": r["discount_pct"],
                    "employee_id": r["employee_id"], "day": r["change_date"],
                    "time": str(r["created_at"] or "")[11:16],
                    "items": [{k: i.get(k) for k in keep if i.get(k) is not None}
                              for i in items if isinstance(i, dict)]})
    return out


def get_oil_change_for_shop(oc_id: int, shop_id: int):
    """Запись обслуживания, только если она принадлежит указанной точке —
    проверка прав перед редактированием/удалением."""
    with get_conn() as conn:
        row = conn.execute("""
            SELECT oc.*, c.plate_number AS plate_number FROM oil_changes oc
            JOIN cars c ON c.id = oc.car_id
            WHERE oc.id=? AND c.shop_id=?
        """, (oc_id, shop_id)).fetchone()
        return dict(row) if row else None


def _record_keys(record: dict) -> set:
    """Что было в визите (ключи позиций). Запись без позиций (из бота) — это
    замена моторного масла."""
    raw = record.get("items_json")
    if not raw:
        return {"fluid_0"}
    try:
        return {i.get("key") for i in json.loads(raw) if isinstance(i, dict)}
    except (TypeError, ValueError):
        return {"fluid_0"}


OIL_REMINDER_FIELDS = ("next_change_date", "next_mileage", "interval_months", "interval_unit",
                       "reminder_count", "last_reminder_date")


def _shift_date(base: str, value, unit) -> str:
    day = datetime.strptime(str(base)[:10], "%Y-%m-%d")
    step = timedelta(days=int(value)) if unit == "days" else relativedelta(months=int(value))
    return (day + step).strftime("%Y-%m-%d")


def _edit_reminders(conn, existing: dict, keys: set, fields: dict, interval_value, interval_unit,
                    next_mileage, atf_next_mileage) -> None:
    """Напоминания при исправлении записи — дописывает их в fields.
    • Срок пересчитывается, только если исправили сам срок (или дату визита),
      либо в запись добавили моторное масло. Раньше он считался заново при
      ЛЮБОЙ правке (окно всегда присылает срок): исправил марку фильтра —
      и дата, которую клиент сдвинул кнопкой «уже поменял», пропадала.
    • Масло добавили — напоминание появляется, убрали — возвращается то,
      что было до этого визита. Так же для масла АКПП."""
    car_id, oc_id = existing["car_id"], existing["id"]
    day = fields.get("change_date") or existing["change_date"]
    moved = day != existing["change_date"]
    before = _record_keys(existing)
    had_oil, has_oil = "fluid_0" in before, "fluid_0" in keys
    had_atf, has_atf = "fluid_1" in before, "fluid_1" in keys
    prev = None
    if (had_oil and not has_oil) or (had_atf and not has_atf):
        row = conn.execute("SELECT * FROM oil_changes WHERE car_id=? AND id<? ORDER BY id DESC LIMIT 1",
                           (car_id, oc_id)).fetchone()
        prev = dict(row) if row else {}

    if had_oil and not has_oil:
        for k in OIL_REMINDER_FIELDS:
            fields[k] = prev.get(k)
        fields["reminder_count"] = fields["reminder_count"] or 0
        fields["interval_unit"] = fields["interval_unit"] or "months"
    else:
        value = interval_value if interval_value is not None else existing.get("interval_months")
        unit = interval_unit or existing.get("interval_unit") or "months"
        changed = (value or 0) != (existing.get("interval_months") or 0) \
            or (bool(value) and unit != (existing.get("interval_unit") or "months"))
        if changed or (has_oil and (moved or not had_oil)):
            base = day
            if not has_oil:
                # в этом визите масла нет — срок считается от той замены, где оно было
                for r in conn.execute("SELECT * FROM oil_changes WHERE car_id=? AND id<? ORDER BY id DESC", (car_id, oc_id)):
                    if "fluid_0" in _record_keys(dict(r)):
                        base = r["change_date"]
                        break
            next_date = _shift_date(base, value, unit) if value else None
            fields["interval_months"], fields["interval_unit"] = value, unit
            fields["next_change_date"] = next_date
            if next_date != existing.get("next_change_date"):
                # срок исправили — напоминания по этой записи начинаем заново
                # (раньше повтор мог прийти раньше нового срока, а если все 6
                # напоминаний уже ушли — не приходило ничего)
                fields["reminder_count"], fields["last_reminder_date"] = 0, None
                if existing.get("status") in ("booked", "changed_elsewhere") and conn.execute(
                        "SELECT MAX(id) FROM oil_changes WHERE car_id=?", (car_id,)).fetchone()[0] == oc_id:
                    fields["status"] = "active"
        if next_mileage is not None:
            fields["next_mileage"] = next_mileage

    if had_atf and not has_atf:
        for k in ATF_FIELDS:
            fields[k] = prev.get(k)
        fields["atf_reminder_count"] = fields["atf_reminder_count"] or 0
    elif has_atf and (moved or not had_atf):
        months = (existing.get("atf_interval_months") if had_atf else None) or ATF_DEFAULT_MONTHS
        fields["atf_interval_months"] = months
        fields["atf_next_date"] = _shift_date(day, months, "months")
        fields["atf_reminder_count"], fields["atf_last_reminder_date"] = 0, None
        if not had_atf:
            km = fields.get("mileage") or existing.get("mileage")
            fields["atf_next_mileage"] = atf_next_mileage or (
                int(km) + ATF_DEFAULT_KM if str(km or "").isdigit() else None)
    if has_atf and had_atf and atf_next_mileage is not None and atf_next_mileage != existing.get("atf_next_mileage"):
        # срок АКПП исправили — напоминания по нему начинаем заново
        fields["atf_next_mileage"] = atf_next_mileage
        fields["atf_reminder_count"], fields["atf_last_reminder_date"] = 0, None


def _carry_reminders_forward(conn, existing: dict, fields: dict) -> None:
    """Срок исправили в прошлой записи, а после неё машина приезжала без масла
    (например, за фильтром): новые записи держат КОПИЮ срока, и напоминание
    уходило бы по старой. Обновляем копии, пока они совпадают с прежним сроком."""
    for key, marks, group in (("fluid_0", ("next_change_date", "next_mileage"), OIL_REMINDER_FIELDS),
                              ("fluid_1", ("atf_next_date", "atf_next_mileage"), ATF_FIELDS)):
        changes = {k: fields[k] for k in group if k in fields and fields[k] != existing.get(k)}
        if not changes:
            continue
        old = [existing.get(k) for k in marks]
        for r in conn.execute("SELECT * FROM oil_changes WHERE car_id=? AND id>? ORDER BY id",
                              (existing["car_id"], existing["id"])).fetchall():
            if key in _record_keys(dict(r)) or [r[k] for k in marks] != old:
                break
            conn.execute(f"UPDATE oil_changes SET {', '.join(f'{k}=?' for k in changes)} WHERE id=?",
                         (*changes.values(), r["id"]))


@_serialized
def update_oil_change(oc_id: int, shop_id: int, change_date=None, mileage=None, next_mileage=None,
                       cost=None, interval_value=None, interval_unit=None, notes=None, items=None,
                       cash_amount=None, card_amount=None, discount=None, discount_pct=None,
                       atf_next_mileage=None):
    """Редактирует уже сохранённую запись. atf_next_mileage — на каком пробеге
    менять масло АКПП (только если в записи есть масло АКПП). Если передан НЕПУСТОЙ items — полностью
    пересчитывает стоимость, детализацию (жидкости/фильтры) и итоговое
    описание по нему (так же, как при создании новой записи); cost, которое
    также могло быть передано отдельно, в этом случае игнорируется — сумма
    считается по позициям. Пустой список ([]) или None в items трактуются
    ОДИНАКОВО — «позиции не трогать» (чтобы безобидное редактирование, скажем,
    только next_mileage у старой «простой» записи без позиций не стирало ей
    случайно стоимость и марку масла). Возвращает True, если запись найдена и
    принадлежит точке — иначе False (ничего не меняет)."""
    existing = get_oil_change_for_shop(oc_id, shop_id)
    if not existing:
        return False
    items = sanitize_items(items)

    fields = {}
    if change_date is not None:
        fields["change_date"] = change_date
    if mileage is not None:
        fields["mileage"] = mileage
    if notes is not None:
        fields["notes"] = notes

    stock_returns, new_moves = [], []
    if items:
        # Склад: сначала возвращаем то, что было списано старыми позициями
        # (если товар всё ещё существует и принадлежит этой точке), потом
        # списываем заново по новым позициям — так редактирование количества
        # или замена бренда правильно отражается на остатках, а не задваивает
        # списание. Само движение склада — ниже, в ОДНОЙ транзакции с записью.
        old_items = json.loads(existing["items_json"]) if existing.get("items_json") else []
        for old_item in old_items:
            pid = old_item.get("product_id")
            if pid and get_product(pid, shop_id, active_only=False):
                stock_returns.append((pid, old_item.get("qty") or 0, old_item.get("store_qty")))
        # цена закупки уже проданного товара не должна меняться задним числом:
        # если позиция была в записи раньше — оставляем её прежний cost_price,
        # текущую цену склада берём только для новых позиций
        old_cost = {o.get("product_id"): o.get("cost_price") for o in old_items
                    if o.get("product_id") and "cost_price" in o}
        old_pids = {o.get("product_id") for o in old_items if o.get("product_id")}
        for item in items:
            pid = item.get("product_id")
            if pid:
                # товар, который уже был в этой записи, мог быть с тех пор
                # убран со склада — позиция всё равно остаётся связанной с ним
                product = get_product(pid, shop_id, active_only=pid not in old_pids)
                if product:
                    item["cost_price"] = old_cost[pid] if pid in old_cost else product.get("purchase_price")
                    old_dir = next((o.get("dir") for o in old_items if o.get("product_id") == pid), None)
                    if pid in old_pids:
                        if old_dir in ITEM_DIRS:
                            item["dir"] = old_dir
                        else:
                            item.pop("dir", None)
                    else:
                        _stamp_item_dir(item, product)
                    # обычная цена — та, что была при продаже (или текущая на складе)
                    old_list = next((o.get("list_price") for o in old_items
                                     if o.get("product_id") == pid and o.get("list_price") is not None), None)
                    if product.get("unit"):
                        item["unit"] = str(product["unit"])[:20]
                    if item.get("bonus"):
                        item.pop("list_price", None)
                    elif old_list is not None or product.get("sell_price"):
                        item["list_price"] = old_list if old_list is not None else product["sell_price"]
                    new_moves.append(item)
                else:
                    item["product_id"] = None
        _check_bonus_items(items)

        fields["items_json"] = json.dumps(items, ensure_ascii=False)
        subtotal = round(sum(i.get("total", 0) for i in items))
        # скидка: новая (если прислали) или прежняя этой записи
        if discount is None:
            discount, discount_pct = existing.get("discount_amount") or 0, existing.get("discount_pct")
        d, dp = normalize_discount(subtotal, discount, discount_pct)
        fields["cost"] = subtotal - d
        fields["discount_amount"], fields["discount_pct"] = d, dp
        names = [i["name"] for i in items]
        if existing.get("plate_number") != WALKIN_PLATE:
            # у продажи без машины service_type — её вид (sale/day_svc): не трогаем
            fields["service_type"] = ", ".join(names) if names else "Обслуживание"
        motor_oil = next((i for i in items if i.get("key") == "fluid_0"), None)
        fields["oil_brand"] = motor_oil["brand"] if motor_oil and motor_oil.get("brand") else None
        fields["filter_changed"] = int(any((i.get("key") or "").startswith("filter_") for i in items))
    elif cost is not None:
        fields["cost"] = cost
    elif discount is not None and existing.get("items_json"):
        # поменяли только скидку — сумма позиций та же
        subtotal = (existing.get("cost") or 0) + (existing.get("discount_amount") or 0)
        d, dp = normalize_discount(subtotal, discount, discount_pct)
        fields["cost"] = subtotal - d
        fields["discount_amount"], fields["discount_pct"] = d, dp

    if cash_amount is not None:
        fields["cash_amount"] = cash_amount
    if card_amount is not None:
        fields["card_amount"] = card_amount

    if existing.get("plate_number") != WALKIN_PLATE:
        keys = {i.get("key") for i in items} if items else _record_keys(existing)
        with get_conn() as _c:
            _edit_reminders(_c, existing, keys, fields, interval_value, interval_unit, next_mileage, atf_next_mileage)

    if not fields:
        return True

    if "cost" in fields or "cash_amount" in fields or "card_amount" in fields:
        # нал + карта не могут быть больше суммы; без долга — ровно сумма.
        # Списанный долг — тоже долг: раньше после любой правки такой записи
        # списанная сумма превращалась в «наличные», которых никто не платил
        with get_conn() as _c:
            has_plan = _c.execute("""SELECT 1 FROM installment_plans WHERE oil_change_id=? AND shop_id=?
                                     AND status IN ('active','completed','written_off')""",
                                  (oc_id, shop_id)).fetchone() is not None
        new_cash, new_card, _d = reconcile_payment(
            fields.get("cost", existing.get("cost")),
            fields.get("cash_amount", existing.get("cash_amount")),
            fields.get("card_amount", existing.get("card_amount")), with_debt=has_plan)
        fields["cash_amount"], fields["card_amount"] = new_cash, new_card

    def _debt_of(cost_v, cash_v, card_v):
        return max(0, (cost_v or 0) - (cash_v or 0) - (card_v or 0))
    old_debt = _debt_of(existing.get("cost"), existing.get("cash_amount"), existing.get("card_amount"))
    new_debt = _debt_of(fields.get("cost", existing.get("cost")),
                        fields.get("cash_amount", existing.get("cash_amount")),
                        fields.get("card_amount", existing.get("card_amount")))

    with get_conn() as conn:
        for pid, qty, store_part in stock_returns:
            _sale_return(conn, pid, qty, store_part)
        if items:
            for item in new_moves:
                item["store_qty"] = _sale_take(conn, item["product_id"], item.get("qty") or 0)
            fields["items_json"] = json.dumps(items, ensure_ascii=False)
        set_clause = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE oil_changes SET {set_clause} WHERE id=?", (*fields.values(), oc_id))
        if existing.get("plate_number") != WALKIN_PLATE:
            _carry_reminders_forward(conn, existing, fields)
        if new_debt != old_debt:
            _sync_debt_after_edit(conn, oc_id, shop_id, old_debt, new_debt)
        conn.commit()
    return True


def _sync_debt_after_edit(conn, oc_id: int, shop_id: int, old_debt: int, new_debt: int):
    """Сумму замены (или оплату при ней) исправили — долг по этой замене
    меняется на ту же разницу. Например, цену исправили с 500 000 на 450 000
    при оплате 200 000 — долг станет 250 000 вместо 300 000. Списанный долг —
    так же: вместе с ним меняется и сумма списания в расходах (раньше она
    оставалась прежней, и касса, долг и расход расходились)."""
    plan = conn.execute("""SELECT * FROM installment_plans WHERE oil_change_id=? AND shop_id=?
                            AND status IN ('active', 'completed', 'written_off') ORDER BY id DESC LIMIT 1""",
                        (oc_id, shop_id)).fetchone()
    if not plan:
        return
    # обычно меняем на разницу; если в записи долга «не было» (старая ошибка с
    # наличными, см. _repair_writeoff_cash) — берём то, что стало
    new_total = plan["total_amount"] + (new_debt - old_debt) if old_debt else max(new_debt, plan["total_amount"])
    paid = plan["paid_amount"]
    if plan["status"] == "written_off":
        written = max(new_total - paid, 0)
        if written:
            conn.execute("UPDATE installment_plans SET total_amount=?, written_off_amount=? WHERE id=?",
                         (paid + written, written, plan["id"]))
            conn.execute("UPDATE expense_entries SET amount=? WHERE id=? AND shop_id=?",
                         (written, plan["writeoff_expense_id"], shop_id))
            return
        # списывать больше нечего (клиент, оказалось, заплатил всё) — списания нет
        conn.execute("DELETE FROM expense_entries WHERE id=? AND shop_id=?", (plan["writeoff_expense_id"], shop_id))
        conn.execute("UPDATE installment_plans SET written_off_amount=NULL, writeoff_reason=NULL, "
                     "writeoff_expense_id=NULL WHERE id=?", (plan["id"],))
    if new_total <= 0 and paid == 0:
        conn.execute("DELETE FROM installment_payments WHERE plan_id=?", (plan["id"],))
        conn.execute("DELETE FROM installment_plans WHERE id=?", (plan["id"],))
        return
    new_total = max(new_total, paid)
    done = paid >= new_total
    conn.execute("""UPDATE installment_plans SET total_amount=?, status=?,
                    closed_at=CASE WHEN ? THEN COALESCE(closed_at, ?) ELSE NULL END WHERE id=?""",
                 (new_total, "completed" if done else "active", 1 if done else 0, _now_str(), plan["id"]))


@_serialized
def delete_oil_change(oc_id: int, shop_id: int):
    """Удаляет запись (только если она принадлежит указанной точке). Товары,
    списанные со склада этой записью, возвращаются обратно на остаток. Если
    удалённая запись была 'active' (текущей) — делает активной следующую по
    свежести оставшуюся запись той же машины, чтобы напоминания продолжали
    работать корректно. Возвращает True, если запись была найдена и удалена."""
    existing = get_oil_change_for_shop(oc_id, shop_id)
    if not existing:
        return False

    returns = []
    if existing.get("items_json"):
        for item in json.loads(existing["items_json"]):
            pid = item.get("product_id")
            if pid and get_product(pid, shop_id, active_only=False):
                returns.append((pid, item.get("qty") or 0, item.get("store_qty")))

    with get_conn() as conn:
        # рассрочка по этой замене: пока по ней не было денег — удаляется вместе
        # с заменой (иначе клиенту шли бы напоминания о несуществующем долге);
        # если платежи уже были или долг списан — сначала разобраться с долгом
        plans = conn.execute("""SELECT ip.id, ip.status,
                                   (SELECT COUNT(*) FROM installment_payments p
                                    WHERE p.plan_id = ip.id AND p.status='active') as paid_cnt
                                 FROM installment_plans ip WHERE ip.oil_change_id=? AND ip.shop_id=?""",
                              (oc_id, shop_id)).fetchall()
        if any(p["paid_cnt"] or p["status"] == "written_off" for p in plans):
            return "has_debt"
        cur = conn.execute("DELETE FROM oil_changes WHERE id=?", (oc_id,))
        if cur.rowcount == 0:
            return False  # уже удалена (например, нажали «удалить» с двух телефонов)
        for p in plans:
            conn.execute("DELETE FROM installment_payments WHERE plan_id=?", (p["id"],))
            conn.execute("DELETE FROM installment_plans WHERE id=?", (p["id"],))
        for pid, qty, store_part in returns:
            _sale_return(conn, pid, qty, store_part)
        # удалили последнюю запись машины (в том числе «записался») —
        # напоминать снова начинаем по предыдущей
        next_row = conn.execute("SELECT id, status FROM oil_changes WHERE car_id=? ORDER BY id DESC LIMIT 1",
                                (existing["car_id"],)).fetchone()
        if next_row and next_row["id"] < oc_id and next_row["status"] == "done":
            conn.execute("UPDATE oil_changes SET status='active' WHERE id=?", (next_row["id"],))
        conn.commit()
    return True


@_serialized
def create_installment_plan(shop_id: int, car_id: int, total_amount: int, installment_amount: int,
                             interval_days: int, oil_change_id: int = None,
                             debtor_name: str = None, debtor_phone: str = None):
    """Оформляет остаток суммы в рассрочку — первый платёж ожидается через
    interval_days от сегодня. Возвращает созданный план."""
    next_due = (datetime.now() + timedelta(days=interval_days)).strftime("%Y-%m-%d")
    with get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO installment_plans
                (shop_id, car_id, oil_change_id, total_amount, paid_amount, installment_amount,
                 interval_days, next_due_date, status, debtor_name, debtor_phone)
            VALUES (?, ?, ?, ?, 0, ?, ?, ?, 'active', ?, ?)
        """, (shop_id, car_id, oil_change_id, total_amount, installment_amount, interval_days, next_due,
              (debtor_name or "").strip()[:80] or None, (debtor_phone or "").strip()[:30] or None))
        conn.commit()
        return get_installment_plan(cur.lastrowid, shop_id)


def get_installment_plan(plan_id: int, shop_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM installment_plans WHERE id=? AND shop_id=?", (plan_id, shop_id)).fetchone()
        return dict(row) if row else None


def get_active_debts(shop_id: int):
    """Все непогашенные долги этой точки — с именем клиента, машиной и
    остатком, для вкладки 'Долги'. Просроченные (next_due_date в прошлом)
    помечаются отдельным полем is_overdue."""
    today = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT ip.*, c.plate_number, c.car_brand, c.car_model,
                   COALESCE(NULLIF(ip.debtor_name, ''), cl.full_name) as owner_name, COALESCE(NULLIF(ip.debtor_phone, ''), cl.phone) as owner_phone, cl.telegram_id,
                   oc.change_date as sale_date,
                   (SELECT COUNT(*) FROM installment_payments p WHERE p.plan_id = ip.id AND p.status='active') as payments_count,
                   (SELECT COUNT(*) FROM installment_payments p WHERE p.plan_id = ip.id) as payments_all
            FROM installment_plans ip
            JOIN cars c ON c.id = ip.car_id
            JOIN clients cl ON cl.id = c.client_id
            LEFT JOIN oil_changes oc ON oc.id = ip.oil_change_id
            WHERE ip.shop_id=? AND ip.status='active'
            ORDER BY ip.next_due_date ASC
        """, (shop_id,)).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["remaining"] = d["total_amount"] - d["paid_amount"]
            d["is_overdue"] = d["next_due_date"] < today
            d["walkin"] = d.get("plate_number") == WALKIN_PLATE
            result.append(d)
        return result


def get_debt_summary(shop_id: int) -> dict:
    """Краткая сводка по долгам для dashboard — сколько всего должны и
    сколько просрочено, без деталей по каждому клиенту отдельно."""
    debts = get_active_debts(shop_id)
    return {
        "total_remaining": sum(d["remaining"] for d in debts),
        "count": len(debts),
        "overdue_count": sum(1 for d in debts if d["is_overdue"]),
    }


def get_daily_revenue_range(shop_id: int, date_from: str, date_to: str):
    """Выручка по дням за произвольный период (включительно с обеих сторон)
    — для графика динамики, что на dashboard (30 дней), что при выборе
    своих дат. Дни без единой продажи всё равно включены в список с
    total=0, чтобы график не 'перепрыгивал' через пропуски."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.change_date as date, COALESCE(SUM(oc.cost), 0) as total,
                   SUM(CASE WHEN c.plate_number <> '#SALE' THEN 1 ELSE 0 END) as cnt,
                   SUM(CASE WHEN c.plate_number = '#SALE' AND oc.service_type = 'sale' THEN 1 ELSE 0 END) as sales
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.change_date <= ?
            GROUP BY oc.change_date
        """, (shop_id, date_from, date_to)).fetchall()
    by_date = {r["date"]: r["total"] for r in rows}
    count_by_date = {r["date"]: r["cnt"] for r in rows}
    sales_by_date = {r["date"]: r["sales"] for r in rows}
    start = datetime.strptime(date_from, "%Y-%m-%d")
    end = datetime.strptime(date_to, "%Y-%m-%d")
    result = []
    d = start
    while d <= end:
        d_str = d.strftime("%Y-%m-%d")
        result.append({"date": d_str, "total": by_date.get(d_str, 0), "count": count_by_date.get(d_str, 0),
                       "sales": sales_by_date.get(d_str, 0)})
        d += timedelta(days=1)
    return result


def get_daily_revenue(shop_id: int, days: int = 30):
    """Выручка по дням за последние `days` дней — обёртка над
    get_daily_revenue_range с датами, посчитанными от сегодня."""
    date_from = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    date_to = datetime.now().strftime("%Y-%m-%d")
    return get_daily_revenue_range(shop_id, date_from, date_to)


def get_top_products_by_qty_range(shop_id: int, date_from: str, date_to: str, limit: int = 5):
    """Топ проданных товаров за произвольный период, по количеству (литры
    или штуки в зависимости от товара) — что берут чаще всего. Считается по
    items_json каждой записи, так как это единственное место, где хранится
    детализация по позициям."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.change_date <= ? AND oc.items_json IS NOT NULL
        """, (shop_id, date_from, date_to)).fetchall()
    totals = {}
    for r in rows:
        try:
            items = json.loads(r["items_json"])
        except (TypeError, ValueError):
            continue
        for item in items:
            if not isinstance(item, dict) or item.get("bonus") or item.get("own") or item.get("key") == USED_OIL_KEY:
                continue  # бонус и своё масло клиента — не продажа, отработка — не товар
            name = item.get("name")
            if not name:
                continue
            qty = item.get("qty") or 0
            totals[name] = totals.get(name, 0) + qty
    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    return [{"name": name, "qty": round(qty, 2)} for name, qty in ranked]


def get_frequent_items(shop_id: int, days: int = 90, limit: int = 6) -> dict:
    """«Часто берут» для формы замены: по каждой категории позиции (key из
    items_json — fluid_0, filter_0, other, other_stock…) самые частые товары
    этой точки за последние `days` дней. Для каждого — сколько раз брали,
    обычное количество (литры) и последняя цена продажи. Цен закупки нет."""
    date_from = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.items_json IS NOT NULL
            ORDER BY oc.change_date, oc.id
        """, (shop_id, date_from)).fetchall()
    agg = {}
    for r in rows:
        try:
            items = json.loads(r["items_json"]) or []
        except (TypeError, ValueError):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            key = str(it.get("key") or "")
            if not key or it.get("own"):
                continue
            pid = it.get("product_id")
            label = (it.get("brand") or it.get("name") or "").strip()
            if key == "other":
                label = (it.get("name") or "").strip()
            if not pid and not label:
                continue
            ident = f"p{pid}" if pid else "t" + " ".join(label.upper().split())
            d = agg.setdefault(key, {}).setdefault(ident, {"product_id": pid, "label": label, "count": 0, "qtys": {}, "price": 0})
            d["count"] += 1
            q = it.get("qty")
            if q:
                d["qtys"][q] = d["qtys"].get(q, 0) + 1
            if it.get("unit_price"):
                d["price"] = it.get("unit_price")  # строки по дате — останется последняя цена
            if label:
                d["label"] = label
    out = {}
    for key, m in agg.items():
        lst = sorted(m.values(), key=lambda x: x["count"], reverse=True)[:limit]
        out[key] = [{"product_id": x["product_id"], "label": x["label"], "count": x["count"],
                     "qty": max(x["qtys"].items(), key=lambda kv: kv[1])[0] if x["qtys"] else None,
                     "price": x["price"] or None} for x in lst]
    return out


def get_top_products_by_qty(shop_id: int, days: int = 30, limit: int = 5):
    """Топ проданных товаров за последние `days` дней — обёртка над
    get_top_products_by_qty_range с датами, посчитанными от сегодня."""
    date_from = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    date_to = datetime.now().strftime("%Y-%m-%d")
    return get_top_products_by_qty_range(shop_id, date_from, date_to, limit=limit)


def get_top_brands_for_category_range(shop_id: int, category_name: str, date_from: str, date_to: str, limit: int = 10):
    """Топ-10 брендов ВНУТРИ одной категории за произвольный период —
    основа, используется и для dashboard (30 дней), и для выбора своих дат."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.change_date <= ? AND oc.items_json IS NOT NULL
        """, (shop_id, date_from, date_to)).fetchall()
    totals = {}
    for r in rows:
        try:
            items = json.loads(r["items_json"])
        except (TypeError, ValueError):
            continue
        for item in items:
            if item.get("name") != category_name or item.get("own"):
                continue
            brand = item.get("brand") or "без марки"
            qty = item.get("qty") or 0
            totals[brand] = totals.get(brand, 0) + qty
    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    return [{"name": brand, "qty": round(qty, 2)} for brand, qty in ranked]


BRAND_CATEGORY_ORDER = ["fluid_0", "fluid_1", "fluid_2", "fluid_3", "fluid_4",
                        "filter_0", "filter_1", "filter_2", "filter_3", "other"]
_FLUID_KEYS = {"fluid_0", "fluid_1", "fluid_2", "fluid_3", "fluid_4"}


def _item_category_key(item: dict, name_to_key: dict):
    """Ключ категории позиции. У новых записей он лежит в item['key'];
    у старых его нет — тогда узнаём категорию по названию (на русском или
    узбекском, в зависимости от языка, на котором сохраняли)."""
    key = item.get("key")
    if key in ("other", "other_stock"):
        return "other"
    if key in BRAND_CATEGORY_ORDER:
        return key
    name = (item.get("name") or "").strip()
    if name in name_to_key:
        return name_to_key[name]
    return "other"


def get_brand_breakdown(shop_id, date_from: str, date_to: str, limit: int = 10) -> dict:
    """Какие бренды продаются: по каждой категории (моторное масло, АКПП,
    антифриз, фильтры...) — топ-N брендов по объёму (литры/штуки) + всё
    остальное одной строкой «Остальные». Для «Прочего» бренда нет, поэтому
    там группируем по названию товара и ранжируем по выручке.
    Написание бренда нормализуем: «Mitanol», «MITANOL » и «mitanol» — один бренд."""
    import i18n
    # можно передать одну точку или список (для сводки по сети филиалов)
    shop_ids = list(shop_id) if isinstance(shop_id, (list, tuple)) else [shop_id]
    name_to_key = {}
    for lang_texts in i18n.TEXTS.values():
        for k in BRAND_CATEGORY_ORDER:
            if k in lang_texts:
                name_to_key[lang_texts[k]] = k
    other_prefixes = tuple(f"{t.get('other_prefix', '')}:" for t in i18n.TEXTS.values())

    with get_conn() as conn:
        rows = conn.execute(f"""
            SELECT oc.id, oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id IN ({",".join("?" * len(shop_ids))})
              AND oc.change_date >= ? AND oc.change_date <= ? AND oc.items_json IS NOT NULL
        """, (*shop_ids, date_from, date_to)).fetchall()

    # cats[key][norm] = {"qty", "sum", "visits": set, "spellings": {написание: сколько раз}}
    cats = {}
    for r in rows:
        try:
            items = json.loads(r["items_json"])
        except (TypeError, ValueError):
            continue
        for item in items or []:
            if not isinstance(item, dict) or item.get("key") == USED_OIL_KEY or item.get("bonus") or item.get("own"):
                continue  # бонус и «клиент привёз своё» — не продажа
            cat = _item_category_key(item, name_to_key)
            if cat == "other":
                label = (item.get("name") or "").strip()
                for pref in other_prefixes:
                    if label.startswith(pref):
                        label = label[len(pref):].strip()
                        break
            else:
                label = (item.get("brand") or "").strip()
            label = " ".join(label.split())
            norm = label.upper()
            b = cats.setdefault(cat, {}).setdefault(norm, {"qty": 0, "sum": 0, "visits": set(), "spellings": {}})
            b["qty"] += item.get("qty") or 0
            b["sum"] += item.get("total") or 0
            b["visits"].add(r["id"])
            if label:
                b["spellings"][label] = b["spellings"].get(label, 0) + 1

    result = []
    for cat in BRAND_CATEGORY_ORDER:
        brands = cats.get(cat)
        if not brands:
            continue
        metric = "sum" if cat == "other" else "qty"
        ranked = sorted(brands.items(), key=lambda kv: kv[1][metric], reverse=True)
        total_qty = sum(b["qty"] for b in brands.values())
        total_sum = sum(b["sum"] for b in brands.values())
        total_metric = total_sum if metric == "sum" else total_qty

        def share(v):
            return round(v / total_metric * 100, 1) if total_metric else 0

        top = []
        for norm, b in ranked[:limit]:
            display = max(b["spellings"].items(), key=lambda kv: kv[1])[0] if b["spellings"] else ""
            top.append({
                "name": display, "no_brand": not norm,
                "qty": round(b["qty"], 2), "sum": round(b["sum"]), "visits": len(b["visits"]),
                "share": share(b[metric]),
            })
        rest = ranked[limit:]
        others = None
        if rest:
            o_qty = sum(b["qty"] for _, b in rest)
            o_sum = sum(b["sum"] for _, b in rest)
            others = {"count": len(rest), "qty": round(o_qty, 2), "sum": round(o_sum),
                      "share": share(o_sum if metric == "sum" else o_qty)}
        result.append({
            "key": cat,
            "unit": "l" if cat in _FLUID_KEYS else ("pc" if cat.startswith("filter_") else ""),
            "metric": metric,
            "total_qty": round(total_qty, 2), "total_sum": round(total_sum),
            "brand_count": len(brands),
            "top": top, "others": others,
        })
    return {"categories": result}


def get_top_brands_for_category(shop_id: int, category_name: str, days: int = 30, limit: int = 10):
    """Топ-10 брендов ВНУТРИ одной категории (например, внутри 'Моторное
    масло' — какие марки берут чаще: MITANOL 5W-30, MATTEX и т.д.). Раскрытие
    по клику на категорию в dashboard, а не отдельный плоский список."""
    date_from = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    date_to = datetime.now().strftime("%Y-%m-%d")
    return get_top_brands_for_category_range(shop_id, category_name, date_from, date_to, limit=limit)


def get_low_stock_products(shop_id: int):
    """Товары, которые заканчиваются, — по той же логике, что вкладка «Склад»
    (по скорости продаж). Раньше здесь был свой порог «меньше 50», и почти все
    фильтры числились заканчивающимися, хотя склад показывал «в порядке».
    Сверху — то, чего при нынешних продажах не хватит раньше всего."""
    low = [p for p in get_warehouse_overview(shop_id)["products"] if p["status"] in ("out", "low")]
    return sorted(({k: p.get(k) for k in ("id", "name", "category", "unit", "stock_qty", "days_left")} for p in low),
                  key=_low_stock_order)


def _low_stock_order(p):
    # days_left пуст — товара нет и за месяц его не продавали: такие в конце
    return p["days_left"] is None, p["days_left"] or 0, p["stock_qty"] or 0, p["name"] or ""


DEBT_WRITEOFF_CATEGORY = "Списанные долги"
# категории списания товара (как их пишет «Склад → Списать» на двух языках)
STOCK_WRITEOFF_CATEGORIES = ("Списание товара", "Mahsulotni hisobdan chiqarish")
DEBT_WRITEOFF_REASONS = ("not_paying", "discount", "input_error", "other")


def _migrate_debts(conn):
    """Долги клиентов: отмена ошибочного платежа, списание безнадёжного долга,
    дата закрытия (для вкладки «Закрытые»)."""
    pay_cols = {r[1] for r in conn.execute("PRAGMA table_info(installment_payments)").fetchall()}
    if "status" not in pay_cols:
        conn.execute("ALTER TABLE installment_payments ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
    if "cancelled_at" not in pay_cols:
        conn.execute("ALTER TABLE installment_payments ADD COLUMN cancelled_at TEXT")
    if "method" not in pay_cols:
        # чем погасили долг: cash | card. Раньше всё считалось наличными, и перевод
        # на карту давал «недостачу» в кассе дня и у сотрудника
        conn.execute("ALTER TABLE installment_payments ADD COLUMN method TEXT NOT NULL DEFAULT 'cash'")
    plan_cols = {r[1] for r in conn.execute("PRAGMA table_info(installment_plans)").fetchall()}
    for col, ddl in (("closed_at", "TEXT"), ("written_off_amount", "INTEGER"),
                     ("writeoff_reason", "TEXT"), ("writeoff_expense_id", "INTEGER"),
                     # «Продажа без машины» в долг: кто должен (у служебной машины своего клиента нет)
                     ("debtor_name", "TEXT"), ("debtor_phone", "TEXT")):
        if col not in plan_cols:
            conn.execute(f"ALTER TABLE installment_plans ADD COLUMN {col} {ddl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_installment_payments_date ON installment_payments(paid_date)")
    conn.commit()


def _migrate_noncash_expenses(conn):
    """Списания (безнадёжный долг, пролитый или просроченный товар) уменьшают
    прибыль, но деньги из кассы при этом не уходят. non_cash=1 — такая запись:
    в «Ушло денег», «Закрытии дня» и сводке за день она не участвует."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(expense_entries)").fetchall()}
    if "non_cash" in cols:
        return
    conn.execute("ALTER TABLE expense_entries ADD COLUMN non_cash INTEGER NOT NULL DEFAULT 0")
    conn.execute("""UPDATE expense_entries SET non_cash=1
                    WHERE id IN (SELECT writeoff_expense_id FROM installment_plans WHERE writeoff_expense_id IS NOT NULL)
                       OR (recurring_expense_id IS NULL AND category IN (?, ?))""", STOCK_WRITEOFF_CATEGORIES)
    conn.commit()


def _repair_writeoff_cash(conn) -> int:
    """Чинит записи, испорченные старой ошибкой: после любой правки замены со
    СПИСАННЫМ долгом вся списанная сумма превращалась в «наличные», которых
    никто не платил, — в кассе и у сотрудника появлялись лишние деньги.
    Признак точный: долг списан, а в самой записи неоплаченной части нет.
    Повторный запуск ничего не меняет."""
    cur = conn.execute("""
        UPDATE oil_changes SET cash_amount = cash_amount - (
            SELECT ip.total_amount FROM installment_plans ip
            WHERE ip.oil_change_id = oil_changes.id AND ip.status = 'written_off' ORDER BY ip.id DESC LIMIT 1)
        WHERE id IN (
            SELECT oc.id FROM oil_changes oc JOIN installment_plans ip ON ip.oil_change_id = oc.id
            WHERE ip.status = 'written_off' AND ip.total_amount > 0
              AND COALESCE(oc.cost, 0) = COALESCE(oc.cash_amount, 0) + COALESCE(oc.card_amount, 0)
              AND COALESCE(oc.cash_amount, 0) >= ip.total_amount
            GROUP BY oc.id HAVING COUNT(*) = 1)
    """)
    conn.commit()
    return cur.rowcount


def _debt_flow(conn, shop_id: int, date_from: str, date_to: str) -> dict:
    """Движение денег по долгам клиентов за период:
    • repaid — сколько клиенты погасили старых долгов (по дате платежа);
    • debt_out — сколько выручки за период ушло в долг (рассрочка, оформленная
      при замене в эти дни).
    Пришло денег = нал + карта за замены + repaid."""
    repaid = conn.execute("""
        SELECT COALESCE(SUM(p.amount), 0) FROM installment_payments p
        JOIN installment_plans ip ON ip.id = p.plan_id
        WHERE ip.shop_id=? AND p.status='active' AND p.paid_date >= ? AND p.paid_date <= ?
    """, (shop_id, date_from, date_to)).fetchone()[0]
    debt_out = conn.execute("""
        SELECT COALESCE(SUM(ip.total_amount), 0) FROM installment_plans ip
        LEFT JOIN oil_changes oc ON oc.id = ip.oil_change_id
        WHERE ip.shop_id=?
          AND COALESCE(oc.change_date, date(ip.created_at, 'localtime')) >= ?
          AND COALESCE(oc.change_date, date(ip.created_at, 'localtime')) <= ?
    """, (shop_id, date_from, date_to)).fetchone()[0]
    return {"repaid": repaid or 0, "debt_out": debt_out or 0}


@_serialized
def log_installment_payment(plan_id: int, shop_id: int, amount: int, paid_date: str = None, employee_id=None,
                            method: str = "cash"):
    """Отмечает поступивший платёж по долгу — увеличивает paid_amount,
    сдвигает следующую дату на interval_days вперёд, и закрывает план,
    если долг полностью погашен. Возвращает обновлённый план, None — если
    план не найден (или принадлежит другой точке), или {"error": ...} —
    если долг уже закрыт или платёж больше остатка."""
    plan = get_installment_plan(plan_id, shop_id)
    if not plan:
        return None
    if plan["status"] != "active":
        return {"error": "closed"}
    remaining = plan["total_amount"] - plan["paid_amount"]
    if amount > remaining:
        return {"error": "overpay", "remaining": remaining}
    paid_date = paid_date or datetime.now().strftime("%Y-%m-%d")
    new_paid = plan["paid_amount"] + amount
    new_status = "completed" if new_paid >= plan["total_amount"] else "active"
    next_due = (datetime.strptime(plan["next_due_date"], "%Y-%m-%d") + timedelta(days=plan["interval_days"])).strftime("%Y-%m-%d")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO installment_payments (plan_id, amount, paid_date, employee_id, method) VALUES (?, ?, ?, ?, ?)",
            (plan_id, amount, paid_date, employee_id, "card" if method == "card" else "cash")
        )
        conn.execute(
            "UPDATE installment_plans SET paid_amount=paid_amount+?, next_due_date=?, status=?, closed_at=? "
            "WHERE id=? AND shop_id=?",
            (amount, next_due, new_status, _now_str() if new_status == "completed" else None, plan_id, shop_id)
        )
        conn.commit()
    return get_installment_plan(plan_id, shop_id)


@_serialized
def cancel_installment_payment(plan_id: int, shop_id: int, payment_id: int):
    """Отменяет ошибочно внесённый платёж: остаток долга снова растёт, дата
    следующего платежа возвращается на шаг назад, закрытый долг снова
    становится активным. Сама запись платежа остаётся в истории как
    «отменён». У списанного долга платежи не отменяются."""
    plan = get_installment_plan(plan_id, shop_id)
    if not plan:
        return None
    if plan["status"] == "written_off":
        return {"error": "written_off"}
    with get_conn() as conn:
        pay = conn.execute("SELECT * FROM installment_payments WHERE id=? AND plan_id=? AND status='active'",
                           (payment_id, plan_id)).fetchone()
        if not pay:
            return {"error": "not_found"}
        prev_due = (datetime.strptime(plan["next_due_date"], "%Y-%m-%d")
                    - timedelta(days=plan["interval_days"])).strftime("%Y-%m-%d")
        conn.execute("UPDATE installment_payments SET status='cancelled', cancelled_at=? WHERE id=?",
                     (_now_str(), payment_id))
        conn.execute("""UPDATE installment_plans SET paid_amount=MAX(0, paid_amount-?), next_due_date=?,
                        status='active', closed_at=NULL WHERE id=? AND shop_id=?""",
                     (pay["amount"], prev_due, plan_id, shop_id))
        conn.commit()
    return get_installment_plan(plan_id, shop_id)


@_serialized
def write_off_installment(plan_id: int, shop_id: int, reason: str = None):
    """Списывает остаток безнадёжного долга: долг закрывается, напоминания
    прекращаются, а сумма записывается в расходы (категория «Списанные
    долги») сегодняшним днём — так чистая прибыль честно уменьшается."""
    plan = get_installment_plan(plan_id, shop_id)
    if not plan:
        return None
    if plan["status"] != "active":
        return {"error": "closed"}
    remaining = plan["total_amount"] - plan["paid_amount"]
    if remaining <= 0:
        return {"error": "closed"}
    reason = reason if reason in DEBT_WRITEOFF_REASONS else "other"
    with get_conn() as conn:
        car = conn.execute("""SELECT c.plate_number, cl.full_name FROM cars c JOIN clients cl ON cl.id = c.client_id
                              WHERE c.id=?""", (plan["car_id"],)).fetchone()
        walkin = bool(car) and car["plate_number"] == WALKIN_PLATE
        who = plan.get("debtor_name") or (None if walkin or not car else car["full_name"])
        name = " · ".join(x for x in (who, None if walkin or not car else car["plate_number"]) if x)
        cur = conn.execute("""
            INSERT INTO expense_entries (shop_id, recurring_expense_id, category, name, amount, expense_date, non_cash)
            VALUES (?, NULL, ?, ?, ?, ?, 1)
        """, (shop_id, DEBT_WRITEOFF_CATEGORY, name or "—", remaining, datetime.now().strftime("%Y-%m-%d")))
        conn.execute("""UPDATE installment_plans SET status='written_off', written_off_amount=?, writeoff_reason=?,
                        writeoff_expense_id=?, closed_at=? WHERE id=? AND shop_id=? AND status='active'""",
                     (remaining, reason, cur.lastrowid, _now_str(), plan_id, shop_id))
        conn.commit()
    return get_installment_plan(plan_id, shop_id)


def get_installment_payments(plan_id: int, shop_id: int):
    """История платежей по конкретному плану — только если план
    принадлежит указанной точке. Отменённые тоже в списке (status)."""
    if not get_installment_plan(plan_id, shop_id):
        return []
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM installment_payments WHERE plan_id=? ORDER BY paid_date DESC, id DESC", (plan_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_closed_debts(shop_id: int, limit: int = 100):
    """Погашенные и списанные долги — для вкладки «Закрытые»."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT ip.*, c.plate_number, COALESCE(NULLIF(ip.debtor_name, ''), cl.full_name) as owner_name, COALESCE(NULLIF(ip.debtor_phone, ''), cl.phone) as owner_phone,
                   oc.change_date as sale_date
            FROM installment_plans ip
            JOIN cars c ON c.id = ip.car_id
            JOIN clients cl ON cl.id = c.client_id
            LEFT JOIN oil_changes oc ON oc.id = ip.oil_change_id
            WHERE ip.shop_id=? AND ip.status IN ('completed', 'written_off')
            ORDER BY COALESCE(ip.closed_at, ip.created_at) DESC, ip.id DESC
            LIMIT ?
        """, (shop_id, limit)).fetchall()
        return [dict(r, walkin=r["plate_number"] == WALKIN_PLATE) for r in rows]


def get_debts_overview(shop_id: int) -> dict:
    """Сводка для вкладки «Долги»: сколько должны всего, сколько из этого
    просрочено и сколько погашено в этом месяце."""
    debts = get_active_debts(shop_id)
    now = datetime.now()
    with get_conn() as conn:
        flow = _debt_flow(conn, shop_id, now.strftime("%Y-%m-01"), now.strftime("%Y-%m-%d"))
    return {
        "total_remaining": sum(d["remaining"] for d in debts),
        "overdue_remaining": sum(d["remaining"] for d in debts if d["is_overdue"]),
        "count": len(debts),
        "repaid_month": flow["repaid"],
    }


def get_due_installment_reminders():
    """Для фонового задания бота — все активные планы по ВСЕМ точкам, чей
    следующий платёж наступил или просрочен, и сегодня ещё не напоминали.
    Возвращает данные клиента/владельца точки, нужные для отправки
    напоминания в Telegram."""
    today = datetime.now().strftime("%Y-%m-%d")
    # первый раз — в день платежа; пока не заплатил — раз в DEBT_REPEAT_DAYS дня
    # (раньше — каждый день без конца: клиенты блокировали бота, и после этого
    # им переставали приходить вообще все напоминания, в том числе о масле)
    repeat_cutoff = (datetime.now() - timedelta(days=DEBT_REPEAT_DAYS)).strftime("%Y-%m-%d")
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT ip.*, c.plate_number, COALESCE(NULLIF(ip.debtor_name, ''), cl.full_name) as owner_name, COALESCE(NULLIF(ip.debtor_phone, ''), cl.phone) as owner_phone,
                   CASE WHEN c.plate_number = '#SALE' THEN NULL ELSE cl.telegram_id END AS telegram_id,
                   s.notify_telegram_id, s.shop_name, s.language
            FROM installment_plans ip
            JOIN cars c ON c.id = ip.car_id
            JOIN clients cl ON cl.id = c.client_id
            JOIN shops s ON s.id = ip.shop_id
            WHERE ip.status='active' AND s.is_active=1 AND ip.next_due_date <= ?
              AND (ip.last_reminder_date IS NULL
                   OR ip.last_reminder_date < ip.next_due_date
                   OR ip.last_reminder_date <= ?)
        """, (today, repeat_cutoff)).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["remaining"] = d["total_amount"] - d["paid_amount"]
            d["is_overdue"] = d["next_due_date"] < today
            result.append(d)
        return result


@_serialized
def mark_installment_reminded(plan_id: int):
    with get_conn() as conn:
        conn.execute(
            "UPDATE installment_plans SET last_reminder_date=? WHERE id=?",
            (datetime.now().strftime("%Y-%m-%d"), plan_id)
        )
        conn.commit()


EXPENSE_PRESET_CATEGORIES = ["Аренда", "Коммунальные услуги", "Зарплата", "Реклама", "Транспорт", "Прочее"]


def _compute_expense_due_date(day_of_month: int, from_date: datetime = None) -> str:
    """Ближайшая дата с этим числом месяца, начиная с from_date (или
    сегодня) — если число уже прошло в этом месяце, берём следующий."""
    base = from_date or datetime.now()
    day_of_month = max(1, min(28, day_of_month))
    candidate = base.replace(day=day_of_month, hour=0, minute=0, second=0, microsecond=0)
    if candidate.date() < base.date():
        if base.month == 12:
            candidate = candidate.replace(year=base.year + 1, month=1)
        else:
            candidate = candidate.replace(month=base.month + 1)
    return candidate.strftime("%Y-%m-%d")


@_serialized
def create_recurring_expense(shop_id: int, category: str, name: str, amount: int, day_of_month: int):
    """Повторяющийся расход (аренда, зарплата и т.п.) — раз в месяц, в
    указанное число, с напоминанием через бота. Возвращает созданную запись."""
    next_due = _compute_expense_due_date(day_of_month)
    with get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO recurring_expenses (shop_id, category, name, amount, day_of_month, next_due_date, status)
            VALUES (?, ?, ?, ?, ?, ?, 'active')
        """, (shop_id, category, name, amount, max(1, min(28, day_of_month)), next_due))
        conn.commit()
        return get_recurring_expense(cur.lastrowid, shop_id)


def get_recurring_expense(expense_id: int, shop_id: int):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM recurring_expenses WHERE id=? AND shop_id=?", (expense_id, shop_id)
        ).fetchone()
        return dict(row) if row else None


def get_recurring_expenses(shop_id: int):
    """Все активные повторяющиеся расходы точки — для управления (пауза,
    удаление) и чтобы видеть, что запланировано."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM recurring_expenses WHERE shop_id=? AND status='active' ORDER BY day_of_month",
            (shop_id,)
        ).fetchall()
        return [dict(r) for r in rows]


@_serialized
def delete_recurring_expense(expense_id: int, shop_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM recurring_expenses WHERE id=? AND shop_id=?", (expense_id, shop_id))
        conn.commit()
        return cur.rowcount > 0


@_serialized
def log_expense(shop_id: int, category: str, name: str, amount: int, expense_date: str = None,
                 recurring_expense_id: int = None):
    """Записывает фактически понесённый расход — разовый или как отметку
    оплаты повторяющегося (тогда recurring_expense_id сдвигает следующую
    дату на месяц вперёд от текущей, а не от сегодня — чтобы ранняя или
    поздняя оплата не сбивала график)."""
    expense_date = expense_date or datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO expense_entries (shop_id, recurring_expense_id, category, name, amount, expense_date)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (shop_id, recurring_expense_id, category, name, amount, expense_date))
        if recurring_expense_id:
            plan = get_recurring_expense(recurring_expense_id, shop_id)
            if plan:
                next_due = datetime.strptime(plan["next_due_date"], "%Y-%m-%d")
                if next_due.month == 12:
                    next_due = next_due.replace(year=next_due.year + 1, month=1, day=plan["day_of_month"])
                else:
                    next_due = next_due.replace(month=next_due.month + 1, day=plan["day_of_month"])
                conn.execute(
                    "UPDATE recurring_expenses SET next_due_date=? WHERE id=?",
                    (next_due.strftime("%Y-%m-%d"), recurring_expense_id)
                )
        conn.commit()


def get_expenses(shop_id: int, date_from: str, date_to: str):
    """Журнал фактических расходов за период (включительно с обеих сторон)."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT * FROM expense_entries WHERE shop_id=? AND expense_date >= ? AND expense_date <= ?
            ORDER BY expense_date DESC, id DESC
        """, (shop_id, date_from, date_to)).fetchall()
        return [dict(r) for r in rows]


def get_expense_entry(entry_id: int, shop_id: int):
    """Одна запись журнала расходов — только если она принадлежит этой точке."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM expense_entries WHERE id=? AND shop_id=?", (entry_id, shop_id)
        ).fetchone()
        return dict(row) if row else None


@_serialized
def update_expense_entry(entry_id: int, shop_id: int, category: str, name: str, amount: int, expense_date: str) -> bool:
    """Редактирует уже внесённую запись расхода — сумму, категорию, название,
    дату. Не трогает связь с повторяющимся расходом (recurring_expense_id),
    если она была — только сами данные записи."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE expense_entries SET category=?, name=?, amount=?, expense_date=? WHERE id=? AND shop_id=?",
            (category, name, amount, expense_date, entry_id, shop_id)
        )
        conn.commit()
        return cur.rowcount > 0


@_serialized
def delete_expense_entry(entry_id: int, shop_id: int) -> bool:
    """Удаляет запись из журнала — только если она принадлежит этой точке.
    Если запись была отметкой оплаты повторяющегося расхода, сам
    повторяющийся расход и его график остаются нетронутыми — удаляется
    только эта одна запись из журнала."""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM expense_entries WHERE id=? AND shop_id=?", (entry_id, shop_id))
        conn.commit()
        return cur.rowcount > 0


def get_expense_summary(shop_id: int, days: int = 30) -> dict:
    """Сумма расходов за последние `days` дней — итого и разбивка по
    категориям, для dashboard."""
    start_date = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    today = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT category, amount FROM expense_entries WHERE shop_id=? AND expense_date >= ? AND expense_date <= ?",
            (shop_id, start_date, today)
        ).fetchall()
    by_category = {}
    total = 0
    for r in rows:
        by_category[r["category"]] = by_category.get(r["category"], 0) + r["amount"]
        total += r["amount"]
    breakdown = sorted(
        [{"category": k, "amount": v} for k, v in by_category.items()],
        key=lambda x: x["amount"], reverse=True
    )
    return {"total": total, "breakdown": breakdown}


def get_due_recurring_expenses():
    """Для фонового задания бота — все активные повторяющиеся расходы по
    ВСЕМ точкам, чей срок наступил или просрочен, и сегодня ещё не
    напоминали. Напоминание уходит владельцу (клиент тут ни при чём —
    расходы точки его не касаются)."""
    today = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT re.*, s.notify_telegram_id, s.shop_name, s.language
            FROM recurring_expenses re JOIN shops s ON s.id = re.shop_id
            WHERE re.status='active' AND s.is_active=1 AND re.next_due_date <= ?
              AND (re.last_reminder_date IS NULL OR re.last_reminder_date != ?)
        """, (today, today)).fetchall()
        return [dict(r) for r in rows]


@_serialized
def mark_expense_reminded(expense_id: int):
    with get_conn() as conn:
        conn.execute(
            "UPDATE recurring_expenses SET last_reminder_date=? WHERE id=?",
            (datetime.now().strftime("%Y-%m-%d"), expense_id)
        )
        conn.commit()


def get_net_profit_30d(shop_id: int) -> dict:
    """Прибыль по марже на масле минус прочие расходы (аренда, зарплата и
    т.п.) за последние 30 дней — 'настоящая' прибыль точки целиком, не
    только по продаже масла."""
    start_date = (datetime.now() - timedelta(days=29)).strftime("%Y-%m-%d")
    today = datetime.now().strftime("%Y-%m-%d")
    br = get_profit_breakdown(shop_id, start_date, today)
    expenses = get_expense_summary(shop_id, days=30)
    usd = profit_usd_range(shop_id, start_date, today)
    return {
        "oil_profit": br["goods_profit"],
        "services": br["services"],
        "unpriced": br["unpriced"],
        "discounts": br["discounts"],
        "markups": br["markups"],
        "bonuses": br["bonuses"],
        "expenses_total": expenses["total"],
        "net_profit": br["profit"] - expenses["total"],
        "net_profit_usd": usd["net_usd"],
    }


def get_due_reminders():
    """Напоминания по ВСЕМ точкам разом (каждая запись несёт свой shop_id и
    название точки — фоновая задача одна на весь бот, но данные каждой
    записи принадлежат только её собственной точке). Возвращает клиентов и
    с Telegram, и без — какой канал использовать (Telegram/SMS/ничего),
    решает вызывающий код в боте."""
    today = datetime.now().strftime("%Y-%m-%d")
    followup_cutoff = (datetime.now() - timedelta(days=FOLLOWUP_INTERVAL_DAYS)).strftime("%Y-%m-%d")
    base = """
            SELECT oc.*, c.plate_number, c.shop_id, c.car_brand, c.car_model, cl.full_name as owner_name, cl.telegram_id,
                   cl.phone as owner_phone, s.shop_name, s.notify_telegram_id, s.language,
                   s.sms_enabled, s.eskiz_email, s.eskiz_password
            FROM oil_changes oc
            JOIN cars c ON c.id = oc.car_id
            JOIN clients cl ON cl.id = c.client_id
            JOIN shops s ON s.id = c.shop_id
    """
    with get_conn() as conn:
        oil = conn.execute(base + """
            WHERE c.plate_number <> '#SALE' AND s.is_active=1 AND oc.next_change_date IS NOT NULL
              AND oc.next_change_date <= ? AND (
                (oc.status='active' AND COALESCE(oc.reminder_count, 0) = 0)
                OR
                -- повторы раз в 14 дней; «записался», но так и не приехал
                -- (новой записи нет) — тоже напоминаем снова, а не молчим навсегда
                (oc.status IN ('active', 'booked') AND oc.reminder_count > 0 AND oc.reminder_count < ?
                 AND COALESCE(oc.last_reminder_date, '') <= ?
                 AND oc.id = (SELECT MAX(o2.id) FROM oil_changes o2 WHERE o2.car_id = oc.car_id))
            )
        """, (today, MAX_FOLLOWUP_REMINDERS, followup_cutoff)).fetchall()
        # масло АКПП — по последней записи машины, каким бы ни был её статус
        # («уже поменял»/«записался» по моторному маслу его не отменяют)
        atf = conn.execute(base + """
            WHERE c.plate_number <> '#SALE' AND s.is_active=1 AND oc.atf_next_date IS NOT NULL
              AND oc.atf_next_date <= ?
              AND oc.id = (SELECT MAX(o2.id) FROM oil_changes o2 WHERE o2.car_id = oc.car_id)
              AND ((COALESCE(oc.atf_reminder_count, 0) = 0 AND oc.atf_next_date <= ?)
                   OR (oc.atf_reminder_count > 0 AND oc.atf_reminder_count < ?
                       AND COALESCE(oc.atf_last_reminder_date, '') <= ?))
        """, (today, today, MAX_FOLLOWUP_REMINDERS, followup_cutoff)).fetchall()
        # по ПРОБЕГУ: машина могла доехать до нужного пробега раньше даты.
        # Пробег сейчас — оценка по пробегу в день (из истории машины)
        km_rows = conn.execute(base + """
            WHERE c.plate_number <> '#SALE' AND s.is_active=1
              AND oc.id = (SELECT MAX(o2.id) FROM oil_changes o2 WHERE o2.car_id = oc.car_id)
              AND (COALESCE(oc.next_mileage, 0) > 0 OR COALESCE(oc.atf_next_mileage, 0) > 0)
        """).fetchall()
        hist = {}
        if km_rows:
            car_ids = sorted({r["car_id"] for r in km_rows})
            for i in range(0, len(car_ids), 500):
                part = car_ids[i:i + 500]
                for h in conn.execute(f"""SELECT id, car_id, change_date, mileage, daily_km FROM oil_changes
                                           WHERE car_id IN ({",".join("?" * len(part))})""", part).fetchall():
                    hist.setdefault(h["car_id"], []).append(dict(h))
    out = {}
    for r in oil:
        out[r["id"]] = dict(r, due_oil=True, due_atf=False)
    for r in atf:
        out.setdefault(r["id"], dict(r, due_oil=False))["due_atf"] = True
    now = datetime.now().date()

    def _repeat_ok(count, last_date):
        return 0 < (count or 0) < MAX_FOLLOWUP_REMINDERS and (last_date or "") <= followup_cutoff
    for r in km_rows:
        est = estimate_km_now(hist.get(r["car_id"], []), now)
        if est is None:
            continue
        due_oil = bool(r["next_mileage"] and est >= r["next_mileage"]) and (
            (r["status"] == "active" and not (r["reminder_count"] or 0))
            or (r["status"] in ("active", "booked") and _repeat_ok(r["reminder_count"], r["last_reminder_date"])))
        atf_count = r["atf_reminder_count"] or 0
        due_atf = bool(r["atf_next_mileage"] and est >= r["atf_next_mileage"]) and (
            atf_count == 0 or _repeat_ok(atf_count, r["atf_last_reminder_date"]))
        if not (due_oil or due_atf):
            continue
        item = out.setdefault(r["id"], dict(r, due_oil=False, due_atf=False))
        item["due_oil"] = item["due_oil"] or due_oil
        item["due_atf"] = item["due_atf"] or due_atf
    return list(out.values())


@_serialized
def mark_reminder_sent(oil_change_id: int, oil: bool = True, atf: bool = False):
    """Напоминание отправлено: счётчик того, о чём напомнили (масло и/или АКПП)."""
    today = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        if oil:
            conn.execute("UPDATE oil_changes SET reminder_count = reminder_count + 1, last_reminder_date=? "
                         "WHERE id=?", (today, oil_change_id))
        if atf:
            conn.execute("UPDATE oil_changes SET atf_reminder_count = COALESCE(atf_reminder_count, 0) + 1, "
                         "atf_last_reminder_date=? WHERE id=?", (today, oil_change_id))
        conn.commit()


@_serialized
def mark_atf_changed_elsewhere(oil_change_id: int):
    """Клиент ответил «уже поменял» на напоминание об АКПП: срок переносится
    на тот же интервал от сегодня (раньше об АКПП больше не напоминали
    никогда). Моторное масло не трогаем."""
    with get_conn() as conn:
        row = conn.execute("SELECT car_id, mileage, atf_next_mileage, atf_interval_months FROM oil_changes WHERE id=?",
                           (oil_change_id,)).fetchone()
        if not row:
            return
        months = row["atf_interval_months"] or ATF_DEFAULT_MONTHS
        next_km = row["atf_next_mileage"]
        if next_km:
            # пробег сейчас — оценка; без неё напоминаем только по дате (иначе
            # напоминание по старому пробегу пришло бы снова сразу же)
            est = estimate_km_now([dict(h) for h in conn.execute(
                "SELECT id, change_date, mileage, daily_km FROM oil_changes WHERE car_id=?", (row["car_id"],))])
            next_km = est + ATF_DEFAULT_KM if est is not None else None
        conn.execute("UPDATE oil_changes SET atf_next_date=?, atf_next_mileage=?, atf_reminder_count=0, "
                     "atf_last_reminder_date=NULL WHERE id=?",
                     ((datetime.now() + relativedelta(months=months)).strftime("%Y-%m-%d"), next_km, oil_change_id))
        conn.commit()


@_serialized
def mark_booked(oil_change_id: int):
    """Клиент нажал «Записаться». Не приедет — напомним снова через
    FOLLOWUP_INTERVAL_DAYS: счётчик обязан быть не нулевым, иначе запись
    «записался» без прежних напоминаний выпадала из них навсегда (первое
    напоминание уходит только по status='active')."""
    with get_conn() as conn:
        conn.execute("UPDATE oil_changes SET status='booked', last_reminder_date=?, "
                     "reminder_count=MAX(COALESCE(reminder_count, 0), 1) WHERE id=?",
                     (datetime.now().strftime("%Y-%m-%d"), oil_change_id))
        # «Записался» в боте — для воронки «Возврат клиентов» (winback.py)
        conn.execute("INSERT INTO nudge_log (shop_id, car_id, oil_change_id, kind, created_at) "
                     "SELECT c.shop_id, oc.car_id, oc.id, 'booked', ? FROM oil_changes oc JOIN cars c ON c.id = oc.car_id "
                     "WHERE oc.id=?", (_now_str(), oil_change_id))
        conn.commit()


@_serialized
def mark_already_changed_elsewhere(oil_change_id: int):
    """Клиент нажал «уже поменял». Раньше напоминания по машине после этого
    прекращались навсегда (до нового визита в эту точку). Теперь срок
    переносится: следующее напоминание — через тот же интервал от сегодня."""
    with get_conn() as conn:
        row = conn.execute("SELECT car_id, interval_months, interval_unit FROM oil_changes WHERE id=?",
                           (oil_change_id,)).fetchone()
        latest = row and conn.execute("SELECT MAX(id) FROM oil_changes WHERE car_id=?",
                                      (row["car_id"],)).fetchone()[0] == oil_change_id
        if not latest:
            # кнопка под старым сообщением — у машины уже есть новая запись
            conn.execute("UPDATE oil_changes SET status='changed_elsewhere' WHERE id=? AND status='active'",
                         (oil_change_id,))
            conn.commit()
            return
        value = (row["interval_months"] if row else None) or 3
        now = datetime.now()
        if row and row["interval_months"] and row["interval_unit"] == "days":
            nxt = now + timedelta(days=value)
        else:
            nxt = now + relativedelta(months=value)
        rec = dict(conn.execute("SELECT mileage, next_mileage FROM oil_changes WHERE id=?",
                                (oil_change_id,)).fetchone())
        next_km = rec["next_mileage"]
        if next_km:
            # пробег тоже переносим: «поменял» сегодня на ≈ текущем пробеге,
            # следующая — через тот же интервал км (иначе напоминание по
            # пробегу пришло бы снова сразу же)
            hist = [dict(h) for h in conn.execute(
                "SELECT id, change_date, mileage, daily_km FROM oil_changes WHERE car_id=?", (row["car_id"],))]
            est = estimate_km_now(hist)
            step = next_km - rec["mileage"] if rec["mileage"] and next_km > rec["mileage"] else None
            next_km = est + step if est is not None and step else None
        conn.execute("UPDATE oil_changes SET status='active', next_change_date=?, next_mileage=?, reminder_count=0, "
                     "last_reminder_date=NULL WHERE id=?", (nxt.strftime("%Y-%m-%d"), next_km, oil_change_id))
        conn.commit()


def get_oil_change_with_context(oil_change_id: int):
    """Запись замены + госномер + владелец + данные точки (чтобы уведомить
    именно ту точку, которой принадлежит запись, о брони клиента)."""
    with get_conn() as conn:
        row = conn.execute("""
            SELECT oc.*, c.plate_number, c.shop_id, cl.full_name as owner_name, cl.phone as owner_phone,
                   cl.telegram_id as client_telegram_id, s.shop_name, s.notify_telegram_id, s.language
            FROM oil_changes oc
            JOIN cars c ON c.id = oc.car_id
            JOIN clients cl ON cl.id = c.client_id
            JOIN shops s ON s.id = c.shop_id
            WHERE oc.id=?
        """, (oil_change_id,)).fetchone()
        return dict(row) if row else None


# ---------- Рассылки ----------

def get_all_linked_clients(shop_id: int):
    """Получатели рассылки: один Telegram — одно сообщение, даже если у
    человека в точке несколько карточек (семейный гараж)."""
    with get_conn() as conn:
        # порядок важен: прерванная рассылка продолжается с места остановки
        rows = conn.execute(
            "SELECT MIN(id) AS id, telegram_id, full_name FROM clients "
            "WHERE shop_id=? AND telegram_id IS NOT NULL GROUP BY telegram_id ORDER BY MIN(id)",
            (shop_id,)
        ).fetchall()
        return [dict(r) for r in rows]


BROADCAST_PER_DAY = 2


def broadcast_allowed(shop_id: int) -> bool:
    """Новая рассылка: пока прежняя не ушла — нельзя, и не больше
    BROADCAST_PER_DAY за последние сутки."""
    with get_conn() as conn:
        row = conn.execute("""
            SELECT SUM(status IN ('pending', 'sending')) AS waiting,
                   SUM(created_at > datetime('now', '-1 day')) AS today
            FROM broadcasts WHERE shop_id=?
        """, (shop_id,)).fetchone()
    return not (row["waiting"] or 0) and (row["today"] or 0) < BROADCAST_PER_DAY


@_serialized
def create_broadcast(shop_id: int, message: str) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO broadcasts (shop_id, message, status) VALUES (?, ?, 'pending')", (shop_id, message)
        )
        conn.commit()
        return cur.lastrowid


def get_pending_broadcast():
    """Одна старейшая необработанная рассылка (с любой точки) — фоновая
    задача обрабатывает их по очереди, каждую строго в рамках её shop_id."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM broadcasts WHERE status='pending' ORDER BY id LIMIT 1").fetchone()
        return dict(row) if row else None


@_serialized
def mark_broadcast_sending(broadcast_id: int):
    with get_conn() as conn:
        conn.execute("UPDATE broadcasts SET status='sending' WHERE id=?", (broadcast_id,))
        conn.commit()


@_serialized
def broadcast_progress(broadcast_id: int, last_client_id: int, sent: int, failed: int):
    """На каком клиенте остановились — чтобы после перезапуска продолжить с
    него, а не слать первым второй раз."""
    with get_conn() as conn:
        conn.execute("UPDATE broadcasts SET last_client_id=?, total_sent=?, total_failed=? WHERE id=?",
                     (last_client_id, sent, failed, broadcast_id))
        conn.commit()


@_serialized
def resume_interrupted_broadcasts() -> int:
    """При запуске: рассылку, которую оборвал перезапуск сервера, возвращаем в
    очередь. Раньше она навсегда оставалась «отправляется», и точка больше
    не могла послать ни одной новой."""
    with get_conn() as conn:
        cur = conn.execute("UPDATE broadcasts SET status='pending' WHERE status='sending'")
        conn.commit()
        return cur.rowcount


@_serialized
def mark_broadcast_done(broadcast_id: int, sent: int, failed: int):
    with get_conn() as conn:
        conn.execute(
            "UPDATE broadcasts SET status='done', total_sent=?, total_failed=?, finished_at=datetime('now') WHERE id=?",
            (sent, failed, broadcast_id)
        )
        conn.commit()


def get_recent_broadcasts(shop_id: int, limit: int = 10):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM broadcasts WHERE shop_id=? ORDER BY id DESC LIMIT ?", (shop_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]


# ---------- Экспорт/бэкап (для кнопки «скачать базу» у точки) ----------

# «Сколько машин» — только машины. Продажа без машины (клиент сам пришёл и
# купил литр масла) — отдельная цифра; мелкие услуги за день и отработка — не
# машины и не продажи. Деньги всех этих записей в выручке и прибыли остаются.
# Средний чек — по машинам: иначе покупки по литру занижали бы его.
_SQL_COUNTS = """COALESCE(SUM(CASE WHEN c.plate_number <> '#SALE' AND COALESCE(oc.service_type, '') <> 'used_oil' THEN 1 ELSE 0 END), 0) as cnt,
                       COALESCE(SUM(CASE WHEN c.plate_number = '#SALE' AND oc.service_type = 'sale' THEN 1 ELSE 0 END), 0) as sales,
                       COALESCE(SUM(CASE WHEN c.plate_number = '#SALE' AND oc.service_type = 'sale' THEN oc.cost ELSE 0 END), 0) as sales_total,"""
_SQL_PAID = """SUM(CASE WHEN oc.cost > 0 AND c.plate_number <> '#SALE' AND COALESCE(oc.service_type, '') <> 'used_oil' THEN 1 ELSE 0 END) as paid_cnt,
                       COALESCE(SUM(CASE WHEN c.plate_number <> '#SALE' AND COALESCE(oc.service_type, '') <> 'used_oil' THEN oc.cost ELSE 0 END), 0) as avg_base"""


def _avg_check(total: int, paid_count: int) -> int:
    """Средний чек = выручка / число ПЛАТНЫХ визитов. Визиты с ценой 0
    (бесплатная проверка, гарантия) не учитываются — иначе они занижали бы
    средний чек, хотя денег не приносили."""
    return round(total / paid_count) if paid_count else 0


def _with_avg(d: dict) -> dict:
    # avg_base — выручка БЕЗ продажи отработки: её продажи не считаются
    # визитами (paid_count), поэтому раньше они завышали средний чек
    # (продали 100 л отработки — средний чек за день вырастал на сотни тысяч)
    d["avg"] = _avg_check(d.get("avg_base", d["total"]), d.get("paid_count", 0))
    return d


def _client_split(conn, shop_id: int, date_from: str, date_to: str) -> dict:
    """Сколько РАЗНЫХ клиентов приезжало за период и кто из них новый.
    Новый = его самый первый визит в эту точку (по любой из его машин)
    попадает внутрь периода. Повторный = он уже бывал здесь раньше.
    Считаются все визиты, даже без цены: тут важен сам человек, а не деньги."""
    row = conn.execute("""
        SELECT COUNT(*) as total,
               COALESCE(SUM(CASE WHEN first_ever >= ? THEN 1 ELSE 0 END), 0) as new_cnt
        FROM (
            SELECT c.client_id, MIN(oc.change_date) as first_ever
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id = ? AND c.plate_number <> '#SALE'
            GROUP BY c.client_id
            HAVING SUM(CASE WHEN oc.change_date >= ? AND oc.change_date <= ? THEN 1 ELSE 0 END) > 0
        )
    """, (date_from, shop_id, date_from, date_to)).fetchone()
    total = row["total"] or 0
    new = row["new_cnt"] or 0
    return {"total": total, "new": new, "returning": total - new}


def _sum_client_splits(parts) -> dict:
    """Для сети филиалов: клиенты у каждой точки свои, поэтому просто складываем."""
    out = {"total": 0, "new": 0, "returning": 0}
    for p in parts:
        for k in out:
            out[k] += p[k]
    return out


def get_revenue_stats(shop_id: int) -> dict:
    """Выручка и число услуг за сегодня/вчера/эту неделю (с понедельника)/этот
    месяц/этот год — для точки. Считается по дате самой услуги (change_date),
    а не по дате следующей замены."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    week_start = (now - timedelta(days=now.weekday())).strftime("%Y-%m-%d")
    month_start = now.strftime("%Y-%m-01")
    year_start = now.strftime("%Y-01-01")

    with get_conn() as conn:
        def agg(date_filter, param):
            row = conn.execute(f"""
                SELECT COALESCE(SUM(oc.cost), 0) as total, {_SQL_COUNTS}
                       COALESCE(SUM(oc.cash_amount), 0) as cash, COALESCE(SUM(oc.card_amount), 0) as card,
                       {_SQL_PAID}
                FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                WHERE c.shop_id=? AND {date_filter}
            """, (shop_id, param)).fetchone()
            return _with_avg({"total": row["total"], "count": row["cnt"], "sales": row["sales"], "sales_total": row["sales_total"], "cash": row["cash"], "card": row["card"],
                              "paid_count": row["paid_cnt"] or 0, "avg_base": row["avg_base"]})

        result = {
            "today": agg("oc.change_date = ?", today),
            "yesterday": agg("oc.change_date = ?", yesterday),
            "week": agg("oc.change_date >= ?", week_start),
            "month": agg("oc.change_date >= ?", month_start),
            "year": agg("oc.change_date >= ?", year_start),
        }
        far_future = "9999-12-31"
        for key, (d_from, d_to) in {
            "today": (today, today),
            "yesterday": (yesterday, yesterday),
            "week": (week_start, far_future),
            "month": (month_start, far_future),
            "year": (year_start, far_future),
        }.items():
            result[key]["clients"] = _client_split(conn, shop_id, d_from, d_to)
            result[key].update(_debt_flow(conn, shop_id, d_from, d_to))
        return result


def get_day_details(shop_id: int, day: str) -> dict:
    """Подробно за один день — для кнопки «Подробнее» в статистике: какие
    машины обслужили и что сделали (с оплатой и долгом), какие долги
    погасили, какие были расходы и оплаты поставщикам. Итоги «пришло» и
    «ушло» считаются из этих же списков, чтобы цифры сходились."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.id, oc.mileage, oc.service_type, oc.cost, oc.cash_amount, oc.card_amount,
                   oc.items_json, oc.notes, c.plate_number, c.car_brand, c.car_model,
                   cl.full_name AS owner_name, cl.phone AS owner_phone,
                   (SELECT COALESCE(SUM(ip.total_amount), 0) FROM installment_plans ip
                    WHERE ip.oil_change_id = oc.id AND ip.shop_id = c.shop_id) AS debt
            FROM oil_changes oc
            JOIN cars c ON c.id = oc.car_id
            LEFT JOIN clients cl ON cl.id = c.client_id
            WHERE c.shop_id=? AND oc.change_date=?
            ORDER BY oc.id
        """, (shop_id, day)).fetchall()
        services = []
        for r in rows:
            try:
                items = json.loads(r["items_json"]) if r["items_json"] else []
            except (TypeError, ValueError):
                items = []
            walkin = r["plate_number"] == WALKIN_PLATE
            services.append({
                "id": r["id"], "plate": "" if walkin else r["plate_number"], "car_brand": r["car_brand"],
                "walkin": r["service_type"] if walkin else None,
                "car_model": r["car_model"], "owner_name": None if walkin else r["owner_name"],
                "owner_phone": None if walkin else r["owner_phone"],
                "mileage": r["mileage"], "service_type": r["service_type"], "notes": r["notes"],
                "items": [{"name": i.get("name"), "brand": i.get("brand"), "qty": i.get("qty"),
                           "unit": i.get("unit"), "total": i.get("total")} for i in items if isinstance(i, dict)],
                "cost": r["cost"] or 0, "cash": r["cash_amount"] or 0, "card": r["card_amount"] or 0,
                "debt": r["debt"] or 0,
            })
        repaid = [dict(r) for r in conn.execute("""
            SELECT p.id, p.amount, p.method, CASE WHEN c.plate_number = '#SALE' THEN '' ELSE c.plate_number END AS plate,
                   c.plate_number = '#SALE' AS walkin,
                   COALESCE(NULLIF(ip.debtor_name, ''),
                            CASE WHEN c.plate_number = '#SALE' THEN NULL ELSE cl.full_name END) AS owner_name,
                   (ip.total_amount - ip.paid_amount - COALESCE(ip.written_off_amount, 0)) AS remaining
            FROM installment_payments p
            JOIN installment_plans ip ON ip.id = p.plan_id
            LEFT JOIN cars c ON c.id = ip.car_id
            LEFT JOIN clients cl ON cl.id = c.client_id
            WHERE ip.shop_id=? AND p.status='active' AND p.paid_date=?
            ORDER BY p.id
        """, (shop_id, day)).fetchall()]
        # списания (долг, товар) — отдельно: деньги из кассы при них не уходят,
        # иначе «Закрытие дня» показывало бы «лишние» деньги на сумму списания
        spent = [dict(r) for r in conn.execute(
            "SELECT id, category, name, amount, non_cash FROM expense_entries "
            "WHERE shop_id=? AND expense_date=? ORDER BY id", (shop_id, day)).fetchall()]
        expenses, writeoffs = [], []
        for e in spent:
            (writeoffs if e.pop("non_cash") else expenses).append(e)
        supplier_payments = [dict(r) for r in conn.execute("""
            SELECT sp.id, sp.amount, sp.note, s.name AS supplier
            FROM supplier_payments sp LEFT JOIN suppliers s ON s.id = sp.supplier_id
            WHERE sp.shop_id=? AND sp.kind='payment' AND COALESCE(sp.status, 'active')='active' AND sp.pay_date=?
            ORDER BY sp.id
        """, (shop_id, day)).fetchall()]
    cash = sum(s["cash"] for s in services)
    card = sum(s["card"] for s in services)
    repaid_sum = sum(p["amount"] for p in repaid)
    repaid_card = sum(p["amount"] for p in repaid if p["method"] == "card")
    expenses_sum = sum(e["amount"] for e in expenses)
    writeoffs_sum = sum(e["amount"] for e in writeoffs)
    suppliers_sum = sum(p["amount"] for p in supplier_payments)
    totals = {
        "revenue": sum(s["cost"] for s in services),
        "count": sum(1 for s in services if s["walkin"] != "used_oil"),
        # «Замен» — только машины (без продажи без машины и мелких услуг за день)
        "cars": sum(1 for s in services if not s["walkin"]),
        "sales": sum(1 for s in services if s["walkin"] == "sale"),
        "cash": cash, "card": card, "debt_out": sum(s["debt"] for s in services),
        "repaid": repaid_sum, "repaid_card": repaid_card, "income": cash + card + repaid_sum,
        "expenses": expenses_sum, "suppliers": suppliers_sum, "outcome": expenses_sum + suppliers_sum,
        "writeoffs": writeoffs_sum,
    }
    totals["balance"] = totals["income"] - totals["outcome"]
    return {"date": day, "services": services, "repaid": repaid, "expenses": expenses, "writeoffs": writeoffs,
            "supplier_payments": supplier_payments, "totals": totals}


def _pct_change(current, previous):
    if not previous:
        return None
    return round((current - previous) / previous * 100, 1)


def _pack_comparison(cur_total, cur_paid, prev_total, prev_paid, cur_base=None, prev_base=None) -> dict:
    cur_base = cur_total if cur_base is None else cur_base
    prev_base = prev_total if prev_base is None else prev_base
    cur_avg = _avg_check(cur_base, cur_paid)
    prev_avg = _avg_check(prev_base, prev_paid)
    return {"current": cur_total, "previous": prev_total, "pct": _pct_change(cur_total, prev_total),
            "paid_current": cur_paid, "paid_previous": prev_paid,
            "base_current": cur_base, "base_previous": prev_base,
            "avg_current": cur_avg, "avg_previous": prev_avg,
            # если в текущем периоде ещё нет платных визитов — сравнивать нечего
            "avg_pct": _pct_change(cur_avg, prev_avg) if cur_avg else None}


def get_revenue_comparison(shop_id: int) -> dict:
    """Сравнение текущей недели/месяца/года с ПРЕДЫДУЩИМ аналогичным
    периодом — честно, "яблоки к яблокам": раз текущий месяц ещё не
    закончился (например, сегодня 27-е число), сравниваем не с целым
    прошлым месяцем (он был бы больше просто потому что в нём больше дней
    прошло), а с тем же числом дней прошлого месяца — с 1-го по 27-е.
    Так же для недели и года. Возвращает разницу в процентах (None, если
    в прошлом периоде было 0 — делить не на что)."""
    now = datetime.now()
    # Текущий период заканчивается СЕЙЧАС, а не в конце дня. Раньше последний
    # день прошлого периода брался целиком: в понедельник утром «неделя»
    # сравнивалась со всем прошлым понедельником и всегда показывала большой
    # минус. Теперь последний день прошлого периода считается до того же
    # времени суток (по времени внесения записи).
    cut = now.strftime("%H:%M:%S")

    def total_for(date_from: str, date_to: str, cutoff: str = None):
        """Возвращает (выручка, число платных визитов) за диапазон; cutoff —
        последний день диапазона учитывается только до этого времени."""
        with get_conn() as conn:
            row = conn.execute(f"""
                SELECT COALESCE(SUM(oc.cost), 0) as total,
                       {_SQL_PAID}
                FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                WHERE c.shop_id=? AND oc.cost IS NOT NULL AND oc.change_date >= ? AND oc.change_date <= ?
                  AND (? IS NULL OR oc.change_date < ? OR oc.created_at IS NULL
                       OR length(oc.created_at) < 19 OR substr(oc.created_at, 12, 8) <= ?)
            """, (shop_id, date_from, date_to, cutoff, date_to, cutoff)).fetchone()
            return row["total"], row["paid_cnt"] or 0, row["avg_base"]

    def pct_change(current: int, previous: int):
        if not previous:
            return None
        return round((current - previous) / previous * 100, 1)

    today_str = now.strftime("%Y-%m-%d")

    # неделя (с понедельника по сегодня) vs та же часть прошлой недели
    week_start = now - timedelta(days=now.weekday())
    prev_week_start = week_start - timedelta(days=7)
    prev_week_end = prev_week_start + timedelta(days=now.weekday())
    week_cur = total_for(week_start.strftime("%Y-%m-%d"), today_str)
    week_prev = total_for(prev_week_start.strftime("%Y-%m-%d"), prev_week_end.strftime("%Y-%m-%d"), cut)

    # месяц (с 1-го по сегодняшнее число) vs то же число дней прошлого месяца
    month_start = now.replace(day=1)
    prev_month_end_date = month_start - timedelta(days=1)  # последний день прошлого месяца
    prev_month_start = prev_month_end_date.replace(day=1)
    prev_month_day = min(now.day, prev_month_end_date.day)
    prev_month_end = prev_month_start.replace(day=prev_month_day)
    month_cur = total_for(month_start.strftime("%Y-%m-%d"), today_str)
    # если прошлый месяц короче (31-е → 30-е), его последний день уже прошёл целиком
    month_prev = total_for(prev_month_start.strftime("%Y-%m-%d"), prev_month_end.strftime("%Y-%m-%d"),
                           cut if prev_month_day == now.day else None)

    # год (с 1 января по сегодня) vs тот же период прошлого года
    year_start = now.replace(month=1, day=1)
    try:
        prev_year_end = now.replace(year=now.year - 1)
    except ValueError:
        prev_year_end = now.replace(year=now.year - 1, day=28)  # 29 февраля в невисокосном
    prev_year_start = year_start.replace(year=year_start.year - 1)
    year_cur = total_for(year_start.strftime("%Y-%m-%d"), today_str)
    year_prev = total_for(prev_year_start.strftime("%Y-%m-%d"), prev_year_end.strftime("%Y-%m-%d"), cut)

    def pack(cur, prev):
        (cur_total, cur_paid, cur_base), (prev_total, prev_paid, prev_base) = cur, prev
        return _pack_comparison(cur_total, cur_paid, prev_total, prev_paid, cur_base, prev_base)

    return {
        "week": pack(week_cur, week_prev),
        "month": pack(month_cur, month_prev),
        "year": pack(year_cur, year_prev),
    }


def get_revenue_range(shop_id: int, date_from: str, date_to: str) -> dict:
    """Выручка и число услуг за произвольный период (включительно с обеих
    сторон), например для выбора дат через календарь на сайте."""
    with get_conn() as conn:
        row = conn.execute(f"""
            SELECT COALESCE(SUM(oc.cost), 0) as total,
                   {_SQL_COUNTS}
                   COALESCE(SUM(oc.cash_amount), 0) as cash, COALESCE(SUM(oc.card_amount), 0) as card,
                   {_SQL_PAID}
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.change_date <= ?
        """, (shop_id, date_from, date_to)).fetchone()
        result = _with_avg({"total": row["total"], "count": row["cnt"], "sales": row["sales"], "sales_total": row["sales_total"], "cash": row["cash"], "card": row["card"],
                            "paid_count": row["paid_cnt"] or 0, "avg_base": row["avg_base"]})
        result["clients"] = _client_split(conn, shop_id, date_from, date_to)
        result.update(_debt_flow(conn, shop_id, date_from, date_to))
        return result


def get_direction_range(shop_id: int, date_from: str, date_to: str) -> dict:
    """Выручка по направлениям (масло / шиномонтаж / запчасти) за период.
    Оплаченная сумма записи (cost, уже со скидкой) делится между
    направлениями пропорционально позициям. Записи без позиций — масло.
    Ещё: визиты по направлению, литры масла, услуги шиномонтажа (шт),
    проданные запчасти (шт)."""
    out = {d: {"total": 0, "visits": 0, "qty": 0} for d in ("oil", "tire", "part", "used")}
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.cost, oc.items_json, oc.service_type FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.cost IS NOT NULL AND oc.change_date >= ? AND oc.change_date <= ?
        """, (shop_id, date_from, date_to)).fetchall()
    for r in rows:
        try:
            items = [i for i in (json.loads(r["items_json"] or "[]") or []) if isinstance(i, dict)]
        except (TypeError, ValueError):
            items = []
        cost = r["cost"] or 0
        sums = {}
        for it in items:
            d = item_dir(it)
            sums[d] = sums.get(d, 0) + (it.get("total") or 0)
            q = it.get("qty") or 0
            if (d == "oil" and str(it.get("key") or "").startswith("fluid_")) or d in ("tire", "part", "used"):
                out[d]["qty"] += q
        sub = sum(sums.values())
        if not sums or sub <= 0:
            sums = {"oil": 1}
            sub = 1
        for d, v in sums.items():
            out[d]["total"] += cost * v / sub
            if r["service_type"] != "day_svc":   # сумма за весь день — не один чек
                out[d]["visits"] += 1
    for d in out.values():
        d["total"] = int(round(d["total"]))
        d["qty"] = round(d["qty"], 1)
    return out


def _row_profit_parts(items, discount=0):
    """Одна запись замены → (прибыль по товарам, работа/услуги, непосчитанная
    выручка, на сколько скидка уменьшила прибыль). Скидка делится
    пропорционально: часть, приходящаяся на «непосчитанные» продажи,
    уменьшает их, остальное — прибыль (иначе прибыль занижалась бы за товар,
    который в неё и так не вошёл)."""
    goods = services = unpriced = 0
    subtotal = 0
    for item in items or []:
        total = item.get("total") or 0
        subtotal += total
        if item.get("cost_price") is not None and item.get("qty") is not None:
            goods += total - item["qty"] * item["cost_price"]
        elif item.get("product_id") or str(item.get("key") or "").startswith(("fluid_", "filter_")):
            unpriced += total
        else:
            services += total
    disc = discount or 0
    disc_profit = 0
    if disc and subtotal:
        disc_unpriced = disc * unpriced / subtotal
        unpriced -= disc_unpriced
        disc_profit = disc - disc_unpriced
    return goods, services, unpriced, disc_profit


def get_profit_breakdown(shop_id: int, date_from: str, date_to: str) -> dict:
    """Из чего складывается прибыль за период:
    • goods_profit — товары со склада: цена продажи − цена закупки на момент
      продажи (cost_price в записи);
    • services — работа и «Прочее» (мойка и т.п.): себестоимости товара у
      них нет, поэтому вся сумма — доход (зарплату мастеров вычитают расходы);
    • unpriced — выручка, по которой прибыль посчитать нельзя: товар со
      склада без цены закупки или масло/фильтр, вписанные вручную не со
      склада, и старые записи без разбивки. В прибыль НЕ входит — показываем
      отдельно, чтобы было видно, что прибыль неполная и что исправить.
    profit = goods_profit + services."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.items_json, oc.cost, COALESCE(oc.discount_amount, 0) AS discount
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.change_date <= ?
        """, (shop_id, date_from, date_to)).fetchall()
    goods = services = unpriced = discounts = disc_profit = markups = bonuses = 0
    for row in rows:
        items = None
        if row["items_json"]:
            try:
                items = json.loads(row["items_json"])
            except (ValueError, TypeError):
                items = None
        if not items:
            unpriced += row["cost"] or 0
            continue
        # наценка — сколько продали дороже обычной цены (list_price): она уже
        # внутри цены продажи и прибыли, здесь только показываем её отдельно
        markups += sum(max(0, (i.get("total") or 0) - i["list_price"] * (i.get("qty") or 1))
                       for i in items if isinstance(i, dict) and i.get("list_price") is not None)
        # бонусы клиентам — по цене закупки (уже внутри прибыли по товарам:
        # продажа 0 − закупка), здесь только показываем отдельной строкой
        bonuses += sum((i.get("qty") or 0) * i["cost_price"] for i in items
                       if isinstance(i, dict) and i.get("bonus") and i.get("cost_price") is not None)
        r_goods, r_services, r_unpriced, r_disc = _row_profit_parts(items, row["discount"])
        # скидка сначала уменьшает работу, остаток — прибыль по товарам: иначе у
        # точки, которая продаёт только масло, «Работа и услуги» уходила в минус
        from_work = min(r_disc, max(0, r_services))
        goods += r_goods - (r_disc - from_work)
        services += r_services - from_work
        unpriced += r_unpriced
        discounts += row["discount"] or 0
        disc_profit += r_disc
    goods, services, unpriced, disc_profit = round(goods), round(services), round(unpriced), round(disc_profit)
    # обе части — уже за вычетом скидок (той их доли, что приходится на
    # посчитанные продажи); discounts — сколько всего скидок дали за период
    return {"goods_profit": goods, "services": services, "unpriced": unpriced,
            "profit": goods + services,
            "discounts": round(discounts), "discount_profit": disc_profit, "markups": round(markups),
            "bonuses": round(bonuses)}


def _compute_profit_for_range(shop_id: int, date_from: str, date_to: str) -> int:
    """Прибыль за период = прибыль по товарам со склада + работа/услуги
    (подробно — см. get_profit_breakdown)."""
    return get_profit_breakdown(shop_id, date_from, date_to)["profit"]


def get_profit_range(shop_id: int, date_from: str, date_to: str) -> int:
    return _compute_profit_for_range(shop_id, date_from, date_to)


def get_profit_stats(shop_id: int) -> dict:
    """Прибыль за сегодня/вчера/эту неделю/этот месяц/этот год — по той же
    логике периодов, что и get_revenue_stats."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    week_start = (now - timedelta(days=now.weekday())).strftime("%Y-%m-%d")
    month_start = now.strftime("%Y-%m-01")
    year_start = now.strftime("%Y-01-01")
    return {
        "today": _compute_profit_for_range(shop_id, today, today),
        "yesterday": _compute_profit_for_range(shop_id, yesterday, yesterday),
        "week": _compute_profit_for_range(shop_id, week_start, today),
        "month": _compute_profit_for_range(shop_id, month_start, today),
        "year": _compute_profit_for_range(shop_id, year_start, today),
    }


@_serialized
def create_branch_shop(parent_shop_id: int, username: str, password: str, shop_name: str = None,
                        phone: str = None, address: str = None, hours: str = None,
                        lat: float = None, lon: float = None, notify_telegram_id: str = None) -> dict:
    """Создаёт филиал — обычная точка (свой склад, своя база клиентов), но
    с role='branch' и привязкой к главному аккаунту (parent_shop_id).
    Права филиала (без прибыли, без цены закупки) применяются в webapp.py
    по этому role, а не отдельным полем — так же, как role='admin'.
    Принимает те же поля, что и обычная точка (телефон, адрес, часы работы,
    локация, Telegram для уведомлений) — филиал настраивается так же
    полноценно, как любая другая точка."""
    with get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO shops (username, password_hash, password_plain, role, shop_name, phone, address, hours, lat, lon,
                                anpr_token, notify_telegram_id, is_active, parent_shop_id, owner_link_token)
            VALUES (?, ?, NULL, 'branch', ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
        """, (username, generate_password_hash(password), shop_name,
              phone, address, hours, lat, lon, secrets.token_urlsafe(8), notify_telegram_id,
              parent_shop_id, secrets.token_urlsafe(12)))
        conn.commit()
        return get_shop(cur.lastrowid)


def get_branches(parent_shop_id: int):
    """Все филиалы главного аккаунта + число их клиентов — для его собственной
    панели и для админки. Пароль нигде не хранится в расшифровываемом виде."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT s.*, (SELECT COUNT(*) FROM clients WHERE shop_id = s.id) as client_count
            FROM shops s WHERE s.parent_shop_id = ? ORDER BY s.created_at
        """, (parent_shop_id,)).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            del d["password_hash"]
            del d["password_plain"]
            result.append(d)
        return result


def is_branch_of(shop_id: int, parent_shop_id: int) -> bool:
    """Проверка владения: действительно ли эта точка — филиал именно этого
    главного аккаунта (защита от того, чтобы один владелец лез в чужие
    филиалы, подставив чужой shop_id)."""
    shop = get_shop(shop_id)
    return bool(shop and shop.get("parent_shop_id") == parent_shop_id)


def get_aggregated_revenue_stats(parent_shop_id: int) -> dict:
    """Выручка главного аккаунта, сложенная со всеми его филиалами — по тем
    же периодам, что и обычная статистика."""
    shop_ids = [parent_shop_id] + [b["id"] for b in get_branches(parent_shop_id)]
    combined = {p: {"total": 0, "count": 0, "sales": 0, "sales_total": 0, "cash": 0, "card": 0, "paid_count": 0, "repaid": 0, "debt_out": 0,
                    "avg_base": 0}
                for p in ("today", "yesterday", "week", "month", "year")}
    client_parts = {p: [] for p in combined}
    for sid in shop_ids:
        stats = get_revenue_stats(sid)
        for period in combined:
            for k in ("total", "count", "sales", "sales_total", "cash", "card", "paid_count", "repaid", "debt_out", "avg_base"):
                combined[period][k] += stats[period].get(k) or 0
            client_parts[period].append(stats[period]["clients"])
    for period in combined:
        combined[period]["clients"] = _sum_client_splits(client_parts[period])
    # средний чек сети считаем из сумм, а не как среднее средних филиалов —
    # иначе маленький филиал весил бы столько же, сколько большой
    for period in combined:
        _with_avg(combined[period])
    return combined


def get_aggregated_profit_stats(parent_shop_id: int) -> dict:
    """Прибыль главного аккаунта, сложенная со всеми его филиалами."""
    shop_ids = [parent_shop_id] + [b["id"] for b in get_branches(parent_shop_id)]
    combined = {"today": 0, "yesterday": 0, "week": 0, "month": 0, "year": 0}
    for sid in shop_ids:
        stats = get_profit_stats(sid)
        for period in combined:
            combined[period] += stats[period]
    return combined


def get_branch_breakdown_stats(parent_shop_id: int):
    """Выручка и прибыль отдельно по каждому филиалу (и самому главному
    аккаунту) — кто сколько продал, а не только общая сумма."""
    parent = get_shop(parent_shop_id)
    branches = get_branches(parent_shop_id)
    rows = []
    for shop in [parent] + branches:
        if not shop:
            continue
        rows.append({
            "shop_id": shop["id"],
            "shop_name": shop.get("shop_name") or shop["username"],
            "is_head": shop["id"] == parent_shop_id,
            "revenue": get_revenue_stats(shop["id"]),
            "profit": get_profit_stats(shop["id"]),
        })
    return rows


def get_aggregated_revenue_range(parent_shop_id: int, date_from: str, date_to: str) -> dict:
    """Выручка за произвольный период, сложенная по главному аккаунту и всем
    его филиалам вместе."""
    shop_ids = [parent_shop_id] + [b["id"] for b in get_branches(parent_shop_id)]
    keys = ("total", "count", "sales", "sales_total", "cash", "card", "paid_count", "repaid", "debt_out", "avg_base")
    result = {k: 0 for k in keys}
    client_parts = []
    for sid in shop_ids:
        r = get_revenue_range(sid, date_from, date_to)
        for k in keys:
            result[k] += r.get(k) or 0
        client_parts.append(r["clients"])
    _with_avg(result)
    result["clients"] = _sum_client_splits(client_parts)
    return result


def get_aggregated_profit_range(parent_shop_id: int, date_from: str, date_to: str) -> int:
    """Прибыль за произвольный период, сложенная по главному аккаунту и всем
    его филиалам вместе."""
    shop_ids = [parent_shop_id] + [b["id"] for b in get_branches(parent_shop_id)]
    return sum(get_profit_range(sid, date_from, date_to) for sid in shop_ids)


def get_branch_breakdown_range(parent_shop_id: int, date_from: str, date_to: str):
    """Разбивка по каждому филиалу (и самому главному) за произвольный
    период — та же идея, что get_branch_breakdown_stats, но не только
    "сегодня", а любой выбранный диапазон дат."""
    parent = get_shop(parent_shop_id)
    branches = get_branches(parent_shop_id)
    rows = []
    for shop in [parent] + branches:
        if not shop:
            continue
        rows.append({
            "shop_id": shop["id"],
            "shop_name": shop.get("shop_name") or shop["username"],
            "is_head": shop["id"] == parent_shop_id,
            "revenue": get_revenue_range(shop["id"], date_from, date_to),
            "profit": get_profit_range(shop["id"], date_from, date_to),
        })
    return rows


def get_branch_warehouse_summary(parent_shop_id: int):
    """По каждому филиалу — сколько товаров на складе, у скольких из них
    ещё не проставлена цена закупки, и общая стоимость остатка по цене
    закупки (товары без цены в неё просто не входят — их стоимость пока
    неизвестна). Чтобы видеть это одним взглядом, не заходя по очереди в
    склад каждого филиала."""
    branches = get_branches(parent_shop_id)
    result = []
    for b in branches:
        products = list_products(b["id"])
        missing = sum(1 for p in products if p.get("purchase_price") is None)
        stock_value = sum(
            p["stock_qty"] * p["purchase_price"]
            for p in products if p.get("purchase_price") is not None
        )
        result.append({
            "id": b["id"],
            "shop_name": b.get("shop_name") or b["username"],
            "product_count": len(products),
            "missing_price_count": missing,
            "stock_value": stock_value,
        })
    return result


@_serialized
def backfill_cost_price(shop_id: int, product_id: int, purchase_price) -> int:
    """Цена закупки появилась у товара, у которого её НЕ было (филиал сам
    завёл товар, главный вписал цену позже). Проставляем её в прошлые
    продажи этого товара, где цены закупки не было, — иначе эти продажи
    навсегда выпали бы из прибыли. Продажи, где цена уже была, не трогаем:
    это не переписывание истории, а заполнение пропуска."""
    if purchase_price is None:
        return 0
    changed = 0
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.id, oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.items_json LIKE ?
        """, (shop_id, f'%"product_id": {int(product_id)}%')).fetchall()
        for r in rows:
            try:
                items = json.loads(r["items_json"]) or []
            except (ValueError, TypeError):
                continue
            touched = False
            for it in items:
                if it.get("product_id") == product_id and it.get("cost_price") is None:
                    it["cost_price"] = purchase_price
                    touched = True
                    changed += 1
            if touched:
                conn.execute("UPDATE oil_changes SET items_json=? WHERE id=?",
                             (json.dumps(items, ensure_ascii=False), r["id"]))
        conn.commit()
    return changed


@_serialized
def set_product_purchase_price(product_id: int, shop_id: int, purchase_price):
    """Главный аккаунт вписывает цену закупки товара своего филиала — сам
    филиал этого не делает (см. create_product/restock_product ниже, где
    покупная цена от филиала игнорируется)."""
    before = get_product(product_id, shop_id, active_only=False)
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE products SET purchase_price=? WHERE id=? AND shop_id=?",
            (purchase_price, product_id, shop_id)
        )
        conn.commit()
        ok = cur.rowcount > 0
    if ok and before and before.get("purchase_price") is None and purchase_price is not None:
        backfill_cost_price(shop_id, product_id, purchase_price)
    return ok


def get_full_history_flat(shop_id: int):
    """Полная история всех замен точки одним плоским списком (по строке на
    каждую услугу, с данными машины/клиента в той же строке) — для выгрузки
    в Excel. Отсортировано от новых к старым."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.change_date, c.plate_number, cl.full_name as owner_name, cl.phone as owner_phone,
                   c.car_brand, c.car_model, oc.mileage, oc.next_mileage, oc.service_type,
                   oc.oil_brand, oc.cost, oc.next_change_date, oc.notes
            FROM oil_changes oc
            JOIN cars c ON c.id = oc.car_id
            JOIN clients cl ON cl.id = c.client_id
            WHERE c.shop_id = ?
            ORDER BY oc.change_date DESC, oc.id DESC
        """, (shop_id,)).fetchall()
        return [dict(r) for r in rows]


def export_shop_data(shop_id: int) -> dict:
    """Полный дамп ВСЕХ данных одной точки — клиенты, машины (с полной
    историей внутри) и рассылки. Используется для скачивания резервной копии
    или переноса точки на другой сервер."""
    with get_conn() as conn:
        shop = conn.execute("SELECT * FROM shops WHERE id=?", (shop_id,)).fetchone()
        clients = conn.execute("SELECT * FROM clients WHERE shop_id=?", (shop_id,)).fetchall()
        cars = conn.execute("SELECT * FROM cars WHERE shop_id=?", (shop_id,)).fetchall()
        cars_out = []
        for car in cars:
            history = conn.execute(
                "SELECT * FROM oil_changes WHERE car_id=? ORDER BY change_date", (car["id"],)
            ).fetchall()
            car_dict = dict(car)
            car_dict["oil_changes"] = [dict(h) for h in history]
            cars_out.append(car_dict)
        broadcasts = conn.execute("SELECT * FROM broadcasts WHERE shop_id=? ORDER BY id", (shop_id,)).fetchall()

        return {
            "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "shop": {k: v for k, v in dict(shop).items()
                      if k not in ("password_hash", "password_plain", "eskiz_password")} if shop else None,
            "clients": [dict(c) for c in clients],
            "cars": cars_out,
            "broadcasts": [dict(b) for b in broadcasts],
        }



# ---------- Сеть филиалов: полная картина для главного аккаунта ----------

def network_shops(parent_shop_id: int):
    """Главный аккаунт + его филиалы: [{id, name, is_head}] — для кнопок выбора."""
    parent = get_shop(parent_shop_id)
    out = []
    for shop in [parent] + get_branches(parent_shop_id):
        if shop:
            out.append({"id": shop["id"], "name": shop.get("shop_name") or shop["username"],
                        "is_head": shop["id"] == parent_shop_id})
    return out


def _sum_revenue_period(parts) -> dict:
    out = {"total": 0, "count": 0, "sales": 0, "sales_total": 0, "cash": 0, "card": 0, "paid_count": 0, "repaid": 0, "debt_out": 0, "avg_base": 0}
    for p in parts:
        for k in out:
            out[k] += p.get(k) or 0
    _with_avg(out)
    out["clients"] = _sum_client_splits([p["clients"] for p in parts])
    return out


def get_network_overview(shop_ids) -> dict:
    """Всё то же, что главный видит по своей точке, но для выбранного набора
    точек (вся сеть или один филиал): карточки периодов со сравнением,
    чистая прибыль за 30 дней, выручка по дням, долги, заканчивающиеся товары."""
    periods = ("today", "yesterday", "week", "month", "year")
    rev = [get_revenue_stats(sid) for sid in shop_ids]
    cmp_parts = [get_revenue_comparison(sid) for sid in shop_ids]
    prof = [get_profit_stats(sid) for sid in shop_ids]

    stats = {p: _sum_revenue_period([r[p] for r in rev]) for p in periods}
    comparison = {}
    for p in ("week", "month", "year"):
        comparison[p] = _pack_comparison(
            sum(c[p]["current"] for c in cmp_parts), sum(c[p]["paid_current"] for c in cmp_parts),
            sum(c[p]["previous"] for c in cmp_parts), sum(c[p]["paid_previous"] for c in cmp_parts),
            sum(c[p]["base_current"] for c in cmp_parts), sum(c[p]["base_previous"] for c in cmp_parts))
    profit = {p: sum(x[p] for x in prof) for p in periods}

    net = {"oil_profit": 0, "services": 0, "unpriced": 0, "discounts": 0, "markups": 0, "bonuses": 0,
           "expenses_total": 0, "net_profit": 0}
    net_usd = []
    for sid in shop_ids:
        n = get_net_profit_30d(sid)
        for k in net:
            net[k] += n[k]
        net_usd.append({"v": n.get("net_profit_usd")})
    net["net_profit_usd"] = sum_usd_dicts(net_usd).get("v")
    profit_usd = sum_usd_dicts([profit_stats_usd(sid) for sid in shop_ids])

    daily = None
    for sid in shop_ids:
        d = get_daily_revenue(sid, days=30)
        if daily is None:
            daily = d
        else:
            for a, b in zip(daily, d):
                a["total"] += b["total"]
                a["count"] += b["count"]
                a["sales"] += b["sales"]

    debt = {"total_remaining": 0, "count": 0, "overdue_count": 0}
    low_stock = []
    for sid in shop_ids:
        ds = get_debt_summary(sid)
        for k in debt:
            debt[k] += ds[k]
        shop = get_shop(sid)
        shop_name = (shop or {}).get("shop_name") or (shop or {}).get("username")
        if shop and shop.get("warehouse_enabled"):
            low_stock += [{**p, "shop_name": shop_name} for p in get_low_stock_products(sid)]
    low_stock.sort(key=_low_stock_order)

    return {"stats": stats, "comparison": comparison, "profit": profit, "profit_usd": profit_usd, "net_profit": net,
            "daily_revenue": daily or [], "debt_summary": debt, "low_stock": low_stock}


def get_network_compare(parent_shop_id: int, period: str) -> dict:
    """Сравнение филиалов между собой за неделю/месяц/год (с начала периода
    по сегодня): выручка и её изменение, услуги, средний чек, клиенты,
    прибыль, расходы и чистая прибыль по каждой точке."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    starts = {
        "week": (now - timedelta(days=now.weekday())).strftime("%Y-%m-%d"),
        "month": now.strftime("%Y-%m-01"),
        "year": now.strftime("%Y-01-01"),
    }
    starts["today"] = today
    if period not in starts:
        period = "month"
    date_from = starts[period]
    rows = []
    for shop in network_shops(parent_shop_id):
        sid = shop["id"]
        r = get_revenue_range(sid, date_from, today)
        extra = {}
        if period == "today":
            # «сегодня» сравниваем со вчера к этому же часу — честно, как в блоке «Сегодня»
            pulse = stats_pulse(sid, now=now)
            ys = pulse["yesterday_same_time"]
            cmp = {"pct": (round((r["total"] - ys) / ys * 1000) / 10) if ys else None}
            ms = pulse["masters"]
            extra = {"top_master": ({"name": ms[0]["name"], "count": ms[0]["count"]} if ms else None),
                     "idle": point_idle(sid, now=now)}
        else:
            cmp = get_revenue_comparison(sid)[period]
        pb = get_profit_breakdown(sid, date_from, today)
        profit = pb["profit"]
        expenses = sum(e["amount"] for e in get_expenses(sid, date_from, today))
        rows.append({
            **shop,
            "total": r["total"], "count": r["count"], "sales": r["sales"], "avg": r["avg"], "paid_count": r["paid_count"],
            "avg_base": r.get("avg_base", r["total"]),
            "clients": r["clients"], "pct": cmp["pct"],
            "profit": profit, "goods_profit": pb["goods_profit"], "services": pb["services"],
            "unpriced": pb["unpriced"], "expenses": expenses, "net_profit": profit - expenses,
            **extra,
        })
    rows.sort(key=lambda x: x["total"], reverse=True)
    return {"period": period, "date_from": date_from, "date_to": today, "rows": rows}



# ---------- Склад: сводка, прогноз, склады сети, перемещения ----------

WH_LOW_DAYS = 7             # если по скорости продаж хватит меньше чем на неделю — «заканчивается»
WH_COVER_DAYS = 30          # список закупки: сколько нужно, чтобы хватило на месяц
WH_DEAD_DAYS = 30           # «не продавался» — ни одной продажи за 30 дней
WH_MIN_SPAN = 7             # скорость продаж нового товара считаем не меньше чем за неделю
STORE_LOW_DAYS = 3          # «Склад магазина»: в магазине хватит меньше чем на 3 дня — пора переносить
STORE_COVER_DAYS = 7        # сколько предложить перенести: чтобы в магазине хватило на неделю
STORE_LOW_THRESHOLD = 5     # если продаж ещё нет: в магазине меньше 5 л/шт — «мало»


def get_product_sales(shop_id: int, days: int = 30) -> dict:
    """Сколько каждого товара склада продано за последние `days` дней
    (по записям о заменах, где товар выбран из склада) и дата последней продажи."""
    since = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.change_date, oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.items_json IS NOT NULL
        """, (shop_id, since)).fetchall()
    out = {}
    for r in rows:
        try:
            items = json.loads(r["items_json"]) or []
        except (TypeError, ValueError):
            continue
        for item in items:
            pid = item.get("product_id")
            if not pid:
                continue
            e = out.setdefault(pid, {"qty": 0, "last_sale": None})
            e["qty"] += item.get("qty") or 0
            if not e["last_sale"] or r["change_date"] > e["last_sale"]:
                e["last_sale"] = r["change_date"]
    return out


def get_warehouse_overview(shop_id: int, days: int = 30) -> dict:
    """Товары склада с прогнозом («хватит на N дней», сколько заказать) и
    сводка: стоимость остатка, возможная наценка, сколько заканчивается и
    сколько лежит без продаж. Прогноз честный: если продаж за 30 дней не было,
    дни не считаем, а пишем «нет продаж»."""
    products = list_products(shop_id)
    sales = get_product_sales(shop_id, days)
    old_enough = (datetime.now() - timedelta(days=WH_DEAD_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    items = []
    summary = {"product_count": len(products), "stock_value": 0, "retail_value": 0,
               "potential_margin": 0, "missing_price_count": 0,
               "low_count": 0, "out_count": 0, "dead_count": 0, "dead_value": 0, "reorder_count": 0,
               "store_low_count": 0, "store_out_count": 0, "store_suggest_count": 0,
               "main_value": 0, "shop_value": 0, "main_margin": 0, "shop_margin": 0,
               "main_items": 0, "shop_items": 0}
    today = datetime.now().date()
    for p in products:
        sold = round(sales.get(p["id"], {}).get("qty", 0), 2)
        # товар завели 10 дней назад — делим на 10 дней, а не на 30: иначе новый
        # ходовой товар «хватит на месяц», хотя закончится через неделю
        born = _day(p.get("created_at"))
        span = min(days, max(WH_MIN_SPAN, (today - born).days + 1)) if born else days
        per_day = sold / span if sold else 0
        stock = p["stock_qty"] or 0
        days_left = round(stock / per_day) if per_day and stock > 0 else (0 if per_day and stock <= 0 else None)
        need = per_day * WH_COVER_DAYS
        reorder = max(0, math.ceil(need - stock)) if per_day else 0
        if stock <= 0:
            status = "out"
        elif per_day and days_left is not None and days_left < WH_LOW_DAYS:
            status = "low"
        else:
            # продаж за месяц нет — это «лежит без продаж» (dead), а не «заканчивается»
            status = "ok"
        dead = stock > 0 and not sold and (p.get("created_at") or "") < old_enough
        buy, sell = p.get("purchase_price"), p.get("sell_price")
        margin_pct = round((sell - buy) / buy * 100) if buy and sell else None
        # «Склад магазина»: сколько в магазине, сколько на основном и что перенести
        shop_qty = p.get("shop_qty") or 0
        main_qty = max(stock, 0) - shop_qty
        store_days = round(shop_qty / per_day) if per_day and shop_qty > 0 else (0 if per_day else None)
        if shop_qty <= 0:
            store_status = "out"
        elif per_day and store_days is not None and store_days < STORE_LOW_DAYS:
            store_status = "low"
        elif not per_day and shop_qty < STORE_LOW_THRESHOLD:
            store_status = "low"
        else:
            store_status = "ok"
        want = per_day * STORE_COVER_DAYS if per_day else (STORE_LOW_THRESHOLD if store_status != "ok" else 0)
        suggest = max(0, math.ceil(want - shop_qty)) if want else 0
        suggest = min(suggest, main_qty) if main_qty > 0 else 0
        if suggest and p.get("unit") != "l":
            suggest = math.floor(suggest)
        items.append({**p, "sold_30d": sold, "per_day": round(per_day, 2), "days_left": days_left,
                      "reorder_qty": reorder, "status": status, "dead": dead,
                      "last_sale": sales.get(p["id"], {}).get("last_sale"), "margin_pct": margin_pct,
                      "shop_qty": round(shop_qty, 3), "main_qty": round(main_qty, 3),
                      "store_days_left": store_days, "store_status": store_status,
                      "store_suggest": round(suggest, 3)})
        if store_status == "low":
            summary["store_low_count"] += 1
        if store_status == "out":
            summary["store_out_count"] += 1
        if suggest > 0 and store_status != "ok":
            summary["store_suggest_count"] += 1
        if buy is None:
            summary["missing_price_count"] += 1
        if stock > 0:
            # основной склад и магазин по отдельности (магазин ⊂ общего остатка)
            shop_part = min(max(shop_qty, 0), stock)
            main_part = stock - shop_part
            if buy is not None:
                summary["main_value"] += main_part * buy
                summary["shop_value"] += shop_part * buy
                if sell:
                    summary["main_margin"] += main_part * (sell - buy)
                    summary["shop_margin"] += shop_part * (sell - buy)
            if main_part > 0:
                summary["main_items"] += 1
            if shop_part > 0:
                summary["shop_items"] += 1
            if buy is not None:
                summary["stock_value"] += stock * buy
            if sell:
                summary["retail_value"] += stock * sell
            if buy is not None and sell:
                summary["potential_margin"] += stock * (sell - buy)
        if status == "low":
            summary["low_count"] += 1
        if status == "out":
            summary["out_count"] += 1
        if dead:
            summary["dead_count"] += 1
            if buy is not None:
                summary["dead_value"] += stock * buy
        if reorder > 0:
            summary["reorder_count"] += 1
    for k in ("stock_value", "retail_value", "potential_margin", "dead_value",
              "main_value", "shop_value", "main_margin", "shop_margin"):
        summary[k] = round(summary[k])
    return {"products": items, "summary": summary}


# ---------- Стоимость товара по местам и остатки поставщика ----------
# Всё по цене закупки (сколько денег вложено в товар). Отрицательный остаток
# считается нулём. Магазин — часть общего остатка точки (stock_qty), поэтому
# основной склад = всего − магазин. У товара филиала без своей цены закупки
# берётся цена главной точки (тот же тип и название) — как в единой цене сети.

def _store_on_shop(shop) -> bool:
    return bool(shop and shop.get("warehouse_enabled") and shop.get("store_enabled"))


def _split_head_qty(p, store_on: bool):
    total = max(p.get("stock_qty") or 0, 0)
    shop_part = min(max(p.get("shop_qty") or 0, 0), total) if store_on else 0
    return total - shop_part, shop_part


def _value_acc() -> dict:
    return {"value": 0, "retail": 0, "margin": 0, "items": 0, "missing": 0}


def _value_add(acc: dict, qty, buy, sell):
    if not qty or qty <= 0:
        return
    acc["items"] += 1
    if buy is None:
        acc["missing"] += 1
    else:
        acc["value"] += qty * buy
    if sell:
        acc["retail"] += qty * sell
        if buy is not None:
            acc["margin"] += qty * (sell - buy)


def _value_round(acc: dict) -> dict:
    for k in ("value", "retail", "margin"):
        acc[k] = round(acc[k])
    return acc


def _network_branches(head_id: int) -> list:
    """Филиалы со складом (или с товаром на остатке, если склад выключили)."""
    out = []
    for b in get_branches(head_id):
        products = list_products(b["id"])
        if b.get("warehouse_enabled") or any((p.get("stock_qty") or 0) > 0 for p in products):
            out.append((b, products))
    return out


def stock_value_breakdown(shop_id: int) -> dict:
    """«Где сколько денег в товаре»: основной склад, магазин, каждый филиал и
    итог по всей сети — по цене закупки. Для главной / самостоятельной точки."""
    shop = get_shop(shop_id) or {}
    store_on = _store_on_shop(shop)
    head_products = list_products(shop_id)
    head_price = {_norm_product_key(p): p.get("purchase_price") for p in head_products
                  if p.get("purchase_price") is not None}
    main, store = _value_acc(), _value_acc()
    for p in head_products:
        m, s = _split_head_qty(p, store_on)
        _value_add(main, m, p.get("purchase_price"), p.get("sell_price"))
        _value_add(store, s, p.get("purchase_price"), p.get("sell_price"))
    name = shop.get("shop_name") or shop.get("username") or ""
    locations = [{"kind": "main", "id": shop_id, "name": name, **_value_round(main)}]
    if store_on:
        locations.append({"kind": "store", "id": shop_id, "name": name, **_value_round(store)})
    for b, products in _network_branches(shop_id):
        acc = _value_acc()
        for p in products:
            buy = p.get("purchase_price")
            if buy is None:
                buy = head_price.get(_norm_product_key(p))
            _value_add(acc, max(p.get("stock_qty") or 0, 0), buy, p.get("sell_price"))
        locations.append({"kind": "branch", "id": b["id"], "name": b.get("shop_name") or b["username"],
                          **_value_round(acc)})
    total = {k: sum(loc[k] for loc in locations) for k in ("value", "retail", "margin", "missing")}
    return {"locations": locations, "total": total, "store_on": store_on,
            "has_branches": any(loc["kind"] == "branch" for loc in locations)}


def supplier_stock(shop_id: int, supplier_id: int = None) -> dict:
    """Остатки товаров поставщика — по всем местам сети.

    supplier_id задан → подробно: каждый товар (основной склад / магазин /
    филиалы), стоимость по цене закупки. supplier_id=None → только итоги по
    каждому поставщику {sid: {...}} для списка поставщиков.
    Товар филиала относится к поставщику, если у главной точки такой же товар
    (тип + название) закреплён за этим поставщиком."""
    shop = get_shop(shop_id) or {}
    store_on = _store_on_shop(shop)
    head_products = [p for p in list_products(shop_id)
                     if p.get("supplier_id") and (supplier_id is None or p["supplier_id"] == supplier_id)]
    by_key = {}
    items = {}
    for p in head_products:
        m, s = _split_head_qty(p, store_on)
        buy = p.get("purchase_price")
        it = {"product_id": p["id"], "supplier_id": p["supplier_id"], "name": p["name"],
              "category": p["category"], "unit": p["unit"], "purchase_price": buy,
              "sell_price": p.get("sell_price"), "main": round(m, 3), "store": round(s, 3),
              "branch_qty": 0, "branches": [], "value": (m + s) * buy if buy is not None else 0,
              "missing": buy is None and (m + s) > 0, "branch_value": 0,
              "main_value": m * buy if buy is not None else 0, "store_value": s * buy if buy is not None else 0}
        items[p["id"]] = it
        by_key.setdefault(_norm_product_key(p), it)
    if items:
        for b, products in _network_branches(shop_id):
            bname = b.get("shop_name") or b["username"]
            for p in products:
                it = by_key.get(_norm_product_key(p))
                q = max(p.get("stock_qty") or 0, 0)
                if not it or q <= 0:
                    continue
                buy = p.get("purchase_price")
                if buy is None:
                    buy = it["purchase_price"]
                it["branch_qty"] = round(it["branch_qty"] + q, 3)
                it["branches"].append({"id": b["id"], "name": bname, "qty": round(q, 3)})
                if buy is None:
                    it["missing"] = True
                else:
                    it["value"] += q * buy
                    it["branch_value"] += q * buy
    for it in items.values():
        it["total"] = round(it["main"] + it["store"] + it["branch_qty"], 3)
        for k in ("value", "branch_value", "main_value", "store_value"):
            it[k] = round(it[k])

    def totals(lst):
        return {"value": sum(i["value"] for i in lst),
                "main_value": sum(i["main_value"] for i in lst),
                "store_value": sum(i["store_value"] for i in lst),
                "branch_value": sum(i["branch_value"] for i in lst),
                "items": len(lst), "in_stock": sum(1 for i in lst if i["total"] > 0),
                "missing": sum(1 for i in lst if i["missing"])}

    if supplier_id is None:
        grouped = {}
        for it in items.values():
            grouped.setdefault(it["supplier_id"], []).append(it)
        return {sid: totals(lst) for sid, lst in grouped.items()}
    lst = sorted(items.values(), key=lambda i: (i["total"] <= 0, i["category"], -i["value"], i["name"].upper()))
    return {"items": lst, "totals": totals(lst), "store_on": store_on,
            "has_branches": any(i["branches"] for i in lst) or bool(get_branches(shop_id))}


def _norm_product_key(p) -> tuple:
    return (p["category"], " ".join((p["name"] or "").upper().split()))


def get_network_stock_matrix(parent_shop_id: int) -> dict:
    """Остатки всех складов сети в одной таблице: строка — товар (одинаковое
    название и тип считаются одним товаром), колонка — точка."""
    shops = [s for s in network_shops(parent_shop_id)
             if (get_shop(s["id"]) or {}).get("warehouse_enabled")]
    rows = {}
    for shop in shops:
        ov = get_warehouse_overview(shop["id"])
        for p in ov["products"]:
            key = _norm_product_key(p)
            row = rows.setdefault(key, {"category": p["category"], "name": p["name"], "unit": p["unit"], "cells": {}})
            row["cells"][str(shop["id"])] = {"product_id": p["id"], "qty": p["stock_qty"], "status": p["status"],
                                             "days_left": p["days_left"]}
    out = sorted(rows.values(), key=lambda r: (r["category"], r["name"].upper()))
    return {"shops": shops, "rows": out}


def _in_network(parent_shop_id: int, shop_id: int) -> bool:
    return shop_id == parent_shop_id or is_branch_of(shop_id, parent_shop_id)


@_serialized
def transfer_stock(parent_shop_id: int, from_shop_id: int, product_id: int, to_shop_id: int,
                   quantity: float) -> dict:
    """Перемещение товара между складами сети (главный ↔ филиал, филиал ↔ филиал).
    На складе-получателе ищем такой же товар (тот же тип и название); если его
    нет — заводим с теми же ценами. Списание и зачисление — одной транзакцией,
    чтобы остатки никогда не разъехались."""
    if from_shop_id == to_shop_id:
        return {"ok": False, "error": "same_shop"}
    if not (_in_network(parent_shop_id, from_shop_id) and _in_network(parent_shop_id, to_shop_id)):
        return {"ok": False, "error": "not_your_shop"}
    if not quantity or quantity <= 0:
        return {"ok": False, "error": "bad_qty"}
    src = get_product(product_id, from_shop_id)
    if not src:
        return {"ok": False, "error": "no_product"}
    if quantity > (src["stock_qty"] or 0):
        return {"ok": False, "error": "not_enough", "available": src["stock_qty"]}
    key = _norm_product_key(src)
    dst = next((p for p in list_products(to_shop_id) if _norm_product_key(p) == key), None)
    today = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        if not dst:
            cur = conn.execute("""
                INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price, is_active, dir)
                VALUES (?, ?, ?, ?, 0, ?, ?, 1, ?)
            """, (to_shop_id, src["category"], src["name"], src["unit"], src["sell_price"], src["purchase_price"],
                  dict(src).get("dir") or ""))
            dst_id = cur.lastrowid
            _copy_currency(conn, src, dst_id)
        else:
            dst_id = dst["id"]
            # как при пополнении: цена закупки товара = цена последней пришедшей
            # партии, а партия от главного приходит со своей ценой закупки
            if src.get("purchase_price") is not None:
                _copy_currency(conn, src, dst_id)
                conn.execute("UPDATE products SET purchase_price=? WHERE id=?", (src["purchase_price"], dst_id))
        conn.execute("UPDATE products SET stock_qty = stock_qty - ? WHERE id=?", (quantity, src["id"]))
        conn.execute("UPDATE products SET stock_qty = stock_qty + ? WHERE id=?", (quantity, dst_id))
        conn.execute("""
            INSERT INTO stock_transfers (parent_shop_id, from_shop_id, to_shop_id, from_product_id, to_product_id, quantity, transfer_date, actor)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (parent_shop_id, from_shop_id, to_shop_id, src["id"], dst_id, quantity, today, current_actor()))
        _attach_receipt(conn, parent_shop_id, from_shop_id, to_shop_id, [cur_tr_id(conn)])
        conn.commit()
    if dst and dst.get("purchase_price") is None and src.get("purchase_price") is not None:
        backfill_cost_price(to_shop_id, dst_id, src["purchase_price"])
    import prices
    prices.fill(to_shop_id, [] if dst else [dst_id])
    return {"ok": True, "to_product_id": dst_id}


@_serialized
def sync_network_purchase(shop_id: int, product_ids=None) -> int:
    """Одна цена закупки на всю сеть. Главный вписывает цену закупки один раз —
    у филиалов тот же товар (тот же тип и название) получает её автоматически.
    • точка — главный: его цена закупки (и валюта $/сумы) копируется во все
      филиалы, где есть такой же товар;
    • точка — филиал: товары без цены закупки берут цену у главного.
    product_ids — только эти товары точки (None — все). Прошлые продажи
    филиала, где цены не было, дозаполняются. Возвращает число изменённых."""
    shop = get_shop(shop_id)
    if not shop:
        return 0
    is_branch = shop.get("role") == "branch" and shop.get("parent_shop_id")
    head_id = shop["parent_shop_id"] if is_branch else shop_id
    ids = set(int(i) for i in product_ids) if product_ids is not None else None
    changed, backfills = 0, []
    with get_conn() as conn:
        def products(sid):
            rows = conn.execute("SELECT * FROM products WHERE shop_id=? AND is_active=1", (sid,)).fetchall()
            return [dict(r) for r in rows]

        def copy(src, dst, bid):
            nonlocal changed
            if src.get("purchase_price") is None:
                return
            same = (dst.get("purchase_price") == src["purchase_price"]
                    and (dst.get("purchase_currency") or "UZS") == (src.get("purchase_currency") or "UZS")
                    and dst.get("purchase_usd_cents") == src.get("purchase_usd_cents"))
            if same:
                return
            conn.execute("UPDATE products SET purchase_price=? WHERE id=?", (src["purchase_price"], dst["id"]))
            _copy_currency(conn, src, dst["id"])
            if dst.get("purchase_price") is None:
                backfills.append((bid, dst["id"], src["purchase_price"]))
            changed += 1

        if is_branch:
            head_by_key = {_norm_product_key(p): p for p in products(head_id)}
            for p in products(shop_id):
                if (ids is None or p["id"] in ids) and p.get("purchase_price") is None:
                    src = head_by_key.get(_norm_product_key(p))
                    if src:
                        copy(src, p, shop_id)
        else:
            own = [p for p in products(shop_id)
                   if (ids is None or p["id"] in ids) and p.get("purchase_price") is not None]
            if own:
                for b in conn.execute("SELECT id FROM shops WHERE parent_shop_id=?", (shop_id,)).fetchall():
                    br_by_key = {_norm_product_key(p): p for p in products(b["id"])}
                    for src in own:
                        dst = br_by_key.get(_norm_product_key(src))
                        if dst:
                            copy(src, dst, b["id"])
        conn.commit()
    for bid, pid, price in backfills:
        backfill_cost_price(bid, pid, price)
    return changed


def get_stock_movements(shop_id: int, limit: int = 60) -> list:
    """История движения склада точки: пополнения + перемещения (пришло/ушло)."""
    out = []
    for r in get_restock_history(shop_id, limit):
        out.append({"type": "restock", "date": r["restock_date"], "product_name": r["product_name"],
                    "unit": r["unit"], "quantity": r["quantity"], "purchase_price": r.get("purchase_price"),
                    "order_number": r.get("order_number"),
                    "sort": (r["restock_date"], r["created_at"] or "")})
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT t.*, p.name as product_name, p.unit,
                   sf.shop_name as from_name, sf.username as from_user,
                   st.shop_name as to_name, st.username as to_user
            FROM stock_transfers t
            JOIN products p ON p.id = CASE WHEN t.from_shop_id=? THEN t.from_product_id ELSE t.to_product_id END
            LEFT JOIN shops sf ON sf.id = t.from_shop_id
            LEFT JOIN shops st ON st.id = t.to_shop_id
            WHERE t.from_shop_id=? OR t.to_shop_id=?
            ORDER BY t.transfer_date DESC, t.id DESC LIMIT ?
        """, (shop_id, shop_id, shop_id, limit)).fetchall()
    for r in rows:
        outgoing = r["from_shop_id"] == shop_id
        out.append({"type": "transfer_out" if outgoing else "transfer_in", "date": r["transfer_date"],
                    "product_name": r["product_name"], "unit": r["unit"], "quantity": r["quantity"],
                    "other_shop": ((r["to_name"] or r["to_user"]) if outgoing else (r["from_name"] or r["from_user"])) or "—",
                    "batch": r["batch"] if "batch" in r.keys() else None,
                    "sort": (r["transfer_date"], r["created_at"] or "")})
    with get_conn() as conn:
        adj = conn.execute("""
            SELECT a.*, p.name as product_name, p.unit FROM stock_adjustments a
            JOIN products p ON p.id = a.product_id
            WHERE a.shop_id=? ORDER BY a.id DESC LIMIT ?
        """, (shop_id, limit)).fetchall()
    for r in adj:
        out.append({"type": "adjust", "date": r["adjust_date"], "product_name": r["product_name"],
                    "unit": r["unit"], "quantity": abs(r["new_qty"] - r["old_qty"]),
                    "delta": r["new_qty"] - r["old_qty"], "old_qty": r["old_qty"], "new_qty": r["new_qty"],
                    "reason": r["reason"], "sort": (r["adjust_date"], r["created_at"] or "")})
    with get_conn() as conn:
        mv = conn.execute("""
            SELECT m.*, p.name as product_name, p.unit FROM store_moves m
            JOIN products p ON p.id = m.product_id
            WHERE m.shop_id=? ORDER BY m.id DESC LIMIT ?
        """, (shop_id, limit)).fetchall()
    for r in mv:
        out.append({"type": "to_store" if r["quantity"] > 0 else "from_store", "date": r["move_date"],
                    "product_name": r["product_name"], "unit": r["unit"], "quantity": abs(r["quantity"]),
                    "batch": r["batch"], "sort": (r["move_date"], r["created_at"] or "")})
    out.sort(key=lambda x: x["sort"], reverse=True)
    for x in out:
        x.pop("sort", None)
    return out[:limit]



# ---------- Управление филиалами (изменение и удаление) ----------

@_serialized
def update_branch_details(branch_id: int, shop_name: str, username: str, phone=None, address=None,
                          hours=None, lat=None, lon=None, notify_telegram_id=None) -> bool:
    """Меняет всё, что задаётся при создании филиала: название, логин,
    телефон, адрес, часы, локацию, Telegram для уведомлений."""
    with get_conn() as conn:
        cur = conn.execute("""
            UPDATE shops SET shop_name=?, username=?, phone=?, address=?, hours=?, lat=?, lon=?, notify_telegram_id=?
            WHERE id=? AND role='branch'
        """, (shop_name, username, phone, address, hours, lat, lon, notify_telegram_id, branch_id))
        conn.commit()
        return cur.rowcount > 0


def update_shop_contacts(shop_id: int, phone=None, address=None, hours=None, lat=None, lon=None,
                         offer_pct: int = 0) -> bool:
    """Контакты, которые клиент видит в боте («О пункте»): телефон, адрес,
    часы, локация — и скидка на расходник, который советует табло у входа.
    Меняет сама точка (или главная — у своего филиала) в разделе «Моя точка»;
    права проверяются в webapp.py."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE shops SET phone=?, address=?, hours=?, lat=?, lon=?, offer_pct=? "
            "WHERE id=? AND role IN ('shop', 'branch')",
            (phone, address, hours, lat, lon, offer_pct, shop_id))
        conn.commit()
        return cur.rowcount > 0


def branch_data_counts(branch_id: int) -> dict:
    """Что пропадёт вместе с филиалом — показываем перед удалением."""
    with get_conn() as conn:
        one = lambda q: conn.execute(q, (branch_id,)).fetchone()[0]
        return {
            "clients": one("SELECT COUNT(*) FROM clients WHERE shop_id=?"),
            "cars": one("SELECT COUNT(*) FROM cars WHERE shop_id=?"),
            "services": one("SELECT COUNT(*) FROM oil_changes oc JOIN cars c ON c.id = oc.car_id WHERE c.shop_id=?"),
            "products": one("SELECT COUNT(*) FROM products WHERE shop_id=? AND is_active=1"),
            "debts": one("SELECT COUNT(*) FROM installment_plans WHERE shop_id=?"),
            "employees": one("SELECT COUNT(*) FROM shop_users WHERE shop_id=?"),
        }


@_serialized
def delete_branch_with_data(branch_id: int) -> bool:
    """Полностью удаляет филиал и все его данные одной транзакцией: либо
    удаляется всё, либо (при любой ошибке) ничего. Перемещения товара между
    складами остаются в истории других точек."""
    shop = get_shop(branch_id)
    if not shop or shop.get("role") != "branch":
        return False
    with get_conn() as conn:
        try:
            car_ids = "SELECT id FROM cars WHERE shop_id=?"
            conn.execute("DELETE FROM installment_payments WHERE plan_id IN (SELECT id FROM installment_plans WHERE shop_id=?)", (branch_id,))
            conn.execute("DELETE FROM installment_plans WHERE shop_id=?", (branch_id,))
            conn.execute(f"DELETE FROM oil_changes WHERE car_id IN ({car_ids})", (branch_id,))
            conn.execute("DELETE FROM cars WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM clients WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM stock_restocks WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM stock_adjustments WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM products WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM expense_entries WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM recurring_expenses WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM broadcasts WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM shop_users WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM cash_handovers WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM day_closings WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM salary_ops WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM team_settings WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM team_terms WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM password_reset_codes WHERE shop_id=?", (branch_id,))
            # раньше эти данные филиала оставались в базе после удаления
            conn.execute("DELETE FROM store_moves WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM stock_request_lines WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM stock_requests WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM supplier_order_lines WHERE order_id IN "
                         "(SELECT id FROM supplier_orders WHERE shop_id=?)", (branch_id,))
            conn.execute("DELETE FROM supplier_orders WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM supplier_payments WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM supplier_return_lines WHERE return_id IN "
                         "(SELECT id FROM supplier_returns WHERE shop_id=?)", (branch_id,))
            conn.execute("DELETE FROM supplier_returns WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM supplier_plan WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM suppliers WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM add_request_tokens WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM course_progress WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM usd_rate_history WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM stock_revision_lines WHERE revision_id IN "
                         "(SELECT id FROM stock_revisions WHERE shop_id=?)", (branch_id,))
            conn.execute("DELETE FROM home_layouts WHERE owner_key LIKE ?", (f"{branch_id}:%",))
            # всё остальное, что привязано к филиалу (очередь машин с телефонами,
            # обзвон, журнал сообщений, отзывы, отработка, ревизии и новые таблицы)
            for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                         "AND name NOT IN ('shops', 'sub_payments')").fetchall():
                if "shop_id" in {c[1] for c in conn.execute(f"PRAGMA table_info({table})").fetchall()}:
                    conn.execute(f"DELETE FROM {table} WHERE shop_id=?", (branch_id,))
            conn.execute("DELETE FROM shops WHERE id=? AND role='branch'", (branch_id,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return True



# ---------- Массовые операции склада: каталог, накладная, план отправки, импорт ----------

def _norm_key(category: str, name: str) -> tuple:
    return (category, " ".join((name or "").upper().split()))


@_serialized
def copy_catalog_to_branch(parent_shop_id: int, branch_id: int, categories=None) -> dict:
    """Все товары главного (или только выбранные типы) появляются на складе
    филиала с остатком 0 и теми же ценами. Товар физически не двигается.
    Уже существующие у филиала товары (тот же тип + название) пропускаем."""
    if not is_branch_of(branch_id, parent_shop_id):
        return {"ok": False, "error": "not_your_shop"}
    have = {_norm_key(p["category"], p["name"]) for p in list_products(branch_id)}
    created = skipped = 0
    with get_conn() as conn:
        for p in list_products(parent_shop_id):
            if categories and p["category"] not in categories:
                continue
            key = _norm_key(p["category"], p["name"])
            if key in have:
                skipped += 1
                continue
            conn.execute("""
                INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price, is_active, dir)
                VALUES (?, ?, ?, ?, 0, ?, ?, 1, ?)
            """, (branch_id, p["category"], p["name"], p["unit"], p["sell_price"], p["purchase_price"], dict(p).get("dir") or ""))
            _copy_currency(conn, p, conn.execute("SELECT last_insert_rowid()").fetchone()[0])
            have.add(key)
            created += 1
        conn.commit()
    # уже бывшие у филиала товары без цены закупки — берут цену главного
    sync_network_purchase(branch_id)
    import prices
    prices.fill(branch_id)
    return {"ok": True, "created": created, "skipped": skipped}


def spare_qty(p: dict, store_on: bool = False) -> float:
    """Сколько товара точка может отдать, не оставив себя без товара: остаток
    минус её собственные продажи на WH_COVER_DAYS дней. Если включён «Склад
    магазина», отдаём только с основного склада. p — из get_warehouse_overview."""
    have = p.get("main_qty") if store_on else p.get("stock_qty")
    return max(0.0, max(have or 0, 0) - math.ceil((p.get("per_day") or 0) * WH_COVER_DAYS))


def get_ship_plan(parent_shop_id: int, from_shop_id: int, to_shop_id: int, keep_reserve: bool = False) -> dict:
    """Для окна «Отправить товары»: все товары склада-отправителя с остатком,
    сколько такого товара у получателя, скорость его продаж там и сколько
    предложить отправить, чтобы получателю хватило ~на месяц (не больше остатка
    отправителя). keep_reserve (новый «Склад») — предлагаем только лишнее у отправителя (сверх его собственных продаж на месяц) — иначе
    «Заполнить по потребности» забирало у него весь товар. Вручную можно
    отправить и больше, до полного остатка."""
    if not (_in_network(parent_shop_id, from_shop_id) and _in_network(parent_shop_id, to_shop_id)):
        return {"ok": False, "error": "not_your_shop"}
    dst = {_norm_key(p["category"], p["name"]): p for p in get_warehouse_overview(to_shop_id)["products"]}
    store_on = _store_on_shop(get_shop(from_shop_id))
    rows = []
    for p in get_warehouse_overview(from_shop_id)["products"]:
        d = dst.get(_norm_key(p["category"], p["name"]))
        need = 0
        if d:
            need = d["reorder_qty"] or 0
            if not need and d["status"] == "out" and not d["per_day"]:
                need = 0
        suggested = (math.floor(min(need, spare_qty(p, store_on))) if keep_reserve
                     else min(need, max(0, p["stock_qty"] or 0)))
        rows.append({
            "id": p["id"], "name": p["name"], "category": p["category"], "unit": p["unit"],
            "stock": p["stock_qty"] or 0, "sell_price": p["sell_price"],
            "to_qty": d["stock_qty"] if d else None, "to_per_day": d["per_day"] if d else 0,
            "to_status": d["status"] if d else None, "suggested": suggested,
        })
    rows.sort(key=lambda r: (-r["suggested"], r["category"], r["name"].upper()))
    return {"ok": True, "rows": rows}


@_serialized
def bulk_transfer(parent_shop_id: int, from_shop_id: int, to_shop_id: int, lines: list) -> dict:
    """Накладная: много товаров одним действием и ОДНОЙ транзакцией — либо
    уходит всё, либо (если чего-то не хватает) ничего, с понятным списком
    проблем. Каждая строка пишется в историю с общим номером накладной."""
    if from_shop_id == to_shop_id:
        return {"ok": False, "error": "same_shop"}
    if not (_in_network(parent_shop_id, from_shop_id) and _in_network(parent_shop_id, to_shop_id)):
        return {"ok": False, "error": "not_your_shop"}
    qty_by_pid = {}
    for ln in lines or []:
        try:
            pid, q = int(ln["product_id"]), float(ln["quantity"])
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": "bad_request"}
        if q > 0:
            qty_by_pid[pid] = qty_by_pid.get(pid, 0) + q
    if not qty_by_pid:
        return {"ok": False, "error": "empty"}
    src_products = {p["id"]: p for p in list_products(from_shop_id)}
    problems = []
    for pid, q in qty_by_pid.items():
        p = src_products.get(pid)
        if not p:
            problems.append({"product_id": pid, "error": "no_product"})
        elif q > (p["stock_qty"] or 0) + 1e-9:
            problems.append({"product_id": pid, "name": p["name"], "error": "not_enough", "available": p["stock_qty"]})
    if problems:
        return {"ok": False, "error": "problems", "problems": problems}

    today = datetime.now().strftime("%Y-%m-%d")
    batch = datetime.now().strftime("%y%m%d-%H%M%S")
    with get_conn() as conn:
        try:
            backfills = _transfer_lines(conn, parent_shop_id, from_shop_id, to_shop_id,
                                        qty_by_pid, src_products, today, batch)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    for dst_id, price in backfills:
        backfill_cost_price(to_shop_id, dst_id, price)
    import prices
    prices.fill(to_shop_id)
    return {"ok": True, "batch": batch, "lines": len(qty_by_pid)}


def _transfer_lines(conn, parent_shop_id: int, from_shop_id: int, to_shop_id: int,
                    qty_by_pid: dict, src_products: dict, today: str, batch: str) -> list:
    """Внутри уже открытой транзакции: переносит товары {product_id: qty} со
    склада from на склад to (на получателе товар ищется по типу+названию или
    заводится). Остатки отправителя должны быть проверены заранее. Возвращает
    список (товар получателя, цена) для дозаполнения прошлых продаж."""
    dst_rows = conn.execute("SELECT * FROM products WHERE shop_id=? AND is_active=1", (to_shop_id,)).fetchall()
    dst_by_key = {_norm_key(r["category"], r["name"]): dict(r) for r in dst_rows}
    backfills = []
    tr_ids = []
    # новый для получателя товар заводим по цене продажи главной, а не того
    # филиала, откуда он едет (там может быть «своя цена»)
    head_sell = {_norm_key(r["category"], r["name"]): r["sell_price"] for r in conn.execute(
        "SELECT category, name, sell_price FROM products WHERE shop_id=? AND is_active=1 AND sell_price IS NOT NULL",
        (parent_shop_id,)).fetchall()}
    for pid, q in qty_by_pid.items():
        src = src_products[pid]
        key = _norm_key(src["category"], src["name"])
        dst = dst_by_key.get(key)
        if not dst:
            cur = conn.execute("""
                INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price, is_active, dir)
                VALUES (?, ?, ?, ?, 0, ?, ?, 1, ?)
            """, (to_shop_id, src["category"], src["name"], src["unit"], head_sell.get(key, src["sell_price"]),
                  src["purchase_price"], dict(src).get("dir") or ""))
            _copy_currency(conn, dict(src), cur.lastrowid)
            dst = {"id": cur.lastrowid, "purchase_price": src["purchase_price"], "_new": True}
            dst_by_key[key] = dst
        else:
            if dst.get("purchase_price") is None and src.get("purchase_price") is not None and not dst.get("_new"):
                backfills.append((dst["id"], src["purchase_price"]))
            if src.get("purchase_price") is not None:
                _copy_currency(conn, dict(src), dst["id"])
                conn.execute("UPDATE products SET purchase_price=? WHERE id=?", (src["purchase_price"], dst["id"]))
                dst["purchase_price"] = src["purchase_price"]
        conn.execute("UPDATE products SET stock_qty = stock_qty - ? WHERE id=?", (q, pid))
        conn.execute("UPDATE products SET stock_qty = stock_qty + ? WHERE id=?", (q, dst["id"]))
        conn.execute("""
            INSERT INTO stock_transfers (parent_shop_id, from_shop_id, to_shop_id, from_product_id, to_product_id, quantity, transfer_date, batch, actor)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (parent_shop_id, from_shop_id, to_shop_id, pid, dst["id"], q, today, batch, current_actor()))
        tr_ids.append(cur_tr_id(conn))
    _attach_receipt(conn, parent_shop_id, from_shop_id, to_shop_id, tr_ids, batch)
    return backfills


@_serialized
def multi_transfer(parent_shop_id: int, moves: list, request_id: int = None) -> dict:
    """Сразу несколько рейсов («Главный → Чиланзар», «Юнусабад → Сергели») одной
    транзакцией: либо уходит всё, либо ничего. moves: [{from_shop_id,
    to_shop_id, lines: [{product_id, quantity}]}]. На каждую точку-получателя —
    своя приёмка («Принял»). request_id — заявка филиала, которую закрывает эта
    отправка: второй раз по той же заявке товар не уйдёт."""
    routes = {}
    for m in moves if isinstance(moves, list) else []:
        try:
            src, dst = int(m["from_shop_id"]), int(m["to_shop_id"])
            for ln in m.get("lines") or []:
                pid, q = int(ln["product_id"]), round(float(ln["quantity"]), 3)
                if not math.isfinite(q):
                    raise ValueError
                if q > 0:
                    r = routes.setdefault((src, dst), {})
                    r[pid] = r.get(pid, 0) + q
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            return {"ok": False, "error": "bad_request"}
    if not routes:
        return {"ok": False, "error": "empty"}
    for src, dst in routes:
        if src == dst:
            return {"ok": False, "error": "same_shop"}
        if not (_in_network(parent_shop_id, src) and _in_network(parent_shop_id, dst)):
            return {"ok": False, "error": "not_your_shop"}
        if not (get_shop(dst) or {}).get("warehouse_enabled"):
            return {"ok": False, "error": "warehouse_off"}
    products = {src: {p["id"]: p for p in list_products(src)} for src in {s for s, _ in routes}}
    taken, problems = {}, []
    for (src, _), lines in routes.items():
        for pid, q in lines.items():
            taken[(src, pid)] = taken.get((src, pid), 0) + q
    for (src, pid), q in taken.items():
        p = products[src].get(pid)
        if not p:
            problems.append({"product_id": pid, "error": "no_product"})
        elif q > (p["stock_qty"] or 0) + 1e-9:
            problems.append({"product_id": pid, "name": p["name"], "error": "not_enough", "available": p["stock_qty"]})
    if problems:
        return {"ok": False, "error": "problems", "problems": problems}
    now = datetime.now()
    today, stamp = now.strftime("%Y-%m-%d"), now.strftime("%y%m%d-%H%M%S")
    backfills, sent = [], 0
    with get_conn() as conn:
        try:
            if request_id is not None:
                req = conn.execute("SELECT * FROM stock_requests WHERE id=? AND parent_shop_id=? AND status='new'",
                                   (request_id, parent_shop_id)).fetchone()
                if not req:
                    return {"ok": False, "error": "request_closed"}
                if any(dst != req["shop_id"] for _, dst in routes):
                    return {"ok": False, "error": "bad_request"}
                closed = conn.execute("UPDATE stock_requests SET status='done', closed_at=?, closed_by=? "
                                      "WHERE id=? AND status='new'",
                                      (now.strftime("%Y-%m-%d %H:%M:%S"), current_actor(), request_id))
                if closed.rowcount != 1:
                    conn.rollback()
                    return {"ok": False, "error": "request_closed"}
                by_key = {}
                for (src, _), lines in routes.items():
                    for pid, q in lines.items():
                        k = _norm_product_key(products[src][pid])
                        by_key[k] = by_key.get(k, 0) + q
                for ln in conn.execute("SELECT * FROM stock_request_lines WHERE request_id=?", (request_id,)).fetchall():
                    conn.execute("UPDATE stock_request_lines SET sent_qty=? WHERE id=?",
                                 (by_key.get(_norm_product_key(ln), 0), ln["id"]))
            for i, ((src, dst), lines) in enumerate(routes.items(), 1):
                batch = stamp if len(routes) == 1 else f"{stamp}-{i}"
                backfills += [(dst, pid, price) for pid, price in
                              _transfer_lines(conn, parent_shop_id, src, dst, lines, products[src], today, batch)]
                sent += len(lines)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    for dst, pid, price in backfills:
        backfill_cost_price(dst, pid, price)
    return {"ok": True, "lines": sent, "routes": len(routes)}


# --- импорт склада из Excel ---

IMPORT_UNITS = {"л": "l", "l": "l", "литр": "l", "litr": "l", "шт": "pc", "pc": "pc", "dona": "pc", "штук": "pc"}


def parse_import_rows(raw_rows: list, category_names: dict) -> list:
    """Проверяет строки из Excel: тип (по названию на русском/узбекском или
    по ключу), название, единица, цены, количество. Ничего не пишет — только
    возвращает, что будет сделано с каждой строкой, для предпросмотра."""
    out = []
    for i, r in enumerate(raw_rows, start=2):
        cat_raw = str(r.get("category") or "").strip()
        name = " ".join(str(r.get("name") or "").split())
        if not cat_raw and not name:
            continue
        row = {"row": i, "category_raw": cat_raw, "name": name, "errors": []}
        cat = category_names.get(cat_raw.lower())
        if not cat:
            row["errors"].append("type")
        if not name:
            row["errors"].append("name")
        unit_raw = str(r.get("unit") or "").strip().lower().rstrip(".")
        unit = IMPORT_UNITS.get(unit_raw) if unit_raw else (("l" if cat.startswith("fluid_") else "pc") if cat else None)
        if unit_raw and not unit:
            row["errors"].append("unit")

        def num(v, field, integer=True):
            if v in (None, ""):
                return None
            try:
                txt = re.sub(r"\s", "", str(v))   # и обычные, и неразрывные пробелы из Excel
                if integer and isinstance(v, str) and re.fullmatch(r"\d{1,3}([.,]\d{3})+", txt):
                    txt = re.sub(r"[.,]", "", txt)   # цена текстом «55.000» — это 55 тысяч, а не 55 сум
                x = float(txt.replace(",", "."))
                if not 0 <= x < 10 ** 12:
                    raise ValueError
                return int(round(x)) if integer else x
            except ValueError:
                row["errors"].append(field)
                return None
        qty = num(r.get("quantity"), "quantity", integer=False) or 0
        # тара: «канистра 4 л × 100 шт» → 400 л. Если в Excel формула не
        # пересчиталась (файл не открывали в Excel) — считаем сами
        pack = num(r.get("pack_size"), "quantity", integer=False)
        packs = num(r.get("packs"), "quantity", integer=False)
        if pack and packs:
            qty = round(pack * packs, 3)
            row.update({"pack_size": pack, "packs": packs})
        row.update({"category": cat, "unit": unit,
                    "sell_price": num(r.get("sell_price"), "sell_price"),
                    "purchase_price": num(r.get("purchase_price"), "purchase_price"),
                    "quantity": qty})
        out.append(row)
    return out


@_serialized
def apply_import(shop_id: int, rows: list, allow_purchase: bool) -> dict:
    """Новые товары — создаются с остатком из файла. Уже существующие (тот
    же тип + название) — количество приходит как пополнение (с ценой
    закупки партии, если она есть), цена продажи обновляется, если указана."""
    existing = {_norm_key(p["category"], p["name"]): p for p in list_products(shop_id)}
    created = restocked = updated = 0
    import prices
    may_price = prices.may_edit(shop_id)   # филиалу без разрешения цена из файла не меняет прежнюю
    new_ids, new_prices = [], {}
    today = datetime.now().strftime("%Y-%m-%d")
    backfills = []
    with get_conn() as conn:
        try:
            for r in rows:
                if r.get("errors"):
                    continue
                buy = r.get("purchase_price") if allow_purchase else None
                key = _norm_key(r["category"], r["name"])
                p = existing.get(key)
                if not p:
                    cur = conn.execute("""
                        INSERT INTO products (shop_id, category, name, unit, stock_qty, sell_price, purchase_price, is_active)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                    """, (shop_id, r["category"], r["name"], r["unit"], r["quantity"] or 0, r.get("sell_price"), buy))
                    existing[key] = {"id": cur.lastrowid, "purchase_price": buy, "category": r["category"], "name": r["name"]}
                    if r["quantity"]:
                        conn.execute("""
                            INSERT INTO stock_restocks (product_id, shop_id, quantity, purchase_price, restock_date, actor)
                            VALUES (?, ?, ?, ?, ?, ?)
                        """, (cur.lastrowid, shop_id, r["quantity"], buy, today, current_actor()))
                    new_ids.append(cur.lastrowid)
                    created += 1
                    continue
                if may_price and r.get("sell_price") is not None and r["sell_price"] != p.get("sell_price"):
                    new_prices[p["id"]] = r["sell_price"]
                    updated += 1
                if buy is not None:
                    if p.get("purchase_price") is None:
                        backfills.append((p["id"], buy))
                    conn.execute("UPDATE products SET purchase_price=? WHERE id=?", (buy, p["id"]))
                if r["quantity"]:
                    conn.execute("UPDATE products SET stock_qty = stock_qty + ? WHERE id=?", (r["quantity"], p["id"]))
                    conn.execute("""
                        INSERT INTO stock_restocks (product_id, shop_id, quantity, purchase_price, restock_date, actor)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (p["id"], shop_id, r["quantity"], buy, today, current_actor()))
                    restocked += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    for pid, price in backfills:
        backfill_cost_price(shop_id, pid, price)
    sync_network_purchase(shop_id)
    prices.change(shop_id, list(new_prices.items()), "excel")
    prices.fill(shop_id, new_ids)
    return {"ok": True, "created": created, "restocked": restocked, "updated": updated}


# ---------- Поставщики и заказы поставщику ----------
# Заказывает только главная (или самостоятельная) точка. Заказ проходит путь
# черновик → отправлен → получен (товар лёг на склад главной с ценами закупки)
# → раздан (по филиалам, перемещениями). У самостоятельной точки «получен»
# сразу становится последним шагом. Поставщик необязателен: заказ без
# поставщика — это просто список покупок (например, поездка на рынок).

ORDER_OPEN_STATUSES = ("draft", "sent")


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean_text(v, limit=200):
    v = " ".join(str(v or "").split())
    return v[:limit] or None


def list_suppliers(shop_id: int, archived: bool = False) -> list:
    """Поставщики точки с долгом. archived=True — поставщики из архива
    (удалённые): их история не пропадает, их можно вернуть."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT s.*, (SELECT COUNT(*) FROM products p
                         WHERE p.shop_id=s.shop_id AND p.supplier_id=s.id AND p.is_active=1) AS product_count
            FROM suppliers s WHERE s.shop_id=? AND s.is_active=? ORDER BY s.name COLLATE NOCASE
        """, (shop_id, 0 if archived else 1)).fetchall()
        out = [dict(r) for r in rows]
        for sup in out:
            entries = _supplier_charges(conn, shop_id, sup["id"])
            d = supplier_debt(shop_id, sup["id"], sup.get("pay_days"), entries)
            sup["balance"], sup["overdue"] = d["balance"], d["overdue"]
            sup["next_due"], sup["oldest_overdue"] = d["next_due"], d["oldest_overdue"]
            sup["cur"], sup["cur_balance"], sup["has_plan"] = d["cur"], d["cur_balance"], bool(d["plan"])
        return out


def get_supplier(shop_id: int, supplier_id: int, include_archived: bool = False):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM suppliers WHERE id=? AND shop_id=?" + ("" if include_archived else " AND is_active=1"),
                           (supplier_id, shop_id)).fetchone()
        return dict(row) if row else None


def shop_usd_rate(shop_id: int):
    """Курс доллара точки (как на «Складе»); у филиала без своего — курс главной."""
    with get_conn() as conn:
        r = conn.execute("SELECT usd_rate, parent_shop_id FROM shops WHERE id=?", (shop_id,)).fetchone()
        if not r:
            return None
        # единый курс сети: у филиала действует курс главной точки
        if r["parent_shop_id"]:
            p = conn.execute("SELECT usd_rate FROM shops WHERE id=?", (r["parent_shop_id"],)).fetchone()
            if p and p["usd_rate"]:
                return p["usd_rate"]
        return r["usd_rate"] or None


def _supplier_fields(data: dict) -> dict:
    tg = _clean_text(data.get("telegram"), 64)
    if tg:
        tg = tg.replace("https://", "").replace("http://", "").replace("t.me/", "").lstrip("@").strip("/")
    try:
        pay_days = int(float(data.get("pay_days"))) if data.get("pay_days") not in (None, "") else None
    except (TypeError, ValueError):
        pay_days = None
    if pay_days is not None and not (0 <= pay_days <= 365):
        pay_days = None
    return {"name": _clean_text(data.get("name"), 80), "phone": _clean_text(data.get("phone"), 40),
            "telegram": tg or None, "contact": _clean_text(data.get("contact"), 80),
            "delivery_days": _clean_text(data.get("delivery_days"), 80), "note": _clean_text(data.get("note"), 300),
            "pay_days": pay_days}


@_serialized
def save_supplier(shop_id: int, data: dict, supplier_id: int = None):
    """Создать (supplier_id=None) или изменить поставщика. Возвращает (ok, error, id)."""
    f = _supplier_fields(data)
    if not f["name"]:
        return False, "empty_name", None
    for s in list_suppliers(shop_id):
        if s["id"] != supplier_id and s["name"].upper() == f["name"].upper():
            return False, "duplicate", None
    with get_conn() as conn:
        if supplier_id:
            cur = conn.execute("""
                UPDATE suppliers SET name=?, phone=?, telegram=?, contact=?, delivery_days=?, note=?, pay_days=?
                WHERE id=? AND shop_id=? AND is_active=1
            """, (*f.values(), supplier_id, shop_id))
            if cur.rowcount == 0:
                return False, "not_found", None
        else:
            cur = conn.execute("""
                INSERT INTO suppliers (shop_id, name, phone, telegram, contact, delivery_days, note, pay_days)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (shop_id, *f.values()))
            supplier_id = cur.lastrowid
        conn.commit()
    return True, None, supplier_id


@_serialized
def supplier_link_token(shop_id: int, supplier_id: int):
    """Персональная ссылка для поставщика: он один раз нажимает «Start» в
    боте, и дальше заказы приходят ему от бота автоматически (Telegram не
    даёт боту писать человеку первым, пока тот сам не начал чат)."""
    with get_conn() as conn:
        row = conn.execute("SELECT link_token FROM suppliers WHERE id=? AND shop_id=? AND is_active=1",
                           (supplier_id, shop_id)).fetchone()
        if not row:
            return None
        if row["link_token"]:
            return row["link_token"]
        token = secrets.token_urlsafe(12)
        conn.execute("UPDATE suppliers SET link_token=? WHERE id=?", (token, supplier_id))
        conn.commit()
        return token


@_serialized
def link_supplier_by_token(telegram_id, token: str):
    """Поставщик перешёл по ссылке и нажал Start — запоминаем его чат."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM suppliers WHERE link_token=? AND is_active=1", (token,)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE suppliers SET tg_chat_id=? WHERE id=?", (str(telegram_id), row["id"]))
        conn.commit()
        sup = dict(row)
    sup["tg_chat_id"] = str(telegram_id)
    shop = get_shop(sup["shop_id"]) or {}
    sup["shop_name"] = shop.get("shop_name") or shop.get("username")
    sup["language"] = shop.get("language") or "ru"
    return sup


@_serialized
def unlink_supplier_telegram(shop_id: int, supplier_id: int) -> bool:
    """Отвязать чат и выдать новую ссылку (старая перестаёт работать)."""
    with get_conn() as conn:
        cur = conn.execute("UPDATE suppliers SET tg_chat_id=NULL, link_token=NULL WHERE id=? AND shop_id=?",
                           (supplier_id, shop_id))
        conn.commit()
        return cur.rowcount > 0


@_serialized
def delete_supplier(shop_id: int, supplier_id: int) -> bool:
    """«Удалить» = убрать в архив. Заказы, оплаты и история цен остаются
    навсегда; поставщика можно вернуть из архива."""
    with get_conn() as conn:
        cur = conn.execute("UPDATE suppliers SET is_active=0, archived_at=? WHERE id=? AND shop_id=? AND is_active=1",
                           (_now_str(), supplier_id, shop_id))
        conn.execute("UPDATE products SET supplier_id=NULL WHERE shop_id=? AND supplier_id=?", (shop_id, supplier_id))
        conn.commit()
        return cur.rowcount > 0


@_serialized
def restore_supplier(shop_id: int, supplier_id: int) -> dict:
    sup = get_supplier(shop_id, supplier_id, include_archived=True)
    if not sup or sup["is_active"]:
        return {"ok": False, "error": "not_found"}
    for s in list_suppliers(shop_id):
        if s["name"].upper() == sup["name"].upper():
            return {"ok": False, "error": "duplicate"}
    with get_conn() as conn:
        conn.execute("UPDATE suppliers SET is_active=1, archived_at=NULL WHERE id=? AND shop_id=?", (supplier_id, shop_id))
        conn.commit()
    return {"ok": True}


@_serialized
def assign_supplier_products(shop_id: int, supplier_id, product_ids: list) -> dict:
    """Набор товаров поставщика: отмеченные товары получают этого поставщика,
    снятые с отметки (были у него) — остаются без поставщика."""
    if not get_supplier(shop_id, supplier_id):
        return {"ok": False, "error": "not_found"}
    ids = set()
    for x in product_ids or []:
        try:
            ids.add(int(x))
        except (TypeError, ValueError):
            pass
    own = {p["id"] for p in list_products(shop_id)}
    ids &= own
    with get_conn() as conn:
        conn.execute("UPDATE products SET supplier_id=NULL WHERE shop_id=? AND supplier_id=?", (shop_id, supplier_id))
        for pid in ids:
            conn.execute("UPDATE products SET supplier_id=? WHERE id=? AND shop_id=?", (supplier_id, pid, shop_id))
        conn.commit()
    return {"ok": True, "count": len(ids)}


def order_network(shop_id: int) -> list:
    """Точки, на которые распределяется заказ: сама точка + филиалы со складом."""
    out = []
    for s in network_shops(shop_id):
        if s["is_head"] or (get_shop(s["id"]) or {}).get("warehouse_enabled"):
            out.append(s)
    return out


def suggest_order(shop_id: int, supplier_id=None) -> dict:
    """Черновик заказа: товары поставщика (или без поставщика) и сколько
    заказать — потребность самой точки + потребность её филиалов (по тем же
    правилам, что «Список закупки»: чтобы хватило примерно на месяц)."""
    shops = order_network(shop_id)
    head = {p["id"]: p for p in get_warehouse_overview(shop_id)["products"]}
    branch_maps = {}
    for s in shops:
        if not s["is_head"]:
            branch_maps[s["id"]] = {_norm_key(p["category"], p["name"]): p
                                    for p in get_warehouse_overview(s["id"])["products"]}
    lines = []
    for p in head.values():
        if (p.get("supplier_id") or None) != (supplier_id or None):
            continue
        alloc = {}
        if p["reorder_qty"] > 0:
            alloc[str(shop_id)] = p["reorder_qty"]
        key = _norm_key(p["category"], p["name"])
        for bid, bmap in branch_maps.items():
            bp = bmap.get(key)
            if bp and bp["reorder_qty"] > 0:
                alloc[str(bid)] = bp["reorder_qty"]
        total = sum(alloc.values())
        lines.append({"product_id": p["id"], "name": p["name"], "unit": p["unit"], "category": p["category"],
                      "purchase_price": p.get("purchase_price"), "stock_qty": p["stock_qty"],
                      "qty": total, "alloc": alloc})
    # сначала то, что пора заказать; остальные товары поставщика — ниже, с нулём
    lines.sort(key=lambda l: (l["qty"] <= 0, l["category"], l["name"].upper()))
    return {"ok": True, "lines": lines, "shops": shops}


def _clean_alloc(alloc, allowed_ids: set) -> dict:
    out = {}
    if isinstance(alloc, dict):
        for k, v in alloc.items():
            try:
                sid, q = int(k), float(v)
            except (TypeError, ValueError):
                continue
            if sid in allowed_ids and q > 0:
                out[str(sid)] = round(q, 3)
    return out


def _parse_order_lines(shop_id: int, lines: list):
    """Проверка строк заказа от клиента: товар своей точки, количество > 0.
    Возвращает (rows, error)."""
    products = {p["id"]: p for p in list_products(shop_id)}
    allowed = {s["id"] for s in order_network(shop_id)}
    rows, seen = [], set()
    for ln in lines or []:
        try:
            pid, q = int(ln["product_id"]), float(ln["qty"])
        except (KeyError, TypeError, ValueError):
            return None, "bad_request"
        if q <= 0 or pid in seen:
            continue
        p = products.get(pid)
        if not p:
            return None, "no_product"
        seen.add(pid)
        rows.append({"product_id": pid, "name": p["name"], "unit": p["unit"], "qty": round(q, 3),
                     "alloc": _clean_alloc(ln.get("alloc"), allowed)})
    if not rows:
        return None, "empty"
    return rows, None


@_serialized
def save_order(shop_id: int, supplier_id, lines: list, note=None, order_id: int = None) -> dict:
    """Создать новый черновик или переписать строки черновика."""
    if supplier_id and not get_supplier(shop_id, supplier_id):
        return {"ok": False, "error": "no_supplier"}
    rows, err = _parse_order_lines(shop_id, lines)
    if err:
        return {"ok": False, "error": err}
    with get_conn() as conn:
        try:
            if order_id:
                o = conn.execute("SELECT * FROM supplier_orders WHERE id=? AND shop_id=?", (order_id, shop_id)).fetchone()
                if not o:
                    return {"ok": False, "error": "not_found"}
                if o["status"] != "draft":
                    return {"ok": False, "error": "bad_status"}
                conn.execute("UPDATE supplier_orders SET supplier_id=?, note=? WHERE id=?",
                             (supplier_id or None, _clean_text(note, 300), order_id))
                conn.execute("DELETE FROM supplier_order_lines WHERE order_id=?", (order_id,))
            else:
                num = conn.execute("SELECT COALESCE(MAX(number), 0) + 1 FROM supplier_orders WHERE shop_id=?",
                                   (shop_id,)).fetchone()[0]
                cur = conn.execute("""
                    INSERT INTO supplier_orders (shop_id, supplier_id, number, status, note, created_at)
                    VALUES (?, ?, ?, 'draft', ?, ?)
                """, (shop_id, supplier_id or None, num, _clean_text(note, 300), _now_str()))
                order_id = cur.lastrowid
            for r in rows:
                conn.execute("""
                    INSERT INTO supplier_order_lines (order_id, product_id, name, unit, qty_ordered, alloc_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (order_id, r["product_id"], r["name"], r["unit"], r["qty"],
                      json.dumps(r["alloc"]) if r["alloc"] else None))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {"ok": True, "id": order_id}


def _order_row(conn, shop_id: int, order_id: int):
    row = conn.execute("SELECT * FROM supplier_orders WHERE id=? AND shop_id=?", (order_id, shop_id)).fetchone()
    return dict(row) if row else None


def get_order(shop_id: int, order_id: int):
    with get_conn() as conn:
        o = _order_row(conn, shop_id, order_id)
        if not o:
            return None
        sup = conn.execute("SELECT * FROM suppliers WHERE id=?", (o["supplier_id"],)).fetchone() if o["supplier_id"] else None
        lines = [dict(r) for r in conn.execute(
            "SELECT * FROM supplier_order_lines WHERE order_id=? ORDER BY id", (order_id,)).fetchall()]
    products = {p["id"]: p for p in list_products(shop_id, active_only=False)}
    for ln in lines:
        p = products.get(ln["product_id"]) or {}
        ln["alloc"] = json.loads(ln.pop("alloc_json") or "{}")
        ln["dist"] = json.loads(ln.pop("dist_json") or "{}")
        ln["category"] = p.get("category")
        ln["current_price"] = p.get("purchase_price")
        ln["stock_qty"] = p.get("stock_qty") if p.get("is_active") else None
    o["supplier"] = dict(sup) if sup else None
    o["lines"] = lines
    o["shops"] = order_network(shop_id)
    return o


def count_orders(shop_id: int) -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM supplier_orders WHERE shop_id=?", (shop_id,)).fetchone()[0]


def list_orders(shop_id: int, limit: int = 40, offset: int = 0) -> list:
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT o.*, s.name AS supplier_name,
                   (SELECT COUNT(*) FROM supplier_order_lines l WHERE l.order_id=o.id) AS line_count,
                   (SELECT COALESCE(SUM(l.qty_ordered), 0) FROM supplier_order_lines l WHERE l.order_id=o.id) AS qty_total,
                   (SELECT COALESCE(SUM(COALESCE(l.qty_received, 0) * COALESCE(l.purchase_price, 0)), 0)
                      FROM supplier_order_lines l WHERE l.order_id=o.id) AS received_sum
            FROM supplier_orders o LEFT JOIN suppliers s ON s.id = o.supplier_id
            WHERE o.shop_id=?
            ORDER BY CASE o.status WHEN 'draft' THEN 0 WHEN 'sent' THEN 1 WHEN 'received' THEN 2 ELSE 3 END,
                     o.id DESC
            LIMIT ? OFFSET ?
        """, (shop_id, limit, offset)).fetchall()
        return [dict(r) for r in rows]


@_serialized
def mark_order_sent(shop_id: int, order_id: int) -> dict:
    with get_conn() as conn:
        o = _order_row(conn, shop_id, order_id)
        if not o:
            return {"ok": False, "error": "not_found"}
        if o["status"] == "sent":
            return {"ok": True}
        if o["status"] != "draft":
            return {"ok": False, "error": "bad_status"}
        conn.execute("UPDATE supplier_orders SET status='sent', sent_at=? WHERE id=?", (_now_str(), order_id))
        conn.commit()
    return {"ok": True}


@_serialized
def cancel_order(shop_id: int, order_id: int) -> dict:
    """Черновик удаляется совсем, отправленный заказ — помечается отменённым."""
    with get_conn() as conn:
        o = _order_row(conn, shop_id, order_id)
        if not o:
            return {"ok": False, "error": "not_found"}
        if o["status"] == "draft":
            conn.execute("DELETE FROM supplier_order_lines WHERE order_id=?", (order_id,))
            conn.execute("DELETE FROM supplier_orders WHERE id=?", (order_id,))
        elif o["status"] == "sent":
            conn.execute("UPDATE supplier_orders SET status='cancelled', done_at=? WHERE id=?", (_now_str(), order_id))
        else:
            return {"ok": False, "error": "bad_status"}
        conn.commit()
    return {"ok": True}


@_serialized
def receive_order(shop_id: int, order_id: int, lines: list) -> dict:
    """Приёмка: сколько пришло на самом деле и по какой цене. Всё одной
    транзакцией: остатки склада, история пополнений (с номером заказа), цена
    закупки товара. Если в заказе была доля филиалов — дальше шаг «раздать»."""
    by_line = {}
    for ln in lines or []:
        try:
            lid = int(ln["line_id"])
            q = float(ln.get("qty_received") or 0)
            price = ln.get("purchase_price")
            price = int(round(float(price))) if price not in (None, "") else None
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": "bad_request"}
        if q < 0 or (price is not None and price < 0):
            return {"ok": False, "error": "bad_request"}
        by_line[lid] = (q, price)
    today = datetime.now().strftime("%Y-%m-%d")
    rate_now = shop_usd_rate(shop_id)  # курс дня приёмки — для эквивалента в $ навсегда
    backfills = []
    has_branch_share = False
    with get_conn() as conn:
        try:
            o = _order_row(conn, shop_id, order_id)
            if not o:
                return {"ok": False, "error": "not_found"}
            if o["status"] not in ORDER_OPEN_STATUSES:
                return {"ok": False, "error": "bad_status"}
            order_lines = conn.execute("SELECT * FROM supplier_order_lines WHERE order_id=?", (order_id,)).fetchall()
            if not any(by_line.get(l["id"], (0, None))[0] > 0 for l in order_lines):
                return {"ok": False, "error": "empty"}
            for l in order_lines:
                q, price = by_line.get(l["id"], (0, None))
                conn.execute("UPDATE supplier_order_lines SET qty_received=?, purchase_price=? WHERE id=?",
                             (q, price, l["id"]))
                if q <= 0:
                    continue
                p = conn.execute("SELECT * FROM products WHERE id=? AND shop_id=? AND is_active=1",
                                 (l["product_id"], shop_id)).fetchone()
                if not p:
                    conn.rollback()
                    return {"ok": False, "error": "no_product", "name": l["name"]}
                conn.execute("UPDATE products SET stock_qty = stock_qty + ? WHERE id=?", (q, p["id"]))
                if price is not None:
                    if p["purchase_price"] is None:
                        backfills.append((p["id"], price))
                    conn.execute("UPDATE products SET purchase_price=? WHERE id=?", (price, p["id"]))
                conn.execute("""
                    INSERT INTO stock_restocks (product_id, shop_id, quantity, purchase_price, restock_date, order_id, actor)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (p["id"], shop_id, q, price, today, order_id, current_actor()))
                alloc = json.loads(l["alloc_json"] or "{}")
                if any(k != str(shop_id) and v > 0 for k, v in alloc.items()):
                    has_branch_share = True
            branches = [s for s in order_network(shop_id) if not s["is_head"]]
            status = "received" if (has_branch_share and branches) else "done"
            conn.execute("UPDATE supplier_orders SET status=?, received_at=?, done_at=?, usd_rate=? WHERE id=?",
                         (status, _now_str(), _now_str() if status == "done" else None, rate_now, order_id))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    for pid, price in backfills:
        backfill_cost_price(shop_id, pid, price)
    sync_network_purchase(shop_id, [l["product_id"] for l in order_lines])
    return {"ok": True, "status": status}


@_serialized
def distribute_order(shop_id: int, order_id: int, lines: list) -> dict:
    """Раздать полученный товар по филиалам: перемещения со склада главной на
    склады филиалов (как накладная), все филиалы — одной транзакцией. Пустое
    распределение = «оставить всё на своём складе»."""
    branch_ids = {s["id"] for s in order_network(shop_id) if not s["is_head"]}
    with get_conn() as conn:
        o = _order_row(conn, shop_id, order_id)
        if not o:
            return {"ok": False, "error": "not_found"}
        if o["status"] != "received":
            return {"ok": False, "error": "bad_status"}
        order_lines = {l["id"]: dict(l) for l in conn.execute(
            "SELECT * FROM supplier_order_lines WHERE order_id=?", (order_id,)).fetchall()}
    per_branch = {}       # branch_id -> {product_id: qty}
    dist_by_line = {}
    for ln in lines or []:
        try:
            lid = int(ln["line_id"])
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": "bad_request"}
        l = order_lines.get(lid)
        if not l:
            return {"ok": False, "error": "bad_request"}
        alloc = _clean_alloc(ln.get("alloc"), branch_ids)
        if sum(alloc.values()) > (l["qty_received"] or 0) + 1e-9:
            return {"ok": False, "error": "too_much", "name": l["name"]}
        dist_by_line[lid] = alloc
        for k, q in alloc.items():
            per_branch.setdefault(int(k), {})
            per_branch[int(k)][l["product_id"]] = per_branch[int(k)].get(l["product_id"], 0) + q
    src_products = {p["id"]: p for p in list_products(shop_id)}
    need = {}
    for m in per_branch.values():
        for pid, q in m.items():
            need[pid] = need.get(pid, 0) + q
    problems = []
    for pid, q in need.items():
        p = src_products.get(pid)
        if not p:
            problems.append({"product_id": pid, "error": "no_product"})
        elif q > (p["stock_qty"] or 0) + 1e-9:
            problems.append({"product_id": pid, "name": p["name"], "error": "not_enough", "available": p["stock_qty"]})
    if problems:
        return {"ok": False, "error": "problems", "problems": problems}
    today = datetime.now().strftime("%Y-%m-%d")
    batch = f"Z{o['number']}-" + datetime.now().strftime("%y%m%d")
    backfills = []
    with get_conn() as conn:
        try:
            for bid, qty_by_pid in per_branch.items():
                for dst_id, price in _transfer_lines(conn, shop_id, shop_id, bid, qty_by_pid, src_products, today, batch):
                    backfills.append((bid, dst_id, price))
            for lid, alloc in dist_by_line.items():
                conn.execute("UPDATE supplier_order_lines SET dist_json=? WHERE id=?",
                             (json.dumps(alloc) if alloc else None, lid))
            conn.execute("UPDATE supplier_orders SET status='done', done_at=? WHERE id=?", (_now_str(), order_id))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    for bid, dst_id, price in backfills:
        backfill_cost_price(bid, dst_id, price)
    return {"ok": True, "batch": batch if per_branch else None, "branches": len(per_branch)}


@_serialized
def set_product_supplier(shop_id: int, product_id: int, supplier_id) -> bool:
    """Закрепить один товар за поставщиком (None — снять)."""
    if supplier_id and not get_supplier(shop_id, supplier_id):
        return False
    with get_conn() as conn:
        cur = conn.execute("UPDATE products SET supplier_id=? WHERE id=? AND shop_id=? AND is_active=1",
                           (supplier_id or None, product_id, shop_id))
        conn.commit()
        return cur.rowcount > 0


# ---------- Долг поставщику и история цен закупки ----------
# Долг = сумма принятых заказов поставщика (пришло × цена закупки) + долги,
# внесённые вручную (например, старый долг до начала работы в OilBook) −
# оплаты. Оплаты гасят самые старые долги первыми; если у поставщика задан
# срок оплаты (дней), видно, что уже просрочено.

def _usd(amount, rate):
    """Эквивалент в $ по курсу операции (None — курс в тот день не был задан)."""
    return round(amount / rate, 2) if amount and rate else (0 if not amount else None)


def _supplier_charges(conn, shop_id: int, supplier_id: int) -> list:
    """Все операции с поставщиком за всё время: принятые заказы (+долг),
    долги вручную (+) и оплаты (−). Отменённые оплаты тоже здесь (status
    'cancelled') — в долг они не входят, но в истории видны."""
    rows = conn.execute("""
        SELECT o.id, o.number, o.received_at, o.usd_rate,
               COALESCE(SUM(COALESCE(l.qty_received, 0) * COALESCE(l.purchase_price, 0)), 0) AS amount,
               SUM(CASE WHEN COALESCE(l.qty_received, 0) > 0 AND l.purchase_price IS NULL THEN 1 ELSE 0 END) AS unpriced,
               SUM(CASE WHEN COALESCE(l.qty_received, 0) > 0 THEN 1 ELSE 0 END) AS positions
        FROM supplier_orders o JOIN supplier_order_lines l ON l.order_id = o.id
        WHERE o.shop_id=? AND o.supplier_id=? AND o.status IN ('received', 'done')
        GROUP BY o.id
    """, (shop_id, supplier_id)).fetchall()
    out = [{"type": "order", "id": r["id"], "number": r["number"], "date": (r["received_at"] or "")[:10],
            "created_at": r["received_at"], "amount": int(round(r["amount"] or 0)), "unpriced": r["unpriced"] or 0,
            "positions": r["positions"] or 0, "usd_rate": r["usd_rate"], "status": "active"} for r in rows]
    for r in conn.execute("SELECT * FROM supplier_payments WHERE shop_id=? AND supplier_id=?",
                          (shop_id, supplier_id)).fetchall():
        out.append({"type": r["kind"], "id": r["id"], "date": r["pay_date"], "amount": r["amount"],
                    "note": r["note"], "order_id": r["order_id"], "created_at": r["created_at"],
                    "usd_rate": r["usd_rate"], "currency": r["currency"] or "UZS",
                    "amount_usd": (r["amount_usd_cents"] / 100) if r["amount_usd_cents"] is not None else None,
                    "method": r["method"], "status": r["status"] or "active",
                    "cancel_reason": r["cancel_reason"], "cancelled_at": r["cancelled_at"]})
    import supplier_ledger
    out += supplier_ledger.return_entries(conn, shop_id, supplier_id)
    for e in out:
        # введено в $ — показываем ровно введённую сумму, иначе пересчёт по курсу дня
        e["usd"] = e.get("amount_usd") if e.get("amount_usd") is not None else _usd(e["amount"], e.get("usd_rate"))
    return out


def _live(entries):
    return [e for e in entries if e.get("status", "active") != "cancelled"]


def supplier_debt(shop_id: int, supplier_id: int, pay_days=None, entries=None) -> dict:
    """Долг поставщику — в валюте фирмы и в сумах, с графиком оплаты и
    возвратами. Вся логика — в supplier_ledger.py."""
    import supplier_ledger
    return supplier_ledger.debt(shop_id, supplier_id, pay_days, entries)


def _period_totals(entries) -> dict:
    """Итоги за период: сколько взяли товара и сколько оплатили — в сумах и в $
    по курсу каждой операции."""
    t = {"bought": 0, "bought_usd": 0.0, "paid": 0, "paid_usd": 0.0, "returned": 0, "returned_usd": 0.0, "no_rate": 0}
    for e in _live(entries):
        if e["type"] == "refund":
            continue
        k = {"payment": "paid", "return": "returned"}.get(e["type"], "bought")
        t[k] += e["amount"]
        if e.get("usd") is None:
            t["no_rate"] += 1
        else:
            t[k + "_usd"] += e["usd"]
    t["bought_usd"] = round(t["bought_usd"], 2)
    t["paid_usd"] = round(t["paid_usd"], 2)
    t["returned_usd"] = round(t["returned_usd"], 2)
    return t


def supplier_price_history(shop_id: int, supplier_id: int) -> list:
    """Цены закупки товаров у поставщика по принятым заказам: как менялась
    цена и на сколько процентов по сравнению с прошлой и с первой. Вся
    история, без обрезки."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT l.product_id, l.name, l.unit, l.purchase_price, l.qty_received, o.number, o.received_at, o.usd_rate
            FROM supplier_order_lines l JOIN supplier_orders o ON o.id = l.order_id
            WHERE o.shop_id=? AND o.supplier_id=? AND o.status IN ('received', 'done')
              AND l.purchase_price IS NOT NULL AND COALESCE(l.qty_received, 0) > 0
            ORDER BY o.received_at, o.id
        """, (shop_id, supplier_id)).fetchall()
    by = {}
    for r in rows:
        e = by.setdefault(r["product_id"], {"product_id": r["product_id"], "name": r["name"], "unit": r["unit"], "history": []})
        e["name"] = r["name"]
        e["history"].append({"date": (r["received_at"] or "")[:10], "price": r["purchase_price"],
                             "qty": r["qty_received"], "number": r["number"],
                             "usd": _usd(r["purchase_price"], r["usd_rate"])})
    out = []
    for e in by.values():
        h = e["history"]
        last = h[-1]["price"]
        prev = next((x["price"] for x in reversed(h[:-1]) if x["price"] != last), None)
        first = h[0]["price"]
        e.update({"last": last, "last_usd": h[-1]["usd"], "last_date": h[-1]["date"], "prev": prev,
                  "change_pct": round((last - prev) / prev * 100, 1) if prev else None,
                  "since_first_pct": round((last - first) / first * 100, 1) if first and len(h) > 2 and first not in (last, prev) else None,
                  "_sort": (h[-1]["date"], h[-1]["number"])})
        e["history"] = list(reversed(h))
        out.append(e)
    out.sort(key=lambda e: e.pop("_sort"), reverse=True)
    return out


def _entry_sort_key(e):
    # в одну секунду: сначала то, что увеличило долг, потом оплата и возврат
    return (e["date"] or "", e.get("created_at") or "", e["type"] in ("payment", "return"), e["id"])


def supplier_card(shop_id: int, supplier_id: int, year=None, offset: int = 0, limit: int = 100):
    """Карточка поставщика. Долг считается по ВСЕЙ истории; список операций —
    за выбранный год (или за все годы) порциями по limit, чтобы и через 10
    лет всё открывалось быстро и ничего не терялось."""
    sup = get_supplier(shop_id, supplier_id, include_archived=True)
    if not sup:
        return None
    with get_conn() as conn:
        entries = _supplier_charges(conn, shop_id, supplier_id)
        orders = conn.execute("""
            SELECT COUNT(*) AS n, MAX(created_at) AS last FROM supplier_orders
            WHERE shop_id=? AND supplier_id=? AND status != 'cancelled'
        """, (shop_id, supplier_id)).fetchone()
    debt = supplier_debt(shop_id, supplier_id, sup.get("pay_days"), entries)
    years = sorted({e["date"][:4] for e in entries if e.get("date")}, reverse=True)
    year = str(year) if year and str(year) in years else None
    chosen = [e for e in entries if not year or (e.get("date") or "").startswith(year)]
    ops = sorted(chosen, key=_entry_sort_key, reverse=True)
    offset = max(0, int(offset or 0))
    return {"supplier": sup, "debt": debt, "entries": ops[offset:offset + limit], "total_entries": len(ops),
            "offset": offset, "years": years, "year": year, "period": _period_totals(chosen),
            "all_time": _period_totals(entries), "prices": supplier_price_history(shop_id, supplier_id),
            "order_count": orders["n"], "last_order": orders["last"]}


def supplier_statement(shop_id: int, supplier_id: int, date_from: str = None, date_to: str = None):
    """Акт сверки: долг на начало периода, все операции периода с остатком
    после каждой и долг на конец. Отменённые оплаты не входят."""
    sup = get_supplier(shop_id, supplier_id, include_archived=True)
    if not sup:
        return None
    with get_conn() as conn:
        entries = _live(_supplier_charges(conn, shop_id, supplier_id))
    entries.sort(key=_entry_sort_key)
    import supplier_ledger as sl
    cur, rate = sl.ledger(shop_id, sup, entries)
    sign = lambda e: sl.sign(e) * sl.units(e, cur, rate)
    opening = sum(sign(e) for e in entries if date_from and e["date"] < date_from)
    rows, bal = [], opening
    for e in entries:
        if (date_from and e["date"] < date_from) or (date_to and e["date"] > date_to):
            continue
        bal += sign(e)
        rows.append({**e, "balance": sl.shown(bal, cur), "value": sl.shown(sl.units(e, cur, rate), cur), "minus": sl.sign(e) < 0})
    return {"supplier": sup, "opening": sl.shown(opening, cur), "closing": sl.shown(bal, cur), "rows": rows, "cur": cur,
            "date_from": date_from, "date_to": date_to}


def supplier_totals(suppliers: list) -> dict:
    return {"owe": sum(s["balance"] for s in suppliers if s["balance"] > 0),
            "overpaid": sum(-s["balance"] for s in suppliers if s["balance"] < 0),
            "overdue": sum(s["overdue"] for s in suppliers),
            "overdue_count": sum(1 for s in suppliers if s["overdue"] > 0)}


PAY_METHODS = ("cash", "card", "transfer")
MAX_MONEY = 10 ** 13


@_serialized
def add_supplier_payment(shop_id: int, supplier_id: int, kind: str, amount=None, pay_date=None, note=None,
                         order_id=None, currency: str = "UZS", amount_usd=None, rate=None, method=None,
                         client_token=None) -> dict:
    """Оплата поставщику или долг вручную. Долг всегда ведётся в сумах; если
    сумма введена в долларах — переводим по указанному курсу и сохраняем
    и сумы, и доллары, и курс. Курс по умолчанию — курс точки (как на складе).
    client_token защищает от двойной записи при повторной отправке."""
    if kind not in ("payment", "charge", "refund"):   # refund — фирма вернула нам переплату деньгами
        return {"ok": False, "error": "bad_request"}
    if not get_supplier(shop_id, supplier_id):
        return {"ok": False, "error": "not_found"}
    currency = "USD" if str(currency or "").upper() == "USD" else "UZS"
    try:
        rate = float(rate) if rate not in (None, "") else None
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_rate"}
    if rate is not None and not (0 < rate < 1_000_000):
        return {"ok": False, "error": "bad_rate"}
    cents = None
    try:
        if currency == "USD":
            usd = float(amount_usd)
            if not rate:
                return {"ok": False, "error": "bad_rate"}
            cents = int(round(usd * 100))
            amount = int(round(cents * rate / 100))
            if cents <= 0:
                return {"ok": False, "error": "bad_amount"}
        else:
            amount = int(round(float(amount)))
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_amount"}
    if amount <= 0 or amount >= MAX_MONEY:
        return {"ok": False, "error": "bad_amount"}
    if rate is None:
        rate = shop_usd_rate(shop_id)
    method = method if method in PAY_METHODS else None
    pay_date = (pay_date or datetime.now().strftime("%Y-%m-%d"))[:10]
    try:
        d = datetime.strptime(pay_date, "%Y-%m-%d").date()
    except ValueError:
        return {"ok": False, "error": "bad_date"}
    if d.year < 2000 or d > datetime.now().date() + timedelta(days=1):
        return {"ok": False, "error": "bad_date"}
    token = _clean_text(client_token, 64)
    with get_conn() as conn:
        if token:
            dup = conn.execute("SELECT id FROM supplier_payments WHERE shop_id=? AND client_token=?",
                               (shop_id, token)).fetchone()
            if dup:
                return {"ok": True, "id": dup["id"], "duplicate": True}
        try:
            cur = conn.execute("""
                INSERT INTO supplier_payments (shop_id, supplier_id, kind, amount, pay_date, note, order_id,
                                               currency, amount_usd_cents, usd_rate, method, status, client_token, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """, (shop_id, supplier_id, kind, amount, pay_date, _clean_text(note, 200), order_id,
                  currency, cents, rate, method, token, _now_str()))
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            dup = conn.execute("SELECT id FROM supplier_payments WHERE shop_id=? AND client_token=?",
                               (shop_id, token)).fetchone()
            if dup:
                return {"ok": True, "id": dup["id"], "duplicate": True}
            raise
    return {"ok": True, "id": cur.lastrowid, "amount": amount}


@_serialized
def cancel_supplier_payment(shop_id: int, supplier_id: int, payment_id: int, reason=None) -> bool:
    """Оплату/долг не стираем: помечаем «отменено» с причиной — запись
    остаётся в истории зачёркнутой и больше не влияет на долг."""
    with get_conn() as conn:
        cur = conn.execute("""
            UPDATE supplier_payments SET status='cancelled', cancel_reason=?, cancelled_at=?
            WHERE id=? AND shop_id=? AND supplier_id=? AND COALESCE(status, 'active') != 'cancelled'
        """, (_clean_text(reason, 200), _now_str(), payment_id, shop_id, supplier_id))
        conn.commit()
        return cur.rowcount > 0


def order_amount(shop_id: int, order_id: int) -> int:
    with get_conn() as conn:
        r = conn.execute("""
            SELECT COALESCE(SUM(COALESCE(l.qty_received, 0) * COALESCE(l.purchase_price, 0)), 0)
            FROM supplier_order_lines l JOIN supplier_orders o ON o.id = l.order_id
            WHERE o.id=? AND o.shop_id=?
        """, (order_id, shop_id)).fetchone()
        return int(round(r[0] or 0))


def get_overdue_supplier_debts() -> list:
    """Для бота: поставщики с просроченным долгом, о которых владельцу ещё
    не напоминали последние 3 дня."""
    since = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT s.*, sh.notify_telegram_id, sh.language, sh.shop_name, sh.username
            FROM suppliers s JOIN shops sh ON sh.id = s.shop_id
            WHERE s.is_active=1 AND (s.pay_days IS NOT NULL OR EXISTS (SELECT 1 FROM supplier_plan p WHERE p.supplier_id=s.id AND p.done=0 AND p.archived_at IS NULL))
              AND sh.notify_telegram_id IS NOT NULL
              AND sh.notify_telegram_id != '' AND (s.debt_reminded_at IS NULL OR s.debt_reminded_at < ?)
        """, (since,)).fetchall()
    out = []
    for r in rows:
        d = supplier_debt(r["shop_id"], r["id"], r["pay_days"])
        if d["overdue"] > 0:
            out.append({**dict(r), "debt": d})
    return out


@_serialized
def mark_supplier_debt_reminded(supplier_id: int):
    with get_conn() as conn:
        conn.execute("UPDATE suppliers SET debt_reminded_at=? WHERE id=?", (_now_str(), supplier_id))
        conn.commit()



# ======================================================================
# ПОДПИСКА ПЛАТФОРМЫ
# ======================================================================
# Платит главная точка (role='shop') за всю сеть: 199 000 за главную +
# 99 000 за каждый включённый филиал в месяц (цены и скидки — в настройках
# админки). Дата «оплачено до» хранится у главной; филиалы и сотрудники
# живут по ней. Последний оплаченный день работает весь, на следующий день
# вход блокируется (без льготного периода). Данные при этом не трогаются.
#   paid_until   — последний оплаченный день (YYYY-MM-DD); NULL = дата ещё не
#                  задана админом → точка работает как раньше (так все уже
#                  существующие точки не отключатся в день обновления)
#   license_type — 'sub' (подписка) или 'lifetime' (куплено разово, ∞)
#   branch_pending — у филиала: создан, но ещё не оплачен → не работает
# Новый филиал оплачивается за оставшиеся до общей даты дни со скидкой
# последнего оплаченного срока; у бессрочной сети — 100 $ разово (отмечает админ).

SUB_TERMS = (1, 3, 6, 12)
SUB_DEFAULTS = {
    "price_main": 199000,
    "price_branch": 99000,
    "disc_1": 0, "disc_3": 5, "disc_6": 15, "disc_12": 30,
    "card_number": "",
    "card_holder": "",
    "support_contact": "",
    # скидка на первый месяц для новых точек после пробного периода, %
    "first_disc": 30,
    # «Безлимит» — разовая оплата навсегда, цена в долларах, платят сумами
    # по курсу (курс ЦБ подтягивается сам; usd_rate_manual > 0 — свой курс)
    "lifetime_usd": 599,
    "lifetime_branch_usd": 100,
    "usd_rate_manual": 0,
    # пробный период новой точки после одобрения заявки, дней
    "trial_days": 14,
    # видео «С чего начать» для новых точек (ссылка https://…); пусто — общее руководство
    "intro_video_url": "",
    # льготные дни после окончания оплаты: точка ещё работает как обычно
    "grace_days": 0,
    # за сколько дней до конца оплаты напоминать владельцу (через запятую)
    "remind_days": "5,3,1",
    # бонус пригласившему: % от первой оплаты приглашённой точки
    "ref_pct": 50,
}
_SUB_INT_KEYS = ("price_main", "price_branch", "disc_1", "disc_3", "disc_6", "disc_12", "first_disc",
                 "lifetime_usd", "lifetime_branch_usd", "usd_rate_manual", "trial_days", "grace_days", "ref_pct")
# границы, чтобы опечатка в админке не сломала подписки
_SUB_LIMITS = {"trial_days": (1, 90), "grace_days": (0, 30), "ref_pct": (0, 100),
               "disc_1": (0, 90), "disc_3": (0, 90), "disc_6": (0, 90), "disc_12": (0, 90), "first_disc": (0, 90)}


def _parse_remind_days(raw) -> list:
    out = []
    for part in re.split(r"[^0-9]+", str(raw or "")):
        if part and 1 <= int(part) <= 60 and int(part) not in out:
            out.append(int(part))
    return sorted(out, reverse=True)[:6]


def grace_days(settings: dict = None) -> int:
    settings = settings or get_platform_settings()
    return int(settings.get("grace_days") or 0)


COURSE_GIFT_MONTHS = 12  # с какого срока подписки курс идёт в подарок


def course_access(shop_id: int) -> dict:
    """Доступ к обучению для точки (филиал и сотрудники — по главной точке).
    gated — точка из «новых» (курс открывается подарком); unlocked — подарок
    уже получен: есть подтверждённая оплата за 12+ месяцев или «Безлимит».
    Считается по истории оплат, поэтому работает при любом способе оплаты
    (чек, наличные через админку, автоплатёж), и доступ не пропадает, когда
    потом продлевают на меньший срок."""
    with get_conn() as conn:
        row = conn.execute("SELECT id, role, parent_shop_id, course_gate, license_type FROM shops WHERE id=?",
                           (shop_id,)).fetchone()
        if row and row["role"] == "branch" and row["parent_shop_id"]:
            row = conn.execute("SELECT id, role, parent_shop_id, course_gate, license_type FROM shops WHERE id=?",
                               (row["parent_shop_id"],)).fetchone()
        if not row or not row["course_gate"]:
            return {"gated": False, "unlocked": True, "locked": False}
        unlocked = row["license_type"] == "lifetime" or conn.execute(
            "SELECT 1 FROM sub_payments WHERE shop_id=? AND status='confirmed' "
            "AND (kind='lifetime' OR COALESCE(months, 0) >= ?) LIMIT 1",
            (row["id"], COURSE_GIFT_MONTHS)).fetchone() is not None
        return {"gated": True, "unlocked": unlocked, "locked": not unlocked}


def trial_days() -> int:
    return max(1, int(get_platform_settings().get("trial_days") or 14))


def ref_pct() -> int:
    return int(get_platform_settings().get("ref_pct") or 0)
# Чеки на сервере НЕ хранятся: файл сразу уходит администратору в Telegram,
# в базе остаётся только его file_id (по нему админка показывает чек).


def _migrate_subscription(conn):
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(shops)").fetchall()}
    for col, ddl in {
        "paid_until": "TEXT",
        "license_type": "TEXT DEFAULT 'sub'",
        "branch_pending": "INTEGER DEFAULT 0",
        "last_period_months": "INTEGER",
        "sub_notice": "TEXT",
        "custom_price": "INTEGER",
    }.items():
        if col not in cols:
            conn.execute(f"ALTER TABLE shops ADD COLUMN {col} {ddl}")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS sub_payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        kind TEXT NOT NULL,
        months INTEGER,
        discount INTEGER DEFAULT 0,
        amount INTEGER,
        branch_count INTEGER DEFAULT 0,
        branch_ids TEXT,
        method TEXT DEFAULT 'card',
        status TEXT DEFAULT 'pending',
        receipt_file TEXT,
        receipt_mime TEXT,
        tg_message_id INTEGER,
        tg_file_id TEXT,
        new_until TEXT,
        note TEXT,
        created_at TEXT DEFAULT (datetime('now', 'localtime')),
        decided_at TEXT
    )
    """)
    pay_cols = {row["name"] for row in conn.execute("PRAGMA table_info(sub_payments)").fetchall()}
    if "tg_file_id" not in pay_cols:
        conn.execute("ALTER TABLE sub_payments ADD COLUMN tg_file_id TEXT")
    # автооплата через Hamyon API: номер платежа у Hamyon
    if "ext_id" not in pay_cols:
        conn.execute("ALTER TABLE sub_payments ADD COLUMN ext_id TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sub_payments_ext ON sub_payments(ext_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sub_payments_shop ON sub_payments(shop_id, status)")
    # раньше каждое включение «∞» добавляло новую запись о продаже (и выключение
    # её не убирало) — оставляем по одной действующей на бессрочную точку
    for sh in conn.execute("SELECT id, COALESCE(license_type, 'sub') AS lt FROM shops WHERE role='shop'").fetchall():
        rows = conn.execute("SELECT id FROM sub_payments WHERE shop_id=? AND kind='lifetime' AND status='confirmed' "
                            "ORDER BY id DESC", (sh["id"],)).fetchall()
        extra = rows[1:] if sh["lt"] == "lifetime" else rows
        for r in extra:
            conn.execute("UPDATE sub_payments SET status='cancelled' WHERE id=?", (r["id"],))
    conn.execute("""
    CREATE TABLE IF NOT EXISTS platform_settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )
    """)
    conn.commit()


def _migrate_trial14(conn):
    """30.12.2026: пробный период 14 дней вместо 3 (один раз за жизнь базы).
    Идущие пробные периоды продлеваются на разницу."""
    if conn.execute("SELECT 1 FROM platform_settings WHERE key='_mig_trial14'").fetchone():
        return
    row = conn.execute("SELECT value FROM platform_settings WHERE key='trial_days'").fetchone()
    try:
        old = int(float(row["value"])) if row else 3
    except (TypeError, ValueError):
        old = 3
    if old < 14:
        today = _today().strftime("%Y-%m-%d")
        conn.execute("UPDATE shops SET paid_until=date(paid_until, ?) "
                     "WHERE COALESCE(trial, 0)=1 AND role='shop' AND paid_until>=?",
                     (f"+{14 - old} days", today))
        conn.execute("INSERT OR REPLACE INTO platform_settings (key, value) VALUES ('trial_days', '14')")
    # пробные точки (бета) и идущие пробные увидят новое уведомление
    conn.execute("UPDATE shops SET start_tips=1 WHERE COALESCE(is_beta, 0)=1 OR COALESCE(trial, 0)=1")
    conn.execute("INSERT INTO platform_settings (key, value) VALUES ('_mig_trial14', 'done')")
    conn.commit()


def trial_active(shop_id: int) -> bool:
    """Идёт ли пробный период (филиал — по главной точке)."""
    with get_conn() as conn:
        row = conn.execute("SELECT COALESCE(h.trial, s.trial) AS trial, COALESCE(h.paid_until, s.paid_until) AS until "
                           "FROM shops s LEFT JOIN shops h ON h.id=s.parent_shop_id AND s.role='branch' "
                           "WHERE s.id=?", (shop_id,)).fetchone()
    return bool(row and row["trial"] and (row["until"] or "") >= _today().strftime("%Y-%m-%d"))


def start_guide_steps(shop: dict) -> list:
    """Шаги «С чего начать» с отметками по настоящим данным точки."""
    sid = shop["id"]
    with get_conn() as conn:
        def has(sql):
            return conn.execute(sql, (sid,)).fetchone() is not None
        steps = [
            {"key": "g1", "tab": "myshop", "done": bool((shop.get("phone") or "").strip() and (shop.get("address") or "").strip())},
            {"key": "g2", "tab": "add", "done": has(
                "SELECT 1 FROM oil_changes o JOIN cars c ON c.id=o.car_id WHERE c.shop_id=? AND c.plate_number!='#SALE' LIMIT 1")},
        ]
        if shop.get("warehouse_enabled"):
            n = conn.execute("SELECT COUNT(*) FROM products WHERE shop_id=? AND is_active=1", (sid,)).fetchone()[0]
            steps.append({"key": "g3", "tab": "warehouse", "done": n >= 10})
        steps.append({"key": "g4", "tab": "table", "done": has(
            "SELECT 1 FROM clients WHERE shop_id=? AND telegram_id IS NOT NULL LIMIT 1")})
    return steps


def get_platform_settings() -> dict:
    out = dict(SUB_DEFAULTS)
    with get_conn() as conn:
        for r in conn.execute("SELECT key, value FROM platform_settings").fetchall():
            k, v = r["key"], r["value"]
            if k not in SUB_DEFAULTS:
                continue
            if k in _SUB_INT_KEYS:
                try:
                    out[k] = int(float(v))
                except (TypeError, ValueError):
                    pass
            else:
                out[k] = v or ""
    return out


@_serialized
def set_platform_settings(values: dict):
    with get_conn() as conn:
        for k, v in values.items():
            if k not in SUB_DEFAULTS:
                continue
            if k in _SUB_INT_KEYS:
                v = max(0, int(float(v)))
                if k in _SUB_LIMITS:
                    lo, hi = _SUB_LIMITS[k]
                    v = min(hi, max(lo, v))
                v = str(v)
            elif k == "remind_days":
                v = ",".join(str(x) for x in _parse_remind_days(v))
            else:
                v = str(v or "").strip()
            conn.execute("INSERT INTO platform_settings(key, value) VALUES(?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
        conn.commit()


def _round_k(x) -> int:
    """Округление суммы до тысячи сумов."""
    return int(float(x) / 1000.0 + 0.5) * 1000


def _parse_day(s):
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _today():
    return datetime.now().date()


def sub_head(shop: dict):
    """Главная точка, которая платит за эту (для филиала — его главная)."""
    if shop and shop.get("role") == "branch" and shop.get("parent_shop_id"):
        return get_shop(shop["parent_shop_id"]) or shop
    return shop


def subscription_state(shop: dict) -> dict:
    """Можно ли этой точке работать прямо сейчас — для входа и баннера."""
    head = sub_head(shop) or {}
    lifetime = (head.get("license_type") or "sub") == "lifetime"
    until = _parse_day(head.get("paid_until"))
    today = _today()
    days_left = (until - today).days if until else None
    grace = grace_days()
    expired = bool(not lifetime and until and (today - until).days > grace)
    pending = bool(shop and shop.get("role") == "branch" and shop.get("branch_pending"))
    # Срок закончился (пробный или оплаченный) — режим «только просмотр»:
    # смотреть можно всё, добавлять и менять — нет. Полностью закрыт вход
    # только у нового филиала, который ещё ни разу не оплачен.
    readonly = expired and not pending
    reason = "branch_pending" if pending else ("expired" if expired else None)
    return {
        "head_id": head.get("id"),
        "lifetime": lifetime,
        "trial": bool(head.get("trial")) and not lifetime,
        "paid_until": until.strftime("%Y-%m-%d") if until else None,
        "days_left": days_left,
        "expired": expired,
        "in_grace": bool(not lifetime and until and not expired and today > until),
        "readonly": readonly,
        "blocked": pending,
        "reason": reason,
    }


def _sub_discount(settings: dict, months) -> int:
    try:
        return int(settings.get(f"disc_{int(months)}", 0) or 0)
    except (TypeError, ValueError):
        return 0


def first_month_offer(head: dict, settings: dict = None) -> int:
    """Скидка (%) на первый месяц: новой точке (зарегистрировалась сама или
    была на пробном периоде), которая ещё ни разу не платила. 0 — скидки нет."""
    if not head or head.get("role") != "shop":
        return 0
    if (head.get("license_type") or "sub") == "lifetime" or head.get("custom_price"):
        return 0
    if not (head.get("self_registered") or head.get("trial")):
        return 0
    settings = settings or get_platform_settings()
    disc = int(settings.get("first_disc") or 0)
    if disc <= 0:
        return 0
    with get_conn() as conn:
        paid = conn.execute("SELECT 1 FROM sub_payments WHERE shop_id=? AND status='confirmed' "
                            "AND kind IN ('extend', 'both', 'lifetime') LIMIT 1", (head["id"],)).fetchone()
    return 0 if paid else min(disc, 90)


def head_main_price(head: dict, settings: dict) -> int:
    """Цена главной точки в месяц: индивидуальная (если админ задал) или общая."""
    cp = head.get("custom_price") if head else None
    return int(cp) if cp else settings["price_main"]


def get_raw_setting(key: str):
    with get_conn() as conn:
        r = conn.execute("SELECT value FROM platform_settings WHERE key=?", (key,)).fetchone()
        return r["value"] if r else None


@_serialized
def set_raw_setting(key: str, value):
    with get_conn() as conn:
        conn.execute("INSERT INTO platform_settings(key, value) VALUES(?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        conn.commit()


def lifetime_quote(head: dict, settings: dict, usd_rate) -> dict:
    """Цена «Безлимита» в сумах: (цена главной + филиалы) × курс, до тысячи.
    None — тариф не предлагается (уже бессрочный, выключен, нет курса)."""
    if not head or (head.get("license_type") or "sub") == "lifetime":
        return None
    usd_main = int(settings.get("lifetime_usd") or 0)
    if usd_main <= 0 or not usd_rate or usd_rate <= 0:
        return None
    branches = [b for b in get_branches(head["id"]) if b.get("is_active")]
    usd = usd_main + int(settings.get("lifetime_branch_usd") or 0) * len(branches)
    return {"usd": usd, "usd_main": usd_main, "branches": len(branches),
            "usd_branch": int(settings.get("lifetime_branch_usd") or 0),
            "rate": float(usd_rate), "amount": _round_k(usd * float(usd_rate))}


def sub_quote(head_id: int, usd_rate=None, first_offer: bool = True) -> dict:
    """Всё, что нужно экрану «Подписка»: статус, цена сети в месяц, варианты
    сроков с суммами и, если есть, оплата новых филиалов.
    first_offer=False — без скидки на первый месяц: так считает админка, когда
    продлевает вручную (точка перевела деньги напрямую, по полной цене)."""
    head = get_shop(head_id)
    settings = get_platform_settings()
    branches = [b for b in get_branches(head_id) if b.get("is_active")]
    pending = [b for b in branches if b.get("branch_pending")]
    n = len(branches)
    custom = bool(head.get("custom_price"))
    monthly = head_main_price(head, settings) + settings["price_branch"] * n
    state = subscription_state(head)
    today = _today()
    until = _parse_day(head.get("paid_until"))
    active_period = bool(until and until >= today)

    branch_part = None
    if pending and not state["lifetime"] and active_period:
        days = max(1, (until - today).days)
        disc = 0 if custom else _sub_discount(settings, head.get("last_period_months") or 1)
        amount = _round_k(settings["price_branch"] * len(pending) * days / 30.0 * (100 - disc) / 100.0)
        branch_part = {"amount": amount, "days": days, "discount": disc,
                       "until": until.strftime("%Y-%m-%d")}

    base = until if active_period else today
    first_disc = first_month_offer(head, settings) if first_offer else 0
    options = []
    for m in SUB_TERMS:
        # индивидуальная цена — уже особые условия, скидки за срок к ней не применяются
        disc = 0 if custom else _sub_discount(settings, m)
        first = bool(m == 1 and first_disc > disc)
        if first:
            disc = first_disc  # первый месяц новой точки — со скидкой
        full = monthly * m
        amount = _round_k(full * (100 - disc) / 100.0)
        if branch_part:
            amount += branch_part["amount"]
            full += branch_part["amount"]
        options.append({
            "months": m, "discount": disc, "amount": amount, "first": first,
            "per_month": int(round(amount / m / 100.0)) * 100,
            "saving": max(0, full - amount),
            "new_until": (base + relativedelta(months=m)).strftime("%Y-%m-%d"),
        })
    return {
        "head_id": head_id,
        "state": state,
        "settings": settings,
        "branch_count": n,
        "monthly": monthly,
        "custom_price": head.get("custom_price"),
        "pending_branches": [{"id": b["id"], "name": b.get("shop_name") or b["username"]} for b in pending],
        "branch_part": branch_part,
        "options": options,
        "first_disc": first_disc,
        "first_amount": next((o["amount"] for o in options if o.get("first")), None),
        "lifetime": lifetime_quote(head, settings, usd_rate),
    }


def get_pending_sub_payment(head_id: int):
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM sub_payments WHERE shop_id=? AND status='pending' "
                         "ORDER BY id DESC LIMIT 1", (head_id,)).fetchone()
        return dict(r) if r else None


def get_sub_payment(payment_id: int):
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM sub_payments WHERE id=?", (payment_id,)).fetchone()
        return dict(r) if r else None


def list_sub_payments(head_id: int = None, status: str = None, limit: int = 50) -> list:
    q = ("SELECT p.*, s.shop_name, s.username FROM sub_payments p "
         "LEFT JOIN shops s ON s.id = p.shop_id WHERE 1=1")
    args = []
    if head_id:
        q += " AND p.shop_id=?"
        args.append(head_id)
    if status:
        q += " AND p.status=?"
        args.append(status)
    q += " ORDER BY p.id DESC LIMIT ?"
    args.append(int(limit))
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(q, args).fetchall()]


@_serialized
def create_sub_payment(head_id: int, kind: str, months, amount: int, discount: int,
                       branch_ids: list, branch_count: int, new_until: str = None) -> int:
    """Заявка на оплату по чеку (статус 'sending' — пока чек не дошёл до
    Telegram администратора; после этого — 'pending', см. sub_payment_sent)."""
    with get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO sub_payments (shop_id, kind, months, discount, amount, branch_count, branch_ids,
                                      method, status, new_until)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'card', 'sending', ?)
        """, (head_id, kind, months, discount, amount, branch_count, json.dumps(branch_ids or []), new_until))
        conn.commit()
        return cur.lastrowid


@_serialized
def sub_payment_sent(payment_id: int, message_id, file_id: str, mime: str):
    """Чек дошёл до Telegram: заявка становится «на проверке», а прежняя
    непроверенная заявка этой точки заменяется (человек мог ошибиться и
    отправить чек ещё раз)."""
    with get_conn() as conn:
        row = conn.execute("SELECT shop_id FROM sub_payments WHERE id=?", (payment_id,)).fetchone()
        if not row:
            return
        conn.execute("UPDATE sub_payments SET status='replaced', decided_at=datetime('now','localtime') "
                     "WHERE shop_id=? AND status='pending' AND id!=?", (row["shop_id"], payment_id))
        conn.execute("UPDATE sub_payments SET status='pending', tg_message_id=?, tg_file_id=?, receipt_mime=? "
                     "WHERE id=?", (message_id, file_id, mime, payment_id))
        conn.commit()


@_serialized
def sub_payment_failed(payment_id: int):
    with get_conn() as conn:
        conn.execute("UPDATE sub_payments SET status='failed', decided_at=datetime('now','localtime') WHERE id=?",
                     (payment_id,))
        conn.commit()


def _extend_head(conn, head_id: int, months: int, from_day):
    """Продлевает сеть на months от from_day или от текущей даты оплаты, если
    она позже (оплаченные заранее дни не пропадают). Возвращает новую дату."""
    row = conn.execute("SELECT paid_until FROM shops WHERE id=?", (head_id,)).fetchone()
    until = _parse_day(row["paid_until"]) if row else None
    base = until if (until and until >= from_day) else from_day
    new_until = (base + relativedelta(months=int(months))).strftime("%Y-%m-%d")
    conn.execute("UPDATE shops SET paid_until=?, last_period_months=?, sub_notice=NULL, trial=0 WHERE id=?",
                 (new_until, int(months), head_id))
    return new_until


def _clear_branch_pending(conn, head_id: int, branch_ids):
    if branch_ids is None:
        conn.execute("UPDATE shops SET branch_pending=0 WHERE parent_shop_id=?", (head_id,))
        return
    for bid in branch_ids:
        conn.execute("UPDATE shops SET branch_pending=0 WHERE id=? AND parent_shop_id=?", (int(bid), head_id))


def _confirm_locked(conn, p: dict) -> dict:
    """Применяет оплату (продление + филиалы) внутри открытой транзакции."""
    payment_id = p["id"]
    try:
        branch_ids = json.loads(p.get("branch_ids") or "[]")
    except ValueError:
        branch_ids = []
    new_until = None
    created = _parse_day(p.get("created_at")) or _today()
    if p["kind"] == "lifetime":
        # «Безлимит» куплен: сеть больше не платит помесячно, филиалы включены;
        # прежняя запись о разовой покупке (если была) заменяется этой
        conn.execute("UPDATE sub_payments SET status='cancelled' WHERE shop_id=? AND kind='lifetime' "
                     "AND status='confirmed' AND id!=?", (p["shop_id"], payment_id))
        conn.execute("UPDATE shops SET license_type='lifetime', trial=0, sub_notice=NULL WHERE id=?", (p["shop_id"],))
        _clear_branch_pending(conn, p["shop_id"], None)
    if p["kind"] in ("extend", "both") and p.get("months"):
        new_until = _extend_head(conn, p["shop_id"], p["months"], created)
    if p["kind"] in ("branches", "both", "extend"):
        _clear_branch_pending(conn, p["shop_id"], branch_ids)
    if new_until is None:
        row = conn.execute("SELECT paid_until FROM shops WHERE id=?", (p["shop_id"],)).fetchone()
        new_until = row["paid_until"] if row else None
    conn.execute("UPDATE sub_payments SET status='confirmed', new_until=?, "
                 "decided_at=datetime('now','localtime') WHERE id=?", (new_until, payment_id))
    p.update(status="confirmed", new_until=new_until)
    return p


@_serialized
def confirm_sub_payment(payment_id: int):
    """Подтверждение чека. Возвращает обновлённую заявку или None, если её
    уже обработали (повторное нажатие, вторая кнопка и т.п.)."""
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM sub_payments WHERE id=?", (payment_id,)).fetchone()
        if not p or p["status"] != "pending":
            return None
        p = _confirm_locked(conn, dict(p))
        conn.commit()
        return p


# ---------- Автооплата (Hamyon API) ----------
# Заявка живёт так: 'auto_new' (создана у нас) → 'auto_wait' (Hamyon ждёт
# перевод, ext_id = его payment_id) → 'confirmed' (деньги пришли, срок
# продлён) или 'cancelled' (5 минут прошло / человек отменил).

@_serialized
def create_auto_payment(head_id: int, kind: str, months, amount: int, discount: int,
                        branch_ids: list, branch_count: int, new_until: str = None) -> int:
    with get_conn() as conn:
        # у точки одновременно ждёт только одна автооплата
        conn.execute("UPDATE sub_payments SET status='cancelled', decided_at=datetime('now','localtime') "
                     "WHERE shop_id=? AND method='hamyon' AND status IN ('auto_new', 'auto_wait')", (head_id,))
        cur = conn.execute("""
            INSERT INTO sub_payments (shop_id, kind, months, discount, amount, branch_count, branch_ids,
                                      method, status, new_until)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'hamyon', 'auto_new', ?)
        """, (head_id, kind, months, discount, amount, branch_count, json.dumps(branch_ids or []), new_until))
        conn.commit()
        return cur.lastrowid


@_serialized
def auto_payment_started(payment_id: int, ext_id: str, amount: int):
    with get_conn() as conn:
        conn.execute("UPDATE sub_payments SET status='auto_wait', ext_id=?, amount=? WHERE id=? AND status='auto_new'",
                     (str(ext_id), int(amount), payment_id))
        conn.commit()


def get_auto_payment(ext_id: str = None, order_id: int = None):
    with get_conn() as conn:
        r = None
        if ext_id:
            r = conn.execute("SELECT * FROM sub_payments WHERE method='hamyon' AND ext_id=? ORDER BY id DESC LIMIT 1",
                             (str(ext_id),)).fetchone()
        if not r and order_id:
            r = conn.execute("SELECT * FROM sub_payments WHERE method='hamyon' AND id=?", (int(order_id),)).fetchone()
        return dict(r) if r else None


@_serialized
def confirm_auto_payment(payment_id: int, paid_amount=None):
    """Деньги пришли. Повторный callback (Hamyon шлёт до 5 раз) ничего не
    меняет — возвращается None, срок второй раз не продлевается."""
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM sub_payments WHERE id=? AND method='hamyon'", (payment_id,)).fetchone()
        if not p or p["status"] not in ("auto_wait", "auto_new", "cancelled"):
            return None
        # 'cancelled' тоже засчитываем: если Hamyon всё-таки прислал «paid»
        # с верной подписью, деньги на карту пришли
        p = dict(p)
        if paid_amount:
            try:
                p["amount"] = int(float(paid_amount))
                conn.execute("UPDATE sub_payments SET amount=? WHERE id=?", (p["amount"], payment_id))
            except (TypeError, ValueError):
                pass
        p = _confirm_locked(conn, p)
        conn.commit()
        return p


@_serialized
def cancel_auto_payment(payment_id: int, note: str = None) -> bool:
    with get_conn() as conn:
        cur = conn.execute("UPDATE sub_payments SET status='cancelled', note=COALESCE(?, note), "
                           "decided_at=datetime('now','localtime') WHERE id=? AND method='hamyon' "
                           "AND status IN ('auto_new', 'auto_wait')", (note, payment_id))
        conn.commit()
        return cur.rowcount > 0


@_serialized
def reject_sub_payment(payment_id: int):
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM sub_payments WHERE id=?", (payment_id,)).fetchone()
        if not p or p["status"] != "pending":
            return None
        conn.execute("UPDATE sub_payments SET status='rejected', decided_at=datetime('now','localtime') "
                     "WHERE id=?", (payment_id,))
        conn.commit()
        d = dict(p)
        d["status"] = "rejected"
        return d


@_serialized
def admin_extend_subscription(head_id: int, months: int, amount=None) -> str:
    """Оплата наличными — админ продлевает вручную (с записью в историю)."""
    with get_conn() as conn:
        new_until = _extend_head(conn, head_id, months, _today())
        _clear_branch_pending(conn, head_id, None)
        conn.execute("""
            INSERT INTO sub_payments (shop_id, kind, months, amount, method, status, new_until, decided_at)
            VALUES (?, 'extend', ?, ?, 'cash', 'confirmed', ?, datetime('now','localtime'))
        """, (head_id, int(months), amount, new_until))
        conn.commit()
        return new_until


@_serialized
def admin_set_paid_until(head_id: int, day: str = None):
    d = _parse_day(day) if day else None
    with get_conn() as conn:
        conn.execute("UPDATE shops SET paid_until=?, sub_notice=NULL, trial=0 WHERE id=?",
                     (d.strftime("%Y-%m-%d") if d else None, head_id))
        conn.commit()


@_serialized
def admin_set_lifetime(head_id: int, on: bool, amount=None):
    """Разовая покупка (∞). Сумму в сумах вписывает админ — она идёт в
    статистику доходов. Снятие ∞ отменяет запись о продаже."""
    with get_conn() as conn:
        conn.execute("UPDATE shops SET license_type=?, trial=0 WHERE id=?", ("lifetime" if on else "sub", head_id))
        conn.execute("UPDATE sub_payments SET status='cancelled' WHERE shop_id=? AND kind='lifetime' "
                     "AND status='confirmed'", (head_id,))
        if on:
            conn.execute("""
                INSERT INTO sub_payments (shop_id, kind, amount, method, status, note, decided_at)
                VALUES (?, 'lifetime', ?, 'cash', 'confirmed', 'разовая покупка', datetime('now','localtime'))
            """, (head_id, amount))
        conn.commit()


@_serialized
def admin_set_custom_price(head_id: int, price=None):
    with get_conn() as conn:
        conn.execute("UPDATE shops SET custom_price=? WHERE id=? AND role='shop'",
                     (int(price) if price else None, head_id))
        conn.commit()


@_serialized
def admin_set_payment_amount(payment_id: int, amount) -> bool:
    """Исправить сумму подтверждённой оплаты (наличные, перевод на карту, чек) —
    если в записи не та сумма, что точка реально заплатила. От неё же считается
    реферальный бонус, пока он не выплачен."""
    with get_conn() as conn:
        cur = conn.execute("UPDATE sub_payments SET amount=? WHERE id=? AND status='confirmed'",
                           (int(amount) if amount else None, payment_id))
        conn.commit()
        return cur.rowcount > 0


@_serialized
def admin_cancel_payment(payment_id: int) -> bool:
    """Убрать ошибочную запись об оплате из статистики (дату оплаты не
    трогает — её админ при необходимости правит кнопкой «Дата»)."""
    with get_conn() as conn:
        cur = conn.execute("UPDATE sub_payments SET status='cancelled' WHERE id=? AND status='confirmed'", (payment_id,))
        conn.commit()
        return cur.rowcount > 0


@_serialized
def set_branch_pending(branch_id: int, pending: bool):
    with get_conn() as conn:
        conn.execute("UPDATE shops SET branch_pending=? WHERE id=? AND role='branch'", (1 if pending else 0, branch_id))
        conn.commit()


@_serialized
def admin_mark_branch_paid(branch_id: int, amount=None) -> bool:
    """Филиал оплачен вручную (наличные или разово у бессрочной сети);
    сумму в сумах вписывает админ."""
    with get_conn() as conn:
        b = conn.execute("SELECT id, parent_shop_id FROM shops WHERE id=? AND role='branch'", (branch_id,)).fetchone()
        if not b:
            return False
        conn.execute("UPDATE shops SET branch_pending=0 WHERE id=?", (branch_id,))
        conn.execute("""
            INSERT INTO sub_payments (shop_id, kind, amount, branch_count, branch_ids, method, status, note, decided_at)
            VALUES (?, 'branches', ?, 1, ?, 'cash', 'confirmed', 'филиал оплачен вручную', datetime('now','localtime'))
        """, (b["parent_shop_id"], int(amount) if amount else None, json.dumps([branch_id])))
        conn.commit()
        return True


def new_branch_needs_payment(head: dict) -> bool:
    """Нужно ли новому филиалу ждать оплаты: да — у бессрочной сети (100 $
    разово) и у сети на подписке с заданной датой. Если дата ещё не задана
    (старый клиент), филиал работает сразу, как и раньше."""
    if not head:
        return False
    if (head.get("license_type") or "sub") == "lifetime":
        return True
    return bool(head.get("paid_until"))


# через сколько дней после конца пробного периода снова напомнить об оплате
# (на следующий день уходит обычное сообщение «пробный период закончился»)
TRIAL_FOLLOWUP_DAYS = (3, 7, 14, 30)


def get_due_sub_notices() -> list:
    """Для бота: кому из владельцев пора напомнить (за 5, 3, 1 день) или
    сообщить о блокировке. Каждое событие отправляется один раз."""
    today = _today()
    settings = get_platform_settings()
    grace = grace_days(settings)
    remind = _parse_remind_days(settings.get("remind_days")) or [5, 3, 1]
    out = []
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT * FROM shops WHERE role='shop' AND is_active=1 AND paid_until IS NOT NULL
              AND COALESCE(license_type, 'sub') != 'lifetime'
        """).fetchall()
    for r in rows:
        r = dict(r)
        until = _parse_day(r.get("paid_until"))
        if not until:
            continue
        left = (until - today).days
        if left in remind:
            code = f"d{left}"
        elif r.get("trial") and -left in TRIAL_FOLLOWUP_DAYS:
            # пробный закончился, а оплаты нет — ещё несколько напоминаний
            # со скидкой на первый месяц
            code = f"t{-left}"
        elif left < -grace:
            code = "blocked"
        else:
            continue
        key = f"{r['paid_until']}:{code}"
        if r.get("sub_notice") == key:
            continue
        if code == "blocked" and left < -grace - 3:
            continue  # о старых блокировках не пишем повторно (например, после восстановления базы)
        out.append({"shop": r, "code": code, "days_left": left, "key": key})
    return out


@_serialized
def mark_sub_notice(head_id: int, key: str):
    with get_conn() as conn:
        conn.execute("UPDATE shops SET sub_notice=? WHERE id=?", (key, head_id))
        conn.commit()


def get_income_stats() -> dict:
    """Для вкладки «Доходы» в админке: сколько точек на подписке, сколько
    денег приходит, кто скоро платит, кто не продлил."""
    today = _today()
    settings = get_platform_settings()
    with get_conn() as conn:
        heads = [dict(r) for r in conn.execute(
            "SELECT * FROM shops WHERE role='shop' ORDER BY shop_name COLLATE NOCASE").fetchall()]
        branches = [dict(r) for r in conn.execute(
            "SELECT id, parent_shop_id, is_active FROM shops WHERE role='branch'").fetchall()]
        pays = [dict(r) for r in conn.execute("""
            SELECT p.*, s.shop_name, s.username FROM sub_payments p LEFT JOIN shops s ON s.id = p.shop_id
            WHERE p.status IN ('confirmed', 'pending') ORDER BY COALESCE(p.decided_at, p.created_at) DESC, p.id DESC
        """).fetchall()]
    br_count = {}
    for b in branches:
        if b["is_active"]:
            br_count[b["parent_shop_id"]] = br_count.get(b["parent_shop_id"], 0) + 1

    counts = {"total": 0, "paying": 0, "lifetime": 0, "unset": 0, "blocked": 0, "soon": 0, "off": 0}
    mrr = 0
    expected, blocked = [], []
    for h in heads:
        counts["total"] += 1
        if not h.get("is_active"):
            counts["off"] += 1
            continue
        monthly = head_main_price(h, settings) + settings["price_branch"] * br_count.get(h["id"], 0)
        name = h.get("shop_name") or h["username"]
        if (h.get("license_type") or "sub") == "lifetime":
            counts["lifetime"] += 1
            continue
        until = _parse_day(h.get("paid_until"))
        if not until:
            counts["unset"] += 1
            continue
        left = (until - today).days
        if left < -grace_days(settings):
            counts["blocked"] += 1
            blocked.append({"id": h["id"], "name": name, "paid_until": until.strftime("%Y-%m-%d"),
                            "days": -left, "monthly": monthly})
            continue
        counts["paying"] += 1
        mrr += monthly
        if left <= 5:
            counts["soon"] += 1
        if left <= 30:
            expected.append({"id": h["id"], "name": name, "paid_until": until.strftime("%Y-%m-%d"),
                             "days": left, "monthly": monthly})
    expected.sort(key=lambda x: x["days"])
    blocked.sort(key=lambda x: x["days"])

    # деньги по месяцам (последние 12): «получено» — в месяц оплаты;
    # «в пересчёте» — оплата за N месяцев делится поровну на эти месяцы
    months = []
    d = today.replace(day=1)
    for i in range(11, -1, -1):
        months.append((d - relativedelta(months=i)).strftime("%Y-%m"))
    received = {m: 0 for m in months}
    spread = {m: 0 for m in months}
    terms = {1: 0, 3: 0, 6: 0, 12: 0}
    lifetime_sales = lifetime_sum = 0
    branch_cash = branch_cash_sum = 0
    pending_sum, pending_n = 0, 0
    journal = []
    for p in pays:
        if p["status"] == "pending":
            pending_sum += int(p.get("amount") or 0)
            pending_n += 1
            continue
        if p["kind"] == "lifetime":
            lifetime_sales += 1
            lifetime_sum += int(p.get("amount") or 0)
        if p["kind"] == "branches" and p.get("method") == "cash":
            branch_cash += 1
            branch_cash_sum += int(p.get("amount") or 0)
        amount = int(p.get("amount") or 0)
        day = (p.get("decided_at") or p.get("created_at") or "")[:10]
        ym = day[:7]
        if ym in received:
            received[ym] += amount
        if p["kind"] in ("extend", "both") and p.get("months"):
            if int(p["months"]) in terms:
                terms[int(p["months"])] += 1
            start = _parse_day(day)
            if start and amount:
                m = int(p["months"])
                part = amount / m
                for k in range(m):
                    key = (start.replace(day=1) + relativedelta(months=k)).strftime("%Y-%m")
                    if key in spread:
                        spread[key] += part
        elif ym in spread:
            spread[ym] += amount
        if len(journal) < 15:
            journal.append({"id": p["id"], "date": day, "name": p.get("shop_name") or p.get("username") or "—",
                            "kind": p["kind"], "months": p.get("months"), "amount": amount or None,
                            "method": p.get("method") or "card"})
    this_m = months[-1]
    prev_m = months[-2]
    return {
        "counts": counts,
        "mrr": mrr,
        "arr": mrr * 12,
        "this_month": received[this_m],
        "prev_month": received[prev_m],
        "year_total": sum(received.values()),
        "expected_30": sum(x["monthly"] for x in expected),
        "expected": expected,
        "blocked": blocked,
        "months": months,
        "received": [received[m] for m in months],
        "spread": [int(round(spread[m])) for m in months],
        "terms": terms,
        "lifetime_sales": lifetime_sales,
        "lifetime_sum": lifetime_sum,
        "branch_cash": branch_cash,
        "branch_cash_sum": branch_cash_sum,
        "pending": {"count": pending_n, "sum": pending_sum},
        "journal": journal,
        "price_main": settings["price_main"],
        "price_branch": settings["price_branch"],
    }


# ---------- Админка: «Доходы» (обзор, точки, оплаты) ----------
# Всё считается на сервере: даже при тысяче точек в браузер уходит только
# одна страница списка и готовые цифры.

INC_STATUSES = ("trial", "paying", "soon", "grace", "blocked", "lifetime", "unset", "off")
_KIND_MONEY = ("extend", "both", "branches", "lifetime")


def _inc_range(date_from=None, date_to=None):
    """Период «с — по» (включительно). По умолчанию — текущий месяц."""
    today = _today()
    f = _parse_day(date_from) or today.replace(day=1)
    t = _parse_day(date_to) or today
    if t < f:
        f, t = t, f
    if (t - f).days > 3700:
        f = t - timedelta(days=3700)
    return f, t


def _inc_heads(conn, settings):
    """Все главные точки с ценой в месяц, статусом и итогами по оплатам."""
    today = _today()
    grace = grace_days(settings)
    heads = [dict(r) for r in conn.execute(
        "SELECT id, username, shop_name, phone, address, client_group, is_active, created_at, paid_until, "
        "license_type, custom_price, trial, self_registered, last_period_months, notify_telegram_id "
        "FROM shops WHERE role='shop'").fetchall()]
    br_all, br_act, br_pend = {}, {}, {}
    for b in conn.execute("SELECT parent_shop_id, is_active, branch_pending FROM shops WHERE role='branch'").fetchall():
        pid = b["parent_shop_id"]
        br_all[pid] = br_all.get(pid, 0) + 1
        if b["is_active"]:
            br_act[pid] = br_act.get(pid, 0) + 1
        if b["branch_pending"]:
            br_pend[pid] = br_pend.get(pid, 0) + 1
    paid = {r["shop_id"]: dict(r) for r in conn.execute(f"""
        SELECT shop_id, COUNT(*) AS n, COALESCE(SUM(amount), 0) AS total,
               MAX(substr(COALESCE(decided_at, created_at), 1, 10)) AS last_day,
               MIN(substr(COALESCE(decided_at, created_at), 1, 10)) AS first_day
        FROM sub_payments WHERE status='confirmed' AND kind IN ({",".join("?" * len(_KIND_MONEY))})
        GROUP BY shop_id""", _KIND_MONEY).fetchall()}
    pend = {r["shop_id"]: dict(r) for r in conn.execute(
        "SELECT shop_id, id, amount, tg_file_id FROM sub_payments WHERE status='pending' ORDER BY id").fetchall()}
    for h in heads:
        hid = h["id"]
        h["name"] = h.get("shop_name") or h["username"]
        h["branches"] = br_act.get(hid, 0)
        h["branches_pending"] = br_pend.get(hid, 0)
        h["monthly"] = head_main_price(h, settings) + settings["price_branch"] * br_act.get(hid, 0)
        p = paid.get(hid) or {}
        h["paid_total"] = int(p.get("total") or 0)
        h["paid_count"] = int(p.get("n") or 0)
        h["last_paid"] = p.get("last_day")
        h["first_paid"] = p.get("first_day")
        pp = pend.get(hid)
        h["pending"] = {"id": pp["id"], "amount": pp.get("amount"), "has_receipt": bool(pp.get("tg_file_id"))} if pp else None
        until = _parse_day(h.get("paid_until"))
        h["days_left"] = (until - today).days if until else None
        lifetime = (h.get("license_type") or "sub") == "lifetime"
        if not h.get("is_active"):
            st = "off"
        elif lifetime:
            st = "lifetime"
        elif not until:
            st = "unset"
        elif h["days_left"] < -grace:
            st = "blocked"
        elif h["days_left"] < 0:
            st = "grace"
        elif h.get("trial"):
            st = "trial"
        elif h["days_left"] <= 7:
            st = "soon"
        else:
            st = "paying"
        h["status"] = st
        # платит ли эта точка сейчас (для дохода в месяц)
        h["earning"] = st in ("paying", "soon", "grace")
        h["has_tg"] = bool(h.get("notify_telegram_id"))
        h.pop("notify_telegram_id", None)
    return heads


def _inc_pays(conn, f=None, t=None):
    q = ("SELECT p.id, p.shop_id, p.kind, p.months, p.discount, p.amount, p.branch_count, p.method, p.status, "
         "p.new_until, p.note, p.created_at, p.decided_at, p.tg_file_id, s.shop_name, s.username, s.client_group "
         "FROM sub_payments p LEFT JOIN shops s ON s.id = p.shop_id WHERE p.status='confirmed'")
    args = []
    if f:
        q += " AND substr(COALESCE(p.decided_at, p.created_at), 1, 10) >= ?"
        args.append(f.strftime("%Y-%m-%d"))
    if t:
        q += " AND substr(COALESCE(p.decided_at, p.created_at), 1, 10) <= ?"
        args.append(t.strftime("%Y-%m-%d"))
    return [dict(r) for r in conn.execute(q, args).fetchall()]


def _pay_day(p):
    return (p.get("decided_at") or p.get("created_at") or "")[:10]


def get_income_overview(date_from=None, date_to=None) -> dict:
    """Обзор доходов за период + сравнение с прошлым таким же периодом."""
    settings = get_platform_settings()
    today = _today()
    f, t = _inc_range(date_from, date_to)
    span = (t - f).days + 1
    pf, pt = f - timedelta(days=span), f - timedelta(days=1)
    with get_conn() as conn:
        heads = _inc_heads(conn, settings)
        cur = _inc_pays(conn, f, t)
        prev = _inc_pays(conn, pf, pt)
        # с запасом в 35 месяцев: оплата за год, внесённая раньше этих 12 месяцев,
        # «в пересчёте на месяц» ещё приходится на них
        year = _inc_pays(conn, today.replace(day=1) - relativedelta(months=11 + 35), today)
        pend = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS s FROM sub_payments "
                            "WHERE status='pending'").fetchone()
        try:
            ref = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(reward_amount), 0) AS s FROM referral_rewards "
                               "WHERE status='pending'").fetchone()
            ref = {"count": ref["n"], "sum": ref["s"]}
        except sqlite3.Error:
            ref = {"count": 0, "sum": 0}

    def money(rows):
        rows = [r for r in rows if r["kind"] in _KIND_MONEY]
        return sum(int(r.get("amount") or 0) for r in rows), len(rows)

    rec, n = money(cur)
    prec, pn = money(prev)
    by_method = {"cash": 0, "card": 0, "hamyon": 0}
    by_kind = {"extend": 0, "both": 0, "branches": 0, "lifetime": 0}
    terms = {m: 0 for m in SUB_TERMS}
    days = {}
    for p in cur:
        if p["kind"] not in _KIND_MONEY:
            continue
        a = int(p.get("amount") or 0)
        m = p.get("method") or "card"
        by_method[m if m in by_method else "card"] += a
        by_kind[p["kind"]] = by_kind.get(p["kind"], 0) + a
        if p["kind"] in ("extend", "both") and p.get("months") and int(p["months"]) in terms:
            terms[int(p["months"])] += 1
        d = _pay_day(p)
        days[d] = days.get(d, 0) + a

    # серия по дням периода (для графика) — если период не больше 92 дней
    daily = []
    if span <= 92:
        for i in range(span):
            d = (f + timedelta(days=i)).strftime("%Y-%m-%d")
            daily.append([d, days.get(d, 0)])

    # 12 месяцев: получено и «в пересчёте на месяц»
    months = [(today.replace(day=1) - relativedelta(months=i)).strftime("%Y-%m") for i in range(11, -1, -1)]
    received = {m: 0 for m in months}
    spread = {m: 0.0 for m in months}
    for p in year:
        if p["kind"] not in _KIND_MONEY:
            continue
        a = int(p.get("amount") or 0)
        day = _pay_day(p)
        ym = day[:7]
        if ym in received:
            received[ym] += a
        if p["kind"] in ("extend", "both") and p.get("months") and a:
            start = _parse_day(day)
            k_m = int(p["months"])
            for k in range(k_m):
                key = (start.replace(day=1) + relativedelta(months=k)).strftime("%Y-%m")
                if key in spread:
                    spread[key] += a / k_m
        elif ym in spread:
            spread[ym] += a

    counts = {s: 0 for s in INC_STATUSES}
    mrr = paying = 0
    groups = {}
    new_paying, churned, lost = [], [], 0
    trial_total = trial_paid = 0
    forecast = []
    fc_months = [(today.replace(day=1) + relativedelta(months=i)) for i in range(3)]
    fc = {m.strftime("%Y-%m"): {"sum": 0, "count": 0} for m in fc_months}
    grace = grace_days(settings)
    for h in heads:
        counts[h["status"]] += 1
        g = h.get("client_group") or ""
        gr = groups.setdefault(g, {"name": g, "shops": 0, "paying": 0, "mrr": 0, "received": 0, "branches": 0})
        gr["shops"] += 1
        gr["branches"] += h["branches"]
        if h["earning"]:
            mrr += h["monthly"]
            paying += 1
            gr["paying"] += 1
            gr["mrr"] += h["monthly"]
        if h.get("first_paid") and f.strftime("%Y-%m-%d") <= h["first_paid"] <= t.strftime("%Y-%m-%d"):
            new_paying.append(h["id"])
        until = _parse_day(h.get("paid_until"))
        if (h["status"] == "blocked" and until and f <= until + timedelta(days=grace) + timedelta(days=1) <= t + timedelta(days=1)):
            churned.append({"id": h["id"], "name": h["name"], "paid_until": h["paid_until"], "monthly": h["monthly"],
                            "trial": bool(h.get("trial"))})
            if not h.get("trial"):
                lost += h["monthly"]
        created = (h.get("created_at") or "")[:10]
        if h.get("self_registered") and created and f.strftime("%Y-%m-%d") <= created <= t.strftime("%Y-%m-%d"):
            trial_total += 1
            if h.get("paid_count"):
                trial_paid += 1
        if h["earning"] and until:
            key = until.strftime("%Y-%m")
            if key in fc:
                per = int(h.get("last_period_months") or 1)
                disc = 0 if h.get("custom_price") else _sub_discount(settings, per)
                fc[key]["sum"] += _round_k(h["monthly"] * per * (100 - disc) / 100.0)
                fc[key]["count"] += 1
    for p in cur:
        g = p.get("client_group") or ""
        if g in groups and p["kind"] in _KIND_MONEY:
            groups[g]["received"] += int(p.get("amount") or 0)
    grp = sorted(groups.values(), key=lambda x: (-x["mrr"], -x["received"], x["name"]))
    churn_base = paying + len([c for c in churned if not c["trial"]])
    for m in fc_months:
        k = m.strftime("%Y-%m")
        forecast.append({"month": k, "sum": fc[k]["sum"], "count": fc[k]["count"]})
    return {
        "from": f.strftime("%Y-%m-%d"), "to": t.strftime("%Y-%m-%d"), "days": span,
        "prev_from": pf.strftime("%Y-%m-%d"), "prev_to": pt.strftime("%Y-%m-%d"),
        "received": rec, "payments": n, "avg": int(rec / n) if n else 0,
        "prev_received": prec, "prev_payments": pn,
        "by_method": by_method, "by_kind": by_kind, "terms": terms, "daily": daily,
        "months": months, "months_received": [received[m] for m in months],
        "months_spread": [int(round(spread[m])) for m in months],
        "mrr": mrr, "arr": mrr * 12, "paying": paying, "arpu": int(mrr / paying) if paying else 0,
        "counts": counts, "total_shops": len(heads),
        "new_paying": len(new_paying),
        "churned": churned[:50], "churned_count": len(churned), "lost_mrr": lost,
        "churn_pct": round(len([c for c in churned if not c["trial"]]) * 100.0 / churn_base, 1) if churn_base else 0,
        "trial_total": trial_total, "trial_paid": trial_paid,
        "trial_conv": round(trial_paid * 100.0 / trial_total) if trial_total else None,
        "forecast": forecast,
        "groups": grp[:30], "groups_count": len(grp),
        "pending": {"count": pend["n"], "sum": pend["s"]},
        "ref_owed": ref,
        "grace_days": grace,
    }


def list_income_shops(q: str = "", status: str = "all", group: str = None, sort: str = "until",
                      page: int = 1, per: int = 50) -> dict:
    """Список главных точек для «Доходы → Точки»: поиск, фильтр, сортировка, страницы."""
    settings = get_platform_settings()
    with get_conn() as conn:
        heads = _inc_heads(conn, settings)
    counts = {s: 0 for s in INC_STATUSES}
    counts["all"] = len(heads)
    counts["check"] = 0
    for h in heads:
        counts[h["status"]] += 1
        if h["pending"] or h["branches_pending"]:
            counts["check"] += 1
    ql = (q or "").strip().lower()
    digits = re.sub(r"\D", "", ql)
    rows = []
    for h in heads:
        if status and status != "all":
            if status == "check":
                if not (h["pending"] or h["branches_pending"]):
                    continue
            elif status == "attention":
                if h["status"] not in ("soon", "grace", "blocked", "trial"):
                    continue
            elif h["status"] != status:
                continue
        if group is not None and group != "*" and (h.get("client_group") or "") != group:
            continue
        if ql:
            hay = " ".join(str(h.get(k) or "") for k in ("name", "username", "address", "client_group")).lower()
            ph = re.sub(r"\D", "", str(h.get("phone") or ""))
            if ql not in hay and not (digits and len(digits) >= 3 and digits in ph):
                continue
        rows.append(h)
    big = 10 ** 9
    keys = {
        "until": lambda h: (h["days_left"] if h["days_left"] is not None else big, h["name"].lower()),
        "name": lambda h: h["name"].lower(),
        "monthly": lambda h: (-h["monthly"], h["name"].lower()),
        "paid": lambda h: (-h["paid_total"], h["name"].lower()),
        "new": lambda h: tuple(-ord(c) for c in (h.get("created_at") or "")),
        "last": lambda h: tuple(-ord(c) for c in (h.get("last_paid") or "")),
    }
    rows.sort(key=keys.get(sort, keys["until"]))
    per = max(10, min(200, int(per or 50)))
    pages = max(1, (len(rows) + per - 1) // per)
    page = max(1, min(pages, int(page or 1)))
    chunk = rows[(page - 1) * per: page * per]
    return {
        "rows": chunk, "total": len(rows), "page": page, "pages": pages, "per": per,
        "counts": counts,
        "sum_monthly": sum(h["monthly"] for h in rows if h["earning"]),
        "groups": sorted({h.get("client_group") or "" for h in heads}),
        "ids": [h["id"] for h in rows],
    }


def list_income_payments(date_from=None, date_to=None, method: str = "", kind: str = "", status: str = "confirmed",
                         q: str = "", page: int = 1, per: int = 100) -> dict:
    f, t = _inc_range(date_from, date_to)
    q_sql = ("SELECT p.id, p.shop_id, p.kind, p.months, p.discount, p.amount, p.branch_count, p.method, p.status, "
             "p.new_until, p.note, p.created_at, p.decided_at, p.tg_file_id, s.shop_name, s.username "
             "FROM sub_payments p LEFT JOIN shops s ON s.id = p.shop_id "
             "WHERE substr(COALESCE(p.decided_at, p.created_at), 1, 10) BETWEEN ? AND ?")
    args = [f.strftime("%Y-%m-%d"), t.strftime("%Y-%m-%d")]
    if status == "all":
        q_sql += " AND p.status IN ('confirmed', 'pending', 'rejected', 'cancelled')"
    elif status in ("confirmed", "pending", "rejected", "cancelled"):
        q_sql += " AND p.status=?"
        args.append(status)
    if method in ("cash", "card", "hamyon"):
        q_sql += " AND COALESCE(p.method, 'card')=?"
        args.append(method)
    if kind in _KIND_MONEY:
        q_sql += " AND p.kind=?"
        args.append(kind)
    if q and q.strip():
        q_sql += " AND (ulower(COALESCE(s.shop_name, '')) LIKE ? OR ulower(COALESCE(s.username, '')) LIKE ?)"
        like = "%" + q.strip().lower() + "%"
        args += [like, like]
    q_sql += " ORDER BY COALESCE(p.decided_at, p.created_at) DESC, p.id DESC"
    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute(q_sql, args).fetchall()]
    total_sum = sum(int(r.get("amount") or 0) for r in rows if r["status"] == "confirmed")
    per = max(20, min(500, int(per or 100)))
    pages = max(1, (len(rows) + per - 1) // per)
    page = max(1, min(pages, int(page or 1)))
    chunk = rows[(page - 1) * per: page * per]
    for r in chunk:
        r["day"] = _pay_day(r)
        r["name"] = r.get("shop_name") or r.get("username") or "—"
        r["has_receipt"] = bool(r.pop("tg_file_id", None))
    return {"rows": chunk, "total": len(rows), "sum": total_sum, "page": page, "pages": pages,
            "from": f.strftime("%Y-%m-%d"), "to": t.strftime("%Y-%m-%d")}


def get_income_shop(head_id: int) -> dict:
    """Карточка точки во вкладке «Доходы»: данные, филиалы, все оплаты."""
    settings = get_platform_settings()
    with get_conn() as conn:
        heads = [h for h in _inc_heads(conn, settings) if h["id"] == head_id]
        if not heads:
            return None
        pays = [dict(r) for r in conn.execute(
            "SELECT id, kind, months, discount, amount, branch_count, method, status, new_until, note, "
            "created_at, decided_at, tg_file_id FROM sub_payments WHERE shop_id=? "
            "AND status IN ('confirmed', 'pending', 'rejected', 'cancelled') "
            "ORDER BY COALESCE(decided_at, created_at) DESC, id DESC LIMIT 100",
            (head_id,)).fetchall()]
        branches = [dict(r) for r in conn.execute(
            "SELECT id, shop_name, username, is_active, branch_pending FROM shops WHERE parent_shop_id=? "
            "AND role='branch' ORDER BY shop_name COLLATE NOCASE", (head_id,)).fetchall()]
    for p in pays:
        p["day"] = _pay_day(p)
        p["has_receipt"] = bool(p.pop("tg_file_id", None))
    return {"shop": heads[0], "payments": pays, "branches": branches}


@_serialized
def admin_add_days(head_id: int, days: int) -> str:
    """Подарить дни (или убрать, если days < 0) без записи об оплате.
    Если оплата уже закончилась — дни считаются от сегодня."""
    with get_conn() as conn:
        row = conn.execute("SELECT paid_until FROM shops WHERE id=? AND role='shop'", (head_id,)).fetchone()
        if not row:
            return None
        today = _today()
        until = _parse_day(row["paid_until"])
        base = until if (until and (until >= today or days < 0)) else today
        new_until = (base + timedelta(days=int(days))).strftime("%Y-%m-%d")
        conn.execute("UPDATE shops SET paid_until=?, sub_notice=NULL WHERE id=?", (new_until, head_id))
        conn.commit()
        return new_until


@_serialized
def admin_record_payment(head_id: int, months: int, amount, note: str = None, method: str = "cash",
                         day: str = None) -> str:
    """Записать оплату вручную: продлить на months и сохранить сумму.
    day — дата оплаты для статистики (по умолчанию сегодня)."""
    d = _parse_day(day) or _today()
    with get_conn() as conn:
        new_until = _extend_head(conn, head_id, months, _today())
        _clear_branch_pending(conn, head_id, None)
        conn.execute("""
            INSERT INTO sub_payments (shop_id, kind, months, amount, method, status, new_until, note, created_at, decided_at)
            VALUES (?, 'extend', ?, ?, ?, 'confirmed', ?, ?, ?, ?)
        """, (head_id, int(months), int(amount) if amount else None, method if method in ("cash", "card") else "cash",
              new_until, (note or "").strip()[:200] or None,
              d.strftime("%Y-%m-%d") + " 12:00:00", d.strftime("%Y-%m-%d") + " 12:00:00"))
        conn.commit()
        return new_until


def income_telegram_targets(ids: list) -> list:
    if not ids:
        return []
    ids = [int(x) for x in ids][:2000]
    with get_conn() as conn:
        rows = conn.execute(f"SELECT id, shop_name, username, notify_telegram_id, language FROM shops "
                            f"WHERE role='shop' AND id IN ({','.join('?' * len(ids))})", ids).fetchall()
    return [dict(r) for r in rows]



# ---------- Админка: карта точек с аналитикой ----------

def get_map_points(days: int = 30) -> dict:
    """Все точки и филиалы платформы для карты в админке: координаты,
    статус подписки и дата последней активности (последней записи в
    программе) — и больше НИЧЕГО.

    Выручку, число замен, клиентов, средний чек и т.п. по точкам админ
    платформы не получает: это данные точки (см. соглашение
    docs/foydalanish_shartlari_uz.md, раздел 5.2). Параметр days оставлен
    для совместимости со старым интерфейсом."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    grace = grace_days(get_platform_settings())
    with get_conn() as conn:
        shops = conn.execute("""
            SELECT s.id, s.shop_name, s.username, s.role, s.parent_shop_id, s.client_group,
                   s.address, s.phone, s.hours, s.lat, s.lon, s.is_active,
                   s.paid_until AS own_paid_until, s.license_type AS own_license,
                   p.paid_until AS par_paid_until, p.license_type AS par_license,
                   p.shop_name AS parent_name, p.username AS parent_username,
                   (SELECT COUNT(*) FROM shops b WHERE b.parent_shop_id = s.id AND b.role='branch') AS branch_count
            FROM shops s LEFT JOIN shops p ON p.id = s.parent_shop_id
            WHERE s.role IN ('shop', 'branch')
        """).fetchall()
        stats = conn.execute("""
            SELECT c.shop_id, MAX(CASE WHEN oc.change_date <= :t THEN oc.change_date END) AS last_date
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            GROUP BY c.shop_id
        """, {"t": today}).fetchall()
    by_shop = {r["shop_id"]: dict(r) for r in stats}
    points = []
    for s in shops:
        d = dict(s)
        st = by_shop.get(d["id"], {})
        last = st.get("last_date")
        days_idle = None
        if last:
            try:
                days_idle = (now.date() - datetime.strptime(last[:10], "%Y-%m-%d").date()).days
            except ValueError:
                days_idle = None
        if d["role"] == "branch":
            kind = "branch"
        elif d["branch_count"]:
            kind = "main"
        else:
            kind = "single"
        # подписка: филиал платит вместе с главной точкой
        if d["role"] == "branch" and d.get("parent_shop_id"):
            lic, paid_raw = d.get("par_license"), d.get("par_paid_until")
        else:
            lic, paid_raw = d.get("own_license"), d.get("own_paid_until")
        for k in ("own_paid_until", "own_license", "par_paid_until", "par_license"):
            d.pop(k, None)
        sub_until = _parse_day(paid_raw)
        sub_left = (sub_until - _today()).days if sub_until else None
        if (lic or "sub") == "lifetime":
            sub_status = "paid"
        elif sub_until is None:
            sub_status = "unset"
        elif sub_left < -grace:        # дни отсрочки — как в «Доходах» и у самой точки
            sub_status = "blocked"
        elif sub_left <= 5:
            sub_status = "soon"
        else:
            sub_status = "paid"
        d.update({
            "sub_status": sub_status,
            "sub_lifetime": (lic or "sub") == "lifetime",
            "sub_until": sub_until.strftime("%Y-%m-%d") if sub_until else None,
            "sub_left": sub_left,
            "kind": kind,
            "is_active": bool(d["is_active"]),
            "last_date": last,
            "days_idle": days_idle,
        })
        points.append(d)
    return {"days": days, "date_to": today, "points": points}


@_serialized
def set_shop_location(shop_id: int, lat, lon) -> bool:
    """Ставит (или убирает, если None) координаты точки или филиала — из
    карты в админке. Пользователей-админов не трогает."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE shops SET lat=?, lon=? WHERE id=? AND role IN ('shop', 'branch')",
            (lat, lon, shop_id))
        conn.commit()
        return cur.rowcount > 0


# ---------- Админка: аналитика продаж, чистка названий, проверка цен ----------
#
# Данные точек НЕ меняются. Названия товаров, как их вписала точка,
# пропускаются через «автоочистку» (регистр, кириллица → латиница, похожие
# буквы, вязкость 5-30 → 5W30, лишние слова «масло», «4л»…) и через словарь
# соответствий name_aliases, который заполняет админ на экране
# «Сопоставление». Словарь можно исправить в любой момент — аналитика
# сразу пересчитается, в том числе за прошлое.

import re as _re
from difflib import SequenceMatcher as _SM


def _migrate_name_aliases(conn):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS name_aliases (
        raw_key TEXT PRIMARY KEY,
        brand TEXT,
        product TEXT,
        status TEXT NOT NULL DEFAULT 'ok',
        updated_at TEXT DEFAULT (datetime('now'))
    )
    """)
    conn.commit()


# Бренды MITAL — подсвечиваются в аналитике и считаются в «доле MITAL».
# Чтобы добавить бренд, впиши его ЗАГЛАВНЫМИ буквами так же, как в KNOWN_BRANDS.
MITAL_BRANDS = {"MITANOL", "LIMAN OIL", "MATTEX", "DELPIN", "ECO FILTER", "MITAL"}

# Известные бренды: правильное имя → другие написания (уже после перевода в
# латиницу). Похожие с опечатками («MITONOL», «LUKOYL») находятся сами.
KNOWN_BRANDS = {
    "MITANOL": ["MITANOL", "MITANOIL"],
    "LIMAN OIL": ["LIMAN OIL", "LIMAN"],
    "MATTEX": ["MATTEX", "MATEX"],
    "DELPIN": ["DELPIN", "DELFIN"],
    "ECO FILTER": ["ECO FILTER", "ECOFILTER", "EKO FILTER", "EKOFILTER", "EKO FILTR", "ECO FILTR"],
    "MITAL": ["MITAL"],
    "LUKOIL": ["LUKOIL", "LUKOYL"],
    "SHELL": ["SHELL", "SHEL"],
    "MOBIL": ["MOBIL", "MOBIL 1", "MOBIL1"],
    "CASTROL": ["CASTROL", "KASTROL"],
    "TOTAL": ["TOTAL", "TOTALENERGIES", "TOTAL ENERGIES"],
    "MOTUL": ["MOTUL"],
    "AVANTOL": ["AVANTOL"],
    "ZIC": ["ZIC", "ZIK"],
    "KIXX": ["KIXX", "KIKS", "KIX"],
    "ROSNEFT": ["ROSNEFT", "ROSNEFT'"],
    "G-ENERGY": ["G ENERGY", "GENERGY", "DJI ENERJI"],
    "GAZPROMNEFT": ["GAZPROMNEFT", "GAZPROM"],
    "LIQUI MOLY": ["LIQUI MOLY", "LIQUIMOLY", "LIKVI MOLI", "LIKVIMOLI"],
    "MANNOL": ["MANNOL", "MANOL"],
    "ENEOS": ["ENEOS"],
    "IDEMITSU": ["IDEMITSU", "IDEMITSY"],
    "PETRONAS": ["PETRONAS"],
    "VALVOLINE": ["VALVOLINE"],
    "ELF": ["ELF"],
    "SINTEC": ["SINTEC", "SINTEK"],
    "HI-GEAR": ["HI GEAR", "HIGEAR"],
    "S-OIL": ["S OIL", "SOIL", "S OIL SEVEN", "S SEVEN", "SOIL SEVEN"],
    "ADDINOL": ["ADDINOL"],
    "XADO": ["XADO", "HADO"],
    "FELIX": ["FELIX", "FELIKS"],
    "SIBIRSKIY": ["SIBIRSKIY", "SIBIRSKI"],
    "MANN": ["MANN", "MANN FILTER", "MAN FILTER"],
    "MAHLE": ["MAHLE"],
    "BOSCH": ["BOSCH", "BOSH"],
    "SAKURA": ["SAKURA"],
    "VIC": ["VIC"],
    "FILTRON": ["FILTRON"],
    "TOYOTA": ["TOYOTA"],
    "HYUNDAI": ["HYUNDAI", "HUNDAI", "XYUNDAY"],
    "GM": ["GM", "GENERAL MOTORS"],
    "CHEVROLET": ["CHEVROLET", "SHEVROLE"],
    "UZAUTO": ["UZAUTO"],
}

# Слова, которые не являются брендом/товаром — убираются из названия.
_NOISE = {"MASLO", "MOY", "MOYI", "MOTORNOE", "MOTORNOYE", "KANISTRA", "BUTYLKA", "LITR", "LITRA", "LITROV",
          "L", "LT", "LTR", "SHT", "SHTUK", "ORIGINAL", "ORIG", "NOVYY", "NOVIY", "ZAMENA", "FILTR", "FILTRI",
          "FILTER", "FILTERS", "MASLYANYY", "MASLYANIY", "VOZDUSHNYY", "SALONNYY", "TOPLIVNYY", "ANTIFRIZ",
          "TORMOZNAYA", "ZHIDKOST", "JIDKOST", "OIL"}
# Обозначения классов и типов — не бренды (для поиска бренда пропускаются).
_GRADES = {"API", "SAE", "ACEA", "ILSAC", "SL", "SM", "SN", "SP", "SJ", "CF", "CI", "CK", "CH", "SG", "GL",
           "ATF", "DEXRON", "DEX", "MULTI", "SYNT", "SINT", "SYNTHETIC", "SINTETIKA", "SINTETIK",
           "POLUSINTETIKA", "POLUSINTETIK", "SEMI", "MINERAL", "MINERALKA", "FULLY", "FULL", "ULTRA",
           "SUPER", "EXTRA", "PREMIUM", "PRO", "PLUS", "LONG", "LIFE", "G11", "G12", "G13", "DOT", "DOT4",
           "DOT3", "ECO", "KRASNIY", "KRASNYY", "KRASNYI", "ZELENYY", "ZELENIY", "ZELENYI", "SINIY", "SINIIY",
           "ROZOVYY", "QIZIL", "YASHIL", "KOK", "RED", "GREEN", "BLUE", "PINK", "YELLOW"}

_HOMOGLYPH = str.maketrans({"А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O",
                            "Р": "P", "С": "C", "Т": "T", "Х": "X", "У": "Y", "І": "I"})
_TRANSLIT = {"А": "A", "Б": "B", "В": "V", "Г": "G", "Д": "D", "Е": "E", "Ж": "J", "З": "Z", "И": "I",
             "Й": "Y", "К": "K", "Л": "L", "М": "M", "Н": "N", "О": "O", "П": "P", "Р": "R", "С": "S",
             "Т": "T", "У": "U", "Ф": "F", "Х": "H", "Ц": "TS", "Ч": "CH", "Ш": "SH", "Щ": "SH", "Ъ": "",
             "Ы": "I", "Ь": "", "Э": "E", "Ю": "YU", "Я": "YA", "Ў": "O", "Қ": "K", "Ғ": "G", "Ҳ": "H",
             "І": "I"}
_CYR = _re.compile(r"[А-ЯЁЎҚҒҲІ]")
_LAT = _re.compile(r"[A-Z]")

_ALIAS_MAP = {}
for _canon, _als in KNOWN_BRANDS.items():
    for _a in _als + [_canon]:
        _ALIAS_MAP[" ".join(_a.replace("-", " ").split())] = _canon


def _translit_token(tok: str) -> str:
    if not _CYR.search(tok):
        return tok
    if _LAT.search(tok) or any(ch.isdigit() for ch in tok):
        # слово набрано латиницей, но с «похожими» русскими буквами (MITANОL)
        tok = tok.translate(_HOMOGLYPH)
        if not _CYR.search(tok):
            return tok
    return "".join(_TRANSLIT.get(ch, ch) for ch in tok)


def _clean_tokens(label: str, keep_noise: bool = False) -> list:
    """«масло Митанол 5-30 SL 4л» → ['MITANOL', '5W30', 'SL'].
    keep_noise=True — оставить слова вроде FILTER/OIL: они нужны, чтобы
    узнать бренды «ECO FILTER», «LIMAN OIL»."""
    s = (label or "").upper().replace("Ё", "Е")
    s = _re.sub(r"(?<![A-ZА-Я0-9])(\d+(?:[.,]\d+)?)\s*(?:L|Л|LT|LTR|ЛИТР[А-Я]*|LITR[A-Z]*)(?![A-ZА-Я])", " ", s)
    s = _re.sub(r"\b(0|5|10|15|20|25)\s*[WВV]\s*[-/]?\s*(8|16|20|30|40|50|60)\b", r"\1W\2", s)
    s = _re.sub(r"\b(0|5|10|15|20|25)\s*[-/]\s*(20|30|40|50|60)\b", r"\1W\2", s)
    s = _re.sub(r"[^0-9A-ZА-ЯЁЎҚҒҲІ]+", " ", s)
    out = []
    for tok in s.split():
        tok = _translit_token(tok)
        tok = _re.sub(r"(?<=[A-Z])0(?=[A-Z])", "O", tok)  # MITAN0L → MITANOL
        if not tok or (tok in _NOISE and not keep_noise):
            continue
        out.append(tok)
    return out


def _known_brand_map():
    """Словарь написаний брендов: встроенный + бренды, подтверждённые админом."""
    m = dict(_ALIAS_MAP)
    with get_conn() as conn:
        for r in conn.execute("SELECT DISTINCT brand FROM name_aliases WHERE status='ok' AND brand IS NOT NULL AND brand != ''"):
            b = " ".join(r["brand"].upper().replace("-", " ").split())
            m.setdefault(b, r["brand"].upper())
    return m


def _is_candidate(tok: str) -> bool:
    return len(tok) >= 2 and tok.isalpha() and tok not in _GRADES and tok not in _NOISE


def _detect_brand(tokens: list, bmap: dict):
    """Ищет бренд в словах названия. Возвращает (бренд, сколько слов он занял,
    позиция, уверенность 0..1, статус): exact — точно; auto — опечатка,
    исправлено автоматически; suggest — похоже, нужна проверка; unknown."""
    if not tokens:
        return "", 0, 0, 1.0, "nobrand"
    for i in range(len(tokens)):
        for n in (3, 2, 1):
            if i + n <= len(tokens):
                cand = " ".join(tokens[i:i + n])
                if cand in bmap:
                    return bmap[cand], n, i, 1.0, "exact"
                glued = "".join(tokens[i:i + n])
                if n > 1 and glued in bmap:
                    return bmap[glued], n, i, 1.0, "exact"
    best = (0.0, "", 0, 0)
    keys = [k for k in bmap if len(k.replace(" ", "")) >= 4]
    for i in range(len(tokens)):
        for n in (2, 1):
            if i + n > len(tokens) or not all(_is_candidate(t) for t in tokens[i:i + n]):
                continue
            cand = " ".join(tokens[i:i + n])
            if len(cand.replace(" ", "")) < 4:
                continue
            for k in keys:
                r = _SM(None, cand, k).ratio()
                if r > best[0]:
                    best = (r, bmap[k], n, i)
    if best[0] >= 0.85 and best[1][:1] == tokens[best[3]][:1]:
        return best[1], best[2], best[3], round(best[0], 2), "auto"
    first = next((i for i, t in enumerate(tokens) if _is_candidate(t)), None)
    if best[0] >= 0.72:
        return best[1], best[2], best[3], round(best[0], 2), "suggest"
    if first is None:
        return "", 0, 0, 1.0, "nobrand"
    return tokens[first], 1, first, 0.0, "unknown"


def _resolve_name(label: str, bmap: dict, aliases: dict, cache: dict) -> dict:
    """Что на самом деле продано: бренд, товар (для показа) и ключ товара
    (одинаковый для «MITANOL SL 5W30» и «Митанол 5-30 SL»)."""
    if label in cache:
        return cache[label]
    full = _clean_tokens(label, keep_noise=True)
    tokens = [t for t in full if t not in _NOISE]
    raw_key = " ".join(tokens)
    al = aliases.get(raw_key)
    if al:
        if al["status"] == "nobrand":
            res = {"raw": raw_key, "brand": "", "product": al.get("product") or raw_key,
                   "status": "mapped", "sug": None, "conf": 1.0}
        else:
            brand = (al.get("brand") or "").upper()
            product = al.get("product") or " ".join([brand] + [t for t in tokens if t not in brand.split()])
            res = {"raw": raw_key, "brand": brand, "product": product.strip(), "status": "mapped",
                   "sug": None, "conf": 1.0}
    else:
        brand, n, pos, conf, status = _detect_brand(full, bmap)
        rest = [t for t in (full[:pos] + full[pos + n:] if n else full) if t not in _NOISE]
        if status in ("exact", "auto"):
            product = " ".join([brand] + rest)
            res = {"raw": raw_key, "brand": brand, "product": product, "status": status, "sug": None, "conf": conf}
        elif status == "suggest":
            res = {"raw": raw_key, "brand": full[pos] if full else "", "product": raw_key, "status": status,
                   "sug": {"brand": brand, "product": " ".join([brand] + rest)}, "conf": conf}
        else:
            res = {"raw": raw_key, "brand": brand, "product": raw_key, "status": status, "sug": None, "conf": conf}
    ptoks = _clean_tokens(res["product"])
    btoks = res["brand"].replace("-", " ").split()
    res["pkey"] = " ".join(btoks + sorted(t for t in ptoks if t not in btoks)) or raw_key
    cache[label] = res
    return res


def _load_aliases() -> dict:
    with get_conn() as conn:
        return {r["raw_key"]: dict(r) for r in conn.execute("SELECT * FROM name_aliases").fetchall()}


def _scan_lines(date_from: str, date_to: str) -> list:
    """Все проданные товары за период по всем точкам — по одной строке на
    позицию, с распознанным брендом/товаром. Работа и услуги («Прочее» без
    товара со склада) пропускаются."""
    import i18n
    name_to_key = {}
    for lang_texts in i18n.TEXTS.values():
        for k in BRAND_CATEGORY_ORDER:
            if k in lang_texts:
                name_to_key[lang_texts[k]] = k
    other_prefixes = tuple(f"{t.get('other_prefix', '')}:" for t in i18n.TEXTS.values())
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.id, oc.change_date, c.shop_id, oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE oc.change_date >= ? AND oc.change_date <= ? AND oc.items_json IS NOT NULL
        """, (date_from, date_to)).fetchall()
    bmap = _known_brand_map()
    aliases = _load_aliases()
    cache = {}
    lines = []
    for r in rows:
        try:
            items = json.loads(r["items_json"]) or []
        except (TypeError, ValueError):
            continue
        for item in items:
            if not isinstance(item, dict) or item.get("own"):
                continue
            cat = _item_category_key(item, name_to_key)
            pid = item.get("product_id")
            if cat == "other":
                if not pid:
                    continue
                label = (item.get("name") or "").strip()
                for pref in other_prefixes:
                    if label.startswith(pref):
                        label = label[len(pref):].strip()
                        break
            else:
                label = (item.get("brand") or "").strip()
            label = " ".join(label.split())
            try:
                qty = float(item.get("qty") or 0)
                total = float(item.get("total") or 0)
            except (TypeError, ValueError):
                continue
            if qty <= 0 and total <= 0:
                continue
            cp = item.get("cost_price")
            try:
                cp = float(cp) if cp is not None else None
            except (TypeError, ValueError):
                cp = None
            res = _resolve_name(label, bmap, aliases, cache)
            lines.append({"id": r["id"], "date": r["change_date"], "s": r["shop_id"], "c": cat, "label": label,
                          "qty": qty, "total": total, "cp": cp if cp and cp > 0 else None,
                          "stock": bool(pid), "res": res})
    return lines


def _median(vals):
    vals = sorted(vals)
    n = len(vals)
    if not n:
        return None
    return vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2


PRICE_HIGH = 2.0   # цена дороже обычной по сети в 2+ раза — подозрительно
PRICE_LOW = 0.5    # дешевле обычной в 2+ раза — подозрительно


def _price_check(lines: list):
    """Помечает строки с подозрительной ценой продажи или закупки: сильно
    отличается от обычной (медианной) цены этого же товара по сети, или
    закупка дороже продажи в 1,5 раза (цена за коробку вместо штуки)."""
    sale_by, cost_by = {}, {}
    for ln in lines:
        k = (ln["c"], ln["res"]["pkey"])
        if ln["qty"] > 0 and ln["total"] > 0:
            sale_by.setdefault(k, []).append(ln["total"] / ln["qty"])
        if ln["cp"]:
            cost_by.setdefault(k, []).append(ln["cp"])
    med_s = {k: _median(v) for k, v in sale_by.items() if len(v) >= 3}
    med_c = {k: _median(v) for k, v in cost_by.items() if len(v) >= 3}
    for ln in lines:
        k = (ln["c"], ln["res"]["pkey"])
        ln["sale_bad"] = False
        ln["cost_bad"] = False
        ln["med_sale"] = med_s.get(k)
        ln["med_cost"] = med_c.get(k)
        up = ln["total"] / ln["qty"] if ln["qty"] > 0 and ln["total"] > 0 else None
        ln["unit"] = up
        if up is None:
            ln["sale_bad"] = True
        elif ln["med_sale"] and (up > ln["med_sale"] * PRICE_HIGH or up < ln["med_sale"] * PRICE_LOW):
            ln["sale_bad"] = True
        if ln["cp"]:
            if up and (ln["cp"] > up * 1.5 or up > ln["cp"] * 6):
                ln["cost_bad"] = True
            elif ln["med_cost"] and (ln["cp"] > ln["med_cost"] * PRICE_HIGH or ln["cp"] < ln["med_cost"] * PRICE_LOW):
                ln["cost_bad"] = True


def _period_from(days: int):
    now = datetime.now()
    return (now - timedelta(days=days - 1)).strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d")


def get_admin_analytics(days: int = 30) -> dict:
    """Общая картина по ВСЕЙ платформе — без названий точек, без цен
    продажи и закупки, без денег по точкам.

    Что получает админ: по категории и товару — сколько продано (литры/шт)
    и у скольких точек он встречается, но только если товар продают не
    меньше ADMIN_MIN_SHOPS разных точек (иначе по цифре можно узнать
    конкретную точку). Плюс общий процент нераспознанных названий — для
    «Сопоставления». Так записано в соглашении с клиентами
    (docs/foydalanish_shartlari_uz.md, разделы 5.2–5.3)."""
    days = max(1, min(int(days or 30), 730))
    date_from, today = _period_from(days)
    with get_conn() as conn:
        shop_count = conn.execute("SELECT COUNT(*) FROM shops WHERE role IN ('shop', 'branch')").fetchone()[0]
    lines = _scan_lines(date_from, today)
    agg = {}
    total_lines = unresolved_lines = 0
    for ln in lines:
        res = ln["res"]
        total_lines += 1
        if res["status"] in ("suggest", "unknown"):
            unresolved_lines += 1
        a = agg.setdefault((ln["c"], res["pkey"]), {"q": 0.0, "n": 0, "sp": {}, "brand": res["brand"], "shops": set()})
        a["q"] += ln["qty"]
        a["n"] += 1
        a["shops"].add(ln["s"])
        a["sp"][res["product"]] = a["sp"].get(res["product"], 0) + 1
    out_rows, hidden = [], 0
    for (cat, pkey), a in agg.items():
        if len(a["shops"]) < ADMIN_MIN_SHOPS:
            hidden += 1
            continue
        display = max(a["sp"].items(), key=lambda kv: kv[1])[0] if a["sp"] else ""
        out_rows.append({"c": cat, "k": pkey, "p": display, "b": a["brand"],
                         "q": round(a["q"], 2), "n": a["n"], "shops": len(a["shops"])})
    out_rows.sort(key=lambda r: -r["q"])
    import i18n
    ru = i18n.TEXTS.get("ru", {})
    cats = [{"key": k, "label": ru.get(k, k), "unit": "л" if k in _FLUID_KEYS else "шт"} for k in BRAND_CATEGORY_ORDER]
    return {"days": days, "date_from": date_from, "date_to": today, "shop_count": shop_count,
            "min_shops": ADMIN_MIN_SHOPS, "hidden_products": hidden, "categories": cats, "rows": out_rows,
            "unresolved_pct": round(unresolved_lines / total_lines * 100, 1) if total_lines else 0}


# Товар показывается в общей аналитике админа, только если его продают не
# меньше стольких разных точек — иначе по цифре можно узнать конкретную точку.
ADMIN_MIN_SHOPS = 5


def get_name_review(days: int = 365) -> dict:
    """Экран «Сопоставление»: названия, которые не распознаны уверенно (с
    подсказкой, если она есть), исправленные автоматически (для проверки) и
    уже подтверждённые админом. Сортировка — по сумме продаж: сначала то,
    что сильнее всего влияет на цифры."""
    date_from, today = _period_from(days)
    lines = _scan_lines(date_from, today)
    groups = {}
    for ln in lines:
        res = ln["res"]
        if res["status"] in ("exact", "nobrand") or not res["raw"]:
            continue
        g = groups.setdefault(res["raw"], {
            "raw": res["raw"], "status": res["status"], "brand": res["brand"], "product": res["product"],
            "sug": res["sug"], "conf": res["conf"], "sum": 0, "lines": 0, "shops": set(), "cats": set(),
            "spellings": {}, "first": ln["date"], "last": ln["date"]})
        g["sum"] += ln["total"]
        g["lines"] += 1
        g["shops"].add(ln["s"])
        g["cats"].add(ln["c"])
        if ln["label"]:
            g["spellings"][ln["label"]] = g["spellings"].get(ln["label"], 0) + 1
        g["first"] = min(g["first"], ln["date"])
        g["last"] = max(g["last"], ln["date"])
    total_sum = sum(ln["total"] for ln in lines) or 0
    out = {"review": [], "auto": [], "mapped": []}
    for g in groups.values():
        g["shops"] = len(g["shops"])
        g["cats"] = sorted(g["cats"])
        g["spellings"] = [k for k, _ in sorted(g["spellings"].items(), key=lambda kv: -kv[1])[:4]]
        g["sum"] = round(g["sum"])
        bucket = "review" if g["status"] in ("suggest", "unknown") else ("auto" if g["status"] == "auto" else "mapped")
        out[bucket].append(g)
    for k in out:
        out[k].sort(key=lambda g: -g["sum"])
    aliases = _load_aliases()
    for g in out["mapped"]:
        a = aliases.get(g["raw"]) or {}
        g["alias_status"] = a.get("status")
    # подтверждённые, которых за период не было в продажах — тоже показываем, чтобы можно было отменить
    seen = {g["raw"] for g in out["mapped"]}
    for raw, a in aliases.items():
        if raw not in seen:
            out["mapped"].append({"raw": raw, "brand": a.get("brand") or "", "product": a.get("product") or "",
                                  "status": "mapped", "alias_status": a.get("status"), "sum": 0, "lines": 0,
                                  "shops": 0, "cats": [], "spellings": [], "first": None, "last": None})
    unresolved = sum(g["sum"] for g in out["review"])
    week_ago = (datetime.now() - timedelta(days=6)).strftime("%Y-%m-%d")
    brands = sorted(set(KNOWN_BRANDS) | {(a.get("brand") or "").upper() for a in aliases.values() if a.get("brand")})
    return {"days": days, "total_sum": round(total_sum), "unresolved_sum": round(unresolved),
            "unresolved_pct": round(unresolved / total_sum * 100, 1) if total_sum else 0,
            "new_this_week": sum(1 for g in out["review"] if g["first"] and g["first"] >= week_ago),
            "brands": [b for b in brands if b], "mital_brands": sorted(MITAL_BRANDS), **out}


def get_price_problems(days: int = 90, limit: int = 150) -> list:
    """Подозрительные цены: продажа или закупка сильно отличается от обычной
    цены этого товара по сети, или закупка выше продажи (цена за коробку)."""
    date_from, today = _period_from(days)
    lines = _scan_lines(date_from, today)
    _price_check(lines)
    out = []
    for ln in lines:
        if not (ln["sale_bad"] or ln["cost_bad"]):
            continue
        if ln["sale_bad"]:
            kind = "sale"
            val, med = ln["unit"], ln["med_sale"]
        else:
            kind = "cost"
            val, med = ln["cp"], ln["med_cost"] or ln["unit"]
        dev = (val / med) if val and med else 0
        out.append({"id": ln["id"], "date": ln["date"], "s": ln["s"], "c": ln["c"],
                    "label": ln["label"], "product": ln["res"]["product"], "qty": ln["qty"],
                    "total": round(ln["total"]), "unit": round(ln["unit"]) if ln["unit"] else None,
                    "cost": round(ln["cp"]) if ln["cp"] else None,
                    "med_sale": round(ln["med_sale"]) if ln["med_sale"] else None,
                    "med_cost": round(ln["med_cost"]) if ln["med_cost"] else None,
                    "kind": kind, "dev": round(dev, 2) if dev else None})
    out.sort(key=lambda x: -abs(math.log(x["dev"])) if x["dev"] else 0)
    return out[:limit]


@_serialized
def save_name_aliases(items: list) -> int:
    """Подтверждение админом: «это название = такой-то бренд/товар»
    (status='ok') или «это не бренд» (status='nobrand'). Данные точек не меняются."""
    n = 0
    with get_conn() as conn:
        for it in items:
            raw = " ".join(str(it.get("raw") or "").split())
            if not raw:
                continue
            status = "nobrand" if it.get("status") == "nobrand" else "ok"
            brand = " ".join(str(it.get("brand") or "").upper().split())[:60] or None
            product = " ".join(str(it.get("product") or "").split())[:120] or None
            if status == "ok" and not brand:
                continue
            conn.execute("""
                INSERT INTO name_aliases(raw_key, brand, product, status, updated_at) VALUES(?, ?, ?, ?, datetime('now'))
                ON CONFLICT(raw_key) DO UPDATE SET brand=excluded.brand, product=excluded.product,
                    status=excluded.status, updated_at=excluded.updated_at
            """, (raw, brand if status == "ok" else None, product, status))
            n += 1
        conn.commit()
    return n


@_serialized
def delete_name_alias(raw_key: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM name_aliases WHERE raw_key=?", (raw_key,))
        conn.commit()
        return cur.rowcount > 0


def get_name_review_summary() -> dict:
    """Для еженедельного сообщения админу в Telegram."""
    r = get_name_review(365)
    try:
        prob = len(get_price_problems(30, 1000))
    except Exception:
        prob = 0
    return {"count": len(r["review"]), "new": r["new_this_week"], "sum": r["unresolved_sum"],
            "pct": r["unresolved_pct"], "price_problems": prob}



# ---------- Средний пробег в день (для расчёта следующей замены) ----------

def _migrate_daily_km(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(oil_changes)").fetchall()}
    if "daily_km" not in cols:
        conn.execute("ALTER TABLE oil_changes ADD COLUMN daily_km INTEGER")
    conn.commit()


@_serialized
def set_oil_change_daily_km(oc_id: int, daily_km) -> None:
    """Средний пробег машины в день, указанный при замене, — чтобы в
    следующий раз он подставился сам."""
    with get_conn() as conn:
        conn.execute("UPDATE oil_changes SET daily_km=? WHERE id=?", (daily_km, oc_id))
        conn.commit()


# ---------- Обучение (курс для точек): прогресс по модулям ----------
# user_key: 'owner' — владелец точки/филиала, 'emp:<логин>' — сотрудник.
# Пройден = лучший результат теста 8 из 10 и выше.

COURSE_PASS_SCORE = 8


def _migrate_course(conn):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS course_progress (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        user_key TEXT NOT NULL,
        module INTEGER NOT NULL,
        opened_at TEXT,
        last_open_at TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        last_score INTEGER,
        best_score INTEGER,
        passed_at TEXT,
        UNIQUE(shop_id, user_key, module)
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_course_progress_shop ON course_progress(shop_id, user_key)")
    conn.commit()


@_serialized
def course_mark(shop_id: int, user_key: str, module: int, event: str, score=None) -> None:
    """Отмечает открытие модуля или результат теста (лучший результат сохраняется)."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO course_progress (shop_id, user_key, module) VALUES (?, ?, ?)",
            (shop_id, user_key, module))
        if event == "open":
            conn.execute("""UPDATE course_progress SET opened_at = COALESCE(opened_at, ?), last_open_at = ?
                            WHERE shop_id=? AND user_key=? AND module=?""",
                         (now, now, shop_id, user_key, module))
        elif event == "quiz" and score is not None:
            conn.execute("""UPDATE course_progress SET
                              attempts = attempts + 1,
                              last_score = ?,
                              best_score = MAX(COALESCE(best_score, 0), ?),
                              opened_at = COALESCE(opened_at, ?),
                              passed_at = CASE WHEN passed_at IS NULL AND ? >= ? THEN ? ELSE passed_at END
                            WHERE shop_id=? AND user_key=? AND module=?""",
                         (score, score, now, score, COURSE_PASS_SCORE, now, shop_id, user_key, module))
        conn.commit()


def course_progress(shop_id: int, user_key: str) -> dict:
    """{модуль: {opened, best, passed, attempts}} для одного человека."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT module, opened_at, best_score, passed_at, attempts FROM course_progress WHERE shop_id=? AND user_key=?",
            (shop_id, user_key)).fetchall()
    return {r["module"]: {"opened": bool(r["opened_at"]), "best": r["best_score"],
                          "passed": bool(r["passed_at"]), "attempts": r["attempts"] or 0} for r in rows}


# ======================================================================
# САМОСТОЯТЕЛЬНАЯ РЕГИСТРАЦИЯ ТОЧЕК
# ======================================================================
# Владелец сам заполняет форму на /register → подтверждает Telegram и номер
# телефона через бота → админ платформы одобряет кнопкой в Telegram или в
# админке → создаётся самостоятельная точка с пробным периодом.
#   status: new      — форма заполнена, в боте ещё не всё подтверждено
#                      (по шагам: tg_id → tg_phone → lat/lon)
#           pending  — Telegram, номер и локация есть, ждёт решения админа
#           approved — точка создана (shop_id)
#           rejected — отклонена
#           expired  — Telegram не подтвердили вовремя
# Пробный период — это обычная подписка (paid_until) + пометка trial=1:
# напоминания, блокировка и оплата работают так же, как у всех точек.

REG_TRIAL_DAYS = 14
REG_CODE_TTL_MIN = 24 * 60      # сколько ждём подтверждения Telegram (сутки: после звонка можно закончить)
REG_MAX_PER_IP_DAY = 3          # защита от массовых заявок


def _migrate_registration(conn):
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(shops)").fetchall()}
    for col, ddl in {"trial": "INTEGER DEFAULT 0", "self_registered": "INTEGER DEFAULT 0"}.items():
        if col not in cols:
            conn.execute(f"ALTER TABLE shops ADD COLUMN {col} {ddl}")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS registration_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        token TEXT UNIQUE NOT NULL,
        code TEXT NOT NULL,
        shop_name TEXT NOT NULL,
        owner_name TEXT,
        city TEXT,
        phone TEXT,
        address TEXT,
        username TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        language TEXT DEFAULT 'ru',
        tg_id INTEGER,
        tg_username TEXT,
        tg_name TEXT,
        tg_phone TEXT,
        status TEXT DEFAULT 'new',
        ip TEXT,
        admin_msg_id INTEGER,
        shop_id INTEGER,
        created_at TEXT DEFAULT (datetime('now', 'localtime')),
        confirmed_at TEXT,
        decided_at TEXT
    )
    """)
    reg_cols = {row["name"] for row in conn.execute("PRAGMA table_info(registration_requests)").fetchall()}
    for col in ("lat", "lon"):
        if col not in reg_cols:
            conn.execute(f"ALTER TABLE registration_requests ADD COLUMN {col} REAL")
    # откуда пришла заявка (реклама Instagram и т.п.) + куки пикселя Meta для склейки событий;
    # auto_creds=1 — логин/пароль придумала система (короткая форма), пароль уходит в бот при одобрении
    for col in REG_TRACK_FIELDS + ("auto_creds",):
        if col not in reg_cols:
            conn.execute(f"ALTER TABLE registration_requests ADD COLUMN {col} "
                         f"{'INTEGER DEFAULT 0' if col == 'auto_creds' else 'TEXT'}")
    # stall_notified — администратору уже сообщили, что человек застрял на шаге Telegram;
    # go_hash/go_until — ссылка входа одним нажатием из Telegram (храним только хэш);
    # site_login_used — сайт, где заполняли форму, уже вошёл в панель сам (один раз)
    for col, ddl in {"stall_notified": "INTEGER DEFAULT 0", "go_hash": "TEXT", "go_until": "TEXT",
                     "site_login_used": "INTEGER DEFAULT 0"}.items():
        if col not in reg_cols:
            conn.execute(f"ALTER TABLE registration_requests ADD COLUMN {col} {ddl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reg_status ON registration_requests(status, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reg_go ON registration_requests(go_hash)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reg_code ON registration_requests(code, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reg_tg ON registration_requests(tg_id, status)")
    conn.commit()


def _phone_digits(phone) -> str:
    d = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if len(d) == 9:
        d = "998" + d
    return d


def _expire_old_registrations(conn):
    conn.execute(
        "UPDATE registration_requests SET status='expired' WHERE status='new' "
        "AND created_at < datetime('now', 'localtime', ?)", (f"-{REG_CODE_TTL_MIN} minutes",))


def registration_login_taken(username: str) -> bool:
    """Логин занят точкой, сотрудником или чужой заявкой, которая ещё в работе."""
    with get_conn() as conn:
        _expire_old_registrations(conn)
        conn.commit()
        if conn.execute("SELECT 1 FROM shops WHERE lower(username)=lower(?)", (username,)).fetchone():
            return True
        if conn.execute("SELECT 1 FROM shop_users WHERE lower(username)=lower(?)", (username,)).fetchone():
            return True
        return conn.execute(
            "SELECT 1 FROM registration_requests WHERE lower(username)=lower(?) AND status IN ('new', 'pending')",
            (username,)).fetchone() is not None


def registrations_from_ip_today(ip: str) -> int:
    with get_conn() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS c FROM registration_requests WHERE ip=? "
            "AND created_at > datetime('now', 'localtime', '-1 day')", (ip,)).fetchone()["c"]


@_serialized
def create_registration(shop_name, owner_name, city, phone, address, username, password, language, ip) -> dict:
    with get_conn() as conn:
        _expire_old_registrations(conn)
        code = None
        for _ in range(20):
            c = f"{secrets.randbelow(90000000) + 10000000}"
            if not conn.execute("SELECT 1 FROM registration_requests WHERE code=? AND status='new'", (c,)).fetchone():
                code = c
                break
        token = secrets.token_urlsafe(18)
        cur = conn.execute("""
            INSERT INTO registration_requests (token, code, shop_name, owner_name, city, phone, address,
                                               username, password_hash, language, ip)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (token, code, shop_name, owner_name, city, phone, address, username,
              generate_password_hash(password), language if language in ("ru", "uz") else "ru", ip))
        conn.commit()
        row = conn.execute("SELECT * FROM registration_requests WHERE id=?", (cur.lastrowid,)).fetchone()
        return dict(row)


def get_registration(req_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM registration_requests WHERE id=?", (req_id,)).fetchone()
        return dict(row) if row else None


def get_registration_by_token(token: str):
    if not token:
        return None
    with get_conn() as conn:
        _expire_old_registrations(conn)
        conn.commit()
        row = conn.execute("SELECT * FROM registration_requests WHERE token=?", (token,)).fetchone()
        return dict(row) if row else None


def _tg_already_used(conn, tg_id: int, exclude_id: int) -> bool:
    """Один Telegram — одна заявка/пробный период (и не владелец уже
    существующей точки)."""
    if conn.execute("SELECT 1 FROM registration_requests WHERE tg_id=? AND id!=? "
                    "AND status IN ('pending', 'approved')", (tg_id, exclude_id)).fetchone():
        return True
    return conn.execute("SELECT 1 FROM shops WHERE notify_telegram_id=? AND role IN ('shop', 'branch')",
                        (str(tg_id),)).fetchone() is not None


@_serialized
def reg_bind_telegram(code: str, tg_id: int, tg_username: str = None, tg_name: str = None) -> dict:
    """Шаг 1 в боте: человек пришёл по ссылке (или прислал код). Возвращает
    {"ok": True, "req": ...} или {"ok": False, "error": "invalid" | "tg_used"}."""
    code = (code or "").strip()
    with get_conn() as conn:
        _expire_old_registrations(conn)
        conn.commit()
        row = conn.execute("SELECT * FROM registration_requests WHERE code=? AND status='new'", (code,)).fetchone()
        if not row:
            return {"ok": False, "error": "invalid"}
        if _tg_already_used(conn, tg_id, row["id"]):
            return {"ok": False, "error": "tg_used", "req": dict(row)}
        # если этот же человек начинал другую заявку — она больше не нужна
        conn.execute("UPDATE registration_requests SET status='expired' WHERE tg_id=? AND status='new' AND id!=?",
                     (tg_id, row["id"]))
        conn.execute("UPDATE registration_requests SET tg_id=?, tg_username=?, tg_name=? WHERE id=?",
                     (tg_id, tg_username, tg_name, row["id"]))
        conn.commit()
        return {"ok": True, "req": dict(conn.execute("SELECT * FROM registration_requests WHERE id=?",
                                                     (row["id"],)).fetchone())}


@_serialized
def reg_set_contact(tg_id: int, phone: str) -> dict:
    """Шаг 2 в боте (последний обязательный): человек поделился своим номером →
    заявка готова к подключению (status='pending'). Локацию точки бот просит
    уже после подключения, по желанию. {"ok": True, "req": ...} или
    {"ok": False, "error": "no_request" | "phone_used" | "tg_used"}."""
    digits = _phone_digits(phone)
    with get_conn() as conn:
        _expire_old_registrations(conn)
        conn.commit()
        row = conn.execute("SELECT * FROM registration_requests WHERE tg_id=? AND status='new' "
                           "ORDER BY id DESC LIMIT 1", (tg_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "no_request"}
        if _tg_already_used(conn, tg_id, row["id"]):
            return {"ok": False, "error": "tg_used", "req": dict(row)}
        for other in conn.execute("SELECT tg_phone FROM registration_requests WHERE id!=? "
                                  "AND status IN ('pending', 'approved') AND tg_phone IS NOT NULL",
                                  (row["id"],)).fetchall():
            if _phone_digits(other["tg_phone"]) == digits:
                return {"ok": False, "error": "phone_used", "req": dict(row)}
        conn.execute("UPDATE registration_requests SET tg_phone=?, status='pending', "
                     "confirmed_at=datetime('now','localtime') WHERE id=?", ("+" + digits, row["id"]))
        conn.commit()
        return {"ok": True, "req": dict(conn.execute("SELECT * FROM registration_requests WHERE id=?",
                                                     (row["id"],)).fetchone())}


@_serialized
def reg_set_location(tg_id: int, lat: float, lon: float) -> dict:
    """Шаг 3 в боте: локация точки → заявка уходит администратору.
    {"ok": True, "req": ...} или {"ok": False, "error": "no_request" | "need_phone" | "bad_location" | "tg_used"}."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_location"}
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return {"ok": False, "error": "bad_location"}
    with get_conn() as conn:
        _expire_old_registrations(conn)
        conn.commit()
        row = conn.execute("SELECT * FROM registration_requests WHERE tg_id=? AND status='new' "
                           "ORDER BY id DESC LIMIT 1", (tg_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "no_request"}
        if not row["tg_phone"]:
            return {"ok": False, "error": "need_phone", "req": dict(row)}
        if _tg_already_used(conn, tg_id, row["id"]):
            return {"ok": False, "error": "tg_used", "req": dict(row)}
        conn.execute("UPDATE registration_requests SET lat=?, lon=?, status='pending', "
                     "confirmed_at=datetime('now','localtime') WHERE id=?", (lat, lon, row["id"]))
        conn.commit()
        return {"ok": True, "req": dict(conn.execute("SELECT * FROM registration_requests WHERE id=?",
                                                     (row["id"],)).fetchone())}


@_serialized
def shop_location_from_tg(tg_id: int, lat: float, lon: float):
    """Локация после подключения: человек прислал её боту по просьбе (или позже
    сам). Пишется в точку из его последней одобренной заявки, если у точки
    локации ещё нет. Возвращает точку или None."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    with get_conn() as conn:
        row = conn.execute("SELECT shop_id FROM registration_requests WHERE tg_id=? AND status='approved' "
                           "AND shop_id IS NOT NULL ORDER BY id DESC LIMIT 1", (tg_id,)).fetchone()
        if not row:
            return None
        cur = conn.execute("UPDATE shops SET lat=?, lon=? WHERE id=? AND lat IS NULL", (lat, lon, row["shop_id"]))
        conn.execute("UPDATE registration_requests SET lat=?, lon=? WHERE tg_id=? AND shop_id=? AND lat IS NULL",
                     (lat, lon, tg_id, row["shop_id"]))
        conn.commit()
        if not cur.rowcount:
            return None
        shop = conn.execute("SELECT * FROM shops WHERE id=?", (row["shop_id"],)).fetchone()
        return dict(shop) if shop else None


def set_registration_go(req_id: int, go_hash: str, days: int = 7):
    with get_conn() as conn:
        conn.execute("UPDATE registration_requests SET go_hash=?, go_until=datetime('now','localtime',?) "
                     "WHERE id=?", (go_hash, f"+{int(days)} days", req_id))
        conn.commit()


def get_registration_by_go(go_hash: str):
    """Заявка по ссылке входа из Telegram — только одобренная и пока ссылка не истекла."""
    if not go_hash:
        return None
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM registration_requests WHERE go_hash=? AND status='approved' "
                           "AND shop_id IS NOT NULL AND go_until > datetime('now','localtime')",
                           (go_hash,)).fetchone()
        return dict(row) if row else None


@_serialized
def take_site_login(req_id: int, hours: int = 24) -> bool:
    """Сайт, на котором заполняли форму, входит в панель сам — один раз и не
    позже чем через сутки после подключения."""
    with get_conn() as conn:
        cur = conn.execute("UPDATE registration_requests SET site_login_used=1 WHERE id=? AND status='approved' "
                           "AND shop_id IS NOT NULL AND COALESCE(site_login_used, 0)=0 "
                           "AND decided_at > datetime('now','localtime',?)", (req_id, f"-{int(hours)} hours"))
        conn.commit()
        return cur.rowcount == 1


def stalled_registrations(min_age_min: int = 10) -> list:
    """Заявки, где форму заполнили, а Telegram так и не подтвердили — о них
    администратору приходит сообщение с номером, чтобы позвонить."""
    with get_conn() as conn:
        _expire_old_registrations(conn)
        conn.commit()
        return [dict(r) for r in conn.execute(
            "SELECT * FROM registration_requests WHERE status='new' AND COALESCE(stall_notified, 0)=0 "
            "AND created_at < datetime('now','localtime',?) ORDER BY id",
            (f"-{int(min_age_min)} minutes",)).fetchall()]


def mark_registration_stall_notified(req_id: int):
    with get_conn() as conn:
        conn.execute("UPDATE registration_requests SET stall_notified=1 WHERE id=?", (req_id,))
        conn.commit()


def reg_location_in_uz(lat, lon) -> bool:
    """Грубая рамка Узбекистана — чтобы подсветить админу явно чужую точку."""
    try:
        return 37.0 <= float(lat) <= 45.7 and 55.9 <= float(lon) <= 73.2
    except (TypeError, ValueError):
        return False


@_serialized
def set_registration_admin_msg(req_id: int, message_id):
    with get_conn() as conn:
        conn.execute("UPDATE registration_requests SET admin_msg_id=? WHERE id=?", (message_id, req_id))
        conn.commit()


@_serialized
def approve_registration(req_id: int) -> dict:
    """Создаёт самостоятельную точку с пробным периодом. Одной транзакцией.
    {"ok": True, "req": ..., "shop": ...} или {"ok": False, "error": "done" | "username_taken"}."""
    with get_conn() as conn:
        req = conn.execute("SELECT * FROM registration_requests WHERE id=?", (req_id,)).fetchone()
        if not req or req["status"] != "pending":
            return {"ok": False, "error": "done", "req": dict(req) if req else None}
        req = dict(req)
        taken = (conn.execute("SELECT 1 FROM shops WHERE lower(username)=lower(?)", (req["username"],)).fetchone()
                 or conn.execute("SELECT 1 FROM shop_users WHERE lower(username)=lower(?)",
                                 (req["username"],)).fetchone())
        if taken:
            return {"ok": False, "error": "username_taken", "req": req}
        until = (_today() + timedelta(days=trial_days() - 1)).strftime("%Y-%m-%d")
        address = ", ".join(x for x in (req.get("city"), req.get("address")) if x) or None
        cur = conn.execute("""
            INSERT INTO shops (username, password_hash, password_plain, role, shop_name, phone, address,
                               anpr_token, notify_telegram_id, language, is_active, owner_link_token,
                               warehouse_enabled, store_enabled, sms_enabled, paid_until, license_type, trial,
                               self_registered, lat, lon, course_gate)
            VALUES (?, ?, NULL, 'shop', ?, ?, ?, ?, ?, ?, 1, ?, 1, 1, 0, ?, 'sub', 1, 1, ?, ?, 1)
        """, (req["username"], req["password_hash"], req["shop_name"], req.get("phone"), address,
              secrets.token_urlsafe(8), str(req["tg_id"]) if req.get("tg_id") else None,
              req.get("language") or "ru", secrets.token_urlsafe(12), until, req.get("lat"), req.get("lon")))
        shop_id = cur.lastrowid
        conn.execute("UPDATE registration_requests SET status='approved', shop_id=?, "
                     "decided_at=datetime('now','localtime') WHERE id=?", (shop_id, req_id))
        conn.commit()
        req.update(status="approved", shop_id=shop_id)
        shop = dict(conn.execute("SELECT * FROM shops WHERE id=?", (shop_id,)).fetchone())
        return {"ok": True, "req": req, "shop": shop}


@_serialized
def reject_registration(req_id: int) -> dict:
    with get_conn() as conn:
        req = conn.execute("SELECT * FROM registration_requests WHERE id=?", (req_id,)).fetchone()
        if not req or req["status"] != "pending":
            return {"ok": False, "error": "done", "req": dict(req) if req else None}
        conn.execute("UPDATE registration_requests SET status='rejected', "
                     "decided_at=datetime('now','localtime') WHERE id=?", (req_id,))
        conn.commit()
        req = dict(req)
        req["status"] = "rejected"
        return {"ok": True, "req": req}


def list_registrations(limit_done: int = 15) -> dict:
    """Для админки: ждут решения + последние решённые."""
    with get_conn() as conn:
        _expire_old_registrations(conn)
        conn.commit()
        cols = ("id, shop_name, owner_name, city, phone, address, username, language, tg_id, tg_username, "
                "tg_name, tg_phone, lat, lon, status, shop_id, created_at, confirmed_at, decided_at, "
                "(SELECT shop_name FROM shops WHERE shops.id = registration_requests.ref_shop_id) AS ref_name")
        pending = [dict(r) for r in conn.execute(
            f"SELECT {cols} FROM registration_requests WHERE status='pending' ORDER BY id").fetchall()]
        done = [dict(r) for r in conn.execute(
            f"SELECT {cols} FROM registration_requests WHERE status IN ('approved', 'rejected') "
            f"ORDER BY decided_at DESC, id DESC LIMIT ?", (limit_done,)).fetchall()]
        return {"pending": pending, "done": done}


# ======================================================================
# Реферальная программа «Пригласи друга»
# ======================================================================
# Главная или самостоятельная точка делится ссылкой /r/<код>. Новый человек
# регистрируется по ней (/register), и его точка запоминает, кто её привёл
# (shops.referred_by). Когда приглашённая точка ПЕРВЫЙ раз оплачивает
# подписку, пригласившему начисляется REF_SHARE_PCT % от этой оплаты —
# один раз (referral_rewards, одна запись на приглашённую точку). Деньги
# переводит администратор вручную и нажимает «Выплачено».

REF_SHARE_PCT = 50
REF_COOKIE_DAYS = 60
_REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # без 0/O и 1/I — не перепутать


def _migrate_referral(conn):
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(shops)").fetchall()}
    for col, ddl in {"ref_code": "TEXT", "referred_by": "INTEGER", "ref_card": "TEXT"}.items():
        if col not in cols:
            conn.execute(f"ALTER TABLE shops ADD COLUMN {col} {ddl}")
    reg_cols = {row["name"] for row in conn.execute("PRAGMA table_info(registration_requests)").fetchall()}
    if "ref_shop_id" not in reg_cols:
        conn.execute("ALTER TABLE registration_requests ADD COLUMN ref_shop_id INTEGER")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS referral_rewards (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        referrer_id INTEGER NOT NULL,
        referred_id INTEGER NOT NULL UNIQUE,
        payment_id INTEGER,
        base_amount INTEGER NOT NULL,
        reward_amount INTEGER NOT NULL,
        status TEXT DEFAULT 'pending',
        created_at TEXT DEFAULT (datetime('now', 'localtime')),
        paid_at TEXT
    )
    """)
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_shops_ref_code ON shops(ref_code)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_shops_referred_by ON shops(referred_by)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ref_rewards_referrer ON referral_rewards(referrer_id, status)")
    conn.commit()


def _can_refer(shop) -> bool:
    """Приглашать могут только главная и самостоятельная точка (не филиал)."""
    return bool(shop) and shop.get("role") == "shop"


@_serialized
def get_or_create_ref_code(shop_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT role, ref_code FROM shops WHERE id=?", (shop_id,)).fetchone()
        if not row or row["role"] != "shop":
            return None
        if row["ref_code"]:
            return row["ref_code"]
        for _ in range(50):
            code = "".join(secrets.choice(_REF_ALPHABET) for _ in range(6))
            if not conn.execute("SELECT 1 FROM shops WHERE ref_code=?", (code,)).fetchone():
                conn.execute("UPDATE shops SET ref_code=? WHERE id=?", (code, shop_id))
                conn.commit()
                return code
        return None


def find_referrer_by_code(code):
    """Точка-пригласитель по коду из ссылки (только активная главная/самостоятельная)."""
    code = "".join(ch for ch in str(code or "").upper() if ch.isalnum())[:12]
    if not code:
        return None
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM shops WHERE ref_code=? AND role='shop' AND is_active=1",
                           (code,)).fetchone()
        return dict(row) if row else None


REG_TRACK_FIELDS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "fbp", "fbc")


def set_registration_tracking(req_id: int, track: dict, auto_creds: bool = False):
    """Источник заявки (UTM) и куки пикселя Meta; пустые значения не пишутся."""
    vals = {k: str(track.get(k) or "").strip()[:300] for k in REG_TRACK_FIELDS}
    vals = {k: v for k, v in vals.items() if v}
    if auto_creds:
        vals["auto_creds"] = 1
    if not vals:
        return
    with get_conn() as conn:
        conn.execute(f"UPDATE registration_requests SET {', '.join(k + '=?' for k in vals)} WHERE id=?",
                     (*vals.values(), req_id))
        conn.commit()


def get_registration_by_shop(shop_id: int):
    """Одобренная заявка, из которой создана точка (для событий рекламы при оплате)."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM registration_requests WHERE shop_id=? AND status='approved' "
                           "ORDER BY id DESC LIMIT 1", (shop_id,)).fetchone()
        return dict(row) if row else None


def set_shop_password(shop_id: int, password: str):
    with get_conn() as conn:
        conn.execute("UPDATE shops SET password_hash=? WHERE id=?", (generate_password_hash(password), shop_id))
        conn.commit()


@_serialized
def set_registration_ref(req_id: int, ref_shop_id: int):
    with get_conn() as conn:
        conn.execute("UPDATE registration_requests SET ref_shop_id=? WHERE id=?", (ref_shop_id, req_id))
        conn.commit()


@_serialized
def link_referred_shop(shop_id: int, ref_shop_id: int) -> bool:
    """После одобрения заявки: новая точка запоминает, кто её привёл."""
    if not ref_shop_id or int(ref_shop_id) == int(shop_id):
        return False
    with get_conn() as conn:
        ref = conn.execute("SELECT role FROM shops WHERE id=?", (ref_shop_id,)).fetchone()
        if not ref or ref["role"] != "shop":
            return False
        conn.execute("UPDATE shops SET referred_by=? WHERE id=? AND role='shop' AND referred_by IS NULL",
                     (int(ref_shop_id), shop_id))
        conn.commit()
        return True


@_serialized
def set_ref_card(shop_id: int, card: str):
    digits = "".join(ch for ch in str(card or "") if ch.isdigit())[:19]
    pretty = " ".join(digits[i:i + 4] for i in range(0, len(digits), 4)) if digits else None
    with get_conn() as conn:
        conn.execute("UPDATE shops SET ref_card=? WHERE id=? AND role='shop'", (pretty, shop_id))
        conn.commit()
    return pretty


def _ref_first_payment(conn, shop_id: int):
    """Первая подтверждённая оплата подписки с суммой — с неё считается бонус."""
    row = conn.execute("""
        SELECT id, amount FROM sub_payments
        WHERE shop_id=? AND status='confirmed' AND COALESCE(amount, 0) > 0
        ORDER BY COALESCE(decided_at, created_at), id LIMIT 1
    """, (shop_id,)).fetchone()
    return dict(row) if row else None


@_serialized
def referral_sync(referred_id: int) -> dict:
    """Приводит бонус приглашённой точки в соответствие с её оплатами.
    Вызывается после любого изменения оплат (подтверждение чека, оплата
    наличными, правка суммы, отмена записи) и при ручной привязке.
    Выплаченный бонус не меняется никогда.
    Возвращает {"created": bool, "reward": dict | None}."""
    out = {"created": False, "reward": None}
    with get_conn() as conn:
        shop = conn.execute("SELECT id, role, referred_by FROM shops WHERE id=?", (referred_id,)).fetchone()
        if not shop:
            return out
        rw = conn.execute("SELECT * FROM referral_rewards WHERE referred_id=?", (referred_id,)).fetchone()
        rw = dict(rw) if rw else None
        if rw and rw["status"] == "paid":
            out["reward"] = rw
            return out
        ref_id = shop["referred_by"] if shop["role"] == "shop" else None
        pay = _ref_first_payment(conn, referred_id) if ref_id else None
        if not pay:
            if rw and rw["status"] == "pending":
                conn.execute("UPDATE referral_rewards SET status='cancelled' WHERE id=?", (rw["id"],))
                conn.commit()
            return out
        base = int(pay["amount"])
        reward = int(round(base * ref_pct() / 100.0))
        if rw:
            if (rw["status"] != "pending" or rw["payment_id"] != pay["id"] or rw["base_amount"] != base
                    or rw["referrer_id"] != ref_id):
                conn.execute("""UPDATE referral_rewards SET referrer_id=?, payment_id=?, base_amount=?,
                                reward_amount=?, status='pending' WHERE id=?""",
                             (ref_id, pay["id"], base, reward, rw["id"]))
                out["created"] = rw["status"] != "pending" or rw["referrer_id"] != ref_id
        else:
            conn.execute("""INSERT INTO referral_rewards (referrer_id, referred_id, payment_id, base_amount, reward_amount)
                            VALUES (?, ?, ?, ?, ?)""", (ref_id, referred_id, pay["id"], base, reward))
            out["created"] = True
        conn.commit()
        out["reward"] = dict(conn.execute("SELECT * FROM referral_rewards WHERE referred_id=?",
                                          (referred_id,)).fetchone())
        return out


def my_referrals(referrer_id: int) -> dict:
    """Для раздела «Пригласи друга»: кого пригласили и сколько заработано."""
    with get_conn() as conn:
        _expire_old_registrations(conn)
        conn.commit()
        shops = [dict(r) for r in conn.execute("""
            SELECT s.id, s.shop_name, s.username, s.created_at, s.is_active,
                   r.status AS rw_status, r.reward_amount, r.base_amount, r.paid_at, r.created_at AS rw_at
            FROM shops s LEFT JOIN referral_rewards r ON r.referred_id = s.id AND r.status != 'cancelled'
            WHERE s.referred_by=? AND s.role='shop'
            ORDER BY s.id DESC
        """, (referrer_id,)).fetchall()]
        regs = [dict(r) for r in conn.execute("""
            SELECT id, shop_name, created_at FROM registration_requests
            WHERE ref_shop_id=? AND status IN ('new', 'pending') ORDER BY id DESC
        """, (referrer_id,)).fetchall()]
    items = []
    for r in regs:
        items.append({"name": r["shop_name"], "date": r["created_at"], "status": "request", "reward": None})
    for s in shops:
        if s["rw_status"] == "paid":
            st = "paid_out"
        elif s["rw_status"] == "pending":
            st = "paid"
        else:
            st = "joined"
        items.append({"name": s["shop_name"] or s["username"], "date": s["created_at"], "status": st,
                      "reward": s["reward_amount"] if s["rw_status"] else None,
                      "paid_at": s["paid_at"]})
    pending = sum(i["reward"] or 0 for i in items if i["status"] == "paid")
    paid_out = sum(i["reward"] or 0 for i in items if i["status"] == "paid_out")
    return {
        "items": items,
        "invited": len(items),
        "paying": sum(1 for i in items if i["status"] in ("paid", "paid_out")),
        "pending": pending, "paid_out": paid_out, "earned": pending + paid_out,
    }


def admin_referrals() -> dict:
    """Для админки: бонусы к выплате, выплаченные и приглашённые без оплаты."""
    with get_conn() as conn:
        rewards = [dict(r) for r in conn.execute("""
            SELECT r.*, a.shop_name AS ref_name, a.username AS ref_username, a.ref_card,
                   a.notify_telegram_id AS ref_tg, b.shop_name AS new_name, b.username AS new_username,
                   p.kind AS pay_kind, p.months AS pay_months, COALESCE(p.discount, 0) AS pay_discount,
                   p.branch_count AS pay_branches, p.method AS pay_method,
                   COALESCE(p.decided_at, p.created_at) AS pay_at
            FROM referral_rewards r
            LEFT JOIN shops a ON a.id = r.referrer_id
            LEFT JOIN shops b ON b.id = r.referred_id
            LEFT JOIN sub_payments p ON p.id = r.payment_id
            WHERE r.status IN ('pending', 'paid')
            ORDER BY CASE r.status WHEN 'pending' THEN 0 ELSE 1 END, COALESCE(r.paid_at, r.created_at) DESC
            LIMIT 200
        """).fetchall()]
        waiting = [dict(r) for r in conn.execute("""
            SELECT b.id, b.shop_name AS new_name, b.username AS new_username, b.created_at,
                   a.shop_name AS ref_name, a.username AS ref_username
            FROM shops b JOIN shops a ON a.id = b.referred_by
            WHERE b.role='shop' AND NOT EXISTS (
                SELECT 1 FROM referral_rewards r WHERE r.referred_id = b.id AND r.status IN ('pending', 'paid'))
            ORDER BY b.id DESC LIMIT 200
        """).fetchall()]
        heads = [dict(r) for r in conn.execute("""
            SELECT id, shop_name, username, referred_by FROM shops WHERE role='shop'
            ORDER BY shop_name COLLATE NOCASE
        """).fetchall()]
    for r in rewards:
        r.pop("ref_tg", None)
    pend = [r for r in rewards if r["status"] == "pending"]
    return {
        "pending": pend,
        "paid": [r for r in rewards if r["status"] == "paid"][:30],
        "waiting": waiting,
        "shops": heads,
        "pending_sum": sum(r["reward_amount"] for r in pend),
        "paid_sum": sum(r["reward_amount"] for r in rewards if r["status"] == "paid"),
        "pct": ref_pct(),
    }


def get_referral_reward(reward_id: int):
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM referral_rewards WHERE id=?", (reward_id,)).fetchone()
        return dict(r) if r else None


@_serialized
def admin_mark_reward_paid(reward_id: int, amount=None):
    """Отметить бонус выплаченным. amount — сколько админ реально перевёл
    (если отличается от расчётного); пусто — расчётная сумма."""
    amount = int(amount) if amount else None
    with get_conn() as conn:
        cur = conn.execute("UPDATE referral_rewards SET status='paid', paid_at=datetime('now','localtime'), "
                           "reward_amount=COALESCE(?, reward_amount) "
                           "WHERE id=? AND status='pending'", (amount, reward_id))
        conn.commit()
        if not cur.rowcount:
            return None
        return dict(conn.execute("SELECT * FROM referral_rewards WHERE id=?", (reward_id,)).fetchone())


@_serialized
def admin_set_referrer(shop_id: int, referrer_id) -> str:
    """Ручная привязка «кто пригласил» (точку создали в админке, а не по ссылке).
    Возвращает '' при успехе или текст ошибки."""
    with get_conn() as conn:
        shop = conn.execute("SELECT id, role FROM shops WHERE id=?", (shop_id,)).fetchone()
        if not shop or shop["role"] != "shop":
            return "точка не найдена"
        rw = conn.execute("SELECT status FROM referral_rewards WHERE referred_id=?", (shop_id,)).fetchone()
        if rw and rw["status"] == "paid":
            return "бонус за эту точку уже выплачен — менять нельзя"
        if referrer_id:
            referrer_id = int(referrer_id)
            if referrer_id == int(shop_id):
                return "точка не может пригласить саму себя"
            ref = conn.execute("SELECT role FROM shops WHERE id=?", (referrer_id,)).fetchone()
            if not ref or ref["role"] != "shop":
                return "пригласить может только главная или самостоятельная точка"
        conn.execute("UPDATE shops SET referred_by=? WHERE id=?", (referrer_id or None, shop_id))
        conn.commit()
    return ""


# ======================================================================
# VIN: номер кузова машины
# ======================================================================
# cars.vin — VIN машины (необязательно). vin_models — чему соответствует
# начало VIN (первые 8 знаков: производитель + описание модели) по опыту
# ВСЕХ точек платформы: мастер один раз указал модель для такого VIN —
# в следующий раз любая точка получит модель сразу. Хранятся только
# начало VIN и название модели, без номеров машин и владельцев.

_VIN_ALPHABET = set("ABCDEFGHJKLMNPRSTUVWXYZ0123456789")


def normalize_vin(vin):
    v = _re.sub(r"[^A-Za-z0-9]", "", vin or "").upper()
    return v if len(v) == 17 and set(v) <= _VIN_ALPHABET else None


def _migrate_vin(conn):
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(cars)").fetchall()}
    if "vin" not in cols:
        conn.execute("ALTER TABLE cars ADD COLUMN vin TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cars_shop_vin ON cars(shop_id, vin)")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS vin_models (
        prefix TEXT NOT NULL,
        model TEXT NOT NULL,
        brand TEXT,
        hits INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT DEFAULT (datetime('now')),
        PRIMARY KEY (prefix, model)
    )
    """)


def _vin_model_key(model):
    return _re.sub(r"\s+", " ", (model or "").strip())[:60]


def vin_learn(vin, brand, model):
    """Запоминаем: машины с таким началом VIN — это такая модель."""
    vin = normalize_vin(vin)
    model = _vin_model_key(model)
    if not vin or len(model) < 2:
        return
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO vin_models (prefix, model, brand, hits) VALUES (?, ?, ?, 1)
            ON CONFLICT(prefix, model) DO UPDATE SET hits = hits + 1,
                brand = COALESCE(excluded.brand, brand), updated_at = datetime('now')
        """, (vin[:8], model, (brand or None)))
        conn.commit()


def vin_lookup_model(vin):
    """Самая частая модель для такого начала VIN (по всем точкам) или None."""
    vin = normalize_vin(vin)
    if not vin:
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT model, brand, hits FROM vin_models WHERE prefix=? ORDER BY hits DESC, updated_at DESC LIMIT 1",
            (vin[:8],)
        ).fetchone()
        return dict(row) if row else None


def find_car_by_vin(shop_id: int, vin: str):
    vin = normalize_vin(vin)
    if not vin:
        return None
    with get_conn() as conn:
        row = conn.execute("""
            SELECT c.plate_number, c.car_brand, c.car_model, cl.full_name AS owner_name
            FROM cars c JOIN clients cl ON cl.id = c.client_id
            WHERE c.shop_id=? AND c.vin=? ORDER BY c.id DESC LIMIT 1
        """, (shop_id, vin)).fetchone()
        return dict(row) if row else None


def top_car_models(shop_id: int, limit: int = 12):
    """Модели, которые чаще всего приезжают к точке — для быстрых кнопок
    в форме «Замена». Написание берём самое частое в базе точки."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT car_brand, TRIM(car_model) AS model, COUNT(*) AS n
            FROM cars WHERE shop_id=? AND car_model IS NOT NULL AND TRIM(car_model) <> ''
            GROUP BY car_brand, TRIM(car_model)
        """, (shop_id,)).fetchall()
    best = {}
    for r in rows:
        key = r["model"].lower()
        cur = best.get(key)
        if cur is None:
            best[key] = {"brand": r["car_brand"], "model": r["model"], "n": r["n"], "_top": r["n"]}
        else:
            cur["n"] += r["n"]
            if r["n"] > cur["_top"]:
                cur.update(brand=r["car_brand"], model=r["model"], _top=r["n"])
    out = sorted(best.values(), key=lambda x: -x["n"])[:limit]
    return [{"brand": x["brand"], "model": x["model"]} for x in out]


# ============ ЕДИНЫЙ КУРС ДОЛЛАРА ============
# Курс задаёт главная (или самостоятельная) точка — он действует на неё и на
# все её филиалы. У товара закупка бывает в сумах или в долларах:
#   • purchase_currency='USD' — хранится purchase_usd_cents (сколько $ стоит
#     единица), а purchase_price (сумы) всегда = $ × текущий курс. При смене
#     курса сумы пересчитываются у всей сети, склад переоценивается;
#   • purchase_currency='UZS' (по умолчанию) — сумы не меняются, $-эквивалент
#     в интерфейсе считается делением на курс.
# Прошлые продажи не меняются: в записи замены хранится закупка в сумах на
# момент продажи, а прибыль в $ считается по курсу того дня (история курса).

def _migrate_usd(conn):
    p_cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "purchase_currency" not in p_cols:
        conn.execute("ALTER TABLE products ADD COLUMN purchase_currency TEXT DEFAULT 'UZS'")
    if "purchase_usd_cents" not in p_cols:
        conn.execute("ALTER TABLE products ADD COLUMN purchase_usd_cents INTEGER")
    s_cols = {r[1] for r in conn.execute("PRAGMA table_info(shops)").fetchall()}
    if "usd_setup_done" not in s_cols:
        conn.execute("ALTER TABLE shops ADD COLUMN usd_setup_done INTEGER DEFAULT 0")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS usd_rate_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        rate REAL NOT NULL,
        prev_rate REAL,
        reval_amount INTEGER DEFAULT 0,
        usd_products INTEGER DEFAULT 0,
        set_at TEXT NOT NULL
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_usd_rate_history_shop ON usd_rate_history(shop_id, set_at)")
    # стартовая запись истории: текущий курс точки считается действовавшим «всегда»
    # (для пересчёта прошлой прибыли в $), если истории ещё нет
    conn.execute("""
        INSERT INTO usd_rate_history (shop_id, rate, prev_rate, set_at)
        SELECT s.id, s.usd_rate, NULL, '2000-01-01 00:00:00' FROM shops s
        WHERE s.usd_rate > 0 AND NOT EXISTS (SELECT 1 FROM usd_rate_history h WHERE h.shop_id = s.id)
    """)
    # если закупку долларового товара поменяли в сумах (пополнение, приёмка
    # заказа, перемещение, импорт) — пересчитываем его $ по курсу сети
    conn.execute("DROP TRIGGER IF EXISTS trg_products_usd_sync")
    conn.execute("""
    CREATE TRIGGER trg_products_usd_sync
    AFTER UPDATE OF purchase_price ON products
    WHEN NEW.purchase_currency = 'USD' AND NEW.purchase_price IS NOT NULL
         AND NEW.purchase_price IS NOT OLD.purchase_price
    BEGIN
        UPDATE products SET purchase_usd_cents = COALESCE(
            (SELECT CAST(ROUND(NEW.purchase_price * 100.0 / r.rate) AS INTEGER) FROM (
                SELECT COALESCE(
                    (SELECT p.usd_rate FROM shops p WHERE p.id = s.parent_shop_id AND p.usd_rate > 0),
                    NULLIF(s.usd_rate, 0)) AS rate
                FROM shops s WHERE s.id = NEW.shop_id) r WHERE r.rate > 0),
            purchase_usd_cents)
        WHERE id = NEW.id;
    END
    """)
    conn.commit()


def _rate_head_id(shop_id: int):
    """Чей курс действует на точку: у филиала — главной точки."""
    shop = get_shop(shop_id)
    if not shop:
        return None
    return shop.get("parent_shop_id") or shop["id"]


def _round_usd_cents(usd) -> int:
    return int(round(float(usd) * 100))


def _usd_price(cents, rate):
    return int(round(cents * rate / 100)) if cents is not None and rate else None


def get_usd_rate_history(shop_id: int, limit: int = 12):
    head = _rate_head_id(shop_id)
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT rate, prev_rate, reval_amount, usd_products, set_at FROM usd_rate_history
            WHERE shop_id=? AND set_at > '2000-01-01 00:00:00' ORDER BY set_at DESC, id DESC LIMIT ?
        """, (head, limit)).fetchall()
        return [dict(r) for r in rows]


def last_usd_revaluation(shop_id: int):
    """Последняя переоценка склада от смены курса (для сводки склада)."""
    h = get_usd_rate_history(shop_id, 1)
    return h[0] if h and h[0].get("prev_rate") else None


def usd_rate_fn(shop_id: int):
    """Функция дата → курс, действовавший в тот день (по истории курса сети).
    Для пересчёта прошлой прибыли и расходов в $ по курсу дня операции."""
    head = _rate_head_id(shop_id)
    with get_conn() as conn:
        rows = conn.execute("SELECT rate, set_at FROM usd_rate_history WHERE shop_id=? ORDER BY set_at, id",
                            (head,)).fetchall()
    points = [(r["set_at"][:10], r["rate"]) for r in rows if r["rate"]]
    fallback = shop_usd_rate(shop_id)
    if not points:
        return lambda d: fallback

    def rate_on(day):
        day = (day or "")[:10]
        best = points[0][1]
        for d, r in points:
            if d <= day:
                best = r
            else:
                break
        return best
    return rate_on


def _network_ids(head_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT id FROM shops WHERE id=? OR parent_shop_id=?", (head_id, head_id)).fetchall()
    return [r["id"] for r in rows]


def _network_usd_products(conn, ids):
    marks = ",".join("?" * len(ids))
    return conn.execute(f"""
        SELECT p.*, COALESCE(s.shop_name, s.username) AS shop_name FROM products p
        JOIN shops s ON s.id = p.shop_id
        WHERE p.shop_id IN ({marks}) AND p.is_active=1 AND p.purchase_currency='USD'
          AND p.purchase_usd_cents IS NOT NULL
    """, ids).fetchall()


def price_suggestions(head_id: int, old_rate, new_rate):
    """Курс вырос — у долларовых товаров закупка в сумах подорожала. Предлагаем
    поднять цену продажи на тот же процент (округление до 1 000 сум)."""
    if not old_rate or not new_rate or new_rate <= old_rate:
        return []
    k = new_rate / old_rate
    ids = _network_ids(head_id)
    with get_conn() as conn:
        rows = _network_usd_products(conn, ids)
    # филиал с ценой как у главной пойдёт за ней сам — вторая строка не нужна
    head_sell = {_norm_product_key(p): p["sell_price"] for p in rows if p["shop_id"] == head_id}
    out = []
    for p in rows:
        sell = p["sell_price"]
        if not sell:
            continue
        if p["shop_id"] != head_id and not dict(p).get("sell_own") and head_sell.get(_norm_product_key(p)) == sell:
            continue
        proposed = int(round(sell * k / 1000.0)) * 1000
        if proposed <= sell:
            continue
        buy = p["purchase_price"]
        out.append({"product_id": p["id"], "shop_id": p["shop_id"], "shop_name": p["shop_name"],
                    "is_head": p["shop_id"] == head_id, "name": p["name"], "category": p["category"],
                    "unit": p["unit"], "sell_price": sell, "proposed": proposed, "purchase_price": buy,
                    "margin_pct": round((sell - buy) / buy * 100) if buy else None,
                    "new_margin_pct": round((proposed - buy) / buy * 100) if buy else None})
    out.sort(key=lambda x: (not x["is_head"], x["shop_name"] or "", x["name"]))
    return out


@_serialized
def set_network_usd_rate(head_id: int, rate: float) -> dict:
    """Новый курс сети: курс главной точки, у филиалов свой курс сбрасывается
    (они берут курс главной). Долларовые товары всей сети переоцениваются в
    сумах; изменение стоимости склада записывается в историю курса."""
    ids = _network_ids(head_id)
    with get_conn() as conn:
        head = conn.execute("SELECT usd_rate FROM shops WHERE id=?", (head_id,)).fetchone()
        old = head["usd_rate"] if head else None
        # сначала курс (триггер пересчёта $ читает курс сети), потом товары
        conn.execute("UPDATE shops SET usd_rate=? WHERE id=?", (rate, head_id))
        conn.execute("UPDATE shops SET usd_rate=NULL WHERE parent_shop_id=?", (head_id,))
        reval = 0
        count = 0
        for p in _network_usd_products(conn, ids):
            new_price = _usd_price(p["purchase_usd_cents"], rate)
            old_price = p["purchase_price"] or 0
            if new_price != p["purchase_price"]:
                conn.execute("UPDATE products SET purchase_price=? WHERE id=?", (new_price, p["id"]))
            reval += max(p["stock_qty"] or 0, 0) * (new_price - old_price)
            count += 1
        if old != rate:
            conn.execute("""INSERT INTO usd_rate_history (shop_id, rate, prev_rate, reval_amount, usd_products, set_at)
                            VALUES (?, ?, ?, ?, ?, ?)""", (head_id, rate, old, int(round(reval)), count, _now_str()))
        conn.commit()
    pct = round((rate - old) / old * 100, 2) if old else None
    return {"old_rate": old, "rate": rate, "pct": pct, "reval": int(round(reval)), "usd_products": count,
            "suggestions": price_suggestions(head_id, old, rate)}


@_serialized
def apply_price_suggestions(head_id: int, items) -> int:
    """Поднять цены продажи, выбранные в окне после смены курса (только товары сети)."""
    import prices
    return prices.change(head_id, [i for i in items or [] if isinstance(i, dict)], "rate")["updated"]


def usd_setup_products(head_id: int):
    """Все товары сети с закупкой — для разметки «какие закупаются в $»."""
    ids = _network_ids(head_id)
    marks = ",".join("?" * len(ids))
    with get_conn() as conn:
        rows = conn.execute(f"""
            SELECT p.id, p.shop_id, p.name, p.category, p.unit, p.stock_qty, p.sell_price, p.purchase_price,
                   p.purchase_currency, p.purchase_usd_cents, COALESCE(s.shop_name, s.username) AS shop_name
            FROM products p JOIN shops s ON s.id = p.shop_id
            WHERE p.shop_id IN ({marks}) AND p.is_active=1
            ORDER BY (p.shop_id <> ?), s.shop_name, p.category, p.name
        """, (*ids, head_id)).fetchall()
        done = conn.execute("SELECT usd_setup_done FROM shops WHERE id=?", (head_id,)).fetchone()
    return {"done": bool(done and done["usd_setup_done"]),
            "products": [{**dict(r), "is_head": r["shop_id"] == head_id} for r in rows]}


@_serialized
def mark_usd_products(head_id: int, usd_ids, entered_rate: float) -> dict:
    """Разметка товаров сети: отмеченные — закупка в $ (переводим сумы в $
    по курсу, по которому их вводили), остальные — в сумах. Затем сумы
    долларовых товаров пересчитываются по текущему курсу."""
    ids = _network_ids(head_id)
    want = {int(x) for x in usd_ids or []}
    marks = ",".join("?" * len(ids))
    with get_conn() as conn:
        cur_rate = conn.execute("SELECT usd_rate FROM shops WHERE id=?", (head_id,)).fetchone()["usd_rate"]
        rows = conn.execute(f"SELECT * FROM products WHERE shop_id IN ({marks}) AND is_active=1", ids).fetchall()
        reval = 0
        marked = 0
        for p in rows:
            if p["id"] in want and p["purchase_price"] is not None:
                if p["purchase_currency"] == "USD" and p["purchase_usd_cents"] is not None:
                    cents = p["purchase_usd_cents"]
                else:
                    cents = int(round(p["purchase_price"] * 100.0 / entered_rate))
                new_price = _usd_price(cents, cur_rate) if cur_rate else p["purchase_price"]
                conn.execute("UPDATE products SET purchase_currency='USD', purchase_usd_cents=? WHERE id=?",
                             (cents, p["id"]))
                if new_price != p["purchase_price"]:
                    conn.execute("UPDATE products SET purchase_price=? WHERE id=?", (new_price, p["id"]))
                    reval += max(p["stock_qty"] or 0, 0) * (new_price - p["purchase_price"])
                marked += 1
            elif p["id"] not in want and p["purchase_currency"] == "USD":
                conn.execute("UPDATE products SET purchase_currency='UZS', purchase_usd_cents=NULL WHERE id=?",
                             (p["id"],))
        conn.execute("UPDATE shops SET usd_setup_done=1 WHERE id=?", (head_id,))
        conn.commit()
    return {"marked": marked, "reval": int(round(reval))}


def set_product_currency(conn, product_id: int, shop_id: int, currency, usd=None, fallback_price=None):
    """Валюта закупки одного товара (из формы «Изменить»/«Новый товар»).
    Для $: хранит $ и ставит сумы = $ × курс сети. Возвращает сумы."""
    if currency == "USD" and usd not in (None, ""):
        cents = _round_usd_cents(usd)
        rate = shop_usd_rate(shop_id)
        price = _usd_price(cents, rate) if rate else fallback_price
        conn.execute("UPDATE products SET purchase_currency='USD', purchase_usd_cents=? WHERE id=?", (cents, product_id))
        if price is not None:
            conn.execute("UPDATE products SET purchase_price=? WHERE id=?", (price, product_id))
        return price
    if currency == "UZS":
        conn.execute("UPDATE products SET purchase_currency='UZS', purchase_usd_cents=NULL WHERE id=?", (product_id,))
    return None


def _rows_usd(rows, rate_on, amount_key, date_key):
    total, missing = 0.0, 0
    for r in rows:
        rate = rate_on(r[date_key])
        if rate:
            total += (r[amount_key] or 0) / rate
        elif r[amount_key]:
            missing += 1
    return total, missing


def profit_usd_range(shop_id: int, date_from: str, date_to: str, rate_on=None) -> dict:
    """Прибыль и расходы точки за период в $ — каждая продажа и каждый расход
    по курсу своего дня (история курса), а не по сегодняшнему."""
    rate_on = rate_on or usd_rate_fn(shop_id)
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.items_json, oc.change_date, COALESCE(oc.discount_amount, 0) AS discount
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.change_date <= ?
        """, (shop_id, date_from, date_to)).fetchall()
        exp = conn.execute("""SELECT amount, expense_date FROM expense_entries
                              WHERE shop_id=? AND expense_date >= ? AND expense_date <= ?""",
                           (shop_id, date_from, date_to)).fetchall()
    per_day = {}
    for row in rows:
        try:
            items = json.loads(row["items_json"]) if row["items_json"] else None
        except (ValueError, TypeError):
            items = None
        g_, sv_, _u, dp_ = _row_profit_parts(items, row["discount"]) if items else (0, 0, 0, 0)
        p = g_ + sv_ - dp_
        d = (row["change_date"] or "")[:10]
        per_day[d] = per_day.get(d, 0) + p
    profit = 0.0
    no_rate = False
    for d, v in per_day.items():
        rate = rate_on(d)
        if rate:
            profit += v / rate
        elif v:
            no_rate = True
    expenses, miss = _rows_usd(exp, rate_on, "amount", "expense_date")
    if rate_on("9999-12-31") is None:
        return {"profit_usd": None, "expenses_usd": None, "net_usd": None}
    return {"profit_usd": round(profit, 2), "expenses_usd": round(expenses, 2),
            "net_usd": round(profit - expenses, 2), "partial": no_rate or bool(miss)}


def profit_stats_usd(shop_id: int) -> dict:
    """Прибыль в $ за те же периоды, что get_profit_stats."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    starts = {"today": today,
              "yesterday": (now - timedelta(days=1)).strftime("%Y-%m-%d"),
              "week": (now - timedelta(days=now.weekday())).strftime("%Y-%m-%d"),
              "month": now.strftime("%Y-%m-01"), "year": now.strftime("%Y-01-01")}
    rate_on = usd_rate_fn(shop_id)
    out = {}
    for k, start in starts.items():
        end = start if k == "yesterday" else today
        out[k] = profit_usd_range(shop_id, start, end, rate_on)["profit_usd"]
    return out


def sum_usd_dicts(parts) -> dict:
    out = {}
    for d in parts:
        for k, v in d.items():
            if v is None:
                out.setdefault(k, None)
                continue
            out[k] = round((out.get(k) or 0) + v, 2)
    return out


def _copy_currency(conn, src, dst_id):
    """Товар уходит в другую точку сети вместе с валютой закупки ($ или сумы)."""
    if src.get("purchase_currency") == "USD" and src.get("purchase_usd_cents") is not None:
        conn.execute("UPDATE products SET purchase_currency='USD', purchase_usd_cents=? WHERE id=?",
                     (src["purchase_usd_cents"], dst_id))
    elif src.get("purchase_price") is not None:
        conn.execute("UPDATE products SET purchase_currency='UZS', purchase_usd_cents=NULL WHERE id=?", (dst_id,))


# ======================================================================
# Мини-приложение клиента (Telegram Mini App): «Мой гараж» и документы.
# Клиент входит по своему Telegram ID — и видит СВОИ машины из всех точек
# OilBook (у каждой точки своя строка clients, но Telegram ID один и тот же).
# Чужие данные сюда не попадают: всё выбирается только по telegram_id.
# ======================================================================

CLIENT_DOC_KINDS = ("insurance", "inspection", "gas", "tint", "proxy", "other")
CLIENT_DOC_STAGES = (30, 7, 1)  # за сколько дней до конца срока напоминаем
CLIENT_DOCS_MAX = 50


def _migrate_client_documents(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS client_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            title TEXT,
            plate TEXT,
            expires_on TEXT NOT NULL,
            lang TEXT,
            notified_stage INTEGER,
            created_at TEXT DEFAULT (datetime('now'))
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_client_docs_tg ON client_documents(telegram_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_client_docs_exp ON client_documents(expires_on)")
    conn.commit()


def _public_shop(shop) -> dict:
    """Только то, что клиент и так видит в боте по кнопке «О пункте»."""
    if not shop:
        return {}
    return {"id": shop["id"], "name": shop["shop_name"] or "", "phone": shop["phone"] or "",
            "address": shop["address"] or "", "hours": shop["hours"] or "",
            "lat": shop["lat"], "lon": shop["lon"]}


def miniapp_garage(telegram_id: int) -> dict:
    """Машины клиента из всех точек OilBook: одна карточка на госномер, даже
    если машину обслуживали в нескольких точках. Для каждой — оценка «до
    замены» (по сроку и пробегу) и сервисная книжка без внутренних данных
    точки (закупочных цен и т.п.)."""
    today = datetime.now().date()
    with get_conn() as conn:
        clients = conn.execute("""
            SELECT cl.id, cl.full_name, cl.shop_id FROM clients cl
            JOIN shops s ON s.id = cl.shop_id
            WHERE cl.telegram_id=? AND s.is_active=1
        """, (telegram_id,)).fetchall()
        if not clients:
            return {"name": None, "cars": [], "shop": None}
        shops = {}
        merged = {}
        for cl in clients:
            if cl["shop_id"] not in shops:
                shops[cl["shop_id"]] = conn.execute("SELECT * FROM shops WHERE id=?", (cl["shop_id"],)).fetchone()
            cars = conn.execute("SELECT * FROM cars WHERE client_id=? AND shop_id=?",
                                (cl["id"], cl["shop_id"])).fetchall()
            for car in cars:
                plate = normalize_plate(car["plate_number"] or "")
                entry = merged.setdefault(plate, {"plate": plate, "rows": [], "history": []})
                entry["rows"].append(dict(car))
                for h in conn.execute("SELECT * FROM oil_changes WHERE car_id=? ORDER BY change_date DESC, id DESC",
                                      (car["id"],)).fetchall():
                    h = dict(h)
                    h["_shop_id"] = car["shop_id"]
                    h["_passport"] = car["passport_token"]
                    entry["history"].append(h)
        # «Вы записаны» — несколько дней после нажатия; не приехал — кнопка снова работает
        booked_ids = {h["id"] for e in merged.values() for h in e["history"]
                      if h.get("status") == "booked" and _booked_recently(conn, h["id"])}
    result_cars = []
    for plate, entry in merged.items():
        history = sorted(entry["history"], key=lambda h: (h.get("change_date") or "", h["id"]), reverse=True)
        rows = entry["rows"]
        brand = next((r["car_brand"] for r in rows if r.get("car_brand")), None)
        model = next((r["car_model"] for r in rows if r.get("car_model")), None)
        last = history[0] if history else None
        shop_id = last["_shop_id"] if last else rows[0]["shop_id"]
        passport = (last or {}).get("_passport") or rows[0].get("passport_token")
        health = car_health(history, today) if history else {"est_km": None, "oil": None}
        next_day = _day(last.get("next_change_date")) if last else None
        km_left = None
        if last and last.get("next_mileage") and health.get("est_km") is not None:
            km_left = last["next_mileage"] - health["est_km"]
        # масло АКПП: срок хранится в последней записи машины (переносится с визита замены)
        atf = None
        if last and (last.get("atf_next_date") or last.get("atf_next_mileage")):
            atf_day = _day(last.get("atf_next_date"))
            atf = {"next_date": last.get("atf_next_date"), "next_mileage": last.get("atf_next_mileage"),
                   "days_left": (atf_day - today).days if atf_day else None,
                   "km_left": (last["atf_next_mileage"] - health["est_km"])
                   if last.get("atf_next_mileage") and health.get("est_km") is not None else None,
                   "ratio": round(health["atf"], 3) if health.get("atf") is not None else None}
        book = []
        for h in history:
            items = [{"key": i.get("key"), "name": i.get("name"), "brand": i.get("brand"), "qty": i.get("qty"),
                      "unit": i.get("unit")} for i in _service_items(h)]
            shop_row = shops.get(h["_shop_id"])
            book.append({
                "date": h.get("change_date"), "shop": shop_row["shop_name"] if shop_row else "",
                "mileage": h.get("mileage"), "service": h.get("service_type"), "oil": h.get("oil_brand"),
                "filter": bool(h.get("filter_changed")), "items": items, "cost": h.get("cost"),
                "next_date": h.get("next_change_date"), "next_mileage": h.get("next_mileage"),
            })
        result_cars.append({
            "plate": plate, "brand": brand, "model": model, "passport": passport,
            "shop": _public_shop(shops.get(shop_id)),
            "last_date": last.get("change_date") if last else None,
            "last_mileage": last.get("mileage") if last else None,
            "next_date": last.get("next_change_date") if last else None,
            "next_mileage": last.get("next_mileage") if last else None,
            "days_left": (next_day - today).days if next_day else None,
            "km_left": km_left, "est_km": health.get("est_km"),
            "oil_ratio": round(health["oil"], 3) if health.get("oil") is not None else None,
            "atf": atf,
            "booked": bool(last) and last["id"] in booked_ids,
            "history": book,
        })
    # сначала те, кому замена нужна раньше
    result_cars.sort(key=lambda c: (c["oil_ratio"] is None, -(c["oil_ratio"] or 0)))
    newest = max(clients, key=lambda c: c["id"])
    # здороваемся именем с самой первой карточки — позже добавляют машины родных
    first = min(clients, key=lambda c: c["id"])
    main_shop = result_cars[0]["shop"] if result_cars else _public_shop(shops.get(newest["shop_id"]))
    return {"name": first["full_name"], "cars": result_cars, "shop": main_shop}


BOOKED_DAYS = 3   # столько дней после «Записаться» кнопка в «Моём гараже» — «Вы записаны»


def _booked_recently(conn, oil_change_id: int) -> bool:
    since = (datetime.now() - timedelta(days=BOOKED_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    return conn.execute("SELECT 1 FROM nudge_log WHERE oil_change_id=? AND kind='booked' AND created_at >= ? LIMIT 1",
                        (oil_change_id, since)).fetchone() is not None


def miniapp_book(telegram_id: int, plate: str):
    """Клиент нажал «Записаться» в мини-приложении: последняя запись его
    машины (только его — по Telegram ID) помечается «записался». Возвращает
    данные для уведомления точки или None, если машина не его."""
    plate, raw = normalize_plate(plate), plate_raw(plate)
    if not plate:
        return None
    with get_conn() as conn:
        row = conn.execute("""
            SELECT oc.id, oc.status, oc.car_id FROM oil_changes oc
            JOIN cars c ON c.id = oc.car_id
            JOIN clients cl ON cl.id = c.client_id
            JOIN shops s ON s.id = c.shop_id
            WHERE cl.telegram_id=? AND c.plate_number IN (?, ?) AND s.is_active=1
            ORDER BY oc.change_date DESC, oc.id DESC LIMIT 1
        """, (telegram_id, plate, raw)).fetchone()
        # уже записан — точка об этом знает, второе уведомление ей не нужно
        again = bool(row) and row["status"] == "booked" and _booked_recently(conn, row["id"])
    if not row:
        return None
    if not again:
        mark_booked(row["id"])
    ctx = get_oil_change_with_context(row["id"])
    if ctx:
        ctx["already"] = again
    return ctx


@_serialized
def snooze_reminder(oil_change_id: int, kinds: str = "o", days: int = 7):
    """«Напомнить через неделю»: счётчик напоминаний не растёт, а дата
    прошлого напоминания сдвигается так, чтобы повтор пришёл через days дней
    (обычный повтор — раз в FOLLOWUP_INTERVAL_DAYS)."""
    shift = (datetime.now() - timedelta(days=max(0, FOLLOWUP_INTERVAL_DAYS - days))).strftime("%Y-%m-%d")
    with get_conn() as conn:
        if "o" in kinds:
            conn.execute("UPDATE oil_changes SET last_reminder_date=?, reminder_count=MAX(COALESCE(reminder_count, 0), 1), "
                         "status=CASE WHEN status='booked' THEN 'active' ELSE status END WHERE id=?",
                         (shift, oil_change_id))
        if "a" in kinds:
            conn.execute("UPDATE oil_changes SET atf_last_reminder_date=?, "
                         "atf_reminder_count=MAX(COALESCE(atf_reminder_count, 0), 1) WHERE id=?",
                         (shift, oil_change_id))
        conn.commit()


def reminder_item(oil_change_id: int):
    """Запись в том же виде, что строка get_due_reminders — чтобы заново
    собрать карточку-напоминание после нажатия в ней."""
    with get_conn() as conn:
        row = conn.execute("""
            SELECT oc.*, c.plate_number, c.shop_id, c.car_brand, c.car_model, cl.full_name as owner_name,
                   cl.telegram_id, cl.phone as owner_phone, s.shop_name, s.notify_telegram_id, s.language
            FROM oil_changes oc
            JOIN cars c ON c.id = oc.car_id
            JOIN clients cl ON cl.id = c.client_id
            JOIN shops s ON s.id = c.shop_id
            WHERE oc.id=?
        """, (oil_change_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    nd = _day(item.get("next_change_date"))
    item["days_left"] = (nd - datetime.now().date()).days if nd else None
    return item


def latest_client_change(telegram_id: int):
    """Последняя запись самой «срочной» машины клиента — для показа примера
    карточки-напоминания (/demo)."""
    with get_conn() as conn:
        row = conn.execute("""
            SELECT oc.id FROM oil_changes oc
            JOIN cars c ON c.id = oc.car_id
            JOIN clients cl ON cl.id = c.client_id
            JOIN shops s ON s.id = c.shop_id
            WHERE cl.telegram_id=? AND s.is_active=1 AND c.plate_number <> '#SALE'
              AND oc.id = (SELECT MAX(o2.id) FROM oil_changes o2 WHERE o2.car_id = c.id)
            ORDER BY COALESCE(oc.next_change_date, '9999') ASC LIMIT 1
        """, (telegram_id,)).fetchone()
    return row["id"] if row else None


def shop_owner_telegram(telegram_id: int) -> bool:
    """Этот Telegram — владелец (уведомления) какой-то активной точки."""
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM shops WHERE notify_telegram_id=? AND is_active=1 LIMIT 1",
                            (str(telegram_id),)).fetchone() is not None


def reminder_card(item: dict, today=None) -> dict:
    """Данные для «живой» карточки напоминания: доля срока (0..1+), сколько
    км примерно осталось, прошлая замена и что заливали."""
    today = today or datetime.now().date()
    last_day = _day(item.get("change_date"))
    next_day = _day(item.get("next_change_date"))
    ratio = None
    if last_day and next_day and next_day > last_day:
        ratio = (today - last_day).days / (next_day - last_day).days
    est_km = km_left = None
    hist = []
    if item.get("car_id"):
        with get_conn() as conn:
            hist = [dict(h) for h in conn.execute(
                "SELECT id, change_date, mileage, daily_km FROM oil_changes WHERE car_id=?", (item["car_id"],))]
    if not hist and item.get("mileage") and last_day:
        hist = [{"id": item.get("id"), "change_date": item.get("change_date"), "mileage": item["mileage"],
                 "daily_km": item.get("daily_km")}]
    est_km = estimate_km_now(hist, today)
    if est_km is not None and item.get("next_mileage"):
        km_left = item["next_mileage"] - est_km
        if item.get("mileage") and item["next_mileage"] > item["mileage"]:
            r2 = (est_km - item["mileage"]) / (item["next_mileage"] - item["mileage"])
            ratio = r2 if ratio is None else max(ratio, r2)
    oil = next((i for i in _service_items(item) if i.get("key") == "fluid_0"), None)
    oil_text = None
    if oil:
        qty = oil.get("qty")
        oil_text = (oil.get("brand") or oil.get("name") or "").strip()
        if qty:
            oil_text += f" · {str(qty).replace('.', ',')} л"
    elif item.get("oil_brand"):
        oil_text = item["oil_brand"]
    return {"ratio": ratio, "est_km": est_km, "km_left": km_left, "oil": oil_text or None,
            "days_left": (next_day - today).days if next_day else None,
            "last_date": item.get("change_date"), "last_mileage": item.get("mileage"),
            "next_date": item.get("next_change_date"), "next_mileage": item.get("next_mileage"),
            "atf_next_date": item.get("atf_next_date"), "atf_next_mileage": item.get("atf_next_mileage")}


def passport_full(token: str):
    """Сервисный паспорт по ссылке: машина + вся её история по госномеру во
    ВСЕХ точках OilBook (владелец сам решил показать её покупателю — поэтому
    видны и суммы, которые он платил; закупочные цены точек — никогда).
    Плюс итоги: сколько замен, сколько вовремя, не уменьшался ли пробег."""
    car, own = get_car_by_passport_token(token)
    if not car:
        return None, [], {}
    plate = normalize_plate(car["plate_number"] or "")
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.change_date, oc.mileage, oc.service_type, oc.cost, oc.items_json, oc.oil_brand,
                   oc.filter_changed, oc.next_change_date, oc.next_mileage,
                   COALESCE(oc.discount_amount, 0) AS discount_amount, s.shop_name, s.address AS shop_address
            FROM oil_changes oc
            JOIN cars c ON c.id = oc.car_id
            JOIN shops s ON s.id = c.shop_id
            WHERE c.plate_number=? AND s.is_active=1
            ORDER BY oc.change_date DESC, oc.id DESC
        """, (plate,)).fetchall()
        brand_row = conn.execute("""SELECT car_brand, car_model FROM cars WHERE plate_number=?
                                    AND COALESCE(car_brand, '') <> '' ORDER BY id DESC LIMIT 1""", (plate,)).fetchone()
    if brand_row and not car.get("car_brand"):
        car["car_brand"], car["car_model"] = brand_row["car_brand"], brand_row["car_model"]
    history = []
    for r in rows:
        h = dict(r)
        h["lines"] = [{"name": i.get("name"), "brand": i.get("brand"), "qty": i.get("qty"),
                       "unit": i.get("unit") or ("l" if str(i.get("key") or "").startswith("fluid") else None),
                       "total": i.get("total")}
                      for i in _service_items(h) if i.get("name")]
        h["_oil"] = _has_engine_oil(h)
        h.pop("items_json", None)
        dd = str(h.get("change_date") or "")[:10].split("-")
        h["date_fmt"] = f"{dd[2]}.{dd[1]}.{dd[0]}" if len(dd) == 3 else (h.get("change_date") or "")
        history.append(h)
    # вовремя: следующая замена пришла не позже срока прошлой (+7 дней)
    # или не позже её пробега (+500 км)
    checked = on_time = 0
    chron = list(reversed(history))
    # считаем только замены масла: шиномонтаж или фильтр между ними — не «вовремя»
    oils = [h for h in chron if h.pop("_oil")]
    for prev, cur in zip(oils, oils[1:]):
        nd, cd = _day(prev.get("next_change_date")), _day(cur.get("change_date"))
        by_date = bool(nd and cd) and cd <= nd + timedelta(days=7)
        by_km = bool(prev.get("next_mileage") and cur.get("mileage")) and cur["mileage"] <= prev["next_mileage"] + 500
        if (nd and cd) or (prev.get("next_mileage") and cur.get("mileage")):
            checked += 1
            on_time += 1 if (by_date or by_km) else 0
    kms = [h["mileage"] for h in chron if h.get("mileage")]
    stats = {
        "count": len(history),
        "on_time": round(on_time * 100 / checked) if checked else None,
        "last_km": kms[-1] if kms else None,
        "km_ok": all(b >= a for a, b in zip(kms, kms[1:])) if len(kms) >= 2 else None,
        "since": chron[0]["date_fmt"] if chron else None,
        "shops": len({h["shop_name"] for h in history}),
    }
    return car, history, stats


def _clean_doc(kind, title, plate, expires_on):
    if kind not in CLIENT_DOC_KINDS:
        return None, "bad_kind"
    try:
        d = datetime.strptime(str(expires_on or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None, "bad_date"
    if d.year < 2000 or d.year > 2100:
        return None, "bad_date"
    title = (str(title or "").strip()[:60]) or None
    plate = normalize_plate(str(plate or ""))[:15] or None
    return {"kind": kind, "title": title, "plate": plate, "expires_on": d.strftime("%Y-%m-%d")}, None


def list_client_documents(telegram_id: int) -> list:
    today = datetime.now().date()
    with get_conn() as conn:
        rows = conn.execute("SELECT id, kind, title, plate, expires_on FROM client_documents "
                            "WHERE telegram_id=? ORDER BY expires_on, id", (telegram_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["days_left"] = (_day(d["expires_on"]) - today).days
        out.append(d)
    return out


@_serialized
def save_client_document(telegram_id: int, data: dict, doc_id: int = None, lang: str = None) -> dict:
    """Добавить или изменить документ клиента. Изменили срок — напоминания
    начнутся заново (за 30, 7 и 1 день до нового срока)."""
    doc, err = _clean_doc(data.get("kind"), data.get("title"), data.get("plate"), data.get("expires_on"))
    if err:
        return {"ok": False, "error": err}
    lang = lang if lang in ("ru", "uz") else None
    with get_conn() as conn:
        if doc_id:
            cur = conn.execute("SELECT expires_on FROM client_documents WHERE id=? AND telegram_id=?",
                               (doc_id, telegram_id)).fetchone()
            if not cur:
                return {"ok": False, "error": "not_found"}
            reset = cur["expires_on"] != doc["expires_on"]
            conn.execute(f"""UPDATE client_documents SET kind=?, title=?, plate=?, expires_on=?,
                             lang=COALESCE(?, lang){', notified_stage=NULL' if reset else ''}
                             WHERE id=? AND telegram_id=?""",
                         (doc["kind"], doc["title"], doc["plate"], doc["expires_on"], lang, doc_id, telegram_id))
            new_id = doc_id
        else:
            n = conn.execute("SELECT COUNT(*) FROM client_documents WHERE telegram_id=?", (telegram_id,)).fetchone()[0]
            if n >= CLIENT_DOCS_MAX:
                return {"ok": False, "error": "too_many"}
            new_id = conn.execute("INSERT INTO client_documents (telegram_id, kind, title, plate, expires_on, lang) "
                                  "VALUES (?, ?, ?, ?, ?, ?)",
                                  (telegram_id, doc["kind"], doc["title"], doc["plate"], doc["expires_on"], lang)).lastrowid
        conn.commit()
    return {"ok": True, "id": new_id}


@_serialized
def delete_client_document(telegram_id: int, doc_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM client_documents WHERE id=? AND telegram_id=?", (doc_id, telegram_id))
        conn.commit()
        return cur.rowcount > 0


def due_client_document_reminders(today=None) -> list:
    """Документы, по которым пора напомнить: до конца срока осталось 30, 7
    или 1 день (или меньше, если документ добавили уже поздно), и об этом
    рубеже ещё не напоминали. Просроченные не трогаем."""
    today = today or datetime.now().date()
    horizon = (today + timedelta(days=max(CLIENT_DOC_STAGES))).strftime("%Y-%m-%d")
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM client_documents WHERE expires_on >= ? AND expires_on <= ?",
                            (today.strftime("%Y-%m-%d"), horizon)).fetchall()
    due = []
    for r in rows:
        d = dict(r)
        days_left = (_day(d["expires_on"]) - today).days
        stage = min(s for s in CLIENT_DOC_STAGES if days_left <= s)
        if d["notified_stage"] is None or stage < d["notified_stage"]:
            d["days_left"], d["stage"] = days_left, stage
            due.append(d)
    return due


@_serialized
def mark_client_document_notified(doc_id: int, stage: int):
    with get_conn() as conn:
        conn.execute("UPDATE client_documents SET notified_stage=? WHERE id=?", (stage, doc_id))
        conn.commit()


def client_lang_by_telegram(telegram_id: int) -> str:
    """Язык клиента — язык точки, к которой он привязан последним."""
    with get_conn() as conn:
        row = conn.execute("""
            SELECT s.language FROM clients cl JOIN shops s ON s.id = cl.shop_id
            WHERE cl.telegram_id=? ORDER BY cl.linked_at DESC, cl.id DESC LIMIT 1
        """, (telegram_id,)).fetchone()
    return (row["language"] if row else None) or "ru"



# ---------- Касса сотрудника: наличные копятся, пока владелец не примет ----------
# Остаток в кассе НЕ хранится отдельной цифрой — он всегда считается заново:
#   наличные из замен, внесённых сотрудником
# + погашения долгов, принятые сотрудником
# − всё, что владелец уже принял (cash_handovers, кроме отменённых).
# Поэтому исправление/удаление записи сразу честно меняет кассу, а сбой
# посреди операции не может «потерять» деньги. Записи, внесённые до появления
# этой функции (employee_id пустой), в кассу не попадают — касса стартует с 0.

def _migrate_cash(conn):
    oc_cols = {r[1] for r in conn.execute("PRAGMA table_info(oil_changes)").fetchall()}
    if "employee_id" not in oc_cols:
        conn.execute("ALTER TABLE oil_changes ADD COLUMN employee_id INTEGER")
    pay_cols = {r[1] for r in conn.execute("PRAGMA table_info(installment_payments)").fetchall()}
    if "employee_id" not in pay_cols:
        conn.execute("ALTER TABLE installment_payments ADD COLUMN employee_id INTEGER")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS cash_handovers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        employee_id INTEGER NOT NULL,
        employee_name TEXT,
        expected INTEGER NOT NULL DEFAULT 0,
        amount INTEGER NOT NULL,
        last_oc_id INTEGER NOT NULL DEFAULT 0,
        last_pay_id INTEGER NOT NULL DEFAULT 0,
        note TEXT,
        status TEXT NOT NULL DEFAULT 'active',
        created_at TEXT NOT NULL,
        cancelled_at TEXT
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cash_handovers_emp ON cash_handovers(shop_id, employee_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_oil_changes_emp ON oil_changes(employee_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_installment_payments_emp ON installment_payments(employee_id)")
    conn.commit()


def _cash_state(conn, shop_id: int, employee_id: int) -> dict:
    """Касса одного сотрудника: остаток + что накопилось после последней сдачи."""
    oc = conn.execute("""
        SELECT COALESCE(SUM(oc.cash_amount), 0) AS cash, COALESCE(MAX(oc.id), 0) AS max_id
        FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
        WHERE oc.employee_id=? AND c.shop_id=?
    """, (employee_id, shop_id)).fetchone()
    pay = conn.execute("""
        SELECT COALESCE(SUM(CASE WHEN p.status='active' AND p.method <> 'card' THEN p.amount ELSE 0 END), 0) AS cash,
               COALESCE(MAX(p.id), 0) AS max_id
        FROM installment_payments p JOIN installment_plans ip ON ip.id = p.plan_id
        WHERE p.employee_id=? AND ip.shop_id=?
    """, (employee_id, shop_id)).fetchone()
    taken = conn.execute("""
        SELECT COALESCE(SUM(amount), 0) FROM cash_handovers
        WHERE shop_id=? AND employee_id=? AND status='active'
    """, (shop_id, employee_id)).fetchone()[0] or 0
    last = conn.execute("""
        SELECT * FROM cash_handovers WHERE shop_id=? AND employee_id=? AND status='active'
        ORDER BY id DESC LIMIT 1
    """, (shop_id, employee_id)).fetchone()
    last_oc = last["last_oc_id"] if last else 0
    last_pay = last["last_pay_id"] if last else 0
    # что пришло ПОСЛЕ последней сдачи — для расшифровки «за что эти деньги»
    since = conn.execute("""
        SELECT COUNT(*) AS n, COALESCE(SUM(oc.cash_amount), 0) AS cash,
               COALESCE(SUM(CASE WHEN c.plate_number <> '#SALE' THEN 1 ELSE 0 END), 0) AS cars,
               COALESCE(SUM(CASE WHEN c.plate_number = '#SALE' AND oc.service_type = 'sale' THEN 1 ELSE 0 END), 0) AS sales,
               COALESCE(SUM(oc.card_amount), 0) AS card, COALESCE(SUM(oc.cost), 0) AS total,
               MIN(oc.change_date) AS d_from
        FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
        WHERE oc.employee_id=? AND c.shop_id=? AND oc.id > ?
    """, (employee_id, shop_id, last_oc)).fetchone()
    since_pay = conn.execute("""
        SELECT COUNT(*) AS n, COALESCE(SUM(CASE WHEN p.method <> 'card' THEN p.amount ELSE 0 END), 0) AS cash,
               COALESCE(SUM(CASE WHEN p.method = 'card' THEN p.amount ELSE 0 END), 0) AS card, MIN(p.paid_date) AS d_from
        FROM installment_payments p JOIN installment_plans ip ON ip.id = p.plan_id
        WHERE p.employee_id=? AND ip.shop_id=? AND p.status='active' AND p.id > ?
    """, (employee_id, shop_id, last_pay)).fetchone()
    balance = int((oc["cash"] or 0) + (pay["cash"] or 0) - taken)
    d_from = min([d for d in (since["d_from"], since_pay["d_from"]) if d] or [None]) if (since["n"] or since_pay["n"]) else None
    # остаток с прошлых сдач (принято не всё) или поправки старых записей
    carry = balance - int(since["cash"] or 0) - int(since_pay["cash"] or 0)
    return {
        "balance": balance,
        "carry": carry,
        "services": since["n"] or 0,
        "cars": since["cars"] or 0,
        "sales": since["sales"] or 0,
        "services_cash": int(since["cash"] or 0),
        "services_card": int(since["card"] or 0),
        "services_total": int(since["total"] or 0),
        "debt_payments": since_pay["n"] or 0,
        "debt_cash": int(since_pay["cash"] or 0),
        "debt_card": int(since_pay["card"] or 0),
        "since": d_from,
        "last_handover": dict(last) if last else None,
        "_max_oc": int(oc["max_id"] or 0),
        "_max_pay": int(pay["max_id"] or 0),
    }


def _public_cash(st: dict) -> dict:
    return {k: v for k, v in st.items() if not k.startswith("_")}


def get_employee_cash(shop_id: int, employee_id: int) -> dict:
    with get_conn() as conn:
        return _public_cash(_cash_state(conn, shop_id, employee_id))


def list_staff_cash(shop_id: int) -> list:
    """Кассы всех сотрудников точки (и выключенных тоже — деньги у них могут остаться)."""
    with get_conn() as conn:
        emps = conn.execute("SELECT id, username, full_name, is_active FROM shop_users WHERE shop_id=? "
                            "ORDER BY is_active DESC, COALESCE(full_name, username)", (shop_id,)).fetchall()
        out = []
        for e in emps:
            st = _public_cash(_cash_state(conn, shop_id, e["id"]))
            st.update({"employee_id": e["id"], "name": e["full_name"] or e["username"],
                       "username": e["username"], "is_active": e["is_active"]})
            out.append(st)
        return out


def employee_cash_entries(shop_id: int, employee_id: int, limit: int = 100) -> list:
    """Что входит в текущую кассу: замены и погашения долгов после последней сдачи."""
    with get_conn() as conn:
        last = conn.execute("""SELECT last_oc_id, last_pay_id FROM cash_handovers
                               WHERE shop_id=? AND employee_id=? AND status='active' ORDER BY id DESC LIMIT 1""",
                            (shop_id, employee_id)).fetchone()
        last_oc = last["last_oc_id"] if last else 0
        last_pay = last["last_pay_id"] if last else 0
        rows = conn.execute("""
            SELECT 'service' AS kind, oc.id AS id, oc.change_date AS d, c.plate_number AS plate,
                   oc.cost AS total, COALESCE(oc.cash_amount, 0) AS cash, COALESCE(oc.card_amount, 0) AS card
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE oc.employee_id=? AND c.shop_id=? AND oc.id > ?
            UNION ALL
            SELECT 'debt' AS kind, p.id AS id, p.paid_date AS d, c.plate_number AS plate,
                   p.amount AS total, CASE WHEN p.method = 'card' THEN 0 ELSE p.amount END AS cash,
                   CASE WHEN p.method = 'card' THEN p.amount ELSE 0 END AS card
            FROM installment_payments p JOIN installment_plans ip ON ip.id = p.plan_id
            LEFT JOIN cars c ON c.id = ip.car_id
            WHERE p.employee_id=? AND ip.shop_id=? AND p.status='active' AND p.id > ?
            ORDER BY d DESC, id DESC LIMIT ?
        """, (employee_id, shop_id, last_oc, employee_id, shop_id, last_pay, limit)).fetchall()
        return [dict(r) for r in rows]


def list_cash_handovers(shop_id: int, employee_id: int = None, limit: int = 30) -> list:
    with get_conn() as conn:
        if employee_id:
            rows = conn.execute("""SELECT * FROM cash_handovers WHERE shop_id=? AND employee_id=?
                                   ORDER BY id DESC LIMIT ?""", (shop_id, employee_id, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM cash_handovers WHERE shop_id=? ORDER BY id DESC LIMIT ?",
                                (shop_id, limit)).fetchall()
        return [{k: r[k] for k in ("id", "employee_id", "employee_name", "expected", "amount",
                                   "status", "created_at", "cancelled_at", "note")} for r in rows]


@_serialized
def accept_cash_handover(shop_id: int, employee_id: int, expected: int, amount: int, note: str = None) -> dict:
    """Владелец принимает кассу. expected — остаток, который он видел на экране:
    если за это время сотрудник внёс ещё одну замену (или запись исправили),
    ничего не принимаем и просим обновить — чтобы не «принять» деньги, которых
    владелец не видел. amount — сколько реально получено (можно меньше остатка:
    разница так и остаётся в кассе сотрудника)."""
    with get_conn() as conn:
        emp = conn.execute("SELECT id, username, full_name FROM shop_users WHERE id=? AND shop_id=?",
                           (employee_id, shop_id)).fetchone()
        if not emp:
            return {"error": "not_found"}
        st = _cash_state(conn, shop_id, employee_id)
        if st["balance"] != expected:
            return {"error": "changed", "balance": st["balance"]}
        if st["balance"] <= 0:
            return {"error": "empty", "balance": st["balance"]}
        if amount <= 0 or amount > st["balance"]:
            return {"error": "amount", "balance": st["balance"]}
        cur = conn.execute("""
            INSERT INTO cash_handovers (shop_id, employee_id, employee_name, expected, amount,
                                        last_oc_id, last_pay_id, note, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
        """, (shop_id, employee_id, emp["full_name"] or emp["username"], st["balance"], amount,
              st["_max_oc"], st["_max_pay"], (note or "").strip()[:200] or None, _now_str()))
        conn.commit()
        hid = cur.lastrowid
        after = _public_cash(_cash_state(conn, shop_id, employee_id))
    return {"ok": True, "id": hid, "cash": after}


@_serialized
def cancel_cash_handover(shop_id: int, handover_id: int) -> dict:
    """Отмена ошибочно принятой кассы — только самой последней у сотрудника
    (иначе запутается «что после какой сдачи»). Запись остаётся в истории
    как «отменено», деньги снова числятся у сотрудника."""
    with get_conn() as conn:
        h = conn.execute("SELECT * FROM cash_handovers WHERE id=? AND shop_id=?", (handover_id, shop_id)).fetchone()
        if not h or h["status"] != "active":
            return {"error": "not_found"}
        last = conn.execute("""SELECT id FROM cash_handovers WHERE shop_id=? AND employee_id=? AND status='active'
                               ORDER BY id DESC LIMIT 1""", (shop_id, h["employee_id"])).fetchone()
        if not last or last["id"] != handover_id:
            return {"error": "not_last"}
        conn.execute("UPDATE cash_handovers SET status='cancelled', cancelled_at=? WHERE id=?",
                     (_now_str(), handover_id))
        conn.commit()
        after = _public_cash(_cash_state(conn, shop_id, h["employee_id"]))
    return {"ok": True, "cash": after}



# ---------- Команда: зарплата, KPI-очки, рейтинг, значки ----------
# Всё считается «на лету» из записей замен — отдельных цифр не храним,
# поэтому исправление/удаление замены сразу честно меняет и зарплату,
# и рейтинг. Хранятся только настройки и деньги, которые реально выдали
# (salary_ops: выплаты и ручные поправки).
#
# Кому засчитывается замена: master_id (кто делал), иначе employee_id
# (кто внёс). Замены владельца (оба пустые) никому не засчитываются.
#
# Деньги для % — только реально полученные: оплата при замене (нал + карта)
# в день замены + погашения долга по этой замене в день погашения.
# Сумма делится на «товары» и «работу» в той же пропорции, что позиции чека.

TEAM_POSITIONS = ("intern", "master", "senior", "expert", "cashier")
# по умолчанию фиксы нет — владелец сам вписывает суммы по должностям
TEAM_POS_DEFAULT = {"intern": 0, "master": 0, "senior": 0, "expert": 0, "cashier": 0}
TEAM_PTS_SERVICE, TEAM_PTS_FILTER, TEAM_PTS_REPEAT = 10, 5, 5
TEAM_MILESTONES = (10, 50, 100, 250, 500, 1000, 2500)
TEAM_PAY_FIELDS = ("position", "salary_fixed", "pct_goods", "pct_work", "plan_services", "plan_bonus")
# Условия зарплаты хранятся с месяцем «действует с» (team_terms): если владелец
# в декабре поменял фиксу или процент, октябрь и ноябрь считаются по старым
# условиям — уже выданная зарплата задним числом не «пересчитывается».
# employee_id = 0 — настройки точки (фикса по должностям, премия за 1 место).


# ---------- Журнал действий: кто удалил / исправил деньги ----------
# Удаление записи о замене, правка её суммы и удаление машины пишутся сюда
# (кем бы ни были сделаны) — владелец видит журнал в разделе «Сотрудники».
# Так удалённая «за наличные» запись не исчезает бесследно.

def _migrate_action_log(conn):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS action_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        actor TEXT,
        is_employee INTEGER NOT NULL DEFAULT 0,
        action TEXT NOT NULL,
        details TEXT,
        created_at TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_action_log_shop ON action_log(shop_id, id)")


@_serialized
def log_action(shop_id: int, actor: str, is_employee: bool, action: str, details: dict = None):
    with get_conn() as conn:
        conn.execute("INSERT INTO action_log (shop_id, actor, is_employee, action, details, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?)",
                     (shop_id, (actor or "")[:64], int(bool(is_employee)), action[:32],
                      json.dumps(details or {}, ensure_ascii=False)[:2000],
                      datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()


def list_action_log(shop_id: int, limit: int = 100) -> list:
    with get_conn() as conn:
        rows = conn.execute("SELECT id, actor, is_employee, action, details, created_at FROM action_log "
                            "WHERE shop_id=? ORDER BY id DESC LIMIT ?", (shop_id, limit)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["details"] = json.loads(d["details"] or "{}")
        except (TypeError, ValueError):
            d["details"] = {}
        out.append(d)
    return out


def _migrate_team(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(shop_users)").fetchall()}
    for col, ddl in (("position", "TEXT"), ("salary_fixed", "INTEGER"), ("pct_goods", "REAL"),
                     ("pct_work", "REAL"), ("plan_services", "INTEGER"), ("plan_bonus", "INTEGER")):
        if col not in cols:
            conn.execute(f"ALTER TABLE shop_users ADD COLUMN {col} {ddl}")
    oc_cols = {r[1] for r in conn.execute("PRAGMA table_info(oil_changes)").fetchall()}
    if "master_id" not in oc_cols:
        conn.execute("ALTER TABLE oil_changes ADD COLUMN master_id INTEGER")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS team_settings (
        shop_id INTEGER PRIMARY KEY,
        pos_json TEXT,
        top_bonus INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT
    )""")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS team_terms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        employee_id INTEGER NOT NULL DEFAULT 0,
        from_period TEXT NOT NULL,
        terms_json TEXT NOT NULL,
        updated_at TEXT
    )""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_team_terms_key ON team_terms(shop_id, employee_id, from_period)")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS salary_ops (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        employee_id INTEGER NOT NULL,
        employee_name TEXT,
        period TEXT NOT NULL,
        kind TEXT NOT NULL,
        amount INTEGER NOT NULL,
        note TEXT,
        expense_id INTEGER,
        status TEXT NOT NULL DEFAULT 'active',
        created_at TEXT NOT NULL,
        cancelled_at TEXT
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_salary_ops_emp ON salary_ops(shop_id, employee_id, period)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_oil_changes_master ON oil_changes(master_id)")
    conn.commit()


def team_period_bounds(period: str):
    """'2026-11' → ('2026-11-01', '2026-11-30'); неверный формат → None."""
    p = str(period or "")
    if len(p) != 7:
        return None
    try:
        d0 = datetime.strptime(p + "-01", "%Y-%m-%d")
    except ValueError:
        return None
    d1 = d0 + relativedelta(months=1) - timedelta(days=1)
    return d0.strftime("%Y-%m-%d"), d1.strftime("%Y-%m-%d")


def team_current_period() -> str:
    return datetime.now().strftime("%Y-%m")


def team_prev_period(period: str) -> str:
    d0 = datetime.strptime(period + "-01", "%Y-%m-%d")
    return (d0 - relativedelta(months=1)).strftime("%Y-%m")


def _terms_for(conn, shop_id: int, employee_id: int, period: str):
    """Условия, действующие в этом месяце: последние «с месяца ≤ period».
    До первой настройки условий нет — за прошлые месяцы, когда зарплату
    платили вне OilBook, ничего «к выдаче» не появляется."""
    row = conn.execute("""SELECT terms_json FROM team_terms WHERE shop_id=? AND employee_id=? AND from_period<=?
                          ORDER BY from_period DESC LIMIT 1""", (shop_id, employee_id, period)).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["terms_json"]) or {}
    except (ValueError, TypeError):
        return None


def _put_terms(conn, shop_id: int, employee_id: int, period: str, terms: dict):
    conn.execute("""INSERT INTO team_terms (shop_id, employee_id, from_period, terms_json, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(shop_id, employee_id, from_period) DO UPDATE SET
                    terms_json=excluded.terms_json, updated_at=excluded.updated_at""",
                 (shop_id, employee_id, period, json.dumps(terms, ensure_ascii=False), _now_str()))


def _shop_terms(conn, shop_id: int, period: str) -> dict:
    pos = dict(TEAM_POS_DEFAULT)
    top = 0
    t = _terms_for(conn, shop_id, 0, period)
    if t:
        for k, v in (t.get("positions") or {}).items():
            if k in pos:
                try:
                    pos[k] = max(0, int(v or 0))
                except (TypeError, ValueError):
                    pass
        try:
            top = max(0, int(t.get("top_bonus") or 0))
        except (TypeError, ValueError):
            top = 0
    return {"positions": pos, "top_bonus": top}


def get_team_settings(shop_id: int, period: str = None) -> dict:
    with get_conn() as conn:
        return _shop_terms(conn, shop_id, period or team_current_period())


@_serialized
def save_team_settings(shop_id: int, positions: dict, top_bonus: int, period: str = None) -> dict:
    period = period if team_period_bounds(period) else team_current_period()
    pos = dict(TEAM_POS_DEFAULT)
    for k in TEAM_POSITIONS:
        pos[k] = max(0, min(int((positions or {}).get(k) or 0), 10 ** 10))
    top_bonus = max(0, min(int(top_bonus or 0), 10 ** 10))
    with get_conn() as conn:
        _put_terms(conn, shop_id, 0, period, {"positions": pos, "top_bonus": top_bonus})
        conn.commit()
        return _shop_terms(conn, shop_id, period)


def _team_emp_rows(conn, shop_ids) -> list:
    q = ",".join("?" * len(shop_ids))
    rows = conn.execute(f"""SELECT id, shop_id, username, full_name, is_active, created_at, position, salary_fixed,
                                   pct_goods, pct_work, plan_services, plan_bonus
                            FROM shop_users WHERE shop_id IN ({q})
                            ORDER BY is_active DESC, COALESCE(full_name, username)""", tuple(shop_ids)).fetchall()
    return [dict(r) for r in rows]


def _emp_terms(conn, e: dict, period: str) -> dict:
    """Условия сотрудника на месяц (из истории); нет — должность «Мастер», остальное пусто."""
    t = _terms_for(conn, e["shop_id"], e["id"], period) or {}
    out = {k: t.get(k) for k in TEAM_PAY_FIELDS}
    if out["position"] not in TEAM_POSITIONS:
        out["position"] = "master"
    return out


@_serialized
def save_employee_pay(shop_id: int, employee_id: int, position, salary_fixed, pct_goods, pct_work,
                      plan_services, plan_bonus, period: str = None) -> bool:
    if position not in TEAM_POSITIONS:
        position = "master"
    period = period if team_period_bounds(period) else team_current_period()
    terms = {"position": position, "salary_fixed": salary_fixed, "pct_goods": pct_goods, "pct_work": pct_work,
             "plan_services": plan_services, "plan_bonus": plan_bonus}
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM shop_users WHERE id=? AND shop_id=?", (employee_id, shop_id)).fetchone():
            return False
        _put_terms(conn, shop_id, employee_id, period, terms)
        # в карточке — самые свежие условия (для списков и подсказок)
        latest = conn.execute("""SELECT terms_json FROM team_terms WHERE shop_id=? AND employee_id=?
                                 ORDER BY from_period DESC LIMIT 1""", (shop_id, employee_id)).fetchone()
        lt = json.loads(latest["terms_json"])
        conn.execute("""UPDATE shop_users SET position=?, salary_fixed=?, pct_goods=?, pct_work=?,
                        plan_services=?, plan_bonus=? WHERE id=? AND shop_id=?""",
                     (lt.get("position"), lt.get("salary_fixed"), lt.get("pct_goods"), lt.get("pct_work"),
                      lt.get("plan_services"), lt.get("plan_bonus"), employee_id, shop_id))
        conn.commit()
        return True


def _items_goods_share(items_json) -> float:
    """Какая доля суммы чека — товары (масло, фильтры, со склада), остальное — работа."""
    if not items_json:
        return 1.0  # старые записи без разбивки считаем продажей товара
    try:
        items = json.loads(items_json) or []
    except (ValueError, TypeError):
        return 1.0
    goods = total = 0
    for it in items:
        t = it.get("total") or 0
        total += t
        if (it.get("product_id") or it.get("cost_price") is not None
                or str(it.get("key") or "").startswith(("fluid_", "filter_"))):
            goods += t
    return (goods / total) if total else 1.0


def _team_month_data(conn, shop_ids, date_from: str, date_to: str) -> dict:
    """employee_id → показатели за период: замены, очки, деньги для %.
    Кому засчитывается: master_id (кто делал), иначе employee_id (кто внёс);
    master_id = 0 — «делал владелец», никому."""
    q = ",".join("?" * len(shop_ids))
    out = {}

    def slot(eid):
        return out.setdefault(eid, {"services": 0, "points": 0, "filters": 0, "repeat": 0, "revenue": 0,
                                    "paid_count": 0, "goods_money": 0.0, "work_money": 0.0})
    rows = conn.execute(f"""
        SELECT COALESCE(oc.master_id, oc.employee_id) AS eid, oc.id, oc.car_id, oc.cost,
               COALESCE(oc.cash_amount, 0) + COALESCE(oc.card_amount, 0) AS paid,
               oc.filter_changed, oc.items_json, oc.service_type,
               c.plate_number = '{WALKIN_PLATE}' AS walkin,
               EXISTS(SELECT 1 FROM oil_changes p WHERE p.car_id = oc.car_id AND p.id < oc.id) AS rep
        FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
        WHERE c.shop_id IN ({q}) AND COALESCE(oc.master_id, oc.employee_id, 0) > 0
          AND oc.change_date >= ? AND oc.change_date <= ?
    """, (*shop_ids, date_from, date_to)).fetchall()
    for r in rows:
        if r["walkin"]:
            # продажа без машины и «мелкие услуги за день» — не замена: ни замен,
            # ни очков, ни «постоянного клиента»; деньги — в % от продаж/работы.
            # Отработку сливают из машин клиентов — это доход точки, не мастера
            if r["service_type"] == USED_OIL_KEY:
                continue
            s = slot(r["eid"])
            s["revenue"] += r["cost"] or 0
            share = _items_goods_share(r["items_json"])
            paid = max(0, r["paid"] or 0)
            s["goods_money"] += paid * share
            s["work_money"] += paid * (1 - share)
            continue
        s = slot(r["eid"])
        s["services"] += 1
        pts = TEAM_PTS_SERVICE
        if r["filter_changed"]:
            s["filters"] += 1
            pts += TEAM_PTS_FILTER
        if r["rep"]:
            s["repeat"] += 1
            pts += TEAM_PTS_REPEAT
        s["points"] += pts
        s["revenue"] += r["cost"] or 0
        if (r["cost"] or 0) > 0:
            s["paid_count"] += 1
        share = _items_goods_share(r["items_json"])
        paid = max(0, r["paid"] or 0)
        s["goods_money"] += paid * share
        s["work_money"] += paid * (1 - share)
    # погашения долгов в этом периоде по заменам сотрудника — в день погашения
    pays = conn.execute(f"""
        SELECT COALESCE(oc.master_id, oc.employee_id) AS eid, p.amount, oc.items_json
        FROM installment_payments p
        JOIN installment_plans ip ON ip.id = p.plan_id
        JOIN oil_changes oc ON oc.id = ip.oil_change_id
        WHERE ip.shop_id IN ({q}) AND p.status='active'
          AND COALESCE(oc.master_id, oc.employee_id, 0) > 0
          AND p.paid_date >= ? AND p.paid_date <= ?
    """, (*shop_ids, date_from, date_to)).fetchall()
    for r in pays:
        s = slot(r["eid"])
        share = _items_goods_share(r["items_json"])
        amt = max(0, r["amount"] or 0)
        s["goods_money"] += amt * share
        s["work_money"] += amt * (1 - share)
    return out


def _team_ranked(emps, data, date_to: str, include_ids=()) -> list:
    """Кто попадает в месяц: сотрудник уже был создан к концу месяца и
    (активен, или у него были замены/выплаты в этом месяце). По очкам."""
    rows = []
    for e in emps:
        if str(e.get("created_at") or "")[:10] > date_to:
            continue  # ещё не работал в этом месяце — ни фиксы, ни места
        d = data.get(e["id"])
        if not e["is_active"] and not d and e["id"] not in include_ids:
            continue
        d = d or {"services": 0, "points": 0, "filters": 0, "repeat": 0, "revenue": 0, "paid_count": 0,
                  "goods_money": 0, "work_money": 0}
        rows.append((e, d))
    rows.sort(key=lambda x: (-x[1]["points"], -x[1]["services"], (x[0]["full_name"] or x[0]["username"]).lower()))
    return rows


def _team_place_map(ranked) -> dict:
    """employee_id → место. Равные очки — одно место (1, 1, 3…);
    у кого 0 очков — без места."""
    places, prev_pts, prev_place = {}, None, 0
    n = 0
    for e, d in ranked:
        if d["points"] <= 0:
            continue
        n += 1
        if d["points"] != prev_pts:
            prev_place, prev_pts = n, d["points"]
        places[e["id"]] = prev_place
    return places


def _salary_ops_sum(conn, shop_id, employee_id, period):
    """Выплаты считаются по связанной записи в «Расходах»: если расход
    исправили — выплата тоже, если удалили — выплата не засчитывается."""
    adj = conn.execute("""SELECT COALESCE(SUM(amount), 0) FROM salary_ops
                          WHERE shop_id=? AND employee_id=? AND period=? AND status='active' AND kind='adjust'""",
                       (shop_id, employee_id, period)).fetchone()[0] or 0
    paid = conn.execute("""SELECT COALESCE(SUM(e.amount), 0) FROM salary_ops o
                           JOIN expense_entries e ON e.id = o.expense_id AND e.shop_id = o.shop_id
                           WHERE o.shop_id=? AND o.employee_id=? AND o.period=? AND o.status='active'
                             AND o.kind='payout'""", (shop_id, employee_id, period)).fetchone()[0] or 0
    return {"adjust": int(adj), "payout": int(paid)}


def _calc_salary(t, d, shop_t, place, n_first, finished, ops) -> dict:
    fixed = t["salary_fixed"] if t["salary_fixed"] is not None else shop_t["positions"].get(t["position"], 0)
    fixed = int(fixed or 0)
    pg, pw = float(t["pct_goods"] or 0), float(t["pct_work"] or 0)
    goods_money = int(round(d.get("goods_money", 0)))
    work_money = int(round(d.get("work_money", 0)))
    from_goods = int(round(goods_money * pg / 100))
    from_work = int(round(work_money * pw / 100))
    plan = int(t["plan_services"] or 0)
    plan_bonus_amt = int(t["plan_bonus"] or 0)
    plan_done = bool(plan) and d.get("services", 0) >= plan
    plan_bonus = plan_bonus_amt if plan_done else 0
    # премия за 1 место — после окончания месяца; при равенстве делится поровну
    top_full = int(shop_t["top_bonus"] or 0)
    top_share = int(round(top_full / n_first)) if (place == 1 and n_first) else 0
    top = top_share if finished else 0
    adjust = ops.get("adjust", 0)
    accrued = fixed + from_goods + from_work + plan_bonus + top + adjust
    paid = ops.get("payout", 0)
    return {"fixed": fixed, "pct_goods": pg, "pct_work": pw, "goods_money": goods_money, "work_money": work_money,
            "from_goods": from_goods, "from_work": from_work, "plan": plan, "plan_bonus_amount": plan_bonus_amt,
            "plan_done": plan_done, "plan_bonus": plan_bonus, "top_bonus": top,
            "top_bonus_possible": top_share if not finished else 0, "top_shared": n_first > 1 and place == 1,
            "adjust": adjust, "accrued": accrued, "paid": paid, "due": accrued - paid}


def _team_board(conn, shop_id: int, period: str, with_money: bool, only_employee=None, include_all=False):
    d_from, d_to = team_period_bounds(period)
    finished = d_to < datetime.now().strftime("%Y-%m-%d")
    shop_t = _shop_terms(conn, shop_id, period)
    emps = _team_emp_rows(conn, [shop_id])
    data = _team_month_data(conn, [shop_id], d_from, d_to)
    with_ops = {r[0] for r in conn.execute("""SELECT DISTINCT employee_id FROM salary_ops
                                             WHERE shop_id=? AND period=? AND status='active'""",
                                          (shop_id, period)).fetchall()}
    if include_all:
        with_ops |= {e["id"] for e in emps}
    ranked = _team_ranked(emps, data, d_to, with_ops)
    places = _team_place_map(ranked)
    n_first = sum(1 for v in places.values() if v == 1)
    pf, pt = team_period_bounds(team_prev_period(period))
    prev_places = _team_place_map(_team_ranked(emps, _team_month_data(conn, [shop_id], pf, pt), pt))
    board = []
    for e, d in ranked:
        pl = places.get(e["id"])
        prev = prev_places.get(e["id"])
        t = _emp_terms(conn, e, period)
        row = {"id": e["id"], "name": e["full_name"] or e["username"], "position": t["position"],
               "is_active": e["is_active"], "place": pl, "prev_place": prev,
               "move": (prev - pl) if (pl and prev) else None,
               "points": d["points"], "services": d["services"], "filters": d["filters"], "repeat": d["repeat"],
               "plan": int(t["plan_services"] or 0)}
        if with_money:
            row["revenue"] = int(d["revenue"])
            row["avg_check"] = int(d["revenue"] / d["paid_count"]) if d["paid_count"] else 0
        if with_money or only_employee == e["id"]:
            ops = _salary_ops_sum(conn, shop_id, e["id"], period)
            row["salary"] = _calc_salary(t, d, shop_t, pl, n_first, finished, ops)
        board.append(row)
    return board, shop_t, finished, d_from, d_to


def team_overview(shop_id: int, period: str, with_money: bool = True, only_employee: int = None,
                  include_all: bool = False) -> dict:
    """Всё для экрана «Команда» одной точки за месяц: рейтинг, зарплаты, сводка.
    with_money=False — для сотрудника: без чужих денег (только очки и замены).
    only_employee — для сотрудника: его собственная зарплата."""
    if not team_period_bounds(period):
        return {"error": "period"}
    with get_conn() as conn:
        board, shop_t, finished, d_from, d_to = _team_board(conn, shop_id, period, with_money,
                                                             only_employee, include_all)
        prev_due = 0
        if with_money and period == team_current_period():
            pboard = _team_board(conn, shop_id, team_prev_period(period), True)[0]
            prev_due = sum(max(0, r["salary"]["due"]) for r in pboard)
    res = {"period": period, "from": d_from, "to": d_to, "finished": finished,
           "settings": shop_t if with_money else {"top_bonus": shop_t["top_bonus"]},
           "points_rule": {"service": TEAM_PTS_SERVICE, "filter": TEAM_PTS_FILTER, "repeat": TEAM_PTS_REPEAT},
           "board": board}
    leaders = [r for r in board if r["place"] == 1]
    if leaders:
        second = next((r for r in board if r["place"] and r["place"] > 1), None)
        res["lead"] = {"names": [r["name"] for r in leaders],
                       "over": second["name"] if second else None,
                       "by": (leaders[0]["points"] - second["points"]) if second else None}
    if with_money:
        res["fund"] = sum(r["salary"]["accrued"] for r in board)
        res["paid"] = sum(r["salary"]["paid"] for r in board)
        res["due"] = sum(max(0, r["salary"]["due"]) for r in board)
        res["prev_due"] = prev_due
    return res


def team_network_board(parent_shop_id: int, period: str) -> dict:
    """Общий рейтинг всей сети (главная + филиалы) — только очки и замены."""
    bounds = team_period_bounds(period)
    if not bounds:
        return {"error": "period"}
    shops = {parent_shop_id: None}
    for b in get_branches(parent_shop_id):
        shops[b["id"]] = None
    with get_conn() as conn:
        for sid in shops:
            r = conn.execute("SELECT shop_name, username FROM shops WHERE id=?", (sid,)).fetchone()
            shops[sid] = (r["shop_name"] or r["username"]) if r else ""
        emps = _team_emp_rows(conn, list(shops))
        ranked = _team_ranked(emps, _team_month_data(conn, list(shops), *bounds), bounds[1])
        places = _team_place_map(ranked)
        out = []
        for e, d in ranked:
            t = _emp_terms(conn, e, period)
            out.append({"id": e["id"], "name": e["full_name"] or e["username"], "shop": shops.get(e["shop_id"], ""),
                        "place": places.get(e["id"]), "points": d["points"], "services": d["services"],
                        "position": t["position"], "is_active": e["is_active"]})
    return {"period": period, "board": out}


def team_badges(shop_id: int, employee_id: int) -> dict:
    """Значки: рубежи по числу замен и «Мастер месяца» за последние 12 месяцев."""
    with get_conn() as conn:
        total = conn.execute("""SELECT COUNT(*) FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                                WHERE c.shop_id=? AND COALESCE(oc.master_id, oc.employee_id)=?
                                  AND c.plate_number <> ?""",
                             (shop_id, employee_id, WALKIN_PLATE)).fetchone()[0] or 0
        emps = _team_emp_rows(conn, [shop_id])
        months = []
        p = team_current_period()
        for _ in range(12):
            p = team_prev_period(p)
            f, t = team_period_bounds(p)
            places = _team_place_map(_team_ranked(emps, _team_month_data(conn, [shop_id], f, t), t))
            if places.get(employee_id) == 1:
                months.append(p)
    milestones = [m for m in TEAM_MILESTONES if total >= m]
    nxt = next((m for m in TEAM_MILESTONES if total < m), None)
    return {"total_services": total, "milestones": milestones, "next_milestone": nxt,
            "master_of_month": months}


@_serialized
def add_salary_op(shop_id: int, employee_id: int, period: str, kind: str, amount: int,
                  note: str = None, expense_category: str = "Зарплата", expense_label: str = None) -> dict:
    """kind='payout' — выдали деньги (сразу пишется в «Расходы» точки);
    kind='adjust' — ручная поправка начисления (+ премия / − за пропуски),
    в расходы не идёт."""
    if kind not in ("payout", "adjust") or not team_period_bounds(period):
        return {"error": "bad"}
    if kind == "payout" and amount <= 0:
        return {"error": "amount"}
    if kind == "adjust" and amount == 0:
        return {"error": "amount"}
    with get_conn() as conn:
        emp = conn.execute("SELECT id, username, full_name FROM shop_users WHERE id=? AND shop_id=?",
                           (employee_id, shop_id)).fetchone()
        if not emp:
            return {"error": "not_found"}
        name = emp["full_name"] or emp["username"]
        note = (note or "").strip()[:200] or None
        expense_id = None
        try:
            if kind == "payout":
                cur = conn.execute("""INSERT INTO expense_entries (shop_id, category, name, amount, expense_date)
                                      VALUES (?, ?, ?, ?, ?)""",
                                   (shop_id, expense_category, (expense_label or name)[:120], amount,
                                    datetime.now().strftime("%Y-%m-%d")))
                expense_id = cur.lastrowid
            cur = conn.execute("""INSERT INTO salary_ops (shop_id, employee_id, employee_name, period, kind, amount,
                                                          note, expense_id, status, created_at)
                                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)""",
                               (shop_id, employee_id, name, period, kind, amount, note, expense_id, _now_str()))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return {"ok": True, "id": cur.lastrowid}


@_serialized
def cancel_salary_op(shop_id: int, op_id: int) -> dict:
    """Отмена ошибочной выплаты/поправки: запись остаётся как «отменено»,
    связанный расход удаляется (одной транзакцией)."""
    with get_conn() as conn:
        op = conn.execute("SELECT * FROM salary_ops WHERE id=? AND shop_id=?", (op_id, shop_id)).fetchone()
        if not op or op["status"] != "active":
            return {"error": "not_found"}
        try:
            if op["expense_id"]:
                conn.execute("DELETE FROM expense_entries WHERE id=? AND shop_id=?", (op["expense_id"], shop_id))
            conn.execute("UPDATE salary_ops SET status='cancelled', cancelled_at=? WHERE id=?", (_now_str(), op_id))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {"ok": True, "employee_id": op["employee_id"]}


def list_salary_ops(shop_id: int, employee_id: int, limit: int = 40) -> list:
    """История: сумма выплаты — как сейчас в «Расходах»; если расход удалили
    там — выплата показана отменённой."""
    with get_conn() as conn:
        rows = conn.execute("""SELECT o.id, o.period, o.kind, o.amount, o.note, o.status, o.created_at,
                                      o.expense_id, e.id AS exp_exists, e.amount AS exp_amount
                               FROM salary_ops o
                               LEFT JOIN expense_entries e ON e.id = o.expense_id AND e.shop_id = o.shop_id
                               WHERE o.shop_id=? AND o.employee_id=? ORDER BY o.id DESC LIMIT ?""",
                            (shop_id, employee_id, limit)).fetchall()
    out = []
    for r in rows:
        d = {k: r[k] for k in ("id", "period", "kind", "amount", "note", "status", "created_at")}
        if r["kind"] == "payout":
            if r["exp_exists"] is None and d["status"] == "active":
                d["status"] = "removed"
            elif r["exp_amount"] is not None:
                d["amount"] = r["exp_amount"]
        out.append(d)
    return out


def list_shop_employees_pay(shop_id: int, period: str = None) -> list:
    """Сотрудники с условиями зарплаты, действующими в этом месяце."""
    period = period if team_period_bounds(period) else team_current_period()
    with get_conn() as conn:
        out = []
        for e in _team_emp_rows(conn, [shop_id]):
            e.update(_emp_terms(conn, e, period))
            out.append(e)
        return out


def team_masters(shop_id: int) -> list:
    """Список для выбора «Мастер» в форме замены — только имена активных."""
    with get_conn() as conn:
        rows = conn.execute("""SELECT id, COALESCE(full_name, username) AS name FROM shop_users
                               WHERE shop_id=? AND is_active=1 ORDER BY name""", (shop_id,)).fetchall()
    return [dict(r) for r in rows]


def is_shop_employee(shop_id: int, employee_id) -> bool:
    try:
        employee_id = int(employee_id)
    except (TypeError, ValueError):
        return False
    with get_conn() as conn:
        return bool(conn.execute("SELECT 1 FROM shop_users WHERE id=? AND shop_id=? AND is_active=1",
                                 (employee_id, shop_id)).fetchone())


@_serialized
def set_oil_change_master(oc_id: int, shop_id: int, master_id) -> bool:
    """master_id: id сотрудника; 0 — «делал владелец» (никому не засчитывать);
    None — тому, кто внёс."""
    with get_conn() as conn:
        cur = conn.execute("""UPDATE oil_changes SET master_id=? WHERE id=?
                              AND car_id IN (SELECT id FROM cars WHERE shop_id=?)""", (master_id, oc_id, shop_id))
        conn.commit()
        return cur.rowcount > 0


# ======================================================================
# Ежедневная сводка владельцу (8:00 и 22:00) — цифры для digest.py
# ======================================================================

def _migrate_digest(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(shops)").fetchall()}
    if "digest_off" not in cols:
        conn.execute("ALTER TABLE shops ADD COLUMN digest_off INTEGER NOT NULL DEFAULT 0")
    conn.commit()


def digest_shops() -> list:
    """Кому слать сводку: активные точки и филиалы с Telegram владельца,
    которые не отключили сводки."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT * FROM shops WHERE role IN ('shop', 'branch') AND is_active=1
              AND COALESCE(notify_telegram_id, '') != '' AND COALESCE(digest_off, 0) = 0
            ORDER BY id
        """).fetchall()
    return [dict(r) for r in rows]


@_serialized
def set_digest_off(shop_id: int, off: bool) -> bool:
    with get_conn() as conn:
        cur = conn.execute("UPDATE shops SET digest_off=? WHERE id=?", (1 if off else 0, shop_id))
        conn.commit()
        return cur.rowcount > 0


def shops_by_notify_chat(chat_id) -> list:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM shops WHERE notify_telegram_id=? AND role IN ('shop', 'branch')",
                            (str(chat_id),)).fetchall()
    return [dict(r) for r in rows]


def digest_last_change(shop_id: int):
    with get_conn() as conn:
        row = conn.execute("""SELECT MAX(oc.change_date) AS d FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
                              WHERE c.shop_id=?""", (shop_id,)).fetchone()
    return row["d"] if row else None


def digest_staff_day(shop_id: int, day: str) -> list:
    """Кто сколько замен сделал за день (засчитывается как в «Команде»:
    мастер, иначе тот, кто внёс; замены владельца — отдельной строкой)."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT COALESCE(oc.master_id, oc.employee_id) AS uid,
                   SUM(CASE WHEN c.plate_number <> ? THEN 1 ELSE 0 END) AS cnt,
                   COALESCE(SUM(oc.cost), 0) AS revenue
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date=? AND COALESCE(oc.service_type, '') <> ?
            GROUP BY uid ORDER BY cnt DESC, revenue DESC
        """, (WALKIN_PLATE, shop_id, day, USED_OIL_KEY)).fetchall()
        names = {r["id"]: r["name"] for r in conn.execute(
            "SELECT id, COALESCE(full_name, username) AS name FROM shop_users WHERE shop_id=?", (shop_id,))}
    return [{"name": names.get(r["uid"]) if r["uid"] else None, "count": r["cnt"], "revenue": r["revenue"]}
            for r in rows]


def digest_due(shop_id: int, date_from: str, date_to: str, limit: int = 30) -> list:
    """Машины, которым по плану пора на замену в эти дни, — по последней
    записи каждой машины («записался», но ещё не приехал — тоже в списке)."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT c.plate_number AS plate, cl.full_name AS owner_name, oc.next_change_date AS due
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id LEFT JOIN clients cl ON cl.id = c.client_id
            WHERE c.shop_id=? AND oc.status IN ('active', 'booked')
              AND oc.next_change_date >= ? AND oc.next_change_date <= ?
              AND c.plate_number <> '#SALE'
              AND oc.id = (SELECT MAX(o2.id) FROM oil_changes o2 WHERE o2.car_id = oc.car_id)
            ORDER BY oc.next_change_date, c.plate_number LIMIT ?
        """, (shop_id, date_from, date_to, limit)).fetchall()
    return [dict(r) for r in rows]


def digest_debts(shop_id: int, today: str) -> dict:
    """Долги клиентов: всего и сколько уже просрочено (дата платежа прошла)."""
    with get_conn() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS cnt, COALESCE(SUM(total_amount - paid_amount), 0) AS remaining,
                   SUM(CASE WHEN next_due_date < ? THEN 1 ELSE 0 END) AS overdue_cnt,
                   COALESCE(SUM(CASE WHEN next_due_date < ? THEN total_amount - paid_amount ELSE 0 END), 0) AS overdue_sum
            FROM installment_plans WHERE shop_id=? AND status='active'
        """, (today, today, shop_id)).fetchone()
    return {"count": row["cnt"] or 0, "remaining": row["remaining"] or 0,
            "overdue_count": row["overdue_cnt"] or 0, "overdue_sum": row["overdue_sum"] or 0}


def digest_item_rates(shop_id: int, date_from: str, date_to: str) -> dict:
    """Как часто к замене масла берут фильтры: из визитов с моторным маслом —
    сколько с масляным / воздушным / салонным фильтром."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.change_date <= ?
        """, (shop_id, date_from, date_to)).fetchall()
    out = {"oil_visits": 0, "filter_0": 0, "filter_1": 0, "filter_2": 0}
    for r in rows:
        try:
            keys = {i.get("key") for i in json.loads(r["items_json"] or "[]") if isinstance(i, dict)}
        except (TypeError, ValueError):
            continue
        if "fluid_0" not in keys:
            continue
        out["oil_visits"] += 1
        for k in ("filter_0", "filter_1", "filter_2"):
            if k in keys:
                out[k] += 1
    return out


# ======================================================================
# «База»: кому пора на замену (сегодня / завтра / неделя / месяц /
# просрочили) и отметки обзвона
# ======================================================================

CALL_RESULTS = ("called", "booked", "no_answer", "refused", "bot")
BASE_OVERDUE_DAYS = 30   # «просрочили» — не приехали за последние 30 дней
BASE_AHEAD_DAYS = 30     # «скоро» — на месяц вперёд


def _migrate_calls(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS call_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            car_id INTEGER NOT NULL,
            oil_change_id INTEGER,
            result TEXT NOT NULL,
            actor TEXT,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_call_log_shop_car ON call_log(shop_id, car_id, id)")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(call_log)").fetchall()}
    if "booked_for" not in cols:
        # «Записался» — на какой день и время (YYYY-MM-DD HH:MM)
        conn.execute("ALTER TABLE call_log ADD COLUMN booked_for TEXT")
    conn.commit()


BASE_LOST_DAYS = 180     # «Давно не были» — последний визит раньше, чем полгода назад


def _base_entry(r: dict) -> dict:
    return {
        "car_id": r["car_id"], "oc_id": r["oc_id"], "plate": r["plate"],
        "car": " ".join(x for x in (r["car_brand"], r["car_model"]) if x),
        "owner_name": r["owner_name"], "owner_phone": r["owner_phone"],
        "telegram": bool(r["telegram_id"]), "last_date": r["change_date"],
        "last_mileage": r["mileage"], "oil_brand": r["oil_brand"],
        "booked": r["status"] == "booked", "kinds": [], "due": None,
    }


def _latest_calls(conn, shop_id: int) -> dict:
    """Последняя отметка обзвона по каждой машине (кроме «напомнили в боте» —
    она не меняет результат звонка) и время последнего напоминания в боте."""
    calls = {r["car_id"]: dict(r) for r in conn.execute("""
        SELECT car_id, result, created_at, booked_for FROM call_log
        WHERE id IN (SELECT MAX(id) FROM call_log WHERE shop_id=? AND result != 'bot' GROUP BY car_id)
    """, (shop_id,)).fetchall()}
    for r in conn.execute("""SELECT car_id, MAX(created_at) AS at FROM call_log
                             WHERE shop_id=? AND result='bot' GROUP BY car_id""", (shop_id,)).fetchall():
        calls.setdefault(r["car_id"], {"result": None, "created_at": "", "booked_for": None})["bot_at"] = r["at"]
    return calls


def base_due(shop_id: int, today=None) -> dict:
    """Машины, которым пора на замену моторного масла и/или масла АКПП, —
    по сроку следующей замены из последней записи машины. Для каждой —
    контакты, что менять, когда были и последняя отметка обзвона в этом
    цикле (после последнего визита). Группы: overdue / today / tomorrow /
    week (2–7 дней) / month (8–30 дней)."""
    today = today or datetime.now().date()
    lo = (today - timedelta(days=BASE_OVERDUE_DAYS)).strftime("%Y-%m-%d")
    hi = (today + timedelta(days=BASE_AHEAD_DAYS)).strftime("%Y-%m-%d")
    base_sql = """
        SELECT oc.id AS oc_id, oc.car_id, oc.status, oc.change_date, oc.mileage, oc.oil_brand,
               oc.next_change_date, oc.next_mileage, oc.atf_next_date, oc.atf_next_mileage,
               c.plate_number AS plate, c.car_brand, c.car_model,
               cl.full_name AS owner_name, cl.phone AS owner_phone, cl.telegram_id
        FROM oil_changes oc JOIN cars c ON c.id = oc.car_id LEFT JOIN clients cl ON cl.id = c.client_id
        WHERE c.shop_id=? AND c.plate_number <> '#SALE'
    """
    with get_conn() as conn:
        last_only = " AND oc.id = (SELECT MAX(o2.id) FROM oil_changes o2 WHERE o2.car_id = oc.car_id) "
        oil = conn.execute(base_sql + last_only + "AND oc.status IN ('active', 'booked') "
                           "AND oc.next_change_date >= ? AND oc.next_change_date <= ?", (shop_id, lo, hi)).fetchall()
        atf = conn.execute(base_sql + " AND oc.atf_next_date >= ? AND oc.atf_next_date <= ? "
                           "AND COALESCE(oc.atf_reminder_count, 0) < ?" + last_only,
                           (shop_id, lo, hi, MAX_FOLLOWUP_REMINDERS)).fetchall()
        calls = _latest_calls(conn, shop_id)
        totals = conn.execute("""SELECT COUNT(*) AS cars, COUNT(DISTINCT client_id) AS clients
                                 FROM cars WHERE shop_id=? AND plate_number <> '#SALE'""", (shop_id,)).fetchone()
        # давно не были: последний визит старше полугода ИЛИ срок замены прошёл
        # больше BASE_OVERDUE_DAYS назад (раньше такие машины — срок 3 месяца,
        # опоздали на 2 — не попадали ни в «просрочили», ни сюда)
        lost = conn.execute(base_sql + last_only +
                            "AND (oc.change_date <= ? OR (oc.status IN ('active', 'booked') AND oc.next_change_date < ?)) "
                            "ORDER BY oc.change_date DESC LIMIT 200",
                            (shop_id, (today - timedelta(days=BASE_LOST_DAYS)).strftime("%Y-%m-%d"), lo)).fetchall()
    cars = {}
    for kind, rows in (("oil", oil), ("atf", atf)):
        for r in rows:
            r = dict(r)
            due = r["next_change_date"] if kind == "oil" else r["atf_next_date"]
            km = r["next_mileage"] if kind == "oil" else r["atf_next_mileage"]
            e = cars.setdefault(r["car_id"], _base_entry(r))
            e["kinds"].append({"kind": kind, "due": due, "km": km})
            e["due"] = min(e["due"] or due, due)

    def with_call(e):
        call = calls.get(e["car_id"])
        # отметка звонка — только из этого цикла (после последнего визита)
        e["call"] = call if call and call.get("result") and call["created_at"][:10] >= (e["last_date"] or "") else None
        e["bot_at"] = call.get("bot_at") if call and (call.get("bot_at") or "")[:10] >= (e["last_date"] or "") else None
        return e

    tstr = today.strftime("%Y-%m-%d")
    groups = {"recall": [], "booked": [], "overdue": [], "today": [], "tomorrow": [], "week": [], "month": [], "lost": []}
    for e in sorted(cars.values(), key=lambda x: (x["due"], x["plate"])):
        with_call(e)
        days = (datetime.strptime(e["due"], "%Y-%m-%d").date() - today).days
        e["days"] = days
        key = "overdue" if days < 0 else "today" if days == 0 else "tomorrow" if days == 1 \
            else "week" if days <= 7 else "month"
        groups[key].append(e)
    for r in lost:
        if r["car_id"] in cars:
            continue
        e = with_call(_base_entry(dict(r)))
        e["days_since"] = (today - datetime.strptime(e["last_date"], "%Y-%m-%d").date()).days
        groups["lost"].append(e)
    everyone = [e for k in ("overdue", "today", "tomorrow", "week", "month", "lost") for e in groups[k]]
    # «Не берёт» с прошлых дней — перезвонить; «Записался» на сегодня и позже
    groups["recall"] = [e for e in everyone if e["call"] and e["call"]["result"] == "no_answer"
                        and e["call"]["created_at"][:10] < tstr]
    groups["booked"] = sorted([e for e in everyone if e["call"] and e["call"]["result"] == "booked"
                               and (e["call"].get("booked_for") or tstr)[:10] >= tstr],
                              key=lambda e: e["call"].get("booked_for") or "9999")
    return {"groups": groups, "counts": {k: len(v) for k, v in groups.items()},
            "cars": totals["cars"] or 0, "clients": totals["clients"] or 0}


def bookings_on(shop_id: int, day: str) -> list:
    """Кто записан на этот день (по отметке «Записался» с датой) и ещё не
    приезжал после записи — для утренней сводки."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT cl2.car_id, cl2.booked_for, c.plate_number AS plate, k.full_name AS owner_name
            FROM call_log cl2 JOIN cars c ON c.id = cl2.car_id LEFT JOIN clients k ON k.id = c.client_id
            WHERE cl2.shop_id=? AND cl2.result='booked' AND substr(cl2.booked_for, 1, 10)=?
              AND cl2.id = (SELECT MAX(x.id) FROM call_log x WHERE x.car_id = cl2.car_id AND x.result != 'bot')
              AND NOT EXISTS (SELECT 1 FROM oil_changes oc WHERE oc.car_id = cl2.car_id
                              AND oc.change_date >= substr(cl2.created_at, 1, 10)
                              AND oc.id > COALESCE(cl2.oil_change_id, 0))
            ORDER BY cl2.booked_for
        """, (shop_id, day)).fetchall()
    return [dict(r) for r in rows]


def calls_summary(shop_id: int, day: str) -> dict:
    """Обзвон за день: сколько звонков и с каким результатом (для вечерней сводки)."""
    with get_conn() as conn:
        rows = conn.execute("""SELECT result, COUNT(*) AS n FROM call_log
                               WHERE shop_id=? AND substr(created_at, 1, 10)=? GROUP BY result""",
                            (shop_id, day)).fetchall()
    out = {r: 0 for r in CALL_RESULTS}
    for r in rows:
        out[r["result"]] = r["n"]
    out["calls"] = sum(out[r] for r in ("called", "booked", "no_answer", "refused"))
    return out


def car_of_shop(shop_id: int, car_id: int):
    with get_conn() as conn:
        row = conn.execute("""SELECT c.*, cl.full_name AS owner_name, cl.phone AS owner_phone,
                                     cl.telegram_id AS client_telegram_id
                              FROM cars c LEFT JOIN clients cl ON cl.id = c.client_id
                              WHERE c.id=? AND c.shop_id=?""", (car_id, shop_id)).fetchone()
    return dict(row) if row else None


@_serialized
def log_call(shop_id: int, car_id: int, result: str, actor: str = None, oil_change_id: int = None,
             booked_for: str = None) -> bool:
    if result not in CALL_RESULTS or not car_of_shop(shop_id, car_id):
        return False
    if booked_for:
        try:
            fmt = "%Y-%m-%d %H:%M" if len(booked_for) > 10 else "%Y-%m-%d"
            booked_for = datetime.strptime(booked_for[:16], fmt).strftime(fmt)
        except ValueError:
            return False
    if not oil_change_id:
        # к какому визиту относится отметка — чтобы потом понять, приехал ли клиент
        last = get_last_service(car_id)
        oil_change_id = last["id"] if last else None
    with get_conn() as conn:
        conn.execute("INSERT INTO call_log (shop_id, car_id, oil_change_id, result, actor, created_at, booked_for) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (shop_id, car_id, oil_change_id, result, actor, _now_str(), booked_for if result == "booked" else None))
        conn.commit()
    return True


def bot_reminded_today(shop_id: int, car_id: int) -> bool:
    today = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM call_log WHERE shop_id=? AND car_id=? AND result='bot' "
                            "AND created_at >= ?", (shop_id, car_id, today)).fetchone() is not None



# ---------- Закрытие дня: сверка денег в кассе с программой ----------
# «Должно быть в кассе» всегда считается заново из записей дня (как и касса
# сотрудника): размен утром + наличные из замен + погашения долгов
# − расходы и оплаты поставщикам, если их брали из кассы. В таблице хранится
# только то, что ввели при закрытии (сколько насчитали, размен, галочки) и
# снимок цифр на тот момент — для истории и честного чека в Telegram.
# Один день — одна запись: повторное закрытие обновляет её (times_closed + 1).

DAY_CLOSE_BACK_DAYS = 7   # закрыть можно сегодня и до недели назад (забыли вечером)


def _migrate_day_close(conn):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS day_closings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        day TEXT NOT NULL,
        float_start INTEGER NOT NULL DEFAULT 0,
        cash INTEGER NOT NULL DEFAULT 0,
        card INTEGER NOT NULL DEFAULT 0,
        repaid INTEGER NOT NULL DEFAULT 0,
        expenses INTEGER NOT NULL DEFAULT 0,
        expenses_from_cash INTEGER NOT NULL DEFAULT 1,
        suppliers INTEGER NOT NULL DEFAULT 0,
        suppliers_from_cash INTEGER NOT NULL DEFAULT 0,
        expected INTEGER NOT NULL DEFAULT 0,
        counted INTEGER NOT NULL DEFAULT 0,
        diff INTEGER NOT NULL DEFAULT 0,
        revenue INTEGER NOT NULL DEFAULT 0,
        services INTEGER NOT NULL DEFAULT 0,
        debt_out INTEGER NOT NULL DEFAULT 0,
        note TEXT,
        closed_by TEXT,
        by_employee INTEGER NOT NULL DEFAULT 0,
        times_closed INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(shop_id, day)
    )
    """)
    if "repaid_card" not in {r[1] for r in conn.execute("PRAGMA table_info(day_closings)").fetchall()}:
        conn.execute("ALTER TABLE day_closings ADD COLUMN repaid_card INTEGER NOT NULL DEFAULT 0")
    if "sales" not in {r[1] for r in conn.execute("PRAGMA table_info(day_closings)").fetchall()}:
        # продажи без машины — отдельно от машин (services)
        conn.execute("ALTER TABLE day_closings ADD COLUMN sales INTEGER NOT NULL DEFAULT 0")
    conn.commit()


def _day_close_ok(day: str) -> bool:
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return False
    today = _today()
    return today - timedelta(days=DAY_CLOSE_BACK_DAYS) <= d <= today


def day_close_expected(t: dict, float_start: int, exp_from_cash: bool, sup_from_cash: bool) -> int:
    """Сколько наличных должно лежать в кассе в конце дня. Долги, которые
    погасили переводом на карту, в кассу не попадают."""
    return int(float_start + t["cash"] + t["repaid"] - t.get("repaid_card", 0)
               - (t["expenses"] if exp_from_cash else 0)
               - (t["suppliers"] if sup_from_cash else 0))


def get_day_closing(shop_id: int, day: str):
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM day_closings WHERE shop_id=? AND day=?", (shop_id, day)).fetchone()
    return dict(r) if r else None


def day_close_summary(shop_id: int, day: str) -> dict:
    """Всё для экрана «Закрытие дня»: цифры дня, настройки прошлого закрытия
    (размен и галочки запоминаются) и уже сделанное закрытие, если есть."""
    t = get_day_details(shop_id, day)["totals"]
    done = get_day_closing(shop_id, day)
    with get_conn() as conn:
        prev = conn.execute("SELECT float_start, expenses_from_cash, suppliers_from_cash FROM day_closings "
                            "WHERE shop_id=? AND day<? ORDER BY day DESC LIMIT 1", (shop_id, day)).fetchone()
        staff_cash = conn.execute("""
            SELECT COALESCE(SUM(oc.cash_amount), 0) FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date=? AND oc.employee_id IS NOT NULL
        """, (shop_id, day)).fetchone()[0] or 0
        staff_cash += conn.execute("""
            SELECT COALESCE(SUM(p.amount), 0) FROM installment_payments p
            JOIN installment_plans ip ON ip.id = p.plan_id
            WHERE ip.shop_id=? AND p.paid_date=? AND p.status='active' AND p.employee_id IS NOT NULL
              AND p.method <> 'card'
        """, (shop_id, day)).fetchone()[0] or 0
    src = done or (dict(prev) if prev else None)
    settings = {
        "float_start": int(src["float_start"]) if src else 0,
        "expenses_from_cash": bool(src["expenses_from_cash"]) if src else True,
        "suppliers_from_cash": bool(src["suppliers_from_cash"]) if src else False,
    }
    return {"day": day, "totals": t, "settings": settings, "staff_cash": int(staff_cash),
            "expected": day_close_expected(t, settings["float_start"], settings["expenses_from_cash"],
                                           settings["suppliers_from_cash"]),
            "closing": done}


@_serialized
def close_day(shop_id: int, day: str, counted: int, float_start: int = 0, exp_from_cash: bool = True,
              sup_from_cash: bool = False, note: str = None, closed_by: str = None,
              by_employee: bool = False, expected_seen: int = None) -> dict:
    """Закрывает (или закрывает заново) день. expected_seen — сумма «должно
    быть», которую человек видел на экране: если за это время внесли ещё
    замену или расход, ничего не сохраняем и просим обновить (как в кассе
    сотрудника). Сотрудник закрывает «вслепую» и цифр не видит — для него
    проверки нет."""
    if not _day_close_ok(day):
        return {"error": "day"}
    if counted < 0 or counted > 10_000_000_000 or float_start < 0 or float_start > 10_000_000_000:
        return {"error": "amount"}
    t = get_day_details(shop_id, day)["totals"]
    expected = day_close_expected(t, float_start, exp_from_cash, sup_from_cash)
    if expected_seen is not None and int(expected_seen) != expected:
        return {"error": "changed", "expected": expected}
    now = _now_str()
    note = (note or "").strip()[:300] or None
    vals = (float_start, t["cash"], t["card"], t["repaid"], t["repaid_card"], t["expenses"],
            1 if exp_from_cash else 0,
            t["suppliers"], 1 if sup_from_cash else 0, expected, counted, counted - expected,
            t["revenue"], t["cars"], t["debt_out"], note, (closed_by or "")[:80] or None,
            1 if by_employee else 0)
    with get_conn() as conn:
        old = conn.execute("SELECT id FROM day_closings WHERE shop_id=? AND day=?", (shop_id, day)).fetchone()
        if old:
            conn.execute("""UPDATE day_closings SET float_start=?, cash=?, card=?, repaid=?, repaid_card=?, expenses=?,
                expenses_from_cash=?, suppliers=?, suppliers_from_cash=?, expected=?, counted=?, diff=?,
                revenue=?, services=?, debt_out=?, note=?, closed_by=?, by_employee=?,
                times_closed=times_closed+1, updated_at=? WHERE id=?""", vals + (now, old["id"]))
        else:
            conn.execute("""INSERT INTO day_closings (float_start, cash, card, repaid, repaid_card, expenses,
                expenses_from_cash, suppliers, suppliers_from_cash, expected, counted, diff,
                revenue, services, debt_out, note, closed_by, by_employee, shop_id, day, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", vals + (shop_id, day, now, now))
        conn.execute("UPDATE day_closings SET sales=? WHERE shop_id=? AND day=?", (t["sales"], shop_id, day))
        conn.commit()
    return {"ok": True, "closing": get_day_closing(shop_id, day), "reclosed": bool(old)}


def list_day_closings(shop_id: int, limit: int = 14) -> list:
    with get_conn() as conn:
        rows = conn.execute("SELECT day, expected, counted, diff, closed_by, by_employee, times_closed, updated_at "
                            "FROM day_closings WHERE shop_id=? ORDER BY day DESC LIMIT ?", (shop_id, limit)).fetchall()
    return [dict(r) for r in rows]


# ---------- «Машина готова» и живая очередь ----------
# Машина ставится в очередь: ждёт → в работе → готово → забрали (gone).
# У каждой — свой токен: клиент по ссылке /q/<токен> видит своё место и
# примерное время; на табло в зале — вся очередь (только номера).
QUEUE_STATUSES = ("wait", "work", "done", "gone")
QUEUE_DEFAULT_MIN = 20     # сколько минут на машину, пока нет своей истории
QUEUE_KEEP_DONE_H = 3      # «Готово» висит на доске и табло 3 часа


def _migrate_car_queue(conn):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS car_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        plate TEXT NOT NULL,
        what TEXT,
        car_label TEXT,
        owner_name TEXT,
        owner_phone TEXT,
        telegram_id INTEGER,
        status TEXT NOT NULL DEFAULT 'wait',
        token TEXT UNIQUE NOT NULL,
        employee_id INTEGER,
        created_at TEXT NOT NULL,
        started_at TEXT,
        done_at TEXT,
        gone_at TEXT
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_car_queue_shop ON car_queue(shop_id, status)")


def _now_s():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _queue_live_sql():
    # активные + «готово» за последние часы; вчерашние «ждут/в работе» тоже
    # остаются, пока их не уберут (вдруг машина ночует на точке)
    since = (datetime.now() - timedelta(hours=QUEUE_KEEP_DONE_H)).strftime("%Y-%m-%d %H:%M:%S")
    return "(status IN ('wait', 'work') OR (status='done' AND done_at >= ?))", since


@_serialized
def queue_add(shop_id: int, plate: str, what: str = "", employee_id=None) -> dict:
    plate = normalize_plate(plate or "")[:20]
    if not plate or plate == WALKIN_PLATE:
        raise ValueError("plate")
    what = " ".join(str(what or "").split())[:80]
    with get_conn() as conn:
        ex = conn.execute("SELECT id FROM car_queue WHERE shop_id=? AND plate=? AND status IN ('wait', 'work')",
                          (shop_id, plate)).fetchone()
        if ex:
            return {"duplicate": True, **queue_get(shop_id, ex["id"])}
        car = conn.execute("""
            SELECT c.car_brand, c.car_model, cl.full_name, cl.phone, cl.telegram_id
            FROM cars c JOIN clients cl ON cl.id = c.client_id WHERE c.shop_id=? AND c.plate_number=?
        """, (shop_id, _stored_plate(conn, shop_id, plate))).fetchone()
        car = dict(car) if car else {}
        label = " ".join(x for x in (car.get("car_brand"), car.get("car_model")) if x) or None
        cur = conn.execute("""
            INSERT INTO car_queue (shop_id, plate, what, car_label, owner_name, owner_phone, telegram_id,
                                   status, token, employee_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'wait', ?, ?, ?)
        """, (shop_id, plate, what or None, label, car.get("full_name"), car.get("phone"),
              car.get("telegram_id"), secrets.token_urlsafe(9), employee_id, _now_s()))
        conn.commit()
        return queue_get(shop_id, cur.lastrowid)


def queue_get(shop_id: int, qid: int):
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM car_queue WHERE id=? AND shop_id=?", (qid, shop_id)).fetchone()
    return dict(r) if r else None


@_serialized
def queue_set_status(shop_id: int, qid: int, status: str):
    """Возвращает запись после изменения или None. Повторно «готово» не
    перезаписывает время (сообщение клиенту уходит только один раз)."""
    if status not in QUEUE_STATUSES:
        raise ValueError("status")
    row = queue_get(shop_id, qid)
    if not row:
        return None
    now = _now_s()
    sets = {"status": status}
    if status == "work" and not row.get("started_at"):
        sets["started_at"] = now
    if status == "done" and row["status"] != "done":
        # «В работу» не нажимали — начало работы неизвестно. Раньше сюда писали
        # время приезда, и ожидание в очереди завышало среднее время замены
        sets["done_at"] = now
    if status == "gone":
        sets["gone_at"] = now
    if status in ("wait", "work"):
        sets["done_at"] = None
    with get_conn() as conn:
        conn.execute(f"UPDATE car_queue SET {', '.join(k + '=?' for k in sets)} WHERE id=? AND shop_id=?",
                     (*sets.values(), qid, shop_id))
        conn.commit()
    out = queue_get(shop_id, qid)
    out["just_done"] = status == "done" and row["status"] != "done"
    return out


@_serialized
def queue_delete(shop_id: int, qid: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM car_queue WHERE id=? AND shop_id=?", (qid, shop_id))
        conn.commit()
        return cur.rowcount > 0


def queue_avg_minutes(shop_id: int) -> int:
    """Сколько в среднем минут машина в работе у этой точки (за 30 дней).
    Слишком короткие/долгие (забыли нажать) не считаем."""
    since = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        rows = conn.execute("""SELECT started_at, done_at FROM car_queue WHERE shop_id=? AND done_at >= ?
                               AND started_at IS NOT NULL""", (shop_id, since)).fetchall()
    mins = []
    for r in rows:
        try:
            m = (datetime.strptime(r["done_at"], "%Y-%m-%d %H:%M:%S")
                 - datetime.strptime(r["started_at"], "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
        except (TypeError, ValueError):
            continue
        if 5 <= m <= 180:
            mins.append(m)
    if len(mins) < 3:
        return QUEUE_DEFAULT_MIN
    mins.sort()
    return int(round(mins[len(mins) // 2]))


def queue_list(shop_id: int) -> list:
    live, since = _queue_live_sql()
    with get_conn() as conn:
        rows = conn.execute(f"SELECT * FROM car_queue WHERE shop_id=? AND {live} ORDER BY created_at, id",
                            (shop_id, since)).fetchall()
    rows = [dict(r) for r in rows]
    avg = queue_avg_minutes(shop_id)
    _queue_positions(rows, avg)
    return rows


def _queue_positions(rows: list, avg: int):
    """Место и примерное ожидание у «ждут»: впереди все «в работе» и «ждут»
    раньше. Сколько мастеров работает одновременно — по числу машин «в работе»
    (минимум 1). Машина «в работе» — осталось avg минус уже прошедшее."""
    now = datetime.now()
    work = [r for r in rows if r["status"] == "work"]
    lanes = max(1, len(work))
    left = []
    for r in work:
        try:
            spent = (now - datetime.strptime(r["started_at"], "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
        except (TypeError, ValueError):
            spent = 0
        r["eta_min"] = max(5, int(round(avg - spent)))
        left.append(r["eta_min"])
    # простая модель: у каждого «места» своё время освобождения; следующая
    # ждущая машина встаёт на место, которое освободится раньше всех
    free = sorted(left) if left else [0] * lanes
    pos = 0
    for r in rows:
        if r["status"] != "wait":
            continue
        pos += 1
        r["position"] = pos
        t = free.pop(0)
        r["eta_min"] = int(round(t + avg))
        free.append(t + avg)
        free.sort()


def queue_by_token(token: str):
    """Для страницы клиента: его машина, место, время, точка. Без имён и
    номеров других машин."""
    if not token or len(token) > 40:
        return None
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM car_queue WHERE token=?", (token,)).fetchone()
    if not r:
        return None
    r = dict(r)
    rows = queue_list(r["shop_id"])
    me = next((x for x in rows if x["id"] == r["id"]), r)
    return {"shop_id": r["shop_id"], "plate": r["plate"], "status": me["status"],
            "position": me.get("position"), "eta_min": me.get("eta_min"), "what": r.get("what"),
            "done_at": r.get("done_at")}


# ---------- Статистика: новый уровень (аналитика для масла) ----------
VISC_RE = re.compile(r"(\d{1,2})\s*W\s*-?\s*(\d{2})", re.I)


def _migrate_stats_next(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(oil_changes)").fetchall()}
    if "created_at" not in cols:
        conn.execute("ALTER TABLE oil_changes ADD COLUMN created_at TEXT")
    scols = {r[1] for r in conn.execute("PRAGMA table_info(shops)").fetchall()}
    if "month_plan" not in scols:
        conn.execute("ALTER TABLE shops ADD COLUMN month_plan INTEGER")


@_serialized
def set_month_plan(shop_id: int, amount) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE shops SET month_plan=? WHERE id=?", (int(amount) if amount else None, shop_id))
        conn.commit()


def stats_analytics(shop_id: int, today=None) -> dict:
    """Аналитика для «Статистики»: план месяца и прогноз, выручка 30 дней
    против прошлых 30, вязкости масла, клиенты (повторные / пора / пропали),
    загрузка по дням недели и часам, фильтр к маслу. Только суммы продаж,
    без закупки — можно и филиалу. Служебные записи (#SALE) не считаются
    визитами машин, но их деньги входят в выручку."""
    now = datetime.now()
    today = today or now.date()
    d = lambda x: x.strftime("%Y-%m-%d")
    t30, t60 = today - timedelta(days=29), today - timedelta(days=59)
    mstart = today.replace(day=1)
    import calendar
    dim = calendar.monthrange(today.year, today.month)[1]
    pm_end = mstart - timedelta(days=1)
    pm_same = pm_end.replace(day=min(today.day, pm_end.day))
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.change_date, oc.cost, oc.items_json, oc.created_at, c.plate_number, c.client_id
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.cost IS NOT NULL
        """, (shop_id, d(min(t60, pm_end.replace(day=1)) - timedelta(days=90)))).fetchall()
        first_visit = {r["client_id"]: r["f"] for r in conn.execute("""
            SELECT c.client_id, MIN(oc.change_date) AS f FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND c.plate_number <> '#SALE' GROUP BY c.client_id""", (shop_id,)).fetchall()}
        plan = (conn.execute("SELECT month_plan FROM shops WHERE id=?", (shop_id,)).fetchone() or {"month_plan": None})["month_plan"]
    cur = {}
    prev = {}
    month = pmonth = 0
    visc = {}
    liters = 0.0
    oil_visits = no_filter = 0
    filter_prices = []
    week = [0] * 7
    hours = {}
    visits30 = 0
    clients30 = set()
    for r in rows:
        day = r["change_date"]
        cost = r["cost"] or 0
        walkin = r["plate_number"] == WALKIN_PLATE
        if day >= d(t30):
            cur[day] = cur.get(day, 0) + cost
        elif day >= d(t60):
            prev[day] = prev.get(day, 0) + cost
        if day >= d(mstart):
            month += cost
        if d(pm_end.replace(day=1)) <= day <= d(pm_same):
            pmonth += cost
        if walkin:
            continue
        try:
            dt = datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            continue
        if day >= d(today - timedelta(days=89)):
            week[dt.weekday()] += 1
            hh = str(r["created_at"] or "")[11:13]
            if hh.isdigit():
                key = f"{dt.weekday()}-{int(hh)}"
                hours[key] = hours.get(key, 0) + 1
        if day < d(t30):
            continue
        visits30 += 1
        clients30.add(r["client_id"])
        try:
            items = [i for i in (json.loads(r["items_json"] or "[]") or []) if isinstance(i, dict)]
        except (TypeError, ValueError):
            items = []
        keys = {i.get("key") for i in items}
        if "fluid_0" in keys:
            oil_visits += 1
            if "filter_0" not in keys:
                no_filter += 1
        for i in items:
            if i.get("key") == "filter_0" and i.get("unit_price"):
                filter_prices.append(i["unit_price"])
            if i.get("key") != "fluid_0":
                continue
            q = float(i.get("qty") or 0)
            liters += q
            m = VISC_RE.search(f"{i.get('brand') or ''} {i.get('name') or ''}")
            v = f"{int(m.group(1))}W-{m.group(2)}" if m else "—"
            visc[v] = visc.get(v, 0) + q
    returning = sum(1 for c in clients30 if (first_visit.get(c) or "9999") < d(t30))
    due = base_due(shop_id, today=today)
    # Темп — по ПОЛНЫМ дням месяца: сегодняшний ещё не кончился, и утром он
    # занижал бы прогноз (2-го числа — почти вдвое). 1-го числа темп берём
    # по предыдущим 29 дням.
    today_rev = cur.get(d(today), 0)
    full_days = today.day - 1
    per_day = (month - today_rev) / full_days if full_days else (sum(cur.values()) - today_rev) / 29
    left_days = dim - full_days                       # сколько дней осталось, считая сегодня
    forecast = int(round(month - today_rev + max(today_rev, per_day) + per_day * (left_days - 1)))
    need = max(0, (plan or 0) - (month - today_rev)) / left_days
    return {
        "daily": [{"date": d(t30 + timedelta(days=i)), "total": cur.get(d(t30 + timedelta(days=i)), 0),
                   "prev": prev.get(d(t60 + timedelta(days=i)), 0)} for i in range(30)],
        "sum30": sum(cur.values()), "sum_prev30": sum(prev.values()),
        "month": month, "prev_month_same": pmonth,
        "plan": {"amount": plan, "days_in_month": dim, "days_passed": today.day,
                 "per_day": int(round(per_day)), "forecast": forecast,
                 "need_per_day": int(round(need)) if plan else None},
        "viscosity": sorted(({"name": k, "liters": round(v, 1)} for k, v in visc.items()), key=lambda x: -x["liters"])[:6],
        "liters": round(liters, 1),
        "clients": {"visits": visits30, "unique": len(clients30), "returning": returning,
                    "new": len(clients30) - returning,
                    "due": sum((due.get("counts") or {}).get(k, 0) for k in ("overdue", "today", "tomorrow", "week")),
                    "lost": (due.get("counts") or {}).get("lost", 0)},
        "filter": {"oil_visits": oil_visits, "no_filter": no_filter,
                   "avg_price": int(sorted(filter_prices)[len(filter_prices) // 2]) if filter_prices else 0},
        "week": week,
        "hours": hours,
    }



# ---------- Статистика: блок «Сегодня» (пульс дня) и график периода ----------
PULSE_MIX_KEYS = ("oil", "fluids", "filters", "work", "goods", "tire", "part", "used")


def _pulse_mix_key(item: dict) -> str:
    """К какой части «из чего выручка» относится позиция чека."""
    d = item_dir(item)
    if d in ("tire", "part", "used"):
        return d
    key = str(item.get("key") or "")
    if key == "fluid_0":
        return "oil"
    if key.startswith("fluid_"):
        return "fluids"
    if key.startswith("filter_"):
        return "filters"
    if item.get("product_id") or item.get("cost_price") is not None or key == "other_stock":
        return "goods"
    return "work"


def stats_pulse(shop_id: int, now=None) -> dict:
    """Блок «Сегодня» в «Статистике»: выручка по часам нарастающим итогом
    сегодня и вчера (вчера — до этого же часа для честного сравнения), из чего
    сложилась выручка дня, мастера дня; плюс столбики для карточки
    «Неделя / Месяц / Год». Только суммы продаж — без закупки и прибыли,
    поэтому можно и филиалу. Час берётся из времени внесения записи
    (created_at); у старых записей без времени — в первый час графика."""
    import calendar
    now = now or datetime.now()
    today = now.date()
    d = lambda x: x.strftime("%Y-%m-%d")
    yday = today - timedelta(days=1)
    week_start = today - timedelta(days=today.weekday())
    ystart = today.replace(month=1, day=1)
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.change_date, oc.cost, oc.items_json, oc.created_at, oc.service_type,
                   COALESCE(oc.master_id, oc.employee_id, 0) AS eid, c.plate_number = ? AS walkin
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.cost IS NOT NULL AND oc.change_date >= ?
        """, (WALKIN_PLATE, shop_id, d(min(ystart, yday)))).fetchall()
        names = {r["id"]: r["name"] for r in conn.execute(
            "SELECT id, COALESCE(NULLIF(full_name, ''), username) AS name FROM shop_users WHERE shop_id=?",
            (shop_id,)).fetchall()}

    def hour_of(r):
        hh = str(r["created_at"] or "")[11:13]
        return int(hh) if hh.isdigit() else None

    h_from, h_to = 8, max(20, now.hour)
    for r in rows:
        if r["change_date"] in (d(today), d(yday)):
            h = hour_of(r)
            if h is not None:
                h_from, h_to = min(h_from, h), max(h_to, h)
    n_h = h_to - h_from + 1
    per = {"t": [0] * n_h, "y": [0] * n_h}
    mix = {}
    masters = {}
    by_day = {}
    by_month = [0] * 12
    yday_same = 0
    for r in rows:
        day = r["change_date"]
        cost = r["cost"] or 0
        if day >= d(ystart):
            try:
                by_month[int(day[5:7]) - 1] += cost
            except ValueError:
                pass
        by_day[day] = by_day.get(day, 0) + cost
        if day not in (d(today), d(yday)):
            continue
        h = hour_of(r)
        idx = 0 if h is None else h - h_from
        per["t" if day == d(today) else "y"][idx] += cost
        # «вчера к этому часу» — до той же минуты, а не до конца текущего часа
        # (в 10:05 раньше учитывалось всё вчерашнее до 10:59)
        if day == d(yday) and (h is None or str(r["created_at"] or "")[11:16] <= now.strftime("%H:%M")):
            yday_same += cost
        if day != d(today):
            continue
        try:
            items = [i for i in (json.loads(r["items_json"] or "[]") or []) if isinstance(i, dict)]
        except (TypeError, ValueError):
            items = []
        if r["service_type"] == USED_OIL_KEY and not items:
            items = [{"key": USED_OIL_KEY, "total": cost}]
        sub = sum((i.get("total") or 0) for i in items)
        if items and sub > 0:
            for i in items:  # доля позиции в оплаченной сумме (скидка делится поровну)
                k = _pulse_mix_key(i)
                mix[k] = mix.get(k, 0) + cost * (i.get("total") or 0) / sub
        elif cost:
            mix["oil"] = mix.get("oil", 0) + cost  # старые записи без разбивки — замена масла
        if r["eid"] and r["service_type"] != USED_OIL_KEY:
            m = masters.setdefault(r["eid"], {"name": names.get(r["eid"]) or "—", "count": 0, "total": 0})
            if not r["walkin"]:  # «маш.» — только машины, не продажа без машины
                m["count"] += 1
            m["total"] += cost

    def cum(a):
        s, out = 0, []
        for v in a:
            s += v
            out.append(s)
        return out

    dim = calendar.monthrange(today.year, today.month)[1]
    return {
        "hours": {"from": h_from, "to": h_to, "now": now.hour,
                  "today": cum(per["t"]), "yesterday": cum(per["y"])},
        "yesterday_same_time": yday_same,
        "mix": sorted(({"k": k, "v": int(round(v))} for k, v in mix.items() if round(v) > 0), key=lambda x: -x["v"]),
        "masters": sorted(masters.values(), key=lambda m: (-m["total"], -m["count"])),
        "series": {
            "week": {"v": [by_day.get(d(week_start + timedelta(days=i)), 0) for i in range(7)], "cur": today.weekday()},
            "month": {"v": [by_day.get(d(today.replace(day=i + 1)), 0) for i in range(dim)], "cur": today.day - 1},
            "year": {"v": by_month, "cur": today.month - 1},
        },
    }



def merge_pulses(parts) -> dict:
    """Блок «Сегодня» для всей сети: складывает stats_pulse нескольких точек.
    У точек может быть разный диапазон часов графика — приводим к общему
    (до первого часа точки — 0, после последнего — её итог)."""
    parts = [p for p in parts if p]
    if not parts:
        return stats_pulse(0)
    h_from = min(p["hours"]["from"] for p in parts)
    h_to = max(p["hours"]["to"] for p in parts)

    def at(p, key, h):
        a, f = p["hours"][key], p["hours"]["from"]
        if not a or h < f:
            return 0
        return a[min(h - f, len(a) - 1)]

    hours = {"from": h_from, "to": h_to, "now": parts[0]["hours"]["now"],
             "today": [sum(at(p, "today", h) for p in parts) for h in range(h_from, h_to + 1)],
             "yesterday": [sum(at(p, "yesterday", h) for p in parts) for h in range(h_from, h_to + 1)]}
    mix = {}
    for p in parts:
        for m in p["mix"]:
            mix[m["k"]] = mix.get(m["k"], 0) + m["v"]
    masters = [m for p in parts for m in p["masters"]]
    series = {}
    for k in ("week", "month", "year"):
        vs = [p["series"][k]["v"] for p in parts]
        series[k] = {"v": [sum(x) for x in zip(*vs)], "cur": parts[0]["series"][k]["cur"]}
    return {
        "hours": hours,
        "yesterday_same_time": sum(p["yesterday_same_time"] for p in parts),
        "mix": sorted(({"k": k, "v": v} for k, v in mix.items() if v > 0), key=lambda x: -x["v"]),
        "masters": sorted(masters, key=lambda m: (-m["total"], -m["count"])),
        "series": series,
    }


IDLE_MIN_GAP = 120      # минут без записей, чтобы считать, что точка «стоит»
IDLE_DAY_FROM, IDLE_DAY_TO = 10, 19   # проверяем только в рабочие часы


def point_idle(shop_id: int, now=None):
    """«Точка стоит»: в рабочее время 2+ часа нет ни одной записи, хотя в эти
    же часы за прошлые 7 дней обычно бывало хотя бы по одной машине в день.
    Возвращает {"since": "14:05", "usual": 2.4} или None."""
    now = now or datetime.now()
    if not (IDLE_DAY_FROM <= now.hour < IDLE_DAY_TO):
        return None
    today = now.strftime("%Y-%m-%d")
    win_from = (now - timedelta(minutes=IDLE_MIN_GAP)).strftime("%H:%M")
    win_to = now.strftime("%H:%M")
    if win_from > win_to:
        return None
    week_ago = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    with get_conn() as conn:
        last = conn.execute("""
            SELECT MAX(substr(oc.created_at, 12, 5)) AS t FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date=? AND COALESCE(oc.service_type, '') <> ?
        """, (shop_id, today, USED_OIL_KEY)).fetchone()["t"]
        if last and last >= win_from:
            return None
        usual = conn.execute("""
            SELECT COUNT(*) AS n FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.change_date < ?
              AND COALESCE(oc.service_type, '') <> ?
              AND substr(oc.created_at, 12, 5) >= ? AND substr(oc.created_at, 12, 5) < ?
        """, (shop_id, week_ago, today, USED_OIL_KEY, win_from, win_to)).fetchone()["n"]
    avg = usual / 7
    if avg < 1:
        return None
    return {"since": last or None, "usual": round(avg, 1)}


# ---------- Статистика: вкладки «Шиномонтаж» и «Запчасти» ----------
def _dir_part_of(cost, items, dr):
    """Сколько из оплаченной суммы записи (уже со скидкой) приходится на
    направление dr — так же, как в get_direction_range — и позиции этого
    направления."""
    sums = {}
    for it in items:
        k = item_dir(it)
        sums[k] = sums.get(k, 0) + (it.get("total") or 0)
    sub = sum(sums.values())
    if not items or sub <= 0:
        return (cost if dr == "oil" else 0), []
    mine = [it for it in items if item_dir(it) == dr]
    return cost * sums.get(dr, 0) / sub, mine


def dir_analytics(shop_id: int, dr: str, today=None, with_profit: bool = False) -> dict:
    """Аналитика одного направления (tire — шиномонтаж, part — запчасти):
    выручка за сегодня / неделю / месяц / год с сравнением, доля в бизнесе,
    30 дней против прошлых 30, топ услуг и товаров, клиенты, продажи без
    машины, «мелкие услуги за день», загрузка по дням недели, склад
    направления. Прибыль и стоимость склада — только если with_profit
    (главная или одиночная точка со складом; филиалу и сотруднику — нет)."""
    if dr not in ITEM_DIRS:
        raise ValueError("bad dir")
    today = today or datetime.now().date()
    d = lambda x: x.strftime("%Y-%m-%d")
    t30, t60, t90 = today - timedelta(days=29), today - timedelta(days=59), today - timedelta(days=89)
    week_start = today - timedelta(days=today.weekday())
    pw_start = week_start - timedelta(days=7)
    pw_end = pw_start + timedelta(days=today.weekday())
    mstart = today.replace(day=1)
    pm_end = mstart - timedelta(days=1)
    pm_start = pm_end.replace(day=1)
    pm_same = pm_end.replace(day=min(today.day, pm_end.day))
    ystart = today.replace(month=1, day=1)
    py_start = ystart.replace(year=ystart.year - 1)
    try:
        py_same = today.replace(year=today.year - 1)
    except ValueError:  # 29 февраля
        py_same = today.replace(year=today.year - 1, day=28)
    yday = today - timedelta(days=1)
    periods = {
        "today": ((d(today), d(today)), (d(yday), d(yday))),
        "week": ((d(week_start), d(today)), (d(pw_start), d(pw_end))),
        "month": ((d(mstart), d(today)), (d(pm_start), d(pm_same))),
        "year": ((d(ystart), d(today)), (d(py_start), d(py_same))),
    }
    since = min(d(py_start), d(t90), d(pm_start))
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT oc.change_date, oc.cost, oc.items_json, oc.service_type, c.plate_number, c.id AS car_id
            FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date >= ? AND oc.cost IS NOT NULL
            ORDER BY oc.change_date
        """, (shop_id, since)).fetchall()
        first_dir = {}
        old = conn.execute("""
            SELECT oc.change_date, oc.items_json, c.id AS car_id FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
            WHERE c.shop_id=? AND oc.change_date < ? AND c.plate_number <> ? AND oc.items_json LIKE ?
        """, (shop_id, d(t30), WALKIN_PLATE, '%' + ('"tire' if dr == "tire" else '"part') + '%')).fetchall()
    for r in old:
        try:
            items = [i for i in (json.loads(r["items_json"] or "[]") or []) if isinstance(i, dict)]
        except (TypeError, ValueError):
            continue
        if any(item_dir(i) == dr for i in items):
            first_dir.setdefault(r["car_id"], r["change_date"])

    agg = {k: {"cur": [0.0, 0, 0.0, 0.0, 0.0], "prev": [0.0, 0, 0.0, 0.0, 0.0]} for k in periods}  # сумма, чеки, прибыль, непосчитано, сумма чеков
    all_month = 0
    cur30, prev30 = {}, {}
    top = {}
    walk = {"count": 0, "total": 0}
    day_svc = {"days": set(), "total": 0, "week_days": set()}
    week = [0] * 7
    cars30 = set()
    oil_visits = cross = 0
    sold90 = {}
    for r in rows:
        day = r["change_date"]
        cost = r["cost"] or 0
        try:
            items = [i for i in (json.loads(r["items_json"] or "[]") or []) if isinstance(i, dict)]
        except (TypeError, ValueError):
            items = []
        amount, mine = _dir_part_of(cost, items, dr)
        if periods["month"][0][0] <= day <= periods["month"][0][1]:
            all_month += cost
        walkin = r["plate_number"] == WALKIN_PLATE
        if not walkin and day >= d(t30) and any(i.get("key") == "fluid_0" for i in items):
            oil_visits += 1
            if mine:
                cross += 1
        if not mine:
            continue
        # прибыль направления: доля суммы минус закупка товаров; позиции без
        # цены закупки в прибыль не входят (как в общей статистике)
        sub = sum(i.get("total") or 0 for i in mine) or 1
        k = amount / sub
        unpriced = goods_cost = 0
        for i in mine:
            if i.get("cost_price") is not None and i.get("qty") is not None:
                goods_cost += i["qty"] * i["cost_price"]
            elif i.get("product_id"):
                unpriced += (i.get("total") or 0) * k
        profit = amount - unpriced - goods_cost
        for p, ((cf, ct), (pf, pt)) in periods.items():
            for side, (a, b) in (("cur", (cf, ct)), ("prev", (pf, pt))):
                if a <= day <= b:
                    s = agg[p][side]
                    s[0] += amount
                    if r["service_type"] != "day_svc":   # сумма за весь день — не один чек
                        s[1] += 1
                        s[4] += amount
                    s[2] += profit
                    s[3] += unpriced
        if day >= d(t30):
            cur30[day] = cur30.get(day, 0) + amount
        elif day >= d(t60):
            prev30[day] = prev30.get(day, 0) + amount
        if day >= d(t90):
            for i in mine:
                if i.get("product_id"):
                    sold90[i["product_id"]] = sold90.get(i["product_id"], 0) + (i.get("qty") or 0)
        if walkin:
            if day >= d(t30):
                if r["service_type"] == "day_svc":
                    day_svc["days"].add(day)
                    day_svc["total"] += amount
                else:
                    walk["count"] += 1
                    walk["total"] += amount
            if r["service_type"] == "day_svc" and day >= d(today - timedelta(days=6)):
                day_svc["week_days"].add(day)
            continue
        try:
            dt = datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            continue
        if day >= d(t90):
            week[dt.weekday()] += 1
        if day < d(t30):
            continue
        cars30.add(r["car_id"])
        for i in mine:
            if i.get("own"):
                continue
            name = str(i.get("brand") or i.get("name") or "—").strip()[:60] or "—"
            key = name.lower()
            t = top.setdefault(key, {"name": name, "qty": 0, "total": 0})
            t["qty"] += i.get("qty") or 0
            t["total"] += (i.get("total") or 0) * k

    def pack(p):
        c, pv = agg[p]["cur"], agg[p]["prev"]
        out = {"total": int(round(c[0])), "prev": int(round(pv[0])), "pct": _pct_change(round(c[0]), round(pv[0])),
               "visits": c[1], "avg": int(round(c[4] / c[1])) if c[1] else 0}
        if with_profit:
            out["profit"] = int(round(c[2]))
            out["unpriced"] = int(round(c[3]))
        return out

    returning = sum(1 for cid in cars30 if cid in first_dir)
    stock = None
    if not dr == "oil":
        prods = [p for p in list_products(shop_id) if (p.get("dir") or "") == dr]
        if prods:
            low = sorted((p for p in prods if p["stock_qty"] <= 3 and sold90.get(p["id"])),
                         key=lambda p: -sold90.get(p["id"], 0))
            idle = [p for p in prods if p["stock_qty"] > 0 and not sold90.get(p["id"])]
            stock = {"items": len(prods), "qty": round(sum(max(0, p["stock_qty"]) for p in prods), 1),
                     "low": [{"name": p["name"], "qty": p["stock_qty"], "sold90": round(sold90[p["id"]], 1)} for p in low[:5]],
                     "low_count": len(low), "idle_count": len(idle)}
            if with_profit:
                stock["value"] = int(sum(max(0, p["stock_qty"]) * (p.get("purchase_price") or 0) for p in prods))
                stock["idle_value"] = int(sum(p["stock_qty"] * (p.get("purchase_price") or 0) for p in idle))
    month_total = agg["month"]["cur"][0]
    return {
        "dir": dr,
        "periods": {p: pack(p) for p in periods},
        "share_month": round(month_total / all_month * 100) if all_month else 0,
        "daily": [{"date": d(t30 + timedelta(days=i)), "total": int(round(cur30.get(d(t30 + timedelta(days=i)), 0))),
                   "prev": int(round(prev30.get(d(t60 + timedelta(days=i)), 0)))} for i in range(30)],
        "sum30": int(round(sum(cur30.values()))), "sum_prev30": int(round(sum(prev30.values()))),
        "top": [dict(t, total=int(round(t["total"])), qty=round(t["qty"], 1))
                for t in sorted(top.values(), key=lambda x: -x["total"])[:8]],
        "clients": {"cars": len(cars30), "returning": returning, "new": len(cars30) - returning,
                    "oil_visits": oil_visits, "cross": cross},
        "walkin": {"count": walk["count"], "total": int(round(walk["total"]))},
        "day_svc": {"days": len(day_svc["days"]), "total": int(round(day_svc["total"])),
                    "week_days": len(day_svc["week_days"])},
        "week": week,
        "month_no": today.month,
        "stock": stock,
        "with_profit": with_profit,
    }


# ---------- Учёт отработки (отработанного масла) ----------
# Собрано — считается само: при каждой замене из машины сливается примерно
# столько, сколько залили моторного масла и масла коробки (fluid_0, fluid_1),
# умножить на процент слива точки (по умолчанию 90%: залили 4 л — слили ~3,6 л).
# Продано — обычные записи «без машины» (kind used_oil, позиция key used_oil:
# литры × цена, покупатель в brand) — поэтому деньги сами попадают в кассу,
# кассу сотрудника, «Закрыть день», выручку и прибыль (себестоимости нет).
# Остаток в ёмкостях = собрано − продано + поправки замеров с даты начала
# учёта (used_oil_since). Замер: владелец вписывает, сколько реально в бочках,
# — разница сохраняется поправкой (минус — недостача).

USED_OIL_PCT_DEFAULT = 90
USED_OIL_MAX_LITERS = 100000
USED_OIL_MAX_PRICE = 1_000_000


def _migrate_used_oil(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(shops)").fetchall()}
    if "used_oil_pct" not in cols:
        conn.execute("ALTER TABLE shops ADD COLUMN used_oil_pct INTEGER")
    if "used_oil_since" not in cols:
        conn.execute("ALTER TABLE shops ADD COLUMN used_oil_since TEXT")
        # у всех точек учёт начинается с дня появления функции — с нуля
        conn.execute("UPDATE shops SET used_oil_since=?", (_today().strftime("%Y-%m-%d"),))
    conn.execute("""
    CREATE TABLE IF NOT EXISTS used_oil_checks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        day TEXT NOT NULL,
        measured REAL NOT NULL,
        expected REAL NOT NULL,
        delta REAL NOT NULL,
        note TEXT,
        by_name TEXT,
        created_at TEXT NOT NULL
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_used_oil_checks_shop ON used_oil_checks(shop_id, day)")
    conn.commit()


def _uo_settings(conn, shop_id: int) -> tuple:
    r = conn.execute("SELECT used_oil_pct, used_oil_since FROM shops WHERE id=?", (shop_id,)).fetchone()
    pct = (r["used_oil_pct"] if r else None) or USED_OIL_PCT_DEFAULT
    since = r["used_oil_since"] if r else None
    if not since:
        since = _today().strftime("%Y-%m-%d")
        conn.execute("UPDATE shops SET used_oil_since=? WHERE id=? AND used_oil_since IS NULL", (since, shop_id))
        conn.commit()
    return int(pct), since


def _uo_collected(conn, shop_id: int, d_from: str, d_to: str, pct: int) -> dict:
    """{день: {"liters": слито, "cars": машин с маслом}} — по заменам точки."""
    rows = conn.execute("""
        SELECT oc.change_date AS d, oc.items_json FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
        WHERE c.shop_id=? AND c.plate_number <> ? AND oc.change_date >= ? AND oc.change_date <= ?
          AND oc.items_json LIKE '%fluid_%'
    """, (shop_id, WALKIN_PLATE, d_from, d_to)).fetchall()
    out = {}
    for r in rows:
        try:
            items = [i for i in (json.loads(r["items_json"] or "[]") or []) if isinstance(i, dict)]
        except (TypeError, ValueError):
            continue
        q = 0.0
        for i in items:
            if i.get("key") in ("fluid_0", "fluid_1"):
                try:
                    q += max(0.0, float(i.get("qty") or 0))
                except (TypeError, ValueError):
                    pass
        if q <= 0:
            continue
        e = out.setdefault(r["d"], {"liters": 0.0, "cars": 0})
        e["liters"] += q * pct / 100
        e["cars"] += 1
    return out


def _uo_sales(conn, shop_id: int, d_from: str, d_to: str) -> list:
    rows = conn.execute("""
        SELECT oc.id, oc.change_date AS d, oc.created_at, oc.cost, oc.employee_id, oc.items_json
        FROM oil_changes oc JOIN cars c ON c.id = oc.car_id
        WHERE c.shop_id=? AND c.plate_number=? AND oc.service_type='used_oil'
          AND oc.change_date >= ? AND oc.change_date <= ?
        ORDER BY oc.change_date, oc.id
    """, (shop_id, WALKIN_PLATE, d_from, d_to)).fetchall()
    out = []
    for r in rows:
        try:
            items = [i for i in (json.loads(r["items_json"] or "[]") or []) if isinstance(i, dict)]
        except (TypeError, ValueError):
            items = []
        it = next((i for i in items if i.get("key") == USED_OIL_KEY), {})
        out.append({"id": r["id"], "day": r["d"], "time": str(r["created_at"] or "")[11:16],
                    "liters": float(it.get("qty") or 0), "price": int(it.get("unit_price") or 0),
                    "total": int(r["cost"] or 0), "buyer": it.get("brand") or "",
                    "employee_id": r["employee_id"]})
    return out


def _uo_balance(conn, shop_id: int, pct: int, since: str, today: str) -> float:
    col = sum(v["liters"] for v in _uo_collected(conn, shop_id, since, today, pct).values())
    sold = sum(x["liters"] for x in _uo_sales(conn, shop_id, since, today))
    adj = conn.execute("SELECT COALESCE(SUM(delta), 0) FROM used_oil_checks WHERE shop_id=? AND day>=?",
                       (shop_id, since)).fetchone()[0] or 0
    return col - sold + adj


def add_used_oil_sale(shop_id: int, liters, price, buyer: str = "", employee_id=None) -> dict:
    """Продажа отработки: литры × цена за литр, всегда наличными."""
    try:
        liters = round(float(liters), 2)
        price = int(round(float(price)))
    except (TypeError, ValueError):
        return {"error": "amount"}
    if not (0 < liters <= USED_OIL_MAX_LITERS) or not (0 < price <= USED_OIL_MAX_PRICE):
        return {"error": "amount"}
    import i18n
    buyer = " ".join(str(buyer or "").split())[:80]
    shop = get_shop(shop_id) or {}
    lang = shop.get("language") if shop.get("language") in i18n.TEXTS else "ru"
    total = int(round(liters * price))
    item = {"key": USED_OIL_KEY, "name": i18n.TEXTS[lang].get("uo_item") or "Отработка",
            "qty": liters, "unit": "л", "unit_price": price, "total": total}
    if buyer:
        item["brand"] = buyer
    oc_id = add_walkin(shop_id, "used_oil", [item], cash_amount=total, card_amount=0, employee_id=employee_id)
    return {"ok": True, "id": oc_id, "total": total}


@_serialized
def add_used_oil_check(shop_id: int, measured, note: str = None, by_name: str = None) -> dict:
    """Замер: сколько реально в ёмкостях. Разница с расчётом — поправка."""
    try:
        measured = round(float(measured), 1)
    except (TypeError, ValueError):
        return {"error": "amount"}
    if not (0 <= measured <= USED_OIL_MAX_LITERS):
        return {"error": "amount"}
    today = _today().strftime("%Y-%m-%d")
    with get_conn() as conn:
        pct, since = _uo_settings(conn, shop_id)
        expected = round(_uo_balance(conn, shop_id, pct, since, today), 1)
        delta = round(measured - expected, 1)
        conn.execute("""INSERT INTO used_oil_checks (shop_id, day, measured, expected, delta, note, by_name, created_at)
                        VALUES (?,?,?,?,?,?,?,?)""",
                     (shop_id, today, measured, expected, delta, (note or "").strip()[:200] or None,
                      (by_name or "")[:80] or None, _now_str()))
        conn.commit()
    return {"ok": True, "measured": measured, "expected": expected, "delta": delta}


@_serialized
def delete_used_oil_check(shop_id: int, check_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM used_oil_checks WHERE id=? AND shop_id=?", (check_id, shop_id))
        conn.commit()
        return cur.rowcount > 0


@_serialized
def set_used_oil_pct(shop_id: int, pct) -> bool:
    try:
        pct = int(pct)
    except (TypeError, ValueError):
        return False
    if not 50 <= pct <= 100:
        return False
    with get_conn() as conn:
        conn.execute("UPDATE shops SET used_oil_pct=? WHERE id=?", (pct, shop_id))
        conn.commit()
    return True


def used_oil_day(shop_id: int, day: str) -> dict:
    """Для «Закрыть день»: сколько слито и продано за день."""
    with get_conn() as conn:
        pct, _ = _uo_settings(conn, shop_id)
        col = _uo_collected(conn, shop_id, day, day, pct).get(day, {"liters": 0, "cars": 0})
        sales = _uo_sales(conn, shop_id, day, day)
    return {"collected": round(col["liters"], 1), "cars": col["cars"],
            "sold": round(sum(x["liters"] for x in sales), 1), "sum": sum(x["total"] for x in sales),
            "count": len(sales)}


def used_oil_overview(shop_id: int, full: bool = True, employee_id=None, today=None) -> dict:
    """Экран «Отработка». full=False — для сотрудника: остаток, сегодня,
    подсказки цены и только свои продажи за сегодня (без истории и итогов)."""
    today = today or _today()
    d = lambda x: x.strftime("%Y-%m-%d")
    t = d(today)
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)
    prev_month_end = month_start - timedelta(days=1)
    prev_month_start = prev_month_end.replace(day=1)
    year_start = today.replace(month=1, day=1)
    with get_conn() as conn:
        pct, since = _uo_settings(conn, shop_id)
        balance = _uo_balance(conn, shop_id, pct, since, t)
        far = min(d(year_start), d(prev_month_start), d(today - timedelta(days=13)))
        col = _uo_collected(conn, shop_id, far, t, pct)
        sales = _uo_sales(conn, shop_id, "2000-01-01", t)
        checks = [dict(r) for r in conn.execute(
            "SELECT id, day, measured, expected, delta, note, by_name, created_at FROM used_oil_checks "
            "WHERE shop_id=? ORDER BY id DESC LIMIT 30", (shop_id,)).fetchall()]
    today_col = col.get(t, {"liters": 0, "cars": 0})
    today_sales = [x for x in sales if x["day"] == t]
    # подсказка цены: последняя цена у каждого покупателя и у разовых
    buyers, walk_price = {}, None
    for x in sales:
        if x["buyer"]:
            k = x["buyer"].upper()
            b = buyers.setdefault(k, {"name": x["buyer"], "liters": 0.0, "count": 0})
            b.update({"name": x["buyer"], "last_price": x["price"], "last_day": x["day"]})
            b["liters"] += x["liters"]
            b["count"] += 1
        else:
            walk_price = x["price"]
    buyer_list = sorted(buyers.values(), key=lambda b: b["last_day"], reverse=True)[:12]
    for b in buyer_list:
        b["liters"] = round(b["liters"], 1)
    out = {
        "pct": pct, "since": since, "today_date": t,
        "balance": round(max(0.0, balance), 1), "balance_raw": round(balance, 1),
        "today": {"collected": round(today_col["liters"], 1), "cars": today_col["cars"],
                  "sold": round(sum(x["liters"] for x in today_sales), 1),
                  "sum": sum(x["total"] for x in today_sales)},
        "walk_price": walk_price, "buyers": buyer_list,
    }
    if not full:
        mine = [x for x in today_sales if employee_id and x["employee_id"] == employee_id]
        out["today"]["sum"] = None
        out["my_sales"] = [{k: x[k] for k in ("id", "time", "liters", "price", "total", "buyer")} for x in mine]
        return out

    def per(a, b):
        ss = [x for x in sales if a <= x["day"] <= b]
        cc = [v for k, v in col.items() if a <= k <= b]
        sold = sum(x["liters"] for x in ss)
        return {"sold": round(sold, 1), "sum": sum(x["total"] for x in ss), "count": len(ss),
                "collected": round(sum(v["liters"] for v in cc), 1), "cars": sum(v["cars"] for v in cc),
                "avg_price": int(round(sum(x["total"] for x in ss) / sold)) if sold else None}
    month = per(d(month_start), t)
    month["per_car"] = round(month["collected"] / month["cars"], 1) if month["cars"] else None
    month["shortage"] = round(-sum(c["delta"] for c in checks if c["day"] >= d(month_start) and c["delta"] < 0), 1)
    prev_same = min(prev_month_end, prev_month_start + timedelta(days=today.day - 1))
    out.update({
        "periods": {"today": per(t, t), "week": per(d(week_start), t), "month": month,
                    "year": per(d(year_start), t),
                    "prev_month_same": per(d(prev_month_start), d(prev_same))},
        "daily": [{"day": d(today - timedelta(days=13 - i)),
                   "collected": round(col.get(d(today - timedelta(days=13 - i)), {}).get("liters", 0), 1),
                   "sold": round(sum(x["liters"] for x in sales if x["day"] == d(today - timedelta(days=13 - i))), 1)}
                  for i in range(14)],
        "history": [dict(x, kind="sale") for x in reversed(sales[-40:])],
        "checks": checks,
    })
    return out


def used_oil_network(head_id: int) -> list:
    """Для главной точки: отработка каждого филиала (остаток, месяц)."""
    out = []
    for b in [get_shop(head_id) or {}] + list(get_branches(head_id) or []):
        if not b or not b.get("id"):
            continue
        o = used_oil_overview(b["id"])
        m = o["periods"]["month"]
        out.append({"id": b["id"], "name": b.get("shop_name") or b.get("username"), "head": b["id"] == head_id,
                    "balance": o["balance"], "today_collected": o["today"]["collected"],
                    "month_collected": m["collected"], "month_sold": m["sold"], "month_sum": m["sum"]})
    return out



# ---------- Замены, внесённые без интернета ----------
OFFLINE_MAX_DAYS = 7


def parse_offline_at(raw, now=None):
    """Время, когда замену внесли на телефоне без интернета ("YYYY-MM-DD HH:MM:SS").
    Не старше недели и не из будущего (часы телефона могут врать) — иначе None."""
    if not raw:
        return None
    try:
        t = datetime.strptime(str(raw).strip()[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    now = now or datetime.now()
    if t > now + timedelta(minutes=10) or t < now - timedelta(days=OFFLINE_MAX_DAYS):
        return None
    return min(t, now)


@_serialized
def apply_offline_time(oc_id: int, shop_id: int, when: datetime) -> None:
    """Запись создана при отправке — ставим ей дату и время, когда её внесли
    на самом деле, и сдвигаем даты напоминаний на столько же дней."""
    rec = get_oil_change_for_shop(oc_id, shop_id)
    if not rec:
        return
    day = when.strftime("%Y-%m-%d")
    try:
        delta = (when.date() - datetime.strptime(str(rec["change_date"])[:10], "%Y-%m-%d").date()).days
    except (TypeError, ValueError):
        delta = 0

    def shift(v):
        if not v or not delta:
            return v
        try:
            return (datetime.strptime(str(v)[:10], "%Y-%m-%d") + timedelta(days=delta)).strftime("%Y-%m-%d")
        except ValueError:
            return v
    with get_conn() as conn:
        conn.execute("""UPDATE oil_changes SET change_date=?, created_at=?, next_change_date=?, atf_next_date=?,
                        offline_saved=1 WHERE id=?""",
                     (day, when.strftime("%Y-%m-%d %H:%M:%S"), shift(rec.get("next_change_date")),
                      shift(rec.get("atf_next_date")), oc_id))
        for p in conn.execute("SELECT id, next_due_date FROM installment_plans WHERE oil_change_id=? AND paid_amount=0",
                              (oc_id,)).fetchall():
            conn.execute("UPDATE installment_plans SET next_due_date=? WHERE id=?", (shift(p["next_due_date"]), p["id"]))
        conn.commit()


# ---------- Бета-тест: переключатели новых функций ----------

def get_feature_modes() -> dict:
    with get_conn() as conn:
        return {r["key"]: r["mode"] for r in conn.execute("SELECT key, mode FROM feature_flags").fetchall()}


def set_feature_mode(key: str, mode: str):
    with get_conn() as conn:
        conn.execute("INSERT INTO feature_flags (key, mode, updated_at) VALUES (?, ?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET mode=excluded.mode, updated_at=excluded.updated_at",
                     (key, mode, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()


def get_home_layout(owner_key: str):
    with get_conn() as conn:
        r = conn.execute("SELECT ids FROM home_layouts WHERE owner_key=?", (owner_key,)).fetchone()
    if not r:
        return None
    try:
        ids = json.loads(r["ids"])
        return [str(x) for x in ids] if isinstance(ids, list) else None
    except (ValueError, TypeError):
        return None


def set_home_layout(owner_key: str, ids: list):
    with get_conn() as conn:
        conn.execute("INSERT INTO home_layouts (owner_key, ids, updated_at) VALUES (?, ?, ?) "
                     "ON CONFLICT(owner_key) DO UPDATE SET ids=excluded.ids, updated_at=excluded.updated_at",
                     (owner_key, json.dumps(ids), datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()


def set_shop_beta(shop_id: int, beta: bool):
    with get_conn() as conn:
        conn.execute("UPDATE shops SET is_beta=? WHERE id=?", (1 if beta else 0, shop_id))
        conn.commit()


def list_beta_candidates() -> list:
    """Главные и самостоятельные точки (филиалы наследуют бету от главной)."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT id, username, shop_name, COALESCE(is_beta, 0) AS is_beta, COALESCE(is_demo, 0) AS is_demo
            FROM shops WHERE COALESCE(role, 'shop') = 'shop' ORDER BY is_beta DESC, is_demo DESC, shop_name
        """).fetchall()
    return [dict(r) for r in rows]


# ---------- «OilBook вам вернул» и авто-возврат пропавших клиентов ----------
# Сам подсчёт — в winback.py. Здесь только схема:
#   nudge_log — каждое сообщение клиенту, которое отправил OilBook (напоминание
#     о замене, о долге, авто-возврат) и ответ «Записаться» в боте. По нему
#     честно видно, приехал ли клиент ПОСЛЕ того, как OilBook ему написал;
#   shops.winback_on / winback_discount — настройки авто-возврата точки;
#   shops.returned_report_month — за какой месяц уже ушёл отчёт в Telegram.

def _migrate_winback(conn):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS nudge_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        car_id INTEGER NOT NULL,
        oil_change_id INTEGER,
        kind TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """)
    # скидка, которую авто-возврат пообещал клиенту в этом сообщении
    if "discount" not in {r[1] for r in conn.execute("PRAGMA table_info(nudge_log)").fetchall()}:
        conn.execute("ALTER TABLE nudge_log ADD COLUMN discount INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_nudge_car ON nudge_log(car_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_nudge_shop ON nudge_log(shop_id, created_at)")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(shops)").fetchall()}
    if "winback_on" not in cols:
        conn.execute("ALTER TABLE shops ADD COLUMN winback_on INTEGER DEFAULT 1")
    if "winback_discount" not in cols:
        conn.execute("ALTER TABLE shops ADD COLUMN winback_discount INTEGER DEFAULT 10")
    if "returned_report_month" not in cols:
        conn.execute("ALTER TABLE shops ADD COLUMN returned_report_month TEXT")
    conn.commit()


# ---------- Пункт 3: честный пробег и «Продаю машину» (логика — carhist.py) ----------
#   oil_changes.km_flag — пробег меньше прежнего: 'lower' (мастер не объяснил),
#     'rollback' (мастер отметил «похоже, скручен»), 'cluster' (меняли щиток —
#     с этой записи пробег отсчитывается заново);
#   sale_links — ссылки «Продаю машину», которые водитель сам создал в «Мой гараж».

def _migrate_carhist(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(oil_changes)").fetchall()}
    if "km_flag" not in cols:
        conn.execute("ALTER TABLE oil_changes ADD COLUMN km_flag TEXT")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS sale_links (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        token TEXT UNIQUE NOT NULL,
        plate TEXT NOT NULL,
        tg_id INTEGER NOT NULL,
        show_costs INTEGER NOT NULL DEFAULT 0,
        show_owner INTEGER NOT NULL DEFAULT 0,
        expires_at TEXT,
        views INTEGER NOT NULL DEFAULT 0,
        revoked INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sale_links_plate ON sale_links(plate, tg_id)")
    conn.commit()


# ---------- Карта точек OilBook и отзывы водителей (логика — points.py) ----------
#   shops.show_on_map — точка показывается водителям на карте (1 по умолчанию;
#     без локации на карте её всё равно нет);
#   reviews — оценка 1–5 за ОДИН реальный визит (oil_change_id уникален):
#     метки, комментарий, ответ владельца, hidden — скрыл платформенный админ;
#   review_asks — кому бот уже прислал «Оцените обслуживание» (один раз на визит).

def _migrate_points(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(shops)").fetchall()}
    if "show_on_map" not in cols:
        conn.execute("ALTER TABLE shops ADD COLUMN show_on_map INTEGER DEFAULT 1")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        oil_change_id INTEGER NOT NULL UNIQUE,
        car_id INTEGER,
        tg_id INTEGER NOT NULL,
        rating INTEGER NOT NULL,
        tags TEXT,
        comment TEXT,
        author TEXT,
        car_label TEXT,
        reply TEXT,
        reply_at TEXT,
        hidden INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reviews_shop ON reviews(shop_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reviews_tg ON reviews(tg_id)")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS review_asks (
        oil_change_id INTEGER PRIMARY KEY,
        tg_id INTEGER NOT NULL,
        sent_at TEXT NOT NULL
    )
    """)
    conn.commit()


def client_shop_ids_by_telegram(telegram_id: int) -> list:
    """Точки, где этот Telegram — клиент."""
    with get_conn() as conn:
        rows = conn.execute("SELECT DISTINCT shop_id FROM clients WHERE telegram_id=?", (telegram_id,)).fetchall()
    return [r["shop_id"] for r in rows]


# ---------- Склад: кто сделал, приёмка товара, ревизия ----------
# Кто сейчас работает в панели (сотрудник / аккаунт точки) — ставится на
# время запроса в webapp.login_required. По нему в истории склада видно,
# кто принял приход, кто переместил, кто поправил остаток. В потоках бота
# и в фоновых задачах — пусто.
_ACTOR = threading.local()


def set_actor(name=None, employee_id=None):
    _ACTOR.name = (str(name).strip()[:80] or None) if name else None
    _ACTOR.emp = employee_id


def current_actor():
    return getattr(_ACTOR, "name", None)


def current_actor_emp():
    return getattr(_ACTOR, "emp", None)


def cur_tr_id(conn) -> int:
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def _attach_receipt(conn, parent_shop_id: int, from_shop_id: int, to_shop_id: int, transfer_ids: list,
                    batch: str = None):
    """Перемещение пришло на другую точку — заводим «приёмку»: товар уже на
    остатке получателя (продавать можно сразу), но висит с «!», пока
    ответственный на точке не проверит и не нажмёт «Принял»."""
    ids = [i for i in transfer_ids if i]
    if not ids or from_shop_id == to_shop_id:
        return None
    cur = conn.execute("""
        INSERT INTO stock_receipts (parent_shop_id, from_shop_id, to_shop_id, batch, status, created_at, created_by)
        VALUES (?, ?, ?, ?, 'pending', ?, ?)
    """, (parent_shop_id, from_shop_id, to_shop_id, batch, datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
          current_actor()))
    rid = cur.lastrowid
    conn.execute(f"UPDATE stock_transfers SET receipt_id=? WHERE id IN ({','.join('?' * len(ids))})", (rid, *ids))
    return rid


def _migrate_wh_hub(conn):
    """Кто сделал (actor) в истории склада, приёмка перемещений, ревизия."""
    for table, cols in (("stock_restocks", (("actor", "TEXT"),)),
                        ("store_moves", (("actor", "TEXT"),)),
                        ("stock_adjustments", (("actor", "TEXT"), ("kind", "TEXT"), ("ref_id", "INTEGER"))),
                        ("stock_transfers", (("actor", "TEXT"), ("receipt_id", "INTEGER"),
                                             ("recv_qty", "REAL"), ("recv_note", "TEXT")))):
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for col, ddl in cols:
            if col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS stock_receipts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        parent_shop_id INTEGER NOT NULL,
        from_shop_id INTEGER NOT NULL,
        to_shop_id INTEGER NOT NULL,
        batch TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL,
        created_by TEXT,
        accepted_at TEXT,
        accepted_by TEXT,
        accepted_account TEXT,
        accepted_emp_id INTEGER,
        note TEXT
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_receipts_to ON stock_receipts(to_shop_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_receipts_parent ON stock_receipts(parent_shop_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_transfers_receipt ON stock_transfers(receipt_id)")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS stock_revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        started_at TEXT NOT NULL,
        started_by TEXT,
        submitted_at TEXT,
        submitted_by TEXT,
        done_at TEXT,
        done_by TEXT,
        shortage_value INTEGER,
        surplus_value INTEGER,
        shortage_n INTEGER,
        surplus_n INTEGER,
        counted_n INTEGER
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_revisions_shop ON stock_revisions(shop_id, status)")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS stock_revision_lines (
        revision_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        system_qty REAL NOT NULL,
        counted_qty REAL NOT NULL,
        counted_at TEXT NOT NULL,
        counted_by TEXT,
        PRIMARY KEY (revision_id, product_id)
    )
    """)
    # заявки филиалов: «пришлите нам товар». shop_id есть и в строках — чтобы
    # удаление филиала и выгрузка данных видели их сами
    conn.execute("""
    CREATE TABLE IF NOT EXISTS stock_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        parent_shop_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'new',
        note TEXT,
        created_at TEXT NOT NULL,
        created_by TEXT,
        closed_at TEXT,
        closed_by TEXT
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_requests_parent ON stock_requests(parent_shop_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_requests_shop ON stock_requests(shop_id, status)")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS stock_request_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id INTEGER NOT NULL,
        shop_id INTEGER NOT NULL,
        product_id INTEGER,
        category TEXT NOT NULL,
        name TEXT NOT NULL,
        unit TEXT,
        qty REAL NOT NULL,
        sent_qty REAL
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_request_lines ON stock_request_lines(request_id)")
    conn.commit()
