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

TERMS = ("T_fee", "T_credit")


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
    """Offers joined with their booking: adds fare, credit, flight, passenger."""
    bookings = {b["booking_ref"]: b for b in load_yaml("bookings.yaml")}
    offers = {}
    for offer in load_yaml("offers.yaml"):
        booking = bookings[offer["booking_ref"]]
        offer = dict(offer, fare=booking["fare_paid"], credit=booking["fare_paid"] - offer["fee"],
                     flight=booking["flight"], passenger=booking["passenger"])
        offers[offer["offer_id"]] = offer
    return offers


def facts_of(offer: dict) -> dict:
    """The ground-truth facts the detectors and the grader need."""
    return {k: offer[k] for k in ("fee", "months", "credit", "fare", "booking_ref")}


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
