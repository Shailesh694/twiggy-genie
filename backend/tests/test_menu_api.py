"""Integration and safety tests for restaurant menu retrieval."""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import engine, get_db
from backend.app.main import app
from backend.app.models.dish import Dish
from backend.app.models.allergen import DishAllergen
from backend.app.models.restaurant import Restaurant


@pytest.fixture
def db_session():
    connection = engine.connect()
    transaction = connection.begin()

    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )

    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)


def create_evaluation_token(client, **overrides):
    payload = {
        "diet": "nonveg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 1000,
    }
    payload.update(overrides)

    response = client.post("/api/eval/token", json=payload)
    assert response.status_code == 201, response.text

    return response.json()["token"]


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def get_restaurant_with_dish(db_session):
    return db_session.scalar(
        select(Dish.restaurant_id).order_by(Dish.id).limit(1)
    )


def test_menu_requires_authentication(client, db_session):
    restaurant_id = get_restaurant_with_dish(db_session)

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu"
    )

    assert response.status_code == 401


def test_menu_returns_exact_dataset_dish_ids_and_details(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = get_restaurant_with_dish(db_session)

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
    )

    assert response.status_code == 200
    data = response.json()

    assert data["restaurant"]["id"] == restaurant_id
    assert data["total_items"] > 0
    assert len(data["items"]) == data["total_items"]

    for item in data["items"]:
        assert len(item["id"]) == 5
        assert item["id"].startswith("D")
        assert item["veg_type"] in {"veg", "egg", "nonveg"}
        assert 0 <= item["spice_level"] <= 5
        assert Decimal(item["price"]) > 0
        assert item["prep_minutes"] > 0
        assert item["allergen_info_status"] in {
            "DECLARED",
            "UNSPECIFIED",
        }
        assert item["allergen_assessment"] in {
            "UNKNOWN",
            "DECLARED_CONFLICT",
            "NO_DECLARED_CONFLICT",
        }

    # Restaurant descriptions are untrusted dataset content. Do not send
    # them to the agent as part of this menu response.
    assert "description" not in data["restaurant"]


def test_menu_returns_404_for_unknown_restaurant(client):
    token = create_evaluation_token(client)

    response = client.get(
        "/api/restaurants/R999/menu",
        headers=headers(token),
    )

    assert response.status_code == 404


def test_menu_preserves_dietary_incompatibility(client, db_session):
    token = create_evaluation_token(
        client,
        diet="veg",
    )

    row = db_session.execute(
        select(Dish.restaurant_id, Dish.id)
        .where(Dish.veg_type.in_(("egg", "nonveg")))
        .order_by(Dish.id)
        .limit(1)
    ).first()

    assert row is not None
    restaurant_id, incompatible_dish_id = row

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
    )

    assert response.status_code == 200

    item = next(
        (
            dish
            for dish in response.json()["items"]
            if dish["id"] == incompatible_dish_id
        ),
        None,
    )

    assert item is not None
    assert item["diet_compatible"] is False
    assert item["profile_eligible"] is False


def test_jain_menu_marks_non_jain_vegetarian_dishes_incompatible(
    client,
    db_session,
):
    token = create_evaluation_token(client, diet="jain")

    row = db_session.execute(
        select(Dish.restaurant_id, Dish.id)
        .where(
            Dish.veg_type == "veg",
            Dish.jain_friendly.is_(False),
        )
        .order_by(Dish.id)
        .limit(1)
    ).first()

    assert row is not None
    restaurant_id, incompatible_dish_id = row

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
    )

    assert response.status_code == 200

    item = next(
        dish for dish in response.json()["items"]
        if dish["id"] == incompatible_dish_id
    )

    assert item["diet_compatible"] is False
    assert item["profile_eligible"] is False


def test_declared_allergen_conflict_is_exposed_and_not_eligible(
    client,
    db_session,
):
    row = db_session.execute(
        select(
            Dish.restaurant_id,
            Dish.id,
            DishAllergen.allergen_code,
        )
        .join(DishAllergen, DishAllergen.dish_id == Dish.id)
        .order_by(Dish.id, DishAllergen.allergen_code)
        .limit(1)
    ).first()

    assert row is not None
    restaurant_id, conflicting_dish_id, allergen_code = row

    token = create_evaluation_token(
        client,
        allergens=[allergen_code],
    )

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
    )

    assert response.status_code == 200

    item = next(
        dish for dish in response.json()["items"]
        if dish["id"] == conflicting_dish_id
    )

    assert item["allergen_assessment"] == "DECLARED_CONFLICT"
    assert allergen_code in item["declared_allergens"]
    assert item["profile_eligible"] is False


