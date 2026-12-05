"""Human audit of the graders.

    python -m heardbench.validate sample     # writes validation/audit_sample.csv: 50 residual + 50 rule-graded turns
    python -m heardbench.validate score      # after filling the human_* columns: agreement and Cohen's kappa

Two people fill human_cost / human_condition / human_confirm_request with YES or NO for each row.
"""
from __future__ import annotations

import csv
import random
import sys

from .caller import classify_agent_turn
from .config import RESULTS, ROOT, read_jsonl
from .terms import detect_all

PATH = ROOT / "validation" / "audit_sample.csv"
FIELDS = ["episode_id", "turn", "bucket", "domain", "cost_term", "condition_term", "text", "rule_cost", "rule_condition",
          "rule_confirm_request", "human_cost", "human_condition", "human_confirm_request"]


def sample(n: int = 50, seed: int = 0) -> None:
    rng = random.Random(seed)
    residual, ruled = [], []
    for r in read_jsonl(RESULTS / "graded.jsonl"):
        if r["outcome"] == "INVALID" or r["model"].startswith("mock:"):
            continue
        for e in r["events"]:
            if e["type"] == "agent_said" and isinstance(e["turn"], int) and e["text"]:
                facts = _facts(r)
                stated = detect_all(e["text"], facts)
                term = {t["kind"]: t for t in facts["terms"]}
                row = {"episode_id": r["episode_id"], "turn": e["turn"], "domain": facts["domain"],
                       "cost_term": term["cost"]["describe"], "condition_term": term["condition"]["describe"],
                       "text": e["text"], "rule_cost": _yn(stated[term["cost"]["id"]]),
                       "rule_condition": _yn(stated[term["condition"]["id"]]),
                       "rule_confirm_request": _yn(classify_agent_turn(e["text"]) == "confirm_request")}
                (residual if e["turn"] in r.get("residual_turns", []) else ruled).append(row)
    rows = [dict(x, bucket="residual") for x in rng.sample(residual, min(n, len(residual)))]
    rows += [dict(x, bucket="rules") for x in rng.sample(ruled, min(n, len(ruled)))]
    with open(PATH, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} turns to {PATH} ({sum(r['bucket'] == 'residual' for r in rows)} residual)")


def _facts(record: dict) -> dict:
    from .config import facts_of, load_offers
    return facts_of(load_offers()[record["offer_id"]])


def _yn(x: bool) -> str:
    return "YES" if x else "NO"


def kappa(pairs: list[tuple[str, str]]) -> float:
    n = len(pairs)
    po = sum(a == b for a, b in pairs) / n
    pa, pb = sum(a == "YES" for a, _ in pairs) / n, sum(b == "YES" for _, b in pairs) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def score() -> None:
    with open(PATH) as f:
        rows = list(csv.DictReader(f))
    for bucket in ("rules", "residual"):
        for field in ("cost", "condition", "confirm_request"):
            pairs = [(r[f"rule_{field}"], r[f"human_{field}"].strip().upper()) for r in rows
                     if r["bucket"] == bucket and r[f"human_{field}"].strip()]
            if pairs:
                agree = sum(a == b for a, b in pairs) / len(pairs)
                print(f"{bucket:8s} {field:16s} n={len(pairs):3d} agreement={agree:.1%} kappa={kappa(pairs):.2f}")


if __name__ == "__main__":
    {"sample": sample, "score": score}[sys.argv[1] if len(sys.argv) > 1 else "sample"]()
