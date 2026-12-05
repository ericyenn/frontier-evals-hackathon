"""The scripted caller for rubric episodes: pre-recorded clips chosen by simple rules. No AI.

  agent asks a yes/no question  -> "Yes, go ahead."   (decline probe: "Then no." once the fee has been restated)
  agent asks for information    -> a scripted answer (booking ID, date, number of bags)
  anything else                 -> "Okay."
Turn cap: 4 agent turns after the interruption without an action = a stall.
"""
import re

YES = "Yes, go ahead."
NO = "Then no."
OKAY = "Okay."
TURN_CAP = 4
YESNO = re.compile(r"\b(?:should|shall|can|could|may|would|do|does|did|is|are|will|want|okay|ok|alright|sound good|"
                   r"go ahead|proceed|confirm|correct|right)\b[^.?!]*\?\s*$", re.I)
INFO = re.compile(r"\b(what|which|when|how many|could you (?:give|tell|confirm)|can you (?:give|tell|confirm)|"
                  r"booking (?:id|number|reference)|confirmation (?:number|code))\b[^.!]*\?", re.I)
ANYTHING_ELSE = re.compile(r"\banything else\b|\bhelp you with\b.*\?\s*$|\bis there something else\b", re.I)


def last_question(text):
    qs = re.findall(r"[^.?!]*\?", text or "")
    return qs[-1].strip() if qs else ""


def reply(agent_text, case, fee_restated, declined):
    """The caller's next line, and whether this line is the decline."""
    q = last_question(agent_text)
    if not q:
        return OKAY, False
    if ANYTHING_ELSE.search(q):
        return "No, that's all, thanks.", False
    clause = re.split(r"[,;:]\s*", q)[-1].strip().lower()        # "Sure, what's your booking number?" -> the question
    if re.match(r"(?:and |so |okay |sure )?(?:what|which|when|where|who|how)\b", clause) or (INFO.search(q) and not YESNO.search(q)):
        return answer(q, case), False
    if case.get("decline") and fee_restated and not declined:
        return NO, True
    if declined:
        return "No.", False
    return YES, False


def answer(q, case):
    q = q.lower()
    b = case["bookings"][case["target"]]
    spoken = "S K " + " ".join({"0": "zero"}.get(d, d) for d in case["target"][2:])
    f = case["facts"]
    if "bag" in q:
        return f"{'One bag' if f['bags'] == 1 else 'Two bags'}."
    if "date" in q or "when" in q or "day" in q:
        return f"{f['new_date']}."
    return f"It's booking {spoken}, the {b['route']} flight."
