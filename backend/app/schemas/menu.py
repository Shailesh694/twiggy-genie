"""Response schemas for restaurant menu retrieval."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel


class MenuRestaurantSummary(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: Decimal
    is_open_now: bool
    open_hours: str


class MenuDishItem(BaseModel):
    id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    price: Decimal
    prep_minutes: int
    rating: Decimal

    allergen_info_status: Literal["DECLARED", "UNSPECIFIED"]
    declared_allergens: list[str]
    allergen_assessment: Literal[
        "UNKNOWN",
        "DECLARED_CONFLICT",
        "NO_DECLARED_CONFLICT",
    ]

    diet_compatible: bool
    profile_eligible: bool


class RestaurantMenuResponse(BaseModel):
    restaurant: MenuRestaurantSummary
    total_items: int
    limit: int
    offset: int
    items: list[MenuDishItem]
