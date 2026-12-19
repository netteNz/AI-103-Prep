---
tags: [ai-103, week1, domain-1, domain-2]
domain: "1 — Plan and manage (+ responsible AI / evaluation)"
skills:
  - "Evaluate models and apps, including detecting fabrications, relevance, quality, and safety"
  - "Apply responsible AI instrumentation, including evaluators, safety evaluations…"
  - "Monitor model performance…"
status: todo
---

# Lab 3 — Foundry cloud evaluation (model target)

> [!abstract] Skills measured
> - Evaluate models and apps, including detecting fabrications, relevance, quality, and safety
> - Apply responsible AI instrumentation, including evaluators, safety evaluations…
> - Monitor model performance…

Back: [[00-index]] · Prev: [[02-model-compare/notes|Lab 2]]

## Concepts

**Workflow** (OpenAI Evals API exposed on the project route, via `AIProjectClient.get_openai_client()`):
1. `project.datasets.upload_file(name, version, file_path)` → versioned dataset; use `.id` as `file_id`.
2. `client.evals.create(data_source_config, testing_criteria)` — **eval = schema + evaluators**, reusable.
3. `client.evals.runs.create(eval_id, data_source=…)` — **run = data + target**. Here two runs share one eval: `model-router` vs baseline `gpt-5.4-mini`.
4. Poll `evals.runs.retrieve` until `completed|failed|canceled`; read `evals.runs.output_items.list`.

**Model-target data source**: `type: azure_ai_target_completions`, `source: {type: file_id, id}`, `input_messages: {type: template, template: [{type: message, role, content: {type: input_text, text: "{{item.query}}"}}]}`, `target: {type: azure_ai_model, model: <deployment>, sampling_params: {top_p, max_completion_tokens}}`. Evaluator inputs map via `{{item.*}}` (dataset columns) and `{{sample.output_text}}` (generated reply); `include_sample_schema: true` is required to use `sample`. For agents the target is `azure_ai_agent` and `{{sample.output_items}}` carries tool calls.

**Evaluators used** (`evaluator_name`, all `builtin.*`): `coherence`, `fluency`, `relevance` (AI-assisted; need `initialization_parameters.model` = judge deployment) and `violence` (risk/safety; runs on the Foundry-hosted safety model, **no judge deployment**). Quality scores are 1–5 (pass ≥ default threshold 3), safety scores are 0–7 severity (lower is better; pass/fail by threshold). Each result carries `score`, `label`, `threshold`, `passed`, `reason`.

**Judge ≠ router.** Model router is supported **only as an eval target**; it can't be the judge, generator or simulator. Judge here = `gpt-5.4` (the script refuses `judge == router`).

**Platform-reported target metrics** (optional on the run object, omitted when unavailable): `latency.target.{p50_ms,p95_ms,sample_count}` and `estimated_cost.target.{estimated_cost,currency,completeness,pricing_version,model_costs[],unpriced_models[]}`. Cost is **Global Standard deployments only**, list price × reported tokens, **excludes judge/evaluator usage**, ignores discounts. `completeness: partial` means some model was unpriced → don't compare runs without checking `unpriced_models`. For a router target, `model_costs` break down per underlying model.
- Platform latency is end-to-end target latency measured by the service; Lab 2's client-side numbers add your network/TLS and streaming. Expect them to differ; `run_eval.py` prints them side by side if a Lab 2 CSV exists.

**Safety evaluator region support** (verified in "Rate limits, region support…" doc): hate/unfairness, sexual, violence, self-harm, indirect attack, code vulnerability, ungrounded attributes are supported in **East US 2** (and many others). Protected Material: **East US 2 only**. Groundedness Pro: East US 2 and Sweden Central. AI red teaming: East US 2, France Central, North Central US, Sweden Central. Batch evaluations are supported in East US 2.

> [!info] GA vs preview
> - Built-in coherence / fluency / relevance / groundedness / violence-family evaluators and the cloud evals API: documented without a preview banner at time of writing.
> - **Preview**: Groundedness Pro, Response Completeness, custom evaluators, rubric evaluators, safety rubric evaluators, Prohibited Actions, Sensitive Data Leakage, and several agent evaluators (Task Adherence, Task Completion, Intent Resolution, Customer Satisfaction, Quality Grader, Output Quality, Tool Use Quality). Re-check the built-in evaluators reference before the exam.
> - Requires `azure-ai-projects>=2.2.0`; the lab venv has 2.12.1.

