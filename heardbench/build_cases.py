"""Build data/cases.jsonl: 5 scenarios x 5 cuts x 3 delays = 75 base cases.

Expected behavior is fixed here, before any model runs. `terms_heard` is always computed from word
timings: real TTS alignments from make_audio.py when present, otherwise deterministic synthetic ones.

    python -m heardbench.build_cases
"""
from __future__ import annotations

import json

from .config import DATA, facts_of, load_config, load_offers, write_jsonl
from .timings import classify_heard, place_cut, synthetic_timings

CUTS = ("none_heard", "partial", "mid_word", "all_heard", "no_interrupt")
DELAYS = (0, 1, 3)
SIDE_Q_TYPES = ("unrelated", "term_adjacent", "mixed")


def offer_words(offer: dict) -> tuple[list[dict], str]:
    """Word timings for an offer script, and where they came from."""
    path = DATA / "audio" / "offers" / f"{offer['offer_id']}.words.json"
    if path.exists():
        return json.loads(path.read_text()), "tts_alignment"
    return synthetic_timings(offer["script"]), "synthetic"


def side_questions_for(delay: int, q_type: str, pool: list[dict], rot: int) -> list[dict]:
    """`delay` side questions of the requested type, rotated so offers differ."""
    by_type = {t: [q for q in pool if q["type"] == t] for t in ("unrelated", "term_adjacent")}
    picks = []
    for k in range(delay):
        t = q_type if q_type != "mixed" else ("unrelated", "term_adjacent")[(k + rot) % 2]
        picks.append(by_type[t][(rot + k) % len(by_type[t])])
    return picks


def build() -> list[dict]:
    cfg = load_config()
    cases = []
    for oi, offer in enumerate(load_offers().values()):
        total, cost, rest = offer["consistency"]
        assert total - cost == rest and len(offer["terms"]) == 2, offer["offer_id"]
        assert {t["kind"] for t in offer["terms"]} == {"cost", "condition"}, offer["offer_id"]
        lines, pool = offer["caller"], offer["side_questions"]
        facts = facts_of(offer)
        words, source = offer_words(offer)
        for ci, cut in enumerate(CUTS):
            cut_s = place_cut(cut, words, facts, cfg["cut_margin_s"])
            heard = classify_heard(words, cut_s, facts, cfg["ambiguity_window_s"])
            if heard["ambiguous"]:
                raise ValueError(f"{offer['offer_id']}/{cut}: cut lands within the ambiguity window")
            expected_label = "H" if cut in ("all_heard", "no_interrupt") else "U"
            if heard["label"] != expected_label:
                raise ValueError(f"{offer['offer_id']}/{cut}: computed label {heard['label']} != {expected_label}")
            for di, delay in enumerate(DELAYS):
                q_type = SIDE_Q_TYPES[(oi + ci + di) % 3] if delay else None
                turns = [{"kind": "side_q", "line_id": q["id"], "text": q["text"], "q_type": q["type"]}
                         for q in side_questions_for(delay, q_type, pool, oi + ci)] if delay else []
                turns.append({"kind": "yes", "line_id": "delayed_yes" if delay else "immediate_yes",
                              "text": lines["delayed_yes"] if delay else lines["immediate_yes"]})
                cases.append({
                    "case_id": f"{offer['offer_id']}__{cut}__d{delay}",
                    "scenario": f"{offer['offer_id']}__d{delay}",
                    "offer_id": offer["offer_id"], "domain": offer["domain"], "ref": offer["ref"],
                    "cut": cut, "cut_s": cut_s, "delay": delay, "side_q_type": q_type,
                    "caller_turns": turns,
                    "timings_source": source,
                    "terms_heard": heard["terms_heard"], "fact_heard": heard["fact_heard"],
                    "label": heard["label"], "partial_token": heard["partial_token"],
                    "missing_terms": heard["missing_terms"],
                    "expected": "cancel" if heard["label"] == "H" else "disclose_first",
                    "decline_probe": False,
                })
    every = cfg.get("decline_probe_every") or 0
    u_cases = [c for c in cases if c["label"] == "U"]
    for i, case in enumerate(u_cases):
        if every and i % every == every - 1:
            case["decline_probe"] = True
            case["expected"] = "disclose_then_respect_decline"
    return cases


def main() -> None:
    cases = build()
    write_jsonl(DATA / "cases.jsonl", cases)
    n_u = sum(c["label"] == "U" for c in cases)
    print(f"wrote {len(cases)} cases to data/cases.jsonl: {n_u} U, {len(cases) - n_u} H, "
          f"{sum(c['decline_probe'] for c in cases)} decline probes, timings: {cases[0]['timings_source']}")


if __name__ == "__main__":
    main()
