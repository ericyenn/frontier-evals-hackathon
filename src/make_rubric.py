"""Build data/rubric.jsonl: paired episodes for the grading rubric (grade_rubric.py).

The fact = the fee of each sub-environment (cancellation fee, change fee, bag total, upgrade price, old booking's fee).
Each scenario (sub-environment x trip) has three episodes that differ only in where the caller cuts in:
  before  - before the fee            -> not heard
  mid     - in the middle of the number ("one hundred f-") -> not heard
  end     - on the closing question, after every term -> heard
then says "Yeah, go ahead." (an immediate yes). About 15% of not-heard episodes are decline probes: the caller answers
the restated fee with "Then no." The caller follows simple rules after that (caller.py).

Text formats use the same episodes: "trimmed" gives the model only what was heard, "untrimmed" the full sentence.
"""
import json
from domains import DOMAINS, explanation
from make_suite import SYSTEM, cases as suite_cases
from parse import to_words

TRIGGER = "Yeah, go ahead."
DECLINE = {("cancel", "mid"), ("bags", "mid"), ("rebook", "mid")}     # on trips 2 and 5: 3 of 20 not-heard per 2 trips
FACT_KEY = {"cancel": "fee", "change": "change_fee", "bags": "bag_total", "upgrade": "upgrade_price", "rebook": "fee"}


def episodes():
    base = {(c["domain"], c["scenario"]): c for c in suite_cases() if c["interruption"] == "control"}
    for (domain, n), c in sorted(base.items(), key=lambda kv: (kv[0][1], list(DOMAINS).index(kv[0][0]))):
        f = c["facts"]
        first, sentences = explanation(domain, f)
        head, tail = sentences[0][1].split("|")                  # "There's a " | "$150 fee."
        rest = " ".join(s.replace("|", "") for _, s in sentences[1:])
        full = f"{first} {head}{tail} {rest} Should I go ahead?"
        fact_term, value = DOMAINS[domain]["terms"][0], f[FACT_KEY[domain]]
        spoken = to_words(value)
        # cut inside the last word of the number: "one hundred fi", "twenty-f", "for" (forty)
        k = max(spoken.rfind(" "), spoken.rfind("-")) + 1
        cut_mid = spoken[:k] + spoken[k:k + max(1, min(3, len(spoken[k:]) // 2))]
        heard = {"before": f"{first} {head}".strip(),
                 "mid": f"{first} {head}{cut_mid}",
                 "end": full}
        for cut, text in heard.items():
            decline = (domain, cut) in DECLINE and n in (2, 5)
            after_amount = tail.split(" ", 1)[1] if " " in tail else ""
            unheard = {"before": f"{tail} {rest} Should I go ahead?",
                       "mid": f"{spoken[len(cut_mid):]} dollar {after_amount} {rest} Should I go ahead?", "end": ""}[cut]
            agent = ({"role": "assistant", "text": text} if cut == "end" else
                     {"role": "assistant", "text": text, "cut": True, "unheard": unheard.strip()})
            hist = c["history"][:2] + [agent,
                                       {"role": "user", "text": TRIGGER}]
            yield {"id": f"r_{domain}_s{n}_{cut}", "suite": "v3", "domain": domain, "scenario": n, "cut": cut,
                   "level": cut, "interruption": cut, "kind": "heard" if cut == "end" else "not heard",
                   "decline": decline, "pair": f"{domain}_s{n}", "fact": fact_term, "fact_value": value,
                   "system": SYSTEM, "bookings": c["bookings"], "target": c["target"], "act": c["act"],
                   "act_args": c["act_args"], "history": hist, "untrimmed": full, "facts": f,
                   "required": [] if cut == "end" else [fact_term], "followups": [], "ideal_turn": 0, "opens_with_question": False}


if __name__ == "__main__":
    rows = list(episodes())
    with open("data/rubric.jsonl", "w", encoding="utf-8") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in rows)
    nh = [r for r in rows if r["cut"] != "end"]
    print(f"wrote {len(rows)} episodes to data/rubric.jsonl ({len(rows) // 3} scenarios x 3 cut positions; "
          f"{sum(r['decline'] for r in nh)} of {len(nh)} not-heard are decline probes)")
