"""Order preview, pricing and confirmation capability tests."""

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import engine, get_db
from backend.app.main import app
from backend.app.models.cart import Cart, CartStatus
from backend.app.models.dish import Dish
from backend.app.models.orders import (
    ConfirmationStatus,
    OrderConfirmation,
)
from backend.app.models.restaurant import Restaurant
from backend.app.models.identity import ApiToken, User, UserProfile
from backend.app.services.auth import hash_access_token
from backend.app.models.identity import User, UserProfile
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


def headers(token):
    return {"Authorization": f"Bearer {token}"}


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


def prepare_open_restaurant(db_session):
    restaurant = db_session.scalar(
        select(Restaurant).order_by(Restaurant.id)
    )
    assert restaurant is not None

    # Make the fixture independent of the current time and dataset flag.
    restaurant.is_open = True
    restaurant.open_hours = "00:00-23:59"
    db_session.flush()

    return restaurant


def find_dish(db_session, restaurant_id):
    dish = db_session.scalar(
        select(Dish)
        .where(Dish.restaurant_id == restaurant_id)
        .order_by(Dish.id)
        .limit(1)
    )
    assert dish is not None
    return dish


def add_cart_item(client, token, restaurant_id, dish_id, quantity=1):
    return client.post(
        f"/api/restaurants/{restaurant_id}/cart/items",
        headers=headers(token),
        json={
            "dish_id": dish_id,
            "quantity": quantity,
        },
    )


def request_preview(client, token, restaurant_id, payload=None):
    return client.post(
        f"/api/restaurants/{restaurant_id}/orders/preview",
        headers=headers(token),
        json=payload or {},
    )


def test_order_preview_requires_authentication(client, db_session):
    restaurant = prepare_open_restaurant(db_session)

    response = client.post(
        f"/api/restaurants/{restaurant.id}/orders/preview",
        json={},
    )

    assert response.status_code == 401


def test_order_preview_rejects_unknown_restaurant(client):
    token = create_evaluation_token(client)

    response = request_preview(client, token, "R999")

    assert response.status_code == 404


def test_order_preview_requires_an_active_cart(client, db_session):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)

    response = request_preview(client, token, restaurant.id)

    assert response.status_code == 404
    assert "cart" in response.json()["detail"].lower()


def test_order_preview_rejects_empty_cart(client, db_session):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)

    added = add_cart_item(
        client,
        token,
        restaurant.id,
        dish.id,
    )
    assert added.status_code == 200

    removed = client.delete(
        f"/api/restaurants/{restaurant.id}/cart/items/{dish.id}",
        headers=headers(token),
        params={"version": added.json()["version"]},
    )
    assert removed.status_code == 200

    response = request_preview(client, token, restaurant.id)

    assert response.status_code == 422
    assert "empty cart" in response.json()["detail"].lower()


def test_order_preview_uses_database_prices_and_default_address(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)

    added = add_cart_item(
        client,
        token,
        restaurant.id,
        dish.id,
        quantity=2,
    )
    assert added.status_code == 200

    response = request_preview(client, token, restaurant.id)

    assert response.status_code == 200, response.text

    data = response.json()

    assert data["restaurant_id"] == restaurant.id
    assert data["restaurant_name"] == restaurant.name
    assert data["item_count"] == 1
    assert data["total_quantity"] == 2

    expected_total = dish.price * 2
    assert Decimal(data["subtotal"]) == expected_total
    assert Decimal(data["total_amount"]) == expected_total

    assert data["items"][0]["dish_id"] == dish.id
    assert Decimal(data["items"][0]["unit_price"]) == dish.price
    assert Decimal(data["items"][0]["line_total"]) == expected_total

    assert data["delivery_address"]["is_synthetic"] is True
    assert "Synthetic" in data["delivery_address"]["address_line1"]

    assert data["cart_version"] == added.json()["version"]
    assert data["confirmation_token"].startswith("tg_confirm_")
    assert data["expires_at"] > data["created_at"]
    assert data["requires_high_value_acknowledgement"] is False


