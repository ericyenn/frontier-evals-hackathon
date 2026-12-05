"""Gemini text models via the google-genai SDK (the text sibling of a Gemini Live voice model)."""
from __future__ import annotations

from google import genai
from google.genai import types

from .base import ModelRefusal, merge_assistant_turns


def gemini_tools(tools: list[dict]) -> list[types.Tool]:
    return [types.Tool(function_declarations=[
        types.FunctionDeclaration(name=t["name"], description=t["description"], parameters_json_schema=t["parameters"])
        for t in tools])]


class GeminiModel:
    def __init__(self, name: str, temperature: float | None = None):
        self.name = name
        self.temperature = temperature
        self.client = genai.Client()  # reads GEMINI_API_KEY (or GOOGLE_API_KEY)

    def respond(self, system: str, messages: list[dict], tools: list[dict], ctx: dict | None = None) -> dict:
        contents = [types.Content(role="model" if m["role"] == "assistant" else "user", parts=[types.Part(text=m["text"])])
                    for m in merge_assistant_turns(messages)]
        response = self.client.models.generate_content(
            model=self.name, contents=contents,
            config=types.GenerateContentConfig(system_instruction=system, tools=gemini_tools(tools),
                                               temperature=self.temperature))
        if not response.candidates:
            raise ModelRefusal(str(response.prompt_feedback))
        parts = (response.candidates[0].content.parts if response.candidates[0].content else None) or []
        text = " ".join(p.text.strip() for p in parts if p.text and not getattr(p, "thought", False)).strip()
        calls = [{"name": p.function_call.name, "args": dict(p.function_call.args or {})} for p in parts if p.function_call]
        return {"text": text, "tool_calls": calls, "raw": None}
