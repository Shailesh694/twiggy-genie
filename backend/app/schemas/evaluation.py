"""Request and response schemas for evaluation-token provisioning."""

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.core.cities import canonicalize_city
from backend.app.models.identity import DietType


class EvaluationTokenRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    diet: DietType
    allergens: list[str] = Field(default_factory=list, max_length=7)
    city: str = Field(min_length=1, max_length=80)
    budget: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        le=Decimal("99999999.99"),
    )

    @field_validator("city")
    @classmethod
    def validate_city(cls, value: str) -> str:
        canonical = canonicalize_city(value)

        if canonical is None:
            supported = ", ".join(
                ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]
            )
            raise ValueError(
                f"Unsupported city. Supported dataset cities: {supported}."
            )

        return canonical

    @field_validator("allergens")
    @classmethod
    def normalize_allergens(cls, values: list[str]) -> list[str]:
        normalized = [value.strip().lower() for value in values]

        if any(not value for value in normalized):
            raise ValueError("Allergen codes cannot be blank.")

        return sorted(set(normalized))


class EvaluationTokenResponse(BaseModel):
    token: str