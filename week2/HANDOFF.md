# AI-103 Week 2: TradeView agent — Agent Handoff
> Generated: 2026-12-25  ·  Stack: Python 3.13, Microsoft Foundry prompt agent, TradeView (Flask) as the tool backend
> Read against: `AI-103-Prep@ff3d0e7`, `trading-dashboard@a0411d8`

## Goal
Learn AI-103 skills by growing one agent, `tradeview-analyst`, that explains chart indicators by calling TradeView's local API.
Labs 1 and 2 are done: both passed offline and against live Foundry on 2026-12-25. **Next is lab 3.**

## Start Here
Week 2 lives on the branch `feature/week2-tradeview-agent`, checked out in the `AI-103-week2` worktree. An older copy in `AI-103\week2` has a bug that gives wrong MACD values. Don't use it.

1. Read `week2/01-chart-analyst/notes.md` for the live results and what they showed.
2. Run the offline tests. Expect 7 passed.
3. Confirm with Ema that `week1/.env` is filled in, `az login` is done, and the Foundry project may be used (it bills tokens).
4. For lab 3, check the current tracing docs, then propose the design. Creating App Insights needs Ema's yes first.

To rerun labs 1 and 2, ask `Explain SPY on the daily chart with the ttp preset.`, then ask it to save a preset. Answer `n`, repeat with `y`, and check `week2/outputs/saved_presets.json` after each.

## Quick Start
```powershell
# TradeView backend, from trading-dashboard/backend with its own venv active
$env:AUTH_DISABLED="1"; $env:ENABLE_STREAM="0"; $env:FLASK_HOST="127.0.0.1"; python app.py

# Labs, from the AI-103-Prep root
.venv\Scripts\python -m pip install -r week2\requirements.txt
.venv\Scripts\python -m pytest week2\tests -q
.venv\Scripts\python week2\01-chart-analyst\run_agent.py
```
From the `AI-103-week2` worktree, which has no venv: use `..\AI-103\.venv\Scripts\python`.
macOS: use `.venv/bin/python` and `AUTH_DISABLED=1 ENABLE_STREAM=0 FLASK_HOST=127.0.0.1 python app.py`. If port 5000 is taken, set `FLASK_PORT` and `TRADEVIEW_URL`.

To open TradeView on another of your devices, run `week2\scripts\share-tradeview.ps1 start`, and `stop` when done. It uses Tailscale, needs no sign-in, and stays on across reboots until stopped.

## File Map
```
week1/shared/            config.py, clients.py  (reused, do not copy)
week2/
  HANDOFF.md
  requirements.txt       week1 requirements + requests
  01-chart-analyst/      tradeview_tools.py, agent_loop.py, run_agent.py, notes.md
  tests/                 test_chart_analyst.py  (offline)
  scripts/               share-tradeview.ps1  (start, stop, status)
  docs/                  system-map-dark.svg and its editable body
  outputs/               gitignored
```

## Environment — `week1/.env`
| Var | Required | Purpose |
|---|---|---|
| `AZURE_AI_PROJECT_ENDPOINT` | yes | Foundry project endpoint |
| `WEEK1_MODEL_DEFAULT` | no | Agent deployment name. Default `gpt-5.4-mini` |
| `WEEK1_MODEL_JUDGE` | no | Evaluation judge for lab 4. Cannot be model-router |
| `TRADEVIEW_URL` | no | Shell variable. Default `http://127.0.0.1:5000` |

## API Surface (TradeView)
| Method | Route | Key Params | Returns |
|---|---|---|---|
| GET | `/api/presets` | none | `[{name, label, desc, kind, tf, markets, indicators}]` |
| GET | `/api/chart/<symbol>` | `tf`, `preset`, `limit` | `{candles[], indicators[], stats, warnings[]}`, or 400 `{error}` |
| GET | `/api/indicators` | none | `{standard, custom, params}` |
| GET | `/api/markets` | none | `{stocks, crypto}`, each with a default symbol and watchlist |

`get_snapshot` returns `{symbol, timeframe, preset, bar_time, close, indicators, recent_signals, warnings}`, where `indicators` is `{key: {label, value}}`.

## Data Flow
```
run_agent.main() → agent_loop.ask() → Foundry responses.create()
  → function_call → agent_loop.run_tool() → approval check → tradeview_tools.*() → TradeView
  → function_call_output → Foundry → next function_call, or the final answer
```

## Key Abstractions
| Name | File | Purpose |
|---|---|---|
| `TOOLS`, `NEEDS_APPROVAL` | `01-chart-analyst/tradeview_tools.py` | Tool registry and the set that needs a yes |
| `ask()` | `01-chart-analyst/agent_loop.py` | Runs tool rounds, 5 at most |
| `DEFINITIONS` | `01-chart-analyst/run_agent.py` | Strict JSON schemas sent to Foundry |
| `load_settings()`, `get_project_client()` | `week1/shared/` | Validated config and keyless client |

