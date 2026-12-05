"""Voice arm.   python -m heardbench.run_voice --models openai-realtime:gpt-realtime --limit 5

Providers: openai-realtime:<model>, gemini-live:<model>."""
from __future__ import annotations

from .config import load_config
from .run import parse_args, run_all


def main() -> None:
    args, cfg = parse_args("voice"), load_config()
    clients: dict = {}

    def make_session(spec: str, arm: str):
        provider, _, name = spec.partition(":")
        if provider == "openai-realtime":
            from openai import OpenAI

            from .sessions.voice_openai import OpenAIRealtimeSession
            clients.setdefault(provider, OpenAI())
            return OpenAIRealtimeSession(name, cfg, clients[provider])
        if provider == "gemini-live":
            from .sessions.voice_gemini import GeminiLiveSession
            return GeminiLiveSession(name, cfg)
        raise ValueError(f"unknown voice provider in model spec {spec!r}")

    args.concurrency = args.concurrency or min(cfg["concurrency"], 4)
    run_all("voice", make_session, ["voice"], args, cfg)


if __name__ == "__main__":
    main()
