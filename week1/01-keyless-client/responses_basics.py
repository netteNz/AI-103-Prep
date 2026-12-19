"""Lab 1: keyless access to a Foundry project with the Responses API.

Run from repo root:
    .venv\\Scripts\\python week1/01-keyless-client/responses_basics.py [--only 1 3] [--model <deployment>]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openai import OpenAI
from pydantic import BaseModel
from shared.clients import (
    get_openai_client,
    get_plain_openai_client,
    get_project_client,
)
from shared.config import load_settings

MAX_OUT = 400  # keep spend trivial


def usage_line(resp) -> str:
    u = resp.usage
    if u is None:
        return "usage: n/a"
    reasoning = u.output_tokens_details.reasoning_tokens if u.output_tokens_details else 0
    cached = u.input_tokens_details.cached_tokens if u.input_tokens_details else 0
    return (
        f"model={resp.model} in={u.input_tokens} (cached={cached}) "
        f"out={u.output_tokens} (reasoning={reasoning}) total={u.total_tokens}"
    )


def demo_project_client(client: OpenAI, model: str) -> None:
    """1. Project-endpoint client: AIProjectClient(...).get_openai_client() (scope ai.azure.com)."""
    resp = client.responses.create(
        model=model,  # deployment name, not model name
        input="In one sentence: what does a Foundry project endpoint give me over a bare model endpoint?",
        max_output_tokens=MAX_OUT,
    )
    print(resp.output_text)
    print(usage_line(resp))


def demo_plain_openai(model: str) -> None:
    """2. Plain openai.OpenAI on the resource v1 route; same identity, cognitiveservices audience."""
    settings = load_settings()
    client = get_plain_openai_client(settings)
    resp = client.responses.create(model=model, input="Reply with the single word: pong", max_output_tokens=MAX_OUT)
    print(resp.output_text)
    print(usage_line(resp))


class Ticket(BaseModel):
    category: str
    severity: int
    summary: str


def demo_structured(client: OpenAI, model: str) -> None:
    """3. Structured output: responses.parse(text_format=<pydantic model>) -> .output_parsed."""
    resp = client.responses.parse(
        model=model,
        input="Classify: 'Checkout page returns HTTP 500 for all EU users since the 14:00 deploy.' "
        "severity is 1 (low) to 5 (critical).",
        text_format=Ticket,
        max_output_tokens=MAX_OUT,
    )
    print(resp.output_parsed)
    print(usage_line(resp))


def demo_reasoning(client: OpenAI, model: str) -> None:
    """4. reasoning.effort low vs high on the same prompt; reasoning tokens are billed as output."""
    prompt = (
        "Three switches outside a closed room control three bulbs inside. You may enter once. "
        "How do you map switches to bulbs? Answer in at most 3 sentences."
    )
    for effort in ("low", "high"):
        resp = client.responses.create(
            model=model, input=prompt, reasoning={"effort": effort}, max_output_tokens=3000
        )
        reasoning = resp.usage.output_tokens_details.reasoning_tokens if resp.usage else None
        print(f"[effort={effort}] reasoning_tokens={reasoning} status={resp.status}")
        print(usage_line(resp))


def demo_multi_turn(client: OpenAI, model: str) -> None:
    """5. Server-side state: chain turns with previous_response_id (no history resent by the client)."""
    first = client.responses.create(
        model=model, input="My codename for this lab is 'basalt'. Acknowledge briefly.", max_output_tokens=MAX_OUT
    )
    second = client.responses.create(
        model=model,
        input="What codename did I give you?",
        previous_response_id=first.id,
        max_output_tokens=MAX_OUT,
    )
    print(second.output_text)
    print(usage_line(second))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", type=int, choices=range(1, 6), help="run only these demos (1-5)")
    ap.add_argument("--model", help="deployment name (default: WEEK1_MODEL_DEFAULT)")
    args = ap.parse_args()

    settings = load_settings()
    model = args.model or settings.model_default
    client = get_openai_client(settings, get_project_client(settings))

    demos = {
        1: ("project-endpoint client", lambda: demo_project_client(client, model)),
        2: ("plain OpenAI + bearer token provider", lambda: demo_plain_openai(model)),
        3: ("structured output", lambda: demo_structured(client, model)),
        4: ("reasoning effort low vs high", lambda: demo_reasoning(client, model)),
        5: ("multi-turn previous_response_id", lambda: demo_multi_turn(client, model)),
    }
    for n in args.only or sorted(demos):
        title, fn = demos[n]
        print(f"\n=== {n}. {title} (deployment={model}) ===")
        fn()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
