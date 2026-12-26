"""
Цена продажи — одна на всю сеть.

Главная точка меняет цену продажи — тот же товар (тип + название) в филиалах
получает её сразу. Правила:
- sell_own=1 у товара филиала — «своя цена»: главный её не перезаписывает;
- у филиала цена уже отличалась (с прежних времён) и никто не решил, своя
  она или просто устарела, — не трогаем, а спрашиваем владельца (conflicts);
- филиал сам цену не меняет, пока главный не включит ему переключатель
  shops.branch_can_price;
- каждая смена цены записывается в price_log, последнюю можно вернуть.

Прошлые продажи не меняются: их цена сохранена в самой записи.
Колонки и таблица — в database._migrate_prices (init_db).
"""
from datetime import datetime

import database as db
from database import _serialized, get_conn

MAX_PRICE = 10 ** 9
HISTORY_DAYS = 90


def migrate(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "sell_own" not in cols:
        conn.execute("ALTER TABLE products ADD COLUMN sell_own INTEGER NOT NULL DEFAULT 0")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(shops)").fetchall()}
    if "branch_can_price" not in cols:
        conn.execute("ALTER TABLE shops ADD COLUMN branch_can_price INTEGER NOT NULL DEFAULT 0")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS price_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch TEXT NOT NULL,
        by_shop_id INTEGER NOT NULL,
        shop_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        old_price INTEGER,
        new_price INTEGER,
        old_own INTEGER NOT NULL DEFAULT 0,
        source TEXT,
        actor TEXT,
        created_at TEXT NOT NULL,
        undone INTEGER NOT NULL DEFAULT 0
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_price_log_by ON price_log(by_shop_id, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_price_log_batch ON price_log(batch)")
    conn.commit()


def _is_branch(shop) -> bool:
    return bool(shop and shop.get("role") == "branch" and shop.get("parent_shop_id"))


def head_of(shop_id: int) -> int:
    shop = db.get_shop(shop_id) or {}
    return shop["parent_shop_id"] if _is_branch(shop) else shop_id


def may_edit(shop_id: int) -> bool:
    """Может ли точка сама менять цены продажи: главная и самостоятельная —
    всегда, филиал — только если главный включил переключатель."""
    shop = db.get_shop(shop_id)
    return bool(shop) and (not _is_branch(shop) or bool(shop.get("branch_can_price")))


def _products(conn, shop_id: int) -> list:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM products WHERE shop_id=? AND is_active=1", (shop_id,)).fetchall()]


def _branch_ids(conn, head_id: int) -> list:
    return [r["id"] for r in conn.execute(
        "SELECT id FROM shops WHERE parent_shop_id=? AND role='branch' ORDER BY id", (head_id,)).fetchall()]


class _Batch:
    """Одна операция смены цен: пишет цену и строку истории."""

    def __init__(self, conn, by_shop_id: int, source: str):
        now = datetime.now()
        self.conn, self.by, self.source = conn, by_shop_id, source
        self.id = f"{by_shop_id}-{now.strftime('%y%m%d%H%M%S%f')}"
        self.at = now.strftime("%Y-%m-%d %H:%M:%S")
        self.n = 0

    def write(self, row: dict, price: int, own: int = 0) -> bool:
        old, old_own = row.get("sell_price"), int(row.get("sell_own") or 0)
        if old == price and old_own == own:
            return False
        self.conn.execute("UPDATE products SET sell_price=?, sell_own=? WHERE id=?", (price, own, row["id"]))
        row["sell_price"], row["sell_own"] = price, own
        if old == price:
            return False
        self.conn.execute("""INSERT INTO price_log (batch, by_shop_id, shop_id, product_id, old_price, new_price,
                                                    old_own, source, actor, created_at)
                             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                          (self.id, self.by, row["shop_id"], row["id"], old, price, old_own, self.source,
                           db.current_actor(), self.at))
        self.n += 1
        return True


def _clean(items) -> dict:
    out = {}
    for it in items or []:
        try:
            pid, price = (it["product_id"], it["sell_price"]) if isinstance(it, dict) else it
            pid, price = int(pid), int(round(float(price)))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if 0 <= price <= MAX_PRICE:
            out[pid] = price
    return out


@_serialized
def change(by_shop_id: int, items, source: str = "edit") -> dict:
    """Меняет цены продажи. items — [(product_id, цена)] или [{product_id,
    sell_price}] товаров этой точки, а для главной — и её филиалов. Цена
    главной уходит в филиалы, цена, поставленная именно филиалу и не равная
    цене главной, становится «своей ценой» филиала. Всё одной транзакцией."""
    want = _clean(items)
    out = {"ok": True, "batch": None, "updated": 0, "branch_rows": 0, "conflicts": []}
    if not want:
        return out
    shop = db.get_shop(by_shop_id)
    if not shop:
        return out
    by_branch = _is_branch(shop)
    head_id = shop["parent_shop_id"] if by_branch else by_shop_id
    head_pids = []
    with get_conn() as conn:
        try:
            head = _products(conn, head_id)
            branches = {b: _products(conn, b) for b in _branch_ids(conn, head_id)}
            batch = _Batch(conn, by_shop_id, source)
            if not by_branch:
                maps = {b: {db._norm_product_key(p): p for p in rows} for b, rows in branches.items()}
                for p in head:
                    if p["id"] not in want:
                        continue
                    old, new = p.get("sell_price"), want[p["id"]]
                    head_pids.append(p["id"])
                    if batch.write(p, new):
                        out["updated"] += 1
                    key = db._norm_product_key(p)
                    for b, m in maps.items():
                        d = m.get(key)
                        # цена филиала пуста или совпадала с прежней ценой главной — идёт за ней
                        if d and not d.get("sell_own") and d.get("sell_price") in (None, old) \
                                and d["id"] not in want and batch.write(d, new):
                            out["branch_rows"] += 1
            head_by_key = {db._norm_product_key(p): p for p in head}
            for b, rows in branches.items():
                if by_branch and b != by_shop_id:
                    continue
                for d in rows:
                    if d["id"] not in want:
                        continue
                    h = head_by_key.get(db._norm_product_key(d))
                    own = int(bool(h and h.get("sell_price") is not None and h["sell_price"] != want[d["id"]]))
                    if batch.write(d, want[d["id"]], own):
                        out["updated"] += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    if batch.n:
        out["batch"] = batch.id
    if head_pids:
        out["conflicts"] = conflicts(head_id, head_pids)
    return out


@_serialized
def fill(shop_id: int, new_ids=()) -> int:
    """Тот же товар появился в филиале (завели, скопировали, переместили,
    загрузили из Excel): пустую цену берём у главной. new_ids — только что
    заведённые товары: у них цена главной ставится всегда, если филиалу не
    разрешены свои цены. Для главной — заполняет пустые цены её филиалов."""
    shop = db.get_shop(shop_id)
    if not shop:
        return 0
    is_br = _is_branch(shop)
    head_id = shop["parent_shop_id"] if is_br else shop_id
    new_ids, n = set(new_ids or ()), 0
    with get_conn() as conn:
        head = {db._norm_product_key(p): p for p in _products(conn, head_id) if p.get("sell_price") is not None}
        for b in ([shop_id] if is_br else _branch_ids(conn, head_id)):
            for d in _products(conn, b):
                h = head.get(db._norm_product_key(d))
                if not h or d.get("sell_price") == h["sell_price"]:
                    continue
                if d.get("sell_price") is None or (d["id"] in new_ids and not shop.get("branch_can_price")):
                    conn.execute("UPDATE products SET sell_price=?, sell_own=0 WHERE id=?", (h["sell_price"], d["id"]))
                    n += 1
                elif d["id"] in new_ids:
                    conn.execute("UPDATE products SET sell_own=1 WHERE id=?", (d["id"],))
        conn.commit()
    return n


def conflicts(head_id: int, head_pids=None) -> list:
    """Филиалы, где цена отличается от главной, а «своей» её никто не назвал:
    владелец решает — выровнять или оставить."""
    ids = set(head_pids) if head_pids is not None else None
    out = []
    names = {s["id"]: s["name"] for s in db.network_shops(head_id)}
    with get_conn() as conn:
        head = {db._norm_product_key(p): p for p in _products(conn, head_id)
                if p.get("sell_price") is not None and (ids is None or p["id"] in ids)}
        for b in _branch_ids(conn, head_id):
            for d in _products(conn, b):
                h = head.get(db._norm_product_key(d))
                if h and not d.get("sell_own") and d.get("sell_price") is not None \
                        and d["sell_price"] != h["sell_price"]:
                    out.append({"head_product_id": h["id"], "product_id": d["id"], "shop_id": b,
                                "shop_name": names.get(b) or "", "name": h["name"], "category": h["category"],
                                "unit": h["unit"], "head_price": h["sell_price"], "price": d["sell_price"]})
    out.sort(key=lambda x: (x["name"].upper(), x["shop_name"]))
    return out


@_serialized
def resolve(head_id: int, branch_pids, own: bool) -> dict:
    """own=False — поставить цену главной; own=True — оставить свою цену
    филиала и больше не спрашивать."""
    try:
        ids = {int(i) for i in branch_pids or []}
    except (TypeError, ValueError):
        ids = set()
    n = 0
    with get_conn() as conn:
        try:
            head = {db._norm_product_key(p): p for p in _products(conn, head_id) if p.get("sell_price") is not None}
            batch = _Batch(conn, head_id, "align")
            for b in _branch_ids(conn, head_id):
                for d in _products(conn, b):
                    h = head.get(db._norm_product_key(d)) if d["id"] in ids else None
                    if not h:
                        continue
                    if own:
                        if d.get("sell_price") != h["sell_price"]:
                            conn.execute("UPDATE products SET sell_own=1 WHERE id=?", (d["id"],))
                            n += 1
                    else:
                        batch.write(d, h["sell_price"], 0)
                        n += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {"ok": True, "n": n, "batch": batch.id if batch.n else None}


def set_branch_permission(head_id: int, branch_id: int, on: bool) -> bool:
    if not db.is_branch_of(branch_id, head_id):
        return False
    with get_conn() as conn:
        conn.execute("UPDATE shops SET branch_can_price=? WHERE id=?", (int(bool(on)), branch_id))
        conn.commit()
    return True


def history(shop_id: int, limit: int = 15) -> list:
    """Последние смены цен, сделанные этой точкой: кто, когда, было → стало."""
    with get_conn() as conn:
        heads = conn.execute("""SELECT batch, MAX(id) AS mid FROM price_log
                                WHERE by_shop_id=? AND created_at >= datetime('now', 'localtime', ?)
                                GROUP BY batch ORDER BY mid DESC LIMIT ?""",
                             (shop_id, f"-{HISTORY_DAYS} days", limit)).fetchall()
        out = []
        for h in heads:
            rows = conn.execute("""
                SELECT l.*, p.name, p.sell_price AS now_price, p.is_active, COALESCE(s.shop_name, s.username) AS shop_name
                FROM price_log l LEFT JOIN products p ON p.id=l.product_id LEFT JOIN shops s ON s.id=l.shop_id
                WHERE l.batch=? ORDER BY l.id""", (h["batch"],)).fetchall()
            lines = {}
            for r in rows:   # один товар во всех точках — одна строка истории
                k = ((r["name"] or "").upper(), r["old_price"], r["new_price"])
                ln = lines.setdefault(k, {"name": r["name"] or "—", "old": r["old_price"], "new": r["new_price"],
                                          "shops": []})
                if r["shop_name"] not in ln["shops"]:
                    ln["shops"].append(r["shop_name"])
            undone = all(r["undone"] for r in rows)
            out.append({"batch": h["batch"], "at": rows[0]["created_at"], "actor": rows[0]["actor"],
                        "source": rows[0]["source"], "lines": list(lines.values()), "undone": undone,
                        "can_undo": not undone and any(
                            r["is_active"] and r["now_price"] == r["new_price"] and not r["undone"] for r in rows)})
    return out


@_serialized
def undo(shop_id: int, batch: str) -> dict:
    """Вернуть цены, как были до операции. Товар, цену которого с тех пор
    поменяли ещё раз, не трогаем."""
    n = skipped = 0
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM price_log WHERE batch=? AND by_shop_id=? AND undone=0 ORDER BY id DESC",
                            (str(batch), shop_id)).fetchall()
        if not rows:
            return {"ok": False, "error": "not_found"}
        for r in rows:
            p = conn.execute("SELECT sell_price, is_active FROM products WHERE id=?", (r["product_id"],)).fetchone()
            if p and p["is_active"] and p["sell_price"] == r["new_price"]:
                conn.execute("UPDATE products SET sell_price=?, sell_own=? WHERE id=?",
                             (r["old_price"], r["old_own"], r["product_id"]))
                n += 1
            else:
                skipped += 1
        conn.execute("UPDATE price_log SET undone=1 WHERE batch=? AND by_shop_id=?", (str(batch), shop_id))
        conn.commit()
    return {"ok": True, "n": n, "skipped": skipped}


def screen(shop_id: int) -> dict:
    """Всё для экрана «Цены». Главной — закупка и цены филиалов; филиалу —
    только свои цены продажи, без закупки."""
    shop = db.get_shop(shop_id)
    is_br = _is_branch(shop)
    out = {"ok": True, "can_edit": may_edit(shop_id), "is_branch": is_br, "branches": [], "conflicts": []}

    def rows(sid, buy):
        items = []
        for p in db.list_products(sid):
            r = {"id": p["id"], "name": p["name"], "category": p["category"], "unit": p["unit"],
                 "dir": p.get("dir") or "", "stock": round(p.get("stock_qty") or 0, 2),
                 "sell": p.get("sell_price"), "own": int(p.get("sell_own") or 0)}
            if buy:
                r["buy"] = p.get("purchase_price")
            items.append(r)
        return items

    out["products"] = rows(shop_id, buy=not is_br)
    if not is_br:
        keys = {db._norm_key(p["category"], p["name"]): p for p in out["products"]}
        for b in db.get_branches(shop_id):
            items = rows(b["id"], buy=True)
            for r in items:
                h = keys.get(db._norm_key(r["category"], r["name"]))
                r["head_id"] = h["id"] if h else None
            out["branches"].append({"id": b["id"], "name": b.get("shop_name") or b["username"],
                                    "can_price": bool(b.get("branch_can_price")), "products": items})
        out["conflicts"] = conflicts(shop_id)
    out["history"] = history(shop_id)
    return out
