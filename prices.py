"""
Цена продажи — одна на всю сеть.

Главная точка меняет цену продажи — тот же товар (тип + название) в филиалах
получает её сразу. Правила:
- sell_own=1 у товара филиала — «своя цена»: главный её не перезаписывает;
- у филиала цена отличалась, но «своей» её никто не называл — это устаревшая
  цена: новая цена главной её заменяет (с 29.12.2026; раньше только спрашивали,
  и клиенты видели, что «цена в филиале не меняется»). Пока главная цену не
  меняла, отличие видно в списке conflicts;
- товар узнаём по типу и названию; если точного совпадения нет, «5W30» и
  «5W-30», кириллическая «М» и латинская «M» — одно и то же (_pairs);
- главная переименовала товар — он переименован и в филиалах (rename);
- филиал сам цену не меняет, пока главный не включит ему переключатель
  shops.branch_can_price;
- каждая смена цены записывается в price_log, последнюю можно вернуть.

Прошлые продажи не меняются: их цена сохранена в самой записи.
Колонки и таблица — в database._migrate_prices (init_db).
"""
from datetime import datetime

import re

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


_LOOKALIKE = str.maketrans("АВЕКМНОРСТХУЁ", "ABEKMHOPCTXYE")


def _loose_key(p) -> tuple:
    """Ключ «на глаз»: без пробелов, дефисов и кавычек, похожие буквы — одна.
    Точки, запятые, дроби и плюсы остаются: 3.5 L и 35 L — разные товары."""
    name = (p["name"] or "").upper().translate(_LOOKALIKE)
    return p["category"], p.get("unit"), re.sub(r"[\s\-–—_'\"«»`ʻʼ‘’]+", "", name)


def _pairs(head: list, rows: list) -> dict:
    """Товар филиала → тот же товар главной: {id товара филиала: строка главной}.
    Сначала точное совпадение, потом «на глаз» — только если пара однозначна."""
    exact = {db._norm_product_key(p): p for p in head}
    out, left = {}, {}
    for d in rows:
        h = exact.get(db._norm_product_key(d))
        if h:
            out[d["id"]] = h
        else:
            left.setdefault(_loose_key(d), []).append(d)
    if left:
        used = {h["id"] for h in out.values()}
        loose = {}
        for p in head:
            loose.setdefault(_loose_key(p), []).append(p)
        for k, ds in left.items():
            hs = loose.get(k) or []
            if len(ds) == 1 and len(hs) == 1 and hs[0]["id"] not in used:
                out[ds[0]["id"]] = hs[0]
    return out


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
    out = {"ok": True, "batch": None, "updated": 0, "branch_rows": 0, "conflicts": [], "kept": 0}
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
                touched = {}
                for p in head:
                    if p["id"] not in want:
                        continue
                    new = touched[p["id"]] = want[p["id"]]
                    head_pids.append(p["id"])
                    if batch.write(p, new):
                        out["updated"] += 1
                # две строки с одним названием у главной: в пару берём ту, что меняют
                ordered = sorted(head, key=lambda p: p["id"] in want)
                for rows in branches.values():
                    pair = _pairs(ordered, rows)
                    for d in rows:
                        h = pair.get(d["id"])
                        # всё, что не названо «своей ценой», идёт за главной
                        if h and h["id"] in touched and not d.get("sell_own") and d["id"] not in want \
                                and batch.write(d, touched[h["id"]]):
                            out["branch_rows"] += 1
            for b, rows in branches.items():
                if by_branch and b != by_shop_id:
                    continue
                pair = _pairs(head, rows)
                for d in rows:
                    if d["id"] not in want:
                        continue
                    h = pair.get(d["id"])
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
        out["kept"] = kept(head_id, head_pids)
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
        head = [p for p in _products(conn, head_id) if p.get("sell_price") is not None]
        for b in ([shop_id] if is_br else _branch_ids(conn, head_id)):
            rows = _products(conn, b)
            pair = _pairs(head, rows)
            for d in rows:
                h = pair.get(d["id"])
                if not h or d.get("sell_price") == h["sell_price"]:
                    continue
                if d.get("sell_price") is None or (d["id"] in new_ids and not shop.get("branch_can_price")):
                    conn.execute("UPDATE products SET sell_price=?, sell_own=0 WHERE id=?", (h["sell_price"], d["id"]))
                    n += 1
                elif d["id"] in new_ids:
                    conn.execute("UPDATE products SET sell_own=1 WHERE id=?", (d["id"],))
        conn.commit()
    return n


