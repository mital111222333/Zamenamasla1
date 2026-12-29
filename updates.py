"""Экран «OilBook обновляется» и список обновлений.

Пока на хостинге меняется версия, сервер 1–3 минуты не отвечает и хостинг сам
показывает «502». Свою страницу он показать не даёт, поэтому её показывает
service worker (static/sw.js): страница /updating заранее лежит в телефоне.

UPDATES — то, что уже РАБОТАЕТ У ВСЕХ точек (функции, включённые только на
тестовом аккаунте, сюда не пишем). Цифры на экране считаются из этого списка,
вручную их не ставим: одна строка — одна новая функция или одно исправление.
"""
import hashlib
import json
import os
from datetime import date

from flask import Response, jsonify

from webapp import app

NEW, FIX = "new", "fix"
UPDATES = [
    # (дата, вид, по-русски, по-узбекски) — свежие сверху
    ("2026-12-29", NEW, "Новый красивый чек с историей машины", "Mashina tarixi bilan yangi chiroyli chek"),
    ("2026-12-29", NEW, "Наклейка в машину 120×80 мм", "Mashinaga yopishtiriladigan stiker 120×80 mm"),
    ("2026-12-29", NEW, "Возврат товара фирме", "Tovarni firmaga qaytarish"),
    ("2026-12-29", NEW, "График оплаты фирме", "Firmaga to'lov jadvali"),
    ("2026-12-29", NEW, "Долг фирме в долларах", "Firmadan qarz dollarda"),
    ("2026-12-29", FIX, "Цена главной точки всегда доходит до филиалов", "Bosh nuqta narxi filiallarga har doim yetib boradi"),
    ("2026-12-26", NEW, "Экран «Цены»: одна цена на всю сеть", "«Narxlar» ekrani: butun tarmoq uchun bitta narx"),
    ("2026-12-26", NEW, "Поднять цены на много товаров сразу", "Ko'p mahsulot narxini birdan ko'tarish"),
    ("2026-12-26", FIX, "Продажа без машины больше не считается машиной", "Mashinasiz savdo endi mashina deb sanalmaydi"),
    ("2026-12-24", FIX, "Погашение долга учитывается в закрытии дня", "Qarz to'lovi kun yopishda hisobga olinadi"),
    ("2026-12-24", FIX, "Правка записи с долгом не завышает кассу", "Qarzli yozuvni tuzatish kassani oshirmaydi"),
    ("2026-12-24", FIX, "Номер русскими и латинскими буквами — одна машина", "Kirill va lotin harfli raqam — bitta mashina"),
    ("2026-12-24", FIX, "Прерванная рассылка продолжается с того же места", "To'xtagan xabarnoma o'sha joyidan davom etadi"),
    ("2026-12-24", FIX, "Главная страница открывается быстрее", "Bosh sahifa tezroq ochiladi"),
    ("2026-12-23", NEW, "Семейный гараж: до 10 машин на один телефон", "Oilaviy garaj: bitta telefonga 10 tagacha mashina"),
    ("2026-12-18", NEW, "Напоминание и по пробегу, и по дате", "Eslatma ham probeg, ham sana bo'yicha"),
    ("2026-12-18", FIX, "«Мой гараж» показывает срок масла АКПП", "«Mening garajim» AKPP moyi muddatini ko'rsatadi"),
    ("2026-12-17", NEW, "Скидка и бонус в продаже без машины", "Mashinasiz savdoda chegirma va bonus"),
    ("2026-12-17", NEW, "Возврат и правка продажи без машины", "Mashinasiz savdoni qaytarish va tuzatish"),
    ("2026-12-12", NEW, "Полный архив данных вам в Telegram", "Barcha ma'lumotlar arxivi Telegramingizga"),
    ("2026-12-11", NEW, "Приёмка товара с кнопкой «Принял»", "«Qabul qildim» tugmasi bilan tovar qabuli"),
    ("2026-12-11", NEW, "Ревизия и списание на складе", "Omborda reviziya va hisobdan chiqarish"),
    ("2026-12-11", NEW, "Карта точек OilBook и отзывы водителей", "OilBook nuqtalari xaritasi va haydovchilar fikri"),
    ("2026-12-11", NEW, "«Сегодня» по каждому филиалу", "Har bir filial bo'yicha «Bugun»"),
    ("2026-12-11", FIX, "Сканер у въезда читает номер один раз", "Kirishdagi skaner raqamni bir marta o'qiydi"),
    ("2026-12-10", NEW, "«Возврат клиентов»: пропавшим пишет сам", "«Mijozlarni qaytarish»: yo'qolganlarga o'zi yozadi"),
    ("2026-12-10", NEW, "Проверка честного пробега", "Haqiqiy probegni tekshirish"),
    ("2026-12-10", NEW, "Бонус клиенту товаром со склада", "Mijozga ombordagi tovardan bonus"),
    ("2026-12-10", NEW, "Печать чека на принтер 80 мм", "80 mm printerda chek chiqarish"),
    ("2026-12-10", FIX, "Цена закупки одна у главной и филиалов", "Xarid narxi bosh nuqta va filiallarda bir xil"),
    ("2026-12-08", NEW, "«Главная» с важными цифрами", "Muhim raqamlar bilan «Bosh sahifa»"),
    ("2026-12-08", NEW, "Замена по шагам", "Almashtirishni qadamma-qadam kiritish"),
    ("2026-12-08", NEW, "Продажа без машины в пару касаний", "Mashinasiz savdo bir necha bosishda"),
]

SUPPORT_TG = "Saidbonur405"
_HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(_HERE, "static", "updating.html"), encoding="utf-8") as _f:
    _TEMPLATE = _f.read()


def _build():
    data = {"items": [{"d": d, "k": k, "ru": ru, "uz": uz} for d, k, ru, uz in UPDATES], "tg": SUPPORT_TG}
    # «</» внутри скрипта закрыло бы тег
    return _TEMPLATE.replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"), 1)


PAGE = _build()
# версия программы: по ней открытая панель понимает, что вышла новая
VERSION = (os.environ.get("RENDER_GIT_COMMIT") or "")[:12] or hashlib.sha1(PAGE.encode()).hexdigest()[:12]
# дописывается в sw.js: сменилась страница — телефон скачает её заново
PAGE_TAG = hashlib.sha1(PAGE.encode()).hexdigest()[:12]


def counts(today=None, days=30):
    """Сколько новых функций и исправлений за последние days дней."""
    today = today or date.today()
    got = {NEW: 0, FIX: 0}
    for d, k, _ru, _uz in UPDATES:
        if 0 <= (today - date.fromisoformat(d)).days <= days:
            got[k] += 1
    return got


@app.route("/updating")
def updating_page():
    return Response(PAGE, mimetype="text/html")


@app.route("/ping")
def ping():
    """Сервер на месте? Без базы и без данных — им пользуется экран обновления."""
    resp = jsonify({"ok": True, "v": VERSION})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.context_processor
def _version_ctx():
    return {"app_version": VERSION}


@app.after_request
def _mark_own_response(resp):
    # по этой метке телефон отличает «ответила программа» от «ответил хостинг, программы нет»
    resp.headers["X-OB"] = "1"
    return resp
