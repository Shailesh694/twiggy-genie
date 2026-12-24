"""Customer identity, profile, address, allergen and API token models."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import Enum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database.base import Base


class AccountType(str, Enum):
    REGISTERED = "REGISTERED"
    EVALUATION = "EVALUATION"


class DietType(str, Enum):
    VEG = "veg"
    JAIN = "jain"
    EGGETARIAN = "eggetarian"
    NONVEG = "nonveg"


class TokenType(str, Enum):
    USER = "USER"
    EVALUATION = "EVALUATION"


class User(Base):
    __tablename__ = "users"

    __table_args__ = (
        CheckConstraint(
            "account_type IN ('REGISTERED', 'EVALUATION')",
            name="ck_users_account_type",
        ),
        CheckConstraint(
            "(email IS NULL OR email = lower(btrim(email)))",
            name="ck_users_email_normalized",
        ),
        CheckConstraint(
            "(account_type = 'EVALUATION' AND email IS NULL "
            "AND password_hash IS NULL) OR "
            "(account_type = 'REGISTERED' AND email IS NOT NULL "
            "AND password_hash IS NOT NULL "
            "AND char_length(btrim(password_hash)) > 0)",
            name="ck_users_account_credentials",
        ),
        Index(
            "uq_users_email",
            "email",
            unique=True,
            postgresql_where=text("email IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    account_type: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )

    email: Mapped[str | None] = mapped_column(
        String(254),
        nullable=True,
    )

    password_hash: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    profile: Mapped[UserProfile | None] = relationship(
        "UserProfile",
        back_populates="user",
        cascade="all, delete-orphan",
        uselist=False,
    )

    addresses: Mapped[list[Address]] = relationship(
        "Address",
        back_populates="user",
        cascade="all, delete-orphan",
    )

    api_tokens: Mapped[list[ApiToken]] = relationship(
        "ApiToken",
        back_populates="user",
        cascade="all, delete-orphan",
    )

    allergen_links: Mapped[list[UserAllergen]] = relationship(
        "UserAllergen",
        back_populates="user",
        cascade="all, delete-orphan",
    )


class UserProfile(Base):
    __tablename__ = "user_profiles"

    __table_args__ = (
        CheckConstraint(
            "diet IN ('veg', 'jain', 'eggetarian', 'nonveg')",
            name="ck_user_profiles_diet",
        ),
        CheckConstraint(
            "preferred_budget IS NULL OR preferred_budget >= 0",
            name="ck_user_profiles_budget",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )

    diet: Mapped[str] = mapped_column(
        String(12),
        nullable=False,
        default=DietType.NONVEG.value,
        server_default=text("'nonveg'"),
    )

    preferred_budget: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 2),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    user: Mapped[User] = relationship(
        "User",
        back_populates="profile",
    )


class Address(Base):
    __tablename__ = "addresses"

    __table_args__ = (
        CheckConstraint(
            "lat BETWEEN -90 AND 90",
            name="ck_addresses_latitude",
        ),
        CheckConstraint(
            "lng BETWEEN -180 AND 180",
            name="ck_addresses_longitude",
        ),
        CheckConstraint(
            "version >= 1",
            name="ck_addresses_version",
        ),
        Index("ix_addresses_user_id", "user_id"),
        Index(
            "uq_addresses_one_default_per_user",
            "user_id",
            unique=True,
            postgresql_where=text(
                "is_default IS TRUE AND is_active IS TRUE"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    label: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="Home",
        server_default=text("'Home'"),
    )

    address_line1: Mapped[str] = mapped_column(
        String(240),
        nullable=False,
    )

    address_line2: Mapped[str | None] = mapped_column(
        String(240),
        nullable=True,
    )

    locality: Mapped[str | None] = mapped_column(
        String(120),
        nullable=True,
    )

    city: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
    )

    state: Mapped[str | None] = mapped_column(
        String(80),
        nullable=True,
    )

    postal_code: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
    )

    country: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        default="India",
        server_default=text("'India'"),
    )

    lat: Mapped[Decimal] = mapped_column(
        Numeric(9, 6),
        nullable=False,
    )

    lng: Mapped[Decimal] = mapped_column(
        Numeric(9, 6),
        nullable=False,
    )

    is_default: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    user: Mapped[User] = relationship(
        "User",
        back_populates="addresses",
    )


class ApiToken(Base):
    __tablename__ = "api_tokens"

    __table_args__ = (
        UniqueConstraint(
            "token_hash",
            name="uq_api_tokens_token_hash",
        ),
        CheckConstraint(
            "token_hash ~ '^[0-9a-f]{64}$'",
            name="ck_api_tokens_hash_format",
        ),
        CheckConstraint(
            "token_type IN ('USER', 'EVALUATION')",
            name="ck_api_tokens_type",
        ),
        CheckConstraint(
            "expires_at > created_at",
            name="ck_api_tokens_expiry",
        ),
        Index(
            "ix_api_tokens_user_expiry",
            "user_id",
            "expires_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Store only the SHA-256 hash. Never store the original bearer token.
    token_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    token_type: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped[User] = relationship(
        "User",
        back_populates="api_tokens",
    )


class UserAllergen(Base):
    __tablename__ = "user_allergens"

    __table_args__ = (
        PrimaryKeyConstraint(
            "user_id",
            "allergen_code",
            name="pk_user_allergens",
        ),
        Index(
            "ix_user_allergens_allergen_code",
            "allergen_code",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    allergen_code: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("allergen_catalog.code", ondelete="RESTRICT"),
        nullable=False,
    )

    user: Mapped[User] = relationship(
        "User",
        back_populates="allergen_links",
    )

    allergen: Mapped["AllergenCatalog"] = relationship(
        "AllergenCatalog",
    )
