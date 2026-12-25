"""Response schemas for restaurant discovery and menu browsing."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel


class RestaurantSearchItem(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: Decimal
    price_band: int
    open_hours: str
    is_open_now: bool
    eligible_dish_count: int
    distance_km: float
    estimated_prep_minutes: int
    travel_minutes: int
    eta_minutes: int


class RestaurantSearchResponse(BaseModel):
    city: str
    distance_origin: Literal["default_address", "city_centroid"]
    total: int
    limit: int
    offset: int
    results: list[RestaurantSearchItem]
