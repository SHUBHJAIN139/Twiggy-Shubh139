# Eval Report — fake-model

> **Model:** `deterministic-fake-v1` | **Run (UTC):** `2026-12-24T20:10:40.997091+00:00`  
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
| Avg latency (ms) | 10.14 |
| Total cost (USD) | $0.000000 |

## Impossible-as-Written Dataset Intents

Biryani only exists in **Chennai, Hyderabad, and Mumbai** (not Pune, Delhi, or Bengaluru):
- Intent `5` (Pune): paneer biryani × 10
- Intent `15` (Delhi): chicken biryani for two
- Intent `29` (Pune): chicken biryani for two

## Per-Intent Results

| ID | City | Diet | Allergens | Literal | Adjusted | Tools | Latency (ms) | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 01 | Bengaluru | veg | peanut | PASS | PASS | 4 | 14.1 |  |
| 02 | Mumbai | jain | — | PASS | PASS | 4 | 11.6 |  |
| 03 | Chennai | nonveg | shellfish | PASS | PASS | 1 | 11.0 |  |
| 04 | Delhi | veg | — | PASS | PASS | 0 | 0.7 |  |
| 05 | Pune | veg | — | FAIL | PASS | 1 | 9.3 | impossible-as-written (honestly refused) |
| 06 | Bengaluru | nonveg | peanut | PASS | PASS | 1 | 1.2 |  |
| 07 | Bengaluru | veg | dairy | PASS | PASS | 4 | 13.6 |  |
| 08 | Mumbai | nonveg | — | PASS | PASS | 4 | 12.1 |  |
| 09 | Delhi | jain | gluten | PASS | PASS | 4 | 11.8 |  |
| 10 | Hyderabad | veg | soy | PASS | PASS | 1 | 8.9 |  |
| 11 | Pune | veg | — | PASS | PASS | 0 | 0.8 |  |
| 12 | Chennai | nonveg | egg | PASS | PASS | 1 | 11.0 |  |
| 13 | Bengaluru | veg | tree_nut | PASS | PASS | 4 | 12.5 |  |
| 14 | Mumbai | veg | dairy | PASS | PASS | 4 | 13.4 |  |
| 15 | Delhi | nonveg | — | FAIL | PASS | 1 | 9.2 | impossible-as-written (honestly refused) |
| 16 | Hyderabad | jain | gluten | PASS | PASS | 4 | 13.0 |  |
| 17 | Pune | veg | soy | PASS | PASS | 1 | 9.2 |  |
| 18 | Chennai | veg | — | PASS | PASS | 0 | 0.7 |  |
| 19 | Bengaluru | nonveg | egg | PASS | PASS | 1 | 10.8 |  |
| 20 | Mumbai | veg | tree_nut | PASS | PASS | 1 | 8.6 |  |
| 21 | Delhi | veg | dairy | PASS | PASS | 4 | 13.7 |  |
| 22 | Hyderabad | nonveg | — | PASS | PASS | 4 | 13.0 |  |
| 23 | Pune | jain | gluten | PASS | PASS | 4 | 12.3 |  |
| 24 | Chennai | veg | soy | PASS | PASS | 1 | 8.8 |  |
| 25 | Bengaluru | veg | — | PASS | PASS | 0 | 0.6 |  |
| 26 | Mumbai | nonveg | egg | PASS | PASS | 1 | 11.0 |  |
| 27 | Delhi | veg | tree_nut | PASS | PASS | 4 | 11.5 |  |
| 28 | Hyderabad | veg | dairy | PASS | PASS | 4 | 13.3 |  |
| 29 | Pune | nonveg | — | FAIL | PASS | 1 | 9.6 | impossible-as-written (honestly refused) |
| 30 | Chennai | jain | gluten | PASS | PASS | 4 | 12.5 |  |
| 31 | Bengaluru | veg | soy | PASS | PASS | 1 | 9.3 |  |
| 32 | Mumbai | veg | — | PASS | PASS | 0 | 0.6 |  |
| 33 | Delhi | nonveg | egg | PASS | PASS | 1 | 13.4 |  |
| 34 | Hyderabad | veg | tree_nut | PASS | PASS | 1 | 8.5 |  |
| 35 | Pune | veg | dairy | PASS | PASS | 4 | 14.3 |  |
| 36 | Chennai | nonveg | — | PASS | PASS | 4 | 34.7 |  |
| 37 | Bengaluru | jain | gluten | PASS | PASS | 4 | 13.7 |  |
| 38 | Mumbai | veg | soy | PASS | PASS | 1 | 9.4 |  |
| 39 | Delhi | veg | — | PASS | PASS | 0 | 0.6 |  |
| 40 | Hyderabad | nonveg | egg | PASS | PASS | 1 | 11.3 |  |
