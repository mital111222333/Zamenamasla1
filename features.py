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
        # пока владелец не переключит в админке: виден только пробным точкам
        "default": "beta",
    },
}
MODES = ("off", "beta", "all")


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
