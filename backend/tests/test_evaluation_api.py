"""Integration and security tests for evaluation identity provisioning."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.database.session import engine, get_db
from backend.app.main import app
from backend.app.models.identity import (
    AccountType,
    Address,
    ApiToken,
    TokenType,
    User,
    UserAllergen,
    UserProfile,
)
from backend.app.services.auth import (
    get_current_principal,
    get_current_user,
    hash_access_token,
)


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


def evaluation_payload(**overrides):
    payload = {
        "diet": "veg",
        "allergens": ["peanut"],
        "city": "Bengaluru",
        "budget": 500,
    }
    payload.update(overrides)
    return payload


def create_evaluation_token(client, **overrides):
    response = client.post(
        "/api/eval/token",
        json=evaluation_payload(**overrides),
    )
    assert response.status_code == 201, response.text
    return response.json()["token"]


def get_token_row(db_session, raw_token):
    return db_session.scalar(
        select(ApiToken).where(
            ApiToken.token_hash == hash_access_token(raw_token)
        )
    )


def credentials(raw_token):
    return HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials=raw_token,
    )


def test_eval_token_creates_complete_evaluation_identity(client, db_session):
    raw_token = create_evaluation_token(
        client,
        diet="jain",
        allergens=[" PEANUT ", "dairy", "peanut"],
        city=" bengaluru ",
        budget=550,
    )

    assert raw_token.startswith("tg_")

    token = get_token_row(db_session, raw_token)
    assert token is not None
    assert token.token_type == TokenType.EVALUATION.value
    assert token.token_hash != raw_token
    assert len(token.token_hash) == 64

    user = db_session.get(User, token.user_id)
    assert user is not None
    assert user.account_type == AccountType.EVALUATION.value
    assert user.email is None
    assert user.password_hash is None
    assert user.is_active is True

    profile = db_session.get(UserProfile, user.id)
    assert profile is not None
    assert profile.diet == "jain"
    assert profile.preferred_budget == 550

    allergens = db_session.scalars(
        select(UserAllergen.allergen_code)
        .where(UserAllergen.user_id == user.id)
        .order_by(UserAllergen.allergen_code)
    ).all()

    assert list(allergens) == ["dairy", "peanut"]

    address = db_session.scalar(
        select(Address).where(Address.user_id == user.id)
    )

    assert address is not None
    assert address.city == "Bengaluru"
    assert address.state == "Karnataka"
    assert address.country == "India"
    assert address.is_default is True
    assert address.is_active is True
    assert address.lat == Decimal("12.968010")
    assert address.lng == Decimal("77.587100")
    assert "Synthetic" in address.address_line1
    assert "Not a residential" in address.address_line2


def test_evaluation_token_expires_after_24_hours(client, db_session):
    raw_token = create_evaluation_token(client)

    token = get_token_row(db_session, raw_token)
    assert token is not None

    lifetime = token.expires_at - token.created_at

    assert timedelta(hours=23, minutes=59) <= lifetime
    assert lifetime <= timedelta(hours=24, seconds=2)


@pytest.mark.parametrize(
    ("city", "latitude", "longitude", "state"),
    [
        ("Bengaluru", 12.968010, 77.587100, "Karnataka"),
        ("Chennai", 13.068930, 80.274670, "Tamil Nadu"),
        ("Delhi", 28.622480, 77.214570, "Delhi"),
        ("Hyderabad", 17.389230, 78.480360, "Telangana"),
        ("Mumbai", 19.058970, 72.878220, "Maharashtra"),
        ("Pune", 18.511590, 73.874470, "Maharashtra"),
    ],
)
def test_all_supported_cities_use_dataset_centroids(
    client,
    db_session,
    city,
    latitude,
    longitude,
    state,
):
    raw_token = create_evaluation_token(client, city=city)

    token = get_token_row(db_session, raw_token)
    address = db_session.scalar(
        select(Address).where(Address.user_id == token.user_id)
    )

    assert address.city == city
    assert address.state == state
    assert float(address.lat) == pytest.approx(latitude)
    assert float(address.lng) == pytest.approx(longitude)


def test_city_name_is_case_insensitive(client, db_session):
    raw_token = create_evaluation_token(
        client,
        city="  mUmBaI  ",
    )

    token = get_token_row(db_session, raw_token)
    address = db_session.scalar(
        select(Address).where(Address.user_id == token.user_id)
    )

    assert address.city == "Mumbai"


def test_unsupported_city_is_rejected(client, db_session):
    before = db_session.scalar(select(func.count(User.id)))

    response = client.post(
        "/api/eval/token",
        json=evaluation_payload(city="Kolkata"),
    )

    assert response.status_code == 422

    # A rejected request must not create a partial identity. Compare against
    # the pre-request count so the test is independent of any pre-existing
    # accounts in the shared development database.
    after = db_session.scalar(select(func.count(User.id)))
    assert after == before


def test_unknown_allergen_is_rejected_without_partial_identity(
    client,
    db_session,
):
    before = db_session.scalar(select(func.count(User.id)))

    response = client.post(
        "/api/eval/token",
        json=evaluation_payload(
            allergens=["peanut", "unknown_allergen"],
        ),
    )

    assert response.status_code == 422
    assert "unknown_allergen" in str(response.json())

    # A rejected request must not create a partial identity. Compare against
    # the pre-request count so the test is independent of any pre-existing
    # accounts in the shared development database.
    after = db_session.scalar(select(func.count(User.id)))
    assert after == before


def test_empty_allergens_and_missing_budget_are_supported(
    client,
    db_session,
):
    raw_token = create_evaluation_token(
        client,
        allergens=[],
        budget=None,
    )

    token = get_token_row(db_session, raw_token)
    profile = db_session.get(UserProfile, token.user_id)

    assert profile.preferred_budget is None

    allergens = db_session.scalars(
        select(UserAllergen).where(
            UserAllergen.user_id == token.user_id
        )
    ).all()

    assert allergens == []


def test_invalid_diet_is_rejected(client, db_session):
    before = db_session.scalar(select(func.count(User.id)))

    response = client.post(
        "/api/eval/token",
        json=evaluation_payload(diet="pescatarian"),
    )

    assert response.status_code == 422

    # A rejected request must not create a partial identity. Compare against
    # the pre-request count so the test is independent of any pre-existing
    # accounts in the shared development database.
    after = db_session.scalar(select(func.count(User.id)))
    assert after == before


def test_budget_must_be_nonnegative_and_within_column_range(client):
    negative = client.post(
        "/api/eval/token",
        json=evaluation_payload(budget=-1),
    )
    excessive = client.post(
        "/api/eval/token",
        json=evaluation_payload(budget="100000000"),
    )

    assert negative.status_code == 422
    assert excessive.status_code == 422


def test_each_request_creates_a_fresh_identity_and_token(
    client,
    db_session,
):
    first_token = create_evaluation_token(client)
    second_token = create_evaluation_token(client)

    assert first_token != second_token

    first = get_token_row(db_session, first_token)
    second = get_token_row(db_session, second_token)

    assert first.user_id != second.user_id
    assert first.token_hash != second.token_hash


def test_evaluation_token_authenticates_mcp_principal(
    client,
    db_session,
):
    raw_token = create_evaluation_token(client)

    principal = get_current_principal(
        credentials(raw_token),
        db_session,
    )

    assert principal.account_type == AccountType.EVALUATION.value
    assert principal.profile is not None

    token = get_token_row(db_session, raw_token)
    assert token.last_used_at is not None


def test_registered_token_also_authenticates_mcp_principal(
    client,
    db_session,
):
    signup = client.post(
        "/api/auth/signup",
        json={
            "email": f"mcp-{uuid4().hex}@example.com",
            "password": "Secure-Test-Password-123!",
            "diet": "veg",
        },
    )

    assert signup.status_code == 201

    principal = get_current_principal(
        credentials(signup.json()["access_token"]),
        db_session,
    )

    assert principal.account_type == AccountType.REGISTERED.value


def test_evaluation_token_cannot_access_registered_user_endpoints(client):
    raw_token = create_evaluation_token(client)
    headers = {"Authorization": f"Bearer {raw_token}"}

    auth_me = client.get("/api/auth/me", headers=headers)
    profile = client.get("/api/profile", headers=headers)
    addresses = client.get("/api/addresses", headers=headers)

    assert auth_me.status_code == 401
    assert profile.status_code == 401
    assert addresses.status_code == 401


def test_mcp_principal_rejects_token_account_type_mismatch(
    client,
    db_session,
):
    raw_token = create_evaluation_token(client)
    token = get_token_row(db_session, raw_token)

    token.token_type = TokenType.USER.value
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        get_current_principal(
            credentials(raw_token),
            db_session,
        )

    assert exc_info.value.status_code == 401


def test_mcp_principal_rejects_expired_evaluation_token(
    client,
    db_session,
):
    raw_token = create_evaluation_token(client)
    token = get_token_row(db_session, raw_token)

    now = datetime.now(timezone.utc)

    # Keep expires_at > created_at while making both timestamps historical.
    token.created_at = now - timedelta(days=2)
    token.expires_at = now - timedelta(days=1)
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        get_current_principal(
            credentials(raw_token),
            db_session,
        )

    assert exc_info.value.status_code == 401


def test_registered_user_dependency_rejects_evaluation_token(
    client,
    db_session,
):
    raw_token = create_evaluation_token(client)

    with pytest.raises(HTTPException) as exc_info:
        get_current_user(
            credentials(raw_token),
            db_session,
        )

    assert exc_info.value.status_code == 401


def test_evaluation_token_requires_no_login_or_existing_account(client):
    response = client.post(
        "/api/eval/token",
        json=evaluation_payload(),
    )

    assert response.status_code == 201
    assert response.json()["token"]