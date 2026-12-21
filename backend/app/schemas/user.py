"""Request and response models for auth, profile, addresses, tokens and the eval-token contract."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.domain.constants import DEFAULT_BUDGET, Diet
from app.domain.normalize import (
    Allergens,
    normalize_allergens,
    normalize_budget,
    normalize_city,
    normalize_diet,
)

Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class AddressIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Label = "Home"
    line1: Line
    city: str
    # Without coordinates the address is placed at the city centre (there is no geocoder).
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def _city(cls, v: str) -> str:
        return normalize_city(v)


class AddressPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Label | None = None
    line1: Line | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class AddressOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    label: str
    line1: str
    city: str
    lat: float
    lng: float
    is_default: bool


class _ProfileFields(BaseModel):
    """Shared parsing: lenient input, normalised output."""

    @field_validator("diet", check_fields=False)
    @classmethod
    def _diet(cls, v: str | None) -> str | None:
        return None if v is None else normalize_diet(v)

    @field_validator("allergens", check_fields=False)
    @classmethod
    def _allergens(cls, v: list[str] | str | None) -> Allergens | None:
        return None if v is None else normalize_allergens(v)

    @field_validator("default_budget", check_fields=False)
    @classmethod
    def _budget(cls, v: int | float | str | None) -> int | None:
        return None if v is None else normalize_budget(v)


class SignupIn(_ProfileFields):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: Password
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None
    diet: str
    allergens: list[str] | str = Field(default_factory=list, validate_default=True)
    default_budget: int | float | str = Field(default=DEFAULT_BUDGET, validate_default=True)
    address: AddressIn

    @field_validator("password")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("password cannot be blank")
        return v


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: Annotated[str, StringConstraints(max_length=128)]


class ProfilePatch(_ProfileFields):
    """Profile edits. Allergens replace the whole list (canonical and custom terms together)."""

    model_config = ConfigDict(extra="forbid")

    display_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None
    diet: str | None = None
    allergens: list[str] | str | None = None
    default_budget: int | float | str | None = None


class ProfileOut(BaseModel):
    diet: Diet
    allergens: list[str]
    extra_allergens: list[str]
    default_budget: int
    city: str | None


class MeOut(BaseModel):
    id: uuid.UUID
    email: str | None
    display_name: str | None
    is_eval: bool
    profile: ProfileOut
    default_address: AddressOut | None
    addresses: list[AddressOut]


class SessionOut(BaseModel):
    token: str
    token_type: str = "Bearer"  # noqa: S105
    expires_at: datetime
    user: MeOut


class TokenCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] = "MCP client"


class TokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    name: str | None
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None


class TokenCreatedOut(TokenOut):
    token: str  # shown exactly once


class EvalTokenIn(_ProfileFields):
    """POST /api/eval/token. Lenient by design: graders' harnesses may vary spelling and shape."""

    model_config = ConfigDict(extra="ignore")

    # A missing diet defaults to "veg"; the brief's contract always sends one.
    diet: str = "veg"
    allergens: list[str] | str | None = Field(default_factory=list, validate_default=True)
    city: str
    default_budget: int | float | str | None = Field(
        default=DEFAULT_BUDGET,
        validate_default=True,
        validation_alias=AliasChoices("budget", "default_budget"),
    )

    @field_validator("city")
    @classmethod
    def _city(cls, v: str) -> str:
        return normalize_city(v)

    @model_validator(mode="after")
    def _null_means_default(self) -> "EvalTokenIn":
        # An explicit null is treated like an omitted field (unlike ProfilePatch, where null = unchanged).
        if self.allergens is None:
            self.allergens = normalize_allergens(None)
        if self.default_budget is None:
            self.default_budget = DEFAULT_BUDGET
        return self


class EvalTokenOut(BaseModel):
    token: str
