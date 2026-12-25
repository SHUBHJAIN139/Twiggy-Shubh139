# Progress Log (`PROGRESS.md`)

- **Branch:** `phase-2` (branched from bootstrapped `main` commit `f57dbc6`)
- **Current Phase:** Phase 2 **Complete (ready for final push & CI verification)**

## Completed Steps
- [x] Bootstrapped `main` with `.gitignore` and placeholder `README.md` (`f57dbc6`).
- [x] Verified repo `created_at`: `2026-12-23 20:42:57 UTC` (`2026-12-24 02:12:57 IST`) — passes post-21 Dec cutoff.
- [x] Built `scripts/fetch_dataset.py` with CloudFront download + pinned SHA-256 check (`c05d33d4...`).
- [x] Built Phase 1 core: `app/config.py`, `app/db.py` (SQLite WAL), `app/models.py`, `app/dish_tags.py`, `app/seed.py` (120 restaurants, 3,000 dishes, 2 demo logins), `app/auth.py` (`scrypt`, opaque hashed tokens, `POST /api/eval/token`), `app/commerce.py` (REST+MCP shared service, restart-safe lifecycle simulator).
- [x] Built shared guardrails: `app/guardrails.py` (all safety rules enforced in code).
- [x] Built Streamable HTTP MCP server: `app/mcp_server.py` (`mcp 2.4.1`, stateless, 8 tools, no `user_id` arg, `401`/`403` middleware).
- [x] Built deterministic safe-cart solver: `app/solver.py`.
- [x] Built Genie agent & adapters: `app/llm.py` (`OpenRouterClient` + `ScriptedFakeModel`), `app/agent.py` (SSE streaming, approval gate in code, multi-turn swaps/quantities).
- [x] Built FastAPI app (`app/main.py`) and pure HTML/CSS/JS UI (`web/`).
- [x] Passed `pytest -v` (**35/35**), `ruff check` (**0 errors**), `mypy` (**0 errors across 19 files**).
- [x] Passed live external MCP client smoke test (`scripts/smoke_mcp.py` against uvicorn at 19:30 IST).
- [x] Ran 40-intent fake-model eval (`docs/eval-report.md`): literal **37/40 (92.5%)**, adjusted **40/40 (100.0%)**, **0/0/0** violations.
- [x] Added `Dockerfile`, `render.yaml`, `railway.toml`, and 4 least-privilege `.github/workflows/` YAML files.
- [x] Wrote `README.md`, `ARCHITECTURE.md`, `REVIEW.md`, `TEACHER_QUESTIONS.md`, `DECISIONS.md`, `BLOCKERS.md`.

## Remaining (User / External)
- [ ] Trigger `.github/workflows/eval-openrouter.yml` manually on GitHub for real OpenRouter eval metrics.
- [ ] Connect Render or Railway to publish live link (uptime target: 26 Jan 2027).
- [ ] Reply `start phase 3` if you want Genie Split-Table built next.

## Overnight Audit — Pass 1 (Reviewer Agent) Completed
- Found **5 CRITICAL**, **9 HIGH**, **8 MEDIUM**, and **6 LOW** real bugs (see full findings in conversation log; fixing in Pass 3 after Red-Team Pass 2).
- Highlights:
  - CRITICAL: `/mcp` `307` redirect before auth/origin; `OPTIONS /mcp/` returns `401`; `effective_budget_paise` blocks `>₹2,000`/over-budget flow in Genie/solver; Turn-2 session drops tightened diet/allergens; `APPROVAL_RE` unanchored (`"yes, but swap..."` places order!) and single `"yes confirm"` bypasses 2nd confirmation.
  - HIGH: `_parse_requested_allergens` global negation cue & missing synonyms; `"not spicy"` triggers `min_spice=3`; `place_order` skips live `budget_paise` & `cart_version` checks and doesn't supersede old previews; unknown allergens still added to cart; `PRAGMA journal_mode=WAL` in `connect()`; `is_origin_allowed` trusting unvalidated `Host`; hardcoded `dish_query` & destructive `swap`.

