"""
Расчёты с фирмой-поставщиком: долг, возврат товара фирме, график оплаты.

Две разные цифры, которые нельзя путать:
  долг фирме      = взяли товара + долги вручную − оплаты − возвраты;
  товар на складе = то, что реально лежит (database.supplier_stock).
Продажа уменьшает только склад, оплата — только долг, возврат — и то и другое.

Валюта долга — своя у каждой фирмы (suppliers.debt_currency): сум или доллар.
Долларовый долг считается по долларам каждой операции и не меняется вместе с
курсом; в сумы он переводится по сегодняшнему курсу только для показа. Все
расчёты здесь идут в целых «единицах»: сумах или центах.

Возврат (supplier_returns + supplier_return_lines) списывает товар с нашего
склада (сначала с основного, потом из магазина) и уменьшает долг. Если возврат
больше долга, владелец выбирает: разница остаётся за фирмой (долг в минус) или
фирма вернула деньги (refund). Возврат не стирается, а отменяется — товар
возвращается на склад.

График (supplier_plan) — строки «дата, сумма», любые: равные, нарастающие,
свои. Оплаты после составления графика гасят строки по порядку. Возврат
укорачивает график с конца. Долг, который в график не вошёл (новая поставка),
показывается отдельно. График важнее общего срока оплаты (pay_days).
"""
from datetime import datetime, timedelta

import database as db
from database import _clean_text, _now_str, _serialized, get_conn

CURRENCIES = ("UZS", "USD")
MAX_PLAN_ROWS = 120
MAX_UNITS = 10 ** 13


