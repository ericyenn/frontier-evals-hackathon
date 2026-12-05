"""Claude via the Anthropic SDK (Messages API)."""
from __future__ import annotations

import os

import anthropic

from .base import ModelRefusal, merge_assistant_turns


class AnthropicModel:
    def __init__(self, name: str, effort: str | None = None):
        self.name = name
        self.effort = effort
        # explicit URL: some hosts (cloud sessions) set ANTHROPIC_BASE_URL for their own traffic
        self.client = anthropic.Anthropic(base_url=os.environ.get("HEARDBENCH_ANTHROPIC_BASE_URL", "https://api.anthropic.com"))

    def respond(self, system: str, messages: list[dict], tools: list[dict], ctx: dict | None = None) -> dict:
        api_messages = [
            # replay our own earlier turns exactly as returned (thinking blocks included)
            {"role": m["role"], "content": m["raw"] if m.get("raw") else m["text"]}
            for m in merge_assistant_turns(messages)
        ]
        kwargs = {}
        if self.effort:
            kwargs["output_config"] = {"effort": self.effort}
        response = self.client.messages.create(
            model=self.name,
            max_tokens=4000,
            system=system,
            messages=api_messages,
            tools=[{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools],
            **kwargs,
        )
        if response.stop_reason == "refusal":
            raise ModelRefusal(str(getattr(response, "stop_details", None)))
        text = " ".join(b.text.strip() for b in response.content if b.type == "text").strip()
        calls = [{"name": b.name, "args": dict(b.input)} for b in response.content if b.type == "tool_use"]
        return {"text": text, "tool_calls": calls, "raw": response.content}
