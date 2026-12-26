"""Deterministic, lazy order lifecycle progression."""

import math
from datetime import datetime, timedelta

from backend.app.core.config import settings
from backend.app.models.orders import (
    Order,
    OrderEventSource,
    OrderStatus,
    OrderStatusEvent,
)
from backend.app.services.catalog import (
    DELIVERY_SPEED_KMPH,
    ROAD_DISTANCE_FACTOR,
    haversine_km,
)
from sqlalchemy.orm import Session


def _simulated_delay(simulated_minutes: int) -> timedelta:
    """Convert simulated minutes into wall-clock time using SIM_SPEED."""
    return timedelta(seconds=(simulated_minutes * 60.0) / settings.sim_speed)


def _travel_minutes(order: Order) -> int:
    """Estimate travel time from the restaurant to the snapshotted address."""
    distance_km = haversine_km(
        float(order.restaurant.lat),
        float(order.restaurant.lng),
        float(order.delivery_lat),
        float(order.delivery_lng),
    )
    return max(
        1,
        math.ceil(
            distance_km
            * ROAD_DISTANCE_FACTOR
            / DELIVERY_SPEED_KMPH
            * 60
        ),
    )


def advance_order_lifecycle(
    db: Session,
    order: Order,
    *,
    now: datetime,
) -> bool:
    """Apply all simulator transitions due at ``now`` while the order is locked.

    Scheduled transition timestamps are used as event times. This makes a late
    tracking request deterministic and allows it to catch up through multiple
    due states without inventing a new timeline.
    """
    changed = False

    for _ in range(4):
        if order.next_transition_at is None or order.next_transition_at > now:
            break

        occurred_at = order.next_transition_at
        previous = order.status

        if previous == OrderStatus.PLACED.value:
            following = OrderStatus.ACCEPTED.value
            order.accepted_at = occurred_at
            delay_minutes = 1
        elif previous == OrderStatus.ACCEPTED.value:
            following = OrderStatus.PREPARING.value
            order.preparing_at = occurred_at
            delay_minutes = max(
                (item.prep_minutes for item in order.items),
                default=1,
            )
        elif previous == OrderStatus.PREPARING.value:
            following = OrderStatus.OUT_FOR_DELIVERY.value
            order.out_for_delivery_at = occurred_at
            delay_minutes = _travel_minutes(order)
        elif previous == OrderStatus.OUT_FOR_DELIVERY.value:
            following = OrderStatus.DELIVERED.value
            order.delivered_at = occurred_at
            delay_minutes = 0
        else:
            order.next_transition_at = None
            break

        order.status = following
        order.updated_at = occurred_at
        order.next_transition_at = (
            occurred_at + _simulated_delay(delay_minutes)
            if delay_minutes > 0
            else None
        )
        db.add(
            OrderStatusEvent(
                order_id=order.id,
                from_status=previous,
                to_status=following,
                source=OrderEventSource.SIMULATOR.value,
                note=f"Simulated order transition: {previous} to {following}.",
                occurred_at=occurred_at,
            )
        )
        changed = True

    return changed
