"""Integration and security tests for shopping cart operations."""

from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import engine, get_db
from backend.app.main import app
from backend.app.models.allergen import DishAllergen
from backend.app.models.cart import Cart, CartItem, CartStatus
from backend.app.models.dish import AllergenInfoStatus, Dish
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


def register_user(client):
    response = client.post(
        "/api/auth/signup",
        json={
            "email": f"cart-{uuid4().hex}@example.com",
            "password": "Secure-Test-Password-123!",
            "diet": "nonveg",
            "preferred_budget": 1000,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["access_token"]


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def restaurant_ids(db_session, limit=2):
    return db_session.scalars(
        select(Restaurant.id).order_by(Restaurant.id).limit(limit)
    ).all()


def find_dish(
    db_session,
    *,
    restaurant_id=None,
    veg_type=None,
    jain_friendly=None,
    allergen_code=None,
    allergen_info_status=None,
):
    statement = select(Dish)

    if restaurant_id is not None:
        statement = statement.where(Dish.restaurant_id == restaurant_id)

    if veg_type is not None:
        statement = statement.where(Dish.veg_type == veg_type)

    if jain_friendly is not None:
        statement = statement.where(Dish.jain_friendly.is_(jain_friendly))

    if allergen_code is not None:
        statement = (
            statement
            .join(DishAllergen, DishAllergen.dish_id == Dish.id)
            .where(DishAllergen.allergen_code == allergen_code)
        )

    if allergen_info_status is not None:
        statement = statement.where(
            Dish.allergen_info_status == allergen_info_status
        )

    return db_session.scalar(statement.order_by(Dish.id).limit(1))


def add_item(client, token, restaurant_id, dish_id, quantity=1):
    return client.post(
        f"/api/restaurants/{restaurant_id}/cart/items",
        headers=headers(token),
        json={"dish_id": dish_id, "quantity": quantity},
    )


def test_cart_endpoints_require_authentication(client, db_session):
    restaurant_id = restaurant_ids(db_session, 1)[0]

    assert client.get(
        f"/api/restaurants/{restaurant_id}/cart"
    ).status_code == 401

    assert client.post(
        f"/api/restaurants/{restaurant_id}/cart/items",
        json={"dish_id": "D0001", "quantity": 1},
    ).status_code == 401

    assert client.patch(
        f"/api/restaurants/{restaurant_id}/cart/items/D0001",
        json={"quantity": 2, "version": 1},
    ).status_code == 401

    assert client.delete(
        f"/api/restaurants/{restaurant_id}/cart/items/D0001?version=1"
    ).status_code == 401

    assert client.delete(
        f"/api/restaurants/{restaurant_id}/cart?version=1"
    ).status_code == 401


def test_get_cart_returns_null_when_no_active_cart_exists(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]

    response = client.get(
        f"/api/restaurants/{restaurant_id}/cart",
        headers=headers(token),
    )

    assert response.status_code == 200
    assert response.json() is None


def test_get_cart_returns_404_for_unknown_restaurant(client):
    token = create_evaluation_token(client)

    response = client.get(
        "/api/restaurants/R999/cart",
        headers=headers(token),
    )

    assert response.status_code == 404


def test_add_item_creates_cart_and_calculates_authoritative_price(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    response = add_item(
        client,
        token,
        restaurant_id,
        dish.id,
        quantity=2,
    )

    assert response.status_code == 200, response.text

    data = response.json()
    assert data["restaurant_id"] == restaurant_id
    assert data["status"] == "ACTIVE"
    assert data["version"] == 1
    assert data["item_count"] == 1
    assert data["total_quantity"] == 2
    assert Decimal(data["subtotal"]) == dish.price * 2
    assert data["items"][0]["dish_id"] == dish.id
    assert Decimal(data["items"][0]["unit_price"]) == dish.price
    assert Decimal(data["items"][0]["line_total"]) == dish.price * 2


def test_adding_same_dish_increases_quantity_and_version(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    first = add_item(client, token, restaurant_id, dish.id, 2)
    assert first.status_code == 200

    second = add_item(client, token, restaurant_id, dish.id, 3)
    assert second.status_code == 200

    data = second.json()
    assert data["version"] == 2
    assert data["item_count"] == 1
    assert data["total_quantity"] == 5
    assert data["items"][0]["quantity"] == 5
    assert Decimal(data["subtotal"]) == dish.price * 5


def test_adding_different_dishes_creates_distinct_cart_items(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dishes = db_session.scalars(
        select(Dish)
        .where(Dish.restaurant_id == restaurant_id)
        .order_by(Dish.id)
        .limit(2)
    ).all()

    assert len(dishes) == 2

    first = add_item(client, token, restaurant_id, dishes[0].id)
    assert first.status_code == 200

    second = add_item(client, token, restaurant_id, dishes[1].id)
    assert second.status_code == 200

    data = second.json()
    assert data["version"] == 2
    assert data["item_count"] == 2
    assert {item["dish_id"] for item in data["items"]} == {
        dishes[0].id,
        dishes[1].id,
    }


def test_one_user_can_have_separate_carts_for_different_restaurants(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    first_restaurant, second_restaurant = restaurant_ids(db_session, 2)

    first_dish = find_dish(db_session, restaurant_id=first_restaurant)
    second_dish = find_dish(db_session, restaurant_id=second_restaurant)

    first = add_item(client, token, first_restaurant, first_dish.id)
    second = add_item(client, token, second_restaurant, second_dish.id)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["id"] != second.json()["id"]


def test_users_cannot_view_or_modify_another_users_cart(
    client,
    db_session,
):
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    first_token = create_evaluation_token(client)
    second_token = create_evaluation_token(client)

    created = add_item(client, first_token, restaurant_id, dish.id)
    assert created.status_code == 200
    version = created.json()["version"]

    second_view = client.get(
        f"/api/restaurants/{restaurant_id}/cart",
        headers=headers(second_token),
    )
    assert second_view.status_code == 200
    assert second_view.json() is None

    second_delete = client.delete(
        f"/api/restaurants/{restaurant_id}/cart/items/{dish.id}?version={version}",
        headers=headers(second_token),
    )
    assert second_delete.status_code == 404


def test_dish_must_belong_to_requested_restaurant(client, db_session):
    token = create_evaluation_token(client)
    first_restaurant, second_restaurant = restaurant_ids(db_session, 2)
    dish = find_dish(db_session, restaurant_id=second_restaurant)

    response = add_item(
        client,
        token,
        first_restaurant,
        dish.id,
    )

    assert response.status_code == 404


def test_vegetarian_profile_cannot_add_nonvegetarian_dish(
    client,
    db_session,
):
    dish = find_dish(db_session, veg_type="nonveg")
    assert dish is not None

    token = create_evaluation_token(client, diet="veg")
    response = add_item(client, token, dish.restaurant_id, dish.id)

    assert response.status_code == 422
    assert "dietary preference" in response.json()["detail"]


def test_jain_profile_cannot_add_non_jain_dish(
    client,
    db_session,
):
    dish = find_dish(
        db_session,
        veg_type="veg",
        jain_friendly=False,
    )
    assert dish is not None

    token = create_evaluation_token(client, diet="jain")
    response = add_item(client, token, dish.restaurant_id, dish.id)

    assert response.status_code == 422


def test_declared_allergen_conflict_blocks_cart_addition(
    client,
    db_session,
):
    dish = find_dish(db_session, allergen_code="dairy")
    assert dish is not None

    token = create_evaluation_token(client, allergens=["dairy"])
    response = add_item(client, token, dish.restaurant_id, dish.id)

    assert response.status_code == 422
    assert "allergen" in response.json()["detail"].lower()


def test_unspecified_allergen_information_blocks_allergy_user(
    client,
    db_session,
):
    dish = find_dish(
        db_session,
        allergen_info_status=AllergenInfoStatus.UNSPECIFIED.value,
    )
    assert dish is not None

    token = create_evaluation_token(client, allergens=["dairy"])
    response = add_item(client, token, dish.restaurant_id, dish.id)

    assert response.status_code == 422
    assert "unspecified" in response.json()["detail"].lower()


@pytest.mark.parametrize("quantity", [0, 100])
def test_add_rejects_quantity_outside_allowed_range(
    client,
    db_session,
    quantity,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    response = add_item(
        client,
        token,
        restaurant_id,
        dish.id,
        quantity,
    )

    assert response.status_code == 422


def test_increment_cannot_make_dish_quantity_exceed_99(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    first = add_item(client, token, restaurant_id, dish.id, 98)
    assert first.status_code == 200

    second = add_item(client, token, restaurant_id, dish.id, 2)
    assert second.status_code == 422


def test_update_item_sets_exact_quantity_and_checks_version(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    created = add_item(client, token, restaurant_id, dish.id)
    assert created.status_code == 200
    version = created.json()["version"]

    updated = client.patch(
        f"/api/restaurants/{restaurant_id}/cart/items/{dish.id}",
        headers=headers(token),
        json={"quantity": 4, "version": version},
    )

    assert updated.status_code == 200
    assert updated.json()["items"][0]["quantity"] == 4
    assert updated.json()["version"] == version + 1

    stale = client.patch(
        f"/api/restaurants/{restaurant_id}/cart/items/{dish.id}",
        headers=headers(token),
        json={"quantity": 2, "version": version},
    )

    assert stale.status_code == 409
    assert stale.json()["detail"]["current_version"] == version + 1


def test_update_rejects_missing_cart_or_item(client, db_session):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]

    response = client.patch(
        f"/api/restaurants/{restaurant_id}/cart/items/D0001",
        headers=headers(token),
        json={"quantity": 2, "version": 1},
    )

    assert response.status_code == 404


def test_remove_item_leaves_empty_active_cart(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    created = add_item(client, token, restaurant_id, dish.id)
    version = created.json()["version"]

    removed = client.delete(
        f"/api/restaurants/{restaurant_id}/cart/items/{dish.id}",
        headers=headers(token),
        params={"version": version},
    )

    assert removed.status_code == 200
    data = removed.json()
    assert data["status"] == "ACTIVE"
    assert data["version"] == version + 1
    assert data["item_count"] == 0
    assert data["total_quantity"] == 0
    assert Decimal(data["subtotal"]) == Decimal("0.00")
    assert data["items"] == []


def test_remove_rejects_stale_cart_version(client, db_session):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    created = add_item(client, token, restaurant_id, dish.id)
    version = created.json()["version"]

    another = add_item(client, token, restaurant_id, dish.id)
    assert another.json()["version"] == version + 1

    response = client.delete(
        f"/api/restaurants/{restaurant_id}/cart/items/{dish.id}",
        headers=headers(token),
        params={"version": version},
    )

    assert response.status_code == 409


def test_clear_cart_removes_all_items_and_increments_version(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dishes = db_session.scalars(
        select(Dish)
        .where(Dish.restaurant_id == restaurant_id)
        .order_by(Dish.id)
        .limit(2)
    ).all()

    first = add_item(client, token, restaurant_id, dishes[0].id)
    second = add_item(client, token, restaurant_id, dishes[1].id)

    assert second.json()["item_count"] == 2
    version = second.json()["version"]

    cleared = client.delete(
        f"/api/restaurants/{restaurant_id}/cart",
        headers=headers(token),
        params={"version": version},
    )

    assert cleared.status_code == 200
    data = cleared.json()
    assert data["status"] == "ACTIVE"
    assert data["version"] == version + 1
    assert data["item_count"] == 0
    assert data["items"] == []
    assert Decimal(data["subtotal"]) == Decimal("0.00")


def test_clearing_already_empty_cart_does_not_change_version(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    created = add_item(client, token, restaurant_id, dish.id)
    version = created.json()["version"]

    removed = client.delete(
        f"/api/restaurants/{restaurant_id}/cart/items/{dish.id}",
        headers=headers(token),
        params={"version": version},
    )
    assert removed.status_code == 200

    empty_version = removed.json()["version"]

    cleared = client.delete(
        f"/api/restaurants/{restaurant_id}/cart",
        headers=headers(token),
        params={"version": empty_version},
    )

    assert cleared.status_code == 200
    assert cleared.json()["version"] == empty_version
    assert cleared.json()["items"] == []


def test_registered_user_can_use_cart_endpoints(client, db_session):
    token = register_user(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    response = add_item(client, token, restaurant_id, dish.id)

    assert response.status_code == 200
    assert response.json()["items"][0]["dish_id"] == dish.id


def test_cart_rows_are_scoped_to_authenticated_user(
    client,
    db_session,
):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    response = add_item(client, token, restaurant_id, dish.id)
    assert response.status_code == 200

    cart_rows = db_session.scalars(
        select(Cart).where(
            Cart.user_id.is_not(None),
            Cart.restaurant_id == restaurant_id,
            Cart.status == CartStatus.ACTIVE.value,
        )
    ).all()

    assert len(cart_rows) == 1
    assert str(cart_rows[0].id) == response.json()["id"]

    item_rows = db_session.scalars(
        select(CartItem).where(CartItem.cart_id == cart_rows[0].id)
    ).all()

    assert len(item_rows) == 1
    assert item_rows[0].dish_id == dish.id


def test_cart_updated_at_refreshes_after_mutation(client, db_session):
    token = create_evaluation_token(client)
    restaurant_id = restaurant_ids(db_session, 1)[0]
    dish = find_dish(db_session, restaurant_id=restaurant_id)

    first = add_item(client, token, restaurant_id, dish.id)
    assert first.status_code == 200
    first_updated_at = datetime.fromisoformat(
        first.json()["updated_at"].replace("Z", "+00:00")
    )

    second = add_item(client, token, restaurant_id, dish.id)
    assert second.status_code == 200
    second_updated_at = datetime.fromisoformat(
        second.json()["updated_at"].replace("Z", "+00:00")
    )

    assert second_updated_at > first_updated_at


def test_quantity_update_rechecks_diet_after_profile_change(
    client,
    db_session,
):
    token = register_user(client)
    dish = find_dish(db_session, veg_type="nonveg")
    assert dish is not None

    created = add_item(client, token, dish.restaurant_id, dish.id)
    assert created.status_code == 200
    version = created.json()["version"]

    profile_update = client.patch(
        "/api/profile",
        headers=headers(token),
        json={"diet": "veg"},
    )
    assert profile_update.status_code == 200

    update = client.patch(
        f"/api/restaurants/{dish.restaurant_id}/cart/items/{dish.id}",
        headers=headers(token),
        json={"quantity": 2, "version": version},
    )

    assert update.status_code == 422
    assert "dietary preference" in update.json()["detail"]

    # The incompatible item remains visible and removable.
    current = client.get(
        f"/api/restaurants/{dish.restaurant_id}/cart",
        headers=headers(token),
    )
    assert current.status_code == 200
    assert current.json()["items"][0]["profile_eligible"] is False

    removed = client.delete(
        f"/api/restaurants/{dish.restaurant_id}/cart/items/{dish.id}",
        headers=headers(token),
        params={"version": version},
    )
    assert removed.status_code == 200
    assert removed.json()["item_count"] == 0


def test_quantity_update_rechecks_allergens_after_preference_change(
    client,
    db_session,
):
    token = register_user(client)
    dish = find_dish(db_session, allergen_code="dairy")
    assert dish is not None

    created = add_item(client, token, dish.restaurant_id, dish.id)
    assert created.status_code == 200
    version = created.json()["version"]

    allergen_update = client.put(
        "/api/profile/allergens",
        headers=headers(token),
        json={"allergens": ["dairy"]},
    )
    assert allergen_update.status_code == 200

    update = client.patch(
        f"/api/restaurants/{dish.restaurant_id}/cart/items/{dish.id}",
        headers=headers(token),
        json={"quantity": 2, "version": version},
    )

    assert update.status_code == 422
    assert "allergen" in update.json()["detail"].lower()
