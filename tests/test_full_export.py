"""Полный архив данных («Экспорт» → «Скачать всё») и авто-отправка в Telegram:
состав архива, права (главный / филиал / сотрудник), отсутствие паролей и
закупок у филиала, совпадение цифр со статистикой, «не слать без изменений»."""
import asyncio
import io
import json
import zipfile
from datetime import date

import pytest
from openpyxl import load_workbook

import database as db
import demo_seed
import full_export as fx

PW = "Zx9-full-export-1"


@pytest.fixture(scope="module")
def net():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    head = db.create_shop("fx_head", PW, "FX Head")
    hid = head["id"] if isinstance(head, dict) else head
    br = db.create_branch_shop(hid, "fx_branch", PW, "FX Branch")
    for sid in (hid, br["id"]):
        with db.get_conn() as c:   # demo_seed заполняет только пробные точки
            c.execute("UPDATE shops SET is_demo=1 WHERE id=?", (sid,))
            c.commit()
        demo_seed.seed(sid, days=60, clients=25)
    with db.get_conn() as c:
        c.execute("UPDATE shops SET is_demo=0, notify_telegram_id='777001' WHERE id=?", (hid,))
        c.execute("UPDATE shops SET is_demo=0 WHERE id=?", (br["id"],))
        c.commit()
    emp = db.create_shop_employee(hid, "fx_emp", PW, "Master")
    return {"webapp": webapp, "hid": hid, "bid": br["id"], "emp": emp}


def _client(net, sid, employee=False):
    webapp = net["webapp"]
    c = webapp.app.test_client()
    shop = db.get_shop(sid)
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["is_employee"] = shop["id"], shop["role"], employee
        s["username"] = "fx_emp" if employee else shop["username"]
        if employee:
            emp = db.get_active_employee("fx_emp", sid)
            s["pwf"] = webapp._pw_fingerprint(emp.get("password_hash"))
        else:
            s["pwf"] = webapp._pw_fingerprint(shop.get("password_hash"))
    return c


def _open(raw):
    z = zipfile.ZipFile(io.BytesIO(raw))
    xname = next(n for n in z.namelist() if n.endswith(".xlsx"))
    wb = load_workbook(io.BytesIO(z.read(xname)), read_only=True)
    return z, wb, json.loads(z.read("data.json"))


def test_head_download_has_everything_for_network(net):
    r = _client(net, net["hid"]).get("/api/full_export")
    assert r.status_code == 200 and r.mimetype == "application/zip"
    assert "attachment" in r.headers["Content-Disposition"]
    z, wb, data = _open(r.data)
    titles = wb.sheetnames
    for t in ("Сводка", "Клиенты", "Машины", "Замены", "Позиции", "Склад", "Движения склада", "Поставщики",
              "Долги", "Расходы", "Касса и зарплаты", "Статистика по месяцам", "Товары (продажи)"):
        assert t in titles
    # в архиве главного — и филиал
    assert set(data["network_ids"]) == {net["hid"], net["bid"]}
    shops_in_changes = {row[0] for row in wb["Замены"].iter_rows(min_row=2, values_only=True)}
    assert {"FX Head", "FX Branch"} <= shops_in_changes
    raw = z.read("data.json").decode()
    for secret in ("password_hash", "password_plain", "link_token", "passport_token", "anpr_token"):
        assert f'"{secret}"' not in raw
    assert "cost_price" in raw and '"purchase_price"' in raw   # главный видит закупки
    assert len(r.data) < 2 * 1024 * 1024


def test_branch_gets_only_own_data_without_costs(net):
    r = _client(net, net["bid"]).get("/api/full_export")
    assert r.status_code == 200
    z, wb, data = _open(r.data)
    assert data["network_ids"] == [net["bid"]] and data["costs_hidden"] is True
    raw = z.read("data.json").decode()
    for hidden in ("cost_price", "purchase_price", "purchase_usd_cents", '"suppliers"', '"supplier_payments"'):
        assert hidden not in raw
    assert "Поставщики" not in wb.sheetnames
    head_row = next(wb["Склад"].iter_rows(max_row=1, values_only=True))
    assert "Закупка" not in head_row and "Стоимость (закупка)" not in head_row
    stats_head = next(wb["Статистика по месяцам"].iter_rows(max_row=1, values_only=True))
    assert "Чистая прибыль" not in stats_head
    assert "Прибыль" not in next(wb["Позиции"].iter_rows(max_row=1, values_only=True))


def test_employee_has_no_access(net):
    c = _client(net, net["hid"], employee=True)
    assert c.get("/api/full_export").status_code == 403
    assert c.get("/api/full_export/settings").status_code == 403
    assert c.post("/api/full_export/send", json={}).status_code == 403


def test_monthly_stats_match_reports(net):
    shop = db.get_shop(net["hid"])
    arch = fx.build_archive(shop, lang="ru")
    _z, wb, _d = _open(arch["bytes"])
    rows = list(wb["Статистика по месяцам"].iter_rows(min_row=2, values_only=True))
    ym = date.today().strftime("%Y-%m")
    mine = next(r for r in rows if r[0] == ym and r[1] == "FX Head")
    ref = db.get_revenue_range(net["hid"], f"{ym}-01", f"{ym}-31")
    assert mine[2] == ref["count"] and mine[3] == ref["sales"] and mine[4] == ref["total"]
    assert mine[5] == ref["cash"] and mine[6] == ref["card"]
    pb = db.get_profit_breakdown(net["hid"], f"{ym}-01", f"{ym}-31")
    assert mine[10] == pb["goods_profit"] and mine[11] == pb["services"]