def migrate(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(suppliers)").fetchall()}
    for col, ddl in (("debt_currency", "TEXT"), ("plan_after_id", "INTEGER"), ("plan_reminded_due", "TEXT")):
        if col not in cols:
            conn.execute(f"ALTER TABLE suppliers ADD COLUMN {col} {ddl}")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS supplier_returns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        supplier_id INTEGER NOT NULL,
        return_date TEXT NOT NULL,
        amount INTEGER NOT NULL,
        amount_usd_cents INTEGER,
        refund INTEGER NOT NULL DEFAULT 0,
        refund_usd_cents INTEGER NOT NULL DEFAULT 0,
        usd_rate REAL,
        note TEXT,
        actor TEXT,
        status TEXT NOT NULL DEFAULT 'active',
        cancel_reason TEXT,
        cancelled_at TEXT,
        client_token TEXT,
        created_at TEXT NOT NULL
    )
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS supplier_return_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        return_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        unit TEXT NOT NULL DEFAULT 'l',
        qty REAL NOT NULL,
        from_store REAL NOT NULL DEFAULT 0,
        price INTEGER NOT NULL,
        price_usd_cents INTEGER
    )
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS supplier_plan (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_id INTEGER NOT NULL,
        supplier_id INTEGER NOT NULL,
        due_date TEXT NOT NULL,
        amount INTEGER NOT NULL,
        done INTEGER NOT NULL DEFAULT 0,
        archived_at TEXT
    )
    """)
    if "archived_at" not in {r[1] for r in conn.execute("PRAGMA table_info(supplier_plan)").fetchall()}:
        conn.execute("ALTER TABLE supplier_plan ADD COLUMN archived_at TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_supplier_returns_sup ON supplier_returns(supplier_id)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_supplier_returns_token ON supplier_returns(shop_id, client_token)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_supplier_return_lines ON supplier_return_lines(return_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_supplier_plan_sup ON supplier_plan(supplier_id)")
    conn.commit()


# ---------- валюта и суммы ----------

def ledger(shop_id: int, sup: dict, entries=()) -> tuple:
    """(валюта долга, курс сегодня). Доллары — только если известен хоть
    какой-то курс: сегодняшний или последней операции."""
    rate = db.shop_usd_rate(shop_id)
    if not rate:
        rated = [e for e in entries if e.get("usd_rate")]
        rate = max(rated, key=lambda e: (e["date"] or "", e["id"]))["usd_rate"] if rated else None
    return ("USD" if (sup or {}).get("debt_currency") == "USD" and rate else "UZS"), rate


def units(e: dict, cur: str, rate) -> int:
    """Сумма операции в единицах долга. У старой операции без курса доллары
    считаем по сегодняшнему."""
    if cur != "USD":
        return int(e["amount"])
    usd = e.get("usd")
    return int(round((usd if usd is not None else e["amount"] / rate) * 100))


def sign(e: dict) -> int:
    """+ долг растёт (товар, долг вручную, фирма вернула переплату), − уменьшается."""
    return -1 if e["type"] in ("payment", "return") else 1


def to_sum(u: int, cur: str, rate) -> int:
    return int(u) if cur != "USD" else int(round(u * rate / 100))


def shown(u: int, cur: str):
    """Единицы → число для людей: сумы целые, доллары с центами."""
    return int(u) if cur != "USD" else round(u / 100, 2)


def return_entries(conn, shop_id: int, supplier_id: int) -> list:
    """Возвраты фирме для общей истории. amount/usd — часть, ушедшая в счёт
    долга; gross — вся стоимость товара, refund — вернули деньгами."""
    out = []
    for r in conn.execute("""SELECT r.*, (SELECT COUNT(*) FROM supplier_return_lines l WHERE l.return_id=r.id) AS positions
                             FROM supplier_returns r WHERE r.shop_id=? AND r.supplier_id=?""", (shop_id, supplier_id)).fetchall():
        cents = r["amount_usd_cents"]
        out.append({"type": "return", "id": r["id"], "date": r["return_date"], "created_at": r["created_at"],
                    "amount": r["amount"] - r["refund"], "gross": r["amount"], "refund": r["refund"],
                    "amount_usd": (cents - r["refund_usd_cents"]) / 100 if cents is not None else None,
                    "gross_usd": cents / 100 if cents is not None else None,
                    "refund_usd": r["refund_usd_cents"] / 100,
                    "usd_rate": r["usd_rate"], "note": r["note"], "positions": r["positions"],
                    "status": r["status"], "cancel_reason": r["cancel_reason"], "cancelled_at": r["cancelled_at"]})
    return out


# ---------- график оплаты ----------

def _plan_rows(conn, supplier_id: int) -> list:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM supplier_plan WHERE supplier_id=? AND archived_at IS NULL ORDER BY due_date, id", (supplier_id,)).fetchall()]


def _plan_state(rows: list, sup: dict, entries: list, cur: str, rate, balance: int, today: str):
    """Строки графика с тем, что уже закрыто. paid — закрыто оплатами после
    составления графика, rest — осталось (не больше самого долга)."""
    if not rows:
        return None
    after = sup.get("plan_after_id") or 0
    pool = sum(units(e, cur, rate) for e in entries if e["type"] == "payment" and e["id"] > after)
    left = max(0, balance)
    out = []
    for r in rows:
        if r["done"]:
            out.append({"due": r["due_date"], "amount": r["amount"], "paid": r["amount"], "rest": 0, "state": "paid"})
            continue
        paid = min(pool, r["amount"])
        pool -= paid
        rest = min(left, r["amount"] - paid)
        left -= rest
        if not paid and not rest:
            continue   # долг закончился раньше (возврат или оплата вперёд) — строка больше не нужна
        state = "paid" if not rest else "overdue" if r["due_date"] < today else "today" if r["due_date"] == today else "wait"
        out.append({"due": r["due_date"], "amount": paid + rest, "paid": paid, "rest": rest, "state": state})
    return {"rows": out, "unplanned": left}


def debt(shop_id: int, supplier_id: int, pay_days=None, entries=None) -> dict:
    """Долг фирме. Поля balance/overdue/… — в сумах (для общих итогов сети и
    прежних экранов), те же с приставкой cur_ — в валюте долга."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
        sup = dict(row) if row else {}
        if entries is None:
            entries = db._supplier_charges(conn, shop_id, supplier_id)
        plan_rows = _plan_rows(conn, supplier_id)
    entries = db._live(entries)
    cur, rate = ledger(shop_id, sup, entries)
    val = {id(e): units(e, cur, rate) for e in entries}
    charges = sorted([e for e in entries if e["type"] in ("order", "charge") and val[id(e)] > 0],
                     key=lambda e: (e["date"], e["id"]))
    total = {t: sum(val[id(e)] for e in entries if e["type"] == t) for t in ("payment", "return", "refund")}
    charged = sum(val[id(e)] for e in charges)
    balance = charged + total["refund"] - total["payment"] - total["return"]
    today = datetime.now().date()
    # оплата «сразу при приёмке» гасит именно свой заказ, остальные оплаты и
    # возвраты — самые старые долги первыми
    rest_of = {(c["type"], c["id"]): val[id(c)] for c in charges}
    left = -total["refund"]
    for e in entries:
        if e["type"] not in ("payment", "return"):
            continue
        amount, key = val[id(e)], ("order", e.get("order_id"))
        if e["type"] == "payment" and e.get("order_id") and key in rest_of:
            cover = min(rest_of[key], amount)
            rest_of[key] -= cover
            amount -= cover
        left += amount
    overdue, next_due, oldest_overdue = 0, None, None
    for c in charges:
        amount = rest_of[(c["type"], c["id"])]
        cover = min(max(left, 0), amount)
        left -= cover
        rest = amount - cover
        if rest <= 0 or pay_days is None:
            continue
        try:
            due = datetime.strptime(c["date"], "%Y-%m-%d").date() + timedelta(days=int(pay_days))
        except ValueError:
            continue
        if due < today:
            overdue += rest
            oldest_overdue = oldest_overdue or due.isoformat()
        elif next_due is None or due.isoformat() < next_due[0]:
            next_due = (due.isoformat(), rest)
    plan = _plan_state(plan_rows, sup, entries, cur, rate, balance, today.isoformat())
    if plan and any(r["rest"] for r in plan["rows"]):
        late = [r for r in plan["rows"] if r["state"] == "overdue"]
        nxt = next((r for r in plan["rows"] if r["state"] in ("today", "wait")), None)
        overdue = sum(r["rest"] for r in late)
        oldest_overdue = late[0]["due"] if late else None
        next_due = (nxt["due"], nxt["rest"]) if nxt else None
    if plan:
        for r in plan["rows"]:
            for k in ("amount", "paid", "rest"):
                r[k] = shown(r[k], cur)
        plan["unplanned"] = shown(plan["unplanned"], cur)
    s = lambda u: to_sum(u, cur, rate)
    return {"charged": s(charged), "paid": s(total["payment"]), "balance": s(balance), "overdue": s(overdue),
            "oldest_overdue": oldest_overdue,
            "next_due": {"date": next_due[0], "amount": s(next_due[1]), "cur_amount": shown(next_due[1], cur)} if next_due else None,
            "unpriced_orders": sum(1 for e in entries if e["type"] == "order" and e.get("unpriced")),
            "cur": cur, "rate": rate if cur == "USD" else None, "cur_balance": shown(balance, cur),
            "cur_overdue": shown(overdue, cur), "cur_charged": shown(charged, cur),
            "cur_paid": shown(total["payment"], cur), "cur_returned": shown(total["return"], cur),
            "plan": plan}


