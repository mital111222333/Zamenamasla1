"""
Бета-тест новых функций OilBook.

Каждая новая функция получает переключатель в админке с тремя положениями:
  off  — выключена у всех (откат одним нажатием, без перезагрузки сайта);
  beta — только у пробных точек (отмечены «бета» в админке; филиалы — по главной);
  all  — у всех точек.

Пример в коде:  features.enabled("design_a3d", shop)
"""
import database as db

FEATURES = {
    "design_a3d": {
        "title": "Новый дизайн iOS 27 «Стекло»",
        "desc": "Стеклянные карточки, Главная, плавающая нижняя панель, спокойная палитра, 3D-объекты и плавная анимация.",
        # 08.12: владелец выбрал доработать нынешний дизайн — «Стекло» выключено
        # (вернуть можно одной кнопкой в админке)
        "default": "off",
    },
    "home_widgets": {
        "title": "Вкладка «Главная» с виджетами",
        "desc": "Первая вкладка: выручка за 7 дней и крупные плитки — база, кому пора, очередь, долги, склад, отчёты. Нажатие ведёт в раздел.",
        "default": "all",
    },
    "start_tips": {
        "title": "Подсказки «С чего начать» для новых точек",
        "desc": "При первом входе в новый аккаунт сверху появляется уведомление: 5 коротких шагов на узбекском, как пользоваться OilBook. Исчезает после «Tushunarli»; снова открыть — в «Yordam».",
        "default": "all",
    },
    "add_steps": {
        "title": "Новая запись по шагам",
        "desc": "Замена масла на телефоне в 3 шага: машина и клиент → услуги и товары → оплата. Кнопки «Назад» и «Далее» всегда под пальцем.",
        "default": "all",
    },
    "freq_in_search": {
        "title": "Частые товары — внутри поиска",
        "desc": "В окне выбора масла, АКПП, фильтров и товаров список «Часто берут» убран с главного экрана окна и показывается, когда нажимаешь на поиск. На экране остаются только товары со склада.",
        "default": "beta",
    },
    "camera_exe": {
        "title": "Камера для табло одним файлом + инструкция UZ",
        "desc": "В «Моя точка» → «Табло у входа»: кнопка «Скачать OilBookCamera.exe» (без Python) и пошаговая инструкция с картинками на узбекском. Старый .zip остаётся ссылкой.",
        "default": "all",
    },
    "camera_v2": {
        "title": "Камера у въезда v2: издалека, на ходу, без ошибок",
        "desc": "Новая OilBookCamera.exe: номер находится издалека (≈2× дальше) и читается, пока машина ещё въезжает (~1 с), по нескольким кадрам. Сервер сверяет номер с базой точки и исправляет одну спорную букву (O↔0, B↔8). Поиск камеры в сети, подбор адреса для Hikvision / HiLook / Dahua и др., окно «Проверить камеру».",
        "default": "all",
    },
    "receipt_print": {
        "title": "Печать чека на принтер 80 мм (чек + талон)",
        "desc": "Кнопка «Печать чека» после сохранения замены и после продажи без машины. Чек на ленту 80 мм (Xprinter и др.), снизу отрывной талон «Следующая замена» с QR на бот. Нефискальный: закупки и прибыль не печатаются.",
        "default": "all",
    },
}
MODES = ("off", "beta", "all")


_MIGRATIONS = (
    # (метка, ключ, режим): выполняется один раз за жизнь базы
    ("_mig_a3d_off_20261208", "design_a3d", "off"),
    # 08.12: владелец проверил на пробной точке и одобрил — новый интерфейс всем точкам
    # (данные не меняются: это только переключатели; откат — кнопкой в админке)
    ("_mig_home_all_20261208", "home_widgets", "all"),
    ("_mig_steps_all_20261208", "add_steps", "all"),
    ("_mig_tips_all_20261208", "start_tips", "all"),
    # 10.12: владелец одобрил — программа камеры одним файлом и инструкция UZ всем точкам
    ("_mig_camera_exe_all_20261210", "camera_exe", "all"),
    # 10.12: владелец попросил включить печать чека сразу всем точкам
    ("_mig_receipt_all_20261210", "receipt_print", "all"),
    # 10.12: владелец попросил камеру v2 сразу всем точкам (откат — кнопкой в админке)
    ("_mig_camera_v2_all_20261210", "camera_v2", "all"),
)


def migrate():
    """Разовые переключения при запуске (не повторяются: метка в той же таблице)."""
    saved = db.get_feature_modes()
    for mark, key, mode in _MIGRATIONS:
        if mark in saved:
            continue
        db.set_feature_mode(key, mode)
        db.set_feature_mode(mark, "done")


def modes() -> dict:
    saved = db.get_feature_modes()
    return {k: (saved.get(k) if saved.get(k) in MODES else v.get("default", "off")) for k, v in FEATURES.items()}


def shop_is_beta(shop: dict) -> bool:
    if not shop:
        return False
    if shop.get("role") == "branch" and shop.get("parent_shop_id"):
        head = db.get_shop(shop["parent_shop_id"]) or {}
        return bool(head.get("is_beta"))
    return bool(shop.get("is_beta"))


def enabled(key: str, shop: dict, _modes: dict = None) -> bool:
    m = (_modes or modes()).get(key, "off")
    if m == "all":
        return True
    if m == "beta":
        return shop_is_beta(shop)
    return False


def for_shop(shop: dict) -> dict:
    """Все переключатели сразу для одной точки: {"design_a3d": True, ...}."""
    ms = modes()
    return {k: enabled(k, shop, ms) for k in FEATURES}
