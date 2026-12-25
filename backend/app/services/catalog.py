"""Reusable restaurant discovery, dietary filtering and ETA calculations."""

import math
from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from backend.app.core.cities import (
    CITY_CENTROIDS,
    canonicalize_city,
)
from backend.app.models.allergen import DishAllergen
from backend.app.models.dish import AllergenInfoStatus, Dish
from backend.app.models.identity import (
    Address,
    DietType,
    User,
    UserAllergen,
)
from backend.app.models.restaurant import Restaurant
from backend.app.schemas.catalog import (
    RestaurantSearchItem,
    RestaurantSearchResponse,
)


DELIVERY_TIMEZONE = ZoneInfo("Asia/Kolkata")

# Fixed assumptions: deterministic estimates, not live navigation data.
ROAD_DISTANCE_FACTOR = 1.3
DELIVERY_SPEED_KMPH = 20.0
EARTH_RADIUS_KM = 6371.0088


def get_profile_constraints(
    db: Session,
    user: User,
) -> tuple[DietType, list[str]]:
    """Load dietary and allergen constraints for the authenticated principal."""
    if user.profile is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Authenticated account has no profile.",
        )

    diet = DietType(user.profile.diet)

    allergens = db.scalars(
        select(UserAllergen.allergen_code)
        .where(UserAllergen.user_id == user.id)
        .order_by(UserAllergen.allergen_code)
    ).all()

    return diet, list(allergens)


def diet_compatibility_clauses(diet: DietType) -> list:
    """Return SQL clauses matching the user's dietary preference."""
    if diet == DietType.VEG:
        return [Dish.veg_type == "veg"]

    if diet == DietType.JAIN:
        return [
            Dish.veg_type == "veg",
            Dish.jain_friendly.is_(True),
        ]

    if diet == DietType.EGGETARIAN:
        return [Dish.veg_type.in_(("veg", "egg"))]

    # Non-vegetarian users may choose from all three dataset categories.
    return []


def eligible_dish_clauses(
    diet: DietType,
    allergens: list[str],
    *,
    veg_only: bool = False,
) -> list:
    """Build dish conditions from profile restrictions and search preferences."""
    clauses = list(diet_compatibility_clauses(diet))

    if veg_only:
        clauses.append(Dish.veg_type == "veg")

    if allergens:
        # Missing allergen declarations are UNKNOWN, never allergen-free.
        clauses.append(
            Dish.allergen_info_status == AllergenInfoStatus.DECLARED.value
        )

        matching_allergen = exists(
            select(DishAllergen.dish_id).where(
                DishAllergen.dish_id == Dish.id,
                DishAllergen.allergen_code.in_(allergens),
            )
        )

        clauses.append(~matching_allergen)

    return clauses


def is_within_open_hours(
    open_hours: str,
    current_time: time,
) -> bool:
    """Handle ordinary and overnight HH:MM-HH:MM opening windows."""
    try:
        start_text, end_text = open_hours.split("-", maxsplit=1)
        opening = time.fromisoformat(start_text)
        closing = time.fromisoformat(end_text)
    except (ValueError, TypeError):
        return False

    if opening < closing:
        return opening <= current_time < closing

    if opening > closing:
        # Example: 18:00-02:00.
        return current_time >= opening or current_time < closing

    # Equal start/end is treated as a 24-hour schedule.
    return True


def restaurant_is_open_now(
    restaurant: Restaurant,
    now: datetime | None = None,
) -> bool:
    """Use both the imported availability flag and local opening hours."""
    if not restaurant.is_open:
        return False

    local_now = now or datetime.now(DELIVERY_TIMEZONE)

    if local_now.tzinfo is not None:
        local_now = local_now.astimezone(DELIVERY_TIMEZONE)

    return is_within_open_hours(
        restaurant.open_hours,
        local_now.time().replace(tzinfo=None),
    )


def haversine_km(
    latitude_a: float,
    longitude_a: float,
    latitude_b: float,
    longitude_b: float,
) -> float:
    """Great-circle distance between two WGS84 coordinate pairs."""
    lat_a = math.radians(latitude_a)
    lat_b = math.radians(latitude_b)
    delta_lat = math.radians(latitude_b - latitude_a)
    delta_lng = math.radians(longitude_b - longitude_a)

    value = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat_a)
        * math.cos(lat_b)
        * math.sin(delta_lng / 2) ** 2
    )

    return 2 * EARTH_RADIUS_KM * math.asin(
        min(1.0, math.sqrt(value))
    )