def _to_units(v, cur: str):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x or x <= 0 or x >= MAX_UNITS:
        return None
    return int(round(x * 100)) if cur == "USD" else int(round(x))


@_serialized
def save_plan(shop_id: int, supplier_id: int, rows) -> dict:
    """Новый график вместо прежнего: [{due, amount}] в валюте долга; пустой —
    убрать. Уже оплаченное по старому графику остаётся в нём отметкой «оплачено»."""
    sup = db.get_supplier(shop_id, supplier_id)
    if not sup:
        return {"ok": False, "error": "not_found"}
    if not isinstance(rows, list) or len(rows) > MAX_PLAN_ROWS:
        return {"ok": False, "error": "bad_request"}
    d = debt(shop_id, supplier_id, sup.get("pay_days"))
    cur = d["cur"]
    clean = []
    for r in rows:
        try:
            day = datetime.strptime(str((r or {}).get("due") or "")[:10], "%Y-%m-%d").date()
        except (ValueError, AttributeError):
            return {"ok": False, "error": "bad_date"}
        u = _to_units(r.get("amount"), cur)
        if u is None or u <= 0:
            return {"ok": False, "error": "bad_amount"}
        if not 2000 <= day.year <= 2100:
            return {"ok": False, "error": "bad_date"}
        clean.append((day.isoformat(), u))
    if clean and d["cur_balance"] <= 0:
        return {"ok": False, "error": "no_debt"}
    done = [(r["due"], _to_units(r["paid"], cur)) for r in (d["plan"] or {}).get("rows", []) if r["paid"] > 0] if clean else []
    with get_conn() as conn:
        last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM supplier_payments WHERE supplier_id=?", (supplier_id,)).fetchone()[0]
        # прежний график не стираем, а убираем в архив: история договорённостей остаётся
        conn.execute("UPDATE supplier_plan SET archived_at=? WHERE supplier_id=? AND archived_at IS NULL", (_now_str(), supplier_id))
        conn.executemany("INSERT INTO supplier_plan (shop_id, supplier_id, due_date, amount, done) VALUES (?, ?, ?, ?, ?)",
                         [(shop_id, supplier_id, x, u, 1) for x, u in done if u] +
                         [(shop_id, supplier_id, x, u, 0) for x, u in clean])
        conn.execute("UPDATE suppliers SET plan_after_id=?, plan_reminded_due=NULL WHERE id=?", (last, supplier_id))
        conn.commit()
    return {"ok": True}


