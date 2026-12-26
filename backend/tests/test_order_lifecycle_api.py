from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import engine, get_db
from backend.app.main import app
from backend.app.models.cart import Cart
from backend.app.models.dish import Dish
from backend.app.models.orders import Order, OrderStatus, OrderStatusEvent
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


def create_token(client: TestClient) -> str:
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


def create_order(client: TestClient, db_session: Session):
    token = create_token(client)
    restaurant = prepare_open_restaurant(db_session)
    dish = db_session.scalar(
        select(Dish)
        .where(
            Dish.restaurant_id == restaurant.id,
            Dish.veg_type == "veg",
        )
        .order_by(Dish.price, Dish.id)
        .limit(1)
    )
    assert dish is not None

    added = client.post(
        f"/api/restaurants/{restaurant.id}/cart/items",
        headers=headers(token),
        json={"dish_id": dish.id, "quantity": 1},
    )
    assert added.status_code == 200, added.text

    preview = client.post(
        f"/api/restaurants/{restaurant.id}/orders/preview",
        headers=headers(token),
        json={},
    )
    assert preview.status_code == 200, preview.text

    placed = client.post(
        f"/api/restaurants/{restaurant.id}/orders",
        headers=headers(token),
        json={"confirmation_token": preview.json()["confirmation_token"]},
    )
    assert placed.status_code == 200, placed.text
    assert placed.json()["state"] == "PLACED"
    return token, placed.json()["order"]


def test_tracking_requires_authentication(client, db_session):
    _, order = create_order(client, db_session)
    response = client.get(f"/api/orders/{order['id']}/track")
    assert response.status_code == 401


def test_tracking_is_scoped_to_authenticated_user(client, db_session):
    _, order = create_order(client, db_session)
    another_token = create_token(client)
    response = client.get(
        f"/api/orders/{order['id']}/track",
        headers=headers(another_token),
    )
    assert response.status_code == 404


def test_tracking_advances_all_due_simulator_transitions(client, db_session):
    token, order_payload = create_order(client, db_session)
    order = db_session.get(Order, UUID(order_payload["id"]))
    assert order is not None
    first_transition_at = datetime.now(timezone.utc) - timedelta(days=1)
    order.next_transition_at = first_transition_at

    # Keep the placement timestamp and original event before the first
    # scheduled simulator transition.
    placed_event = db_session.scalar(
        select(OrderStatusEvent).where(
            OrderStatusEvent.order_id == order.id,
            OrderStatusEvent.to_status == OrderStatus.PLACED.value,
        )
    )
    assert placed_event is not None

    historical_placed_at = first_transition_at - timedelta(seconds=1)
    order.placed_at = historical_placed_at
    placed_event.occurred_at = historical_placed_at
    db_session.flush()

    response = client.get(
        f"/api/orders/{order.id}/track",
        headers=headers(token),
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == OrderStatus.DELIVERED.value
    assert payload["accepted_at"] is not None
    assert payload["preparing_at"] is not None
    assert payload["out_for_delivery_at"] is not None
    assert payload["delivered_at"] is not None
    assert payload["next_transition_at"] is None
    assert [event["to_status"] for event in payload["events"]] == [
        OrderStatus.PLACED.value,
        OrderStatus.ACCEPTED.value,
        OrderStatus.PREPARING.value,
        OrderStatus.OUT_FOR_DELIVERY.value,
        OrderStatus.DELIVERED.value,
    ]


def test_tracking_does_not_advance_before_scheduled_time(client, db_session):
    token, order_payload = create_order(client, db_session)
    order = db_session.get(Order, UUID(order_payload["id"]))
    assert order is not None
    order.next_transition_at = datetime.now(timezone.utc) + timedelta(hours=1)
    scheduled = order.next_transition_at
    db_session.flush()

    response = client.get(
        f"/api/orders/{order.id}/track",
        headers=headers(token),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == OrderStatus.PLACED.value
    assert response.json()["next_transition_at"] is not None
    assert order.next_transition_at == scheduled


def test_customer_can_cancel_before_preparation(client, db_session):
    token, order_payload = create_order(client, db_session)
    order = db_session.get(Order, UUID(order_payload["id"]))
    assert order is not None
    order.next_transition_at = datetime.now(timezone.utc) + timedelta(hours=1)
    db_session.flush()
    response = client.post(
        f"/api/orders/{order_payload['id']}/cancel",
        headers=headers(token),
        json={"reason": "Changed my mind"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == OrderStatus.CANCELLED.value
    assert payload["cancellation_reason"] == "Changed my mind"
    assert payload["cancelled_at"] is not None
    assert payload["next_transition_at"] is None
    assert payload["events"][-1]["source"] == "CUSTOMER"
    assert payload["events"][-1]["to_status"] == "CANCELLED"


def test_customer_cannot_cancel_after_preparation_starts(client, db_session):
    token, order_payload = create_order(client, db_session)
    order = db_session.get(Order, UUID(order_payload["id"]))
    assert order is not None
    now = datetime.now(timezone.utc)
    order.status = OrderStatus.PREPARING.value
    order.preparing_at = now
    order.next_transition_at = now + timedelta(hours=1)
    db_session.flush()

    response = client.post(
        f"/api/orders/{order.id}/cancel",
        headers=headers(token),
        json={"reason": "Too late"},
    )
    assert response.status_code == 409
    assert "cannot be cancelled" in response.json()["detail"].lower()
    assert order.status == OrderStatus.PREPARING.value


def test_cancellation_is_scoped_to_authenticated_user(client, db_session):
    _, order_payload = create_order(client, db_session)
    another_token = create_token(client)
    response = client.post(
        f"/api/orders/{order_payload['id']}/cancel",
        headers=headers(another_token),
        json={},
    )
    assert response.status_code == 404


def test_cancelled_order_stays_cancelled_when_tracked(client, db_session):
    token, order_payload = create_order(client, db_session)
    order = db_session.get(Order, UUID(order_payload["id"]))
    assert order is not None
    order.next_transition_at = datetime.now(timezone.utc) + timedelta(hours=1)
    db_session.flush()
    cancelled = client.post(
        f"/api/orders/{order_payload['id']}/cancel",
        headers=headers(token),
        json={},
    )
    assert cancelled.status_code == 200, cancelled.text

    tracked = client.get(
        f"/api/orders/{order_payload['id']}/track",
        headers=headers(token),
    )
    assert tracked.status_code == 200, tracked.text
    assert tracked.json()["status"] == OrderStatus.CANCELLED.value
    assert tracked.json()["next_transition_at"] is None
