"""Request and response schemas for profiles, allergens and addresses."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.models.identity import DietType


class ProfilePublic(BaseModel):
    user_id: UUID
    diet: str
    preferred_budget: Decimal | None
    updated_at: datetime


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    diet: DietType | None = None
    preferred_budget: Decimal | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_changes(self):
        if not self.model_fields_set:
            raise ValueError("Provide at least one profile field to update.")

        if "diet" in self.model_fields_set and self.diet is None:
            raise ValueError("Diet cannot be null.")

        return self


class AllergenPreferences(BaseModel):
    allergens: list[str]


class AllergenPreferencesUpdate(BaseModel):
    allergens: list[str] = Field(default_factory=list, max_length=7)


class AddressCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    label: str = Field(default="Home", min_length=1, max_length=40)
    address_line1: str = Field(min_length=1, max_length=240)
    address_line2: str | None = Field(default=None, max_length=240)
    locality: str | None = Field(default=None, max_length=120)
    city: str = Field(min_length=1, max_length=80)
    state: str | None = Field(default=None, max_length=80)
    postal_code: str | None = Field(default=None, max_length=20)
    country: str = Field(default="India", min_length=1, max_length=80)
    lat: Decimal = Field(ge=Decimal("-90"), le=Decimal("90"))
    lng: Decimal = Field(ge=Decimal("-180"), le=Decimal("180"))
    is_default: bool = False


class AddressUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    version: int = Field(ge=1)

    label: str | None = Field(default=None, min_length=1, max_length=40)
    address_line1: str | None = Field(default=None, min_length=1, max_length=240)
    address_line2: str | None = Field(default=None, max_length=240)
    locality: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, min_length=1, max_length=80)
    state: str | None = Field(default=None, max_length=80)
    postal_code: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, min_length=1, max_length=80)
    lat: Decimal | None = Field(
        default=None,
        ge=Decimal("-90"),
        le=Decimal("90"),
    )
    lng: Decimal | None = Field(
        default=None,
        ge=Decimal("-180"),
        le=Decimal("180"),
    )

    @model_validator(mode="after")
    def validate_changes(self):
        changed_fields = self.model_fields_set - {"version"}

        if not changed_fields:
            raise ValueError("Provide at least one address field to update.")

        non_nullable = {
            "label",
            "address_line1",
            "city",
            "country",
            "lat",
            "lng",
        }

        for field in non_nullable.intersection(changed_fields):
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null.")

        return self


class AddressDefaultRequest(BaseModel):
    version: int = Field(ge=1)


class AddressPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    label: str
    address_line1: str
    address_line2: str | None
    locality: str | None
    city: str
    state: str | None
    postal_code: str | None
    country: str
    lat: Decimal
    lng: Decimal
    is_default: bool
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime