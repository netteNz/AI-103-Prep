---
tags: [ai-103, week1, domain-1, concept]
domain: "1 — Plan and manage an Azure AI solution"
skills:
  - "Configure security, including managed identity, … keyless credentials, and role policies"
status: todo
---

# Control plane vs data plane

> [!abstract] Why this matters
> Every Azure auth question ("why 401?", "which role?", "does the lock protect it?") reduces to one question: **which plane is this request on?** Different endpoint, different token audience, different half of the role definition, different enforcement stack.

Back: [[00-index]] · Related: [[01-keyless-client/notes|Lab 1]] · [[00-index#Pending Domain 1 topic: hardening|Hardening]]

## The two planes

| | Control plane (management) | Data plane (use the thing) |
|---|---|---|
| Endpoint | `https://management.azure.com` (ARM), always | Per-instance: `<res>.services.ai.azure.com`, `<res>.openai.azure.com`, `<res>.services.ai.azure.com/api/projects/<p>` |
| Entra token audience | `https://management.azure.com` | `https://ai.azure.com` (Foundry / v1 OpenAI route) |
| Other credential | none, ARM is Entra-only | **API key** (`api-key` header), unless `disableLocalAuth=true` |
| Role half evaluated | `actions` / `notActions` | `dataActions` / `notDataActions` |
| RBAC enforcement | ARM checks `actions` before forwarding to the resource provider | the service's own endpoint checks `dataActions` on Entra tokens (keys skip this check) |
| Other ARM features | **Azure Policy**, **resource locks**, **Activity Log** | not applied by default. Policy only via RP modes (preview) |
| Audit | Activity Log (free, automatic) | Resource logs via **diagnostic settings** → Log Analytics (opt-in, paid ingestion) |
| Network controls | ARM is public (Private Link for ARM management is a separate feature) | Firewall / `publicNetworkAccess` / private endpoints on the resource |
| Availability | ARM outage = can't change resources | **keeps working** during an ARM outage |

Source: [Azure control plane and data plane](https://learn.microsoft.com/azure/azure-resource-manager/management/control-plane-and-data-plane). ARM applies RBAC, Policy, locks and Activity Log. "A lock that prevents users from deleting a database doesn't prevent users from deleting data through queries."

```mermaid
flowchart LR
  subgraph CP[Control plane]
    A[az / Bicep / portal] -->|token aud=management.azure.com| ARM[management.azure.com<br/>RBAC actions · Policy · Locks · Activity Log]
    ARM --> RP[Microsoft.CognitiveServices RP]
  end
  subgraph DP[Data plane]
    C[SDK / app] -->|token aud=ai.azure.com<br/>or api-key header| EP[res.services.ai.azure.com<br/>RBAC dataActions · network ACLs]
    EP --> M[model deployment / agents / evals]
  end
  RP -. creates / configures .-> EP
```

## Role anatomy: the two halves are independent

Live definitions (`az role definition list --name "<role>"`, 2026-12-20, trimmed):

| Role | `actions` (control) | `dataActions` (data) |
|---|---|---|
| **Contributor** | `*`, minus `Microsoft.Authorization/*/Write\|Delete` and a few others | **none** |
| **Foundry User** | `CognitiveServices/*/read`, **`accounts/listkeys/action`**, **`projects/connections/listsecrets/action`**, `Resources/deployments/*`, metrics/diag reads | `Microsoft.CognitiveServices/*` |
| Cognitive Services OpenAI User (legacy, don't use for Foundry) | `CognitiveServices/*/read` | OpenAI-only: chat/completions, responses, embeddings, assistants… |

What follows from those two halves:
- **Contributor can deploy models but can't call them with Entra.** `actions: *` covers `accounts/deployments/write`. `dataActions: []` means a bearer token from a Contributor gets rejected at the data plane. Learn: "Users with the Contributor role can deploy models in Foundry" ([rbac-foundry](https://learn.microsoft.com/azure/foundry/concepts/rbac-foundry#notes-and-limitations)).
- **Contributor *can* still call them, with a key.** `actions: *` also covers `accounts/listKeys/action`, a POST to ARM that returns the account key. The key is a credential the data plane accepts without consulting RBAC at all.
- **Foundry User can list keys too.** Its definition grants `listkeys` and `connections/listsecrets` explicitly. So while local auth is on, "least-privilege data-plane role" still means "can obtain a bearer-equivalent shared secret".

## The key bypass

```
Contributor / Foundry User
   │ POST management.azure.com/.../accounts/<res>/listKeys     ← control-plane action, logged in Activity Log
   ▼
 key1/key2 (long-lived, account-wide, not tied to any principal)
   │ api-key: <key>
   ▼
 data plane ── no RBAC check, no oid, no per-user audit ──▶ every deployment, every project on the account
```

**Only one setting makes RBAC the sole gate:** `disableLocalAuth=true` on the account. You can set it in Bicep (`properties.disableLocalAuth`) or with `Set-AzCognitiveServicesAccount -DisableLocalAuth $true`. At scale, enforce it with the built-in policy *"Azure AI Services resources should have key access disabled (disable local authentication)"* ([disable-local-auth](https://learn.microsoft.com/azure/ai-services/disable-local-auth)).

> [!warning] Propagation
> The control-plane flag flips immediately, but the data-plane gateway can keep **accepting old keys for minutes to several hours** while its cache refreshes. To verify, send a request with the old key and expect a 401 ([verify status](https://learn.microsoft.com/azure/ai-services/disable-local-auth#verify-local-authentication-status)). Don't count on an instant cutoff during incident response.

Partial mitigations, and why they aren't the answer:
- **ReadOnly lock:** locks block *all* ARM POSTs, so `listKeys` fails ([lock considerations](https://learn.microsoft.com/azure/azure-resource-manager/management/lock-resources#considerations-before-applying-your-locks); documented for storage, and the same ARM mechanism applies here). It also blocks deployments, config changes and role assignments on that scope. And anyone who already holds a key keeps using it.
- **Custom role without `listKeys`:** this closes the retrieval path for that principal, but keys that already leaked keep working.
- **Key rotation:** limits the exposure window. It doesn't remove the class of credential.

## Foundry operation → plane map

| Operation | Plane | Gate |
|---|---|---|
| Create Foundry account / project | Control | `accounts/write`, `accounts/projects/write` |
| Create / update a model deployment | Control | `accounts/deployments/write` (Contributor, Foundry Account Owner / Owner) |
| Set `disableLocalAuth`, network rules, CMK | Control | `accounts/write`, plus Policy can deny |
| `listKeys`, regenerate key | Control (POST action) | `accounts/listKeys/action`. **Blocked by ReadOnly lock** |
| Read connection secrets | Control (POST action) | `projects/connections/listsecrets/action` |
| Quota view / usages | Control | subscription-scope `Cognitive Services Usages Reader` |
| `responses.create`, chat, embeddings | **Data** | dataAction, or key if local auth on |
| Create agent, run eval, upload file/dataset | **Data** | dataAction (Foundry User) |
| TPM/RPM enforcement (429s) | Data (enforced) | the limit is *configured* on the control plane (deployment capacity) |

Note Learn's edge case: principals with `accounts/AIServices/agents/write` can invoke model deployments through the project Responses endpoint, even for requests that don't reference an agent ([rbac-foundry notes](https://learn.microsoft.com/azure/foundry/concepts/rbac-foundry#notes-and-limitations)).

## Diagnosing by plane

| Symptom | Plane | Missing |
|---|---|---|
| `AuthorizationFailed … does not have authorization to perform action 'Microsoft.CognitiveServices/…/write' over scope …` | Control (ARM) | an `actions` permission at that scope |
| 401 from `*.services.ai.azure.com` with a valid Entra token | Data | a `dataActions` role, **or** wrong token audience ([troubleshoot 401](https://learn.microsoft.com/azure/foundry/openai/how-to/troubleshoot-errors)) |
| 401 with an `api-key` after hardening | Data | nothing. Local auth is off, as intended |
| Deployment succeeded but app gets 401 | both | you have Contributor (control) and no Foundry User (data) |
| `ScopeLocked` on a POST that "only reads" | Control | a ReadOnly lock is blocking `listKeys` or another action |

## Exam traps

> [!warning] Exam traps
> - "Assign **Contributor** so the app can call the model" is wrong. That's control plane only, with empty `dataActions`. Answer: **Foundry User** at project or account scope (or **Foundry Agent Consumer** if it only invokes agents).
> - "A **ReadOnly lock** protects the data" is wrong. Locks are ARM-only. They do break `listKeys` as a side effect.
> - "**Azure Policy** blocks the API call" is wrong by default. Policy evaluates ARM writes such as the `disableLocalAuth` property, not inference requests.
> - "Remove the user's role → access revoked immediately" is wrong if they have a key. Keys aren't bound to a principal. Rotate the keys, or set `disableLocalAuth`.
> - "**Activity Log** shows who called the model" is wrong. It shows `listKeys` and config changes. Per-request data-plane audit needs diagnostic settings.
> - **Global Administrator** (an Entra role) grants neither plane on Azure resources by default. It's a third plane (directory).

## Self-check

> [!question]- Q1. A developer has Contributor on the RG and gets 401 calling `responses.create` with `DefaultAzureCredential`. They then succeed with `AzureKeyCredential`. Explain both results.
> Contributor has no `dataActions`, so the Entra token fails at the data plane. Contributor's `actions: *` includes `listKeys`, so they fetched the key over ARM, and the data plane accepts keys without RBAC. Fix: give them Foundry User and set `disableLocalAuth=true`.

> [!question]- Q2. You set `disableLocalAuth=true` during an incident. Ten minutes later a leaked key still works. Bug?
> No. The gateway caches config, and propagation can take up to several hours. Also regenerate both keys, and verify by expecting a 401 with the old key.

> [!question]- Q3. Which single control stops *every* principal, including Owners, from using keys on all AI Services accounts in a subscription, including future ones?
> No single control does both. Assign two policies at subscription or management-group scope:
> - **New and updated accounts:** *"Azure AI Services resources should have key access disabled"* with **Deny** (it supports Audit, Deny and Disabled only). Deny blocks noncompliant ARM creates and updates. It doesn't change accounts that already exist, and it doesn't invalidate keys already issued.
> - **Existing accounts:** a remediation policy plus a remediation task: *"Configure Azure AI Services resources to disable local key access"* (DeployIfNotExists) or *"Configure Cognitive Services accounts to disable local authentication methods"* (Modify). The task sets `disableLocalAuth=true`. Then wait for gateway propagation, and rotate keys if any leaked ([policy reference](https://learn.microsoft.com/azure/ai-services/policy-reference)).
>
> RBAC can't stop an Owner, but an Owner at that scope can create a policy exemption. An exemption needs `exempt/Action` on the assignment itself ([exemption permissions](https://learn.microsoft.com/azure/governance/policy/concepts/exemption-structure#required-permissions)). Assigning at management-group scope keeps it out of reach of subscription-only Owners.

> [!question]- Q4. Where do you look to find out whether someone retrieved the account keys last week, and where to find who sent a specific prompt?
> Activity Log for `listKeys` (control plane, recorded automatically). Diagnostic settings → Log Analytics resource logs for request-level data (data plane, only if it was configured beforehand).

> [!question]- Q5. ARM is having a regional outage. Does your production chat app on keyless Foundry keep working?
> Yes. Data-plane endpoints are independent of `management.azure.com`, and Entra token issuance is separate from ARM. You can't deploy, scale or reconfigure until ARM recovers.

> [!question]- Q6. Why does the plan give the CI identity **Foundry User** at resource scope and not Contributor?
> CI only calls the data plane (evals, inference). Contributor would add the ability to redeploy or delete the account and to list keys, and it still wouldn't grant the dataActions CI actually needs.

## Lab hook
In the lab RG, once Phase 1 is done (not on the shared week-1 RG, whose other deployments may rely on keys):
1. As the lab user, `az cognitiveservices account keys list` should succeed (Contributor). That's the bypass, demonstrated.
2. Set `disableLocalAuth: true` in Bicep and redeploy. Retry a key-based call until it returns 401, and note the time it took.
3. Check that the `listKeys` call from step 1 appears in the Activity Log.

## Links
- [Control plane and data plane](https://learn.microsoft.com/azure/azure-resource-manager/management/control-plane-and-data-plane)
- [RBAC for Foundry](https://learn.microsoft.com/azure/foundry/concepts/rbac-foundry)
- [Disable local authentication](https://learn.microsoft.com/azure/ai-services/disable-local-auth)
- [Resource locks: considerations](https://learn.microsoft.com/azure/azure-resource-manager/management/lock-resources#considerations-before-applying-your-locks)
- [Troubleshoot HTTP errors](https://learn.microsoft.com/azure/foundry/openai/how-to/troubleshoot-errors)
