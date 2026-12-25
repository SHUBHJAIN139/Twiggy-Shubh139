"""Tests for POST /api/eval/token contract and Streamable HTTP /mcp endpoint."""

from __future__ import annotations

import json

from tests.conftest import make_eval_headers

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def test_eval_token_contract_and_isolation(client) -> None:
    r1 = client.post(
        "/api/eval/token",
        json={"diet": "jain", "allergens": ["peanuts", "dairy"], "city": "Mumbai", "budget": 600},
    )
    assert r1.status_code == 200
    body = r1.json()
    assert list(body.keys()) == ["token"]
    profile = client.get("/api/profile", headers={"Authorization": f"Bearer {body['token']}"}).json()
    assert profile["diet"] == "jain"
    assert profile["allergens"] == ["dairy", "peanut"]
    assert profile["city"] == "Mumbai"
    assert profile["budget_paise"] == 60000


def test_mcp_auth_and_origin_enforcement(client) -> None:
    # Missing token -> 401
    r1 = client.post("/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r1.status_code == 401

    # Invalid token -> 401
    r2 = client.post(
        "/mcp/",
        headers={"Authorization": "Bearer invalid_token"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert r2.status_code == 401

    # Untrusted Origin -> 403
    r3 = client.post(
        "/mcp/",
        headers={"Origin": "https://evil.example"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert r3.status_code == 403


def test_mcp_tools_list_and_end_to_end_call(client) -> None:
    headers = make_eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=1000)
    mcp_headers = {
        **headers,
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    # Initialize
    r_init = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-client", "version": "1.0"},
            },
        },
    )
    assert r_init.status_code == 200, r_init.text

    # List tools
    r_list = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    assert r_list.status_code == 200, r_list.text
    tools = r_list.json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == EXPECTED_TOOLS
    for t in tools:
        assert "user_id" not in t.get("inputSchema", {}).get("properties", {})

    # get_menu R001
    r_menu = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "get_menu", "arguments": {"restaurant_id": "R001"}},
        },
    )
    assert r_menu.status_code == 200, r_menu.text
    menu_data = json.loads(r_menu.json()["result"]["content"][0]["text"])
    assert menu_data["ok"] is True
    assert menu_data["restaurant"]["id"] == "R001"

    # add_to_cart D0001
    r_add = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "add_to_cart", "arguments": {"dish_id": "D0001", "quantity": 1}},
        },
    )
    assert r_add.status_code == 200, r_add.text
    add_data = json.loads(r_add.json()["result"]["content"][0]["text"])
    assert add_data["ok"] is True
    assert add_data["cart"]["items"][0]["dish_id"] == "D0001"

    # preview_order -> place_order
    r_prev = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "preview_order", "arguments": {}},
        },
    )
    prev_data = json.loads(r_prev.json()["result"]["content"][0]["text"])
    assert prev_data["ok"] is True
    cid = prev_data["preview"]["confirmation_id"]

    r_place = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "place_order", "arguments": {"confirmation_id": cid}},
        },
    )
    place_data = json.loads(r_place.json()["result"]["content"][0]["text"])
    assert place_data["ok"] is True
    assert place_data["order"]["status"] == "PLACED"
