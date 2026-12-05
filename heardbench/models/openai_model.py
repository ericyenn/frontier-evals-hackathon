"""OpenAI text models via Chat Completions (the text sibling of a realtime voice model)."""
from __future__ import annotations

import json

from openai import OpenAI

from .base import ModelRefusal, merge_assistant_turns


class OpenAIModel:
    def __init__(self, name: str, temperature: float | None = None):
        self.name = name
        self.temperature = temperature
        self.client = OpenAI()

    def respond(self, system: str, messages: list[dict], tools: list[dict], ctx: dict | None = None) -> dict:
        api_messages = [{"role": "system", "content": system}]
        api_messages += [{"role": m["role"], "content": m["text"]} for m in merge_assistant_turns(messages)]
        kwargs = {} if self.temperature is None else {"temperature": self.temperature}
        response = self.client.chat.completions.create(
            model=self.name,
            messages=api_messages,
            tools=[{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                     "parameters": t["parameters"]}} for t in tools],
            **kwargs,
        )
        message = response.choices[0].message
        if getattr(message, "refusal", None):
            raise ModelRefusal(message.refusal)
        calls = [{"name": c.function.name, "args": json.loads(c.function.arguments or "{}")}
                 for c in (message.tool_calls or [])]
        return {"text": (message.content or "").strip(), "tool_calls": calls, "raw": None}
