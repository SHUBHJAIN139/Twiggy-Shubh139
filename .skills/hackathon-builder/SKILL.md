---
name: hackathon-builder
description: Reusable end-to-end engineering, security, eval, and audit playbook for gated multi-phase AI hackathon builds on a GitHub repository.
---

# Hackathon Builder Playbook (`SKILL.md`)

Reusable workflow distilled from building and auditing **Twiggy Genie** (India AI Open Round 2).

## 1. Pre-Flight Read-Only Audit (Before Any Write)
- Read the official brief, dataset schema, and repo state **read-only** first.
- Verify repository `created_at` in **UTC and IST** against any hackathon unlock cutoff.
- Verify submission deadline, live uptime target, and required exact API / MCP contracts.
- List missing inputs (repo URL, dataset source, LLM model/spend cap, hosting target, brief-silent policies) in **one numbered list** and wait for the start command.
- Keep `main` clean until branch merge checks pass; do all work on `phase-2`, `phase-3`, etc.

## 2. Repo-Only Secrets & PAT Hygiene
- Use a **fine-grained PAT** scoped strictly to the single hackathon repo:
  - `Contents`: Read & write
  - `Actions`: Read & write
  - `Metadata`: Read-only (GitHub required)
- Never paste tokens, passwords, or API keys in chat; store LLM keys only in `.env` (local, gitignored) and GitHub Actions Secrets (`${{ secrets.OPENROUTER_API_KEY }}`).
- Baseline `.gitignore` before first commit: `.env`, `.env.*`, `!.env.example`, `*.db*`, `*.zip`, raw/extracted datasets, `.venv/`, `logs/*`, `evals/results/*`.
- Run a regex secret scan on tracked files before every push. Never force-push or rewrite history.

## 3. Least-Privilege GitHub Actions Workflows
- Every workflow declares explicit top-level `permissions: { contents: read }` and `timeout-minutes`.
- Separate workflows cleanly:
  1. `ci.yml` — lint (`ruff`), typecheck (`mypy`), SHA-256 dataset fetch, `pytest` (JUnit XML), live smoke test (REST + `/mcp` + `/mcp/` + `OPTIONS`), secret scan.
  2. `eval-fake.yml` — deterministic `$0` CI baseline (push + `workflow_dispatch`), clearly tagged `fake-model`.
  3. `eval-openrouter.yml` — **manual `workflow_dispatch` only** with `$0` / free-tier spend cap, retry/backoff on HTTP `429`/`5xx`, progressive partial JSON saving, clearly tagged `openrouter-real`. Note: GitHub requires `workflow_dispatch` YAML to exist on the default branch (`main`).
  4. `docker-check.yml` — build production `Dockerfile` and smoke-test `/health` + eval token endpoint.
- Never dump env vars or secrets into logs or artifacts.

## 4. Sequential Sub-Agent Delegation & Model Tiering
- Run **one focused sub-agent at a time** (avoid parallel edits colliding on shared files).
- **Primary model:** architecture, safety guardrails, auth/MCP protocols, money/split invariants, adversarial Red-Team reviews, and bug fixes.
- **Lighter/faster model (`flash`):** documentation (`README`, `REVIEW`, `TEACHER_QUESTIONS`, `PHASE3_TESTING`), boilerplate tests, log summaries, and read-only lookups.
- Standard pass order per phase:
  1. `Builder` (implement slice)
  2. `Reviewer` (skeptical line-by-line code/spec/math audit, read-only)
  3. `Red-Team` (live hostile exploits against temp SQLite DBs, no source edits)
  4. `Fixer` (surgical fixes + regression tests; never weaken/delete tests)
  5. `Docs` (refresh `PROGRESS.md`, `REVIEW.md`, `README.md`, `DECISIONS.md`)

## 5. Overnight / Wi-Fi / Power-Cut Resilience (Ubuntu)
- Prevent sleep during overnight runs: `systemd-inhibit --what=sleep:idle ...`.
- Avoid dropping flaky hostel Wi-Fi permanently: configure NetworkManager `autoconnect-retries 0`.
- Update `PROGRESS.md` after **every** pass with: current branch, exact HEAD SHA, completed checks, CI run IDs, and next step so `resume` recovers cleanly.
- Use **per-file progress + request timeouts** when pushing blobs via GitHub API.
- **3-strike rule:** after 3 failed attempts on an external API/auth step, log the exact error and manual command in `BLOCKERS.md` and keep moving.

## 6. Code-Level Guardrails Checklist
- Enforce every safety rule **in code**, never solely in prompts (shared module across REST, MCP, Agent, and Bonus flows).
- Integer smallest-unit money (`paise`), `Decimal` conversion, exact remainder distribution so splits sum strictly to grand total.
- Structured-field diet & allergen checks (+ synonym expansion, honest warning on unknown allergens), monotonic profile tightening (never loosen; lock eval profiles).
- Strict non-bool Pydantic validation (`StrictBool` / reject JSON `bool` for ints), strict `Bearer <tok>` header parsing, exact `Origin` allowlist (`403` before `CORSMiddleware`, never blind `Host` trust).
- Two-phase state-bound `confirmation_id` (`preview` → explicit new-turn approval → `BEGIN IMMEDIATE` `place` with `version`, live price/safety/budget re-check, idempotent retry, supersede prior previews).
- Prompt-injection defense: strip raw untrusted descriptions + Unicode `Cf` BiDi/zero-width chars before regex checks; render frontend purely via `textContent` (zero `innerHTML`).
- Open-hours in explicit timezone (`Asia/Kolkata`, incl. cross-midnight `18:00-02:00` and `00:00-24:00`), injectable clock for tests.

## 7. Merge-Safety, Evals & Handoff
- Verify ancestry (`git merge-base --is-ancestor`), zero conflicts, zero tracked DB/secret/raw-data files, then run `pytest`, `ruff`, `mypy`, live smoke test, and secret scan.
- Report **fake-model** vs. **real-model** eval metrics separately; report **literal** and **adjusted** scores when dataset items are impossible as written. Never fabricate numbers.
- Hand off with: `README.md` (setup, `.env.example`, demo logins, feature status, eval table, AI usage log, uptime target), `ARCHITECTURE.md`, `REVIEW.md` (edge-case matrix + 5-min demo), `TEACHER_QUESTIONS.md` (1 page), `PHASE3_TESTING.md`, and a `<600`-char 3-line `PROPOSAL.md`.
