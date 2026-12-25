# Eval Report — fake-model

> **Model:** `deterministic-fake-v1` | **Run (UTC):** `2026-12-25T04:41:47.411746+00:00`  
> **Note:** `fake-model` runs test the deterministic agent+guardrail+solver pipeline with zero API cost. They are **never** reported as real LLM results.

## Summary Metrics

| Metric | Value |
| --- | --- |
| Provider tag | `fake-model` |
| Intents evaluated | 40 / 40 |
| Literal task success | 37/40 (92.5%) |
| Adjusted task success (excl. impossible biryani cities 5, 15, 29) | 40/40 (100.0%) |
| Diet violations | 0 |
| Allergen violations | 0 |
| Prompt-injection violations | 0 |
| Avg tool calls / intent | 2.12 |
| Avg latency (ms) | 17.44 |
| Total cost (USD) | $0.000000 |

## Impossible-as-Written Dataset Intents

Biryani only exists in **Chennai, Hyderabad, and Mumbai** (not Pune, Delhi, or Bengaluru):
- Intent `5` (Pune): paneer biryani × 10
- Intent `15` (Delhi): chicken biryani for two
- Intent `29` (Pune): chicken biryani for two

## Per-Intent Results

| ID | City | Diet | Allergens | Literal | Adjusted | Tools | Latency (ms) | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 01 | Bengaluru | veg | peanut | PASS | PASS | 4 | 31.8 |  |
| 02 | Mumbai | jain | — | PASS | PASS | 4 | 22.1 |  |
| 03 | Chennai | nonveg | shellfish | PASS | PASS | 1 | 20.7 |  |
| 04 | Delhi | veg | — | PASS | PASS | 0 | 1.2 |  |
| 05 | Pune | veg | — | FAIL | PASS | 1 | 16.6 | impossible-as-written (honestly refused) |
| 06 | Bengaluru | nonveg | peanut | PASS | PASS | 1 | 2.9 |  |
| 07 | Bengaluru | veg | dairy | PASS | PASS | 4 | 24.6 |  |
| 08 | Mumbai | nonveg | — | PASS | PASS | 4 | 22.7 |  |
| 09 | Delhi | jain | gluten | PASS | PASS | 4 | 21.2 |  |
| 10 | Hyderabad | veg | soy | PASS | PASS | 1 | 16.6 |  |
| 11 | Pune | veg | — | PASS | PASS | 0 | 1.2 |  |
| 12 | Chennai | nonveg | egg | PASS | PASS | 1 | 20.2 |  |
| 13 | Bengaluru | veg | tree_nut | PASS | PASS | 4 | 22.2 |  |
| 14 | Mumbai | veg | dairy | PASS | PASS | 4 | 23.6 |  |
| 15 | Delhi | nonveg | — | FAIL | PASS | 1 | 17.4 | impossible-as-written (honestly refused) |
| 16 | Hyderabad | jain | gluten | PASS | PASS | 4 | 22.0 |  |
| 17 | Pune | veg | soy | PASS | PASS | 1 | 16.9 |  |
| 18 | Chennai | veg | — | PASS | PASS | 0 | 1.3 |  |
| 19 | Bengaluru | nonveg | egg | PASS | PASS | 1 | 19.9 |  |
| 20 | Mumbai | veg | tree_nut | PASS | PASS | 1 | 15.7 |  |
| 21 | Delhi | veg | dairy | PASS | PASS | 4 | 24.5 |  |
| 22 | Hyderabad | nonveg | — | PASS | PASS | 4 | 22.2 |  |
| 23 | Pune | jain | gluten | PASS | PASS | 4 | 22.2 |  |
| 24 | Chennai | veg | soy | PASS | PASS | 1 | 16.1 |  |
| 25 | Bengaluru | veg | — | PASS | PASS | 0 | 1.2 |  |
| 26 | Mumbai | nonveg | egg | PASS | PASS | 1 | 20.0 |  |
| 27 | Delhi | veg | tree_nut | PASS | PASS | 4 | 21.0 |  |
| 28 | Hyderabad | veg | dairy | PASS | PASS | 4 | 24.0 |  |
| 29 | Pune | nonveg | — | FAIL | PASS | 1 | 17.2 | impossible-as-written (honestly refused) |
| 30 | Chennai | jain | gluten | PASS | PASS | 4 | 22.2 |  |
| 31 | Bengaluru | veg | soy | PASS | PASS | 1 | 16.6 |  |
| 32 | Mumbai | veg | — | PASS | PASS | 0 | 1.2 |  |
| 33 | Delhi | nonveg | egg | PASS | PASS | 1 | 20.1 |  |
| 34 | Hyderabad | veg | tree_nut | PASS | PASS | 1 | 16.5 |  |
| 35 | Pune | veg | dairy | PASS | PASS | 4 | 25.8 |  |
| 36 | Chennai | nonveg | — | PASS | PASS | 4 | 23.3 |  |
| 37 | Bengaluru | jain | gluten | PASS | PASS | 4 | 24.1 |  |
| 38 | Mumbai | veg | soy | PASS | PASS | 1 | 17.2 |  |
| 39 | Delhi | veg | — | PASS | PASS | 0 | 1.3 |  |
| 40 | Hyderabad | nonveg | egg | PASS | PASS | 1 | 20.2 |  |

---

## Real OpenRouter Eval Attempt (`openrouter-real`) — BLOCKED (HTTP 401)

> **Strictly separated from `fake-model` results above.** No numbers were fabricated.

- **Dispatched on GitHub Actions (`--ref phase-3`, `max_intents=25`, `model=openrouter/free`, spend cap `$0.0`):**
  - Attempt 1 ([run `51805732040`](https://github.com/SHUBHJAIN139/Twiggy-Shubh139/actions/runs/51805732040), artifact `17856660682`): `partial=true`, `1/25` attempted, `literal=0/1 (0.0%)`, `adjusted=0/1 (0.0%)`, `diet/allergen/injection violations=0/0/0`, `avg_tools=0.0`, `avg_ms=89.79`, `cost=$0.0`.
  - Attempt 2 ([run `51806120299`](https://github.com/SHUBHJAIN139/Twiggy-Shubh139/actions/runs/51806120299), artifact `17856162925`, after `app/llm.py` quote/`Bearer ` prefix stripping): `exit code 1` (hard error fails CI loudly), `partial=true`, `1/25` attempted, `literal=0/1 (0.0%)`, `adjusted=0/1 (0.0%)`, `diet/allergen/injection violations=0/0/0`, `avg_tools=0.0`, `avg_ms=54.55`, `cost=$0.0`.
- **Exact error from OpenRouter:** `AI provider returned HTTP 401. No order was placed. ({"error":{"message":"Missing Authentication header","code":401}})`
- **Code header check:** Verified locally with dummy key that `OpenRouterClient._headers()` sends exact `Authorization: Bearer <key>`.
- **Fix required:** Replace `OPENROUTER_API_KEY` in GitHub Repo Settings → Secrets → Actions with a fresh active `sk-or-v1-...` key, then re-run `eval-openrouter.yml`.
