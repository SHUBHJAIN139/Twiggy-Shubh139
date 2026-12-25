"""Shared pytest fixtures: isolated temp SQLite DB, injectable clock, official dataset seed."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient


class MutableClock:
    """Injectable UTC clock for deterministic open-hours, expiry, and order-status tests."""

    def __init__(self, initial: datetime) -> None:
        self.now = initial

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        from datetime import timedelta

        self.now = self.now + timedelta(seconds=seconds)


@pytest.fixture
def clock() -> MutableClock:
    # 2026-12-25 14:00 UTC == 19:30 IST (inside BOTH 10:00-23:00 and 18:00-02:00 windows!)
    return MutableClock(datetime(2026, 12, 25, 14, 0, tzinfo=UTC))


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    dataset_dir = Path(__file__).resolve().parent.parent / "data" / "extracted"
    return Settings(
        app_env="test",
        database_path=tmp_path / "test_twiggy.db",
        dataset_dir=dataset_dir,
        auto_fetch_dataset=True,
        auto_seed_on_startup=True,
        allowed_origins=["http://localhost:8000", "http://127.0.0.1:8000", "http://testserver"],
        confirmation_ttl_seconds=300,
        order_step_seconds=15,
        llm_provider="fake",
    )


@pytest.fixture
def app(test_settings: Settings, clock: MutableClock):
    return create_app(settings=test_settings, clock=clock)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def make_eval_headers(
    client: TestClient,
    *,
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int | None = 500,
) -> dict[str, str]:
    payload: dict[str, object] = {
        "diet": diet,
        "allergens": allergens or [],
        "city": city,
    }
    if budget is not None:
        payload["budget"] = budget
    resp = client.post("/api/eval/token", json=payload)
    assert resp.status_code == 200, resp.text
    token = resp.json()["token"]
    return {"Authorization": f"Bearer {token}"}
