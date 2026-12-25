"""Restaurant menu retrieval and per-user dish compatibility assessment."""

from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.models.dish import AllergenInfoStatus, Dish
from backend.app.models.identity import DietType, User
from backend.app.models.restaurant import Restaurant
from backend.app.schemas.menu import (
    MenuDishItem,
    MenuRestaurantSummary,
    RestaurantMenuResponse,
)
from backend.app.services.catalog import (
    get_profile_constraints,
    restaurant_is_open_now,
)


def is_diet_compatible(dish: Dish, diet: DietType) -> bool:
    """Check a dish against the authenticated user's dietary preference."""
    if diet == DietType.VEG:
        return dish.veg_type == "veg"

    if diet == DietType.JAIN:
        return (
            dish.veg_type == "veg"
            and dish.jain_friendly is True
        )

    if diet == DietType.EGGETARIAN:
        return dish.veg_type in ("veg", "egg")

    # Non-vegetarian users may choose from every dataset category.
    return dish.veg_type in ("veg", "egg", "nonveg")


def assess_allergens(
    dish: Dish,
    selected_allergens: list[str],
) -> str:
    """Compare declared dish allergens with the user's avoid-list.

    UNKNOWN is never represented as allergen-free.
    NO_DECLARED_CONFLICT means only that no selected allergen appears
    in the dataset's declared allergen list.
    """
    if dish.allergen_info_status != AllergenInfoStatus.DECLARED.value:
        return "UNKNOWN"

    declared = set(dish.declared_allergen_codes)
    selected = set(selected_allergens)

    if declared.intersection(selected):
        return "DECLARED_CONFLICT"

    return "NO_DECLARED_CONFLICT"


def is_profile_eligible(
    *,
    diet_compatible: bool,
    allergen_assessment: str,
    selected_allergens: list[str],
) -> bool:
    """Apply dietary and known-allergen constraints conservatively."""
    if not diet_compatible:
        return False

    if allergen_assessment == "DECLARED_CONFLICT":
        return False

    # When a user has declared allergies, unknown dish information
    # cannot qualify the dish for recommendation.
    if selected_allergens and allergen_assessment == "UNKNOWN":
        return False

    # This is profile compatibility, NOT a guarantee that a dish is
    # free from undeclared allergens or cross-contamination.
    return True


def get_restaurant_menu(
    db: Session,
    user: User,
    *,
    restaurant_id: str,
    query: str | None = None,
    veg_type: str | None = None,
    jain_friendly: bool | None = None,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
    max_spice_level: int | None = None,
    only_eligible: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> RestaurantMenuResponse:
    """Retrieve a menu and assess every matching dish for this user."""
    if min_price is not None and max_price is not None:
        if min_price > max_price:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="min_price cannot exceed max_price.",
            )

    restaurant = db.scalar(
        select(Restaurant).where(Restaurant.id == restaurant_id)
    )

    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Restaurant not found.",
        )

    diet, selected_allergens = get_profile_constraints(db, user)

    statement = (
        select(Dish)
        .options(selectinload(Dish.allergen_links))
        .where(Dish.restaurant_id == restaurant.id)
        .order_by(Dish.id.asc())
    )

    if veg_type is not None:
        statement = statement.where(Dish.veg_type == veg_type)

    if jain_friendly is not None:
        statement = statement.where(
            Dish.jain_friendly.is_(jain_friendly)
        )

    if min_price is not None:
        statement = statement.where(Dish.price >= min_price)

    if max_price is not None:
        statement = statement.where(Dish.price <= max_price)

    if max_spice_level is not None:
        statement = statement.where(
            Dish.spice_level <= max_spice_level
        )

    if query and query.strip():
        statement = statement.where(
            Dish.name.ilike(f"%{query.strip()}%")
        )

    dishes = db.scalars(statement).all()

    assessed_items: list[MenuDishItem] = []

    for dish in dishes:
        diet_ok = is_diet_compatible(dish, diet)

        allergen_assessment = assess_allergens(
            dish,
            selected_allergens,
        )

        profile_eligible = is_profile_eligible(
            diet_compatible=diet_ok,
            allergen_assessment=allergen_assessment,
            selected_allergens=selected_allergens,
        )

        if only_eligible and not profile_eligible:
            continue

        assessed_items.append(
            MenuDishItem(
                id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                price=dish.price,
                prep_minutes=dish.prep_minutes,
                rating=dish.rating,
                allergen_info_status=dish.allergen_info_status,
                declared_allergens=dish.declared_allergen_codes,
                allergen_assessment=allergen_assessment,
                diet_compatible=diet_ok,
                profile_eligible=profile_eligible,
            )
        )

    total = len(assessed_items)
    page = assessed_items[offset:offset + limit]

    return RestaurantMenuResponse(
        restaurant=MenuRestaurantSummary(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            cuisine=restaurant.cuisine,
            rating=restaurant.rating,
            is_open_now=restaurant_is_open_now(restaurant),
            open_hours=restaurant.open_hours,
        ),
        total_items=total,
        limit=limit,
        offset=offset,
        items=page,
    )
