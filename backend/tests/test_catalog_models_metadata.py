from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Numeric, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import configure_mappers
from sqlalchemy.schema import CreateTable

import backend.app.models
from backend.app.database.base import Base
from backend.app.models import (
    AllergenCatalog,
    AllergenInfoStatus,
    Dish,
    DishAllergen,
    Restaurant,
    SeedMeta,
    SUPPORTED_ALLERGEN_CODES,
    VegType,
)


EXPECTED_TABLES = {
    "restaurants",
    "dishes",
    "allergen_catalog",
    "dish_allergens",
    "seed_meta",
}


def get_checks(table):
    return {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }


def test_all_five_tables_are_registered():
    assert EXPECTED_TABLES.issubset(Base.metadata.tables.keys())


def test_all_orm_relationships_configure():
    configure_mappers()

    assert Restaurant.dishes.property.back_populates == "restaurant"
    assert Dish.allergen_links.property.back_populates == "dish"
    assert DishAllergen.allergen.property.back_populates == "dish_links"


def test_restaurant_model_preserves_source_fields():
    table = Base.metadata.tables["restaurants"]

    expected = {
        "id", "name", "city", "cuisine", "description",
        "lat", "lng", "rating", "open_hours", "is_open",
        "price_band",
    }

    assert set(table.columns.keys()) == expected
    assert list(table.primary_key.columns.keys()) == ["id"]


def test_restaurant_constraints_are_registered():
    checks = get_checks(Base.metadata.tables["restaurants"])

    assert "ck_restaurants_id_format" in checks
    assert "ck_restaurants_lat_range" in checks
    assert "ck_restaurants_lng_range" in checks
    assert checks["ck_restaurants_price_band_range"] == (
        "price_band BETWEEN 1 AND 4"
    )


def test_dish_foreign_key_references_restaurants():
    table = Base.metadata.tables["dishes"]

    foreign_keys = [
        constraint
        for constraint in table.constraints
        if isinstance(constraint, ForeignKeyConstraint)
    ]

    assert len(foreign_keys) == 1
    assert foreign_keys[0].name == "fk_dishes_restaurant_id_restaurants"
    assert foreign_keys[0].ondelete == "RESTRICT"
    assert foreign_keys[0].elements[0].target_fullname == "restaurants.id"


def test_dish_names_are_not_unique():
    table = Base.metadata.tables["dishes"]

    assert not any(
        isinstance(constraint, UniqueConstraint)
        for constraint in table.constraints
    )

    assert list(table.primary_key.columns.keys()) == ["id"]


def test_dish_diet_and_spice_constraints():
    checks = get_checks(Base.metadata.tables["dishes"])

    assert set(item.value for item in VegType) == {
        "veg", "egg", "nonveg"
    }

    assert checks["ck_dishes_jain_implies_veg"] == (
        "NOT jain_friendly OR veg_type = 'veg'"
    )

    assert checks["ck_dishes_spice_level_range"] == (
        "spice_level BETWEEN 0 AND 5"
    )


def test_dish_price_uses_exact_decimal_storage():
    column = Base.metadata.tables["dishes"].c.price

    assert isinstance(column.type, Numeric)
    assert column.type.precision == 10
    assert column.type.scale == 2
    assert column.type.asdecimal is True
    assert column.type.python_type is Decimal


def test_allergen_catalog_contains_exactly_seven_codes():
    assert SUPPORTED_ALLERGEN_CODES == (
        "dairy",
        "egg",
        "gluten",
        "peanut",
        "shellfish",
        "soy",
        "tree_nut",
    )


def test_dish_allergen_uses_composite_primary_key():
    table = Base.metadata.tables["dish_allergens"]

    assert list(table.primary_key.columns.keys()) == [
        "dish_id",
        "allergen_code",
    ]


def test_missing_allergen_information_is_not_allergen_free():
    dish = Dish(
        id="D0001",
        allergen_info_status=AllergenInfoStatus.UNSPECIFIED,
    )

    assert dish.declared_allergen_codes == []
    assert dish.allergen_info_status == "UNSPECIFIED"


def test_seed_metadata_contains_hashes_and_counts():
    table = Base.metadata.tables["seed_meta"]

    expected = {
        "id",
        "dataset_id",
        "restaurants_json_sha256",
        "dishes_json_sha256",
        "intents_json_sha256",
        "restaurant_count",
        "dish_count",
        "dish_allergen_count",
        "intent_count",
        "imported_at",
    }

    assert set(table.columns.keys()) == expected
    assert any(
    isinstance(constraint, UniqueConstraint)
    and [column.name for column in constraint.columns] == ["dataset_id"]
    for constraint in table.constraints
    )


def test_all_tables_compile_for_postgresql():
    for table in Base.metadata.sorted_tables:
        compiled = str(
            CreateTable(table).compile(
                dialect=postgresql.dialect()
            )
        )

        assert "CREATE TABLE" in compiled
