"""Pydantic v2 schemas shared across REST API, MCP tools, and Genie agent."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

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
    budget: int | None = Field(default=None, ge=0, description="Budget in whole rupees")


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
    budget_rupees: int | None = Field(default=500, ge=0, le=100_000)


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    address: str | None = Field(default=None, min_length=1, max_length=240)
    city: str | None = Field(default=None, min_length=2, max_length=60)
    lat: float | None = None
    lng: float | None = None
    diet: DietType | None = None
    allergens: list[str] | None = None
    budget_rupees: int | None = Field(default=None, ge=0, le=100_000)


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
    price_rupees: int = Field(ge=0)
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


class AddToCartRequest(BaseModel):
    dish_id: str = Field(min_length=1, max_length=32)
    quantity: int = Field(default=1, ge=1, le=20)
    replace_cart: bool = False


class PreviewOrderRequest(BaseModel):
    address: str | None = Field(default=None, min_length=1, max_length=240)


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
    max_total_rupees: int | None = Field(default=None, ge=0)
    max_eta_minutes: int | None = Field(default=None, ge=1)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    light_only: bool = False
    dessert_only: bool = False
    servings: int = Field(default=1, ge=1, le=20)
    extra_allergens: list[str] = Field(default_factory=list)
    tighter_diet: DietType | None = None
