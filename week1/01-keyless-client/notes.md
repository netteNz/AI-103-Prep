---
tags: [ai-103, week1, domain-1]
domain: "1 — Plan and manage an Azure AI solution (+ parts of 2)"
skills:
  - "Configure an application to connect to a Foundry project"
  - "Configure security, including managed identity, … keyless credentials, and role policies"
  - "Deploy and consume LLMs…"
  - "Tune generation behavior…"
status: todo
---

# Lab 1 — Keyless client + Responses API

> [!abstract] Skills measured
> - Configure an application to connect to a Foundry project
> - Configure security, including managed identity, … keyless credentials, and role policies
> - Deploy and consume LLMs…
> - Tune generation behavior…

Back: [[00-index]] · Next: [[02-model-compare/notes|Lab 2]]

## Concepts

**Two endpoints, one audience.** Same Entra identity and token audience. The route decides what you get:

| Route | base_url | Token scope | Gets you |
|---|---|---|---|
| Project (via `AIProjectClient.get_openai_client()`) | `<project endpoint>/openai/v1` | `https://ai.azure.com/.default` (required) | Responses/Chat **plus** project-scoped APIs: Evals, datasets, agents, connections |
| Resource, plain `openai.OpenAI` | `https://<resource>.openai.azure.com/openai/v1/` (or `<resource>.services.ai.azure.com/openai/v1/`) | `https://ai.azure.com/.default` (legacy `cognitiveservices.azure.com` still accepted) | Inference only; no project features |

