"""Offline: no Azure, no TradeView."""

import inspect
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "01-chart-analyst"))

import agent_loop
import run_agent
import tradeview_tools as tv

PRESETS = [{"name": "ttp", "label": "Triple Trend Pulse", "desc": "d", "tf": "1D", "indicators": []}]
CHART = {
    "candles": [
        {"time": 1, "close": 10.0, "RSI_14": None, "SIG_TTP_BUY": 10.0},
        {"time": 2, "close": 11.0, "RSI_14": 53.5, "SIG_TTP_BUY": None},
    ],
    "indicators": [
        {"key": "RSI_14", "label": "RSI 14", "type": "line"},
        {"key": "SIG_TTP_BUY", "label": "TTP", "type": "scatter"},
    ],
    "warnings": [],
}


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(tv, "_get", lambda path, **_: PRESETS if path == "/api/presets" else CHART)
    monkeypatch.setattr(tv, "SAVED", tmp_path / "saved.json")


def call(name, /, **args):
    return NS(type="function_call", name=name, arguments=json.dumps(args), call_id="c1")


class FakeClient:
    def __init__(self, *rounds):
        self.rounds, self.inputs, self.responses = list(rounds), [], self

    def create(self, **kw):
        self.inputs.append(kw["input"])
        out = self.rounds.pop(0) if self.rounds else []
        return NS(output=out, output_text="done")


def test_snapshot_uses_last_bar_and_keeps_signal_side():
    s = tv.get_snapshot("spy", "1Day", "ttp")
    assert (s["symbol"], s["bar_time"]) == ("SPY", "1970-01-01T00:00:02Z")
    assert s["indicators"] == {"RSI_14": {"label": "RSI 14", "value": 53.5}}
    assert s["recent_signals"] == [{"time": "1970-01-01T00:00:01Z", "signal": "SIG_TTP_BUY"}]


def test_duplicate_labels_do_not_overwrite(monkeypatch):
    # TradeView labels both the MACD and the Mom Osc signal line "Signal".
    chart = {
        "candles": [{"time": 1, "close": 10.0, "MACD_SIGNAL": -6.1, "MOM_SIGNAL": 64.7}],
        "indicators": [
            {"key": "MACD_SIGNAL", "label": "Signal", "type": "line"},
            {"key": "MOM_SIGNAL", "label": "Signal", "type": "line"},
        ],
        "warnings": [],
    }
    monkeypatch.setattr(tv, "_get", lambda path, **_: PRESETS if path == "/api/presets" else chart)
    got = tv.get_snapshot("SPY", "1Day", "ttp")["indicators"]
    assert {k: v["value"] for k, v in got.items()} == {"MACD_SIGNAL": -6.1, "MOM_SIGNAL": 64.7}


def test_no_bars_is_a_clear_error(monkeypatch):
    empty = {"candles": [], "indicators": [], "warnings": []}
    monkeypatch.setattr(tv, "_get", lambda path, **_: PRESETS if path == "/api/presets" else empty)
    args = json.dumps({"symbol": "SPY", "timeframe": "1Day", "preset": "ttp"})
    assert "no bars for SPY" in agent_loop.run_tool("get_snapshot", args, None)["error"]


def test_unknown_preset_is_an_error_not_a_fallback():
    assert "unknown preset" in agent_loop.run_tool(
        "get_snapshot", json.dumps({"symbol": "SPY", "timeframe": "1Day", "preset": "nope"}), None
    )["error"]


@pytest.mark.parametrize("allowed", [True, False])
def test_save_needs_approval(allowed):
    client = FakeClient([call("save_preset", name="x", base_preset="ttp", note="")])
    assert agent_loop.ask(client, "a", "c", "save it", lambda *_: allowed) == "done"
    assert tv.SAVED.exists() is allowed
    assert ("rejected" in client.inputs[1][0]["output"]) is not allowed


def test_loop_handles_chained_calls_and_stops():
    snap = [call("get_snapshot", symbol="SPY", timeframe="1Day", preset="ttp")]
    assert agent_loop.ask(FakeClient([call("list_presets")], snap), "a", "c", "q", None) == "done"
    with pytest.raises(RuntimeError):
        agent_loop.ask(FakeClient(*[snap] * 9), "a", "c", "q", None, max_rounds=3)


def test_schemas_match_functions():
    for d in run_agent.DEFINITIONS:
        assert set(d["parameters"]["properties"]) == set(inspect.signature(tv.TOOLS[d["name"]]).parameters)
