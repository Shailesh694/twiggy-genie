"""Order preview creation and short-lived confirmation capabilities."""

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.app.core.config import settings
from backend.app.models.cart import Cart, CartItem, CartStatus
from backend.app.models.dish import Dish
from backend.app.models.identity import (
    AccountType,
    Address,
    User,
)
from backend.app.models.orders import (
    ConfirmationStage,
    ConfirmationStatus,
    Order,
    OrderConfirmation,
    OrderItem,
    OrderEventSource,
    OrderStatus,
    OrderStatusEvent,
)
from backend.app.models.restaurant import Restaurant
from backend.app.simulator.order_lifecycle import advance_order_lifecycle
from backend.app.schemas.orders import (
    OrderDeliveryAddressResponse,
    OrderItemSnapshotResponse,
    OrderPreviewAddress,
    OrderPreviewItem,
    OrderPreviewResponse,
    OrderResponse,
    OrderStatusEventResponse,
    CancelOrderRequest,
    PlaceOrderRequest,
    PlaceOrderResponse,
)
from backend.app.services.catalog import (
    get_profile_constraints,
    restaurant_is_open_now,
)
from backend.app.services.menu import (
    assess_allergens,
    is_diet_compatible,
    is_profile_eligible,
)


CONFIRMATION_LIFETIME = timedelta(minutes=5)
HIGH_VALUE_THRESHOLD = Decimal("2000.00")
MONEY_QUANTUM = Decimal("0.01")


def _not_found(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=message,
    )


def _lock_and_refresh_user(
    db: Session,
    user_id: UUID,
) -> User:
    """Lock the user first, matching cart and address mutation lock order."""
    user = db.scalar(
        select(User)
        .options(selectinload(User.profile))
        .where(User.id == user_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )

    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated account is no longer active.",
        )

    return user


def _get_locked_cart(
    db: Session,
    user_id: UUID,
    restaurant_id: str,
) -> Cart:
    statement = (
        select(Cart)
        .options(
            selectinload(Cart.items)
            .joinedload(CartItem.dish)
            .selectinload(Dish.allergen_links),
        )
        .where(
            Cart.user_id == user_id,
            Cart.restaurant_id == restaurant_id,
            Cart.status == CartStatus.ACTIVE.value,
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )

    cart = db.scalar(statement)

    if cart is None:
        raise _not_found("Active cart not found.")

    return cart


def _get_locked_address(
    db: Session,
    user_id: UUID,
    address_id: UUID | None,
) -> Address:
    statement = select(Address).where(
        Address.user_id == user_id,
        Address.is_active.is_(True),
    )

    if address_id is not None:
        statement = statement.where(Address.id == address_id)
    else:
        statement = statement.where(Address.is_default.is_(True))

    address = db.scalar(
        statement
        .order_by(Address.created_at.desc(), Address.id.asc())
        .with_for_update()
    )

    if address is None:
        if address_id is not None:
            raise _not_found("Active delivery address not found.")

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Add an active default delivery address before ordering.",
        )

    return address


def _validate_cart_items(
    cart: Cart,
    diet,
    allergens: list[str],
) -> tuple[list[OrderPreviewItem], Decimal, int]:
    if not cart.items:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Cannot preview an empty cart.",
        )

    preview_items: list[OrderPreviewItem] = []
    subtotal = Decimal("0.00")
    total_quantity = 0

    for cart_item in sorted(cart.items, key=lambda item: item.dish_id):
        dish = cart_item.dish

        if dish is None or dish.restaurant_id != cart.restaurant_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A cart item no longer belongs to this restaurant.",
            )

        diet_compatible = is_diet_compatible(dish, diet)
        allergen_assessment = assess_allergens(dish, allergens)

        eligible = is_profile_eligible(
            diet_compatible=diet_compatible,
            allergen_assessment=allergen_assessment,
            selected_allergens=allergens,
        )

        if not eligible:
            if not diet_compatible:
                message = (
                    f"{dish.name} is incompatible with the current "
                    "dietary preference. Update the cart before ordering."
                )
            elif allergen_assessment == "DECLARED_CONFLICT":
                message = (
                    f"{dish.name} conflicts with a declared allergen "
                    "preference. Update the cart before ordering."
                )
            else:
                message = (
                    f"Allergen information for {dish.name} is unspecified. "
                    "It cannot be ordered with the current allergy profile."
                )

            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=message,
            )

        quantity = cart_item.quantity
        unit_price = dish.price
        line_total = (unit_price * quantity).quantize(MONEY_QUANTUM)

        subtotal += line_total
        total_quantity += quantity

        preview_items.append(
            OrderPreviewItem(
                dish_id=dish.id,
                dish_name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                quantity=quantity,
                unit_price=unit_price,
                line_total=line_total,
                prep_minutes=dish.prep_minutes,
                allergen_info_status=dish.allergen_info_status,
                declared_allergens=dish.declared_allergen_codes,
            )
        )

    return (
        preview_items,
        subtotal.quantize(MONEY_QUANTUM),
        total_quantity,
    )


def _build_cart_fingerprint(
    *,
    user_id: UUID,
    cart: Cart,
    address: Address,
    items: list[OrderPreviewItem],
    subtotal: Decimal,
    total_amount: Decimal,
) -> str:
    """Hash every material field that must remain unchanged after preview."""
    payload = {
        "user_id": str(user_id),
        "cart_id": str(cart.id),
        "restaurant_id": cart.restaurant_id,
        "cart_version": cart.version,
        "address_id": str(address.id),
        "address_version": address.version,
        "address": {
            "label": address.label,
            "line1": address.address_line1,
            "line2": address.address_line2,
            "locality": address.locality,
            "city": address.city,
            "state": address.state,
            "postal_code": address.postal_code,
            "country": address.country,
            "lat": format(address.lat, ".6f"),
            "lng": format(address.lng, ".6f"),
        },
        "items": [
            {
                "dish_id": item.dish_id,
                "dish_name": item.dish_name,
                "veg_type": item.veg_type,
                "jain_friendly": item.jain_friendly,
                "quantity": item.quantity,
                "unit_price": format(item.unit_price, ".2f"),
                "line_total": format(item.line_total, ".2f"),
                "prep_minutes": item.prep_minutes,
                "allergen_info_status": item.allergen_info_status,
                "declared_allergens": item.declared_allergens,
            }
            for item in items
        ],
        "subtotal": format(subtotal, ".2f"),
        "total_amount": format(total_amount, ".2f"),
    }

    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")

    return hashlib.sha256(canonical).hexdigest()


