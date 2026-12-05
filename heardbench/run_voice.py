"""Voice arm.   python -m heardbench.run_voice --models openai-realtime:gpt-realtime --limit 5"""
from __future__ import annotations

from .config import load_config
from .run import parse_args, run_all


def main() -> None:
    args, cfg = parse_args("voice"), load_config()
    from openai import OpenAI

    from .sessions.voice_openai import OpenAIRealtimeSession
    client = OpenAI()

    def make_session(spec: str, arm: str) -> OpenAIRealtimeSession:
        provider, _, name = spec.partition(":")
        if provider != "openai-realtime":
            raise ValueError(f"unknown voice provider in model spec {spec!r}")
        return OpenAIRealtimeSession(name, cfg, client)

    args.concurrency = args.concurrency or min(cfg["concurrency"], 4)
    run_all("voice", make_session, ["voice"], args, cfg)


if __name__ == "__main__":
    main()
