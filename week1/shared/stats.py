"""Pure helpers: percentiles, pricing lookup, token cost, compare-CSV summaries. No network."""

from __future__ import annotations

import csv
import json
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path


def percentile(values: Sequence[float], p: float) -> float | None:
    """Linear-interpolated percentile (numpy 'linear' method). p in [0, 100]."""
    if not 0 <= p <= 100:
        raise ValueError("p must be within [0, 100]")
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


@dataclass(frozen=True)
class Price:
    """USD per 1M tokens."""

    input_per_1m: float
    output_per_1m: float
    cached_input_per_1m: float | None = None


def cost_from_usage(
    input_tokens: int,
    output_tokens: int,
    price: Price | None,
    cached_tokens: int = 0,
) -> float | None:
    """Estimated USD cost, or None when no price is known (never guess).

    Responses API `input_tokens` already includes cached tokens, so uncached = input - cached.
    Reasoning tokens are part of `output_tokens` and billed as output.
    """
    if price is None:
        return None
    cached = min(max(cached_tokens, 0), input_tokens)
    cached_rate = price.cached_input_per_1m if price.cached_input_per_1m is not None else price.input_per_1m
    return ((input_tokens - cached) * price.input_per_1m + cached * cached_rate + output_tokens * price.output_per_1m) / 1e6


def load_pricing(path: Path) -> dict[str, Price | None]:
    """Parse pricing.json -> {model: Price | None}. Null entries stay None (unknown)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, Price | None] = {}
    for name, entry in (raw.get("models") or {}).items():
        if entry is None or entry.get("input_per_1m") is None or entry.get("output_per_1m") is None:
            out[name] = None
        else:
            out[name] = Price(entry["input_per_1m"], entry["output_per_1m"], entry.get("cached_input_per_1m"))
    return out


def lookup_price(pricing: Mapping[str, Price | None], model_name: str | None) -> Price | None:
    """Exact match, else longest key that prefixes the name (e.g. 'gpt-5.4-mini-2026-03-17')."""
    if not model_name:
        return None
    if model_name in pricing:
        return pricing[model_name]
    matches = [k for k in pricing if model_name.startswith(k)]
    return pricing[max(matches, key=len)] if matches else None


def select_prompts(prompts: Sequence[dict], limit: int | None) -> list[dict]:
    """First `limit` prompts, round-robin across categories so a small limit still spans task types."""
    if limit is None or limit >= len(prompts):
        return list(prompts)
    buckets: dict[str, list[dict]] = defaultdict(list)
    for p in prompts:
        buckets[p.get("category", "")].append(p)
    picked: list[dict] = []
    while len(picked) < limit and any(buckets.values()):
        for cat in list(buckets):
            if buckets[cat] and len(picked) < limit:
                picked.append(buckets[cat].pop(0))
    return picked


def _f(x: str) -> float | None:
    return float(x) if x not in ("", None) else None


def summarize_rows(rows: Iterable[Mapping[str, str]]) -> dict[str, dict]:
    """Per-target aggregates from compare CSV rows (values may be strings).

    Skips rows with an error, and rows whose response is `incomplete` (hit max_output_tokens,
    reasoning included): truncated outputs would understate latency/tokens. Those are counted
    in `n_incomplete` and stay in the CSV for diagnostics.
    """
    by_target: dict[str, list[Mapping[str, str]]] = defaultdict(list)
    incomplete: dict[str, int] = defaultdict(int)
    for r in rows:
        if r.get("error"):
            continue
        if r.get("status") == "incomplete":
            incomplete[r["target"]] += 1
            continue
        by_target[r["target"]].append(r)
    out: dict[str, dict] = {}
    for target, rs in by_target.items():
        ttft = [v for r in rs if (v := _f(r["ttft_ms"])) is not None]
        total = [v for r in rs if (v := _f(r["total_ms"])) is not None]
        costs = [v for r in rs if (v := _f(r.get("est_cost", ""))) is not None]
        models: dict[str, int] = defaultdict(int)
        for r in rs:
            models[r.get("response_model", "")] += 1
        out[target] = {
            "n": len(rs),
            "n_incomplete": incomplete.get(target, 0),
            "ttft_p50": percentile(ttft, 50),
            "ttft_p95": percentile(ttft, 95),
            "total_p50": percentile(total, 50),
            "total_p95": percentile(total, 95),
            "mean_input_tokens": _mean([_f(r["input_tokens"]) for r in rs]),
            "mean_output_tokens": _mean([_f(r["output_tokens"]) for r in rs]),
            "mean_reasoning_tokens": _mean([_f(r["reasoning_tokens"]) for r in rs]),
            "mean_cost": _mean(costs) if len(costs) == len(rs) else None,
            "model_mix": dict(models),
        }
    return out


def _mean(vals: Sequence[float | None]) -> float | None:
    xs = [v for v in vals if v is not None]
    return sum(xs) / len(xs) if xs else None


def load_summary_from_csv(path: Path) -> dict[str, dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return summarize_rows(csv.DictReader(fh))