## Overnight Audit — Pass 2 (Adversarial Red-Team) Completed
- Confirmed Pass 1 findings live and discovered **15 NEW exploits**:
  - `replace_cart=True` silently accumulated qty on the same restaurant (8 consecutive turns grew qty `1->8`).
  - Eval users could wipe/loosen their own locked `diet`/`allergens`/`budget` via `PUT /api/profile`.
  - `"make it 1"` skipped negative delta and lied about qty.
  - Pydantic lax mode coerced JSON `true` to `quantity=1` and `budget=₹1`.
  - `signup`/`update_profile` accepted malformed emails, blank display_name/address/city, whitespace password, out-of-range lat/lng, and couldn't clear `budget_rupees` to `null`.
  - MCP `search_restaurants`/`get_menu` didn't reject negative prices/ETA/ratings.
  - `approval_confirmation_id` ignored explicit refusal text (`"no, do not order!"`).
  - Pure prompt-injection message silently prepared `Medu Vada`.
  - Compromised LLM tool call `preview_order(address="221B Baker Street")` could override saved address.
  - `get_menu` ignored `user.budget_paise` inconsistency.
  - `00:00-24:00` returned `False` at `23:59:59.500 IST`.
  - `find_restaurant_by_name("%")` matched all 120 restaurants (unescaped LIKE wildcards).
  - `OPTIONS /mcp/` returned `401` (bare) / `400` (bad Origin instead of `403`).
  - `Authorization` header allowed double/leading/trailing spaces around `Bearer`.
- Proceeding to **Pass 3 (Fixer & Regression Agent)** to fix ALL critical/high/medium bugs and add regression tests.

## Overnight Audit — Pass 3 (Fixer & Regression Agent) Completed
- Fixed ALL critical, high, and medium bugs found by Passes 1 & 2 (`/mcp` exact path w/o `307`, `OPTIONS` CORS preflight, Origin allowlist hardening, `is_error=True` + bounds on MCP tools, strict non-bool Pydantic validation, email/blank/lat/lng validation, eval user profile lock `403`, `model_fields_set` null clear, strict Bearer header regex, single-tx auth + `/api/auth/logout`, `PRAGMA journal_mode=WAL` once in `init_schema()`, `Decimal` `rupees_to_paise`, `00:00-24:00` end-of-day, naive UTC normalization, expanded allergen synonyms, `replace_cart=True` same-restaurant fix, `place_order` `cart_version` + `superseded` + live budget + session diet/allergens, `track_order` read-first locking, escaped SQL LIKE wildcards, monotonic persisted `session_diet`/`session_allergens`, anchored `APPROVAL_RE` + `REFUSAL_RE` + `awaiting_second_confirmation`, local-adjacency allergen parsing, spice negation, pure-injection refusal, unknown-allergen auto-add block, accurate `"make it <n>"` decrease, safe `swap`, DB-driven dish matching, SSE headers/threadpool).
- Added 14 regression tests in `tests/test_audit_regressions.py`.
- Verified: **49/49 pytest**, `ruff` 0 errors, `mypy` 0 errors (19 files), live `smoke_mcp.py` PASSED (`/mcp` + `/mcp/` + `OPTIONS`), 40-intent fake-model eval **37/40 literal (92.5%) / 40/40 adjusted (100.0%)**, **0/0/0 violations**.

## Overnight Audit — Pass 4 (OpenRouter Check) Completed
- Verified **audited `phase-2` (`6015d26`)** passed all 3 GitHub Actions workflows:
  - CI (`51731032079`): `success`
  - Eval (Fake Model) (`51731031980`): `success`
  - Docker Check (`51731031794`): `success`
- Attempted `gh workflow run eval-openrouter.yml --ref phase-2` (free-tier, `$0.0` cap, `max_intents=10`). GitHub Actions returned `HTTP 404: workflow eval-openrouter.yml not found on the default branch` because `workflow_dispatch` requires the workflow YAML on `main` (left untouched per policy). Logged exact manual step in `BLOCKERS.md` and proceeding without blocking.
- Created branch **`phase-3`** from audited `phase-2` (`6015d26`) for **Genie Split-Table**.

## Overnight Audit — Pass 5 (Phase 3 Builder: `Genie Split-Table`) Completed
- Created `app/split_table.py`, `web/split.html`, `web/split.js`, `tests/test_split_table.py`, `PHASE3_TESTING.md`.
- Updated `app/db.py` (`split_tables`, `split_members`, `split_items`), `app/models.py`, `app/main.py` (`/api/split/*` + `GET /split` + `X-Member-Token` CORS), `web/index.html` (`Split-Table` link).
- Verified: **60/60 pytest**, `ruff` 0 errors, `mypy` 0 errors (20 files).

## Overnight Audit — Pass 6 (Final QA) In Progress
- Updated `README.md`, `REVIEW.md`, `DECISIONS.md`, `PROGRESS.md`; committing & pushing `phase-3` to verify GitHub Actions CI.