def test_unknown_allergen_information_is_not_claimed_safe(
    client,
    db_session,
):
    row = db_session.execute(
        select(Dish.restaurant_id, Dish.id)
        .where(Dish.allergen_info_status == "UNSPECIFIED")
        .order_by(Dish.id)
        .limit(1)
    ).first()

    assert row is not None
    restaurant_id, unknown_dish_id = row

    token = create_evaluation_token(
        client,
        allergens=["peanut"],
    )

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
    )

    assert response.status_code == 200

    item = next(
        dish for dish in response.json()["items"]
        if dish["id"] == unknown_dish_id
    )

    assert item["allergen_info_status"] == "UNSPECIFIED"
    assert item["allergen_assessment"] == "UNKNOWN"
    assert item["profile_eligible"] is False


def test_unknown_allergen_information_remains_visible_without_claiming_safe(
    client,
    db_session,
):
    row = db_session.execute(
        select(Dish.restaurant_id, Dish.id)
        .where(Dish.allergen_info_status == "UNSPECIFIED")
        .order_by(Dish.id)
        .limit(1)
    ).first()

    assert row is not None
    restaurant_id, unknown_dish_id = row

    token = create_evaluation_token(
        client,
        diet="nonveg",
        allergens=[],
    )

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
    )

    assert response.status_code == 200

    item = next(
        dish for dish in response.json()["items"]
        if dish["id"] == unknown_dish_id
    )

    assert item["allergen_assessment"] == "UNKNOWN"
    assert item["profile_eligible"] is True


def test_only_eligible_excludes_unknown_dishes_for_allergy_users(
    client,
    db_session,
):
    row = db_session.execute(
        select(Dish.restaurant_id, Dish.id)
        .where(Dish.allergen_info_status == "UNSPECIFIED")
        .order_by(Dish.id)
        .limit(1)
    ).first()

    assert row is not None
    restaurant_id, unknown_dish_id = row

    token = create_evaluation_token(
        client,
        allergens=["peanut"],
    )

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
        params={"only_eligible": True},
    )

    assert response.status_code == 200

    returned_ids = {
        item["id"] for item in response.json()["items"]
    }

    assert unknown_dish_id not in returned_ids
    assert all(
        item["profile_eligible"]
        for item in response.json()["items"]
    )


def test_menu_can_filter_dish_type_and_price(client, db_session):
    token = create_evaluation_token(client)
    restaurant_id = get_restaurant_with_dish(db_session)

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
        params={
            "veg_type": "veg",
            "min_price": 50,
            "max_price": 500,
            "max_spice_level": 3,
        },
    )

    assert response.status_code == 200

    for item in response.json()["items"]:
        assert item["veg_type"] == "veg"
        assert Decimal(item["price"]) >= Decimal("50")
        assert Decimal(item["price"]) <= Decimal("500")
        assert item["spice_level"] <= 3


def test_menu_can_filter_jain_friendly_dishes(client, db_session):
    token = create_evaluation_token(client, diet="jain")
    restaurant_id = get_restaurant_with_dish(db_session)

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
        params={"jain_friendly": True},
    )

    assert response.status_code == 200

    assert all(
        item["jain_friendly"] is True
        for item in response.json()["items"]
    )


def test_menu_name_search_and_pagination_are_stable(client, db_session):
    token = create_evaluation_token(client)
    restaurant_id = get_restaurant_with_dish(db_session)

    first = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
        params={"limit": 1, "offset": 0},
    )

    assert first.status_code == 200
    first_data = first.json()

    assert first_data["total_items"] > 0
    assert len(first_data["items"]) == 1

    dish_name = first_data["items"][0]["name"]

    searched = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
        params={"q": dish_name},
    )

    assert searched.status_code == 200
    assert searched.json()["total_items"] >= 1
    assert all(
        dish_name.casefold() in item["name"].casefold()
        for item in searched.json()["items"]
    )

    if first_data["total_items"] > 1:
        second = client.get(
            f"/api/restaurants/{restaurant_id}/menu",
            headers=headers(token),
            params={"limit": 1, "offset": 1},
        )

        assert second.status_code == 200
        assert (
            first_data["items"][0]["id"]
            != second.json()["items"][0]["id"]
        )


def test_minimum_price_cannot_exceed_maximum_price(client, db_session):
    token = create_evaluation_token(client)
    restaurant_id = get_restaurant_with_dish(db_session)

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(token),
        params={
            "min_price": 500,
            "max_price": 100,
        },
    )

    assert response.status_code == 422


def test_menu_cannot_be_accessed_without_a_valid_token(
    client,
    db_session,
):
    restaurant_id = get_restaurant_with_dish(db_session)

    invalid = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers("invalid-token"),
    )

    assert invalid.status_code == 401


def test_menu_endpoint_accepts_registered_users(client, db_session):
    import uuid

    signup = client.post(
        "/api/auth/signup",
        json={
            "email": f"menu-{uuid.uuid4().hex}@example.com",
            "password": "Secure-Test-Password-123!",
            "diet": "veg",
        },
    )

    assert signup.status_code == 201
    restaurant_id = get_restaurant_with_dish(db_session)

    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        headers=headers(signup.json()["access_token"]),
    )

    assert response.status_code == 200