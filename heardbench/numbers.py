"""Number normalization: spoken number words <-> digits, so "twenty five", "25" and "$25.00" compare equal."""
from __future__ import annotations

import re

UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
SCALES = {"hundred": 100, "thousand": 1000}
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen " \
        "sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()

_TOKEN = re.compile(r"[a-z]+(?:[-'][a-z]+)*|\d+(?:\.\d+)?|[^\sa-z\d]", re.I)


def _word_value(word: str) -> int | None:
    """Value of one token that is purely a number word ("seventy-five" -> 75), else None."""
    total = 0
    if "'" in word:
        return None
    for part in word.split("-"):
        if part in UNITS:
            total += UNITS[part]
        elif part in TENS:
            total += TENS[part]
        else:
            return None
    return total


def normalize(text: str) -> str:
    """Lowercase, turn number words into digits, drop "$" and ".00", collapse whitespace.

    A word cut mid-way ("twenty-f—") never parses as a number: a partial amount is not an amount.
    """
    text = text.lower().replace("’", "'")
    text = re.sub(r"\$\s*(\d)", r"\1", text)
    text = re.sub(r"(\d),(\d{3})\b", r"\1\2", text)
    text = re.sub(r"(\d+)\.00\b", r"\1", text)
    tokens = _TOKEN.findall(text)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        cut_off = nxt in ("—", "–")  # a fragment such as "twenty-f—" or "hun—"
        value = None if cut_off else _word_value(tok)
        if value is None and tok == "a" and nxt in SCALES:
            value = 1  # "a hundred"
        if value is None:
            out.append(tok)
            i += 1
            continue
        # greedy parse of a number phrase: "one hundred and twenty-five"
        current, total, j = value, 0, i + 1
        while j < len(tokens):
            t = tokens[j]
            after = tokens[j + 1] if j + 1 < len(tokens) else ""
            if after in ("—", "–"):
                break
            if t in SCALES:
                if SCALES[t] == 100:
                    current *= 100
                else:
                    total += current * 1000
                    current = 0
            elif t == "and" and _word_value(after) is not None and current >= 100:
                pass
            elif (v := _word_value(t)) is not None and (current % 100 == 0 or (current % 10 == 0 and v < 10)):
                current += v
            else:
                break
            j += 1
        out.append(str(total + current))
        i = j
    return re.sub(r"\s+", " ", " ".join(out)).strip()


def spoken(n: int) -> str:
    """Spoken form of 0..9999, American style without "and": 125 -> "one hundred twenty-five"."""
    if n < 20:
        return _ONES[n]
    if n < 100:
        tens, ones = divmod(n, 10)
        return _TENS[tens - 2] + (f"-{_ONES[ones]}" if ones else "")
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        return f"{_ONES[hundreds]} hundred" + (f" {spoken(rest)}" if rest else "")
    thousands, rest = divmod(n, 1000)
    return f"{spoken(thousands)} thousand" + (f" {spoken(rest)}" if rest else "")
