"""Подбор карточки масла по марке и модели: не подставлять чужую машину."""
import pytest

import webapp


def _models(brand, model):
    return [m["model"] for m in webapp.match_car_specs(brand, model)]


@pytest.mark.parametrize("brand, model", [
    ("Kia", "Carnival"),            # «niva» внутри слова
    ("Ford", "Mustang"),            # «tang»
    ("Volkswagen", "Transporter"),  # «porter»
    ("", "Carnival"), ("Другое", "Mustang"), ("", "Transporter"),
    ("JAC", "J7"), ("Audi", "A7"), ("Mazda", "3"),
    ("Land Rover", "Range Rover"),
])
def test_no_foreign_card(brand, model):
    assert _models(brand, model) == []


@pytest.mark.parametrize("brand, model, first", [
    ("КамАЗ", "K5", "KamAZ"), ("Kia", "K5", "Kia K5"), ("", "K5", "Kia K5"),
    ("Sinotruk", "A7", "SINOTRUK HOWO"),
    ("Toyota", "Land Cruiser Prado", "Toyota Prado"),
    ("Toyota", "Land Cruiser 200", "Toyota Land Cruiser 200"),
    ("Hyundai", "Sonata", "Kia K5 / Hyundai Sonata"),
    ("Skoda", "Rapid", "Volkswagen Polo / Skoda Rapid"),
    ("Chevrolet", "Damas", "Damas"), ("Ravon", "R4", "Cobalt"),
    ("Chery", "Dashing", "Jetour"),  # VIN Jetour определяется как Chery
    ("Chevrolet", "кобальт", "Cobalt"), ("Chevrolet", "Cob", "Cobalt"),
    ("Chevrolet", "Nexia3", "Nexia 3"), ("", "Cobalt", "Cobalt"),
])
def test_right_card_first(brand, model, first):
    assert _models(brand, model)[0].startswith(first)


@pytest.mark.parametrize("brand, model", [("BYD", "Han"), ("Kia", "Rio"), ("MAN", "CLA")])
def test_single_card_without_foreign_options(brand, model):
    assert len(_models(brand, model)) == 1


def test_cards_in_list_never_belong_to_other_brand():
    for brand, models in webapp.CAR_MODELS.items():
        for model in models:
            for card in webapp.match_car_specs(brand, model):
                assert webapp._spec_brand_ok(webapp._spec_norm(brand), card), (brand, model, card["model"])
