"""Restaurant discovery API."""

from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.models.identity import User
from backend.app.schemas.catalog import RestaurantSearchResponse
from backend.app.services.auth import get_current_principal
from backend.app.services.catalog import search_restaurants


router = APIRouter(
    prefix="/api/restaurants",
    tags=["Restaurants"],
)


@router.get("", response_model=RestaurantSearchResponse)
def list_restaurants(
    city: str | None = Query(default=None, min_length=1, max_length=64),
    cuisine: str | None = Query(default=None, min_length=1, max_length=64),
    q: str | None = Query(default=None, min_length=1, max_length=120),
    max_price_band: int | None = Query(default=None, ge=1, le=4),
    min_rating: Decimal | None = Query(
        default=None,
        ge=Decimal("0"),
        le=Decimal("5"),
    ),
    open_now: bool | None = Query(default=None),
    veg_only: bool = Query(default=False),
    max_eta_minutes: int | None = Query(default=None, ge=1, le=360),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=10000),
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> RestaurantSearchResponse:
    return search_restaurants(
        db,
        current_user,
        city=city,
        cuisine=cuisine,
        query=q,
        max_price_band=max_price_band,
        min_rating=min_rating,
        open_now=open_now,
        veg_only=veg_only,
        max_eta_minutes=max_eta_minutes,
        limit=limit,
        offset=offset,
    )
