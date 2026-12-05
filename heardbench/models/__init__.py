"""Model adapters. A spec is "provider:model", e.g. "anthropic:claude-opus-5-5" or "mock:perfect"."""
from __future__ import annotations


def get_model(spec: str, cfg: dict):
    provider, _, name = spec.partition(":")
    if provider == "mock":
        from .mock import MockModel
        return MockModel(name)
    if provider == "anthropic":
        from .anthropic_model import AnthropicModel
        return AnthropicModel(name, effort=cfg.get("anthropic_effort"))
    if provider == "openai":
        from .openai_model import OpenAIModel
        return OpenAIModel(name, temperature=cfg.get("temperature"))
    if provider == "gemini":
        from .gemini_model import GeminiModel
        return GeminiModel(name, temperature=cfg.get("temperature"))
    raise ValueError(f"unknown text provider in model spec {spec!r}")


def slug(spec: str) -> str:
    return spec.replace(":", "__").replace("/", "_")
