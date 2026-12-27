"""Cart operations, ownership enforcement and price calculation."""

from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload, Session

from backend.app.models.cart import Cart, CartItem, CartStatus
from backend.app.models.dish import Dish
from backend.app.models.identity import User
from backend.app.models.restaurant import Restaurant
from backend.app.schemas.cart import (
    CartItemPublic,
    CartResponse,
)
from backend.app.services.catalog import get_profile_constraints
from backend.app.services.menu import (
    assess_allergens,
    is_diet_compatible,
    is_profile_eligible,
)


MAX_CART_ITEM_QUANTITY = 99
MONEY_QUANTUM = Decimal("0.01")


def _not_found(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=message,
    )


def _lock_user(db: Session, user_id: UUID) -> None:
    """Serialize cart mutations for one authenticated user."""
    db.execute(
        select(User.id)
        .where(User.id == user_id)
        .with_for_update()
    )


def _get_restaurant(db: Session, restaurant_id: str) -> Restaurant:
    restaurant = db.get(Restaurant, restaurant_id)

    if restaurant is None:
        raise _not_found("Restaurant not found.")

    return restaurant


def _get_active_cart(
    db: Session,
    user_id: UUID,
    restaurant_id: str,
    *,
    for_update: bool = False,
) -> Cart | None:
    statement = select(Cart).where(
        Cart.user_id == user_id,
        Cart.restaurant_id == restaurant_id,
        Cart.status == CartStatus.ACTIVE.value,
    )

    if for_update:
        statement = statement.with_for_update()

    return db.scalar(statement)


def _get_cart_with_details(
    db: Session,
    user_id: UUID,
    restaurant_id: str,
) -> Cart | None:
    statement = (
        select(Cart)
        .execution_options(populate_existing=True)
        .options(
            joinedload(Cart.restaurant),
            selectinload(Cart.items)
            .joinedload(CartItem.dish)
            .selectinload(Dish.allergen_links),
        )
        .where(
            Cart.user_id == user_id,
            Cart.restaurant_id == restaurant_id,
            Cart.status == CartStatus.ACTIVE.value,
        )
    )

    return db.scalar(statement)


def _check_version(cart: Cart, expected_version: int) -> None:
    if cart.version != expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": (
                    "Cart was modified by another request. "
                    "Refresh the cart and retry."
                ),
                "current_version": cart.version,
            },
        )


def _validate_dish_for_user(
    dish: Dish,
    diet,
    allergens: list[str],
) -> None:
    diet_compatible = is_diet_compatible(dish, diet)
    allergen_assessment = assess_allergens(dish, allergens)

    if not diet_compatible:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Dish is incompatible with the user's dietary preference.",
        )

    if allergen_assessment == "DECLARED_CONFLICT":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Dish contains an allergen in the user's avoid list.",
        )

    if allergens and allergen_assessment == "UNKNOWN":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Dish allergen information is unspecified. "
                "It cannot be added for a profile with declared allergies."
            ),
        )


def _commit_mutation(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cart state changed concurrently. Refresh and retry.",
        ) from None


def _build_cart_response(
    cart: Cart,
    diet,
    allergens: list[str],
) -> CartResponse:
    public_items: list[CartItemPublic] = []
    subtotal = Decimal("0.00")
    total_quantity = 0

    for cart_item in sorted(cart.items, key=lambda item: item.dish_id):
        dish = cart_item.dish
        quantity = cart_item.quantity

        diet_compatible = is_diet_compatible(dish, diet)
        allergen_assessment = assess_allergens(dish, allergens)

        profile_eligible = is_profile_eligible(
            diet_compatible=diet_compatible,
            allergen_assessment=allergen_assessment,
            selected_allergens=allergens,
        )

        line_total = (
            dish.price * quantity
        ).quantize(MONEY_QUANTUM)

        subtotal += line_total
        total_quantity += quantity

        public_items.append(
            CartItemPublic(
                dish_id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                quantity=quantity,
                unit_price=dish.price,
                line_total=line_total,
                allergen_info_status=dish.allergen_info_status,
                declared_allergens=dish.declared_allergen_codes,
                allergen_assessment=allergen_assessment,
                diet_compatible=diet_compatible,
                profile_eligible=profile_eligible,
            )
        )

    return CartResponse(
        id=cart.id,
        restaurant_id=cart.restaurant_id,
        restaurant_name=cart.restaurant.name,
        city=cart.restaurant.city,
        status=CartStatus.ACTIVE.value,
        version=cart.version,
        item_count=len(public_items),
        total_quantity=total_quantity,
        subtotal=subtotal.quantize(MONEY_QUANTUM),
        created_at=cart.created_at,
        updated_at=cart.updated_at,
        items=public_items,
    )


