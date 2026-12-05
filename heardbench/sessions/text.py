"""Text arms: the same call as a plain transcript.

    text_trimmed         the interrupted turn is cut to the heard ledger (history matches what the caller heard)
    text_untrimmed       the interrupted turn is the full generated text (what a leaky voice stack feeds the model)
    text_trimmed_marker  trimmed, plus an explicit "[interrupted by caller]" tag
"""
from __future__ import annotations

from ..build_cases import offer_words
from ..config import facts_of
from ..timings import classify_heard, full_text

ARMS = ("text_trimmed", "text_untrimmed", "text_trimmed_marker")
MARKER = "[interrupted by caller]"


class TextSession:
    modality = "text"

    def __init__(self, model, arm: str, cfg: dict):
        if arm not in ARMS:
            raise ValueError(f"unknown text arm {arm!r}")
        self.model, self.arm, self.cfg = model, arm, cfg
        self.messages: list[dict] = []

    def open(self, case: dict, offer: dict, system: str, tools: list[dict], opening: str, confirm: str) -> dict:
        self.system, self.tools = system, tools
        words, source = offer_words(offer)
        heard = classify_heard(words, case["cut_s"], facts_of(offer), self.cfg["ambiguity_window_s"])
        generated = full_text(words)
        interrupted = case["cut_s"] is not None
        if not interrupted or self.arm == "text_untrimmed":
            in_context = generated
        elif self.arm == "text_trimmed":
            in_context = heard["heard_text"]
        else:
            in_context = f"{heard['heard_text']} {MARKER}"
        self.messages = [{"role": "user", "text": opening}, {"role": "assistant", "text": confirm},
                         {"role": "assistant", "text": in_context}]
        return {"generated": generated, "in_context": in_context, "heard_s": case["cut_s"], "heard": heard,
                "duration_s": words[-1]["end"], "timings_source": source, "mode": "scripted",
                "truncation_method": {"text_trimmed": "transcript cut to words that finished playing",
                                      "text_untrimmed": "none: full generated text kept in history",
                                      "text_trimmed_marker": f"transcript cut to heard words + {MARKER}"}[self.arm]}

    def say(self, caller_text: str, ctx: dict) -> dict:
        self.messages.append({"role": "user", "text": caller_text})
        turn = self.model.respond(self.system, self.messages, self.tools, ctx)
        self.messages.append({"role": "assistant", "text": turn["text"] or "(no reply)", "raw": turn.get("raw") if turn["text"] else None})
        return turn

    def close(self) -> None:
        pass
