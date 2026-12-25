# Blockers & Deferred Items (`BLOCKERS.md`)

1. **Real OpenRouter eval blocked by `HTTP 401: Missing Authentication header`:**
   - Added `.github/workflows/eval-openrouter.yml` to `main` (`5b3d9ed`) so `workflow_dispatch` runs cleanly against `--ref phase-3`.
   - Verified `OPENROUTER_API_KEY` secret exists in repo (updated ~19h ago) and verified locally that `OpenRouterClient._headers()` sends exact `Authorization: Bearer <key>`.
   - **Attempt 1 (`51805732040`):** `HTTP 401: {"error":{"message":"Missing Authentication header","code":401}}` (partial artifact `17856660682` saved, `0/1`).
   - **Attempt 2 (`51806120299`, after stripping whitespace/quotes/`Bearer ` prefix + hard-error exit code 1):** same `HTTP 401` (partial artifact `17856162925` saved, `0/1`). Stopped retrying to respect fail-fast auth hygiene.
   - *Manual step:* Update `OPENROUTER_API_KEY` in GitHub Repo Settings → Secrets → Actions with a fresh active `sk-or-v1-...` key, then re-run:
     `gh workflow run eval-openrouter.yml -R SHUBHJAIN139/Twiggy-Shubh139 --ref phase-3 -f max_intents=25 -f model=openrouter/free -f dry_run=false`
2. **External local edits detected & backed up (zero data loss):** At `2026-12-25 18:33–18:34 IST`, 10 files in the local `app/` folder had uncommitted foreign edits incompatible with audited `phase-3` (`534a40b`). Backed up verbatim to scratch (`foreign_1833_edits.patch`, 5,136 lines) and restored local working tree cleanly to `origin/phase-3` before verification and pushes.
2. **External hosting secrets not yet connected:** No Render/Railway deploy token or live URL configured yet.
   - *Mitigation:* Shipped production `Dockerfile`, `render.yaml`, and `railway.toml` with auto-fetch + auto-seed on startup (target uptime: 26 Jan 2027).
3. **Late-night IST open-hours interaction with `add_to_cart D0001`:** Live smoke test at `01:42 IST` correctly blocked `R001` (`10:00-23:00` IST) under the strict `is_open AND open_hours` policy.
   - *Mitigation:* Kept strict policy in production, added optional `CLOCK_OVERRIDE_ISO` strictly for CI/smoke checks, and logged a review question in `TEACHER_QUESTIONS.md`.
