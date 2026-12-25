"""Tests for the deterministic safe-cart solver and blocking-constraint reporting."""

from __future__ import annotations

from app.models import SolverRequest
from tests.conftest import make_eval_headers


def test_solver_finds_safe_spicy_veg_under_300_in_bengaluru(app, client) -> None:
    headers = make_eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    user = app.state.auth.authenticate_bearer(headers["Authorization"])
    res = app.state.solver.solve(
        user,
        SolverRequest(city="Bengaluru", max_total_rupees=300, max_eta_minutes=30, min_spice=3),
    )
    assert res["found"] is True
    top = res["candidates"][0]
    assert top["total_rupees"] <= 300
    assert top["eta_minutes"] <= 30
    assert top["spice_level"] >= 3


def test_solver_reports_blocking_constraint_for_missing_biryani(app, client) -> None:
    headers = make_eval_headers(client, diet="nonveg", city="Pune", budget=2000)
    user = app.state.auth.authenticate_bearer(headers["Authorization"])
    res = app.state.solver.solve(user, SolverRequest(city="Pune", dish_query="biryani"))
    assert res["found"] is False
    assert any("biryani" in b.lower() for b in res["blocking_constraints"])
    assert len(res["alternatives"]) > 0
