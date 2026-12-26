import hashlib
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import engine, get_db
from backend.app.main import app
from backend.app.models.cart import Cart, CartStatus
from backend.app.models.dish import Dish
from backend.app.models.identity import Address
from backend.app.models.orders import (
    ConfirmationStage,
    ConfirmationStatus,
    Order,
    OrderConfirmation,
    OrderStatus,
)
from backend.app.models.restaurant import Restaurant


@pytest.fixture
def db_session():
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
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
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def create_evaluation_token(client: TestClient) -> str:
    response = client.post(
        "/api/eval/token",
        json={
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["token"]


def prepare_open_restaurant(db_session: Session) -> Restaurant:
    restaurant = db_session.scalar(
        select(Restaurant)
        .where(Restaurant.city == "Bengaluru")
        .order_by(Restaurant.id)
        .limit(1)
    )
    assert restaurant is not None
    restaurant.is_open = True
    restaurant.open_hours = "00:00-00:00"
    db_session.flush()
    return restaurant


def find_dish(
    db_session: Session,
    restaurant_id: str,
    *,
    expensive: bool = False,
) -> Dish:
    ordering = (
        (Dish.price.desc(), Dish.id)
        if expensive
        else (Dish.price.asc(), Dish.id)
    )
    dish = db_session.scalar(
        select(Dish)
        .where(
            Dish.restaurant_id == restaurant_id,
            Dish.veg_type == "veg",
        )
        .order_by(*ordering)
        .limit(1)
    )
    assert dish is not None
    return dish


def add_cart_item(
    client: TestClient,
    token: str,
    restaurant_id: str,
    dish_id: str,
    quantity: int = 1,
):
    response = client.post(
        f"/api/restaurants/{restaurant_id}/cart/items",
        headers=headers(token),
        json={"dish_id": dish_id, "quantity": quantity},
    )
    assert response.status_code == 200, response.text
    return response


def create_preview(
    client: TestClient,
    token: str,
    restaurant_id: str,
) -> dict:
    response = client.post(
        f"/api/restaurants/{restaurant_id}/orders/preview",
        headers=headers(token),
        json={},
    )
    assert response.status_code == 200, response.text
    return response.json()


def place(
    client: TestClient,
    token: str,
    restaurant_id: str,
    confirmation_token: str,
    *,
    high_value_acknowledged: bool = False,
):
    return client.post(
        f"/api/restaurants/{restaurant_id}/orders",
        headers=headers(token),
        json={
            "confirmation_token": confirmation_token,
            "high_value_acknowledged": high_value_acknowledged,
        },
    )


def test_order_placement_requires_authentication(client, db_session):
    restaurant = prepare_open_restaurant(db_session)
    response = client.post(
        f"/api/restaurants/{restaurant.id}/orders",
        json={"confirmation_token": "tg_confirm_" + "a" * 43},
    )
    assert response.status_code == 401


def test_order_placement_consumes_confirmation_and_checks_out_cart(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)
    add_cart_item(client, token, restaurant.id, dish.id)
    preview = create_preview(client, token, restaurant.id)

    response = place(client, token, restaurant.id, preview["confirmation_token"])

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["state"] == "PLACED"
    assert payload["order"]["status"] == OrderStatus.PLACED.value
    assert payload["order"]["restaurant_id"] == restaurant.id
    assert payload["order"]["items"][0]["dish_id"] == dish.id
    assert payload["order"]["events"][0]["to_status"] == "PLACED"

    order = db_session.get(Order, UUID(payload["order"]["id"]))
    assert order is not None
    confirmation = db_session.get(OrderConfirmation, UUID(preview["confirmation_id"]))
    assert confirmation.status == ConfirmationStatus.CONSUMED.value
    assert confirmation.consumed_at is not None
    assert confirmation.primary_confirmed_at is not None

    cart = db_session.get(Cart, order.cart_id)
    assert cart.status == CartStatus.CHECKED_OUT.value
    assert cart.version == preview["cart_version"] + 1


def test_order_placement_rejects_confirmation_replay(client, db_session):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)
    add_cart_item(client, token, restaurant.id, dish.id)
    preview = create_preview(client, token, restaurant.id)

    first = place(client, token, restaurant.id, preview["confirmation_token"])
    second = place(client, token, restaurant.id, preview["confirmation_token"])

    assert first.status_code == 200, first.text
    assert second.status_code == 409


def test_order_placement_rejects_cart_changed_after_preview(client, db_session):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)
    add_cart_item(client, token, restaurant.id, dish.id)
    preview = create_preview(client, token, restaurant.id)
    add_cart_item(client, token, restaurant.id, dish.id)

    response = place(client, token, restaurant.id, preview["confirmation_token"])

    assert response.status_code == 409
    assert "cart changed" in response.json()["detail"].lower()
    confirmation = db_session.get(OrderConfirmation, UUID(preview["confirmation_id"]))
    assert confirmation.status == ConfirmationStatus.PENDING.value


def test_order_placement_rejects_address_changed_after_preview(client, db_session):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)
    add_cart_item(client, token, restaurant.id, dish.id)
    preview = create_preview(client, token, restaurant.id)

    address = db_session.get(Address, UUID(preview["delivery_address"]["id"]))
    assert address is not None
    address.address_line1 += " Updated"
    address.version += 1
    db_session.flush()

    response = place(client, token, restaurant.id, preview["confirmation_token"])

    assert response.status_code == 409
    assert "address changed" in response.json()["detail"].lower()


def test_expired_confirmation_is_marked_expired(client, db_session):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)
    add_cart_item(client, token, restaurant.id, dish.id)
    preview = create_preview(client, token, restaurant.id)

    confirmation = db_session.get(OrderConfirmation, UUID(preview["confirmation_id"]))
    expired_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    confirmation.created_at = expired_at - timedelta(minutes=5)
    confirmation.expires_at = expired_at
    db_session.flush()

    response = place(client, token, restaurant.id, preview["confirmation_token"])

    assert response.status_code == 410
    assert confirmation.status == ConfirmationStatus.EXPIRED.value


def test_high_value_order_requires_two_distinct_confirmation_requests(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    expensive_dishes = db_session.scalars(
        select(Dish)
        .where(
            Dish.restaurant_id == restaurant.id,
            Dish.veg_type == "veg",
        )
        .order_by(Dish.price.desc(), Dish.id)
        .limit(12)
    ).all()
    assert len(expensive_dishes) >= 2
    for dish in expensive_dishes:
        add_cart_item(client, token, restaurant.id, dish.id, quantity=99)

    preview = create_preview(client, token, restaurant.id)
    assert preview["requires_high_value_acknowledgement"] is True

    # A one-call bypass must fail without recording primary confirmation.
    bypass = place(
        client,
        token,
        restaurant.id,
        preview["confirmation_token"],
        high_value_acknowledged=True,
    )
    assert bypass.status_code == 409
    confirmation = db_session.get(OrderConfirmation, UUID(preview["confirmation_id"]))
    assert confirmation.stage == ConfirmationStage.INITIAL.value
    assert confirmation.primary_confirmed_at is None

    primary = place(client, token, restaurant.id, preview["confirmation_token"])
    assert primary.status_code == 200, primary.text
    assert primary.json()["state"] == "AWAITING_HIGH_VALUE_ACK"
    assert primary.json()["order"] is None
    assert confirmation.stage == ConfirmationStage.HIGH_VALUE.value
    assert confirmation.primary_confirmed_at is not None
    assert confirmation.status == ConfirmationStatus.PENDING.value

    final = place(
        client,
        token,
        restaurant.id,
        preview["confirmation_token"],
        high_value_acknowledged=True,
    )
    assert final.status_code == 200, final.text
    assert final.json()["state"] == "PLACED"
    assert confirmation.high_value_acknowledged_at is not None
    assert confirmation.status == ConfirmationStatus.CONSUMED.value


def test_confirmation_token_cannot_be_used_by_another_user(client, db_session):
    token_a = create_evaluation_token(client)
    token_b = create_evaluation_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = find_dish(db_session, restaurant.id)
    add_cart_item(client, token_a, restaurant.id, dish.id)
    preview = create_preview(client, token_a, restaurant.id)

    response = place(client, token_b, restaurant.id, preview["confirmation_token"])

    assert response.status_code == 404
