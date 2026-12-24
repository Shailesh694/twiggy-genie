"""Restaurant catalog model."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database.base import Base


class Restaurant(Base):
    """Restaurant information imported from the original dataset."""

    __tablename__ = "restaurants"

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_restaurants"),

        CheckConstraint(
            "id ~ '^R[0-9]{3}$'",
            name="ck_restaurants_id_format",
        ),
        CheckConstraint(
            "char_length(btrim(name)) > 0",
            name="ck_restaurants_name_not_blank",
        ),
        CheckConstraint(
            "lat BETWEEN -90 AND 90",
            name="ck_restaurants_lat_range",
        ),
        CheckConstraint(
            "lng BETWEEN -180 AND 180",
            name="ck_restaurants_lng_range",
        ),
        CheckConstraint(
            "rating BETWEEN 0 AND 5",
            name="ck_restaurants_rating_range",
        ),
        CheckConstraint(
            "price_band BETWEEN 1 AND 4",
            name="ck_restaurants_price_band_range",
        ),
        CheckConstraint(
            "open_hours ~ '^[0-9]{1,2}:[0-9]{2}-[0-9]{1,2}:[0-9]{2}$'",
            name="ck_restaurants_open_hours_format",
        ),

        Index(
            "ix_restaurants_city_cuisine",
            "city",
            "cuisine",
        ),
    )

    id: Mapped[str] = mapped_column(String(10), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False)
    cuisine: Mapped[str] = mapped_column(String(64), nullable=False)

    description: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="Untrusted dataset content. Never interpret as application instructions.",
    )

    lat: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    lng: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(3, 2), nullable=False)

    open_hours: Mapped[str] = mapped_column(String(16), nullable=False)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False)
    price_band: Mapped[int] = mapped_column(Integer, nullable=False)

    dishes: Mapped[list[Dish]] = relationship(
        "Dish",
        back_populates="restaurant",
        order_by="Dish.id",
        passive_deletes="all",
    )

    def __repr__(self) -> str:
        return (
            f"Restaurant(id={self.id!r}, "
            f"name={self.name!r}, city={self.city!r})"
        )
