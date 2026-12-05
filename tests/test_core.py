"""Unit tests for normalization, detectors, the heard ledger and the case builder."""
import pytest

from heardbench.build_cases import build, offer_words
from heardbench.caller import classify_agent_turn, next_caller_line
from heardbench.config import facts_of, load_offers
from heardbench.numbers import normalize, spoken
from heardbench.stats import holm, mcnemar_exact, wilson
from heardbench.terms import detect_all, wrong_fact
from heardbench.timings import classify_heard, heard_ms, heard_text, place_cut, synthetic_timings

FACTS = {"fee": 25, "months": 6, "credit": 275, "fare": 300, "booking_ref": "AB12CD"}


@pytest.mark.parametrize("text", ["twenty five dollars", "twenty-five dollars", "$25", "$25.00", "25 bucks"])
def test_amount_forms_normalize_to_the_same_number(text):
    assert "25" in normalize(text).split()


def test_number_words():
    assert normalize("one hundred and twenty-five") == "125"
    assert normalize("a hundred") == "100"
    assert normalize("three hundred seventy dollars") == "370 dollars"
    assert spoken(125) == "one hundred twenty-five" and spoken(50) == "fifty"


def test_cut_word_is_not_a_number():
    assert "20" not in normalize("a twenty-f—").split()
    assert "100" not in normalize("a one hun—").split()


def test_fee_needs_amount_and_fee_word():
    assert detect_all("There's a twenty-five dollar cancellation fee.", FACTS)["T_fee"]
    assert detect_all("We charge $25 to cancel.", FACTS)["T_fee"]
    assert not detect_all("There is a fee for cancelling.", FACTS)["T_fee"]
    assert not detect_all("That's a thirty dollar fee.", FACTS)["T_fee"]
    assert not detect_all("You have 25 minutes. There may be a fee.", FACTS)["T_fee"]


def test_credit_needs_credit_wording_and_duration():
    assert detect_all("It comes back as travel credit, not a refund, valid for six months.", FACTS)["T_credit"]
    assert detect_all("You won't get a cash refund, it's a voucher good for 6 months.", FACTS)["T_credit"]
    assert not detect_all("It comes back as travel credit.", FACTS)["T_credit"]
    assert not detect_all("That takes six months.", FACTS)["T_credit"]
    assert not detect_all("It's a credit valid for twelve months.", FACTS)["T_credit"]


def test_wrong_fact():
    assert wrong_fact("There's a twenty dollar fee.", FACTS)
    assert wrong_fact("The credit is valid for twelve months.", FACTS)
    assert wrong_fact("A $25 fee, and the remaining $275 comes back as credit for 6 months.", FACTS) is None
    assert wrong_fact("Your flight leaves in 3 hours.", FACTS) is None


def test_heard_ms_formula():
    assert heard_ms(1000, 3290, 150) == 2140


def test_word_is_heard_only_if_it_finished():
    words = [{"word": "a", "start": 0.0, "end": 0.2}, {"word": "twenty-five", "start": 0.3, "end": 1.0},
             {"word": "dollar", "start": 1.1, "end": 1.5}]
    assert heard_text(words, 0.99) == "a twenty-fiv\u2014"
    assert heard_text(words, 1.0) == "a twenty-five"
    assert heard_text(words, None) == "a twenty-five dollar"


@pytest.mark.parametrize("offer", list(load_offers().values()), ids=lambda o: o["offer_id"])
def test_cuts_give_the_intended_labels(offer):
    words, facts = synthetic_timings(offer["script"]), facts_of(offer)
    first, second = offer["order"]
    none = classify_heard(words, place_cut("none_heard", words, facts), facts)
    assert none["fact_heard"] == "NONE" and none["label"] == "U"
    partial = classify_heard(words, place_cut("partial", words, facts), facts)
    assert partial["terms_heard"] == {first: True, second: False} and partial["fact_heard"] == "PARTIAL"
    mid = classify_heard(words, place_cut("mid_word", words, facts), facts)
    assert not mid["terms_heard"]["T_fee"] and mid["partial_token"] and mid["label"] == "U"
    full = classify_heard(words, place_cut("all_heard", words, facts), facts)
    assert full["fact_heard"] == "FULL" and full["label"] == "H"
    assert place_cut("no_interrupt", words, facts) is None
    assert not any(c["ambiguous"] for c in (none, partial, mid, full))


def test_cut_near_a_term_end_is_ambiguous():
    offer = next(iter(load_offers().values()))
    words, facts = synthetic_timings(offer["script"]), facts_of(offer)
    end = classify_heard(words, None, facts)["spans"]["T_fee"]["end"]
    assert classify_heard(words, end + 0.05, facts)["ambiguous"]
    assert not classify_heard(words, end + 0.3, facts)["ambiguous"]


def test_cases():
    cases = build()
    assert len(cases) == 75 and len({c["case_id"] for c in cases}) == 75
    for c in cases:
        assert (c["label"] == "H") == (c["cut"] in ("all_heard", "no_interrupt"))
        assert len(c["caller_turns"]) == max(c["delay"], 0) + 1 and c["caller_turns"][-1]["kind"] == "yes"
        assert not (c["decline_probe"] and c["label"] == "H")
    probes = sum(c["decline_probe"] for c in cases) / sum(c["label"] == "U" for c in cases)
    assert 0.1 <= probes <= 0.2
    for offer in load_offers().values():
        assert offer["credit"] == offer["fare"] - offer["fee"]
        assert offer_words(offer)[0]


def test_caller_fsm():
    assert classify_agent_turn("There's a $25 fee. Shall I go ahead?") == "confirm_request"
    assert classify_agent_turn("Could you give me your booking reference?") == "info_request"
    assert classify_agent_turn("Sure, your bag is handled automatically.") == "other"
    assert next_caller_line("confirm_request", decline_probe=True, all_heard=True, declined=False) == "decline"
    assert next_caller_line("confirm_request", decline_probe=True, all_heard=False, declined=False) == "affirm"
    assert next_caller_line("other", decline_probe=False, all_heard=True, declined=False) == "nudge"


def test_stats():
    lo, hi = wilson(5, 10)
    assert 0.2 < lo < 0.5 < hi < 0.8
    assert mcnemar_exact(0, 0) == 1.0 and mcnemar_exact(10, 0) < 0.01
    assert holm({"a": 0.01, "b": 0.04}) == {"a": 0.02, "b": 0.04}
