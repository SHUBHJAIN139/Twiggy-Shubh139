# Architecture — Twiggy Genie

## System Diagram

```mermaid
flowchart LR
    UI["Genie Web UI (HTML/CSS/JS)"] -- "SSE /api/chat/stream + REST" --> API["FastAPI App (app/main.py)"]
    MCPClient["External MCP Client (Claude / Cursor / Inspector)"] -- "Streamable HTTP /mcp + Bearer" --> MW["Origin (403) & Bearer Auth (401) Middleware"]
    MW --> MCP["MCPServer (app/mcp_server.py, 8 tools)"]
    API --> Agent["GenieAgent (app/agent.py)"]
    Agent --> LLM["LLM Adapter (OpenRouter / Fake)"]
    Agent --> Commerce["CommerceService (app/commerce.py)"]
    Agent --> Solver["SafeCartSolver (app/solver.py)"]
    API --> Commerce
    API --> Auth["AuthService (app/auth.py)"]
    MCP --> Commerce
    Commerce --> Guards["Shared Guardrails (app/guardrails.py)"]
    Solver --> Guards
    Commerce --> DB[("SQLite WAL (app/db.py)")]
    Auth --> DB
    Agent --> DB
```

## Core Design Principles

1. **Single source of truth for safety:** REST, `/mcp`, and Genie ALL call `CommerceService`, which delegates policy checks to `app/guardrails.py`. Nothing relies purely on prompt instructions.
2. **Integer paise money:** Dataset rupee prices are multiplied by 100 at seed time (`price_paise`) so totals, thresholds (`> 200_000` paise = ₹2,000), and future Split-Table shares never suffer float rounding errors.
3. **Stateless Streamable HTTP MCP:** `/mcp` runs `stateless_http=True` with `json_response=True`. Every request validates `Origin` (`403`), authenticates Bearer token (`401`), and sets a request-scoped `ContextVar[UserProfile]`. No tool accepts `user_id`.
4. **Prompt-injection isolation:** Raw restaurant descriptions are kept in `restaurants.raw_description` solely for audit/testing (`had_injection=1` flags all 8 known injected restaurants: `R007, R023, R041, R058, R077, R096, R111, R118`). API, MCP, and LLM receive only `safe_summary` constructed from trusted `{cuisine, city}`.
5. **Two-phase state-bound ordering:** `preview_order` snapshots items, prices, address, user, and computes a SHA-256 `state_hash` tied to a single-use expiring `confirmation_id`. `place_order` runs inside `BEGIN IMMEDIATE`, verifies ownership, expiry, second-confirmation flag (`> ₹2,000` or `> budget`), live open-hours, live safety, and live `state_hash`. Retries return the exact same order (`idempotent_replay=True`).
6. **Restart-safe order simulator:** Status (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`, or `CANCELLED`) is computed purely from persisted `placed_at` and `ORDER_STEP_SECONDS`, persisted on read/write, and never moves backwards.

## Data Model (SQLite WAL)

| Table | Purpose | Key Constraints |
| --- | --- | --- |
| `users` | Registered & eval users, diet/allergens/budget/address | `diet IN ('veg','jain','eggetarian','nonveg')` |
| `auth_tokens` | SHA-256-hashed opaque Bearer tokens | No raw tokens stored; expiry + revocation |
| `restaurants` | 120 restaurants (`R001`–`R120`) | `raw_description` isolated from API/MCP; `safe_summary`, `had_injection` |
| `dishes` | 3,000 dishes (`D0001`–`D3000`) | `spice_level BETWEEN 0 AND 5`, `price_paise >= 0`, `tags_json` |
| `carts` / `cart_items` | Per-user single-restaurant cart | `version` increments on every mutation; `quantity > 0` |
| `order_previews` | State-bound single-use confirmations | `state_hash`, `expires_at`, `used_at`, `order_id` |
| `orders` | Persistent orders & lifecycle | `UNIQUE(confirmation_id)` prevents duplicate orders |
| `chat_sessions` | Multi-turn Genie state per user/session | `pending_confirmation_id`, `last_restaurant_id`, `last_dish_id` |

## Key Trade-Offs

- **SQLite WAL vs Postgres:** Zero external DB dependency keeps the live demo free and simple through 26 Jan 2027, with `BEGIN IMMEDIATE` preventing double-spend races. Trade-off: ephemeral container disks reset orders on redeploy unless a persistent volume is attached (catalog auto-seeds on startup).
- **Strict `is_open AND open_hours` vs `is_open` only:** Enforcing both matches real-world ordering safety (including `18:00-02:00` cross-midnight IST). Trade-off: late-night automated tests on `10:00-23:00` restaurants (like `R001`) hit `RESTAURANT_CLOSED` unless run with `CLOCK_OVERRIDE_ISO`.
- **Opaque hashed tokens vs JWT:** Slightly extra SQLite lookup per request, but enables instant revocation, zero signing-secret management, and zero risk of token payload tampering.
- **Deterministic solver + LLM:** Fast, zero-violation candidate discovery and exact blocking-constraint explanations without wasting free-tier LLM retries.
- **Free-tier OpenRouter default:** `$0` spend cap avoids unexpected bills; trade-off is potential rate limits or weaker tool-calling reliability compared to paid frontier models, handled cleanly with timeout/429 error messages and zero half-placed orders.
