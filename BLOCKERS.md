# Blockers & Deferred Items (`BLOCKERS.md`)

1. **Real OpenRouter eval not run locally:** `OPENROUTER_API_KEY` is stored only in GitHub Actions Secrets (never pasted in chat or stored locally).
   - *Mitigation:* Added manual `workflow_dispatch` workflow `.github/workflows/eval-openrouter.yml` with `$0.0` spend cap, separating `openrouter-real` from `fake-model` results.
2. **External hosting secrets not yet connected:** No Render/Railway deploy token or live URL configured yet.
   - *Mitigation:* Shipped production `Dockerfile`, `render.yaml`, and `railway.toml` with auto-fetch + auto-seed on startup (target uptime: 26 Jan 2027).
3. **Late-night IST open-hours interaction with `add_to_cart D0001`:** Live smoke test at `01:42 IST` correctly blocked `R001` (`10:00-23:00` IST) under the strict `is_open AND open_hours` policy.
   - *Mitigation:* Kept strict policy in production, added optional `CLOCK_OVERRIDE_ISO` strictly for CI/smoke checks, and logged a review question in `TEACHER_QUESTIONS.md`.
