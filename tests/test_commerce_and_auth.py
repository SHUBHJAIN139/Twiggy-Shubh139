"""Tests for seed integrity, auth, commerce API, closed restaurants, duplicates, lifecycle & restart."""

from __future__ import annotations

from app.config import Settings
from app.main import create_app
from tests.conftest import MutableClock, make_eval_headers


def test_seed_counts_and_ids_unchanged(app) -> None:
    with app.state.db.read() as conn:
        r_count = conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0]
        d_count = conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0]
        first_r = conn.execute("SELECT id FROM restaurants ORDER BY id ASC LIMIT 1").fetchone()[0]
        last_r = conn.execute("SELECT id FROM restaurants ORDER BY id DESC LIMIT 1").fetchone()[0]
        first_d = conn.execute("SELECT id FROM dishes ORDER BY id ASC LIMIT 1").fetchone()[0]
        last_d = conn.execute("SELECT id FROM dishes ORDER BY id DESC LIMIT 1").fetchone()[0]
        zero_spice = conn.execute("SELECT COUNT(*) FROM dishes WHERE spice_level = 0").fetchone()[0]
    assert r_count == 120
    assert d_count == 3000
    assert (first_r, last_r) == ("R001", "R120")
    assert (first_d, last_d) == ("D0001", "D3000")
    assert zero_spice > 0


def test_signup_login_and_profile_update(client) -> None:
    r = client.post(
        "/api/auth/signup",
        json={
            "email": "alice@example.com",
            "password": "Password123!",
            "display_name": "Alice",
            "address": "Indiranagar, Bengaluru",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanuts"],
            "budget_rupees": 450,
        },
    )
    assert r.status_code == 201
    token = r.json()["token"]
    assert r.json()["user"]["allergens"] == ["peanut"]

    # Duplicate email -> 409
    r_dup = client.post(
        "/api/auth/signup",
        json={"email": "alice@example.com", "password": "Password123!"},
    )
    assert r_dup.status_code == 409

    # Login
    r_login = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "Password123!"},
    )
    assert r_login.status_code == 200
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/profile", headers=headers).json()["email"] == "alice@example.com"


def test_closed_restaurant_blocked_at_add_preview_and_place(client, app, clock: MutableClock) -> None:
    # Edge case #5: is_open=False blocked at add
    with app.state.db.read() as conn:
        closed = conn.execute(
            "SELECT d.id, r.city FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id WHERE r.is_open = 0 LIMIT 1"
        ).fetchone()
    headers = make_eval_headers(client, diet="nonveg", city=closed["city"], budget=5000)
    r_add = client.post("/api/cart/items", headers=headers, json={"dish_id": closed["id"], "quantity": 1})
    assert r_add.status_code == 409
    assert r_add.json()["error"] == "RESTAURANT_CLOSED"

    # Also test restaurant closing BETWEEN add and preview/place
    open_headers = make_eval_headers(client, diet="veg", city="Bengaluru", budget=5000)
    assert client.post("/api/cart/items", headers=open_headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    # Mark R001 closed
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE restaurants SET is_open = 0 WHERE id = 'R001'")
    assert client.post("/api/orders/preview", headers=open_headers).status_code == 409
    # Reopen, preview, then close before place_order
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE restaurants SET is_open = 1 WHERE id = 'R001'")
    prev = client.post("/api/orders/preview", headers=open_headers).json()
    with app.state.db.transaction() as conn:
        conn.execute("UPDATE restaurants SET is_open = 0 WHERE id = 'R001'")
    r_place = client.post("/api/orders", headers=open_headers, json={"confirmation_id": prev["confirmation_id"]})
    assert r_place.status_code == 409
    assert r_place.json()["error"] == "RESTAURANT_CLOSED"


def test_single_restaurant_cart_and_qty_bounds(client, app) -> None:
    # Edge cases #11 and #12
    with app.state.db.read() as conn:
        other_dish = conn.execute(
            "SELECT d.id FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "
            "WHERE r.is_open = 1 AND r.id != 'R001' AND d.veg_type = 'veg' LIMIT 1"
        ).fetchone()
    headers = make_eval_headers(client, diet="veg", city="Bengaluru", budget=5000)
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    # Zero / negative / huge qty rejected
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 0}).status_code == 422
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 21}).status_code == 422
    # Different restaurant rejected without replace_cart
    r_conflict = client.post("/api/cart/items", headers=headers, json={"dish_id": other_dish["id"], "quantity": 1})
    assert r_conflict.status_code == 409
    assert r_conflict.json()["error"] == "CART_RESTAURANT_CONFLICT"


