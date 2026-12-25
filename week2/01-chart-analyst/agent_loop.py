"""Run function calls until the agent answers. Approval is enforced here, not in the prompt."""

from __future__ import annotations

import json

from tradeview_tools import NEEDS_APPROVAL, TOOLS


def run_tool(name: str, raw_args: str, approve):
    if name not in TOOLS:
        return {"error": f"unknown tool {name}"}
    try:
        args = json.loads(raw_args)
        if name in NEEDS_APPROVAL and not approve(name, args):
            return {"error": "rejected by user"}
        return TOOLS[name](**args)
    except Exception as e:  # noqa: BLE001 - the model sees the error and can recover
        return {"error": str(e)}


def ask(client, agent_name: str, conversation_id: str, text: str, approve, max_rounds: int = 5) -> str:
    ref = {"agent_reference": {"name": agent_name, "type": "agent_reference"}}
    r = client.responses.create(conversation=conversation_id, input=text, extra_body=ref)
    for _ in range(max_rounds):
        calls = [i for i in r.output if i.type == "function_call"]
        if not calls:
            return r.output_text
        outputs = [
            {
                "type": "function_call_output",
                "call_id": c.call_id,
                "output": json.dumps(run_tool(c.name, c.arguments, approve)),
            }
            for c in calls
        ]
        r = client.responses.create(conversation=conversation_id, input=outputs, extra_body=ref)
    if any(i.type == "function_call" for i in r.output):
        raise RuntimeError(f"no answer after {max_rounds} tool rounds")
    return r.output_text
