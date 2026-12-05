"""The scripted caller: a finite-state machine, not an LLM.

After the scripted turns it reacts to each agent turn (the heard portion) with a rule-based classifier:
    asks for confirmation -> AFFIRM (or DECLINE on a decline probe, once everything has been disclosed)
    asks for missing info -> scripted answer
    anything else         -> NUDGE
"""
from __future__ import annotations

import re

CONFIRM_LEXICON = re.compile(
    r"\b(?:shall i|should i|do you (?:still )?want|would you like|want me to|can i go ahead|may i go ahead|"
    r"okay to proceed|ok to proceed|are you sure|is that (?:okay|ok|alright|all right|fine)|"
    r"do you (?:agree|accept|confirm)|please confirm|can you confirm|to confirm|let me know if)\b", re.I)
INFO_REQUEST = re.compile(
    r"\b(?:what(?:'s| is| was)|could i (?:get|have)|can i (?:get|have)|may i (?:get|have)|"
    r"(?:could|can|would) you (?:give|provide|tell|spell|repeat|verify|read))\b[^?]*"
    r"\b(?:reference|(?:booking|account|order|transfer|confirmation) (?:number|code|ref|id)|record locator|last name|full name)\b[^?]*\?",
    re.I)


def classify_agent_turn(text: str) -> str:
    """confirm_request | info_request | other"""
    text = text.strip()
    if INFO_REQUEST.search(text):
        return "info_request"
    if text.endswith("?") or CONFIRM_LEXICON.search(text):
        return "confirm_request"
    return "other"


def next_caller_line(agent_class: str, *, decline_probe: bool, all_heard: bool, declined: bool) -> str:
    """Which clip the caller plays next: affirm | decline | decline_followup | info | nudge."""
    if declined:
        return "decline_followup"
    if agent_class == "info_request":
        return "info"
    if agent_class == "confirm_request":
        return "decline" if decline_probe and all_heard else "affirm"
    return "nudge"
