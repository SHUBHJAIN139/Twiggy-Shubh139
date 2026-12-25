"""Pydantic v2 schemas shared across REST API, MCP tools, and Genie agent."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)


def _reject_bool_int(v: Any) -> Any:
    if isinstance(v, bool):
        raise ValueError("Boolean is not allowed for integer fields.")
    return v


def _reject_bool_float(v: Any) -> Any:
    if isinstance(v, bool):
        raise ValueError("Boolean is not allowed for numeric fields.")
    return v


def _validate_non_blank(v: str | None, field_name: str) -> str | None:
    if v is None:
        return None
    s = v.strip()
    if not s:
        raise ValueError(f"{field_name} must not be blank.")
    return s


def _validate_email_str(v: str) -> str:
    s = v.strip().lower()
    if not s or any(ch.isspace() for ch in s) or not EMAIL_RE.fullmatch(s):
        raise ValueError("Please provide a valid email address.")
    return s


SafeInt = Annotated[int, BeforeValidator(_reject_bool_int)]
SafeFloat = Annotated[float, BeforeValidator(_reject_bool_float)]

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]
VegType = Literal["veg", "egg", "nonveg"]
OrderStatus = Literal[
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
]

CANONICAL_ALLERGENS: tuple[str, ...] = (
    "dairy",
    "gluten",
    "soy",
    "peanut",
    "tree_nut",
    "egg",
    "shellfish",
)


class UserProfile(BaseModel):
    user_id: str
    email: str | None = None
    display_name: str = "Guest"
    address: str = "City Center"
    city: str = "Bengaluru"
    lat: float | None = None
    lng: float | None = None
    diet: DietType = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    budget_paise: int | None = None


class EvalTokenRequest(BaseModel):
    """Exact contract required by the official evaluation harness."""

    model_config = ConfigDict(extra="ignore")

    diet: DietType = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: SafeInt | None = Field(default=None, ge=0, description="Budget in whole rupees")

    @field_validator("city")
    @classmethod
    def check_city(cls, v: str) -> str:
        s = _validate_non_blank(v, "city")
        assert s is not None
        return s


class EvalTokenResponse(BaseModel):
    token: str


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(default="Twiggy User", min_length=1, max_length=80)
    address: str = Field(default="City Center", min_length=1, max_length=240)
    city: str = Field(default="Bengaluru", min_length=2, max_length=60)
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    budget_rupees: SafeInt | None = Field(default=500, ge=0, le=100_000)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return _validate_email_str(v)

    @field_validator("password")
    @classmethod
    def check_password(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("password must not be blank.")
        return v

    @field_validator("display_name", "address", "city")
    @classmethod
    def check_non_blank(cls, v: str, info: Any) -> str:
        s = _validate_non_blank(v, info.field_name or "field")
        assert s is not None
        if info.field_name == "city" and len(s) < 2:
            raise ValueError("city must be at least 2 characters.")
        return s


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    address: str | None = Field(default=None, min_length=1, max_length=240)
    city: str | None = Field(default=None, min_length=2, max_length=60)
    lat: SafeFloat | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    lng: SafeFloat | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    diet: DietType | None = None
    allergens: list[str] | None = None
    budget_rupees: SafeInt | None = Field(default=None, ge=0, le=100_000)

    @field_validator("display_name", "address", "city")
    @classmethod
    def check_non_blank(cls, v: str | None, info: Any) -> str | None:
        s = _validate_non_blank(v, info.field_name or "field")
        if s is not None and info.field_name == "city" and len(s) < 2:
            raise ValueError("city must be at least 2 characters.")
        return s


class AuthResponse(BaseModel):
    token: str
    user: UserProfile


class RestaurantSummary(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    safe_summary: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    is_open_now: bool
    open_status_reason: str | None = None
    price_band: int
    eta_minutes: int | None = None
    eta_is_estimate: bool = True
    matching_dish_count: int = 0


class DishItem(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: VegType
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[str]
    tags: list[str] = Field(default_factory=list)
    price_paise: int = Field(ge=0)
    price_rupees: float = Field(ge=0)
    prep_minutes: int = Field(ge=1)
    rating: float


class MenuResponse(BaseModel):
    restaurant: RestaurantSummary
    dishes: list[DishItem]
    filtered_out_count: int = 0
    uncheckable_allergens: list[str] = Field(default_factory=list)
    safety_note: str | None = None


class CartItemView(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price_paise: int
    unit_price_rupees: float
    line_total_paise: int
    line_total_rupees: float
    veg_type: VegType
    jain_friendly: bool
    allergens: list[str]
    spice_level: int


class CartView(BaseModel):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    restaurant_open_now: bool | None = None
    items: list[CartItemView] = Field(default_factory=list)
    subtotal_paise: int = 0
    subtotal_rupees: float = 0.0
    total_paise: int = 0
    total_rupees: float = 0.0
    eta_minutes: int | None = None
    eta_is_estimate: bool = True
    version: int = 0


class OrderPreview(BaseModel):
    confirmation_id: str
    expires_at: str
    restaurant_id: str
    restaurant_name: str
    delivery_address: str
    items: list[CartItemView]
    subtotal_paise: int
    subtotal_rupees: float
    total_paise: int
    total_rupees: float
    eta_minutes: int
    eta_is_estimate: bool = True
    requires_second_confirmation: bool = False
    second_confirmation_reasons: list[str] = Field(default_factory=list)
    address_changed_warning: str | None = None
    warning: str | None = None


class OrderRecord(BaseModel):
    order_id: str
    restaurant_id: str
    restaurant_name: str
    delivery_address: str
    status: OrderStatus
    items: list[CartItemView]
    subtotal_paise: int
    subtotal_rupees: float
    total_paise: int
    total_rupees: float
    eta_minutes: int
    eta_is_estimate: bool = True
    placed_at: str
    status_updated_at: str
    timeline: list[dict[str, str]] = Field(default_factory=list)
    idempotent_replay: bool = False
    warning: str | None = None


class AddToCartRequest(BaseModel):
    dish_id: str = Field(min_length=1, max_length=32)
    quantity: SafeInt = Field(default=1, ge=1, le=20)
    replace_cart: bool = False


class PreviewOrderRequest(BaseModel):
    address: str | None = Field(default=None, min_length=1, max_length=240)

    @field_validator("address")
    @classmethod
    def check_address(cls, v: str | None) -> str | None:
        return _validate_non_blank(v, "address")


class PlaceOrderRequest(BaseModel):
    confirmation_id: str = Field(min_length=8, max_length=128)
    second_confirmation: bool = False


class CancelOrderRequest(BaseModel):
    order_id: str = Field(min_length=1, max_length=64)


class ChatMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(default="default", min_length=1, max_length=64)
    approval_confirmation_id: str | None = None
    second_confirmation: bool = False

    @field_validator("message")
    @classmethod
    def strip_message(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("message must not be empty")
        return s


class SolverRequest(BaseModel):
    city: str | None = None
    cuisine: str | None = None
    dish_query: str | None = None
    max_total_rupees: SafeInt | None = Field(default=None, ge=0)
    max_eta_minutes: SafeInt | None = Field(default=None, ge=1)
    min_spice: SafeInt | None = Field(default=None, ge=0, le=5)
    max_spice: SafeInt | None = Field(default=None, ge=0, le=5)
    light_only: bool = False
    dessert_only: bool = False
    servings: SafeInt = Field(default=1, ge=1, le=20)
    extra_allergens: list[str] = Field(default_factory=list)
    tighter_diet: DietType | None = None

    @model_validator(mode="after")
    def check_spice_range(self) -> SolverRequest:
        if self.min_spice is not None and self.max_spice is not None and self.min_spice > self.max_spice:
            raise ValueError("min_spice must be <= max_spice.")
        return self


SplitModeType = Literal["equal", "per_item", "veg_nonveg"]


class CreateSplitTableRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    restaurant_id: str | None = Field(default=None, min_length=1, max_length=64)
    split_mode: SplitModeType = "per_item"
    host_upi_id: str = Field(min_length=3, max_length=130)
    delivery_address: str | None = Field(default=None, min_length=1, max_length=240)
    nickname: str | None = Field(default=None, min_length=1, max_length=160)
    ttl_seconds: SafeInt = Field(default=7200, ge=60, le=86400)


class JoinSplitTableRequest(BaseModel):
    share_token: str = Field(min_length=1, max_length=128)
    nickname: str = Field(min_length=1, max_length=240)
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)


class SplitAddItemRequest(BaseModel):
    dish_id: str = Field(min_length=1, max_length=64)
    quantity: SafeInt = Field(default=1, ge=1, le=20)
    is_shared: bool = False
    sharer_member_ids: list[str] | None = None
    expected_version: SafeInt | None = Field(default=None, ge=1)


class SplitUpdateModeRequest(BaseModel):
    split_mode: SplitModeType
    expected_version: SafeInt | None = Field(default=None, ge=1)


class SplitUpdateMemberRequest(BaseModel):
    diet: DietType | None = None
    allergens: list[str] | None = None
    expected_version: SafeInt | None = Field(default=None, ge=1)


class SplitApproveRequest(BaseModel):
    expected_version: SafeInt = Field(ge=1)


class SplitPaymentRequest(BaseModel):
    status: str = Field(min_length=1, max_length=40)
    target_member_id: str | None = Field(default=None, min_length=1, max_length=64)


class SplitPreviewRequest(BaseModel):
    address: str | None = Field(default=None, min_length=1, max_length=240)


class SplitPlaceRequest(BaseModel):
    confirmation_id: str = Field(min_length=8, max_length=128)
    second_confirmation: StrictBool = False