def create_order_preview(
    db: Session,
    user: User,
    *,
    restaurant_id: str,
    address_id: UUID | None = None,
) -> OrderPreviewResponse:
    """Create a five-minute confirmation bound to the current cart/address."""
    try:
        # Keep the same lock order used by cart and address mutations:
        # User -> Cart -> Address.
        locked_user = _lock_and_refresh_user(db, user.id)

        restaurant = db.scalar(
            select(Restaurant)
            .where(Restaurant.id == restaurant_id)
            .with_for_update()
        )

        if restaurant is None:
            raise _not_found("Restaurant not found.")

        cart = _get_locked_cart(
            db,
            locked_user.id,
            restaurant_id,
        )

        address = _get_locked_address(
            db,
            locked_user.id,
            address_id,
        )

        if not restaurant_is_open_now(restaurant):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "This restaurant is currently closed and cannot "
                    "accept an order."
                ),
            )

        diet, allergens = get_profile_constraints(db, locked_user)

        items, subtotal, total_quantity = _validate_cart_items(
            cart,
            diet,
            allergens,
        )

        # No delivery-fee rule exists in the current project configuration.
        # Do not invent a fee or trust a client-supplied total.
        total_amount = subtotal

        now = datetime.now(timezone.utc)
        expires_at = now + CONFIRMATION_LIFETIME

        fingerprint = _build_cart_fingerprint(
            user_id=locked_user.id,
            cart=cart,
            address=address,
            items=items,
            subtotal=subtotal,
            total_amount=total_amount,
        )

        raw_token = "tg_confirm_" + secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(
            raw_token.encode("utf-8")
        ).hexdigest()

        # A newer preview supersedes older pending previews for this cart.
        db.execute(
            update(OrderConfirmation)
            .where(
                OrderConfirmation.user_id == locked_user.id,
                OrderConfirmation.cart_id == cart.id,
                OrderConfirmation.status == ConfirmationStatus.PENDING.value,
            )
            .values(status=ConfirmationStatus.INVALIDATED.value)
        )

        confirmation = OrderConfirmation(
            user_id=locked_user.id,
            cart_id=cart.id,
            restaurant_id=restaurant.id,
            address_id=address.id,
            cart_version=cart.version,
            address_version=address.version,
            cart_fingerprint=fingerprint,
            subtotal=subtotal,
            total_amount=total_amount,
            token_hash=token_hash,
            status=ConfirmationStatus.PENDING.value,
            created_at=now,
            expires_at=expires_at,
        )

        db.add(confirmation)
        db.flush()

        is_synthetic = (
            locked_user.account_type == AccountType.EVALUATION.value
        )

        response = OrderPreviewResponse(
            confirmation_id=confirmation.id,
            confirmation_token=raw_token,
            created_at=now,
            expires_at=expires_at,
            cart_id=cart.id,
            cart_version=cart.version,
            restaurant_id=restaurant.id,
            restaurant_name=restaurant.name,
            delivery_address=OrderPreviewAddress(
                id=address.id,
                label=address.label,
                address_line1=address.address_line1,
                address_line2=address.address_line2,
                locality=address.locality,
                city=address.city,
                state=address.state,
                postal_code=address.postal_code,
                country=address.country,
                is_synthetic=is_synthetic,
            ),
            items=items,
            item_count=len(items),
            total_quantity=total_quantity,
            subtotal=subtotal,
            total_amount=total_amount,
            requires_high_value_acknowledgement=(
                total_amount > HIGH_VALUE_THRESHOLD
            ),
            confirmation_message=(
                "A separate high-value acknowledgement will be required "
                "after your primary confirmation."
                if total_amount > HIGH_VALUE_THRESHOLD
                else "Review this order and explicitly confirm before placing it."
            ),
        )

        db.commit()
        return response

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Order preview could not be created because the state "
                "changed concurrently. Refresh the cart and retry."
            ),
        ) from None
    except Exception:
        db.rollback()
        raise



# ---------- Order placement ----------

def _simulated_delay(simulated_minutes: int) -> timedelta:
    """Convert simulated minutes to wall-clock time using SIM_SPEED."""
    return timedelta(
        seconds=(simulated_minutes * 60.0) / settings.sim_speed
    )


def _serialize_order(order: Order) -> OrderResponse:
    """Build a public response only from persisted order snapshots."""
    return OrderResponse(
        id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name,
        status=order.status,
        items=[
            OrderItemSnapshotResponse(
                dish_id=item.dish_id,
                dish_name=item.dish_name,
                veg_type=item.veg_type,
                jain_friendly=item.jain_friendly,
                quantity=item.quantity,
                unit_price=item.unit_price,
                line_total=item.line_total,
                prep_minutes=item.prep_minutes,
                allergen_info_status=item.allergen_info_status,
                declared_allergens=list(item.declared_allergens),
            )
            for item in sorted(order.items, key=lambda row: row.dish_id)
        ],
        delivery_address=OrderDeliveryAddressResponse(
            label=order.delivery_label,
            address_line1=order.delivery_address_line1,
            address_line2=order.delivery_address_line2,
            locality=order.delivery_locality,
            city=order.delivery_city,
            state=order.delivery_state,
            postal_code=order.delivery_postal_code,
            country=order.delivery_country,
        ),
        subtotal=order.subtotal,
        total_amount=order.total_amount,
        placed_at=order.placed_at,
        accepted_at=order.accepted_at,
        preparing_at=order.preparing_at,
        out_for_delivery_at=order.out_for_delivery_at,
        delivered_at=order.delivered_at,
        cancelled_at=order.cancelled_at,
        cancellation_reason=order.cancellation_reason,
        next_transition_at=order.next_transition_at,
        events=[
            OrderStatusEventResponse(
                from_status=event.from_status,
                to_status=event.to_status,
                source=event.source,
                note=event.note,
                occurred_at=event.occurred_at,
            )
            for event in sorted(
                order.events,
                key=lambda row: (row.occurred_at, str(row.id)),
            )
        ],
    )


