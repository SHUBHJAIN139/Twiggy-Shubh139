# Progress Log (`PROGRESS.md`)

- **Branch:** **`phase-3`** (branched from audited `phase-2` `6015d26`; `main` untouched at `f57dbc6`)
- **Current Phase:** **Phase 3 (`Genie Split-Table`) audited, fixed, and verified locally (70/70 pytest)**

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
- [ ] Merge to `main` when ready to trigger `.github/workflows/eval-openrouter.yml` manually on GitHub for real OpenRouter eval metrics (see `BLOCKERS.md`).
- [ ] Connect Render or Railway to publish live link (uptime target: **26 Jan 2027**, deadline **27 Dec 2026, 11:59 PM IST**).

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

## Phase 3 Audit — Pass 1 (Reviewer Agent) Completed
- Found **5 HIGH**, **8 MEDIUM**, and **3 LOW** real bugs in `app/split_table.py` & `web/split.js`:
  - HIGH #1: `preview_table_order` silently changes `delivery_address` without clearing approvals.
  - HIGH #2: Host bypasses diet/allergen monotonicity via `PATCH /api/split/tables/{id}/me`.
  - HIGH #3: Departed members retain full private read access (`require_active=False`).
  - HIGH #4: `web/split.js` `ensureHostSession()` silently reuses stale/mismatched `localStorage.twiggy_token`.
  - HIGH #5: `payment_status='self_marked_paid'` persists across cart version bumps.
  - MEDIUM: `mark_payment` ignores `CANCELLED`/`EXPIRED`/empty status; unknown allergens dropped in UI; Unicode BiDi/ZWSP bypasses `sanitize_nickname` & `INJECTION_PATTERNS`; blank `hostNickname` -> HTTP 422; host lockout on cleared `sessionStorage`; `web/split.js` state/error/version bugs.
- Exact paise invariants, cross-table token isolation, UPI regex encoding, and zero `innerHTML` verified clean.

## Phase 3 Audit — Pass 2 (Red-Team Agent) Completed
- Reproduced all 5 Pass-1 HIGH bugs live AND caught **NEW HIGH exploit**: guest can force a shared item (`qty=20`, `₹4,713`) solely onto the host via `is_shared=True, sharer_member_ids=[host_id]`.
- Also reproduced: Unicode BiDi/ZWSP bypass in `sanitize_nickname` & `delivery_address`; `mark_payment` allowed on `CANCELLED`/`EXPIRED`/empty/₹0; `/menu` ignoring expiry & tightened host diet; Python `expected_version=True`/blank `nickname`/invalid `diet` crash; `second_confirmation` coercing `"true"`/`1`.
- Verified **BLOCKED / PASS**: cross-table token reuse (12/12 endpoints `403`), `mark_payment` spoofing/`"verified"`, 8-thread concurrent stress test (`1` order, exact paise sum), split engine math stress (1p, 3/5/7, zero-item, overlapping veg/egg/nonveg), all `preview -> mutate -> place` guards, UPI parameter injection, and `join` unsafe shared exclusions.

## Phase 3 Audit — Pass 3 (Fixer & Regression Agent) Completed
- Fixed all **5 HIGH**, **MEDIUM**, and **LOW** findings:
  - `preview_table_order` address change clears member approvals and bumps version (`409` on stale confirmation).
  - Host diet/allergen monotonicity enforced via `PATCH /api/split/tables/{id}/me` (tighten-only).
  - Departed members blocked (`403`) on all private read/mutation endpoints.
  - `payment_status` resets to `requested` whenever table cart version bumps.
  - Non-host guests cannot force a single-sharer shared item onto the host or another member.
  - Unicode `Cf` BiDi/ZWSP stripped prior to `sanitize_nickname`, `delivery_address` sanitization, and `INJECTION_PATTERNS` checks.
  - `mark_payment` lifecycle guard (`CANCELLED`/`EXPIRED`/empty/₹0 blocked), `/menu` expiry & host tightened diet check, `StrictBool` enforcement on `second_confirmation`, and `POST /api/split/tables/{id}/host-token` Bearer recovery endpoint.
  - `web/split.js` stale `twiggy_token`, unknown allergen, state/error, and version handling fixes.
- Added 9 regression tests -> **70/70 pytest**, `ruff` **0 errors**, `mypy` **0 errors (20 files)**.

## Phase 3 Audit — Pass 4 (Docs Agent) Completed
- Updated `PROGRESS.md`, `REVIEW.md`, `README.md`, and `DECISIONS.md` to reflect Phase 3 audit completion and **70/70 pytest** verification.

## Final Sprint — Phases 3, 4, Merge Check, 5 & 6
- **Phase 3 & Merge Safety Check:** Confirmed `phase-2` (`6015d26`) is a direct ancestor of `phase-3` (`534a40b`) with zero conflicts, zero tracked secrets/DB/raw zips. Backed up unexpected `18:33` foreign local diffs (`foreign_1833_edits.patch`) and verified clean `origin/phase-3`: **70/70 pytest**, `ruff` 0, `mypy` 0 (20 files), live MCP smoke PASS (`/mcp`, `/mcp/`, `OPTIONS`, `get_menu R001`, `add_to_cart D0001`).
- **Phase 4 (Real OpenRouter Eval):** Hardened `app/llm.py` (3x retry/backoff on 429/5xx/timeouts + key sanitization) & `evals/run_eval.py` (progressive partial JSON save, refusal detection, non-zero exit on `hard_error`). Enabled `.github/workflows/eval-openrouter.yml` on `main` (`5b3d9ed`, zero app code touched on `main`). Dispatched 2 live runs against `--ref phase-3` (`51805732040`, `51806120299`) — both returned `HTTP 401: Missing Authentication header` from OpenRouter despite `OPENROUTER_API_KEY` being set in Secrets. Logged exact error + manual fix in `BLOCKERS.md` and `docs/eval-report.md` (zero fake numbers).
- **Phase 5 (`README.md` & `PROPOSAL.md`):** Updated `README.md` with honest fake vs. real eval numbers and created 3-line `PROPOSAL.md` (565 chars, strictly under 600 chars).
- **Phase 6 (`SKILL.md`):** Created reusable `.skills/hackathon-builder/SKILL.md`.

## Final Injection Audit & Merge to `main`
- Verified **40/40 prompt-injection channel checks PASS** across all 8 dataset-injected restaurants (`R007, R023, R041, R058, R077, R096, R111, R118`) × 5 channels (REST list, REST menu, MCP `/mcp`, Genie chat, Split-Table) — 0 leaks, 0 address mutations, 0 auto-placed orders.
- Broad scan of all 120 restaurants / 3,000 dishes: 0 unflagged hidden injections.
- Verified **0 DOM XSS sinks** in `web/app.js` & `web/split.js`; **3/3 SQLi probes PASS**; **6/6 compromised-LLM tool calls blocked**; Unicode BiDi/ZWSP + `INJECTION_PATTERNS` stripped in `nickname`, `title`, AND `delivery_address`.
- Merged verified `phase-3` (including `phase-2`) into `main` via clean GitHub Pull Request.
