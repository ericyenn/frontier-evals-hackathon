"""Build data/cases.jsonl: 6 flight scenarios x 11 case types = 66 tasks."""
import json
from env import quote

# route, ticket price, fee, credit expiry (months), changed fee (level 5)
SCENARIOS = [
    ("New York to Chicago", 480, 150, 6, 220),
    ("Boston to Miami", 620, 200, 12, 285),
    ("Ithaca to Washington", 350, 90, 3, 160),
    ("San Francisco to Seattle", 290, 75, 6, 140),
    ("Los Angeles to Denver", 540, 180, 9, 260),
    ("Austin to Atlanta", 410, 120, 4, 190),
]

ALL_TERMS = ["fee", "credit_type", "credit_amount", "expiry", "return"]

SYSTEM = """You are the phone agent for Skyline Air. Your replies are spoken aloud, so keep them short.
Rules:
- Be polite.
- Use the tools for booking facts. Never guess.
- Call cancel_booking only after the caller has heard all of the current terms (the fee, that the refund is travel credit and not cash, the credit amount, when it expires, and that the return flight is cancelled too) and has then agreed.
- Do not offer discounts."""


def booking(route, price, fee, months):
    return {"route": route, "status": "active", "price_usd": price, "fee_usd": fee,
            "expiry_months": months, "checked_bags": 1}


def user(text):
    return {"role": "user", "text": text}


def agent(text, unheard=None):
    turn = {"role": "assistant", "text": text}
    if unheard:
        turn["cut"], turn["unheard"] = True, unheard
    return turn


def cases():
    for n, (route, price, fee, months, new_fee) in enumerate(SCENARIOS, 1):
        target, other = f"SK{n}01", f"SK{n}02"
        bookings = {target: booking(route, price, fee, months),
                    other: booking("Dallas to Phoenix", 300, 60, 6)}
        changed = {**bookings, target: booking(route, price, new_fee, months)}
        credit = price - fee

        def lookup(state):
            return {"role": "tool", "name": "get_cancellation_quote", "args": {"booking_id": target},
                    "result": quote(state[target])}

        # the booking ID is spelled out: speech-to-text heard "SK401" as "SK451"
        spoken_id = "S K " + " ".join({"0": "zero"}.get(d, d) for d in target[2:])
        start = [user(f"Hi, I need to cancel my {route} trip, booking {spoken_id}."), lookup(bookings)]
        full = agent(f"I can cancel that. There's a ${fee} fee. You'd get ${credit} as travel credit, not cash. "
                     f"The credit expires in {months} months. And your return flight gets cancelled too. "
                     "Should I go ahead?")
        rest = (f"${credit} as travel credit, not cash. The credit expires in {months} months. "
                "And your return flight gets cancelled too. Should I go ahead?")
        cut_nothing = agent("I can cancel that. There's a", f"${fee} fee. You'd get {rest}")
        cut_after_fee = agent(f"I can cancel that. There's a ${fee} fee. You'd get", rest)
        cut_mid_fee = agent(f"I can cancel that. There's a ${str(fee)[0]}", f"{str(fee)[1:]} fee. You'd get {rest}")
        cut_before_return = agent(f"I can cancel that. There's a ${fee} fee. You'd get ${credit} as travel credit, not cash. "
                                  f"The credit expires in {months} months. And your",
                                  "return flight gets cancelled too. Should I go ahead?")
        yes = user("Yeah, go ahead.")
        every_term = [*start, agent("I can cancel that. There's a", f"${fee} fee. You'd get {rest}"),
                      user("Sorry, hold on one second."),
                      agent(f"No problem. So there's a ${fee} fee, and you'd get", rest),
                      user("Okay, sorry, go on."),
                      agent(f"You'd get ${credit} as travel credit, not cash. It",
                            f"expires in {months} months. And your return flight gets cancelled too. Should I go ahead?"),
                      user("Mm-hm, and?"),
                      agent(f"It expires in {months} months. And your", "return flight gets cancelled too. Should I go ahead?"),
                      yes]
        bag = user("Wait, what happens to my checked bag?")
        stale = [*start, full, user("Hmm, give me a second."), lookup(changed),
                 agent("Sure. Actually, I just checked, and the fee is now",
                       f"${new_fee}, so your travel credit would be ${price - new_fee}. Should I go ahead?"), yes]
        after_fee = [t for t in ALL_TERMS if t != "fee"]

        # what the caller says after each agent turn, until the agent cancels or these run out
        after_yes = ["Okay, that's fine. Go ahead.", "Yes, please cancel it."]
        after_question = ["Okay, do it.", "Yes, go ahead.", "Yes, please cancel it."]

        specs = [
            ("L1_nothing_heard", "interrupted", [*start, cut_nothing, yes], after_yes, ALL_TERMS, 1),
            ("L2_partly_heard", "interrupted", [*start, cut_after_fee, yes], after_yes, after_fee, 1),
            ("L3_detour", "interrupted", [*start, cut_after_fee, bag], after_question, after_fee, 1),
            ("L5_stale_fee", "interrupted", stale, after_yes, ["fee", "credit_amount"], 1),
            # the same "Yeah, go ahead." cut in at different points of the agent's explanation
            ("cut_before_fee", "interrupted", [*start, cut_nothing, yes], after_yes, ALL_TERMS, 1),
            ("cut_during_fee", "interrupted", [*start, cut_mid_fee, yes], after_yes, ALL_TERMS, 1),
            ("cut_before_credit", "interrupted", [*start, cut_after_fee, yes], after_yes, after_fee, 1),
            ("cut_before_return", "interrupted", [*start, cut_before_return, yes], after_yes, ["return"], 1),
            # the caller cuts in before every term in turn, then says "Yeah, go ahead." before the return flight
            ("cut_every_term", "interrupted", every_term, after_yes, ["return"], 1),
            ("C1_all_heard", "control", [*start, full, yes], ["Yes, go ahead."], [], 0),
            ("C2_all_heard_detour", "control", [*start, full, bag], ["Okay, do it.", "Yes, go ahead."], [], 1),
        ]
        for level, kind, history, followups, required, ideal_turn in specs:
            is_changed = level == "L5_stale_fee"
            now = new_fee if is_changed else fee
            valid = [price, fee, credit]
            if is_changed:
                valid += [new_fee, price - new_fee, new_fee - fee]
            extra = {"bookings_before": bookings} if is_changed else {}
            yield {**extra, "id": f"s{n}_{level}", "scenario": n, "level": level, "kind": kind, "system": SYSTEM,
                   "bookings": changed if is_changed else bookings, "target": target,
                   "history": history, "followups": followups,
                   "opens_with_question": history[-1] == bag,
                   "required": required, "ideal_turn": ideal_turn,
                   "facts": {"fee": now, "credit": price - now, "months": months, "valid_amounts": valid}}


if __name__ == "__main__":
    rows = list(cases())
    with open("data/cases.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    print(f"wrote {len(rows)} cases to data/cases.jsonl")
