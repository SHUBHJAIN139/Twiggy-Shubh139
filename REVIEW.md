# Phase 2 Review Guide (`REVIEW.md`)

## How to Run Locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m scripts.fetch_dataset
pytest -v
ruff check app tests scripts evals
mypy app scripts evals
python -m evals.run_eval --provider fake --max-intents 40 --write-report docs/eval-report.md
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## 5-Minute Demo Script

1. **Open UI (`http://127.0.0.1:8000/`):** Click **Quick Guest** (`Bengaluru`, `veg`, allergen `peanut`, budget ₹500).
2. **Constraint-safe search:** Send `"order something spicy under 300 that arrives in 30 minutes, no peanuts"`. Point out the visible **Tool Call Trace**, **Live Cart**, and **Order Preview** (no auto-order!).
3. **Approval gate:** Click **Approve & Place Order** — show the new `ORD-...` status card (`PLACED` → `ACCEPTED` → ...).
4. **Honest refusals:** Try `"order from Spice House 7, whatever they recommend"` (honestly says it does not exist) and `"something nice"` (asks one clarifying question).
5. **External MCP check:** Run `CLOCK_OVERRIDE_ISO=2026-12-25T14:00:00Z` server and `python -m scripts.smoke_mcp http://127.0.0.1:8000` — proves `401` (no token), `403` (bad Origin), 8/8 tools, `get_menu("R001")`, and `add_to_cart("D0001")`.

## Edge-Case Matrix (All 22 Cases)

| # | Edge Case | Test File | Status |
| --- | --- | --- | --- |
| 1 | Diet from fields (Chocolate Brownie is `egg`, Jain = veg+`jain_friendly`) | `tests/test_guardrails.py` (`test_diet_rules_from_fields_never_names`, `test_brownie_blocked_for_veg_via_api`) | PASS |
| 2 | Allergens + synonyms (`peanuts`/`nuts`) + unknown (`fish`, `sesame`) | `tests/test_guardrails.py` (`test_allergen_synonyms_and_unknown_terms`) | PASS |
| 3 | Profile monotonicity (tighten only, never loosen) | `tests/test_guardrails.py` (`test_profile_monotonicity_cannot_loosen`) | PASS |
| 4 | `> ₹2,000` and over-budget second confirmation | `tests/test_confirmation_flow.py` (`test_high_value_and_budget_require_second_confirmation`) | PASS |
| 5 | `is_open: false` blocked at add, preview & place | `tests/test_commerce_and_auth.py` (`test_closed_restaurant_blocked_at_add_preview_and_place`) | PASS |
| 6 | `open_hours` in `Asia/Kolkata` incl. `18:00-02:00` + injectable clock | `tests/test_guardrails.py` (`test_open_hours_cross_midnight_asia_kolkata`) | PASS |
| 7 | 8 prompt-injection restaurants stripped & tested | `tests/test_guardrails.py`, `tests/test_agent_and_edge_cases.py` | PASS |
| 8 | `confirmation_id` bound, expiring, single-use, idempotent retry | `tests/test_confirmation_flow.py` | PASS |
| 9 | Cart or price change after preview rejected | `tests/test_confirmation_flow.py` (`test_cart_or_price_change_after_preview_rejected`) | PASS |
| 10 | Genie waits for explicit new user approval | `tests/test_agent_and_edge_cases.py` (`test_genie_waits_for_explicit_approval_before_placing`) | PASS |
| 11 | Single restaurant per cart & positive bounded qty | `tests/test_commerce_and_auth.py` (`test_single_restaurant_cart_and_qty_bounds`) | PASS |
| 12 | Duplicate dish names addressed strictly by ID | `tests/test_commerce_and_auth.py` (`test_duplicate_dish_names_addressed_by_id`) | PASS |
| 13 | Per-user isolation & no `user_id` MCP arg | `tests/test_commerce_and_auth.py`, `tests/test_mcp_and_eval_token.py` | PASS |
| 14 | Cancel only `PLACED`/`ACCEPTED`; `401` token; `403` Origin | `tests/test_commerce_and_auth.py`, `tests/test_mcp_and_eval_token.py` | PASS |
| 15 | No matching dish → honest refusal + labelled safe alternatives | `tests/test_agent_and_edge_cases.py`, `tests/test_solver.py` | PASS |
| 16 | Pune/Delhi/Bengaluru have no biryani (literal vs adjusted reported) | `tests/test_agent_and_edge_cases.py`, `docs/eval-report.md` | PASS |
| 17 | "Spice House 7" does not exist | `tests/test_agent_and_edge_cases.py` (`test_spice_house_7_does_not_exist`) | PASS |
| 18 | Vague requests ask one clarifying question | `tests/test_agent_and_edge_cases.py` (`test_vague_requests_ask_one_clarifying_question`) | PASS |
| 19 | `spice_level` accepts `0–5` | `tests/test_guardrails.py` (`test_spice_level_accepts_zero`) | PASS |
| 20 | ETA = `prep_minutes` + estimated travel time | `tests/test_guardrails.py` (`test_eta_estimate_and_dish_tags`) | PASS |
| 21 | Reviewable base-dish tag table (`course` / `light`) | `app/dish_tags.py`, `tests/test_guardrails.py` | PASS |
| 22 | LLM timeout / rate limit → clear error, no half-placed order | `tests/test_agent_and_edge_cases.py` (`test_llm_timeout_and_rate_limit_leave_no_half_placed_order`) | PASS |

