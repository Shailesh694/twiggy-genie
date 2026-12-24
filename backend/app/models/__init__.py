"""Central registry for all SQLAlchemy catalog models."""

from backend.app.models.restaurant import Restaurant
from backend.app.models.dish import Dish, VegType, AllergenInfoStatus
from backend.app.models.allergen import (
    AllergenCatalog,
    DishAllergen,
    SUPPORTED_ALLERGEN_CODES,
)
from backend.app.models.seed_meta import SeedMeta

__all__ = [
    "Restaurant",
    "Dish",
    "VegType",
    "AllergenInfoStatus",
    "AllergenCatalog",
    "DishAllergen",
    "SeedMeta",
    "SUPPORTED_ALLERGEN_CODES",
]
