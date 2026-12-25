"""Lab 1: console chat with a Foundry agent that reads TradeView. Blank line quits."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "week1"))

from agent_loop import ask
from azure.ai.projects.models import FunctionTool, PromptAgentDefinition
from shared.clients import get_project_client
from shared.config import load_settings


def tool(name: str, description: str, /, **props) -> FunctionTool:
    return FunctionTool(
        name=name,
        description=description,
        strict=True,
        parameters={
            "type": "object",
            "properties": props,
            "required": list(props),
            "additionalProperties": False,
        },
    )


STR = {"type": "string"}
TIMEFRAME = {"type": "string", "enum": ["5Min", "15Min", "1Hour", "1Day"]}
DEFINITIONS = [
    tool("list_presets", "List TradeView presets: name, description, suggested timeframe."),
    tool(
        "get_snapshot",
        # The codes below are bare numbers in the result, so their meaning has to be given here.
        "Latest indicator values and recent signals for one symbol. "
        "Times are bar open times, ISO 8601 UTC. Daily bars are stamped at exchange midnight, so for "
        "exchanges east of UTC the UTC date can be one day before the trading date. "
        "MRD_REGIME: 1 trend up, -1 trend down, 2 high volatility, 0 range. "
        "TMA_ALIGN: 1 bullish, -1 bearish, 0 mixed. SQZ_ON: 1 squeeze active, 0 not. "
        "OBV: the level is arbitrary; only its direction and its relation to OBV_EMA mean anything.",
        symbol=STR,
        timeframe=TIMEFRAME,
        preset=STR,
    ),
    tool("save_preset", "Save a named preset. Changes state.", name=STR, base_preset=STR, note=STR),
]
INSTRUCTIONS = """You explain TradeView indicator readings.
Every number you state must come from a tool result in this conversation. Give the bar time with it.
If a tool returns an error or a null value, say so; never estimate.
Describe what the indicators show. Do not recommend trades or position sizes."""


def approve(name: str, args: dict) -> bool:
    return input(f"Allow {name}({args})? [y/N] ").strip().lower() == "y"


def main() -> None:
    settings = load_settings()
    with get_project_client(settings) as project, project.get_openai_client() as client:
        agent = project.agents.create_version(
            agent_name="tradeview-analyst",
            definition=PromptAgentDefinition(
                model=settings.model_default, instructions=INSTRUCTIONS, tools=DEFINITIONS
            ),
        )
        try:
            conversation = client.conversations.create()
            while q := input("> ").strip():
                print(ask(client, agent.name, conversation.id, q, approve))
        finally:
            project.agents.delete_version(agent_name=agent.name, agent_version=agent.version)


if __name__ == "__main__":
    main()