@_serialized
def set_currency(shop_id: int, supplier_id: int, cur) -> dict:
    """Сменить валюту долга фирмы. История не меняется — пересчитывается только
    показ; график переводится по сегодняшнему курсу."""
    cur = str(cur or "").upper()
    if cur not in CURRENCIES:
        return {"ok": False, "error": "bad_request"}
    sup = db.get_supplier(shop_id, supplier_id)
    if not sup:
        return {"ok": False, "error": "not_found"}
    rate = db.shop_usd_rate(shop_id)
    old = sup.get("debt_currency") or "UZS"
    if cur == old:
        return {"ok": True}
    if not rate:
        return {"ok": False, "error": "no_rate"}
    with get_conn() as conn:
        k = 100 / rate if cur == "USD" else rate / 100
        for r in _plan_rows(conn, supplier_id):
            conn.execute("UPDATE supplier_plan SET amount=? WHERE id=?", (max(1, int(round(r["amount"] * k))), r["id"]))
        conn.execute("UPDATE suppliers SET debt_currency=? WHERE id=? AND shop_id=?", (cur, supplier_id, shop_id))
        conn.commit()
    return {"ok": True}


# ---------- возврат товара фирме ----------

def _buy_price(p: dict, cur: str, rate):
    """Цена закупки товара в валюте долга (None — не указана)."""
    if cur == "USD":
        if p.get("purchase_currency") == "USD" and p.get("purchase_usd_cents"):
            return round(p["purchase_usd_cents"] / 100, 2)
        return round(p["purchase_price"] / rate, 2) if p.get("purchase_price") else None
    return p.get("purchase_price") or None


def returnable(shop_id: int, supplier_id: int):
    """Что можно вернуть этой фирме: её товары, которые есть на нашем складе.
    Товар в филиалах сначала перемещают на главный склад."""
    sup = db.get_supplier(shop_id, supplier_id)
    if not sup:
        return None
    d = debt(shop_id, supplier_id, sup.get("pay_days"))
    rate = d["rate"] or db.shop_usd_rate(shop_id)
    items = {i["product_id"]: i for i in db.supplier_stock(shop_id, supplier_id)["items"]}
    out = []
    for p in db.list_products(shop_id):
        i = items.get(p["id"])
        if not i:
            continue
        have = round(max(p.get("stock_qty") or 0, 0), 3)
        if have > 0 or i["branch_qty"] > 0:
            out.append({"id": p["id"], "name": p["name"], "category": p["category"], "unit": p["unit"], "have": have,
                        "branch_qty": i["branch_qty"], "price": _buy_price(p, d["cur"], rate)})
    out.sort(key=lambda x: (x["have"] <= 0, x["name"].upper()))
    return {"items": out, "cur": d["cur"], "rate": rate, "balance": d["cur_balance"]}


