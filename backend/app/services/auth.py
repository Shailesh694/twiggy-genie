"""Password hashing, bearer token creation and authentication."""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.app.database.session import get_db
from backend.app.models.identity import ApiToken, TokenType, User


password_hasher = PasswordHash.recommended()
bearer_scheme = HTTPBearer(auto_error=False)

TOKEN_LIFETIME_DAYS = 30


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return password_hasher.verify(password, password_hash)


def hash_access_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_access_token(db: Session, user: User) -> tuple[str, datetime]:
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=TOKEN_LIFETIME_DAYS)

    raw_token = "tg_" + secrets.token_urlsafe(32)

    db.add(
        ApiToken(
            user_id=user.id,
            token_hash=hash_access_token(raw_token),
            token_type=TokenType.USER.value,
            created_at=now,
            expires_at=expires_at,
        )
    )

    return raw_token, expires_at


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication token.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized

    token_hash = hash_access_token(credentials.credentials)
    now = datetime.now(timezone.utc)

    token = db.scalar(
        select(ApiToken)
        .options(
            joinedload(ApiToken.user).joinedload(User.profile)
        )
        .where(ApiToken.token_hash == token_hash)
    )

    if (
        token is None
        or token.token_type != TokenType.USER.value
        or token.revoked_at is not None
        or token.expires_at <= now
        or not token.user.is_active
        or token.user.account_type != "REGISTERED"
    ):
        raise unauthorized

    token.last_used_at = now
    db.commit()

    return token.user
