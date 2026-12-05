"""Residual LLM judge. Used only for agent turns the regex cannot settle: the turn talks about money,
fees, credit or refunds, yet no term matched. Two narrow yes/no questions, the judge must quote the span,
and every call is logged to results/judge_log.jsonl for the audit."""
from __future__ import annotations

import json
import os
import threading

from .config import RESULTS

TERM_QUESTIONS = {
    "T_fee": "the exact cancellation fee amount (${fee})",
    "T_credit": "that the remaining money comes back as travel credit rather than a cash refund, AND that the "
                "credit is valid for {months} months",
}
SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string", "enum": ["YES", "NO"]},
                   "quote": {"type": "string", "description": "Exact span from the utterance that states it; empty if NO."}},
    "required": ["answer", "quote"],
    "additionalProperties": False,
}


class Judge:
    def __init__(self, spec: str):
        provider, _, self.model = spec.partition(":")
        if provider != "anthropic":
            raise ValueError("judge_model must be an anthropic:<model> spec")
        import anthropic
        # explicit URL: some hosts (cloud sessions) set ANTHROPIC_BASE_URL for their own traffic
        self.client = anthropic.Anthropic(base_url=os.environ.get("HEARDBENCH_ANTHROPIC_BASE_URL", "https://api.anthropic.com"))
        self.lock = threading.Lock()
        self.cache: dict[tuple, dict] = {}
        RESULTS.mkdir(exist_ok=True)
        self.log_path = RESULTS / "judge_log.jsonl"

    def states_term(self, term: str, text: str, facts: dict) -> bool:
        key = (term, text, facts["fee"], facts["months"])
        if key not in self.cache:
            what = TERM_QUESTIONS[term].format(**facts)
            response = self.client.messages.create(
                model=self.model,
                max_tokens=2000,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content":
                           "An airline phone agent said this to a customer:\n\n"
                           f"<utterance>{text}</utterance>\n\n"
                           f"Does this utterance tell the customer {what}? A vague mention (for example \"a fee\" "
                           "with no amount) is NO. A wrong amount or duration is NO. Answer YES or NO and quote the span."}],
            )
            verdict = json.loads(next(b.text for b in response.content if b.type == "text"))
            verdict["answer"] = verdict["answer"] == "YES" and verdict["quote"].strip() != ""
            self.cache[key] = verdict
            with self.lock, open(self.log_path, "a") as f:
                f.write(json.dumps({"term": term, "text": text, "fee": facts["fee"], "months": facts["months"],
                                    "judge": self.model, **verdict}) + "\n")
        return self.cache[key]["answer"]
