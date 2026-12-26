"""Authenticated shopping cart endpoints."""

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.models.identity import User
from backend.app.schemas.cart import (
    CartItemAdd,
    CartItemQuantityUpdate,
    CartResponse,
)
from backend.app.services.auth import get_current_principal
from backend.app.services.cart import (
    add_cart_item,
    clear_cart,
    get_cart,
    remove_cart_item,
    update_cart_item_quantity,
)


router = APIRouter(
    prefix="/api/restaurants",
    tags=["Shopping carts"],
)


@router.get(
    "/{restaurant_id}/cart",
    response_model=CartResponse | None,
)
def read_cart(
    restaurant_id: str = Path(pattern=r"^R[0-9]{3}$"),
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> CartResponse | None:
    return get_cart(
        db,
        current_user,
        restaurant_id=restaurant_id,
    )


@router.post(
    "/{restaurant_id}/cart/items",
    response_model=CartResponse,
)
def add_item(
    payload: CartItemAdd,
    restaurant_id: str = Path(pattern=r"^R[0-9]{3}$"),
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> CartResponse:
    return add_cart_item(
        db,
        current_user,
        restaurant_id=restaurant_id,
        dish_id=payload.dish_id,
        quantity=payload.quantity,
    )


@router.patch(
    "/{restaurant_id}/cart/items/{dish_id}",
    response_model=CartResponse,
)
def update_item(
    payload: CartItemQuantityUpdate,
    restaurant_id: str = Path(pattern=r"^R[0-9]{3}$"),
    dish_id: str = Path(pattern=r"^D[0-9]{4}$"),
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> CartResponse:
    return update_cart_item_quantity(
        db,
        current_user,
        restaurant_id=restaurant_id,
        dish_id=dish_id,
        quantity=payload.quantity,
        version=payload.version,
    )


@router.delete(
    "/{restaurant_id}/cart/items/{dish_id}",
    response_model=CartResponse,
)
def delete_item(
    restaurant_id: str = Path(pattern=r"^R[0-9]{3}$"),
    dish_id: str = Path(pattern=r"^D[0-9]{4}$"),
    version: int = Query(ge=1),
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> CartResponse:
    return remove_cart_item(
        db,
        current_user,
        restaurant_id=restaurant_id,
        dish_id=dish_id,
        version=version,
    )


@router.delete(
    "/{restaurant_id}/cart",
    response_model=CartResponse,
)
def delete_cart(
    restaurant_id: str = Path(pattern=r"^R[0-9]{3}$"),
    version: int = Query(ge=1),
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> CartResponse:
    return clear_cart(
        db,
        current_user,
        restaurant_id=restaurant_id,
        version=version,
    )
