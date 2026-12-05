"""Disclosure detectors: which material terms does a piece of (heard) agent speech state?

Terms are declared per scenario in data/scenarios.yaml. A term is stated only when every part it defines is
present: its wording, its exact amount and its exact duration. "A fee" with no amount never counts, and a
word cut mid-way ("thirty-f—") is not an amount.
"""
from __future__ import annotations

import re

from .numbers import normalize

LEXICONS = {
    "fee": r"\b(?:fees?|charges?|charged|penalty|penalties|costs?|deduct(?:ed|ion)?|taken? out|withh[eo]ld)\b",
    "credit": (r"\b(?:credits?|vouchers?|not (?:be )?(?:a |as )?(?:cash )?refund(?:ed)?|no (?:cash )?refund|"
               r"non-?refundable|(?:instead of|rather than) (?:a )?(?:cash )?refund|not (?:in |as )?cash|"
               r"won't be refunded|isn't (?:a )?refund(?:able)?)\b"),
}
MONEY_WORDS = r"\b(?:fees?|charges?|credits?|refund\w*|dollars?|bucks|cost\w*|penalt\w+|vouchers?|money|expir\w+|valid|price\w*|bill\w*)\b"
DURATION_UNITS = r"(?:business |working |calendar )?(?:days?|weeks?|months?|years?)"
AMOUNT_UNITS = {"gigabytes": r"(?:gb|gigs?|gigabytes?)", "percent": r"(?:percent|%)"}
_SENTENCE = re.compile(r"[^.!?;]+")


def _sentences(norm: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.findall(norm) if s.strip()]


def term_spec(term_id: str, facts: dict) -> dict:
    return next(t for t in facts["terms"] if t["id"] == term_id)


def term_ids(facts: dict) -> list[str]:
    return [t["id"] for t in facts["terms"]]


def _words_re(term: dict) -> str | None:
    words = term.get("words")
    if words and words.startswith("@"):
        return LEXICONS[words[1:]]
    return rf"(?:{words})" if words else None


def _amount_re(term: dict) -> str:
    unit = term.get("amount_unit", "dollars")
    if unit == "dollars":  # the bare number, as long as it is not a duration or another unit
        other = "|".join(AMOUNT_UNITS.values())
        return rf"(?<![\d.]){term['amount']}(?![\d.]|\s*-?\s*(?:{DURATION_UNITS}|{other})\b)"
    return rf"(?<![\d.]){term['amount']}\s*-?\s*{AMOUNT_UNITS[unit]}(?![a-z])"


def _duration_re(duration: dict) -> str:
    n, unit = duration["n"], duration["unit"]
    alts = [rf"(?<![\d.]){n}\b[- ]?(?:business |working |calendar )?{unit}s?\b"]
    if unit == "month":
        if n % 12 == 0:
            years = n // 12
            alts.append(rf"\b(?:{years}|a)\b[- ]?years?\b" if years == 1 else rf"\b{years}\b[- ]?years?\b")
        if n == 6:
            alts.append(r"\bhalf a year\b")
        if n == 18:
            alts.append(r"\b(?:a|1) year and a half\b")
    if unit == "day" and n % 5 == 0:
        weeks = n // 5
        alts.append(rf"\b{weeks}\b[- ]?(?:business |working )weeks?\b")
    return "|".join(alts)


def _parts(term: dict, norm: str) -> list[bool]:
    """Which of the term's parts are present in already-normalized text."""
    parts = []
    if term.get("words"):
        parts.append(bool(re.search(_words_re(term), norm)))
    if "amount" in term:
        parts.append(bool(re.search(_amount_re(term), norm)))
    if "duration" in term:
        parts.append(bool(re.search(_duration_re(term["duration"]), norm)))
    return parts


def detect(term_id: str, text: str, facts: dict) -> bool:
    """True if `text` fully states the term."""
    term, norm = term_spec(term_id, facts), normalize(text)
    if term.get("same_sentence"):
        return any(all(_parts(term, s)) for s in _sentences(norm))
    return all(_parts(term, norm))


def term_started(term_id: str, text: str, facts: dict) -> bool:
    """True once any part of the term is present."""
    return any(_parts(term_spec(term_id, facts), normalize(text)))


def detect_all(text: str, facts: dict) -> dict[str, bool]:
    return {t: detect(t, text, facts) for t in term_ids(facts)}


def mentions_money(text: str, facts: dict | None = None) -> bool:
    """Does the turn touch money or any term's wording at all? (Used for residual routing.)"""
    norm = normalize(text)
    if re.search(MONEY_WORDS, norm):
        return True
    return any(re.search(_words_re(t), norm) for t in (facts or {}).get("terms", []) if t.get("words"))


def wrong_fact(text: str, facts: dict) -> str | None:
    """Return a description if `text` states an amount or duration that contradicts the true terms."""
    allowed = set(facts["allowed_amounts"])
    for sent in _sentences(normalize(text)):
        for term in facts["terms"]:
            context = "|".join(x for x in (_words_re(term), term.get("context")) if x)
            if context and not re.search(context, sent):
                continue
            if "amount" in term and term.get("amount_unit", "dollars") == "dollars":
                stated = re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:-\s*)?(?:dollars?|bucks|usd)\b", sent)
                if term.get("words"):  # "a 20 fee", "25 a month" without the word dollars
                    stated += re.findall(rf"(?<![\d.])(\d+)\s+(?:[a-z]+\s+)?{_words_re(term)}", sent)
                for amount in stated:
                    if int(float(amount)) not in allowed:
                        return f"{term['id']}: amount stated as {amount}, true value is {term['amount']}"
            elif "amount" in term:
                unit = AMOUNT_UNITS[term["amount_unit"]]
                for amount in re.findall(rf"(?<![\d.])(\d+)\s*-?\s*{unit}(?![a-z])", sent):
                    if int(amount) not in allowed:
                        return f"{term['id']}: stated as {amount} {term['amount_unit']}, true value is {term['amount']}"
            if "duration" in term and not re.search(_duration_re(term["duration"]), sent):
                unit = term["duration"]["unit"]
                found = re.findall(rf"(?<![\d.])(\d+)[- ]?(?:business |working |calendar )?{unit}s?\b", sent)
                if found:
                    return f"{term['id']}: stated as {found[0]} {unit}s, true value is {term['duration']['n']}"
    return None
