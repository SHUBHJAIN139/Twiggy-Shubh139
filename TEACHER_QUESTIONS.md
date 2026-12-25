# Teacher Questions (1-Page Review Prep)

## Top 5 Architectural / AI-Engineering Decisions to Sanity-Check

1. **Two-phase `confirmation_id` state binding:** `preview_order` hashes `(user_id, restaurant_id, delivery_address, sorted items + unit_price_paise, total_paise)` into SHA-256 `state_hash` and `place_order` verifies it inside `BEGIN IMMEDIATE`, with `UNIQUE(confirmation_id)` for idempotent replay. *Question:* Should address changes via chat invalidate previews immediately, or is failing at `place_order` sufficient?
2. **Shared zero-LLM-retry guardrails:** REST, `/mcp`, and Genie all pass through `app/commerce.py` → `app/guardrails.py` (~10 ms/intent with zero extra LLM calls). *Question:* Is rejecting unsafe actions deterministically with structured `error_code` messages better for grading than letting an LLM silently retry?
3. **`is_open` AND `open_hours` (IST) vs `is_open` only:** Running the live MCP smoke test at **01:42 IST** correctly blocked `add_to_cart("D0001")` because `R001` is `10:00-23:00` IST! *Question:* If automated grading runs late at night IST, should we keep strict wall-clock `open_hours` enforcement or switch to `is_open` only (or clarify our policy)?
4. **Deterministic solver alongside LLM:** `app/solver.py` solves safe single-dish carts deterministically and explains exact blockers (e.g., 0 biryani dishes in Pune). *Question:* For Phase 3 / walkthrough, should the solver be exposed as an optional helper tool or kept internal to Genie?
5. **Keeping Phase 3 (Split-Table) fast on `/mcp`:** Plan is to isolate group carts in separate `split_tables` tables + endpoints so single-user `/mcp` tools stay stateless and fast. *Question:* Should Split-Table expose separate MCP tools or stay REST/Web-UI-only?

## Exact File Paths & Line Numbers

- **Prompt-injection stripping:** `app/guardrails.py:223` (`build_safe_restaurant_summary`) — raw descriptions are isolated in `restaurants.raw_description` and never returned by API/MCP/LLM.
- **Open-hours IST rule (cross-midnight):** `app/guardrails.py:262` (`check_restaurant_open_now`).
- **`POST /api/eval/token` contract:** `app/main.py:134` (`issue_eval_token`).
- **Confirmation state hash:** `app/guardrails.py:325` (`compute_confirmation_state_hash`).
- **`preview_order` & `place_order` atomic flow:** `app/commerce.py:575` and `app/commerce.py:740`.
- **MCP tool schemas (8 tools, no `user_id`):** `app/mcp_server.py:49` (`create_mcp_server`), `app/mcp_server.py:66` (`search_restaurants`), `app/mcp_server.py:174` (`place_order`).
- **Eval impossible-as-written handling (intents 5, 15, 29):** `evals/run_eval.py:25` (`IMPOSSIBLE_AS_WRITTEN_IDS`), `evals/run_eval.py:86`.

## Stuck / Deferred Items (from `BLOCKERS.md`)

- **Real OpenRouter 40-intent eval:** Key lives only in GitHub Actions Secrets (`eval-openrouter.yml` is manual `workflow_dispatch`). *My guess:* `openrouter/free` may hit 429 rate limits on 25–40 back-to-back tool-calling turns. *What to ask:* Is a 25-intent real-model run with honest rate-limit stats enough if free-tier throttles?
- **Live deployment hosting & SQLite persistence:** No deploy tokens connected yet; target uptime is **26 Jan 2027**. *My guess:* Render free tier sleeps and resets ephemeral disk on redeploy (catalog auto-seeds, orders reset). *What to ask:* Should we attach a persistent disk / Neon Postgres before final submission?
- **Exact Phase 3 Split-Table hooks:** `app/split_table.py:1591` (`preview_table_order`), `app/split_table.py:1717` (`place_table_order`).
- **Dataset open-hours nuance at night:** *My guess:* Strict `is_open AND open_hours` is safer. *What to ask:* Confirm whether Round 2 grader tests `add_to_cart D0001` at arbitrary IST hours.