def get_cart(
    db: Session,
    user: User,
    *,
    restaurant_id: str,
) -> CartResponse | None:
    """Return this user's active cart, or None when no cart exists."""
    _get_restaurant(db, restaurant_id)

    diet, allergens = get_profile_constraints(db, user)

    cart = _get_cart_with_details(
        db,
        user.id,
        restaurant_id,
    )

    if cart is None:
        return None

    return _build_cart_response(cart, diet, allergens)


def add_cart_item(
    db: Session,
    user: User,
    *,
    restaurant_id: str,
    dish_id: str,
    quantity: int = 1,
) -> CartResponse:
    """Add quantity to a dish, creating the active cart when necessary."""
    if not 1 <= quantity <= MAX_CART_ITEM_QUANTITY:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Quantity must be between 1 and 99.",
        )

    _lock_user(db, user.id)
    _get_restaurant(db, restaurant_id)

    diet, allergens = get_profile_constraints(db, user)

    dish = db.scalar(
        select(Dish)
        .options(selectinload(Dish.allergen_links))
        .where(
            Dish.id == dish_id,
            Dish.restaurant_id == restaurant_id,
        )
    )

    if dish is None:
        raise _not_found("Dish not found in this restaurant.")

    _validate_dish_for_user(dish, diet, allergens)

    cart = _get_active_cart(
        db,
        user.id,
        restaurant_id,
        for_update=True,
    )

    is_new_cart = cart is None

    if is_new_cart:
        cart = Cart(
            user_id=user.id,
            restaurant_id=restaurant_id,
            status=CartStatus.ACTIVE.value,
            version=1,
        )
        db.add(cart)
        db.flush()
    else:
        existing_item = db.scalar(
            select(CartItem)
            .where(
                CartItem.cart_id == cart.id,
                CartItem.dish_id == dish_id,
            )
            .with_for_update()
        )

        if existing_item is not None:
            new_quantity = existing_item.quantity + quantity

            if new_quantity > MAX_CART_ITEM_QUANTITY:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="A dish cannot exceed 99 units in one cart.",
                )

            existing_item.quantity = new_quantity
        else:
            db.add(
                CartItem(
                    cart_id=cart.id,
                    dish_id=dish_id,
                    quantity=quantity,
                )
            )

        cart.version += 1

    if is_new_cart:
        db.add(
            CartItem(
                cart_id=cart.id,
                dish_id=dish_id,
                quantity=quantity,
            )
        )

    _commit_mutation(db)

    result = get_cart(
        db,
        user,
        restaurant_id=restaurant_id,
    )

    if result is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Cart could not be loaded after saving.",
        )

    return result


def update_cart_item_quantity(
    db: Session,
    user: User,
    *,
    restaurant_id: str,
    dish_id: str,
    quantity: int,
    version: int,
) -> CartResponse:
    """Set an exact quantity using optimistic cart-version checking."""
    _lock_user(db, user.id)

    cart = _get_active_cart(
        db,
        user.id,
        restaurant_id,
        for_update=True,
    )

    if cart is None:
        raise _not_found("Active cart not found.")

    _check_version(cart, version)

    item = db.scalar(
        select(CartItem)
        .options(
            selectinload(CartItem.dish)
            .selectinload(Dish.allergen_links)
        )
        .where(
            CartItem.cart_id == cart.id,
            CartItem.dish_id == dish_id,
        )
        .with_for_update()
    )

    if item is None:
        raise _not_found("Dish is not in this cart.")

    # Profile preferences may have changed since this dish was added.
    diet, allergens = get_profile_constraints(db, user)
    _validate_dish_for_user(item.dish, diet, allergens)

    if not 1 <= quantity <= MAX_CART_ITEM_QUANTITY:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Quantity must be between 1 and 99.",
        )

    item.quantity = quantity
    cart.version += 1

    _commit_mutation(db)

    result = get_cart(db, user, restaurant_id=restaurant_id)

    if result is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Cart could not be loaded after saving.",
        )

    return result


