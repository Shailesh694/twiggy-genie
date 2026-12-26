"""Request and response schemas for cart operations."""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class CartItemAdd(BaseModel):
    dish_id: str = Field(pattern=r"^D[0-9]{4}$")
    quantity: int = Field(default=1, ge=1, le=99)


class CartItemQuantityUpdate(BaseModel):
    quantity: int = Field(ge=1, le=99)
    version: int = Field(ge=1)


class CartItemPublic(BaseModel):
    dish_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    quantity: int
    unit_price: Decimal
    line_total: Decimal

    allergen_info_status: Literal["DECLARED", "UNSPECIFIED"]
    declared_allergens: list[str]
    allergen_assessment: Literal[
        "UNKNOWN",
        "DECLARED_CONFLICT",
        "NO_DECLARED_CONFLICT",
    ]

    diet_compatible: bool
    profile_eligible: bool


class CartResponse(BaseModel):
    id: UUID
    restaurant_id: str
    restaurant_name: str
    city: str
    status: Literal["ACTIVE"]
    version: int

    item_count: int
    total_quantity: int
    subtotal: Decimal

    created_at: datetime
    updated_at: datetime

    items: list[CartItemPublic]
