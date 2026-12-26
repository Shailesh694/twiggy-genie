"""Request and response schemas for order previews and confirmations."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID
from typing import Literal

from pydantic import BaseModel, Field


class OrderPreviewRequest(BaseModel):
    # Omit to use the user's active default address.
    address_id: UUID | None = None


class OrderPreviewItem(BaseModel):
    dish_id: str
    dish_name: str
    veg_type: str
    jain_friendly: bool
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    prep_minutes: int
    allergen_info_status: str
    declared_allergens: list[str]


class OrderPreviewAddress(BaseModel):
    id: UUID
    label: str
    address_line1: str
    address_line2: str | None
    locality: str | None
    city: str
    state: str | None
    postal_code: str | None
    country: str
    is_synthetic: bool


class OrderPreviewResponse(BaseModel):
    confirmation_id: UUID
    confirmation_token: str
    created_at: datetime
    expires_at: datetime
    cart_id: UUID
    cart_version: int
    restaurant_id: str
    restaurant_name: str
    delivery_address: OrderPreviewAddress
    items: list[OrderPreviewItem]
    item_count: int
    total_quantity: int
    subtotal: Decimal
    total_amount: Decimal
    requires_high_value_acknowledgement: bool
    confirmation_message: str



class PlaceOrderRequest(BaseModel):
    confirmation_token: str = Field(
        min_length=24,
        max_length=128,
        pattern=r"^tg_confirm_[A-Za-z0-9_-]+$",
    )
    # For orders above ???2,000 this must be sent in a SECOND request,
    # after the first request has recorded primary confirmation.
    high_value_acknowledged: bool = False


class OrderDeliveryAddressResponse(BaseModel):
    label: str
    address_line1: str
    address_line2: str | None
    locality: str | None
    city: str
    state: str | None
    postal_code: str | None
    country: str


class OrderItemSnapshotResponse(BaseModel):
    dish_id: str
    dish_name: str
    veg_type: str
    jain_friendly: bool
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    prep_minutes: int
    allergen_info_status: str
    declared_allergens: list[str]


class OrderStatusEventResponse(BaseModel):
    from_status: str | None
    to_status: str
    source: str
    note: str | None
    occurred_at: datetime


class OrderResponse(BaseModel):
    id: UUID
    restaurant_id: str
    restaurant_name: str
    status: str
    items: list[OrderItemSnapshotResponse]
    delivery_address: OrderDeliveryAddressResponse
    subtotal: Decimal
    total_amount: Decimal
    placed_at: datetime
    accepted_at: datetime | None
    preparing_at: datetime | None
    out_for_delivery_at: datetime | None
    delivered_at: datetime | None
    cancelled_at: datetime | None
    cancellation_reason: str | None
    next_transition_at: datetime | None
    events: list[OrderStatusEventResponse]


class PlaceOrderResponse(BaseModel):
    state: Literal["AWAITING_HIGH_VALUE_ACK", "PLACED"]
    confirmation_id: UUID
    message: str
    order: OrderResponse | None = None


class CancelOrderRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=240)
