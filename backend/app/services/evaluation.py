"""Atomic creation of isolated evaluation identities and bearer tokens."""

import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.cities import CITY_CENTROIDS, CITY_STATES
from backend.app.models.allergen import AllergenCatalog
from backend.app.models.identity import (
    AccountType,
    Address,
    ApiToken,
    DietType,
    TokenType,
    User,
    UserAllergen,
    UserProfile,
)
from backend.app.services.auth import hash_access_token


EVALUATION_TOKEN_LIFETIME = timedelta(hours=24)


class UnsupportedEvaluationAllergens(ValueError):
    """Raised when an evaluation request contains unknown allergen codes."""

    def __init__(self, codes: list[str]):
        self.codes = codes
        super().__init__("Unsupported allergen codes.")


def provision_evaluation_identity(
    db: Session,
    *,
    diet: DietType,
    allergens: list[str],
    city: str,
    budget: Decimal | None,
) -> str:
    """Create a fresh evaluation user, profile, address and token atomically.

    The address is synthetic and uses the selected dataset city's centroid.
    Only a SHA-256 token hash is stored in the database.
    """
    now = datetime.now(timezone.utc)
    expires_at = now + EVALUATION_TOKEN_LIFETIME
    raw_token = "tg_" + secrets.token_urlsafe(32)

    latitude, longitude = CITY_CENTROIDS[city]
    state = CITY_STATES[city]
    codes = sorted(set(allergens))

    try:
        if codes:
            known_codes = set(
                db.scalars(
                    select(AllergenCatalog.code).where(
                        AllergenCatalog.code.in_(codes)
                    )
                ).all()
            )

            unknown_codes = sorted(set(codes) - known_codes)

            if unknown_codes:
                raise UnsupportedEvaluationAllergens(unknown_codes)

        user = User(
            account_type=AccountType.EVALUATION.value,
            email=None,
            password_hash=None,
            is_active=True,
        )
        db.add(user)
        db.flush()

        profile = UserProfile(
            user_id=user.id,
            diet=diet.value,
            preferred_budget=budget,
        )

        # This is deliberately labelled synthetic. It is not a real street
        # address and must not be represented as user-provided GPS data.
        address = Address(
            user_id=user.id,
            label="Evaluation",
            address_line1="Synthetic dataset city-centroid location",
            address_line2="Not a residential or verified delivery address",
            locality="Dataset evaluation centroid",
            city=city,
            state=state,
            postal_code=None,
            country="India",
            lat=latitude,
            lng=longitude,
            is_default=True,
            is_active=True,
            version=1,
        )

        allergen_links = [
            UserAllergen(
                user_id=user.id,
                allergen_code=code,
            )
            for code in codes
        ]

        token = ApiToken(
            user_id=user.id,
            token_hash=hash_access_token(raw_token),
            token_type=TokenType.EVALUATION.value,
            created_at=now,
            expires_at=expires_at,
        )

        db.add(profile)
        db.add(address)
        db.add_all(allergen_links)
        db.add(token)

        # One commit: no partially-created evaluation identity.
        db.commit()

        return raw_token

    except Exception:
        db.rollback()
        raise