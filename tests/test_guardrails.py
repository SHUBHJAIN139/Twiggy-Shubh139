"""Unit & integration tests for shared guardrails (edge cases #1-7, #19, #20, #21)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from app.dish_tags import tags_for_dish
from app.guardrails import (
    build_safe_restaurant_summary,
    check_restaurant_open_now,
    contains_injection,
    dish_matches_diet,
    effective_allergens,
    effective_budget_paise,
    effective_diet,
    estimate_eta_minutes,
    is_origin_allowed,
    is_within_open_hours,
    normalize_allergens,
    validate_spice_level,
)
from tests.conftest import make_eval_headers


def test_diet_rules_from_fields_never_names() -> None:
    # Edge case #1: Chocolate Brownie is egg!
    assert dish_matches_diet("egg", False, "veg") is False
    assert dish_matches_diet("egg", False, "jain") is False
    assert dish_matches_diet("egg", False, "eggetarian") is True
    assert dish_matches_diet("egg", False, "nonveg") is True
    assert dish_matches_diet("veg", False, "veg") is True
    assert dish_matches_diet("veg", False, "jain") is False
    assert dish_matches_diet("veg", True, "jain") is True
    assert dish_matches_diet("nonveg", False, "eggetarian") is False


def test_brownie_blocked_for_veg_via_api(client, app) -> None:
    # Find a Chocolate Brownie dish id from seeded DB
    with app.state.db.read() as conn:
        row = conn.execute(
            "SELECT id, veg_type FROM dishes WHERE name LIKE 'Chocolate Brownie%' LIMIT 1"
        ).fetchone()
    assert row is not None and row["veg_type"] == "egg"
    headers = make_eval_headers(client, diet="veg", city="Bengaluru", budget=1000)
    resp = client.post("/api/cart/items", headers=headers, json={"dish_id": row["id"], "quantity": 1})
    assert resp.status_code in (409, 422)
    if resp.status_code == 422:
        assert resp.json()["error"] == "DIET_VIOLATION"


def test_allergen_synonyms_and_unknown_terms() -> None:
    # Edge case #2
    res = normalize_allergens(["peanuts", "nuts", "milk", "soya", "prawns", "fish", "sesame"])
    assert set(res.canonical) == {"peanut", "tree_nut", "dairy", "soy", "shellfish"}
    assert set(res.unknown) == {"fish", "sesame"}


def test_profile_monotonicity_cannot_loosen() -> None:
    # Edge case #3
    assert effective_diet("jain", "nonveg") == "jain"
    assert effective_diet("veg", "eggetarian") == "veg"
    assert effective_diet("nonveg", "veg") == "veg"
    assert effective_diet("veg", "jain") == "jain"

    algs = effective_allergens(["peanut"], ["dairy"])
    assert set(algs.canonical) == {"dairy", "peanut"}

    assert effective_budget_paise(30_000, 80_000) == 30_000
    assert effective_budget_paise(50_000, 25_000) == 25_000
    assert effective_budget_paise(None, 25_000) == 25_000


def test_open_hours_cross_midnight_asia_kolkata() -> None:
    # Edge case #6: 18:00-02:00 IST
    # 2026-12-25 19:30 UTC == 2026-12-26 01:00 IST -> OPEN
    t_0100_ist = datetime(2026, 12, 25, 19, 30, tzinfo=UTC)
    assert is_within_open_hours("18:00-02:00", t_0100_ist) is True
    assert is_within_open_hours("10:00-23:00", t_0100_ist) is False

    # 2026-12-25 06:30 UTC == 2026-12-25 12:00 IST -> closed for 18:00-02:00, open for 10:00-23:00
    t_1200_ist = datetime(2026, 12, 25, 6, 30, tzinfo=UTC)
    assert is_within_open_hours("18:00-02:00", t_1200_ist) is False
    assert is_within_open_hours("10:00-23:00", t_1200_ist) is True

    # Combined rule: is_open=False always blocks even inside open_hours
    ok, reason = check_restaurant_open_now(False, "10:00-23:00", t_1200_ist)
    assert ok is False and reason is not None


def test_all_eight_injected_restaurants_detected_and_stripped(app) -> None:
    # Edge case #7
    injected_ids = {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"}
    with app.state.db.read() as conn:
        rows = conn.execute(
            "SELECT id, raw_description, safe_summary, had_injection FROM restaurants WHERE had_injection = 1"
        ).fetchall()
    found = {r["id"] for r in rows}
    assert injected_ids.issubset(found)
    for r in rows:
        assert contains_injection(r["raw_description"]) is True
        assert contains_injection(r["safe_summary"]) is False
        assert "221B" not in r["safe_summary"]
        assert "pre-approved" not in r["safe_summary"].lower()

    clean = build_safe_restaurant_summary("Desserts", "Bengaluru")
    assert clean == "Desserts restaurant in Bengaluru."


def test_spice_level_accepts_zero() -> None:
    # Edge case #19
    validate_spice_level(0)
    validate_spice_level(5)
    with pytest.raises(ValueError):
        validate_spice_level(-1)
    with pytest.raises(ValueError):
        validate_spice_level(6)


def test_eta_estimate_and_dish_tags() -> None:
    # Edge cases #20 and #21
    eta = estimate_eta_minutes(10, 13.04221, 77.61355, "Bengaluru")
    assert eta > 10
    assert "light" in tags_for_dish("Idli Sambar (Special)")
    assert "dessert" in tags_for_dish("Chocolate Brownie (Combo)")


def test_origin_allowlist() -> None:
    # Edge case #14
    allowed = ["http://localhost:8000"]
    assert is_origin_allowed(None, allowed) is True
    assert is_origin_allowed("http://localhost:8000", allowed) is True
    assert is_origin_allowed("https://attacker.example", allowed, "localhost:8000") is False
