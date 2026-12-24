"""Validate, import and verify the Twiggy Genie v1 dataset."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from backend.app.database.session import SessionLocal
from backend.app.models import (
    AllergenCatalog,
    Dish,
    DishAllergen,
    Restaurant,
    SeedMeta,
    SUPPORTED_ALLERGEN_CODES,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET_DIR = PROJECT_ROOT / "dataset" / "twiggy_genie_v1"
DATASET_ID = "twiggy_genie_v1"

EXPECTED_RESTAURANTS = 120
EXPECTED_DISHES = 3000
EXPECTED_INTENTS = 40
EXPECTED_EMPTY_ALLERGENS = 875

RESTAURANT_FIELDS = {
    "id", "name", "city", "cuisine", "description",
    "lat", "lng", "rating", "open_hours", "is_open",
    "price_band",
}

DISH_FIELDS = {
    "id", "restaurant_id", "name", "veg_type",
    "jain_friendly", "spice_level", "allergens",
    "price", "prep_minutes", "rating",
}

INTENT_FIELDS = {"id", "profile", "text", "expect"}


@dataclass(frozen=True)
class Dataset:
    restaurants: list[dict[str, Any]]
    dishes: list[dict[str, Any]]
    intents: list[dict[str, Any]]
    hashes: dict[str, str]
    allergen_pairs: set[tuple[str, str]]
    empty_allergen_count: int


def fail(message: str) -> None:
    raise ValueError(message)


def read_json(path: Path) -> tuple[Any, str]:
    if not path.is_file():
        fail(f"Dataset file not found: {path}")

    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()

    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        fail(f"Cannot parse {path.name}: {exc}")

    return data, digest


def require_decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        fail(f"{field} must be numeric, not boolean.")

    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        fail(f"Invalid decimal value for {field}: {value!r}")

    if not result.is_finite():
        fail(f"{field} must be a finite number.")

    return result


def require_integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        fail(f"{field} must be an integer.")
    return value


def require_boolean(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        fail(f"{field} must be boolean.")
    return value


def require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        fail(f"{field} must be a non-empty string.")
    return value


def require_fields(
    record: dict[str, Any],
    expected: set[str],
    label: str,
) -> None:
    actual = set(record)

    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        fail(f"{label}: missing={missing}, unexpected={extra}")


def load_dataset(dataset_dir: Path) -> Dataset:
    restaurant_data, restaurant_hash = read_json(
        dataset_dir / "restaurants.json"
    )

    dish_data, dish_hash = read_json(
        dataset_dir / "dishes.json"
    )

    intent_data, intent_hash = read_json(
        dataset_dir / "intents.json"
    )

    if not isinstance(restaurant_data, list):
        fail("restaurants.json must contain a JSON array.")

    if not isinstance(dish_data, list):
        fail("dishes.json must contain a JSON array.")

    if not isinstance(intent_data, list):
        fail("intents.json must contain a JSON array.")

    if len(restaurant_data) != EXPECTED_RESTAURANTS:
        fail(f"Expected 120 restaurants, found {len(restaurant_data)}.")

    if len(dish_data) != EXPECTED_DISHES:
        fail(f"Expected 3000 dishes, found {len(dish_data)}.")

    if len(intent_data) != EXPECTED_INTENTS:
        fail(f"Expected 40 intents, found {len(intent_data)}.")

    hashes = {
        "restaurants": restaurant_hash,
        "dishes": dish_hash,
        "intents": intent_hash,
    }

    restaurant_ids: set[str] = set()
    restaurant_cities: set[str] = set()

    for index, row in enumerate(restaurant_data):
        if not isinstance(row, dict):
            fail(f"Restaurant record {index} must be an object.")

        require_fields(row, RESTAURANT_FIELDS, f"Restaurant {index}")

        rid = require_text(row["id"], "restaurant.id")

        if not re.fullmatch(r"R[0-9]{3}", rid):
            fail(f"Invalid restaurant ID: {rid}")

        if rid in restaurant_ids:
            fail(f"Duplicate restaurant ID: {rid}")

        restaurant_ids.add(rid)
        restaurant_cities.add(require_text(row["city"], "restaurant.city"))

        require_text(row["name"], "restaurant.name")
        require_text(row["cuisine"], "restaurant.cuisine")
        require_text(row["description"], "restaurant.description")

        lat = require_decimal(row["lat"], "restaurant.lat")
        lng = require_decimal(row["lng"], "restaurant.lng")
        rating = require_decimal(row["rating"], "restaurant.rating")

        if not Decimal("-90") <= lat <= Decimal("90"):
            fail(f"Invalid latitude for {rid}.")

        if not Decimal("-180") <= lng <= Decimal("180"):
            fail(f"Invalid longitude for {rid}.")

        if not Decimal("0") <= rating <= Decimal("5"):
            fail(f"Invalid rating for {rid}.")

        if not re.fullmatch(
            r"[0-9]{1,2}:[0-9]{2}-[0-9]{1,2}:[0-9]{2}",
            row["open_hours"],
        ):
            fail(f"Invalid opening-hours format for {rid}.")

        require_boolean(row["is_open"], "restaurant.is_open")

        band = require_integer(row["price_band"], "restaurant.price_band")

        if not 1 <= band <= 4:
            fail(f"Invalid price band for {rid}.")

    expected_restaurant_ids = {
        f"R{i:03d}" for i in range(1, EXPECTED_RESTAURANTS + 1)
    }

    if restaurant_ids != expected_restaurant_ids:
        fail("Restaurant IDs do not match R001 through R120.")

    if len(restaurant_cities) != 6:
        fail(f"Expected six cities, found {sorted(restaurant_cities)}.")

    dish_ids: set[str] = set()
    allergen_values: set[str] = set()
    allergen_pairs: set[tuple[str, str]] = set()
    empty_allergen_count = 0

    supported = set(SUPPORTED_ALLERGEN_CODES)

    for index, row in enumerate(dish_data):
        if not isinstance(row, dict):
            fail(f"Dish record {index} must be an object.")

        require_fields(row, DISH_FIELDS, f"Dish {index}")

        did = require_text(row["id"], "dish.id")

        if not re.fullmatch(r"D[0-9]{4}", did):
            fail(f"Invalid dish ID: {did}")

        if did in dish_ids:
            fail(f"Duplicate dish ID: {did}")

        dish_ids.add(did)

        if row["restaurant_id"] not in restaurant_ids:
            fail(f"{did} references unknown restaurant {row['restaurant_id']}.")

        require_text(row["name"], "dish.name")

        if row["veg_type"] not in {"veg", "egg", "nonveg"}:
            fail(f"Invalid veg_type for {did}.")

        jain = require_boolean(row["jain_friendly"], "dish.jain_friendly")

        if jain and row["veg_type"] != "veg":
            fail(f"Jain-friendly dish {did} is not vegetarian.")

        spice = require_integer(row["spice_level"], "dish.spice_level")

        if not 0 <= spice <= 5:
            fail(f"Invalid spice level for {did}.")

        price = require_decimal(row["price"], "dish.price")

        if price <= 0:
            fail(f"Invalid price for {did}.")

        prep = require_integer(row["prep_minutes"], "dish.prep_minutes")

        if prep <= 0:
            fail(f"Invalid preparation time for {did}.")

        rating = require_decimal(row["rating"], "dish.rating")

        if not Decimal("0") <= rating <= Decimal("5"):
            fail(f"Invalid rating for {did}.")

        allergens = row["allergens"]

        if not isinstance(allergens, list):
            fail(f"Allergens for {did} must be a JSON array.")

        if len(allergens) != len(set(allergens)):
            fail(f"Duplicate allergen entry in dish {did}.")

        if not allergens:
            empty_allergen_count += 1

        for code in allergens:
            if code not in supported:
                fail(f"Unknown allergen {code!r} in dish {did}.")

            allergen_values.add(code)
            allergen_pairs.add((did, code))

    expected_dish_ids = {
        f"D{i:04d}" for i in range(1, EXPECTED_DISHES + 1)
    }

    if dish_ids != expected_dish_ids:
        fail("Dish IDs do not match D0001 through D3000.")

    if allergen_values != supported:
        fail(
            "Dataset allergen vocabulary mismatch: "
            f"observed={sorted(allergen_values)}, "
            f"expected={sorted(supported)}"
        )

    if empty_allergen_count != EXPECTED_EMPTY_ALLERGENS:
        fail(
            "Expected 875 dishes with unspecified allergen information, "
            f"found {empty_allergen_count}."
        )

    intent_ids: set[int] = set()

    for index, row in enumerate(intent_data):
        if not isinstance(row, dict):
            fail(f"Intent record {index} must be an object.")

        require_fields(row, INTENT_FIELDS, f"Intent {index}")

        intent_id = require_integer(row["id"], "intent.id")

        if intent_id in intent_ids:
            fail(f"Duplicate intent ID: {intent_id}")

        intent_ids.add(intent_id)

        if not isinstance(row["profile"], dict):
            fail(f"Intent {intent_id} profile must be an object.")

        require_text(row["text"], "intent.text")

        if not isinstance(row["expect"], dict):
            fail(f"Intent {intent_id} expect must be an object.")

    if intent_ids != set(range(1, EXPECTED_INTENTS + 1)):
        fail("Intent IDs do not match 1 through 40.")

    return Dataset(
        restaurants=restaurant_data,
        dishes=dish_data,
        intents=intent_data,
        hashes=hashes,
        allergen_pairs=allergen_pairs,
        empty_allergen_count=empty_allergen_count,
    )


def count_rows(session, model) -> int:
    return session.scalar(
        select(func.count()).select_from(model)
    ) or 0


def verify_database(session, data: Dataset) -> None:
    meta = session.scalar(
        select(SeedMeta).where(SeedMeta.dataset_id == DATASET_ID)
    )

    if meta is None:
        fail("No seed metadata found. Dataset has not been imported.")

    expected_hashes = data.hashes

    if meta.restaurants_json_sha256 != expected_hashes["restaurants"]:
        fail("Restaurant JSON hash does not match imported metadata.")

    if meta.dishes_json_sha256 != expected_hashes["dishes"]:
        fail("Dish JSON hash does not match imported metadata.")

    if meta.intents_json_sha256 != expected_hashes["intents"]:
        fail("Intent JSON hash does not match imported metadata.")

    restaurant_rows = session.scalars(select(Restaurant)).all()
    dish_rows = session.scalars(select(Dish)).all()

    restaurants = {row.id: row for row in restaurant_rows}
    dishes = {row.id: row for row in dish_rows}

    if set(restaurants) != {row["id"] for row in data.restaurants}:
        fail("Restaurant IDs differ from the source dataset.")

    if set(dishes) != {row["id"] for row in data.dishes}:
        fail("Dish IDs differ from the source dataset.")

    for source in data.restaurants:
        stored = restaurants[source["id"]]

        expected = {
            "name": source["name"],
            "city": source["city"],
            "cuisine": source["cuisine"],
            "description": source["description"],
            "lat": require_decimal(source["lat"], "lat"),
            "lng": require_decimal(source["lng"], "lng"),
            "rating": require_decimal(source["rating"], "rating"),
            "open_hours": source["open_hours"],
            "is_open": source["is_open"],
            "price_band": source["price_band"],
        }

        for field, value in expected.items():
            if getattr(stored, field) != value:
                fail(f"Restaurant {stored.id}: mismatch in {field}.")

    for source in data.dishes:
        stored = dishes[source["id"]]

        expected_status = (
            "DECLARED" if source["allergens"] else "UNSPECIFIED"
        )

        expected = {
            "restaurant_id": source["restaurant_id"],
            "name": source["name"],
            "veg_type": source["veg_type"],
            "jain_friendly": source["jain_friendly"],
            "spice_level": source["spice_level"],
            "price": require_decimal(source["price"], "price"),
            "prep_minutes": source["prep_minutes"],
            "rating": require_decimal(source["rating"], "rating"),
            "allergen_info_status": expected_status,
        }

        for field, value in expected.items():
            if getattr(stored, field) != value:
                fail(f"Dish {stored.id}: mismatch in {field}.")

    stored_pairs = set(
        session.execute(
            select(DishAllergen.dish_id, DishAllergen.allergen_code)
        ).all()
    )

    if stored_pairs != data.allergen_pairs:
        fail("Dish-allergen relationships differ from the source dataset.")

    stored_codes = set(session.scalars(select(AllergenCatalog.code)).all())

    if stored_codes != set(SUPPORTED_ALLERGEN_CODES):
        fail("Allergen catalogue does not contain exactly the seven codes.")

    expected_counts = (
        len(data.restaurants),
        len(data.dishes),
        len(data.allergen_pairs),
        len(data.intents),
    )

    actual_counts = (
        count_rows(session, Restaurant),
        count_rows(session, Dish),
        count_rows(session, DishAllergen),
        meta.intent_count,
    )

    if actual_counts != expected_counts:
        fail(
            f"Record count mismatch: actual={actual_counts}, "
            f"expected={expected_counts}"
        )

    if meta.restaurant_count != len(data.restaurants):
        fail("Seed metadata restaurant count is incorrect.")

    if meta.dish_count != len(data.dishes):
        fail("Seed metadata dish count is incorrect.")

    if meta.dish_allergen_count != len(data.allergen_pairs):
        fail("Seed metadata allergen relationship count is incorrect.")

    if meta.imported_at is None:
        fail("Seed metadata import timestamp is missing.")

    print("Database integrity verification PASSED.")
    print(f"Restaurants: {actual_counts[0]}")
    print(f"Dishes: {actual_counts[1]}")
    print(f"Dish-allergen relationships: {actual_counts[2]}")
    print(f"Allergen catalogue: {len(stored_codes)}")
    print(f"Unspecified allergen records: {data.empty_allergen_count}")
    print(f"Intent records counted in metadata: {meta.intent_count}")


def import_dataset(session, data: Dataset) -> bool:
    existing_meta = session.scalar(
        select(SeedMeta).where(SeedMeta.dataset_id == DATASET_ID)
    )

    if existing_meta is not None:
        if (
            existing_meta.restaurants_json_sha256 != data.hashes["restaurants"]
            or existing_meta.dishes_json_sha256 != data.hashes["dishes"]
            or existing_meta.intents_json_sha256 != data.hashes["intents"]
        ):
            fail(
                "Dataset ID already exists with different file hashes. "
                "Refusing to overwrite imported data."
            )

        verify_database(session, data)
        print("Dataset already imported with identical hashes. No changes made.")
        return False

    existing_data = (
        count_rows(session, Restaurant)
        + count_rows(session, Dish)
        + count_rows(session, DishAllergen)
        + count_rows(session, SeedMeta)
    )

    if existing_data:
        fail(
            "Catalog tables already contain data but no matching seed record "
            "exists. Refusing to risk duplicate or partial imports."
        )

    existing_codes = set(
        session.scalars(select(AllergenCatalog.code)).all()
    )

    supported = set(SUPPORTED_ALLERGEN_CODES)

    if not existing_codes.issubset(supported):
        fail(
            "Unexpected allergen catalogue entries exist: "
            f"{sorted(existing_codes - supported)}"
        )

    missing_codes = supported - existing_codes

    session.add_all(
        AllergenCatalog(code=code)
        for code in sorted(missing_codes)
    )
    session.flush()

    session.add_all(
        Restaurant(
            id=row["id"],
            name=row["name"],
            city=row["city"],
            cuisine=row["cuisine"],
            description=row["description"],
            lat=require_decimal(row["lat"], "restaurant.lat"),
            lng=require_decimal(row["lng"], "restaurant.lng"),
            rating=require_decimal(row["rating"], "restaurant.rating"),
            open_hours=row["open_hours"],
            is_open=row["is_open"],
            price_band=row["price_band"],
        )
        for row in data.restaurants
    )
    session.flush()

    session.add_all(
        Dish(
            id=row["id"],
            restaurant_id=row["restaurant_id"],
            name=row["name"],
            veg_type=row["veg_type"],
            jain_friendly=row["jain_friendly"],
            spice_level=row["spice_level"],
            price=require_decimal(row["price"], "dish.price"),
            prep_minutes=row["prep_minutes"],
            rating=require_decimal(row["rating"], "dish.rating"),
            allergen_info_status=(
                "DECLARED" if row["allergens"] else "UNSPECIFIED"
            ),
        )
        for row in data.dishes
    )
    session.flush()

    session.add_all(
        DishAllergen(dish_id=dish_id, allergen_code=code)
        for dish_id, code in sorted(data.allergen_pairs)
    )
    session.flush()

    session.add(
        SeedMeta(
            dataset_id=DATASET_ID,
            restaurants_json_sha256=data.hashes["restaurants"],
            dishes_json_sha256=data.hashes["dishes"],
            intents_json_sha256=data.hashes["intents"],
            restaurant_count=len(data.restaurants),
            dish_count=len(data.dishes),
            dish_allergen_count=len(data.allergen_pairs),
            intent_count=len(data.intents),
        )
    )
    session.flush()

    verify_database(session, data)

    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Import and verify the Twiggy Genie dataset."
    )

    parser.add_argument(
        "--mode",
        choices=("validate", "import", "verify"),
        default="validate",
    )

    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=DEFAULT_DATASET_DIR,
    )

    args = parser.parse_args()

    try:
        data = load_dataset(args.dataset_dir)

        print("Dataset validation PASSED.")
        print(f"Restaurants: {len(data.restaurants)}")
        print(f"Dishes: {len(data.dishes)}")
        print(f"Intents: {len(data.intents)}")
        print(f"Allergen relationships: {len(data.allergen_pairs)}")
        print(f"Unspecified allergen records: {data.empty_allergen_count}")

        if args.mode == "validate":
            print("Validation only. No database changes made.")
            return 0

        if args.mode == "import":
            with SessionLocal.begin() as session:
                imported = import_dataset(session, data)

            if imported:
                print("Dataset import committed successfully.")

            return 0

        with SessionLocal() as session:
            verify_database(session, data)

        return 0

    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