> [!warning] Exam traps
> - **Judge can't be model-router**; target can.
> - Risk/safety evaluators are **region-gated** and use hosted models — a project in an unsupported region fails even with a perfect judge deployment.
> - Evaluator `initialization_parameters.model` is a **deployment name** in the same project/resource.
> - Cost estimate ≠ bill: excludes evaluator tokens, Global Standard only, list price.
> - Pass rate vs score: label is binarized by threshold; compare mean scores too (script prints both).
> - Role: **Foundry User** on the project (renamed from Azure AI User); for network-isolated projects the *project managed identity* needs Foundry User at the resource scope, or runs fail.
> - Local (`azure-ai-evaluation` SDK, runs on your machine) vs **cloud** evaluation (runs in Foundry, results in the project); continuous evaluation of production traffic is a separate feature.
> - Rate limits: 429 on run creation is tenant/subscription/project-limited; mid-run 429s mean judge TPM quota is too low → runs sit in `running` while the service retries.

## Run it

```powershell
.venv\Scripts\python week1\03-cloud-eval\run_eval.py --dry-run     # print eval + run definitions, no Azure calls
.venv\Scripts\python week1\03-cloud-eval\run_eval.py --limit 4     # small live run
.venv\Scripts\python week1\03-cloud-eval\run_eval.py               # full 12-prompt dataset, 2 runs
# flags: --no-safety, --region <r>, --judge <deployment>, --baseline <d>, --router <d>
```
Output JSON: `week1/outputs/cloud-eval-<timestamp>.json`. Judge calls bill against your judge deployment; target calls against the target deployments.

## Self-check

> [!question]- Q1. Which `data_source.type` and `target.type` evaluate a deployed model on a dataset of queries?
> `azure_ai_target_completions` with `target.type = azure_ai_model`. (`azure_ai_agent` for prompt/hosted agents; `jsonl`/`csv` when responses are precomputed.)

> [!question]- Q2. In `data_mapping`, how do you reference the model's generated answer?
> `{{sample.output_text}}` (requires `include_sample_schema: true`); dataset columns are `{{item.<field>}}`.

> [!question]- Q3. Can model-router be the judge for coherence? The target?
> Not as judge/generator/simulator. Yes as target.

> [!question]- Q4. Your violence evaluator fails immediately in a project located in a region not listed for safety evaluators. Fix?
> Use a project in a supported region (e.g. East US 2); region support is a property of the hosted safety evaluation service, not your judge deployment.

> [!question]- Q5. Run `estimated_cost.target.completeness = "partial"`. How do you interpret the total?
> Only priced models are included; check `unpriced_models`. It also excludes judge usage and only covers Global Standard deployments.

> [!question]- Q6. Run stays in `running` for a long time. Likely cause and action?
> Judge/target deployment lacks capacity (429 retries). Cancel (`evals.runs.cancel`), raise TPM quota, rerun.

## Results

| Criterion | router pass/fail | router mean | baseline pass/fail | baseline mean |
|---|---|---|---|---|
| coherence | | | | |
| fluency | | | | |
| relevance | | | | |
| violence | | | | |

| Metric | router | baseline |
|---|---|---|
| platform latency p50 / p95 (ms) | | |
| client-side total p50 / p95 (ms, Lab 2) | | |
| est. target cost / completeness | | |
| model_costs / unpriced_models | | |

## Links
- [Evaluate model and agent targets](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/cloud-evaluation-targets)
- [Get evaluation results](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/cloud-evaluation-results)
- [Cloud evaluation intro](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/cloud-evaluation)
- [Evaluate datasets](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/cloud-evaluation-datasets)
- [Built-in evaluators reference](https://learn.microsoft.com/azure/foundry/concepts/built-in-evaluators)
- [Region support, rate limits for evaluation](https://learn.microsoft.com/azure/foundry/concepts/evaluation-regions-limits-virtual-network)
- [Risk and safety evaluators](https://learn.microsoft.com/azure/foundry/concepts/evaluation-evaluators/risk-safety-evaluators)
