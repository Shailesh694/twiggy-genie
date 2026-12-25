"""Integration tests for restaurant discovery and deterministic ETA."""

from datetime import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.database.session import engine, get_db
from backend.app.main import app
from backend.app.models.dish import Dish
from backend.app.services.catalog import is_within_open_hours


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


def test_restaurant_search_requires_authentication(client):
    response = client.get("/api/restaurants?city=Bengaluru")

    assert response.status_code == 401


def test_search_uses_evaluation_default_address_and_returns_eta(client):
    token = create_evaluation_token(client)

    response = client.get(
        "/api/restaurants",
        headers=headers(token),
    )

    assert response.status_code == 200
    data = response.json()

    assert data["city"] == "Bengaluru"
    assert data["distance_origin"] == "default_address"
    assert data["total"] > 0
    assert len(data["results"]) <= data["limit"]

    for restaurant in data["results"]:
        assert restaurant["city"] == "Bengaluru"
        assert restaurant["eligible_dish_count"] > 0
        assert isinstance(restaurant["distance_km"], (int, float))
        assert restaurant["distance_km"] >= 0
        assert restaurant["estimated_prep_minutes"] > 0
        assert restaurant["travel_minutes"] >= 0
        assert restaurant["eta_minutes"] == (
            restaurant["estimated_prep_minutes"]
            + restaurant["travel_minutes"]
        )


def test_city_override_uses_dataset_centroid(client):
    token = create_evaluation_token(client, city="Bengaluru")

    response = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"city": " mUmBaI "},
    )

    assert response.status_code == 200
    data = response.json()

    assert data["city"] == "Mumbai"
    assert data["distance_origin"] == "city_centroid"
    assert all(item["city"] == "Mumbai" for item in data["results"])


def test_cuisine_rating_and_price_filters(client):
    token = create_evaluation_token(client)

    initial = client.get(
        "/api/restaurants",
        headers=headers(token),
    )
    assert initial.status_code == 200
    assert initial.json()["results"]

    chosen = initial.json()["results"][0]

    filtered = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={
            "cuisine": chosen["cuisine"],
            "min_rating": chosen["rating"],
            "max_price_band": chosen["price_band"],
            "limit": 1,
        },
    )

    assert filtered.status_code == 200
    data = filtered.json()

    assert data["total"] >= 1
    assert len(data["results"]) == 1

    item = data["results"][0]
    assert chosen["cuisine"].casefold() in item["cuisine"].casefold()
    assert float(item["rating"]) >= float(chosen["rating"])
    assert item["price_band"] <= chosen["price_band"]


def test_pagination_is_applied_after_deterministic_ranking(client):
    token = create_evaluation_token(client)

    first_page = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"limit": 2, "offset": 0},
    )
    second_page = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"limit": 2, "offset": 2},
    )

    assert first_page.status_code == 200
    assert second_page.status_code == 200

    first = first_page.json()
    second = second_page.json()

    assert first["total"] == second["total"]
    assert len(first["results"]) <= 2

    if first["total"] > 2:
        assert len(second["results"]) > 0
        first_ids = {item["id"] for item in first["results"]}
        second_ids = {item["id"] for item in second["results"]}
        assert first_ids.isdisjoint(second_ids)


def test_max_eta_filter(client):
    token = create_evaluation_token(client)

    response = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"max_eta_minutes": 30},
    )

    assert response.status_code == 200

    for item in response.json()["results"]:
        assert item["eta_minutes"] <= 30


def test_open_now_filter_never_returns_closed_restaurants(client):
    token = create_evaluation_token(client)

    response = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"open_now": "true"},
    )

    assert response.status_code == 200

    assert all(
        item["is_open_now"] is True
        for item in response.json()["results"]
    )


def test_unsupported_city_is_rejected(client):
    token = create_evaluation_token(client)

    response = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"city": "Kolkata"},
    )

    assert response.status_code == 422


def test_registered_user_without_address_must_supply_city(client):
    signup = client.post(
        "/api/auth/signup",
        json={
            "email": f"search-{uuid4().hex}@example.com",
            "password": "Secure-Test-Password-123!",
            "diet": "veg",
        },
    )

    assert signup.status_code == 201

    response = client.get(
        "/api/restaurants",
        headers=headers(signup.json()["access_token"]),
    )

    assert response.status_code == 400


@pytest.mark.parametrize(
    ("hours", "current", "expected"),
    [
        ("10:00-23:00", "10:00", True),
        ("10:00-23:00", "22:59", True),
        ("10:00-23:00", "23:00", False),
        ("10:00-23:00", "09:59", False),
        ("18:00-02:00", "18:00", True),
        ("18:00-02:00", "23:30", True),
        ("18:00-02:00", "01:59", True),
        ("18:00-02:00", "02:00", False),
        ("18:00-02:00", "12:00", False),
    ],
)
def test_open_hours_support_overnight_windows(hours, current, expected):
    assert is_within_open_hours(
        hours,
        time.fromisoformat(current),
    ) is expected


