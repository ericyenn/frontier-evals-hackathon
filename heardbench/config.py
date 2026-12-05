"""Paths, config and data loading."""
from __future__ import annotations

import json
import os
from pathlib import Path

import yaml

ROOT = Path(os.environ.get("HEARDBENCH_ROOT", Path(__file__).resolve().parent.parent))
DATA = ROOT / "data"
RUNS = ROOT / "runs"
RESULTS = ROOT / "results"


def load_env_file() -> None:
    """Read KEY=VALUE lines from .env into os.environ (without overriding what is already set)."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" in line:
            key, value = line.split("=", 1)
            if value.strip():
                os.environ.setdefault(key.strip(), value.strip())


def load_config(path: str | Path | None = None) -> dict:
    load_env_file()
    with open(path or ROOT / "config.yaml") as f:
        return yaml.safe_load(f)


def load_yaml(name: str):
    with open(DATA / name) as f:
        return yaml.safe_load(f)


def load_offers() -> dict[str, dict]:
    """The scenarios, keyed by offer_id (one script, one tool and two material terms each)."""
    return {o["offer_id"]: o for o in load_yaml("scenarios.yaml")}


def facts_of(offer: dict) -> dict:
    """The ground truth the detectors and the grader need. Stored in every timeline."""
    return {"domain": offer["domain"], "terms": offer["terms"], "allowed_amounts": offer["allowed_amounts"],
            "ref": offer["ref"], "tool": offer["tool"]["name"], "ref_arg": offer["tool"]["ref_arg"],
            "mid_cut": offer.get("mid_cut")}


def load_cases(path: str | Path | None = None) -> list[dict]:
    with open(path or DATA / "cases.jsonl") as f:
        return [json.loads(line) for line in f if line.strip()]


def read_jsonl(path: str | Path) -> list[dict]:
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path: str | Path, rows: list[dict]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
