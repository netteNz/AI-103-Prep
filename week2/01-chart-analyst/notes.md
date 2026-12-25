---
tags: [ai-103, week2, agents]
skills:
  - "Function calling and conversations"
  - "Tool-access control (human approval)"
status: done
---

# Labs 1 and 2 — Chart analyst and approval

> [!abstract] Skills practised
> - Give a Foundry prompt agent function tools and run the calls yourself
> - Keep state across turns with a conversation
> - Require a person's yes before a tool changes anything

Back: [[HANDOFF]] · Map: `week2/docs/system-map-dark.svg`

## Concepts

**The model asks, your code acts.** With a function tool, Foundry returns a `function_call` item and stops. It never calls TradeView. `agent_loop.ask()` runs the function and sends back a `function_call_output` with the same `call_id`, then the model answers or asks for another tool.

**One conversation carries the state.** Messages, tool calls and tool outputs are all stored as items, and the full conversation is sent to the model on every response. That is why input tokens grew from 314 on the first call to 1,209 on the last.

**Approval lives in code.** Function tools have no approval setting, so `run_tool()` checks `NEEDS_APPROVAL` before it runs anything. A rejection goes back as an ordinary tool result, `{"error": "rejected by user"}`, so the model can report it.

> [!warning] Exam traps
> - **Who runs it**: your app runs function tools. For a remote MCP tool, Foundry makes the call.
> - **Approval**: `require_approval` is an MCP tool setting. It defaults to `always`, and also takes `never` or per-tool lists. The response then holds an `mcp_approval_request`, and you answer with an `mcp_approval_response`.
> - **Expiry**: runs expire 10 minutes after creation. That is total elapsed time, including time spent waiting for a person.
> - **Several calls at once**: one response can hold more than one `function_call`. Return all the outputs in a single `responses.create`.
> - **Portal**: it shows an agent's function tools but doesn't run them. Test with the SDK or REST.
> - **Retention**: deleting the agent version leaves the conversation. The default retention is 60 days; in standard setup you can change it.

## Run it

```powershell
..\AI-103\.venv\Scripts\python week2\01-chart-analyst\run_agent.py   # from the AI-103-week2 worktree
```

## Results

Live run 2026-12-25 with `gpt-5.4-mini`, keyless through `az login`, all three questions in one conversation.

| Run | Asked | Tool call | Answered | Outcome | in | out | Model time |
|---|---|---|---|---|---|---|---|
| 1 | Explain SPY, daily, `ttp` | `get_snapshot` | n/a | Explained the readings and cited bar time `2026-12-24T05:00:00Z` | 976 | 386 | 5.2 s |
| 2 | Save a preset | `save_preset` | `n` | "Save failed: rejected by user." No file written | 2,158 | 48 | 3.1 s |
| 3 | Save the same preset | `save_preset` | `y` | "Saved preset: spy-daily-ttp". File holds that one entry | 2,359 | 49 | 2.9 s |

Total: 6 model calls, 5,493 input and 483 output tokens. About $0.006 at the eastus2 list prices in the week 1 `pricing.json`, ignoring any cached-input discount.

- **Lab 1 passes.** All 5 decimals and 6 timestamps in the answer appear in the tool result, so nothing was made up.
- **Lab 2 passes.** The rejected save wrote nothing and the agent said so.
- **Cleanup worked.** No `tradeview-analyst` version was left in the project. The conversation stays.

This is one run per case. It shows the path works, not how often. Lab 4 measures that.

**Found while testing**
- `get_snapshot` keyed values by label, so Mom Osc overwrote the MACD signal and histogram in `full` and `momentum`. Fixed before the live run by keying on `key`.
- The agent repeats raw floats, such as `740.22998046875`. Rounding them in `get_snapshot` would read better and cost fewer tokens. Not done yet.
- It gave the date of the Nov 5 SELL signal but didn't say it was seven weeks old.

## Self-check

> [!question]- Q1. The agent returns a `function_call` and no answer. What is missing?
> The app hasn't sent the result back. Run the function, then call `responses.create` with a `function_call_output` that has the same `call_id`, in the same conversation.

> [!question]- Q2. Why not just write "ask before saving" in the instructions?
> Instructions guide the model but don't enforce anything. The check has to sit in the code that performs the write.

> [!question]- Q3. A reviewer takes 15 minutes to approve a tool call. What happens?
> The run has expired, because the 10-minute limit covers total elapsed time. For slow approvals, return a status right away and finish the action in a later turn.

> [!question]- Q4. The same tool moves to a remote MCP server. Where does approval go?
> Into `require_approval` on the MCP tool, handled through `mcp_approval_request` and `mcp_approval_response`.

## Links
- [Function calling](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/function-calling)
- [Agents, conversations and responses](https://learn.microsoft.com/azure/foundry/agents/concepts/runtime-components)
- [MCP tools and approval](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/model-context-protocol)