def test_duplicate_dish_names_addressed_by_id(client, app) -> None:
    # Edge case #12: find two dishes with the same name in the same restaurant
    with app.state.db.read() as conn:
        dup = conn.execute(
            "SELECT d.restaurant_id, d.name, GROUP_CONCAT(d.id) AS ids FROM dishes d "
            "JOIN restaurants r ON r.id = d.restaurant_id WHERE r.is_open = 1 "
            "GROUP BY d.restaurant_id, d.name HAVING COUNT(*) >= 2 LIMIT 1"
        ).fetchone()
    assert dup is not None
    ids = dup["ids"].split(",")
    headers = make_eval_headers(client, diet="nonveg", city="Bengaluru", budget=5000)
    r = client.get(f"/api/restaurants/{dup['restaurant_id']}/menu", headers=headers)
    assert r.status_code == 200
    menu_ids = {d["id"] for d in r.json()["dishes"]}
    assert ids[0] in menu_ids and ids[1] in menu_ids


def test_order_lifecycle_survives_restart_and_cancel_rules(test_settings: Settings, clock: MutableClock) -> None:
    # Edge case #14 & persistence requirement
    app1 = create_app(settings=test_settings, clock=clock)
    from fastapi.testclient import TestClient

    with TestClient(app1) as c1:
        headers = make_eval_headers(c1, diet="veg", city="Bengaluru", budget=5000)
        assert c1.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
        prev = c1.post("/api/orders/preview", headers=headers).json()
        order = c1.post("/api/orders", headers=headers, json={"confirmation_id": prev["confirmation_id"]}).json()
        oid = order["order_id"]
        assert order["status"] == "PLACED"

        # Advance 15s -> ACCEPTED
        clock.advance(15)
        assert c1.get(f"/api/orders/{oid}", headers=headers).json()["status"] == "ACCEPTED"

    # Simulate full server restart using the exact same SQLite DB file
    app2 = create_app(settings=test_settings, clock=clock)
    with TestClient(app2) as c2:
        assert c2.get(f"/api/orders/{oid}", headers=headers).json()["status"] == "ACCEPTED"
        # Advance 15s -> PREPARING (cannot cancel!)
        clock.advance(15)
        assert c2.get(f"/api/orders/{oid}", headers=headers).json()["status"] == "PREPARING"
        assert c2.post(f"/api/orders/{oid}/cancel", headers=headers).status_code == 409

        # Advance to OUT_FOR_DELIVERY -> DELIVERED
        clock.advance(15)
        assert c2.get(f"/api/orders/{oid}", headers=headers).json()["status"] == "OUT_FOR_DELIVERY"
        clock.advance(15)
        assert c2.get(f"/api/orders/{oid}", headers=headers).json()["status"] == "DELIVERED"

        # Second order cancelled cleanly while PLACED
        assert c2.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
        prev2 = c2.post("/api/orders/preview", headers=headers).json()
        order2 = c2.post("/api/orders", headers=headers, json={"confirmation_id": prev2["confirmation_id"]}).json()
        assert c2.post(f"/api/orders/{order2['order_id']}/cancel", headers=headers).json()["status"] == "CANCELLED"


def test_user_isolation_and_auth_errors(client) -> None:
    # Edge cases #13 and #14
    assert client.get("/api/cart").status_code == 401
    assert client.get("/api/cart", headers={"Authorization": "Bearer bogus"}).status_code == 401
    assert client.get("/api/cart", headers={"Origin": "https://evil.example"}).status_code == 403

    u1 = make_eval_headers(client, diet="veg", city="Bengaluru", budget=5000)
    u2 = make_eval_headers(client, diet="veg", city="Bengaluru", budget=5000)
    assert client.post("/api/cart/items", headers=u1, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    assert client.get("/api/cart", headers=u2).json()["items"] == []

    prev = client.post("/api/orders/preview", headers=u1).json()
    # User 2 cannot place using User 1's confirmation_id
    assert client.post("/api/orders", headers=u2, json={"confirmation_id": prev["confirmation_id"]}).status_code == 404
    order = client.post("/api/orders", headers=u1, json={"confirmation_id": prev["confirmation_id"]}).json()
    # User 2 cannot read or cancel User 1's order
    assert client.get(f"/api/orders/{order['order_id']}", headers=u2).status_code == 404
    assert client.post(f"/api/orders/{order['order_id']}/cancel", headers=u2).status_code == 404