def remove_cart_item(
    db: Session,
    user: User,
    *,
    restaurant_id: str,
    dish_id: str,
    version: int,
) -> CartResponse:
    """Remove one dish from the active cart."""
    _lock_user(db, user.id)

    cart = _get_active_cart(
        db,
        user.id,
        restaurant_id,
        for_update=True,
    )

    if cart is None:
        raise _not_found("Active cart not found.")

    _check_version(cart, version)

    item = db.scalar(
        select(CartItem)
        .where(
            CartItem.cart_id == cart.id,
            CartItem.dish_id == dish_id,
        )
        .with_for_update()
    )

    if item is None:
        raise _not_found("Dish is not in this cart.")

    db.delete(item)
    cart.version += 1

    _commit_mutation(db)

    result = get_cart(db, user, restaurant_id=restaurant_id)

    if result is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Cart could not be loaded after saving.",
        )

    return result


def clear_cart(
    db: Session,
    user: User,
    *,
    restaurant_id: str,
    version: int,
) -> CartResponse:
    """Remove every item while retaining the active cart."""
    _lock_user(db, user.id)

    cart = _get_active_cart(
        db,
        user.id,
        restaurant_id,
        for_update=True,
    )

    if cart is None:
        raise _not_found("Active cart not found.")

    _check_version(cart, version)

    result = db.execute(
        delete(CartItem).where(CartItem.cart_id == cart.id)
    )

    if result.rowcount:
        cart.version += 1
        _commit_mutation(db)

    response = get_cart(db, user, restaurant_id=restaurant_id)

    if response is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Cart could not be loaded after clearing.",
        )

    return response

def mutate_cart_item(
    db: Session,
    user: User,
    *,
    restaurant_id: str,
    dish_id: str,
    quantity: int,
    mode: str = "add",
    replace_cart: bool = False,
    version: int | None = None,
) -> CartResponse:
    """Atomically add, set, or replace cart contents with one dish."""
    if mode not in {"add", "set"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Mode must be either 'add' or 'set'.",
        )

    if not 1 <= quantity <= MAX_CART_ITEM_QUANTITY:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Quantity must be between 1 and 99.",
        )

    _lock_user(db, user.id)
    _get_restaurant(db, restaurant_id)

    diet, allergens = get_profile_constraints(db, user)

    dish = db.scalar(
        select(Dish)
        .options(selectinload(Dish.allergen_links))
        .where(
            Dish.id == dish_id,
            Dish.restaurant_id == restaurant_id,
        )
    )

    if dish is None:
        raise _not_found("Dish not found in this restaurant.")

    _validate_dish_for_user(dish, diet, allergens)

    cart = _get_active_cart(
        db,
        user.id,
        restaurant_id,
        for_update=True,
    )

    if cart is None:
        if version is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="No active cart exists. Refresh before retrying.",
            )

        cart = Cart(
            user_id=user.id,
            restaurant_id=restaurant_id,
            status=CartStatus.ACTIVE.value,
            version=1,
        )
        db.add(cart)
        db.flush()

        db.add(
            CartItem(
                cart_id=cart.id,
                dish_id=dish_id,
                quantity=quantity,
            )
        )
    else:
        if (mode == "set" or replace_cart) and version is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "The current cart version is required for set "
                    "and replace operations. View the cart first."
                ),
            )

        if version is not None:
            _check_version(cart, version)

        if replace_cart:
            # Delete and insert inside the same transaction.
            db.execute(
                delete(CartItem).where(CartItem.cart_id == cart.id)
            )
            db.add(
                CartItem(
                    cart_id=cart.id,
                    dish_id=dish_id,
                    quantity=quantity,
                )
            )
        else:
            item = db.scalar(
                select(CartItem)
                .where(
                    CartItem.cart_id == cart.id,
                    CartItem.dish_id == dish_id,
                )
                .with_for_update()
            )

            if mode == "add":
                if item is None:
                    db.add(
                        CartItem(
                            cart_id=cart.id,
                            dish_id=dish_id,
                            quantity=quantity,
                        )
                    )
                else:
                    new_quantity = item.quantity + quantity

                    if new_quantity > MAX_CART_ITEM_QUANTITY:
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="A dish cannot exceed 99 units in one cart.",
                        )

                    item.quantity = new_quantity
            else:
                # Set mode performs an exact upsert.
                if item is None:
                    db.add(
                        CartItem(
                            cart_id=cart.id,
                            dish_id=dish_id,
                            quantity=quantity,
                        )
                    )
                else:
                    item.quantity = quantity

        cart.version += 1

    _commit_mutation(db)

    response = get_cart(
        db,
        user,
        restaurant_id=restaurant_id,
    )

    if response is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Cart could not be loaded after saving.",
        )

    return response