def estimate_delivery_times(
    restaurant: Restaurant,
    origin_lat: Decimal,
    origin_lng: Decimal,
    average_prep_minutes: Decimal,
) -> tuple[Decimal, int, int, int]:
    """Return distance, prep, travel and total ETA estimates."""
    distance = haversine_km(
        float(origin_lat),
        float(origin_lng),
        float(restaurant.lat),
        float(restaurant.lng),
    )

    estimated_prep = max(1, math.ceil(float(average_prep_minutes)))

    travel_minutes = math.ceil(
        distance
        * ROAD_DISTANCE_FACTOR
        / DELIVERY_SPEED_KMPH
        * 60
    )

    total_eta = estimated_prep + travel_minutes

    return (
        Decimal(str(round(distance, 2))),
        estimated_prep,
        travel_minutes,
        total_eta,
    )


def search_restaurants(
    db: Session,
    user: User,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    max_price_band: int | None = None,
    min_rating: Decimal | None = None,
    open_now: bool | None = None,
    veg_only: bool = False,
    max_eta_minutes: int | None = None,
    limit: int = 20,
    offset: int = 0,
) -> RestaurantSearchResponse:
    """Find restaurants with at least one dish eligible for this principal."""
    diet, allergens = get_profile_constraints(db, user)

    default_address = db.scalar(
        select(Address)
        .where(
            Address.user_id == user.id,
            Address.is_active.is_(True),
            Address.is_default.is_(True),
        )
        .order_by(Address.created_at.desc())
    )

    if city is not None:
        canonical_city = canonicalize_city(city)

        if canonical_city is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="City is not part of the supported restaurant dataset.",
            )
    else:
        if default_address is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provide a city or add an active default delivery address.",
            )

        canonical_city = canonicalize_city(default_address.city)

        if canonical_city is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Default address city is not supported by this dataset.",
            )

    if (
        default_address is not None
        and canonicalize_city(default_address.city) == canonical_city
    ):
        origin_lat = default_address.lat
        origin_lng = default_address.lng
        distance_origin = "default_address"
    else:
        origin_lat, origin_lng = CITY_CENTROIDS[canonical_city]
        distance_origin = "city_centroid"

    dish_clauses = eligible_dish_clauses(
        diet,
        allergens,
        veg_only=veg_only,
    )

    correlated_dishes = (
        select(Dish.id)
        .where(
            Dish.restaurant_id == Restaurant.id,
            *dish_clauses,
        )
        .correlate(Restaurant)
    )

    eligible_exists = exists(correlated_dishes)

    eligible_count = (
        select(func.count(Dish.id))
        .where(
            Dish.restaurant_id == Restaurant.id,
            *dish_clauses,
        )
        .correlate(Restaurant)
        .scalar_subquery()
    )

    average_prep = (
        select(func.avg(Dish.prep_minutes))
        .where(
            Dish.restaurant_id == Restaurant.id,
            *dish_clauses,
        )
        .correlate(Restaurant)
        .scalar_subquery()
    )

    filters = [
        Restaurant.city == canonical_city,
        eligible_exists,
    ]

    if cuisine and cuisine.strip():
        filters.append(
            Restaurant.cuisine.ilike(f"%{cuisine.strip()}%")
        )

    if query and query.strip():
        term = f"%{query.strip()}%"
        filters.append(
            or_(
                Restaurant.name.ilike(term),
                Restaurant.cuisine.ilike(term),
            )
        )

    if max_price_band is not None:
        filters.append(Restaurant.price_band <= max_price_band)

    if min_rating is not None:
        filters.append(Restaurant.rating >= min_rating)

    statement = (
        select(Restaurant, eligible_count, average_prep)
        .where(*filters)
    )

    rows = db.execute(statement).all()
    now = datetime.now(DELIVERY_TIMEZONE)

    results: list[tuple[RestaurantSearchItem, Decimal]] = []

    for restaurant, dish_count, prep_average in rows:
        if not dish_count or prep_average is None:
            continue

        is_open = restaurant_is_open_now(restaurant, now)

        if open_now is not None and is_open != open_now:
            continue

        distance, prep, travel, eta = estimate_delivery_times(
            restaurant,
            origin_lat,
            origin_lng,
            Decimal(str(prep_average)),
        )

        if max_eta_minutes is not None and eta > max_eta_minutes:
            continue

        item = RestaurantSearchItem(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            cuisine=restaurant.cuisine,
            rating=restaurant.rating,
            price_band=restaurant.price_band,
            open_hours=restaurant.open_hours,
            is_open_now=is_open,
            eligible_dish_count=int(dish_count),
            distance_km=distance,
            estimated_prep_minutes=prep,
            travel_minutes=travel,
            eta_minutes=eta,
        )

        results.append((item, restaurant.rating))

    # Stable ranking keeps repeated searches deterministic.
    results.sort(
        key=lambda pair: (
            -pair[1],
            pair[0].eta_minutes,
            pair[0].id,
        )
    )

    total = len(results)
    page = [item for item, _ in results[offset:offset + limit]]

    return RestaurantSearchResponse(
        city=canonical_city,
        distance_origin=distance_origin,
        total=total,
        limit=limit,
        offset=offset,
        results=page,
    )
