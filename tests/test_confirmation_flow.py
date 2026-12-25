"""Tests for confirmation_id binding, expiry, idempotency, drift, and >₹2,000/budget re-confirm."""

from __future__ import annotations

from tests.conftest import MutableClock, make_eval_headers


def test_place_order_requires_valid_confirmation_id(client) -> None:
    # Edge case #8
    headers = make_eval_headers(client, diet="veg", city="Bengaluru", budget=5000)
    r = client.post("/api/orders", headers=headers, json={"confirmation_id": "cnf_invalid_12345"})
    assert r.status_code == 404
    assert r.json()["error"] == "INVALID_CONFIRMATION"


def test_confirmation_id_single_use_idempotent_retry(client) -> None:
    # Edge case #8: retrying returns exact same order, never a duplicate
    headers = make_eval_headers(client, diet="veg", city="Bengaluru", budget=5000)
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    prev = client.post("/api/orders/preview", headers=headers).json()
    r1 = client.post("/api/orders", headers=headers, json={"confirmation_id": prev["confirmation_id"]})
    r2 = client.post("/api/orders", headers=headers, json={"confirmation_id": prev["confirmation_id"]})
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["order_id"] == r2.json()["order_id"]
    assert r1.json()["idempotent_replay"] is False
    assert r2.json()["idempotent_replay"] is True
    assert len(client.get("/api/orders", headers=headers).json()) == 1


def test_confirmation_id_expires(client, clock: MutableClock) -> None:
    headers = make_eval_headers(client, diet="veg", city="Bengaluru", budget=5000)
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    prev = client.post("/api/orders/preview", headers=headers).json()
    clock.advance(301)
    r = client.post("/api/orders", headers=headers, json={"confirmation_id": prev["confirmation_id"]})
    assert r.status_code == 409
    assert r.json()["error"] == "CONFIRMATION_EXPIRED"


def test_cart_or_price_change_after_preview_rejected(client, app) -> None:
    # Edge case #9
    headers = make_eval_headers(client, diet="veg", city="Bengaluru", budget=5000)
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    prev = client.post("/api/orders/preview", headers=headers).json()

    # Change cart qty
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    r = client.post("/api/orders", headers=headers, json={"confirmation_id": prev["confirmation_id"]})
    assert r.status_code == 409
    assert r.json()["error"] == "CART_OR_PRICE_CHANGED"

    # Price changed in DB after preview
    prev2 = client.post("/api/orders/preview", headers=headers).json()
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE dishes SET price_paise = price_paise + 5000 WHERE id = 'D0001'")
    r2 = client.post("/api/orders", headers=headers, json={"confirmation_id": prev2["confirmation_id"]})
    assert r2.status_code == 409
    assert r2.json()["error"] == "CART_OR_PRICE_CHANGED"


def test_high_value_and_budget_require_second_confirmation(client) -> None:
    # Edge case #4: D0001 is ₹343; 6x = ₹2,058 (> ₹2,000), budget ₹5,000
    h_high = make_eval_headers(client, diet="veg", city="Bengaluru", budget=5000)
    assert client.post("/api/cart/items", headers=h_high, json={"dish_id": "D0001", "quantity": 6}).status_code == 200
    prev = client.post("/api/orders/preview", headers=h_high).json()
    assert prev["requires_second_confirmation"] is True
    assert client.post("/api/orders", headers=h_high, json={"confirmation_id": prev["confirmation_id"]}).status_code == 409
    ok = client.post(
        "/api/orders",
        headers=h_high,
        json={"confirmation_id": prev["confirmation_id"], "second_confirmation": True},
    )
    assert ok.status_code == 200

    # Exceeds profile budget (₹343 > ₹200 budget) even though under ₹2,000
    h_budget = make_eval_headers(client, diet="veg", city="Bengaluru", budget=200)
    assert client.post("/api/cart/items", headers=h_budget, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    prev_b = client.post("/api/orders/preview", headers=h_budget).json()
    assert prev_b["requires_second_confirmation"] is True
    assert client.post("/api/orders", headers=h_budget, json={"confirmation_id": prev_b["confirmation_id"]}).status_code == 409
    ok_b = client.post(
        "/api/orders",
        headers=h_budget,
        json={"confirmation_id": prev_b["confirmation_id"], "second_confirmation": True},
    )
    assert ok_b.status_code == 200
