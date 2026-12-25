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
    mcp_url_slash = f"{base}/mcp/"
    mcp_url_exact = f"{base}/mcp"

    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as http:
        # 1a. Missing token -> 401 on BOTH /mcp and /mcp/ (NO 307 redirect!)
        for target in (mcp_url_exact, mcp_url_slash):
            r_unauth = await http.post(target, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            assert r_unauth.status_code == 401, f"Expected 401 without token at {target}, got {r_unauth.status_code}"

        # 1b. Bad Origin -> 403 on BOTH /mcp and /mcp/ (NO 307 redirect!)
        for target in (mcp_url_exact, mcp_url_slash):
            r_origin = await http.post(
                target,
                headers={"Origin": "https://evil.example"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert r_origin.status_code == 403, f"Expected 403 for bad Origin at {target}, got {r_origin.status_code}"

        # 1c. OPTIONS CORS preflight: 403 on evil Origin, 204/200 on allowed Origin
        r_opt_bad = await http.options(
            mcp_url_slash,
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert r_opt_bad.status_code == 403, f"Expected 403 on evil OPTIONS preflight, got {r_opt_bad.status_code}"

        r_opt_ok = await http.options(
            mcp_url_slash,
            headers={
                "Origin": base,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization, Content-Type, Mcp-Session-Id",
            },
        )
        assert r_opt_ok.status_code in (200, 204), f"Expected 200/204 on allowed OPTIONS preflight, got {r_opt_ok.status_code}"
        allow_hdrs = r_opt_ok.headers.get("access-control-allow-headers", "").lower()
        assert "mcp-session-id" in allow_hdrs, f"Missing Mcp-Session-Id in CORS allow-headers: {allow_hdrs}"

        # 3. Issue official eval token
        r_tok = await http.post(
            f"{base}/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        )
        assert r_tok.status_code == 200, f"eval token failed: {r_tok.status_code} {r_tok.text}"
        token = r_tok.json()["token"]

        # 3b. Verify POST /mcp (exact path, no trailing slash) initializes cleanly without 307
        r_exact_init = await http.post(
            mcp_url_exact,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "smoke-exact", "version": "1.0"},
                },
            },
        )
        assert r_exact_init.status_code == 200, f"Expected 200 on exact /mcp, got {r_exact_init.status_code} {r_exact_init.text}"

    # 4 & 5. Real MCP client over Streamable HTTP
    async with (
        create_mcp_http_client(
            headers={"Authorization": f"Bearer {token}"},
        ) as mcp_http,
        streamable_http_client(mcp_url_slash, http_client=mcp_http) as (read, write),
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
