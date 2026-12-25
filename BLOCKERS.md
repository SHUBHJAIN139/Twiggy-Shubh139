# Blockers & Deferred Items (`BLOCKERS.md`)

1. **Real OpenRouter eval (`eval-openrouter.yml`) could not be dispatched from `phase-2`:** GitHub Actions returned `HTTP 404: workflow eval-openrouter.yml not found on the default branch` because `workflow_dispatch` workflows must exist on `main` (and `main` is intentionally left untouched until you merge).
   - *Manual step after waking up:* Once you merge `phase-2` (or `phase-3`) to `main` (or copy `.github/workflows/eval-openrouter.yml` to `main`), run:
     `gh workflow run eval-openrouter.yml -R SHUBHJAIN139/Twiggy-Shubh139 --ref main -f max_intents=25 -f model=openrouter/free -f dry_run=false`
     (or trigger **Actions → Eval (OpenRouter Real Model) → Run workflow** in the GitHub UI). Remember `fake-model` numbers are never reported as real LLM results.
2. **External hosting secrets not yet connected:** No Render/Railway deploy token or live URL configured yet.
   - *Mitigation:* Shipped production `Dockerfile`, `render.yaml`, and `railway.toml` with auto-fetch + auto-seed on startup (target uptime: 26 Jan 2027).
3. **Late-night IST open-hours interaction with `add_to_cart D0001`:** Live smoke test at `01:42 IST` correctly blocked `R001` (`10:00-23:00` IST) under the strict `is_open AND open_hours` policy.
   - *Mitigation:* Kept strict policy in production, added optional `CLOCK_OVERRIDE_ISO` strictly for CI/smoke checks, and logged a review question in `TEACHER_QUESTIONS.md`.