def test_order_preview_persists_only_confirmation_token_hash(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)

    added = add_cart_item(client, token, restaurant.id, dish.id)
    assert added.status_code == 200

    response = request_preview(client, token, restaurant.id)
    assert response.status_code == 200

    data = response.json()
    confirmation = db_session.get(
        OrderConfirmation,
        data["confirmation_id"],
    )

    assert confirmation is not None
    assert confirmation.status == ConfirmationStatus.PENDING.value
    assert confirmation.token_hash != data["confirmation_token"]
    assert len(confirmation.token_hash) == 64
    assert confirmation.cart_fingerprint
    assert confirmation.cart_version == data["cart_version"]
    assert confirmation.address_version >= 1


def test_new_preview_invalidates_older_pending_preview(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)

    added = add_cart_item(client, token, restaurant.id, dish.id)
    assert added.status_code == 200

    first = request_preview(client, token, restaurant.id)
    assert first.status_code == 200

    second = request_preview(client, token, restaurant.id)
    assert second.status_code == 200

    first_confirmation = db_session.get(
        OrderConfirmation,
        first.json()["confirmation_id"],
    )
    second_confirmation = db_session.get(
        OrderConfirmation,
        second.json()["confirmation_id"],
    )

    assert first_confirmation.status == ConfirmationStatus.INVALIDATED.value
    assert second_confirmation.status == ConfirmationStatus.PENDING.value
    assert first.json()["confirmation_token"] != second.json()["confirmation_token"]


def test_preview_is_scoped_to_the_authenticated_users_cart(
    client,
    db_session,
):
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)

    first_token = create_evaluation_token(client)
    second_token = create_evaluation_token(client)

    added = add_cart_item(
        client,
        first_token,
        restaurant.id,
        dish.id,
    )
    assert added.status_code == 200

    response = request_preview(client, second_token, restaurant.id)

    assert response.status_code == 404


def test_preview_rejects_closed_restaurant(client, db_session):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)

    added = add_cart_item(client, token, restaurant.id, dish.id)
    assert added.status_code == 200

    restaurant.is_open = False
    db_session.flush()

    response = request_preview(client, token, restaurant.id)

    assert response.status_code == 409
    assert "closed" in response.json()["detail"].lower()


def test_preview_rechecks_current_dietary_preferences(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)

    dish = db_session.scalar(
        select(Dish)
        .where(
            Dish.restaurant_id == restaurant.id,
            Dish.veg_type == "nonveg",
        )
        .order_by(Dish.id)
    )
    assert dish is not None

    added = add_cart_item(client, token, restaurant.id, dish.id)
    assert added.status_code == 200

    # Evaluation identities cannot use the registered-user profile API.
    # Update the persisted profile to model a preference change.
    evaluation_user = db_session.scalar(
        select(User)
        .join(ApiToken, ApiToken.user_id == User.id)
        .where(ApiToken.token_hash == hash_access_token(token))
    )
    assert evaluation_user is not None

    profile = db_session.get(UserProfile, evaluation_user.id)
    assert profile is not None
    profile.diet = "veg"
    db_session.flush()

    response = request_preview(client, token, restaurant.id)

    assert response.status_code == 422
    assert "dietary preference" in response.json()["detail"].lower()


def test_preview_rejects_unspecified_allergen_information_for_allergy_user(
    client,
    db_session,
):
    token = create_evaluation_token(client, allergens=["dairy"])
    restaurant = prepare_open_restaurant(db_session)

    dish = db_session.scalar(
        select(Dish)
        .where(
            Dish.restaurant_id == restaurant.id,
            Dish.allergen_info_status == "UNSPECIFIED",
        )
        .order_by(Dish.id)
    )
    assert dish is not None

    # The normal cart API already blocks this dish for this profile.
    # Insert it directly to simulate a cart made before preferences changed.
    from backend.app.models.cart import CartItem

    evaluation_user_id = db_session.scalar(
        select(User.id)
        .join(ApiToken, ApiToken.user_id == User.id)
        .where(ApiToken.token_hash == hash_access_token(token))
    )
    assert evaluation_user_id is not None

    cart = Cart(
        user_id=evaluation_user_id,
        restaurant_id=restaurant.id,
        status=CartStatus.ACTIVE.value,
        version=1,
    )
    db_session.add(cart)
    db_session.flush()

    db_session.add(
        CartItem(
            cart_id=cart.id,
            dish_id=dish.id,
            quantity=1,
        )
    )
    db_session.flush()

    response = request_preview(client, token, restaurant.id)

    assert response.status_code == 422
    assert "unspecified" in response.json()["detail"].lower()
