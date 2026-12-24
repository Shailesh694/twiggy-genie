"""Central registry for all SQLAlchemy models."""

from backend.app.models.restaurant import Restaurant
from backend.app.models.dish import Dish, VegType, AllergenInfoStatus
from backend.app.models.allergen import (
    AllergenCatalog,
    DishAllergen,
    SUPPORTED_ALLERGEN_CODES,
)
from backend.app.models.seed_meta import SeedMeta
from backend.app.models.identity import (
    AccountType,
    Address,
    ApiToken,
    DietType,
    TokenType,
    User,
    UserAllergen,
    UserProfile,
)

__all__ = [
    "Restaurant",
    "Dish",
    "VegType",
    "AllergenInfoStatus",
    "AllergenCatalog",
    "DishAllergen",
    "SUPPORTED_ALLERGEN_CODES",
    "SeedMeta",
    "AccountType",
    "Address",
    "ApiToken",
    "DietType",
    "TokenType",
    "User",
    "UserAllergen",
    "UserProfile",
]
