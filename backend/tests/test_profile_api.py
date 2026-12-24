"""Integration tests for profile, allergen and address APIs."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import engine, get_db
from backend.app.main import app
from backend.app.models.identity import Address, UserAllergen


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


def register_user(client):
    response = client.post(
        "/api/auth/signup",
        json={
            "email": f"profile-{uuid4().hex}@example.com",
            "password": "Secure-Test-Password-123!",
            "diet": "veg",
            "preferred_budget": 500,
        },
    )
    assert response.status_code == 201
    return response.json()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def address_payload(**overrides):
    payload = {
        "label": "Home",
        "address_line1": "12 Test Street",
        "address_line2": None,
        "locality": "Test Locality",
        "city": "Pune",
        "state": "Maharashtra",
        "postal_code": "411001",
        "country": "India",
        "lat": "18.520400",
        "lng": "73.856700",
        "is_default": False,
    }
    payload.update(overrides)
    return payload


def add_address(client, token, **overrides):
    response = client.post(
        "/api/addresses",
        headers=auth(token),
        json=address_payload(**overrides),
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_profile_requires_authentication(client):
    assert client.get("/api/profile").status_code == 401
    assert client.patch(
        "/api/profile",
        json={"diet": "jain"},
    ).status_code == 401


def test_profile_can_be_read_and_updated(client):
    user = register_user(client)
    headers = auth(user["access_token"])

    read_response = client.get("/api/profile", headers=headers)
    assert read_response.status_code == 200
    assert read_response.json()["diet"] == "veg"

    update_response = client.patch(
        "/api/profile",
        headers=headers,
        json={
            "diet": "jain",
            "preferred_budget": None,
        },
    )

    assert update_response.status_code == 200
    assert update_response.json()["diet"] == "jain"
    assert update_response.json()["preferred_budget"] is None


def test_profile_rejects_empty_or_null_diet_update(client):
    user = register_user(client)
    headers = auth(user["access_token"])

    empty = client.patch("/api/profile", headers=headers, json={})
    null_diet = client.patch(
        "/api/profile",
        headers=headers,
        json={"diet": None},
    )

    assert empty.status_code == 422
    assert null_diet.status_code == 422


def test_allergen_preferences_can_be_replaced(client, db_session):
    user = register_user(client)
    headers = auth(user["access_token"])

    first = client.put(
        "/api/profile/allergens",
        headers=headers,
        json={"allergens": ["dairy", "peanut"]},
    )

    assert first.status_code == 200
    assert first.json()["allergens"] == ["dairy", "peanut"]

    second = client.put(
        "/api/profile/allergens",
        headers=headers,
        json={"allergens": ["soy"]},
    )

    assert second.status_code == 200
    assert second.json()["allergens"] == ["soy"]

    stored = db_session.scalars(
        select(UserAllergen).where(
            UserAllergen.user_id == UUID(user["user"]["id"])
        )
    ).all()

    assert [item.allergen_code for item in stored] == ["soy"]


def test_allergen_preferences_reject_unknown_codes_without_overwriting(
    client,
):
    user = register_user(client)
    headers = auth(user["access_token"])

    client.put(
        "/api/profile/allergens",
        headers=headers,
        json={"allergens": ["dairy"]},
    )

    invalid = client.put(
        "/api/profile/allergens",
        headers=headers,
        json={"allergens": ["not_a_real_allergen"]},
    )

    current = client.get(
        "/api/profile/allergens",
        headers=headers,
    )

    assert invalid.status_code == 422
    assert current.json()["allergens"] == ["dairy"]


def test_first_address_becomes_default_and_second_does_not(
    client,
    db_session,
):
    user = register_user(client)
    token = user["access_token"]

    first = add_address(client, token)
    second = add_address(
        client,
        token,
        label="Office",
        address_line1="99 Office Road",
        is_default=False,
    )

    assert first["is_default"] is True
    assert second["is_default"] is False

    addresses = client.get(
        "/api/addresses",
        headers=auth(token),
    )

    assert addresses.status_code == 200
    assert len(addresses.json()) == 2

    stored = db_session.scalars(
        select(Address).where(
            Address.user_id == user["user"]["id"],
            Address.is_active.is_(True),
            Address.is_default.is_(True),
        )
    ).all()

    assert len(stored) == 1


def test_setting_default_address_switches_default_and_versions(
    client,
    db_session,
):
    user = register_user(client)
    token = user["access_token"]

    first = add_address(client, token)
    second = add_address(
        client,
        token,
        label="Office",
        address_line1="99 Office Road",
    )

    response = client.put(
        f"/api/addresses/{second['id']}/default",
        headers=auth(token),
        json={"version": second["version"]},
    )

    assert response.status_code == 200
    assert response.json()["is_default"] is True
    assert response.json()["version"] == 2

    db_session.expire_all()

    first_row = db_session.get(Address, UUID(first["id"]))
    second_row = db_session.get(Address, UUID(second["id"]))

    assert first_row.is_default is False
    assert first_row.version == 2
    assert second_row.is_default is True

    defaults = db_session.scalars(
        select(Address).where(
            Address.user_id == user["user"]["id"],
            Address.is_active.is_(True),
            Address.is_default.is_(True),
        )
    ).all()

    assert len(defaults) == 1


def test_address_patch_uses_optimistic_version(client):
    user = register_user(client)
    token = user["access_token"]
    address = add_address(client, token)

    updated = client.patch(
        f"/api/addresses/{address['id']}",
        headers=auth(token),
        json={
            "version": 1,
            "city": "Mumbai",
        },
    )

    assert updated.status_code == 200
    assert updated.json()["city"] == "Mumbai"
    assert updated.json()["version"] == 2

    stale = client.patch(
        f"/api/addresses/{address['id']}",
        headers=auth(token),
        json={
            "version": 1,
            "city": "Delhi",
        },
    )

    assert stale.status_code == 409
    assert stale.json()["detail"]["current_version"] == 2


def test_address_cannot_be_accessed_by_another_user(client):
    first_user = register_user(client)
    second_user = register_user(client)

    address = add_address(
        client,
        first_user["access_token"],
    )

    headers = auth(second_user["access_token"])
    address_url = f"/api/addresses/{address['id']}"

    read = client.get(
        "/api/addresses",
        headers=headers,
    )

    patch = client.patch(
        address_url,
        headers=headers,
        json={"version": 1, "city": "Delhi"},
    )

    delete = client.delete(
        address_url,
        headers=headers,
        params={"version": 1},
    )

    assert read.status_code == 200
    assert read.json() == []
    assert patch.status_code == 404
    assert delete.status_code == 404


def test_deleting_default_promotes_oldest_remaining_address(
    client,
    db_session,
):
    user = register_user(client)
    token = user["access_token"]

    first = add_address(client, token)
    second = add_address(
        client,
        token,
        label="Office",
        address_line1="99 Office Road",
    )

    deleted = client.delete(
        f"/api/addresses/{first['id']}",
        headers=auth(token),
        params={"version": first["version"]},
    )

    assert deleted.status_code == 200
    assert deleted.json()["deactivated"] is True
    assert deleted.json()["promoted_default_id"] == second["id"]

    db_session.expire_all()

    first_row = db_session.get(Address, UUID(first["id"]))
    second_row = db_session.get(Address, UUID(second["id"]))

    assert first_row.is_active is False
    assert first_row.is_default is False
    assert second_row.is_active is True
    assert second_row.is_default is True


def test_address_listing_excludes_deactivated_addresses(client):
    user = register_user(client)
    token = user["access_token"]
    address = add_address(client, token)

    deleted = client.delete(
        f"/api/addresses/{address['id']}",
        headers=auth(token),
        params={"version": address["version"]},
    )
    assert deleted.status_code == 200

    listed = client.get(
        "/api/addresses",
        headers=auth(token),
    )

    assert listed.status_code == 200
    assert listed.json() == []