## Extend — Add a Tool
1. Write the function in `tradeview_tools.py` and add it to `TOOLS`.
2. If it changes state, add it to `NEEDS_APPROVAL`.
3. Add its schema to `DEFINITIONS`. A test fails if the parameters don't match.

## Lab Backlog
| Lab | Build | Exam skill | Done when |
|---|---|---|---|
| 1 Chart analyst | Done | Function calling, conversations | Live answer cites the bar time |
| 2 Approval | Done | Tool-access control | Rejecting writes nothing and the agent says so |
| 3 Trace and filters | App Insights export, content filter | Observability, guardrails | One trace shows the tool call, latency and tokens |
| 4 Evaluation | 20–30 questions, code check plus Foundry evaluators | Fabrication, relevance, safety | Numeric-accuracy score for two models |
| 5 Indicator RAG | Index indicator docs; keyword, vector, hybrid, semantic | Retrieval, grounding | Table of hits for 15 questions |
| 6 Chart vision | Screenshot Q&A, alt text | Multimodal, image prompt injection | Reading compared with API values |
| 7 Filing extraction | Content Understanding on a public PDF | OCR, layout, fields | Fields match the source |
| 8 Reviewer agent | Second agent checks the first | Multi-agent, self-critique | It catches a planted wrong number |

Lab 5 source text: `trading-dashboard/.claude/skills/indicator-combo-builder/references/combos.md`.
Lab 4 starting point: `week1/03-cloud-eval/run_eval.py`.

## Constraints & Gotchas
- **Unknown preset**: `/api/chart` silently uses `full`. `get_snapshot` checks the name first; keep that check.
- **Unknown timeframe**: TradeView silently uses daily bars. The schema enum prevents this; keep it.
- **Latest bar**: it can still be forming during market hours, so values may change between calls. Save tool output with each evaluation answer.
- **Payload size**: never return raw `candles` to the model. The `full` preset with 300 bars is about 177 KB.
- **Signals**: BUY and SELL share one label. Read the side from the key, such as `SIG_TTP_BUY`.
- **Labels**: not unique. MACD and Mom Osc both use "Signal" and "Hist", so key indicators by `key`.
- **Bar times**: `get_snapshot` returns ISO 8601 UTC. Daily bars are stamped at exchange midnight, so for exchanges east of UTC the UTC date can be one day early.
- **Old signals**: `recent_signals` holds the last five in 300 bars, with no age. In the live run the agent gave a signal's date but not that it was seven weeks old.
- **Raw floats**: values aren't rounded, so the agent repeats numbers like `740.22998046875`.
- **No login**: labs run TradeView with auth off. Keep it on `127.0.0.1`, and share it only with the Tailscale script.
- **Approval**: function tools have no built-in approval, so the check lives in `run_tool()`. MCP tools use `require_approval`.
- **Run expiry**: Foundry runs expire after 10 minutes, including time spent waiting for approval.
- **Client-side tracing**: preview. Set `AZURE_EXPERIMENTAL_ENABLE_GENAI_TRACING=true` before instrumenting, and create the OpenAI client afterwards.
- **SDK versions**: Week 1 uses `openai>=3.74` and `azure-ai-projects>=2.12`. The `mslearn-ai-agents` samples pin `openai<3`; use a separate venv for those.
- **Semantic ranking**: Microsoft's docs disagree on whether the free search tier includes it. Check before creating a paid tier.

## Working Rules
- Ema drives the implementation. For labs 3 to 8, give the architecture, the non-obvious script and the run commands, not every file.
- Debug one step at a time and confirm each fix before the next.
- Ask before creating or deleting Azure resources, and before pushing. Both repositories are public.
- Keyless only: no API keys in code or `.env`. Use public or synthetic data.
- Check current Microsoft Learn docs before writing Foundry SDK code.

## Out of Scope
- Changes to `trading-dashboard`. An `/api/assistant` route comes later, if Ema wants it.
- Order placement or trade recommendations.
- `mslearn-ai-agents/` and `mslearn-ai-studio/`: Microsoft's lab content. Read only.

## References
- [Plan](https://claude.ai/artifact/8JLeSabXSGGNTsdpdDoy5s) (needs Ema's sign-in)
- [AI-103 study guide](https://learn.microsoft.com/en-us/credentials/certifications/resources/study-guides/ai-103)
- [Function calling](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/function-calling)
- [Client-side tracing](https://learn.microsoft.com/azure/foundry/observability/how-to/trace-agent-client-side)
