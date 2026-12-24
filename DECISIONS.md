# Decisions Log (`DECISIONS.md`)

1. **`is_open` + `open_hours` (Asia/Kolkata):** Orderable iff `is_open == true` AND current IST time falls inside `open_hours` (handling `18:00-02:00` across midnight), with injectable clock and optional `CLOCK_OVERRIDE_ISO` strictly for CI/smoke tests. Confirmed by user policy #7.
2. **Budget & ₹2,000 threshold:** Orders strictly `> ₹2,000` (`200_000` paise) **or** exceeding the user's profile `budget_paise` require `second_confirmation=True` after preview. Confirmed by user policy #7.
3. **Single restaurant per cart:** Enforced with `409 CART_RESTAURANT_CONFLICT` unless `replace_cart=True`. Confirmed by user policy #7.
4. **ETA estimate:** `prep_minutes + max(5, ceil((haversine_km * 1.3 / 25.0) * 60))` using documented city-center fallback coordinates when user lat/lng are unset, always marked `eta_is_estimate=True`. Confirmed by user policy #7.
5. **Phase 3 synthetic tax/fee rule (deferred until Phase 3):** 5% GST + ₹30 flat delivery fee, clearly labeled synthetic. Confirmed by user policy #7.
6. **Dataset distribution:** Official zip (`1797832421911-twiggy_genie_v1.zip`) is fetched from CloudFront with pinned SHA-256 (`c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f`) and excluded from git via `.gitignore`.
7. **`mcp 2.4.1` v2 SDK API:** Used `from mcp.server.mcpserver import MCPServer` (renamed from `FastMCP` in `mcp` 2.x) with `stateless_http=True`, `json_response=True`, and custom ASGI `MCPAuthAndOriginMiddleware` (disabling built-in localhost-only DNS rebinding host filter so Render/Railway hosts and `TestClient` work while keeping strict `Origin` `403` validation).
8. **Token storage:** Opaque `twg_...` tokens stored as SHA-256 hashes in SQLite `auth_tokens` (no plaintext tokens in DB, instant revocation, zero JWT signing-secret leak risk).
9. **Password hashing:** Stdlib `hashlib.scrypt` with random 16-byte salt and `hmac.compare_digest` (zero external C-extension dependency issues on Python 3.12/3.14).
10. **OpenRouter defaults:** `openrouter/free` with fallback `google/gemma-3-27b-it:free`, hard spend cap `OPENROUTER_MAX_COST_USD=0.0`, manual `workflow_dispatch` only for real-model evals to preserve free-tier quota.
11. **Live uptime target:** Documented as **26 Jan 2027** across README, deployment configs, and docs.
