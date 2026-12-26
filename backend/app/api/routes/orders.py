"""Order preview endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.models.identity import User
from backend.app.schemas.orders import (
    OrderPreviewRequest,
    OrderPreviewResponse,
    PlaceOrderRequest,
    PlaceOrderResponse,
    OrderResponse,
    CancelOrderRequest,
)
from backend.app.services.auth import get_current_principal
from backend.app.services.orders import (
    cancel_order,
    create_order_preview,
    place_order,
    track_order,
)


router = APIRouter(tags=["Orders"])


@router.post(
    "/api/restaurants/{restaurant_id}/orders/preview",
    response_model=OrderPreviewResponse,
)
def preview_order(
    restaurant_id: str,
    payload: OrderPreviewRequest,
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> OrderPreviewResponse:
    return create_order_preview(
        db,
        current_user,
        restaurant_id=restaurant_id,
        address_id=payload.address_id,
    )



@router.post(
    "/api/restaurants/{restaurant_id}/orders",
    response_model=PlaceOrderResponse,
)
def place_order_endpoint(
    restaurant_id: str,
    payload: PlaceOrderRequest,
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PlaceOrderResponse:
    return place_order(
        db,
        current_user,
        restaurant_id=restaurant_id,
        confirmation_token=payload.confirmation_token,
        high_value_acknowledged=payload.high_value_acknowledged,
    )


@router.get(
    "/api/orders/{order_id}/track",
    response_model=OrderResponse,
)
def track_order_endpoint(
    order_id: UUID,
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> OrderResponse:
    return track_order(db, current_user, order_id=order_id)


@router.post(
    "/api/orders/{order_id}/cancel",
    response_model=OrderResponse,
)
def cancel_order_endpoint(
    order_id: UUID,
    payload: CancelOrderRequest,
    current_user: User = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> OrderResponse:
    return cancel_order(
        db,
        current_user,
        order_id=order_id,
        reason=payload.reason,
    )
