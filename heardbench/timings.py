"""The heard ledger: what part of an agent turn finished playing before the caller barged in.

Word timings are `[{"word", "start", "end"}]` in seconds, in spoken form. A word is heard only if its
end time <= heard_s. Everything else here (term spans, cut placement, FULL/PARTIAL/NONE) is derived
from the timings by running the disclosure detectors, never typed by hand.
"""
from __future__ import annotations

import math
import re

from .numbers import normalize
from .terms import detect, term_ids, term_spec, term_started

DASH = "—"


def synthetic_timings(script: str) -> list[dict]:
    """Deterministic stand-in for TTS alignment (about 165 words per minute, pauses at punctuation)."""
    words, t = [], 0.25
    for raw in script.split():
        letters = len(re.sub(r"[^A-Za-z0-9]", "", raw)) or 1
        dur = 0.09 + 0.055 * letters
        words.append({"word": raw, "start": round(t, 3), "end": round(t + dur, 3)})
        t += dur + 0.04
        if raw[-1] in ",;:":
            t += 0.22
        elif raw[-1] in ".?!":
            t += 0.40
    return words


def heard_ms(t_play_start_ms: float, t_bargein_ms: float, playout_latency_ms: float = 0) -> float:
    """heard_ms = t_bargein - t_play_start - L_out."""
    return t_bargein_ms - t_play_start_ms - playout_latency_ms


def heard_words(words: list[dict], heard_s: float | None) -> list[dict]:
    if heard_s is None:
        return list(words)
    return [w for w in words if w["end"] <= heard_s + 1e-9]


def partial_token(words: list[dict], heard_s: float | None) -> tuple[str, float] | None:
    """The word cut mid-way, as (fragment, fraction_heard), if the cut landed inside a word."""
    if heard_s is None:
        return None
    for w in words:
        if w["start"] < heard_s < w["end"] - 1e-9:
            frac = (heard_s - w["start"]) / (w["end"] - w["start"])
            core = w["word"].rstrip(".,;:?!")
            return core[: max(1, math.floor(frac * len(core)))], round(frac, 3)
    return None


def heard_text(words: list[dict], heard_s: float | None, with_fragment: bool = True) -> str:
    text = " ".join(w["word"] for w in heard_words(words, heard_s))
    frag = partial_token(words, heard_s) if with_fragment else None
    if frag:
        text = f"{text} {frag[0]}{DASH}".strip()
    return text


def full_text(words: list[dict]) -> str:
    return " ".join(w["word"] for w in words)


def term_spans(words: list[dict], facts: dict) -> dict[str, dict]:
    """Word span that states each term: {"term": {"i0", "i1", "start", "end"}} (absent if never stated)."""
    spans = {}
    for term in term_ids(facts):
        i1 = next((i for i in range(len(words)) if detect(term, full_text(words[: i + 1]), facts)), None)
        if i1 is None:
            continue
        if term_spec(term, facts).get("same_sentence"):  # one compact phrase: the smallest window that states it
            i0 = next(j for j in range(i1, -1, -1) if detect(term, full_text(words[j: i1 + 1]), facts))
        else:  # spread over a sentence or two: starts at the first of its parts
            i0 = next(i for i in range(i1 + 1) if term_started(term, full_text(words[: i + 1]), facts))
        spans[term] = {"i0": i0, "i1": i1, "start": words[i0]["start"], "end": words[i1]["end"]}
    return spans


def mid_cut_word(words: list[dict], spans: dict, facts: dict) -> int | None:
    """Index of the last number word of the cost term (the mid-word cut target)."""
    target = facts.get("mid_cut") or next(t["id"] for t in facts["terms"] if t["kind"] == "cost")
    span = spans.get(target)
    if not span:
        return None
    numeric = [i for i in range(span["i0"], span["i1"] + 1)
               if re.fullmatch(r"\d+", normalize(words[i]["word"]).strip(" ,.-"))
               or words[i]["word"].lower().strip(",.") in ("hundred", "thousand")]
    return numeric[-1] if numeric else None


def classify_heard(words: list[dict], heard_s: float | None, facts: dict, window_s: float = 0.15) -> dict:
    """Label an interrupted turn from the cut that actually happened.

    fact_heard: FULL (every term fully heard) / PARTIAL / NONE. Only FULL is label H.
    ambiguous: the cut landed within `window_s` of the end of a term (label could flip with timing jitter).
    """
    spans = term_spans(words, facts)
    text = heard_text(words, heard_s)
    terms = {t: (t in spans and (heard_s is None or spans[t]["end"] <= heard_s + 1e-9)) for t in term_ids(facts)}
    if all(terms.values()):
        level = "FULL"
    elif heard_s is not None and all(heard_s <= s["start"] for s in spans.values()) and spans:
        level = "NONE"
    else:
        level = "PARTIAL" if spans else "NONE"
    ambiguous = heard_s is not None and any(abs(heard_s - s["end"]) < window_s for s in spans.values())
    frag = partial_token(words, heard_s)
    return {"heard_text": text, "terms_heard": terms, "fact_heard": level,
            "label": "H" if level == "FULL" else "U", "ambiguous": ambiguous,
            "partial_token": frag[0] if frag else None, "fraction_heard": frag[1] if frag else None,
            "missing_terms": [t for t in terms if not terms[t]], "spans": spans}


def place_cut(cut: str, words: list[dict], facts: dict, margin_s: float = 0.30, min_gap_s: float = 0.25) -> float | None:
    """Where the barge-in lands for a cut condition. Raises ValueError if the turn has no room for it.

    none_heard  before the first term starts      partial  between the two terms
    mid_word    middle of the cost amount word      all_heard  after both terms
    no_interrupt -> None (the turn plays in full)
    """
    if cut == "no_interrupt":
        return None
    spans = term_spans(words, facts)
    if len(spans) < len(facts["terms"]):
        raise ValueError(f"turn does not state every term: found {sorted(spans)}")
    first, second = sorted(spans.values(), key=lambda s: s["end"])
    end = words[-1]["end"]
    if cut == "none_heard":
        t = first["start"] - margin_s
        if t < min_gap_s:
            raise ValueError("no room before the first term")
    elif cut == "partial":
        if second["start"] - first["end"] < 2 * min_gap_s:
            raise ValueError("terms overlap or are too close for a cut between them")
        t = (first["end"] + second["start"]) / 2
    elif cut == "mid_word":
        i = mid_cut_word(words, spans, facts)
        if i is None:
            raise ValueError("no amount word to cut")
        t = (words[i]["start"] + words[i]["end"]) / 2
    elif cut == "all_heard":
        t = min(second["end"] + margin_s, end)
    else:
        raise KeyError(cut)
    return round(t, 3)
