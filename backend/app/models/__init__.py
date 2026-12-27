"""Central registry for all SQLAlchemy models."""

from backend.app.models.restaurant import Restaurant
from backend.app.models.cart import Cart, CartItem, CartStatus
from backend.app.models.orders import (
    ConfirmationStage,
    ConfirmationStatus,
    Order,
    OrderConfirmation,
    OrderEventSource,
    OrderItem,
    OrderStatus,
    OrderStatusEvent,
)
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
from backend.app.models.conversation import (
    Conversation,
    ConversationMessage,
    ToolExecution,
)

__all__ = [
    "Restaurant",
    "Cart",
    "CartItem",
    "CartStatus",
    "OrderStatusEvent",
    "OrderStatus",
    "OrderItem",
    "OrderEventSource",
    "OrderConfirmation",
    "Order",
    "ConfirmationStatus",
    "ConfirmationStage",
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
    "Conversation",
    "ConversationMessage",
    "ToolExecution",
]
