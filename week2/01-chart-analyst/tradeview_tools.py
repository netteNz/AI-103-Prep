"""TradeView as agent tools. Needs its backend running locally with AUTH_DISABLED=1."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import requests

BASE = os.getenv("TRADEVIEW_URL", "http://127.0.0.1:5000")
SAVED = Path(__file__).resolve().parents[1] / "outputs" / "saved_presets.json"


def _get(path: str, **params):
    r = requests.get(f"{BASE}{path}", params=params, timeout=30)
    if not r.ok:
        try:
            detail = r.json()["error"]  # TradeView explains failures in this field
        except (ValueError, KeyError, TypeError):
            detail = r.text[:200]
        raise RuntimeError(f"TradeView {r.status_code}: {detail}")
    return r.json()


def list_presets() -> list[dict]:
    return [{k: p[k] for k in ("name", "label", "desc", "tf")} for p in _get("/api/presets")]


def _require_preset(name: str) -> None:
    # /api/chart silently falls back to "full" for an unknown preset.
    names = [p["name"] for p in list_presets()]
    if name not in names:
        raise ValueError(f"unknown preset {name!r}; use one of {names}")


def _iso(ts: int) -> str:
    # Converted here because models are unreliable at turning epoch seconds into dates.
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_snapshot(symbol: str, timeframe: str, preset: str) -> dict:
    """Latest bar and last five signals only: 300 full bars would swamp the context window."""
    _require_preset(preset)
    d = _get(f"/api/chart/{symbol.upper()}", tf=timeframe, preset=preset, limit=300)
    bars, meta = d["candles"], d["indicators"]
    if not bars:  # TradeView can answer 200 with no bars when every row from the provider is blank
        raise ValueError(f"no bars for {symbol.upper()} at {timeframe}")
    last = bars[-1]
    signals = [
        {"time": b["time"], "signal": m["key"]}
        for m in meta
        if m["type"] == "scatter"
        for b in bars
        if b.get(m["key"]) is not None
    ]
    return {
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "preset": preset,
        "bar_time": _iso(last["time"]),
        "close": last["close"],
        # Keys are unique, labels are not: MACD and Mom Osc both have a "Signal" and a "Hist".
        # The label stays because it carries what the key lacks, such as the 20 in "VWAP (20)".
        "indicators": {
            m["key"]: {"label": m["label"], "value": last.get(m["key"])}
            for m in meta
            if m["type"] != "scatter"
        },
        "recent_signals": [
            {**s, "time": _iso(s["time"])} for s in sorted(signals, key=lambda s: s["time"])[-5:]
        ],
        "warnings": d["warnings"],
    }


def save_preset(name: str, base_preset: str, note: str) -> dict:
    _require_preset(base_preset)
    SAVED.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(SAVED.read_text(encoding="utf-8")) if SAVED.exists() else {}
    data[name] = {"base": base_preset, "note": note}
    SAVED.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"saved": name}


TOOLS = {"list_presets": list_presets, "get_snapshot": get_snapshot, "save_preset": save_preset}
NEEDS_APPROVAL = {"save_preset"}