def test_settings_and_freq(net):
    c = _client(net, net["hid"])
    d = c.get("/api/full_export/settings").get_json()
    assert d["ok"] and d["freq"] == "daily" and d["tg"] is True and d["network"] is True
    assert c.post("/api/full_export/settings", json={"freq": "weekly"}).get_json()["freq"] == "weekly"
    assert c.post("/api/full_export/settings", json={"freq": "hourly"}).status_code == 400
    assert db.get_shop(net["hid"])["backup_freq"] == "weekly"
    b = _client(net, net["bid"])
    assert b.get("/api/full_export/settings").get_json()["branch"] is True
    assert b.post("/api/full_export/settings", json={"freq": "off"}).status_code == 403
    c.post("/api/full_export/settings", json={"freq": "daily"})


def test_send_now_goes_to_owner_chat(net, monkeypatch):
    import full_export_routes
    calls = []
    monkeypatch.setattr(full_export_routes, "_tg_api", lambda m, d, f=None: calls.append((m, d, f)) or {"ok": 1})
    full_export_routes._last_send.clear()
    c = _client(net, net["hid"])
    r = c.post("/api/full_export/send", json={})
    assert r.get_json()["ok"] is True
    assert calls[0][0] == "sendDocument" and calls[0][1]["chat_id"] == "777001"
    fname, body, mime = calls[0][2]["document"]
    assert fname.endswith(".zip") and mime == "application/zip" and body[:2] == b"PK"
    assert c.post("/api/full_export/send", json={}).status_code == 429   # не чаще раза в минуту
    assert db.get_shop(net["hid"])["backup_sent_at"]


class _Bot:
    def __init__(self):
        self.docs = []

    async def send_document(self, **kw):
        self.docs.append(kw)

    async def send_message(self, **kw):
        pass


class _Ctx:
    def __init__(self, kind):
        self.bot = _Bot()
        self.job = type("J", (), {"data": kind})()


def test_nightly_job_sends_once_and_skips_unchanged(net, monkeypatch):
    import bot
    _real_sleep = asyncio.sleep
    monkeypatch.setattr(bot.asyncio, "sleep", lambda *_: _real_sleep(0))

    class _DT(bot.datetime):
        @classmethod
        def now(cls, tz=None):
            return bot.datetime(2026, 12, 15, 3, 0, tzinfo=tz)   # вторник
    monkeypatch.setattr(bot, "datetime", _DT)
    with db.get_conn() as c:
        c.execute("UPDATE shops SET backup_hash=NULL WHERE id=?", (net["hid"],))
        c.commit()
    ctx = _Ctx("daily")
    asyncio.run(bot.send_full_archives(ctx))
    mine = [d for d in ctx.bot.docs if d["chat_id"] == 777001]
    assert len(mine) == 1 and mine[0]["disable_notification"] is True
    assert mine[0]["filename"].endswith(".zip")
    # данные не менялись — второй раз не шлём
    ctx2 = _Ctx("daily")
    asyncio.run(bot.send_full_archives(ctx2))
    assert not [d for d in ctx2.bot.docs if d["chat_id"] == 777001]
    # во вторник еженедельная задача молчит
    ctx3 = _Ctx("weekly")
    asyncio.run(bot.send_full_archives(ctx3))
    assert not ctx3.bot.docs


def test_weekly_on_monday_with_sound_and_off(net, monkeypatch):
    import bot
    _real_sleep = asyncio.sleep
    monkeypatch.setattr(bot.asyncio, "sleep", lambda *_: _real_sleep(0))

    class _DT(bot.datetime):
        @classmethod
        def now(cls, tz=None):
            return bot.datetime(2026, 12, 14, 9, 30, tzinfo=tz)   # понедельник
    monkeypatch.setattr(bot, "datetime", _DT)
    with db.get_conn() as c:
        c.execute("UPDATE shops SET backup_hash=NULL WHERE id=?", (net["hid"],))
        c.commit()
    ctx = _Ctx("daily")          # в понедельник ночная тихая не шлётся
    asyncio.run(bot.send_full_archives(ctx))
    assert not [d for d in ctx.bot.docs if d["chat_id"] == 777001]
    ctx = _Ctx("weekly")
    asyncio.run(bot.send_full_archives(ctx))
    mine = [d for d in ctx.bot.docs if d["chat_id"] == 777001]
    assert len(mine) == 1 and mine[0]["disable_notification"] is False
    assert "7" in mine[0]["caption"]
    fx.set_freq(net["hid"], "off")
    assert net["hid"] not in [s["id"] for s in fx.due_shops("weekly")]
    fx.set_freq(net["hid"], "daily")
    # филиалы и пробные точки сами архив не получают (архив сети — у главного)
    ids = [s["id"] for s in fx.due_shops("daily")]
    assert net["bid"] not in ids


def test_uzbek_archive(net):
    arch = fx.build_archive(db.get_shop(net["hid"]), lang="uz")
    _z, wb, _d = _open(arch["bytes"])
    assert "Mijozlar" in wb.sheetnames and "Ombor" in wb.sheetnames
