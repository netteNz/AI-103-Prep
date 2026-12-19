import json

import pytest
from shared.stats import (
    Price,
    cost_from_usage,
    load_pricing,
    lookup_price,
    percentile,
    select_prompts,
    summarize_rows,
)


def test_percentile_basic():
    assert percentile([], 50) is None
    assert percentile([5], 95) == 5
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([10, 20, 30, 40, 50], 95) == pytest.approx(48.0)
    with pytest.raises(ValueError):
        percentile([1], 101)


def test_cost_none_when_price_unknown():
    assert cost_from_usage(1000, 1000, None) is None


def test_cost_with_cache():
    p = Price(input_per_1m=2.0, output_per_1m=10.0, cached_input_per_1m=0.5)
    # 800 uncached*2 + 200 cached*0.5 + 100 out*10 = 1600 + 100 + 1000 = 2700 per 1e6
    assert cost_from_usage(1000, 100, p, cached_tokens=200) == pytest.approx(2700 / 1e6)


def test_cost_cached_falls_back_to_input_rate():
    p = Price(1.0, 2.0)
    assert cost_from_usage(1000, 0, p, cached_tokens=500) == pytest.approx(1000 / 1e6)


def test_load_pricing_and_lookup(tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"models": {
        "gpt-x": {"input_per_1m": 1, "output_per_1m": 2},
        "gpt-x-mini": {"input_per_1m": 0.1, "output_per_1m": 0.2, "cached_input_per_1m": 0.01},
        "router": None,
    }}))
    pr = load_pricing(f)
    assert pr["router"] is None
    assert lookup_price(pr, "gpt-x-mini-2026-01-01").input_per_1m == 0.1  # longest prefix wins
    assert lookup_price(pr, "gpt-x-2026-01-01").input_per_1m == 1
    assert lookup_price(pr, "router") is None
    assert lookup_price(pr, "unknown") is None
    assert lookup_price(pr, None) is None


def test_select_prompts_round_robin():
    ps = [{"id": i, "category": c} for i, c in enumerate(["a", "a", "b", "b", "c"])]
    assert [p["id"] for p in select_prompts(ps, 3)] == [0, 2, 4]
    assert len(select_prompts(ps, None)) == 5
    assert len(select_prompts(ps, 99)) == 5


def test_summarize_rows_skips_errors_and_blank_cost():
    base = {"ttft_ms": "100", "total_ms": "200", "input_tokens": "10", "output_tokens": "20",
            "reasoning_tokens": "5", "response_model": "m", "est_cost": "0.001", "error": ""}
    rows = [
        {**base, "target": "t"},
        {**base, "target": "t", "ttft_ms": "300", "total_ms": "400", "est_cost": "0.003"},
        {**base, "target": "t", "error": "boom"},
        {**base, "target": "u", "est_cost": ""},
    ]
    s = summarize_rows(rows)
    assert s["t"]["n"] == 2
    assert s["t"]["total_p50"] == 300
    assert s["t"]["mean_cost"] == pytest.approx(0.002)
    assert s["u"]["mean_cost"] is None


def test_summarize_rows_excludes_incomplete():
    base = {"target": "t", "ttft_ms": "100", "total_ms": "200", "input_tokens": "10", "output_tokens": "20",
            "reasoning_tokens": "5", "response_model": "m", "est_cost": "0.001", "error": ""}
    rows = [{**base, "status": "completed"}, {**base, "status": "incomplete", "total_ms": "9999"}]
    s = summarize_rows(rows)
    assert s["t"]["n"] == 1
    assert s["t"]["n_incomplete"] == 1
    assert s["t"]["total_p95"] == 200