- The `/openai/v1` route is the "v1 API": no `api-version` query param, use the stock `openai.OpenAI` client (not `AzureOpenAI`). `api_key` accepts a **callable** → `get_bearer_token_provider(DefaultAzureCredential(), scope)` refreshes tokens per request.
- Verified in `.venv` source: `get_openai_client()` sets `base_url = endpoint + "/openai/v1"` and a token provider with scope `https://ai.azure.com/.default`.
- Verified on Learn (2026-12-20): the v1 route on the resource says "Tokens must be issued with scope `https://ai.azure.com/.default`" ([endpoints](https://learn.microsoft.com/azure/foundry/foundry-models/concepts/endpoints#azure-openai-inference-endpoint), [v1 API code changes](https://learn.microsoft.com/azure/foundry/openai/api-version-lifecycle#code-changes)). The project route requires it ([reasoning how-to](https://learn.microsoft.com/azure/foundry/foundry-models/how-to/use-chat-reasoning#set-up-the-client)). Older samples that use `cognitiveservices.azure.com` on the resource route still work, but that audience is legacy.
- `model=` is the **deployment name**, always.
- `DefaultAzureCredential` chain locally: env → workload identity → managed identity → … → `az login`/azd/VS Code. In Azure prefer a **user-assigned MI** with `ManagedIdentityCredential(client_id=…)` (deterministic, no chain probing latency) over `DefaultAzureCredential`.

**RBAC for data-plane calls.** **Foundry User** (renamed from *Azure AI User*; role ID and permissions unchanged) at the project/account scope is the least-privilege role for inference + agents + evals. Foundry Owner / Account Owner / Project Manager are management-side. Don't use `Cognitive Services *` roles for Foundry (Learn: Usages Reader is the only exception). Caveat: Foundry User *and* Contributor both include the control-plane `listKeys` action. While local auth is on, either one can fetch a key that bypasses RBAC. See [[concepts/control-plane-vs-data-plane#The key bypass]]. Hardening (disabling key auth, scoping roles) is a separate pending topic — see [[00-index#Pending Domain 1 topic: hardening]].

**Responses API features used here**
1. `responses.create(model, input, max_output_tokens)` — `resp.output_text`, `resp.usage`.
2. `responses.parse(..., text_format=PydanticModel)` → `resp.output_parsed` (strict JSON-schema structured output; refusals surface as a refusal item instead of parsed output).
3. `reasoning={"effort": "low"|"high"}` — reasoning tokens are in `usage.output_tokens_details.reasoning_tokens`, **counted inside `output_tokens`** and billed as output. They also eat `max_output_tokens`; too small a cap yields `status="incomplete"` with empty text.
4. `previous_response_id` — server-side state (responses stored by default, `store=True`). Client doesn't resend history, but you still pay for the full prior context as input tokens (cached when eligible).
5. Usage fields: `input_tokens` **includes** `input_tokens_details.cached_tokens`.

> [!info] GA vs preview
> - Responses API on the `/openai/v1` route, `azure-ai-projects` 2.x client, `DefaultAzureCredential`, structured outputs: GA.
> - `AIProjectClient(..., allow_preview=True)` gates preview-only operations (e.g. agent-scoped OpenAI endpoint via `get_openai_client(agent_name=…)`); don't rely on those for exam answers.
> - Installed here: `azure-ai-projects` 2.12.1, `openai` 3.74.1 (lab requires `>=2.2.0`).

> [!warning] Exam traps
> - **Wrong audience** → 401 even with correct RBAC. The current answer is `https://ai.azure.com/.default` for both v1 routes. `cognitiveservices.azure.com` is legacy: it's accepted on the resource route and rejected on the project route (verified live 2026-12-20: project returns 401 "audience is incorrect (https://ai.azure.com)"). A management token (`management.azure.com`) fails on both.
> - **Endpoint types**: project endpoint (`*.services.ai.azure.com/api/projects/<p>`) ≠ resource/Foundry endpoint (`*.services.ai.azure.com`) ≠ Azure OpenAI endpoint (`*.openai.azure.com`). Hub-based projects use a different connection-string/endpoint shape.
> - Role renamed: **Azure AI User → Foundry User** (also Owner / Account Owner / Project Manager). Old names still appear in portal/docs.
> - Keyless needs a **data-plane** role. Owner/Contributor on the resource does *not* grant inference data actions, but it *can* `listKeys` and call with a key unless `disableLocalAuth=true`.
> - `max_output_tokens` includes reasoning tokens on reasoning models; `max_tokens` is not valid for them on chat completions (`max_completion_tokens`).
> - `temperature`/`top_p` are not tunable on reasoning models; use `reasoning.effort` / `text.verbosity`.

## Run it

```powershell
.venv\Scripts\python week1\01-keyless-client\responses_basics.py            # all 5 demos
.venv\Scripts\python week1\01-keyless-client\responses_basics.py --only 3 4  # subset
```

## Self-check

> [!question]- Q1. Your app uses `openai.OpenAI(base_url="https://<res>.openai.azure.com/openai/v1/")` with a bearer token provider. Which scope?
> `https://ai.azure.com/.default`, the same as the project route through `AIProjectClient.get_openai_client()`. `cognitiveservices.azure.com` still works on the resource route, but it's the legacy audience, so treat it as the distractor.

> [!question]- Q2. App on App Service calls a Foundry project with no secrets. Identity + minimum role?
> System- or user-assigned managed identity with **Foundry User** scoped to the project (or account) — not Owner/Contributor, not subscription scope.

> [!question]- Q3. Why might `responses.create(..., max_output_tokens=200)` return `status="incomplete"` and empty `output_text` on a reasoning model?
> Reasoning tokens count against `max_output_tokens`; the budget was spent before visible text was produced. Raise the cap or lower `reasoning.effort`.

> [!question]- Q4. You chain turns with `previous_response_id`. What do you save and what do you still pay for?
> You skip resending history client-side (state is server-side), but the prior context is still tokenized as input on each turn (cached-input pricing may apply).

> [!question]- Q5. `responses.parse` vs asking for JSON in the prompt?
> `parse(text_format=Model)` sends a strict JSON schema (constrained decoding), validates into the Pydantic model and exposes `output_parsed`; prompt-only JSON can drift or add prose.

> [!question]- Q6. 401 from the project endpoint although the user has Contributor on the resource group. Why?
> Contributor is control-plane: `actions: *`, `dataActions: []`. Data-plane inference with an Entra token needs a data-action role: **Foundry User** (or **Foundry Agent Consumer** for agent-only callers). Don't fall back to Cognitive Services OpenAI User, which Learn says not to use for Foundry.

## Results

Smoke run (gpt-5.4-mini, `max_output_tokens=400`): all 5 demos succeeded keyless via `az login`. Reasoning tokens low vs high on the same prompt: **7 vs 77**.

| Demo | Deployment | in | out | reasoning | Note |
|---|---|---|---|---|---|
| 1 project client | | | | | |
| 2 plain OpenAI | | | | | |
| 3 structured | | | | | |
| 4 effort low / high | | | | | |
| 5 multi-turn | | | | | |

## Links
- [Cloud evaluation setup (client)](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/cloud-evaluation)
- [Switching endpoints (v1 route, token provider)](https://learn.microsoft.com/azure/developer/ai/how-to/switching-endpoints)
- [Reasoning models](https://learn.microsoft.com/azure/foundry/openai/how-to/reasoning)
- [Navigate from classic — SDK mapping](https://learn.microsoft.com/azure/foundry/how-to/navigate-from-classic)
