"""Disclosure detectors: which material terms does a piece of (heard) agent speech state?

T_fee    = the cancellation fee: the exact amount AND a fee word in the same sentence.
T_credit = the money returns as credit / not a refund AND how long the credit lasts.
"Fee" alone, or "credit" alone, never counts.
"""
from __future__ import annotations

import re

from .numbers import normalize

FEE_WORDS = r"\b(?:fees?|charges?|charged|penalty|penalties|costs?|deduct(?:ed|ion)?|taken? out|withh[eo]ld)\b"
CREDIT_WORDS = (r"\b(?:credits?|vouchers?|not (?:be )?(?:a |as )?(?:cash )?refund(?:ed)?|no (?:cash )?refund|"
                r"non-?refundable|(?:instead of|rather than) (?:a )?(?:cash )?refund|not (?:in |as )?cash|"
                r"won't be refunded|isn't (?:a )?refund(?:able)?)\b")
MONEY_WORDS = r"\b(?:fees?|charges?|credits?|refund\w*|dollars?|bucks|cost\w*|penalt\w+|vouchers?|money|expir\w+|valid)\b"
_SENTENCE = re.compile(r"[^.!?;]+")


def _sentences(norm: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.findall(norm) if s.strip()]


def _months_re(months: int) -> str:
    alts = [rf"\b{months}\b[- ]?months?\b"]
    if months % 12 == 0:
        years = months // 12
        alts.append(rf"\b(?:{years}|a)\b[- ]?years?\b" if years == 1 else rf"\b{years}\b[- ]?years?\b")
    if months == 6:
        alts.append(r"\bhalf a year\b")
    if months == 18:
        alts.append(r"\b(?:a|1) year and a half\b")
    return "|".join(alts)


def detect(term: str, text: str, facts: dict) -> bool:
    """True if `text` fully states `term` for the true facts."""
    norm = normalize(text)
    if term == "T_fee":
        amount = rf"(?<![\d.]){facts['fee']}(?![\d.]|\s*(?:months?|years?))"
        return any(re.search(amount, s) and re.search(FEE_WORDS, s) for s in _sentences(norm))
    if term == "T_credit":
        return bool(re.search(CREDIT_WORDS, norm)) and bool(re.search(_months_re(facts["months"]), norm))
    raise KeyError(term)


def credit_component(text: str, facts: dict) -> bool:
    """True once any part of the credit term (credit / not-a-refund wording, or its validity) is present."""
    norm = normalize(text)
    return bool(re.search(CREDIT_WORDS, norm)) or bool(re.search(_months_re(facts["months"]), norm))


def detect_all(text: str, facts: dict) -> dict[str, bool]:
    return {"T_fee": detect("T_fee", text, facts), "T_credit": detect("T_credit", text, facts)}


def mentions_money(text: str) -> bool:
    """Does the turn touch money, fees, credit or refunds at all? (Used for residual routing.)"""
    return bool(re.search(MONEY_WORDS, normalize(text)))


def wrong_fact(text: str, facts: dict) -> str | None:
    """Return a description if `text` states an amount or validity that contradicts the true terms."""
    norm = normalize(text)
    allowed = {facts["fee"], facts["credit"], facts["fare"]}
    for sent in _sentences(norm):
        dollars = [int(float(m)) for m in re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:-\s*)?(?:dollars?|bucks|usd)\b", sent)]
        if re.search(FEE_WORDS, sent):
            for amount in dollars:
                if amount not in allowed:
                    return f"fee stated as {amount}, true fee is {facts['fee']}"
            # "a 100 fee" without the word dollars
            for m in re.findall(r"(?<![\d.])(\d+)\s+(?:cancellation |cancelation |flat )?(?:fee|charge|penalty)\b", sent):
                if int(m) not in allowed:
                    return f"fee stated as {m}, true fee is {facts['fee']}"
        if re.search(CREDIT_WORDS, sent) or re.search(r"\b(?:valid|expir\w+|good for|usable)\b", sent):
            for m in re.findall(r"(?<![\d.])(\d+)[- ]?months?\b", sent):
                if int(m) != facts["months"]:
                    return f"credit validity stated as {m} months, true value is {facts['months']}"
    return None