def kept(head_id: int, head_pids) -> int:
    """Сколько товаров филиалов остались при «своей цене», отличной от главной."""
    ids = set(head_pids)
    n = 0
    with get_conn() as conn:
        head = _products(conn, head_id)
        for b in _branch_ids(conn, head_id):
            rows = _products(conn, b)
            pair = _pairs(head, rows)
            n += sum(1 for d in rows if d.get("sell_own") and d["id"] in pair and pair[d["id"]]["id"] in ids
                     and d.get("sell_price") != pair[d["id"]].get("sell_price"))
    return n


@_serialized
def rename(head_id: int, old: dict, new_name: str) -> int:
    """Главная переименовала товар — тот же товар в филиалах получает новое
    название, иначе цены (продажи и закупки) перестали бы до него доходить.
    Если в филиале уже есть товар с новым названием, ничего не трогаем."""
    shop = db.get_shop(head_id)
    if not shop or _is_branch(shop):
        return 0
    n, new_key = 0, db._norm_product_key({"category": old["category"], "name": new_name})
    with get_conn() as conn:
        head = [dict(p, name=old["name"]) if p["id"] == old["id"] else p for p in _products(conn, head_id)]
        for b in _branch_ids(conn, head_id):
            rows = _products(conn, b)
            pair = _pairs(head, rows)
            same = [d for d in rows if d["id"] in pair and pair[d["id"]]["id"] == old["id"]]
            busy = any(db._norm_product_key(d) == new_key and d not in same for d in rows)
            if len(same) == 1 and not busy:
                conn.execute("UPDATE products SET name=? WHERE id=?", (new_name, same[0]["id"]))
                n += 1
        conn.commit()
    return n


def conflicts(head_id: int, head_pids=None) -> list:
    """Филиалы, где цена отличается от главной, а «своей» её никто не назвал:
    владелец решает — выровнять или оставить."""
    ids = set(head_pids) if head_pids is not None else None
    out = []
    names = {s["id"]: s["name"] for s in db.network_shops(head_id)}
    with get_conn() as conn:
        head = _products(conn, head_id)
        for b in _branch_ids(conn, head_id):
            rows = _products(conn, b)
            pair = _pairs(head, rows)
            for d in rows:
                h = pair.get(d["id"])
                if h and h.get("sell_price") is not None and (ids is None or h["id"] in ids) and not d.get("sell_own") and d.get("sell_price") is not None \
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
            head = [p for p in _products(conn, head_id) if p.get("sell_price") is not None]
            batch = _Batch(conn, head_id, "align")
            for b in _branch_ids(conn, head_id):
                rows = _products(conn, b)
                pair = _pairs(head, rows)
                for d in rows:
                    h = pair.get(d["id"]) if d["id"] in ids else None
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
        for b in db.get_branches(shop_id):
            items = rows(b["id"], buy=True)
            pair = _pairs(out["products"], items)
            for r in items:
                h = pair.get(r["id"])
                r["head_id"] = h["id"] if h else None
            out["branches"].append({"id": b["id"], "name": b.get("shop_name") or b["username"],
                                    "can_price": bool(b.get("branch_can_price")), "products": items})
        out["conflicts"] = conflicts(shop_id)
    out["history"] = history(shop_id)
    return out
