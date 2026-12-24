"""Signup, login and current-user endpoints."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.models.identity import (
    AccountType,
    User,
    UserProfile,
)
from backend.app.schemas.auth import (
    AuthResponse,
    LoginRequest,
    SignupRequest,
    UserPublic,
)
from backend.app.services.auth import (
    create_access_token,
    get_current_user,
    hash_password,
    normalize_email,
    verify_password,
)


router = APIRouter(prefix="/api/auth", tags=["Authentication"])


def public_user(user: User) -> UserPublic:
    profile = user.profile

    return UserPublic(
        id=user.id,
        email=user.email,
        diet=profile.diet,
        preferred_budget=profile.preferred_budget,
    )


@router.post(
    "/signup",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(
    payload: SignupRequest,
    db: Session = Depends(get_db),
) -> AuthResponse:
    email = normalize_email(str(payload.email))

    existing_user = db.scalar(
        select(User.id).where(User.email == email)
    )

    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        account_type=AccountType.REGISTERED.value,
        email=email,
        password_hash=hash_password(payload.password),
    )

    try:
        db.add(user)
        db.flush()

        profile = UserProfile(
            user_id=user.id,
            diet=payload.diet.value,
            preferred_budget=payload.preferred_budget,
        )
        db.add(profile)
        db.flush()

        raw_token, expires_at = create_access_token(db, user)
        db.commit()
        db.refresh(user)

        return AuthResponse(
            access_token=raw_token,
            expires_at=expires_at,
            user=public_user(user),
        )

    except IntegrityError as exc:
        db.rollback()

        if "uq_users_email" in str(exc.orig):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            ) from None

        raise


@router.post("/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> AuthResponse:
    email = normalize_email(str(payload.email))

    user = db.scalar(
        select(User).where(
            User.email == email,
            User.account_type == AccountType.REGISTERED.value,
        )
    )

    if (
        user is None
        or user.password_hash is None
        or not verify_password(payload.password, user.password_hash)
        or not user.is_active
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    raw_token, expires_at = create_access_token(db, user)
    db.commit()

    return AuthResponse(
        access_token=raw_token,
        expires_at=expires_at,
        user=public_user(user),
    )


@router.get("/me", response_model=UserPublic)
def me(
    current_user: User = Depends(get_current_user),
) -> UserPublic:
    return public_user(current_user)