def _load_order_for_response(db: Session, order_id: UUID) -> Order:
    order = db.scalar(
        select(Order)
        .options(
            joinedload(Order.restaurant),
            selectinload(Order.items),
            selectinload(Order.events),
        )
        .where(Order.id == order_id)
    )
    if order is None:
        raise RuntimeError("Newly created order could not be reloaded.")
    return order


def _revalidate_confirmation_state(
    db: Session,
    user: User,
    confirmation: OrderConfirmation,
) -> tuple[Cart, Address, Restaurant, list[OrderPreviewItem]]:
    """Lock and revalidate every mutable input captured by an order preview."""
    restaurant = db.scalar(
        select(Restaurant)
        .where(Restaurant.id == confirmation.restaurant_id)
        .with_for_update()
    )
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The restaurant no longer exists. Create a new order preview.",
        )

    cart = db.scalar(
        select(Cart)
        .options(
            selectinload(Cart.items)
            .joinedload(CartItem.dish)
            .selectinload(Dish.allergen_links),
        )
        .execution_options(populate_existing=True)
        .where(
            Cart.id == confirmation.cart_id,
            Cart.user_id == user.id,
        )
        .with_for_update()
    )
    if (
        cart is None
        or cart.status != CartStatus.ACTIVE.value
        or cart.restaurant_id != confirmation.restaurant_id
        or cart.version != confirmation.cart_version
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The cart changed after preview. Create a new order preview.",
        )

    address = db.scalar(
        select(Address)
        .where(
            Address.id == confirmation.address_id,
            Address.user_id == user.id,
            Address.is_active.is_(True),
        )
        .with_for_update()
    )
    if address is None or address.version != confirmation.address_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The delivery address changed or is no longer active. Create a new order preview.",
        )

    if not restaurant_is_open_now(restaurant):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The restaurant is currently closed and cannot accept this order.",
        )

    diet, allergens = get_profile_constraints(db, user)
    items, subtotal, _ = _validate_cart_items(cart, diet, allergens)
    total_amount = subtotal

    fingerprint = _build_cart_fingerprint(
        user_id=user.id,
        cart=cart,
        address=address,
        items=items,
        subtotal=subtotal,
        total_amount=total_amount,
    )
    if (
        fingerprint != confirmation.cart_fingerprint
        or subtotal != confirmation.subtotal
        or total_amount != confirmation.total_amount
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The order contents, price, or delivery details changed. Create a new order preview.",
        )

    return cart, address, restaurant, items


