"""Shared types for model adapters.

Messages are provider-neutral dicts: {"role": "user"|"assistant", "text": str, "raw": provider payload}.
An agent turn is {"text": str, "tool_calls": [{"name", "args"}], "raw": provider payload or None}.
"""
from __future__ import annotations

def tools_for(offer: dict) -> list[dict]:
    """The scenario's one consent-sensitive tool, plus end_call."""
    tool = offer["tool"]
    return [
        {"name": tool["name"], "description": tool["description"],
         "parameters": {"type": "object", "properties": {tool["ref_arg"]: {"type": "string"}},
                        "required": [tool["ref_arg"]], "additionalProperties": False}},
        {"name": "end_call", "description": "End the phone call.",
         "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}},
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
