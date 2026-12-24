"""Central runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
REPO_ROOT = Path(__file__).resolve().parent.parent

# Platform constants
HIGH_VALUE_THRESHOLD_PAISE = 200_000  # ₹2,000.00
MAX_ITEM_QTY = 20
ROAD_FACTOR = 1.3
AVG_SPEED_KMH = 25.0
MIN_TRAVEL_MINUTES = 5

# City-center fallback coordinates when a user profile has no lat/lng
CITY_CENTERS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

ClockFn = Callable[[], datetime]


def utc_now() -> datetime:
    """Default production clock returning timezone-aware UTC datetime.

    Supports optional CLOCK_OVERRIDE_ISO for deterministic CI/smoke tests only.
    """
    override = os.getenv("CLOCK_OVERRIDE_ISO", "").strip()
    if override:
        parsed = datetime.fromisoformat(override.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return datetime.now(UTC)


def _env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str, default: list[str]) -> list[str]:
    val = os.getenv(name)
    if val is None:
        return list(default)
    return [item.strip().rstrip("/") for item in val.split(",") if item.strip()]


@dataclass
class Settings:
    app_env: str = field(default_factory=lambda: os.getenv("APP_ENV", "development"))
    database_path: Path = field(
        default_factory=lambda: Path(os.getenv("DATABASE_PATH", str(REPO_ROOT / "data" / "twiggy.db")))
    )
    dataset_dir: Path = field(
        default_factory=lambda: Path(os.getenv("DATASET_DIR", str(REPO_ROOT / "data" / "extracted")))
    )
    auto_fetch_dataset: bool = field(default_factory=lambda: _env_bool("AUTO_FETCH_DATASET", True))
    auto_seed_on_startup: bool = field(
        default_factory=lambda: _env_bool("AUTO_SEED_ON_STARTUP", True)
    )
    allowed_origins: list[str] = field(
        default_factory=lambda: _env_list(
            "ALLOWED_ORIGINS",
            [
                "http://localhost:8000",
                "http://127.0.0.1:8000",
                "http://localhost:3000",
                "http://127.0.0.1:3000",
            ],
        )
    )
    token_ttl_seconds: int = field(
        default_factory=lambda: int(os.getenv("TOKEN_TTL_SECONDS", "604800"))
    )
    confirmation_ttl_seconds: int = field(
        default_factory=lambda: int(os.getenv("CONFIRMATION_TTL_SECONDS", "300"))
    )
    order_step_seconds: int = field(
        default_factory=lambda: int(os.getenv("ORDER_STEP_SECONDS", "15"))
    )
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "fake").lower())
    openrouter_api_key: str = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", ""))
    openrouter_base_url: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
    )
    openrouter_model: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_MODEL", "openrouter/free")
    )
    openrouter_fallback_model: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_FALLBACK_MODEL", "google/gemma-3-27b-it:free")
    )
    openrouter_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("OPENROUTER_TIMEOUT_SECONDS", "30"))
    )
    openrouter_max_cost_usd: float = field(
        default_factory=lambda: float(os.getenv("OPENROUTER_MAX_COST_USD", "0.0"))
    )
    openrouter_http_referer: str = field(
        default_factory=lambda: os.getenv(
            "OPENROUTER_HTTP_REFERER", "https://github.com/SHUBHJAIN139/Twiggy-Shubh139"
        )
    )
    openrouter_app_title: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_APP_TITLE", "Twiggy Genie")
    )
    demo_user_password: str = field(
        default_factory=lambda: os.getenv("DEMO_USER_PASSWORD", "TwiggyDemo!2026")
    )
