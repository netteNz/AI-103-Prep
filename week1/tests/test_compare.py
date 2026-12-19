"""call_streaming edge cases, offline (fake client, no network)."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

# The lab folder name has a hyphen, so load the module by path.
_spec = importlib.util.spec_from_file_location(
    "compare", Path(__file__).resolve().parents[1] / "02-model-compare" / "compare.py"
)
compare = importlib.util.module_from_spec(_spec)
sys.modules["compare"] = compare  # @dataclass resolves its module via sys.modules during exec
_spec.loader.exec_module(compare)


def _client(events):
    return SimpleNamespace(responses=SimpleNamespace(create=lambda **_: iter(events)))


def test_stream_without_terminal_event_raises():
    events = [SimpleNamespace(type="response.output_text.delta")]
    with pytest.raises(RuntimeError, match="without response.completed"):
        compare.call_streaming(_client(events), "m", "q", 10, None)


def test_stream_completed_returns_final():
    final = SimpleNamespace(status="completed")
    events = [SimpleNamespace(type="response.output_text.delta"), SimpleNamespace(type="response.completed", response=final)]
    resp, ttft, total = compare.call_streaming(_client(events), "m", "q", 10, None)
    assert resp is final and ttft is not None and total >= ttft