def _create_order_from_confirmation(
    db: Session,
    *,
    user: User,
    confirmation: OrderConfirmation,
    cart: Cart,
    address: Address,
    restaurant: Restaurant,
    items: list[OrderPreviewItem],
    now: datetime,
) -> UUID:
    """Persist the immutable order snapshot and consume the confirmation."""
    existing_order = db.scalar(
        select(Order.id).where(
            Order.confirmation_id == confirmation.id
        )
    )
    if existing_order is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This confirmation has already created an order.",
        )

    order = Order(
        user_id=user.id,
        cart_id=cart.id,
        confirmation_id=confirmation.id,
        restaurant_id=restaurant.id,
        delivery_address_id=address.id,
        delivery_address_version=address.version,
        delivery_label=address.label,
        delivery_address_line1=address.address_line1,
        delivery_address_line2=address.address_line2,
        delivery_locality=address.locality,
        delivery_city=address.city,
        delivery_state=address.state,
        delivery_postal_code=address.postal_code,
        delivery_country=address.country,
        delivery_lat=address.lat,
        delivery_lng=address.lng,
        subtotal=confirmation.subtotal,
        total_amount=confirmation.total_amount,
        status=OrderStatus.PLACED.value,
        placed_at=now,
        next_transition_at=now + _simulated_delay(1),
        updated_at=now,
    )
    db.add(order)
    db.flush()

    preview_by_dish = {item.dish_id: item for item in items}
    for cart_item in cart.items:
        item = preview_by_dish[cart_item.dish_id]
        db.add(
            OrderItem(
                order_id=order.id,
                dish_id=item.dish_id,
                dish_name=item.dish_name,
                veg_type=item.veg_type,
                jain_friendly=item.jain_friendly,
                quantity=item.quantity,
                unit_price=item.unit_price,
                line_total=item.line_total,
                prep_minutes=item.prep_minutes,
                allergen_info_status=item.allergen_info_status,
                declared_allergens=list(item.declared_allergens),
            )
        )

    db.add(
        OrderStatusEvent(
            order_id=order.id,
            from_status=None,
            to_status=OrderStatus.PLACED.value,
            source=OrderEventSource.CUSTOMER.value,
            note="Order placed after explicit customer confirmation.",
            occurred_at=now,
        )
    )

    confirmation.status = ConfirmationStatus.CONSUMED.value
    confirmation.consumed_at = now
    cart.status = CartStatus.CHECKED_OUT.value
    cart.version += 1
    return order.id


def place_order(
    db: Session,
    user: User,
    *,
    restaurant_id: str | None = None,
    confirmation_token: str | None = None,
    confirmation_id: UUID | None = None,
    high_value_acknowledged: bool = False,
) -> PlaceOrderResponse:
    """Consume a user-bound preview confirmation and place an order."""
    try:
        if (confirmation_id is None) == (confirmation_token is None):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Provide exactly one confirmation identifier.",
            )

        if confirmation_id is None and not restaurant_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Restaurant ID is required for token-based confirmation.",
            )

        locked_user = _lock_and_refresh_user(db, user.id)

        confirmation_query = select(OrderConfirmation).where(
            OrderConfirmation.user_id == locked_user.id,
        )

        if confirmation_id is not None:
            confirmation_query = confirmation_query.where(
                OrderConfirmation.id == confirmation_id,
            )
            if restaurant_id is not None:
                confirmation_query = confirmation_query.where(
                    OrderConfirmation.restaurant_id == restaurant_id,
                )
        else:
            token_hash = hashlib.sha256(
                confirmation_token.encode("utf-8")
            ).hexdigest()

            confirmation_query = confirmation_query.where(
                OrderConfirmation.restaurant_id == restaurant_id,
                OrderConfirmation.token_hash == token_hash,
            )

        confirmation = db.scalar(
            confirmation_query.with_for_update()
        )
        if confirmation is None:
            raise _not_found("Order confirmation not found.")

        if confirmation.status != ConfirmationStatus.PENDING.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This order confirmation is no longer valid or has already been used.",
            )

        now = datetime.now(timezone.utc)
        if confirmation.expires_at <= now:
            confirmation.status = ConfirmationStatus.EXPIRED.value
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail="Order confirmation expired. Create a new order preview.",
            )

        cart, address, restaurant, items = _revalidate_confirmation_state(
            db,
            locked_user,
            confirmation,
        )

        is_high_value = confirmation.total_amount > HIGH_VALUE_THRESHOLD

        if is_high_value:
            if confirmation.stage == ConfirmationStage.INITIAL.value:
                if high_value_acknowledged:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Primary confirmation must be recorded before the separate high-value acknowledgement.",
                    )
                if confirmation.primary_confirmed_at is not None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Confirmation state is inconsistent. Create a new order preview.",
                    )

                confirmation.primary_confirmed_at = now
                confirmation.stage = ConfirmationStage.HIGH_VALUE.value
                db.commit()
                return PlaceOrderResponse(
                    state="AWAITING_HIGH_VALUE_ACK",
                    confirmation_id=confirmation.id,
                    message=(
                        "Primary confirmation recorded. Review the amount and "
                        "send a separate high_value_acknowledged=true request "
                        "to place this order."
                    ),
                    order=None,
                )

            if confirmation.stage != ConfirmationStage.HIGH_VALUE.value:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="High-value confirmation state is invalid. Create a new order preview.",
                )
            if confirmation.primary_confirmed_at is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Primary confirmation is missing. Create a new order preview.",
                )
            if not high_value_acknowledged:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A separate high-value acknowledgement is required before placement.",
                )
            if confirmation.high_value_acknowledged_at is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="High-value acknowledgement has already been recorded.",
                )
            confirmation.high_value_acknowledged_at = now
        else:
            if high_value_acknowledged:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="High-value acknowledgement is not applicable to this order.",
                )
            if (
                confirmation.stage != ConfirmationStage.INITIAL.value
                or confirmation.primary_confirmed_at is not None
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Confirmation state is invalid. Create a new order preview.",
                )
            confirmation.primary_confirmed_at = now

        order_id = _create_order_from_confirmation(
            db,
            user=locked_user,
            confirmation=confirmation,
            cart=cart,
            address=address,
            restaurant=restaurant,
            items=items,
            now=now,
        )
        db.commit()

        persisted_order = _load_order_for_response(db, order_id)
        return PlaceOrderResponse(
            state="PLACED",
            confirmation_id=confirmation.id,
            message="Order placed successfully.",
            order=_serialize_order(persisted_order),
        )

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order state changed concurrently. Refresh and create a new preview if needed.",
        ) from None
    except Exception:
        db.rollback()
        raise


