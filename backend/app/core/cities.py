"""Canonical dataset cities and synthetic evaluation coordinates."""

from decimal import Decimal


CITY_CENTROIDS: dict[str, tuple[Decimal, Decimal]] = {
    "Bengaluru": (Decimal("12.968010"), Decimal("77.587100")),
    "Chennai": (Decimal("13.068930"), Decimal("80.274670")),
    "Delhi": (Decimal("28.622480"), Decimal("77.214570")),
    "Hyderabad": (Decimal("17.389230"), Decimal("78.480360")),
    "Mumbai": (Decimal("19.058970"), Decimal("72.878220")),
    "Pune": (Decimal("18.511590"), Decimal("73.874470")),
}

CITY_STATES: dict[str, str] = {
    "Bengaluru": "Karnataka",
    "Chennai": "Tamil Nadu",
    "Delhi": "Delhi",
    "Hyderabad": "Telangana",
    "Mumbai": "Maharashtra",
    "Pune": "Maharashtra",
}

_CITY_LOOKUP = {
    city.casefold(): city
    for city in CITY_CENTROIDS
}


def canonicalize_city(value: str) -> str | None:
    """Return the canonical dataset city name, or None if unsupported."""
    return _CITY_LOOKUP.get(value.strip().casefold())