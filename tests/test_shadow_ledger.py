"""«Теневая бухгалтерия»: случайные действия точки (замены, правки, удаления,
долги, расходы, списания, приход) идут в программу, а рядом простая модель
считает то же самое сама. Все экраны обязаны совпасть с моделью до сума."""
import random
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta

import pytest

import database as db

PW = "Shadow#Pass2026x"


def _day(back=0):
    return (datetime.now() - timedelta(days=back)).strftime("%Y-%m-%d")


def _sql(q, *args):
    with sqlite3.connect(db.DB_PATH, timeout=30) as c:
        c.row_factory = sqlite3.Row
        rows = [dict(r) for r in c.execute(q, args).fetchall()]
        c.commit()
        return rows


def _limits_back():
    import webapp
    webapp.app.config.pop("RATELIMIT_ENABLED", None)


class Shop:
    def __init__(self, seed):
        import webapp
        webapp.app.config["TESTING"] = True
        webapp.app.config["RATELIMIT_ENABLED"] = False
        self.rnd = random.Random(seed)
        self.id = db.create_shop(f"shadow{seed}", PW, shop_name="Shadow")["id"]
        _sql("UPDATE shops SET paid_until='2099-01-01', trial=0, warehouse_enabled=1 WHERE id=?", self.id)
        self.c = webapp.app.test_client()
        assert self.c.post("/login", data={"username": f"shadow{seed}", "password": PW}).status_code in (302, 303)
        self.goods, self.stock = {}, {}
        for i, (sell, buy) in enumerate([(50000, 35000), (80000, 61000), (30000, 18000)]):
            r = self.call("/api/products", category="motor_oil", name=f"SH{seed}-{i}", sell_price=sell,
                          purchase_price=buy, initial_stock=500)
            self.goods[(r.get("product") or r)["id"]] = (sell, buy)
        self.stock = {p: 500.0 for p in self.goods}
        self.recs, self.n = {}, 0
        self.expenses, self.writeoffs = defaultdict(int), defaultdict(int)
        self.log = []

    def call(self, url, verb="post", ok=True, **body):
        r = getattr(self.c, verb)(url, json=body)
        data = r.get_json()
        if ok:
            assert r.status_code == 200 and data.get("ok", True), (url, body, data)
        return data

    # ---------- случайный чек ----------
    def bill(self):
        rnd, items = self.rnd, []
        for pid in rnd.sample(list(self.goods), rnd.randint(0, 2)):
            sell, _ = self.goods[pid]
            price, qty = sell + rnd.choice([0, 0, 5000]), rnd.choice([1, 2, 3.5, 4, 4.5])
            items.append({"key": "fluid_0", "name": "Моторное масло", "product_id": pid, "unit_price": price,
                          "qty": qty, "total": int(price * qty)})
        if rnd.random() < .2:
            items.append({"key": "bonus", "name": "Бонус", "bonus": 1, "product_id": rnd.choice(list(self.goods)), "qty": 1})
        if rnd.random() < .2:
            items.append({"key": "filter_1", "name": "Воздушный фильтр", "brand": "AF", "unit_price": 40000,
                          "qty": 1, "total": 40000})
        if rnd.random() < .7 or not items:
            work = rnd.choice([20000, 30000, 55000])
            items.append({"key": "work", "name": "Работа", "unit_price": work, "qty": 1, "total": work})
        gross = sum(i.get("total", 0) for i in items)
        disc = rnd.choice([0, 0, 0, 5000, 10000]) if gross >= 20000 else 0
        return items, gross, disc

    def move(self, items, sign):
        for i in items:
            if i.get("product_id"):
                self.stock[i["product_id"]] += sign * i["qty"]

    # ---------- действия ----------
    def add(self):
        items, gross, disc = self.bill()
        cost, rnd = gross - disc, self.rnd
        debt = rnd.choice([0, 0, cost // 2, cost]) if cost else 0
        card = rnd.choice([0, cost - debt, (cost - debt) // 3])
        cash = cost - debt - card
        self.n += 1
        kw = {"debt_amount": debt, "installment_amount": debt, "interval_days": 30} if debt else {}
        oc = self.call("/api/add", plate=f"01{chr(65 + self.n // 1000)}{self.n % 1000:03d}SH", owner_name=f"К{self.n}",
                       items=items, interval_value=3, discount=disc, cash_amount=cash, card_amount=card, **kw)["oc_id"]
        back = rnd.choice([0, 0, 1, 3])
        if back:
            _sql("UPDATE oil_changes SET change_date=? WHERE id=?", _day(back), oc)
        self.move(items, -1)
        plan = _sql("SELECT id FROM installment_plans WHERE oil_change_id=?", oc)
        assert bool(plan) == bool(debt)
        self.recs[oc] = {"items": items, "disc": disc, "cost": cost, "cash": cash, "card": card, "debt": debt,
                         "day": _day(back), "plan": plan[0]["id"] if plan else None, "pays": [], "off": False}

    def edit(self):
        free = [k for k, r in self.recs.items() if not r["plan"]]
        if not free:
            return
        oc = self.rnd.choice(free)
        rec = self.recs[oc]
        items, gross, disc = self.bill()
        cost = gross - disc
        card = self.rnd.choice([0, cost, cost // 4])
        self.call(f"/api/oil_change/{oc}", "put", items=items, discount=disc, cash_amount=cost - card, card_amount=card,
                  interval_value=3, interval_unit="months", notes="")
        self.move(rec["items"], 1)
        self.move(items, -1)
        rec.update(items=items, disc=disc, cost=cost, cash=cost - card, card=card)

    def delete(self):
        if not self.recs:
            return
        oc = self.rnd.choice(list(self.recs))
        rec = self.recs[oc]
        if rec["pays"] or rec["off"]:   # по долгу уже были деньги — удалять нельзя
            assert self.call(f"/api/oil_change/{oc}", "delete", ok=False)["error"] == "has_debt"
            return
        self.call(f"/api/oil_change/{oc}", "delete")
        self.move(rec["items"], 1)
        del self.recs[oc]

    @staticmethod
    def left(rec):
        return 0 if rec["off"] else rec["debt"] - sum(p[1] for p in rec["pays"])

    def _debtor(self):
        owe = [r for r in self.recs.values() if r["plan"] and self.left(r) > 0]
        return self.rnd.choice(owe) if owe else None

    def pay(self):
        rec = self._debtor()
        if not rec:
            return
        left = self.left(rec)
        assert self.call(f"/api/debts/{rec['plan']}/pay", ok=False, amount=left + 1)["error"] == "overpay"
        amount, method, day = self.rnd.choice([left, max(1, left // 2)]), self.rnd.choice(["cash", "card"]), _day(self.rnd.choice([0, 0, 2]))
        self.call(f"/api/debts/{rec['plan']}/pay", amount=amount, method=method, paid_date=day)
        rec["pays"].append((day, amount, method))

    def cancel_pay(self):
        rec = self.rnd.choice([r for r in self.recs.values() if r["pays"] and not r["off"]] or [None])
        if not rec:
            return
        pid = _sql("SELECT id FROM installment_payments WHERE plan_id=? AND status='active' ORDER BY id DESC LIMIT 1", rec["plan"])[0]["id"]
        self.call(f"/api/debts/{rec['plan']}/payments/{pid}/cancel")
        rec["pays"].pop()

    def debt_off(self):
        rec = self._debtor() if self.rnd.random() < .4 else None
        if rec:
            left = self.left(rec)
            self.call(f"/api/debts/{rec['plan']}/writeoff", reason="other")
            self.writeoffs[_day()] += left
            rec["off"] = True

    def spend(self):
        amount, day = self.rnd.choice([7000, 25000, 110000]), _day(self.rnd.choice([0, 1, 4]))
        self.call("/api/expenses", category="Аренда", name="x", amount=amount, expense_date=day)
        self.expenses[day] += amount

    def spill(self):
        pid, qty = self.rnd.choice(list(self.goods)), self.rnd.choice([1, 2])
        self.call("/api/wh/writeoff", product_id=pid, qty=qty, reason="spill")
        self.stock[pid] -= qty
        self.writeoffs[_day()] += qty * self.goods[pid][1]

    def restock(self):
        pid, qty = self.rnd.choice(list(self.goods)), self.rnd.choice([5, 20])
        self.call(f"/api/products/{pid}/restock", quantity=qty, purchase_price=self.goods[pid][1])
        self.stock[pid] += qty

    # ---------- сверка ----------
    def profit(self, recs):
        goods = services = unpriced = 0.0
        for r in recs:
            g = s = u = 0
            for i in r["items"]:
                total = i.get("total", 0)
                if i.get("product_id"):
                    g += total - i["qty"] * self.goods[i["product_id"]][1]
                elif i["key"] == "work":
                    s += total
                else:
                    u += total
            gross = sum(i.get("total", 0) for i in r["items"])
            du = r["disc"] * u / gross if gross else 0
            rest = r["disc"] - du
            work = min(rest, s)
            goods, services, unpriced = goods + g - (rest - work), services + s - work, unpriced + u - du
        return round(goods), round(services), round(unpriced)

    def check(self):
        why = self.log[-12:]
        for p in self.c.get("/api/products").get_json():
            if p["id"] in self.stock:
                assert p["stock_qty"] == pytest.approx(self.stock[p["id"]]), why
        pays = [p for r in self.recs.values() for p in r["pays"]]
        for back in range(5):
            day = _day(back)
            rs = [r for r in self.recs.values() if r["day"] == day]
            t = db.get_day_details(self.id, day)["totals"]
            want = {"revenue": sum(r["cost"] for r in rs), "cash": sum(r["cash"] for r in rs),
                    "card": sum(r["card"] for r in rs), "count": len(rs),
                    "repaid": sum(p[1] for p in pays if p[0] == day),
                    "repaid_card": sum(p[1] for p in pays if p[0] == day and p[2] == "card"),
                    "expenses": self.expenses[day], "writeoffs": self.writeoffs[day]}
            assert {k: t[k] for k in want} == want, (day, why)
            assert db.day_close_summary(self.id, day)["expected"] == (
                want["cash"] + want["repaid"] - want["repaid_card"] - want["expenses"]), (day, why)
            b = db.get_profit_breakdown(self.id, day, day)
            assert (b["goods_profit"], b["services"], b["unpriced"]) == self.profit(rs), (day, why)
            # каждая продажа целиком разложена: наличные + карта + долг = выручка
            assert want["cash"] + want["card"] + sum(r["debt"] for r in rs) == want["revenue"]
        owed = sum(self.left(r) for r in self.recs.values() if r["plan"])
        assert db.get_debts_overview(self.id)["total_remaining"] == owed, why
        dash = self.c.get("/api/dashboard").get_json()
        assert dash["debt_summary"]["total_remaining"] == owed, why
        assert sum(d["total"] for d in dash["daily_revenue"]) == sum(r["cost"] for r in self.recs.values()), why
        assert db.get_revenue_stats(self.id)["today"]["total"] == sum(
            r["cost"] for r in self.recs.values() if r["day"] == _day()), why


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_screens_match_shadow_ledger(seed, request):
    db.init_db()
    request.addfinalizer(_limits_back)
    shop = Shop(seed)
    acts = ["add"] * 7 + ["edit"] * 3 + ["delete"] * 2 + ["pay"] * 4 + ["cancel_pay", "debt_off", "spend", "spill", "restock"]
    for step in range(150):
        act = shop.rnd.choice(acts)
        shop.log.append(act)
        getattr(shop, act)()
        if step % 10 == 9:
            shop.check()
    assert len(shop.recs) > 20
