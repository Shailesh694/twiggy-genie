"""Allergen reference and dish-allergen relationship models."""

from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    PrimaryKeyConstraint,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database.base import Base


SUPPORTED_ALLERGEN_CODES: tuple[str, ...] = (
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
)


class AllergenCatalog(Base):
    """Reference catalogue of supported allergen codes."""

    __tablename__ = "allergen_catalog"

    __table_args__ = (
        PrimaryKeyConstraint(
            "code",
            name="pk_allergen_catalog",
        ),
        CheckConstraint(
            "code ~ '^[a-z][a-z0-9_]*$'",
            name="ck_allergen_catalog_code_format",
        ),
    )

    code: Mapped[str] = mapped_column(String(32), nullable=False)

    dish_links: Mapped[list[DishAllergen]] = relationship(
        "DishAllergen",
        back_populates="allergen",
        passive_deletes="all",
    )

    def __repr__(self) -> str:
        return f"AllergenCatalog(code={self.code!r})"


class DishAllergen(Base):
    """Associates a dish with one declared allergen."""

    __tablename__ = "dish_allergens"

    __table_args__ = (
        PrimaryKeyConstraint(
            "dish_id",
            "allergen_code",
            name="pk_dish_allergens",
        ),
        Index(
            "ix_dish_allergens_allergen_code",
            "allergen_code",
        ),
    )

    dish_id: Mapped[str] = mapped_column(
        ForeignKey(
            "dishes.id",
            ondelete="CASCADE",
            name="fk_dish_allergens_dish_id_dishes",
        ),
        nullable=False,
    )

    allergen_code: Mapped[str] = mapped_column(
        ForeignKey(
            "allergen_catalog.code",
            ondelete="RESTRICT",
            name="fk_dish_allergens_allergen_code_allergen_catalog",
        ),
        nullable=False,
    )

    dish: Mapped[Dish] = relationship(
        "Dish",
        back_populates="allergen_links",
    )

    allergen: Mapped[AllergenCatalog] = relationship(
        "AllergenCatalog",
        back_populates="dish_links",
    )

    def __repr__(self) -> str:
        return (
            f"DishAllergen(dish_id={self.dish_id!r}, "
            f"allergen_code={self.allergen_code!r})"
        )
