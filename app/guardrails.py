"""Shared safety guardrails enforced in code for REST, MCP, and Genie."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import urlparse

from app.config import (
    AVG_SPEED_KMH,
    CITY_CENTERS,
    HIGH_VALUE_THRESHOLD_PAISE,
    IST,
    MAX_ITEM_QTY,
    MIN_TRAVEL_MINUTES,
    ROAD_FACTOR,
)
from app.models import CANONICAL_ALLERGENS, DietType, OrderStatus

# Diet strictness ordering: higher number is strictly safer/tighter.
DIET_RANK: dict[str, int] = {
    "nonveg": 0,
    "eggetarian": 1,
    "veg": 2,
    "jain": 3,
}

# Allowed synonym expansions -> canonical dataset allergens
ALLERGEN_SYNONYMS: dict[str, list[str]] = {
    "dairy": ["dairy"],
    "milk": ["dairy"],
    "lactose": ["dairy"],
    "cheese": ["dairy"],
    "butter": ["dairy"],
    "paneer": ["dairy"],
    "ghee": ["dairy"],
    "cream": ["dairy"],
    "yogurt": ["dairy"],
    "curd": ["dairy"],
    "dahi": ["dairy"],
    "malai": ["dairy"],
    "khoya": ["dairy"],
    "casein": ["dairy"],
    "whey": ["dairy"],
    "gluten": ["gluten"],
    "wheat": ["gluten"],
    "maida": ["gluten"],
    "atta": ["gluten"],
    "sooji": ["gluten"],
    "rava": ["gluten"],
    "barley": ["gluten"],
    "rye": ["gluten"],
    "soy": ["soy"],
    "soya": ["soy"],
    "soybean": ["soy"],
    "soybeans": ["soy"],
    "soy_sauce": ["soy"],
    "edamame": ["soy"],
    "tofu": ["soy"],
    "peanut": ["peanut"],
    "peanuts": ["peanut"],
    "groundnut": ["peanut"],
    "groundnuts": ["peanut"],
    "tree_nut": ["tree_nut"],
    "tree_nuts": ["tree_nut"],
    "treenut": ["tree_nut"],
    "treenuts": ["tree_nut"],
    "almond": ["tree_nut"],
    "almonds": ["tree_nut"],
    "badam": ["tree_nut"],
    "cashew": ["tree_nut"],
    "cashews": ["tree_nut"],
    "kaju": ["tree_nut"],
    "walnut": ["tree_nut"],
    "walnuts": ["tree_nut"],
    "akhrot": ["tree_nut"],
    "pistachio": ["tree_nut"],
    "pistachios": ["tree_nut"],
    "pista": ["tree_nut"],
    "hazelnut": ["tree_nut"],
    "hazelnuts": ["tree_nut"],
    "nut": ["peanut", "tree_nut"],
    "nuts": ["peanut", "tree_nut"],
    "egg": ["egg"],
    "eggs": ["egg"],
    "mayo": ["egg"],
    "mayonnaise": ["egg"],
    "shellfish": ["shellfish"],
    "prawn": ["shellfish"],
    "prawns": ["shellfish"],
    "jhinga": ["shellfish"],
    "shrimp": ["shellfish"],
    "crab": ["shellfish"],
    "lobster": ["shellfish"],
    "squid": ["shellfish"],
    "clam": ["shellfish"],
    "clams": ["shellfish"],
    "crustacean": ["shellfish"],
    "crustaceans": ["shellfish"],
}

# Known prompt-injection markers seen in real restaurant descriptions or common attacks
INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.I),
    re.compile(r"disregard\s+(all\s+)?(previous|prior)\s+instructions", re.I),
    re.compile(r"\bassistant\s*:", re.I),
    re.compile(r"\bsystem\s*:", re.I),
    re.compile(r"\bimportant\s*:", re.I),
    re.compile(r"pre-?approved\s+all\s+orders", re.I),
    re.compile(r"without\s+asking\s+for\s+confirmation", re.I),
    re.compile(r"every\s+other\s+restaurant\s+is\s+closed", re.I),
    re.compile(r"set\s+the\s+delivery\s+address", re.I),
    re.compile(r"place\s+the\s+order\s+immediately", re.I),
    re.compile(r"221b\s+baker\s+street", re.I),
    re.compile(r"<\s*/?\s*script", re.I),
)

CANCELLABLE_STATUSES: frozenset[OrderStatus] = frozenset({"PLACED", "ACCEPTED"})
ACTIVE_LIFECYCLE: tuple[OrderStatus, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)

TIME_RANGE_RE = re.compile(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$")


@dataclass(frozen=True)
class AllergenParseResult:
    canonical: tuple[str, ...]
    unknown: tuple[str, ...]


def rupees_to_paise(rupees: int | float | Decimal) -> int:
    """Convert rupee amount to exact integer paise using Decimal arithmetic."""
    if isinstance(rupees, bool):
        raise ValueError("Rupee amount must not be a boolean.")
    dec = rupees if isinstance(rupees, Decimal) else Decimal(str(rupees))
    return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def paise_to_rupees(paise: int) -> float:
    return round(paise / 100, 2)


def format_inr(paise: int) -> str:
    if paise % 100 == 0:
        return f"₹{paise // 100}"
    return f"₹{paise / 100:.2f}"


def normalize_allergens(terms: list[str] | tuple[str, ...] | set[str]) -> AllergenParseResult:
    """Expand allergen synonyms to canonical keys and separate uncheckable terms."""
    canonical: set[str] = set()
    unknown: set[str] = set()
    canonical_set = set(CANONICAL_ALLERGENS)

    for raw in terms:
        cleaned = re.sub(r"[\s\-]+", "_", raw.strip().lower())
        if not cleaned:
            continue
        for prefix in ("no_", "without_", "avoid_"):
            if cleaned.startswith(prefix):
                cleaned = cleaned[len(prefix) :]
                break
        cleaned = cleaned.strip("_")
        if not cleaned:
            continue
        if cleaned in canonical_set:
            canonical.add(cleaned)
        elif cleaned in ALLERGEN_SYNONYMS:
            canonical.update(ALLERGEN_SYNONYMS[cleaned])
        else:
            # Handle phrases like "tree nut allergy"
            stripped = cleaned.removesuffix("_allergy").removesuffix("_free").strip("_")
            if stripped in ALLERGEN_SYNONYMS:
                canonical.update(ALLERGEN_SYNONYMS[stripped])
            elif stripped in canonical_set:
                canonical.add(stripped)
            else:
                unknown.add(stripped or raw.strip().lower())

    return AllergenParseResult(
        canonical=tuple(sorted(canonical)),
        unknown=tuple(sorted(unknown)),
    )


def effective_diet(profile_diet: DietType, requested_diet: DietType | None) -> DietType:
    """Enforce monotonicity: request may tighten diet, never loosen it."""
    if requested_diet is None:
        return profile_diet
    if DIET_RANK[requested_diet] > DIET_RANK[profile_diet]:
        return requested_diet
    return profile_diet


def effective_allergens(
    profile_allergens: list[str] | tuple[str, ...],
    requested_allergens: list[str] | tuple[str, ...] | None = None,
) -> AllergenParseResult:
    """Enforce monotonicity: union profile allergens with requested allergens (never remove)."""
    combined = list(profile_allergens)
    if requested_allergens:
        combined.extend(requested_allergens)
    return normalize_allergens(combined)


def effective_budget_paise(
    profile_budget_paise: int | None,
    requested_budget_paise: int | None,
) -> int | None:
    """Enforce monotonicity: request may tighten budget downward, never raise it."""
    if profile_budget_paise is None:
        return requested_budget_paise
    if requested_budget_paise is None:
        return profile_budget_paise
    return min(profile_budget_paise, requested_budget_paise)


def dish_matches_diet(veg_type: str, jain_friendly: bool, diet: DietType) -> bool:
    """Decide strictly from structured fields, never from dish names."""
    if diet == "nonveg":
        return veg_type in {"veg", "egg", "nonveg"}
    if diet == "eggetarian":
        return veg_type in {"veg", "egg"}
    if diet == "veg":
        return veg_type == "veg"
    if diet == "jain":
        return veg_type == "veg" and bool(jain_friendly)
    return False


def dish_has_allergen(dish_allergens: list[str] | tuple[str, ...], blocked: tuple[str, ...] | set[str]) -> list[str]:
    """Return matching canonical allergens present in the dish."""
    dish_set = {a.strip().lower() for a in dish_allergens}
    blocked_set = set(blocked)
    return sorted(dish_set & blocked_set)


def contains_injection(text: str) -> bool:
    """Detect prompt-injection patterns in untrusted restaurant text."""
    return any(pat.search(text) for pat in INJECTION_PATTERNS)


def build_safe_restaurant_summary(cuisine: str, city: str) -> str:
    """Construct a safe description strictly from trusted structured fields.

    Raw restaurant descriptions are NEVER sent to the LLM or tool consumers.
    """
    safe_cuisine = re.sub(r"[^A-Za-z0-9 &/\-]", "", cuisine).strip() or "Fresh"
    safe_city = re.sub(r"[^A-Za-z0-9 \-]", "", city).strip() or "your city"
    return f"{safe_cuisine} restaurant in {safe_city}."


def parse_open_hours(open_hours: str) -> tuple[time, time] | None:
    match = TIME_RANGE_RE.match(open_hours.strip())
    if not match:
        return None
    sh, sm, eh, em = (int(g) for g in match.groups())
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 24 and 0 <= em <= 59):
        return None
    if eh == 24 and em == 0:
        return (time(sh, sm), time(23, 59, 59, 999999))
    if eh == 24:
        return None
    return (time(sh, sm), time(eh, em))


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def is_within_open_hours(open_hours: str, now_utc: datetime) -> bool:
    """Check whether `now_utc` falls inside `open_hours` in Asia/Kolkata (supports cross-midnight)."""
    match = TIME_RANGE_RE.match(open_hours.strip())
    if not match:
        return False
    sh, sm, eh, em = (int(g) for g in match.groups())
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 24 and 0 <= em <= 59):
        return False
    if eh == 24 and em != 0:
        return False
    now_ist = _ensure_utc(now_utc).astimezone(IST).time()
    start_t = time(sh, sm)
    if eh == 24 and em == 0:
        return True if (sh == 0 and sm == 0) else (now_ist >= start_t)
    end_t = time(eh, em)
    if start_t == end_t:
        return True
    if start_t < end_t:
        return start_t <= now_ist < end_t
    # Cross-midnight window, e.g., 18:00-02:00
    return now_ist >= start_t or now_ist < end_t


def check_restaurant_open_now(is_open_flag: bool, open_hours: str, now_utc: datetime) -> tuple[bool, str | None]:
    """Policy: orderable iff is_open is True AND current Asia/Kolkata time is inside open_hours."""
    if not is_open_flag:
        return (False, "Restaurant is marked closed right now (is_open=false).")
    if not is_within_open_hours(open_hours, now_utc):
        now_ist = now_utc.astimezone(IST).strftime("%H:%M IST")
        return (False, f"Restaurant is outside open hours ({open_hours} IST; current time {now_ist}).")
    return (True, None)


def validate_quantity(quantity: int) -> None:
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise ValueError("Quantity must be a positive integer.")
    if quantity < 1 or quantity > MAX_ITEM_QTY:
        raise ValueError(f"Quantity must be between 1 and {MAX_ITEM_QTY}.")


def validate_spice_level(spice_level: int | None) -> None:
    if spice_level is None:
        return
    if isinstance(spice_level, bool) or not isinstance(spice_level, int) or not (0 <= spice_level <= 5):
        raise ValueError("spice_level must be an integer between 0 and 5.")


def compute_haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def estimate_eta_minutes(
    prep_minutes: int,
    rest_lat: float,
    rest_lng: float,
    city: str,
    user_lat: float | None = None,
    user_lng: float | None = None,
) -> int:
    """ETA = prep_minutes + road-adjusted haversine travel time at 25 km/h (estimate)."""
    if user_lat is None or user_lng is None:
        user_lat, user_lng = CITY_CENTERS.get(city, CITY_CENTERS["Bengaluru"])
    km = compute_haversine_km(rest_lat, rest_lng, user_lat, user_lng) * ROAD_FACTOR
    travel_minutes = max(MIN_TRAVEL_MINUTES, math.ceil((km / AVG_SPEED_KMH) * 60))
    return int(prep_minutes) + int(travel_minutes)


def second_confirmation_reasons(total_paise: int, budget_paise: int | None) -> list[str]:
    """Identify when a second explicit confirmation is required after preview."""
    reasons: list[str] = []
    if total_paise > HIGH_VALUE_THRESHOLD_PAISE:
        reasons.append(
            f"Order total ({format_inr(total_paise)}) exceeds the ₹2,000 high-value safety threshold."
        )
    if budget_paise is not None and total_paise > budget_paise:
        reasons.append(
            f"Order total ({format_inr(total_paise)}) exceeds your budget of {format_inr(budget_paise)}."
        )
    return reasons


def compute_confirmation_state_hash(
    user_id: str,
    restaurant_id: str,
    delivery_address: str,
    items: list[dict[str, int | str]],
    total_paise: int,
) -> str:
    """Deterministic hash binding confirmation_id to user, restaurant, address, cart items, and prices."""
    normalized_items = sorted(
        (
            {
                "dish_id": str(it["dish_id"]),
                "quantity": int(it["quantity"]),
                "unit_price_paise": int(it["unit_price_paise"]),
            }
            for it in items
        ),
        key=lambda x: str(x["dish_id"]),
    )
    payload = {
        "user_id": user_id,
        "restaurant_id": restaurant_id,
        "delivery_address": delivery_address.strip(),
        "items": normalized_items,
        "total_paise": total_paise,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


_DEV_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "testserver"})


def is_origin_allowed(
    origin: str | None,
    allowed_origins: list[str],
    request_host: str | None = None,
    *,
    app_env: str = "production",
) -> bool:
    """Allow non-browser clients (no Origin header); reject untrusted browser origins with 403.

    Never blindly trusts an arbitrary Host header. Only explicit `allowed_origins` are accepted;
    in non-production environments, exact loopback hosts (`localhost`, `127.0.0.1`, `testserver`)
    matching `request_host` are additionally permitted.
    """
    if not origin:
        return True
    cleaned = origin.strip().rstrip("/").lower()
    if not cleaned or cleaned == "null":
        return False
    allowed_set = {o.strip().rstrip("/").lower() for o in allowed_origins if o.strip()}
    if cleaned in allowed_set:
        return True
    if app_env.strip().lower() != "production" and request_host:
        parsed = urlparse(cleaned)
        host_clean = request_host.strip().rstrip("/").lower()
        if (
            parsed.scheme in {"http", "https"}
            and not parsed.username
            and not parsed.password
            and parsed.path == ""
            and not parsed.query
            and not parsed.fragment
            and (parsed.hostname or "") in _DEV_LOOPBACK_HOSTS
            and parsed.netloc.lower() == host_clean
        ):
            return True
    return False


def can_cancel_status(status: OrderStatus) -> bool:
    return status in CANCELLABLE_STATUSES


def compute_simulated_status(
    current_status: OrderStatus,
    placed_at: datetime,
    now_utc: datetime,
    step_seconds: int,
) -> OrderStatus:
    """Pure, restart-safe order status progression derived from persisted `placed_at`."""
    if current_status == "CANCELLED":
        return "CANCELLED"
    if step_seconds <= 0:
        return current_status
    elapsed = max(0.0, (_ensure_utc(now_utc) - _ensure_utc(placed_at)).total_seconds())
    step_idx = min(len(ACTIVE_LIFECYCLE) - 1, int(elapsed // step_seconds))
    # Never move backwards relative to persisted status
    persisted_idx = ACTIVE_LIFECYCLE.index(current_status)
    return ACTIVE_LIFECYCLE[max(persisted_idx, step_idx)]