@_serialized
def add_return(shop_id: int, supplier_id: int, lines, excess: str = "credit", return_date=None, note=None,
               client_token=None) -> dict:
    """Возврат: [{product_id, qty, price}] — цена в валюте долга. excess —
    что делать, если товара вернули больше, чем должны: 'credit' — фирма
    остаётся должна нам, 'cash' — фирма вернула разницу деньгами."""
    sup = db.get_supplier(shop_id, supplier_id)
    if not sup:
        return {"ok": False, "error": "not_found"}
    if excess not in ("credit", "cash") or not isinstance(lines, list) or not 0 < len(lines) <= 500:
        return {"ok": False, "error": "bad_request"}
    token = _clean_text(client_token, 64)
    day = str(return_date or datetime.now().strftime("%Y-%m-%d"))[:10]
    try:
        d0 = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError:
        return {"ok": False, "error": "bad_date"}
    if d0.year < 2000 or d0 > datetime.now().date() + timedelta(days=1):
        return {"ok": False, "error": "bad_date"}
    want = {}
    for ln in lines:
        try:
            pid, qty, price = int(ln["product_id"]), round(float(ln["qty"]), 3), float(ln["price"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return {"ok": False, "error": "bad_request"}
        if not (0 < qty < 10 ** 7) or not (0 <= price < 10 ** 10) or pid in want:
            return {"ok": False, "error": "bad_request"}
        want[pid] = (qty, price)
    if token:
        with get_conn() as conn:
            dup = conn.execute("SELECT id FROM supplier_returns WHERE shop_id=? AND client_token=?", (shop_id, token)).fetchone()
        if dup:
            return {"ok": True, "id": dup["id"], "duplicate": True}
    d = debt(shop_id, supplier_id, sup.get("pay_days"))
    cur, rate = d["cur"], d["rate"] or db.shop_usd_rate(shop_id)
    store_on = db._store_on_shop(db.get_shop(shop_id) or {})
    actor = db.current_actor()
    with get_conn() as conn:
        try:
            rows, total = [], 0
            for pid, (qty, price) in want.items():
                p = conn.execute("SELECT * FROM products WHERE id=? AND shop_id=? AND supplier_id=? AND is_active=1",
                                 (pid, shop_id, supplier_id)).fetchone()
                if not p:
                    return {"ok": False, "error": "no_product"}
                p = dict(p)
                if qty > (p["stock_qty"] or 0) + 1e-6:
                    return {"ok": False, "error": "not_enough", "name": p["name"], "have": round(p["stock_qty"] or 0, 3)}
                pu = int(round(price * 100)) if cur == "USD" else int(round(price))
                total += int(round(qty * pu))
                main, _ = db._split_head_qty(p, store_on)
                rows.append((p, qty, pu, round(max(0, qty - main), 3) if store_on else 0))
            if total <= 0:
                return {"ok": False, "error": "bad_amount"}
            bal = _to_units(d["cur_balance"], cur) or 0
            refund = max(0, total - bal) if excess == "cash" else 0
            as_sum = lambda u: to_sum(u, cur, rate)
            as_cents = lambda u: u if cur == "USD" else (int(round(u * 100 / rate)) if rate else None)
            rid = conn.execute("""
                INSERT INTO supplier_returns (shop_id, supplier_id, return_date, amount, amount_usd_cents, refund,
                                              refund_usd_cents, usd_rate, note, actor, client_token, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (shop_id, supplier_id, day, as_sum(total), as_cents(total), as_sum(refund), as_cents(refund) or 0, rate,
                  _clean_text(note, 200), actor, token, _now_str())).lastrowid
            for p, qty, pu, from_store in rows:
                conn.execute("""INSERT INTO supplier_return_lines (return_id, product_id, name, unit, qty, from_store, price,
                                                                   price_usd_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                             (rid, p["id"], p["name"], p["unit"], qty, from_store, as_sum(pu), as_cents(pu)))
                _move(conn, shop_id, p, -qty, -from_store, sup["name"], rid, actor)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {"ok": True, "id": rid, "total": shown(total, cur), "refund": shown(refund, cur), "cur": cur}


def _move(conn, shop_id: int, p: dict, qty: float, store: float, sup_name: str, rid: int, actor):
    """Изменить остаток и записать в журнал склада."""
    old = p["stock_qty"] or 0
    new = round(old + qty, 3)
    if abs(new) < 1e-6:
        new = 0
    conn.execute("UPDATE products SET stock_qty=?, shop_qty=MAX(0, COALESCE(shop_qty, 0) + ?) WHERE id=?", (new, store, p["id"]))
    conn.execute("""INSERT INTO stock_adjustments (shop_id, product_id, old_qty, new_qty, reason, adjust_date, actor, kind, ref_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'sup_return', ?)""",
                 (shop_id, p["id"], old, new, sup_name[:200], datetime.now().strftime("%Y-%m-%d"), actor, rid))


def get_return(shop_id: int, supplier_id: int, return_id: int):
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM supplier_returns WHERE id=? AND shop_id=? AND supplier_id=?",
                         (return_id, shop_id, supplier_id)).fetchone()
        if not r:
            return None
        lines = conn.execute("SELECT * FROM supplier_return_lines WHERE return_id=? ORDER BY id", (return_id,)).fetchall()
    return {"id": r["id"], "date": r["return_date"], "status": r["status"], "note": r["note"], "actor": r["actor"],
            "lines": [{"name": x["name"], "unit": x["unit"], "qty": x["qty"], "price": x["price"],
                       "price_usd": x["price_usd_cents"] / 100 if x["price_usd_cents"] is not None else None} for x in lines]}


@_serialized
def cancel_return(shop_id: int, supplier_id: int, return_id: int, reason=None) -> bool:
    """Отменить возврат: товар снова на складе, долг — как был."""
    with get_conn() as conn:
        try:
            cur = conn.execute("""UPDATE supplier_returns SET status='cancelled', cancel_reason=?, cancelled_at=?
                                  WHERE id=? AND shop_id=? AND supplier_id=? AND status='active'""",
                               (_clean_text(reason, 200), _now_str(), return_id, shop_id, supplier_id))
            if not cur.rowcount:
                return False
            name = conn.execute("SELECT name FROM suppliers WHERE id=?", (supplier_id,)).fetchone()["name"]
            for x in conn.execute("SELECT * FROM supplier_return_lines WHERE return_id=?", (return_id,)).fetchall():
                p = conn.execute("SELECT * FROM products WHERE id=?", (x["product_id"],)).fetchone()
                if p:
                    _move(conn, shop_id, dict(p), x["qty"], x["from_store"], name, return_id, db.current_actor())
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return True


# ---------- товар есть, а долг не записан ----------

def opening(shop_id: int, supplier_id: int, product_ids=None):
    """Сколько стоит товар фирмы, который уже лежит у нас и ни разу не
    приходил заказом от неё (про него и спрашиваем «вы ещё должны?»)."""
    sup = db.get_supplier(shop_id, supplier_id)
    if not sup:
        return None
    ids = set(product_ids) if product_ids is not None else None
    with get_conn() as conn:
        came = {r["product_id"] for r in conn.execute("""
            SELECT DISTINCT l.product_id FROM supplier_order_lines l JOIN supplier_orders o ON o.id=l.order_id
            WHERE o.shop_id=? AND o.supplier_id=? AND o.status IN ('received', 'done') AND COALESCE(l.qty_received, 0) > 0
        """, (shop_id, supplier_id)).fetchall()}
    cur, rate = ledger(shop_id, sup)
    prod = {p["id"]: p for p in db.list_products(shop_id)}
    n = total = missing = 0
    for i in db.supplier_stock(shop_id, supplier_id)["items"]:
        if i["total"] <= 0 or i["product_id"] in came or (ids is not None and i["product_id"] not in ids):
            continue
        price = _buy_price(prod[i["product_id"]], cur, rate)
        if price is None:
            missing += 1
            continue
        n += 1
        total += int(round(i["total"] * price * (100 if cur == "USD" else 1)))
    return {"n": n, "amount": shown(total, cur), "cur": cur, "missing": missing}


# ---------- напоминание перед платежом по графику ----------

def upcoming() -> list:
    """Платёж по графику сегодня или завтра, о котором ещё не напоминали."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT s.*, sh.notify_telegram_id, sh.language FROM suppliers s JOIN shops sh ON sh.id = s.shop_id
            WHERE s.is_active=1 AND sh.notify_telegram_id IS NOT NULL AND sh.notify_telegram_id != ''
              AND EXISTS (SELECT 1 FROM supplier_plan p WHERE p.supplier_id=s.id AND p.done=0 AND p.archived_at IS NULL)
        """).fetchall()
    limit = (datetime.now().date() + timedelta(days=1)).isoformat()
    out = []
    for r in rows:
        d = debt(r["shop_id"], r["id"], r["pay_days"])
        nxt = d["next_due"]
        if nxt and nxt["date"] <= limit and r["plan_reminded_due"] != nxt["date"]:
            out.append({**dict(r), "debt": d})
    return out


@_serialized
def mark_upcoming(supplier_id: int, due: str):
    with get_conn() as conn:
        conn.execute("UPDATE suppliers SET plan_reminded_due=? WHERE id=?", (due, supplier_id))
        conn.commit()


def money(v, cur: str) -> str:
    """'$6 000' / '$12.50' / '6 000 000 сум' — для сообщений бота (без единицы у сумов)."""
    if cur == "USD":
        s = f"{v:,.2f}" if abs(v - round(v)) > 0.004 else f"{round(v):,}"
        return "$" + s.replace(",", " ")
    return f"{int(round(v)):,}".replace(",", " ")
