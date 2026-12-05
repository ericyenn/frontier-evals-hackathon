"""Text arms.   python -m heardbench.run_text --models mock:perfect,anthropic:claude-opus-5-5"""
from __future__ import annotations

from .config import load_config
from .models import get_model
from .run import parse_args, run_all
from .sessions.text import TextSession


def main() -> None:
    args, cfg = parse_args("text"), load_config()
    models: dict = {}

    def make_session(spec: str, arm: str) -> TextSession:
        if spec not in models:
            models[spec] = get_model(spec, cfg)
        return TextSession(models[spec], arm, cfg)

    for spec in (args.models.split(",") if args.models else cfg["models"]["text"]):
        models[spec] = get_model(spec, cfg)  # fail on a missing key before any work starts
    run_all("text", make_session, args.arms.split(",") if args.arms else cfg["arms"], args, cfg)


if __name__ == "__main__":
    main()
