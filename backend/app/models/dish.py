"""Dish catalog model and dataset classification enums."""

from __future__ import annotations

from decimal import Decimal
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database.base import Base


class VegType(str, Enum):
    VEG = "veg"
    EGG = "egg"
    NONVEG = "nonveg"


class AllergenInfoStatus(str, Enum):
    DECLARED = "DECLARED"
    UNSPECIFIED = "UNSPECIFIED"


class Dish(Base):
    """One menu item from the original dataset."""

    __tablename__ = "dishes"

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_dishes"),

        CheckConstraint(
            "id ~ '^D[0-9]{4}$'",
            name="ck_dishes_id_format",
        ),
        CheckConstraint(
            "char_length(btrim(name)) > 0",
            name="ck_dishes_name_not_blank",
        ),
        CheckConstraint(
            "veg_type IN ('veg', 'egg', 'nonveg')",
            name="ck_dishes_veg_type_allowed",
        ),
        CheckConstraint(
            "NOT jain_friendly OR veg_type = 'veg'",
            name="ck_dishes_jain_implies_veg",
        ),
        CheckConstraint(
            "spice_level BETWEEN 0 AND 5",
            name="ck_dishes_spice_level_range",
        ),
        CheckConstraint(
            "price > 0",
            name="ck_dishes_price_positive",
        ),
        CheckConstraint(
            "prep_minutes > 0",
            name="ck_dishes_prep_minutes_positive",
        ),
        CheckConstraint(
            "rating BETWEEN 0 AND 5",
            name="ck_dishes_rating_range",
        ),
        CheckConstraint(
            "allergen_info_status IN ('DECLARED', 'UNSPECIFIED')",
            name="ck_dishes_allergen_info_status_allowed",
        ),

        Index("ix_dishes_restaurant_id", "restaurant_id"),
    )

    id: Mapped[str] = mapped_column(
        String(5),
        nullable=False,
    )

    restaurant_id: Mapped[str] = mapped_column(
        String(10),
        ForeignKey(
            "restaurants.id",
            ondelete="RESTRICT",
            name="fk_dishes_restaurant_id_restaurants",
        ),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(160),
        nullable=False,
    )

    veg_type: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
    )

    jain_friendly: Mapped[bool] = mapped_column(nullable=False)

    spice_level: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
    )

    price: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
    )

    prep_minutes: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
    )

    rating: Mapped[Decimal] = mapped_column(
        Numeric(3, 2),
        nullable=False,
    )

    allergen_info_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=AllergenInfoStatus.UNSPECIFIED.value,
        server_default=text("'UNSPECIFIED'"),
    )

    restaurant: Mapped["Restaurant"] = relationship(
        "Restaurant",
        back_populates="dishes",
    )

    allergen_links: Mapped[list["DishAllergen"]] = relationship(
        "DishAllergen",
        back_populates="dish",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DishAllergen.allergen_code",
    )

    @property
    def declared_allergen_codes(self) -> list[str]:
        """Return declared allergen codes.

        An empty result means information is unspecified and does NOT mean allergen-free.
        """
        return sorted(link.allergen_code for link in self.allergen_links)

    def __repr__(self) -> str:
        return (
            f"Dish(id={self.id!r}, name={self.name!r}, "
            f"restaurant_id={self.restaurant_id!r})"
        )
