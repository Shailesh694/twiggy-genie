"""Dataset import provenance and integrity metadata."""

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Identity,
    Integer,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.database.base import Base


_SHA256_PATTERN = "^[0-9a-f]{64}$"


class SeedMeta(Base):
    """Records the exact dataset version imported into the database."""

    __tablename__ = "seed_meta"

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_seed_meta"),

        UniqueConstraint(
            "dataset_id",
            name="uq_seed_meta_dataset_id",
        ),

        CheckConstraint(
            "char_length(btrim(dataset_id)) > 0",
            name="ck_seed_meta_dataset_id_not_blank",
        ),

        CheckConstraint(
            f"restaurants_json_sha256 ~ '{_SHA256_PATTERN}'",
            name="ck_seed_meta_restaurants_sha256_format",
        ),

        CheckConstraint(
            f"dishes_json_sha256 ~ '{_SHA256_PATTERN}'",
            name="ck_seed_meta_dishes_sha256_format",
        ),

        CheckConstraint(
            f"intents_json_sha256 ~ '{_SHA256_PATTERN}'",
            name="ck_seed_meta_intents_sha256_format",
        ),

        CheckConstraint(
            "restaurant_count >= 0",
            name="ck_seed_meta_restaurant_count_nonnegative",
        ),

        CheckConstraint(
            "dish_count >= 0",
            name="ck_seed_meta_dish_count_nonnegative",
        ),

        CheckConstraint(
            "dish_allergen_count >= 0",
            name="ck_seed_meta_dish_allergen_count_nonnegative",
        ),

        CheckConstraint(
            "intent_count >= 0",
            name="ck_seed_meta_intent_count_nonnegative",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        Identity(),
        nullable=False,
    )

    dataset_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    restaurants_json_sha256: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    dishes_json_sha256: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    intents_json_sha256: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    restaurant_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    dish_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    dish_allergen_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    intent_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    def __repr__(self) -> str:
        return (
            f"SeedMeta(dataset_id={self.dataset_id!r}, "
            f"imported_at={self.imported_at!r})"
        )