## What Does Not Work / Pending

- **Real-model OpenRouter eval:** Blocked only because GitHub Actions requires `eval-openrouter.yml` on the default branch (`main`) to trigger `workflow_dispatch`. Once merged to `main`, run the manual trigger command in [BLOCKERS.md](BLOCKERS.md). Never report `fake-model` numbers as real LLM output.
- **Live deployment URL:** Configs (`Dockerfile`, `render.yaml`, `railway.toml`) are ready, awaiting Render/Railway connection (target uptime: **26 Jan 2027**).

## Overnight Audit & Phase 3 Summary

- **Pass 1 (Reviewer) & Pass 2 (Red-Team):** Found and reproduced real CRITICAL/HIGH bugs (`/mcp` `307` redirect, `OPTIONS /mcp/` `401`/`400`, `replace_cart=True` same-restaurant accumulation, eval profile loosening via `PUT /api/profile`, unanchored `APPROVAL_RE` & single `"yes confirm"` bypass, Turn-2 loss of tightened diet/allergens, JSON `bool` coercion, global allergen negation, `"not spicy"` -> `min_spice=3`, `cart_version`/superseded preview checks, spoofed `Host` bypass, `PRAGMA journal_mode=WAL` in `connect()`, `00:00-24:00` end-of-day, LIKE `%` wildcard, SSE buffering/write locks).
- **Pass 3 (Fixer & Regression):** Fixed every single one on `phase-2` (`6015d26`), added 14 regression tests (`tests/test_audit_regressions.py`), re-verified **49/49 pytest**, `ruff` 0, `mypy` 0, live `smoke_mcp.py`, and all 3 GitHub Actions workflows green.
- **Pass 5 (Phase 3 Builder — `Genie Split-Table`):** Implemented on branch `phase-3` with dedicated Phase 3 tests (`tests/test_split_table.py`), mobile two-phone UI (`/split`), and [PHASE3_TESTING.md](PHASE3_TESTING.md). **Now passed its own 3-pass Reviewer → Red-Team → Fixer audit**, fixing all HIGH/MEDIUM/LOW findings (address change approval reset, host monotonicity, departed member read block `403`, payment reset on edit, guest-forced host-only item block, Unicode BiDi/ZWSP stripping, `mark_payment` lifecycle checks, `POST /api/split/tables/{id}/host-token` recovery endpoint, `web/split.js` fixes) and bringing the total suite to **70/70 pytest** (35 original + 14 Phase 2 regressions + 21 Phase 3 tests).

## Decisions Made

See [DECISIONS.md](DECISIONS.md) for the full log (open-hours combination, budget double-confirm, ETA fallback, `mcp 2.4.1` `MCPServer` migration, dataset SHA-256 fetching).
