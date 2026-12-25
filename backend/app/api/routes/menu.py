"""Restaurant menu API."""

from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.models.identity import User
from backend.app.schemas.menu import RestaurantMenuResponse
from backend.app.services.auth import get_current_principal
from backend.app.services.menu import get_restaurant_menu


router = APIRouter(
    prefix="/api/restaurants",
    tags=["Menus"],
)


@router.get(
    "/{restaurant_id}/menu",
    response_model=RestaurantMenuResponse,
)
def read_restaurant_menu(
    restaurant_id: str = Path(
        pattern=r"^R[0-9]{3}$",
        description="Exact dataset restaurant ID.",
    ),
    q: str | None = Query(default=None, min_length=1, max_length=120),
    veg_type: Literal["veg", "egg", "nonveg"] | None = Query(default=None),
    jain_friendly: bool | None = Query(default=None),
    min_price: Decimal | None = Query(default=None, ge=Decimal("0")),
    max_price: Decimal | None = Query(default=None, ge=Decimal("0")),
    max_spice_level: int | None = Query(default=None, ge=0, le=5),
    only_eligible: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1000),
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> RestaurantMenuResponse:
    return get_restaurant_menu(
        db,
        current_user,
        restaurant_id=restaurant_id,
        query=q,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        min_price=min_price,
        max_price=max_price,
        max_spice_level=max_spice_level,
        only_eligible=only_eligible,
        limit=limit,
        offset=offset,
    )
