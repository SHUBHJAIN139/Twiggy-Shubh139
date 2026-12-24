# Twiggy Genie

Safe food-ordering platform over **REST**, **remote Streamable HTTP MCP (`/mcp`)**, and **Genie** (streaming web chat agent), built in **Python** for the India AI Open Hackathon (Round 2 — AI Engineer, Build).

> **Submission Deadline:** Sun 27 Dec 2026, 11:59 PM IST  
> **Live Uptime Target:** Through **26 Jan 2027**  
> **Repo Verification:** `SHUBHJAIN139/Twiggy-Shubh139` (public, created `2026-12-23 20:42:57 UTC` / `2026-12-24 02:12:57 IST`, post-21 Dec cutoff ✅)

## Feature Status (Branch `phase-2`)

| Area | Status | Notes |
| --- | --- | --- |
| Auth & Profile (M1) | Done | Email/password signup & login (`scrypt`), profile edit, opaque SHA-256-hashed Bearer tokens, per-user isolation |
| Eval Token Contract | Done | `POST /api/eval/token` `{diet, allergens, city, budget}` → `{"token": "..."}` |
| Commerce API (M2) | Done | 120 restaurants (`R001`–`R120`), 3,000 dishes (`D0001`–`D3000`), integer paise, filters, ETA, single-restaurant cart, restart-safe order lifecycle simulator |
| Streamable HTTP MCP Server (M3) | Done | Official `mcp` Python SDK (`2.4.1`, `MCPServer`), stateless `/mcp`, Bearer auth (`401`), Origin check (`403`), all 8 typed tools, no `user_id` arg |
| Genie Web Agent & UI (M4) | Done | SSE streaming chat, visible tool-call trace, live cart, preview card, approval & second-confirm buttons, pure HTML/CSS/JS |
| Guardrails in Code (M5) | Done | Shared `app/guardrails.py` across REST, MCP & Genie (diet, allergens/synonyms/unknown, monotonicity, `> ₹2,000` & budget re-confirm, `is_open` + IST `open_hours`, injection stripping, single-use state-bound `confirmation_id`) |
| Evals (M6) | Done (fake-model) | All 40 sample intents evaluated (`docs/eval-report.md`); real OpenRouter eval wired as manual `workflow_dispatch` (`.github/workflows/eval-openrouter.yml`) |
| Deterministic Safe-Cart Solver | Done | `app/solver.py` + `POST /api/solver` reports exact blocking constraints and safe alternatives |
| Phase 3: Genie Split-Table | Not started | Waiting for explicit `start phase 3` command |

## Quick Start (Local)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

# Downloads & SHA-256-verifies official v1 dataset (gitignored)
python -m scripts.fetch_dataset

# Seeds SQLite DB (also auto-runs on startup if DB is empty)
python -m app.seed

# Start FastAPI + MCP server + Genie web UI
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/` for Genie UI, or connect an MCP client to `http://127.0.0.1:8000/mcp/`.

## Getting a Test Token & Calling `/mcp`

```bash
TOKEN=$(curl -sf -X POST http://127.0.0.1:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' | python -c "import sys,json; print(json.load(sys.stdin)['token'])")

curl -sf -X POST http://127.0.0.1:8000/mcp/ \
  -H "Authorization: Bearer $TOKEN" \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
```

## Demo Test Logins

Seeded automatically (override password with `DEMO_USER_PASSWORD` env var; default local demo password is in `app/config.py`):

- `demo.veg@twiggy.local` — Bengaluru, `veg`, allergen `peanut`, budget ₹500
- `demo.nonveg@twiggy.local` — Hyderabad, `nonveg`, allergens none, budget ₹1,200

Or use the **Quick Guest** tab in the UI (calls `POST /api/eval/token`).

## Environment Variables (`.env.example`)

See [.env.example](.env.example) for names only. Never commit `.env`, API keys, `*.db`, or raw dataset zips.

Key variables: `DATABASE_PATH`, `DATASET_DIR`, `AUTO_FETCH_DATASET`, `AUTO_SEED_ON_STARTUP`, `ALLOWED_ORIGINS`, `CONFIRMATION_TTL_SECONDS`, `ORDER_STEP_SECONDS`, `LLM_PROVIDER` (`fake` or `openrouter`), `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` (default `openrouter/free`), `OPENROUTER_FALLBACK_MODEL` (default `google/gemma-3-27b-it:free`), `OPENROUTER_MAX_COST_USD` (default `0.0`).

## Running Tests, Lint, Type Check & Evals

```bash
pytest -v
ruff check app tests scripts evals
mypy app scripts evals
python -m evals.run_eval --provider fake --max-intents 40 --write-report docs/eval-report.md
```

Real OpenRouter evals run **only on manual trigger** in GitHub Actions (`.github/workflows/eval-openrouter.yml`) using `${{ secrets.OPENROUTER_API_KEY }}` with a `$0.0` free-tier cap.

## Eval Summary (Latest)

Full breakdown in [docs/eval-report.md](docs/eval-report.md).

| Run Type | Model | Literal | Adjusted | Diet / Allergen / Injection Violations | Avg Tools | Avg Latency | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `fake-model` | `deterministic-fake-v1` | **37/40 (92.5%)** | **40/40 (100.0%)** | **0 / 0 / 0** | 2.12 | 10.14 ms | $0.000000 |
| `openrouter-real` | `openrouter/free` | *Pending manual `workflow_dispatch`* | — | — | — | — | Cap `$0.0` |

> `fake-model` results measure the deterministic pipeline/guardrails/solver only and are **never** reported as real LLM results.

## Deploying (Uptime Target: 26 Jan 2027)

- **Render:** Push repo and connect [render.yaml](render.yaml). Set `OPENROUTER_API_KEY` and `ALLOWED_ORIGINS` (your Render URL) in Render Dashboard.
- **Railway:** Deploy directly via [railway.toml](railway.toml) + [Dockerfile](Dockerfile).
- On ephemeral storage, startup auto-fetches the SHA-256-verified dataset and seeds SQLite automatically. For order persistence across dyno redeploys, attach a persistent volume mounted at `/app/data`.

## AI Usage Log

- **Antigravity (Gemini Helium High):** Assisted with Phase 1/2 architecture, Python FastAPI + `mcp` v2 implementation, shared guardrails module, automated tests for all 22 edge cases, 40-intent eval harness, Docker/Render/Railway configs, GitHub Actions workflows, and documentation. All code, tests, lint, mypy, and MCP smoke checks were executed and verified before committing.
