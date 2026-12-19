---
tags: [ai-103, week1, domain-1]
domain: "1 — Plan and manage an Azure AI solution"
skills:
  - "Choose an appropriate model for each task…"
  - "Set up observability by implementing … token analytics … and latency breakdowns"
  - "Orchestrate multiple models…"
status: todo
---

# Lab 2 — Model comparison, latency breakdown, model router

> [!abstract] Skills measured
> - Choose an appropriate model for each task…
> - Set up observability by implementing … token analytics … and latency breakdowns
> - Orchestrate multiple models…

Back: [[00-index]] · Prev: [[01-keyless-client/notes|Lab 1]] · Next: [[03-cloud-eval/notes|Lab 3]]

## Concepts

**What `compare.py` measures** (client-side, `time.perf_counter`, streaming):
- **TTFT** = first `response.output_text.delta` event. For reasoning models this includes server-side thinking time (reasoning isn't streamed as text unless you request summaries).
- **Total** = request start → stream end. Per call it records input / output / reasoning / cached tokens and `response.model`.
- **Sequential, single-flight, no concurrency.** It's a per-call latency/quality comparison, not a load test: it says nothing about throughput, queueing, 429 behaviour or PTU headroom.
- Latency here includes your network + TLS + Entra token acquisition on first call; run `--reps ≥ 2` and compare p50, treat p95 on small n as noise.

**Model router** (deployment `model-router`): one deployment that routes each prompt to an underlying model by complexity/cost/quality. `response.model` reveals the model that served that call. Observed in a 3-prompt smoke: served by `gpt-5.6-luna-2026-07-09` ×2 and `gpt-5-mini-2025-08-07` ×1, with higher TTFT than a direct deployment (routing hop + routed model's own latency).
- Billing is per underlying model's tokens; there is no separate router price in the Azure retail feed I could find, so `pricing.json` has `model-router: null` and `compare.py` prices router calls from the *resolved* model **only if that model is priced** (unpriced → blank cost).
- Router is **supported only as an evaluation target** in Foundry cloud evaluation; it cannot be the judge, generator or simulator (Lab 3).
- Router quality/cost modes and the underlying model set are version-pinned (`2025-11-18` here); upgrading the router version changes the pool.

**Pricing** (`pricing.json`): populated from the **Azure Retail Prices API** (`serviceName eq 'Foundry Models'`, `productName eq 'Azure OpenAI GPT5'`, eastus2, Global Standard, effective 2026-03-01, fetched 2026-12-19): gpt-5.4 $2.50 in / $0.25 cached / $15.00 out per 1M; gpt-5.4-mini $0.75 / $0.075 / $4.50. Re-verify before relying on it; Data Zone, Batch, Priority and long-context SKUs are separate meters with different rates.

**Token analytics / observability pieces to know**
- Per-call `usage` (input, cached, output, reasoning) is the ground truth for cost attribution.
- Server side: Azure Monitor metrics on the resource (processed tokens, latency, requests), diagnostic logs, and Application Insights tracing via OpenTelemetry for end-to-end spans. Client-side TTFT/TBT can't be recovered from server metrics alone.

> [!info] GA vs preview
> - Streaming Responses, Global Standard deployments, model router: available; confirm router version/region in the portal (model availability varies by region and changes often).
> - Cost estimation in cloud eval runs (Lab 3) is Global Standard only.
> - Treat any `gpt-5.6-luna`/`gpt-6*` style deployment names in this subscription as lab-specific; the exam tests deployment *types* and selection logic, not these SKUs.

> [!warning] Exam traps
> - **Deployment type vs data residency**: Standard (regional) vs **Global Standard** (any Azure region processes; best quota/price) vs **Data Zone Standard** (EU/US boundary) vs **Provisioned (PTU)** (reserved throughput, predictable latency; Global/Data Zone/Regional variants). Global ≠ data-at-rest elsewhere, but *inference processing* can leave the geography.
> - Latency-critical + steady load → PTU; spiky/dev → Standard/Global Standard; offline bulk → **Batch** (≈50% cheaper, 24 h target).
> - TTFT ≠ total latency; streaming improves perceived latency, not total time.
> - `cached_tokens` are a subset of `input_tokens`; discount applies only to the cached part.
> - Reasoning tokens are billed as output and add latency; a "mini" with high effort can lose to a flagship at low effort on cost *and* latency.
> - Routing is per request: a multi-turn conversation can hop between underlying models.

## Run it

```powershell
# smoke
.venv\Scripts\python week1\02-model-compare\compare.py --reps 1 --limit 3
# full (12 prompts x 3 targets x 2 reps = 72 calls)
.venv\Scripts\python week1\02-model-compare\compare.py
# custom targets / fixed reasoning effort
.venv\Scripts\python week1\02-model-compare\compare.py --targets gpt-5.4-mini model-router --effort low
```
Output: `week1/outputs/compare-<timestamp>.csv` + summary table.

## Self-check

> [!question]- Q1. Which deployment type for a latency-sensitive production app with steady, predictable traffic?
> Provisioned throughput (PTU) — reserved capacity, predictable latency. Global Standard/Standard are pay-per-token with shared capacity and 429 exposure.

> [!question]- Q2. You need EU data processing boundary but better quota than regional Standard. Choose?
> **Data Zone Standard** (EU). Global Standard can process outside the zone.

> [!question]- Q3. How do you tell which model actually answered a model-router request?
> `response.model` in the response (and `model_costs[].model_name` attribution in cloud-eval cost estimates).

> [!question]- Q4. Why do p95 numbers from a 12-sample run mislead?
> Too few samples; p95 ≈ the max. Sequential single-flight calls also hide contention effects. Use more reps and treat it as a relative comparison.

> [!question]- Q5. Output tokens are 5× higher than visible text on a reasoning model. Where did they go and how is it billed?
> Reasoning tokens: counted in `output_tokens`, billed at output rate, and they consume `max_output_tokens`.

> [!question]- Q6. Which of these can't use model-router: evaluation target, judge model, chat app backend?
> Judge model (also generator/simulator). It is supported as an evaluation *target* and as a normal deployment for apps.

## Results

| Target | n | TTFT p50 | TTFT p95 | Total p50 | Total p95 | mean in | mean out | mean reasoning | $/req | served-by mix |
|---|---|---|---|---|---|---|---|---|---|---|
| gpt-5.4 | | | | | | | | | | |
| gpt-5.4-mini | | | | | | | | | | |
| model-router | | | | | | | | | | |

Smoke (3 prompts, 1 rep, ms): gpt-5.4 total p50 1911 · gpt-5.4-mini 950 · model-router 2630 (not representative).

## Links
- [Model router concepts](https://learn.microsoft.com/azure/foundry/openai/concepts/model-router)
- [Cloud evaluation — model targets](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/cloud-evaluation-targets)
- [Azure Retail Prices API](https://learn.microsoft.com/rest/api/cost-management/retail-prices/azure-retail-prices)
- [Reasoning models](https://learn.microsoft.com/azure/foundry/openai/how-to/reasoning)
