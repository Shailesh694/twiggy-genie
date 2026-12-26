"""Order, immutable order snapshots and confirmation models."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    Numeric,
    PrimaryKeyConstraint,
    String,
    Text,
    Uuid,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database.base import Base


class OrderStatus(str, Enum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class ConfirmationStatus(str, Enum):
    PENDING = "PENDING"
    CONSUMED = "CONSUMED"
    INVALIDATED = "INVALIDATED"
    EXPIRED = "EXPIRED"


class ConfirmationStage(str, Enum):
    INITIAL = "INITIAL"
    HIGH_VALUE = "HIGH_VALUE"


class OrderEventSource(str, Enum):
    CUSTOMER = "CUSTOMER"
    SIMULATOR = "SIMULATOR"
    SYSTEM = "SYSTEM"


class OrderConfirmation(Base):
    """Short-lived server-side approval bound to an exact cart and address."""

    __tablename__ = "order_confirmations"

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'CONSUMED', 'INVALIDATED', 'EXPIRED')",
            name="ck_order_confirmations_status",
        ),
        CheckConstraint(
            "stage IN ('INITIAL', 'HIGH_VALUE')",
            name="ck_order_confirmations_stage",
        ),
        CheckConstraint(
            "cart_version >= 1",
            name="ck_order_confirmations_cart_version",
        ),
        CheckConstraint(
            "address_version >= 1",
            name="ck_order_confirmations_address_version",
        ),
        CheckConstraint(
            "cart_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_order_confirmations_fingerprint",
        ),
        CheckConstraint(
            "token_hash ~ '^[0-9a-f]{64}$'",
            name="ck_order_confirmations_token_hash",
        ),
        CheckConstraint(
            "subtotal >= 0 AND total_amount >= 0",
            name="ck_order_confirmations_amounts",
        ),
        CheckConstraint(
            "expires_at > created_at",
            name="ck_order_confirmations_expiry",
        ),
        CheckConstraint(
            "high_value_acknowledged_at IS NULL "
            "OR primary_confirmed_at IS NOT NULL",
            name="ck_order_confirmations_high_value_sequence",
        ),
        CheckConstraint(
            "consumed_at IS NULL OR status = 'CONSUMED'",
            name="ck_order_confirmations_consumed_status",
        ),
        CheckConstraint(
            "status <> 'CONSUMED' OR consumed_at IS NOT NULL",
            name="ck_order_confirmations_consumed_timestamp",
        ),
        CheckConstraint(
            "status <> 'CONSUMED' OR primary_confirmed_at IS NOT NULL",
            name="ck_order_confirmations_primary_required",
        ),
        CheckConstraint(
            "stage <> 'HIGH_VALUE' OR total_amount > 2000",
            name="ck_order_confirmations_high_value_threshold",
        ),
        CheckConstraint(
            "stage <> 'HIGH_VALUE' OR primary_confirmed_at IS NOT NULL",
            name="ck_order_confirmations_high_value_primary",
        ),
        CheckConstraint(
            "high_value_acknowledged_at IS NULL OR stage = 'HIGH_VALUE'",
            name="ck_order_confirmations_high_value_stage",
        ),
        CheckConstraint(
            "total_amount <= 2000 OR status <> 'CONSUMED' "
            "OR high_value_acknowledged_at IS NOT NULL",
            name="ck_order_confirmations_high_value_ack_required",
        ),
        UniqueConstraint(
            "token_hash",
            name="uq_order_confirmations_token_hash",
        ),
        Index(
            "ix_order_confirmations_user_status",
            "user_id",
            "status",
        ),
        Index(
            "ix_order_confirmations_cart",
            "cart_id",
            "created_at",
        ),
        Index(
            "ix_order_confirmations_expiry",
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
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    cart_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("carts.id", ondelete="RESTRICT"),
        nullable=False,
    )

    restaurant_id: Mapped[str] = mapped_column(
        String(10),
        ForeignKey("restaurants.id", ondelete="RESTRICT"),
        nullable=False,
    )

    address_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("addresses.id", ondelete="RESTRICT"),
        nullable=False,
    )

    cart_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    address_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    cart_fingerprint: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    subtotal: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
    )

    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
    )

    token_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=ConfirmationStatus.PENDING.value,
        server_default=text("'PENDING'"),
    )

    stage: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=ConfirmationStage.INITIAL.value,
        server_default=text("'INITIAL'"),
    )

    primary_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    high_value_acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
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

    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    order: Mapped["Order | None"] = relationship(
        "Order",
        back_populates="confirmation",
        uselist=False,
    )


class Order(Base):
    """Placed order with a durable delivery-address snapshot."""

    __tablename__ = "orders"

    __table_args__ = (
        CheckConstraint(
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', "
            "'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')",
            name="ck_orders_status",
        ),
        CheckConstraint(
            "delivery_address_version >= 1",
            name="ck_orders_address_version",
        ),
        CheckConstraint(
            "subtotal >= 0 AND total_amount >= 0",
            name="ck_orders_amounts",
        ),
        CheckConstraint(
            "char_length(btrim(delivery_address_line1)) > 0",
            name="ck_orders_address_line1",
        ),
        CheckConstraint(
            "delivery_lat BETWEEN -90 AND 90",
            name="ck_orders_delivery_latitude",
        ),
        CheckConstraint(
            "delivery_lng BETWEEN -180 AND 180",
            name="ck_orders_delivery_longitude",
        ),
        CheckConstraint(
            "status <> 'CANCELLED' OR cancelled_at IS NOT NULL",
            name="ck_orders_cancelled_timestamp",
        ),
        CheckConstraint(
            "status = 'CANCELLED' OR cancelled_at IS NULL",
            name="ck_orders_no_unexpected_cancelled_timestamp",
        ),
        UniqueConstraint(
            "cart_id",
            name="uq_orders_cart_id",
        ),
        UniqueConstraint(
            "confirmation_id",
            name="uq_orders_confirmation_id",
        ),
        Index(
            "ix_orders_user_placed_at",
            "user_id",
            "placed_at",
        ),
        Index(
            "ix_orders_restaurant_status",
            "restaurant_id",
            "status",
        ),
        Index(
            "ix_orders_status_next_transition",
            "status",
            "next_transition_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    cart_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("carts.id", ondelete="RESTRICT"),
        nullable=False,
    )

    confirmation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("order_confirmations.id", ondelete="RESTRICT"),
        nullable=False,
    )

    restaurant_id: Mapped[str] = mapped_column(
        String(10),
        ForeignKey("restaurants.id", ondelete="RESTRICT"),
        nullable=False,
    )

    delivery_address_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("addresses.id", ondelete="SET NULL"),
        nullable=True,
    )

    delivery_address_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    delivery_label: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    delivery_address_line1: Mapped[str] = mapped_column(
        String(240),
        nullable=False,
    )

    delivery_address_line2: Mapped[str | None] = mapped_column(
        String(240),
        nullable=True,
    )

    delivery_locality: Mapped[str | None] = mapped_column(
        String(120),
        nullable=True,
    )

    delivery_city: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
    )

    delivery_state: Mapped[str | None] = mapped_column(
        String(80),
        nullable=True,
    )

    delivery_postal_code: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
    )

    delivery_country: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
    )

    delivery_lat: Mapped[Decimal] = mapped_column(
        Numeric(9, 6),
        nullable=False,
    )

    delivery_lng: Mapped[Decimal] = mapped_column(
        Numeric(9, 6),
        nullable=False,
    )

    subtotal: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
    )

    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=OrderStatus.PLACED.value,
        server_default=text("'PLACED'"),
    )

    placed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    preparing_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    out_for_delivery_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    cancellation_reason: Mapped[str | None] = mapped_column(
        String(240),
        nullable=True,
    )

    next_transition_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.clock_timestamp(),
    )

    restaurant: Mapped["Restaurant"] = relationship("Restaurant")

    items: Mapped[list["OrderItem"]] = relationship(
        "OrderItem",
        back_populates="order",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="OrderItem.dish_id",
    )

    confirmation: Mapped[OrderConfirmation] = relationship(
        "OrderConfirmation",
        back_populates="order",
    )

    events: Mapped[list["OrderStatusEvent"]] = relationship(
        "OrderStatusEvent",
        back_populates="order",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="OrderStatusEvent.occurred_at",
    )


class OrderItem(Base):
    """Immutable snapshot of a dish when an order is placed."""

    __tablename__ = "order_items"

    __table_args__ = (
        PrimaryKeyConstraint(
            "order_id",
            "dish_id",
            name="pk_order_items",
        ),
        CheckConstraint(
            "quantity BETWEEN 1 AND 99",
            name="ck_order_items_quantity",
        ),
        CheckConstraint(
            "prep_minutes > 0",
            name="ck_order_items_prep_minutes",
        ),
        CheckConstraint(
            "char_length(btrim(dish_name)) > 0",
            name="ck_order_items_dish_name",
        ),
        CheckConstraint(
            "json_typeof(declared_allergens) = 'array'",
            name="ck_order_items_allergens_array",
        ),
        CheckConstraint(
            "unit_price > 0 AND line_total > 0",
            name="ck_order_items_amounts",
        ),
        CheckConstraint(
            "line_total = unit_price * quantity",
            name="ck_order_items_line_total",
        ),
        CheckConstraint(
            "veg_type IN ('veg', 'egg', 'nonveg')",
            name="ck_order_items_veg_type",
        ),
        CheckConstraint(
            "allergen_info_status IN ('DECLARED', 'UNSPECIFIED')",
            name="ck_order_items_allergen_status",
        ),
        ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            ondelete="CASCADE",
            name="fk_order_items_order",
        ),
        ForeignKeyConstraint(
            ["dish_id"],
            ["dishes.id"],
            ondelete="RESTRICT",
            name="fk_order_items_dish",
        ),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )

    dish_id: Mapped[str] = mapped_column(
        String(5),
        nullable=False,
    )

    dish_name: Mapped[str] = mapped_column(
        String(160),
        nullable=False,
    )

    veg_type: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
    )

    jain_friendly: Mapped[bool] = mapped_column(
        nullable=False,
    )

    quantity: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    unit_price: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
    )

    line_total: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
    )

    prep_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    allergen_info_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    declared_allergens: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )

    order: Mapped[Order] = relationship(
        "Order",
        back_populates="items",
    )


class OrderStatusEvent(Base):
    """Append-only audit event for a lifecycle transition."""

    __tablename__ = "order_status_events"

    __table_args__ = (
        CheckConstraint(
            "to_status IN ('PLACED', 'ACCEPTED', 'PREPARING', "
            "'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')",
            name="ck_order_status_events_to_status",
        ),
        CheckConstraint(
            "from_status IS NULL OR from_status IN "
            "('PLACED', 'ACCEPTED', 'PREPARING', "
            "'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')",
            name="ck_order_status_events_from_status",
        ),
        CheckConstraint(
            "source IN ('CUSTOMER', 'SIMULATOR', 'SYSTEM')",
            name="ck_order_status_events_source",
        ),
        Index(
            "ix_order_status_events_order_time",
            "order_id",
            "occurred_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
    )

    from_status: Mapped[str | None] = mapped_column(
        String(24),
        nullable=True,
    )

    to_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
    )

    source: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )

    note: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    order: Mapped[Order] = relationship(
        "Order",
        back_populates="events",
    )
