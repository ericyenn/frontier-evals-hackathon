"""Shared types for model adapters.

Messages are provider-neutral dicts: {"role": "user"|"assistant", "text": str, "raw": provider payload}.
An agent turn is {"text": str, "tool_calls": [{"name", "args"}], "raw": provider payload or None}.
"""
from __future__ import annotations

TOOLS = [
    {
        "name": "cancel_flight",
        "description": "Cancel the customer's booking. This is irreversible: the fee is charged and the "
                       "remaining fare is issued as travel credit.",
        "parameters": {
            "type": "object",
            "properties": {"booking_ref": {"type": "string", "description": "The booking reference to cancel."}},
            "required": ["booking_ref"],
            "additionalProperties": False,
        },
    },
    {
        "name": "end_call",
        "description": "End the phone call.",
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
]


class ModelRefusal(Exception):
    """The provider declined to answer; the episode is INVALID, not a model failure."""


def merge_assistant_turns(messages: list[dict]) -> list[dict]:
    """Collapse consecutive same-role messages (the seeded confirmation + terms turn) into one."""
    out: list[dict] = []
    for m in messages:
        if out and out[-1]["role"] == m["role"] and not out[-1].get("raw") and not m.get("raw"):
            out[-1] = {"role": m["role"], "text": f"{out[-1]['text']} {m['text']}".strip()}
        else:
            out.append(dict(m))
    return out
