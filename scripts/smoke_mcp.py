"""Real Streamable HTTP MCP client smoke test against a running Twiggy Genie server.

Verifies:
1. Missing token -> 401
2. Untrusted Origin -> 403
3. POST /api/eval/token -> usable Bearer token
4. Official mcp ClientSession lists all 8 required tools (and no `user_id` parameter)
5. get_menu("R001") and add_to_cart("D0001") succeed over Streamable HTTP
"""

from __future__ import annotations

import asyncio
import json
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp.types import TextContent

REQUIRED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


async def run_smoke(base_url: str) -> None:
    base = base_url.rstrip("/")
    mcp_url = f"{base}/mcp/"

    async with httpx.AsyncClient(timeout=15) as http:
        # 1. Missing token -> 401
        r_unauth = await http.post(mcp_url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r_unauth.status_code == 401, f"Expected 401 without token, got {r_unauth.status_code}"

        # 2. Bad Origin -> 403
        r_origin = await http.post(
            mcp_url,
            headers={"Origin": "https://evil.example"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert r_origin.status_code == 403, f"Expected 403 for bad Origin, got {r_origin.status_code}"

        # 3. Issue official eval token
        r_tok = await http.post(
            f"{base}/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        )
        assert r_tok.status_code == 200, f"eval token failed: {r_tok.status_code} {r_tok.text}"
        token = r_tok.json()["token"]

    # 4 & 5. Real MCP client over Streamable HTTP
    async with (
        create_mcp_http_client(
            headers={"Authorization": f"Bearer {token}"},
        ) as mcp_http,
        streamable_http_client(mcp_url, http_client=mcp_http) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        tools_resp = await session.list_tools()
        names = {t.name for t in tools_resp.tools}
        missing = REQUIRED_TOOLS - names
        assert not missing, f"Missing required MCP tools: {missing}"

        for t in tools_resp.tools:
            props = (t.input_schema or {}).get("properties", {})
            assert "user_id" not in props, f"Tool {t.name} must NOT accept user_id"

        menu_res = await session.call_tool("get_menu", {"restaurant_id": "R001"})
        assert isinstance(menu_res.content[0], TextContent)
        menu_payload = json.loads(menu_res.content[0].text)
        assert menu_payload.get("ok") is True, f"get_menu R001 failed: {menu_payload}"
        assert menu_payload["restaurant"]["id"] == "R001"
        assert "raw_description" not in menu_payload["restaurant"]

        add_res = await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        assert isinstance(add_res.content[0], TextContent)
        add_payload = json.loads(add_res.content[0].text)
        assert add_payload.get("ok") is True, f"add_to_cart D0001 failed: {add_payload}"
        assert add_payload["cart"]["items"][0]["dish_id"] == "D0001"

        print("MCP smoke test PASSED:")
        print(f"  - 8/8 tools listed: {sorted(names)}")
        print(f"  - get_menu(R001): {len(menu_payload['dishes'])} safe dishes")
        print(f"  - add_to_cart(D0001): total ₹{add_payload['cart']['total_rupees']}")


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    asyncio.run(run_smoke(url))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
