---
tags: [ai-103, week1, index]
status: in-progress
---

# Week 1 — Foundry foundations

Scope: skip portal-intro labs (already known); focus on what's new/GA plus AI-103 **Domain 1 (Plan & manage, 25–30%)** and the evaluation/RAI parts of Domain 2. Reuses an existing Foundry project in East US 2, keyless only (`DefaultAzureCredential`, **Foundry User** role). No provisioning.

## Domain map

| Study-guide skill | Lab |
|---|---|
| Configure an application to connect to a Foundry project | [[01-keyless-client/notes]] |
| Configure security: managed identity, keyless credentials, role policies | [[01-keyless-client/notes]] |
| Deploy and consume LLMs; tune generation behavior | [[01-keyless-client/notes]] |
| Choose an appropriate model for each task | [[02-model-compare/notes]] |
| Observability: token analytics, latency breakdowns | [[02-model-compare/notes]] |
| Orchestrate multiple models (model router) | [[02-model-compare/notes]], [[03-cloud-eval/notes]] |
| Evaluate models/apps: fabrications, relevance, quality, safety | [[03-cloud-eval/notes]] |
| Responsible AI instrumentation, safety evaluations | [[03-cloud-eval/notes]] |
| Monitor model performance | [[03-cloud-eval/notes]], [[02-model-compare/notes]] |

## Concepts

- [[concepts/control-plane-vs-data-plane|Control plane vs data plane]]: endpoints, role halves, the key bypass, `disableLocalAuth`

## Progress

- [ ] Lab 1 — run `responses_basics.py`, fill Results (smoke run done by builder)
- [ ] Lab 2 — full `compare.py` run, fill Results (3-prompt smoke done)
- [ ] Lab 3 — `run_eval.py` live run, fill Results (only `--help`/`--dry-run` verified)
- [ ] Re-attempt every Self-check without looking
- [ ] Review GA-vs-preview callouts before the exam

## Pending Domain 1 topic: hardening
On hold by decision (no changes made): set `disableLocalAuth` on the Foundry resource to force Entra-only access, and clean up role assignments (remove any subscription-scope grants, keep **Foundry User** at project/RG scope). Study points: key auth vs Entra, what breaks when local auth is disabled (key-based SDK paths, some tooling), data-plane vs control-plane roles, managed identity for the *project* when using BYO storage / network isolation.

## Layout
`shared/` (config, clients, stats) · `01-keyless-client/` · `02-model-compare/` · `03-cloud-eval/` · `tests/` · `outputs/` (gitignored). Setup: copy `.env.example` → `.env`; `uv pip install --python .venv\Scripts\python.exe -r week1/requirements.txt`; `ruff check week1`; `pytest week1/tests`.
