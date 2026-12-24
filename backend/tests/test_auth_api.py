"""Integration tests for signup, login and bearer-token authentication."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import engine, get_db
from backend.app.main import app
from backend.app.models.identity import ApiToken, User
from backend.app.services.auth import hash_access_token, verify_password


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


def signup_payload(email=None):
    return {
        "email": email or f"test-{uuid4().hex}@example.com",
        "password": "Secure-Test-Password-123!",
        "diet": "veg",
        "preferred_budget": 500,
    }


def create_registered_user(client, db_session):
    payload = signup_payload()
    response = client.post("/api/auth/signup", json=payload)

    assert response.status_code == 201
    return payload, response.json()


def get_token_row(db_session, raw_token):
    return db_session.scalar(
        select(ApiToken).where(
            ApiToken.token_hash == hash_access_token(raw_token)
        )
    )


def test_signup_creates_user_profile_and_hashed_token(client, db_session):
    payload = signup_payload()

    response = client.post("/api/auth/signup", json=payload)

    assert response.status_code == 201
    data = response.json()

    assert data["access_token"].startswith("tg_")
    assert data["token_type"] == "bearer"
    assert data["user"]["email"] == payload["email"]
    assert data["user"]["diet"] == "veg"
    assert float(data["user"]["preferred_budget"]) == 500.00

    user = db_session.scalar(
        select(User).where(User.email == payload["email"])
    )

    assert user is not None
    assert user.password_hash != payload["password"]
    assert user.password_hash.startswith("$argon2id$")
    assert verify_password(payload["password"], user.password_hash)

    token = get_token_row(db_session, data["access_token"])
    assert token is not None
    assert token.token_hash != data["access_token"]
    assert len(token.token_hash) == 64


def test_signup_normalizes_email_and_rejects_duplicate(client):
    email = f"Duplicate-{uuid4().hex}@Example.com"

    first = client.post(
        "/api/auth/signup",
        json=signup_payload(email),
    )
    second = client.post(
        "/api/auth/signup",
        json=signup_payload(email.upper()),
    )

    assert first.status_code == 201
    assert second.status_code == 409


def test_signup_rejects_invalid_email_and_short_password(client):
    invalid_email = signup_payload("not-an-email")
    short_password = signup_payload()
    short_password["password"] = "short"

    assert client.post(
        "/api/auth/signup",
        json=invalid_email,
    ).status_code == 422

    assert client.post(
        "/api/auth/signup",
        json=short_password,
    ).status_code == 422


def test_login_accepts_correct_credentials_and_rejects_wrong_password(client):
    payload, signup_data = create_registered_user(client, None)

    success = client.post(
        "/api/auth/login",
        json={
            "email": payload["email"],
            "password": payload["password"],
        },
    )

    assert success.status_code == 200
    assert success.json()["access_token"] != signup_data["access_token"]

    failure = client.post(
        "/api/auth/login",
        json={
            "email": payload["email"],
            "password": "Wrong-Password-123!",
        },
    )

    assert failure.status_code == 401


def test_login_rejects_unknown_email(client):
    response = client.post(
        "/api/auth/login",
        json={
            "email": f"missing-{uuid4().hex}@example.com",
            "password": "Secure-Test-Password-123!",
        },
    )

    assert response.status_code == 401


def test_me_requires_authentication(client):
    assert client.get("/api/auth/me").status_code == 401

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer invalid-token"},
    )

    assert response.status_code == 401


def test_me_accepts_valid_token_and_updates_last_used(client, db_session):
    _, data = create_registered_user(client, db_session)
    raw_token = data["access_token"]

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {raw_token}"},
    )

    assert response.status_code == 200
    assert response.json()["id"] == data["user"]["id"]
    assert response.json()["email"] == data["user"]["email"]

    token = get_token_row(db_session, raw_token)
    assert token is not None
    assert token.last_used_at is not None


def test_me_rejects_revoked_token(client, db_session):
    _, data = create_registered_user(client, db_session)
    token = get_token_row(db_session, data["access_token"])

    token.revoked_at = datetime.now(timezone.utc)
    db_session.commit()

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )

    assert response.status_code == 401


def test_me_rejects_expired_token(client, db_session):
    _, data = create_registered_user(client, db_session)
    token = get_token_row(db_session, data["access_token"])

    now = datetime.now(timezone.utc)
    token.created_at = now - timedelta(days=60)
    token.expires_at = now - timedelta(days=1)
    db_session.commit()

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )

    assert response.status_code == 401


def test_me_rejects_inactive_user(client, db_session):
    _, data = create_registered_user(client, db_session)

    user = db_session.scalar(
        select(User).where(User.id == data["user"]["id"])
    )
    user.is_active = False
    db_session.commit()

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )

    assert response.status_code == 401


def test_me_rejects_wrong_token_type(client, db_session):
    _, data = create_registered_user(client, db_session)
    token = get_token_row(db_session, data["access_token"])

    token.token_type = "EVALUATION"
    db_session.commit()

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )

    assert response.status_code == 401
