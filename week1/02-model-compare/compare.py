"""Lab 2: client-side latency / token / cost comparison across deployments (incl. model-router).

Sequential on purpose: this compares quality/latency per call, it is NOT a load test.

    .venv\\Scripts\\python week1/02-model-compare/compare.py --reps 1 --limit 3
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import openai
from shared.clients import get_openai_client, get_project_client
from shared.config import OUTPUTS_DIR, load_settings
from shared.stats import (
    cost_from_usage,
    load_pricing,
    lookup_price,
    select_prompts,
    summarize_rows,
)

HERE = Path(__file__).resolve().parent
INSTRUCTIONS = "You are a concise, accurate assistant. Answer directly without preamble."


@dataclass
class Row:
    target: str
    category: str
    prompt_id: str
    rep: int
    ttft_ms: float | str = ""
    total_ms: float | str = ""
    input_tokens: int | str = ""
    output_tokens: int | str = ""
    reasoning_tokens: int | str = ""
    cached_tokens: int | str = ""
    response_model: str = ""  # for model-router: the underlying model that served the call
    est_cost: float | str = ""
    status: str = ""
    error: str = ""


def call_streaming(client, target: str, query: str, max_out: int, effort: str | None):
    """One streamed Responses call. TTFT = first output_text delta (wall clock, perf_counter)."""
    kwargs: dict = {"model": target, "instructions": INSTRUCTIONS, "input": query, "max_output_tokens": max_out}
    if effort:
        kwargs["reasoning"] = {"effort": effort}
    start = time.perf_counter()
    ttft: float | None = None
    final = None
    stream = client.responses.create(stream=True, **kwargs)
    for ev in stream:
        if ev.type == "response.output_text.delta" and ttft is None:
            ttft = (time.perf_counter() - start) * 1000
        elif ev.type in ("response.completed", "response.incomplete"):
            final = ev.response
        elif ev.type in ("response.failed", "error"):
            raise RuntimeError(f"stream {ev.type}: {getattr(ev, 'message', None) or ev}")
    total = (time.perf_counter() - start) * 1000
    if final is None:  # stream closed without a terminal event: record as a failed call, don't crash the run
        raise RuntimeError("stream ended without response.completed/response.incomplete")
    return final, ttft, total


def fmt(x: float | None, nd: int = 0) -> str:
    return "-" if x is None else f"{x:,.{nd}f}"


def print_summary(rows: list[Row]) -> None:
    summary = summarize_rows([{k: str(v) for k, v in asdict(r).items()} for r in rows])
    print("\n=== Summary (client-side wall clock, sequential) ===")
    hdr = f"{'target':<16}{'n':>3} {'ttft p50':>9}{'ttft p95':>9} {'tot p50':>9}{'tot p95':>9} {'in':>7}{'out':>7}{'reas':>7} {'$/req':>10}"
    print(hdr)
    for t, s in summary.items():
        print(
            f"{t:<16}{s['n']:>3} {fmt(s['ttft_p50']):>9}{fmt(s['ttft_p95']):>9} {fmt(s['total_p50']):>9}"
            f"{fmt(s['total_p95']):>9} {fmt(s['mean_input_tokens']):>7}{fmt(s['mean_output_tokens']):>7}"
            f"{fmt(s['mean_reasoning_tokens']):>7} {fmt(s['mean_cost'], 6):>10}"
        )
        if s["n_incomplete"]:
            print(f"   excluded {s['n_incomplete']} incomplete (truncated) response(s); raise --max-output-tokens")
        if len(s["model_mix"]) > 1 or t == "model-router":
            print(f"   served-by mix: {dict(Counter(s['model_mix']))}")
    errs = [r for r in rows if r.error]
    if errs:
        print(f"\n{len(errs)} call(s) failed; first: {errs[0].target}/{errs[0].prompt_id}: {errs[0].error[:200]}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--targets", nargs="+", help="deployment names (default: flagship, default, router from settings)")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--limit", type=int, help="use only N prompts (round-robin across categories)")
    ap.add_argument("--max-output-tokens", type=int, default=2000)
    ap.add_argument("--effort", choices=["low", "medium", "high"], help="reasoning.effort for all targets (default: service default)")
    args = ap.parse_args()

    settings = load_settings()
    targets = args.targets or [settings.model_flagship, settings.model_default, settings.model_router]
    prompts = select_prompts([json.loads(line) for line in (HERE / "prompts.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()], args.limit)
    pricing = load_pricing(HERE / "pricing.json")
    client = get_openai_client(settings, get_project_client(settings))

    total_calls = len(targets) * len(prompts) * args.reps
    print(f"{len(targets)} targets x {len(prompts)} prompts x {args.reps} reps = {total_calls} calls")
    rows: list[Row] = []
    for target in targets:
        for p in prompts:
            for rep in range(1, args.reps + 1):
                row = Row(target=target, category=p["category"], prompt_id=p["id"], rep=rep)
                try:
                    resp, ttft, total = call_streaming(client, target, p["query"], args.max_output_tokens, args.effort)
                    row.ttft_ms, row.total_ms = round(ttft, 1) if ttft is not None else "", round(total, 1)
                    row.status = resp.status or ""
                    row.response_model = resp.model or ""
                    if resp.usage:
                        u = resp.usage
                        cached = u.input_tokens_details.cached_tokens if u.input_tokens_details else 0
                        row.input_tokens, row.output_tokens = u.input_tokens, u.output_tokens
                        row.reasoning_tokens = u.output_tokens_details.reasoning_tokens if u.output_tokens_details else 0
                        row.cached_tokens = cached
                        # Price by deployment name first; router (null) falls back to the resolved model.
                        price = lookup_price(pricing, target) or lookup_price(pricing, resp.model)
                        cost = cost_from_usage(u.input_tokens, u.output_tokens, price, cached)
                        row.est_cost = round(cost, 8) if cost is not None else ""
                except (openai.APIError, RuntimeError) as e:  # keep going; record the failure
                    row.error = f"{type(e).__name__}: {e}"
                rows.append(row)
                print(f"  {target:<16} {p['id']:<6} rep{rep} ttft={row.ttft_ms} total={row.total_ms} model={row.response_model} {row.error[:80]}")

    OUTPUTS_DIR.mkdir(exist_ok=True)
    out = OUTPUTS_DIR / f"compare-{datetime.now():%Y%m%d-%H%M%S}.csv"
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[f.name for f in fields(Row)])
        w.writeheader()
        w.writerows(asdict(r) for r in rows)
    print(f"\nWrote {out}")
    print_summary(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
