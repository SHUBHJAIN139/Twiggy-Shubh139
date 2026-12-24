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