# ---------- Customer order tracking and cancellation ----------

def _get_locked_order_for_user(
    db: Session,
    user_id: UUID,
    order_id: UUID,
) -> Order:
    order = db.scalar(
        select(Order)
        .options(
            selectinload(Order.items),
            selectinload(Order.events),
        )
        .execution_options(populate_existing=True)
        .where(Order.id == order_id, Order.user_id == user_id)
        .with_for_update()
    )
    if order is None:
        raise _not_found("Order not found.")
    return order


def track_order(
    db: Session,
    user: User,
    *,
    order_id: UUID,
) -> OrderResponse:
    """Advance due simulator states and return this user's order snapshot."""
    try:
        order = _get_locked_order_for_user(db, user.id, order_id)
        advance_order_lifecycle(
            db,
            order,
            now=datetime.now(timezone.utc),
        )
        db.commit()
        persisted = _load_order_for_response(db, order.id)
        return _serialize_order(persisted)
    except Exception:
        db.rollback()
        raise


def cancel_order(
    db: Session,
    user: User,
    *,
    order_id: UUID,
    reason: str | None = None,
) -> OrderResponse:
    """Cancel an owned order before preparation starts."""
    try:
        order = _get_locked_order_for_user(db, user.id, order_id)
        now = datetime.now(timezone.utc)
        advance_order_lifecycle(db, order, now=now)

        if order.status not in {
            OrderStatus.PLACED.value,
            OrderStatus.ACCEPTED.value,
        }:
            # Persist any simulator transitions that became due before
            # returning the cancellation conflict.
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This order cannot be cancelled because preparation has started or it is already terminal.",
            )

        normalized_reason = reason.strip() if reason and reason.strip() else None
        previous = order.status
        order.status = OrderStatus.CANCELLED.value
        order.cancelled_at = now
        order.cancellation_reason = normalized_reason
        order.next_transition_at = None
        order.updated_at = now
        db.add(
            OrderStatusEvent(
                order_id=order.id,
                from_status=previous,
                to_status=OrderStatus.CANCELLED.value,
                source=OrderEventSource.CUSTOMER.value,
                note=normalized_reason or "Cancelled by customer.",
                occurred_at=now,
            )
        )
        db.commit()
        persisted = _load_order_for_response(db, order.id)
        return _serialize_order(persisted)
    except Exception:
        db.rollback()
        raise