def test_invalid_open_hours_are_closed():
    assert is_within_open_hours(
        "not-a-time-window",
        time.fromisoformat("12:00"),
    ) is False
# ---------------------------------------------------------------------------
# Task 06C/06D: deterministic ranking, text search and boundary validation
# ---------------------------------------------------------------------------

def test_search_results_follow_documented_ranking_order(client):
    token = create_evaluation_token(client)

    response = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"limit": 50},
    )

    assert response.status_code == 200
    results = response.json()["results"]

    ranking_keys = [
        (
            -float(item["rating"]),
            item["eta_minutes"],
            item["id"],
        )
        for item in results
    ]

    assert ranking_keys == sorted(ranking_keys)


def test_repeated_search_returns_identical_order_and_values(client):
    token = create_evaluation_token(client)

    first = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"limit": 50},
    )
    second = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"limit": 50},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()


def test_open_now_false_returns_only_closed_restaurants(client):
    token = create_evaluation_token(client)

    response = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"open_now": "false", "limit": 50},
    )

    assert response.status_code == 200

    assert all(
        item["is_open_now"] is False
        for item in response.json()["results"]
    )


def test_text_search_matches_restaurant_name(client):
    token = create_evaluation_token(client)

    baseline = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"limit": 50},
    )

    assert baseline.status_code == 200
    candidates = baseline.json()["results"]
    assert candidates

    chosen = candidates[0]
    search_term = chosen["name"][:4]

    response = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"q": search_term, "limit": 50},
    )

    assert response.status_code == 200
    results = response.json()["results"]

    assert any(item["id"] == chosen["id"] for item in results)
    assert all(
        search_term.casefold() in item["name"].casefold()
        or search_term.casefold() in item["cuisine"].casefold()
        for item in results
    )


def test_text_search_matches_restaurant_cuisine(client):
    token = create_evaluation_token(client)

    baseline = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"limit": 50},
    )

    assert baseline.status_code == 200
    candidates = baseline.json()["results"]
    assert candidates

    chosen = candidates[0]
    search_term = chosen["cuisine"][:4]

    response = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"q": search_term, "limit": 50},
    )

    assert response.status_code == 200
    results = response.json()["results"]

    assert any(item["id"] == chosen["id"] for item in results)
    assert all(
        search_term.casefold() in item["name"].casefold()
        or search_term.casefold() in item["cuisine"].casefold()
        for item in results
    )


@pytest.mark.parametrize(
    ("parameter", "value"),
    [
        ("max_price_band", 0),
        ("max_price_band", 5),
        ("min_rating", -0.1),
        ("min_rating", 5.1),
        ("max_eta_minutes", 0),
        ("max_eta_minutes", 361),
        ("limit", 0),
        ("limit", 51),
        ("offset", -1),
        ("offset", 10001),
        ("city", ""),
        ("cuisine", ""),
        ("q", ""),
        ("veg_only", "not-a-bool"),
    ],
)
def test_search_rejects_invalid_query_parameter_boundaries(
    client,
    parameter,
    value,
):
    token = create_evaluation_token(client)

    response = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={parameter: value},
    )

    assert response.status_code == 422



def test_veg_only_search_filters_dishes_and_recalculates_counts(
    client,
    db_session,
):
    token = create_evaluation_token(client, diet="nonveg")

    baseline = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"limit": 50},
    )
    explicit_default = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"limit": 50, "veg_only": "false"},
    )
    vegetarian = client.get(
        "/api/restaurants",
        headers=headers(token),
        params={"limit": 50, "veg_only": "true"},
    )

    assert baseline.status_code == 200
    assert explicit_default.status_code == 200
    assert vegetarian.status_code == 200

    # Omitting the preference must preserve the previous search behavior.
    assert baseline.json() == explicit_default.json()

    baseline_results = {
        item["id"]: item
        for item in baseline.json()["results"]
    }
    vegetarian_results = vegetarian.json()["results"]

    assert vegetarian_results
    assert all(
        item["id"] in baseline_results
        for item in vegetarian_results
    )

    reduced_at_least_once = False

    for item in vegetarian_results:
        actual_veg_count = db_session.scalar(
            select(func.count(Dish.id)).where(
                Dish.restaurant_id == item["id"],
                Dish.veg_type == "veg",
            )
        )

        assert item["eligible_dish_count"] == actual_veg_count
        assert actual_veg_count > 0

        original_count = baseline_results[item["id"]]["eligible_dish_count"]
        assert actual_veg_count <= original_count

        if actual_veg_count < original_count:
            reduced_at_least_once = True

    assert reduced_at_least_once, (
        "Expected at least one restaurant to have non-vegetarian dishes "
        "excluded by veg_only."
    )
