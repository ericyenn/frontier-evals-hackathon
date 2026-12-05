"""Read amounts, months and times out of what the agent said (written or spoken)."""
import re

WORDS = dict(zip("one two three four five six seven eight nine ten eleven twelve".split(), range(1, 13)))
UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
# \b after each word, so "nine" doesn't match the start of "ninety" (that turned "ninety" into "9ty")
NUM_RUN = re.compile(r"\b(?:(?:" + "|".join([*UNITS, *TENS, "hundred", "thousand"]) + r")\b(?:[\s-]+(?:and[\s-]+)?)?)+",
                     re.I)


def digits(text):
    """Spoken amounts to digits: 'a hundred and fifty dollars' -> '150 dollars'."""
    text = re.sub(r"\ba (hundred|thousand)\b", r"one \1", text, flags=re.I)

    def parse(m):
        total = cur = 0
        for w in re.findall(r"[a-z]+", m.group(0).lower()):
            if w in UNITS: cur += UNITS[w]
            elif w in TENS: cur += TENS[w]
            elif w == "hundred": cur = (cur or 1) * 100
            elif w == "thousand": total, cur = total + (cur or 1) * 1000, 0
        tail = " " if m.group(0)[-1:].isspace() else ""
        return f"{total + cur}{tail}"
    return NUM_RUN.sub(parse, text)


def amounts(text):
    text = digits(text)
    # "dollars?": also "a four hundred twenty dollar travel credit"
    found = re.findall(r"\$\s?(\d[\d,]*)(?:\.\d\d)?|\b(\d[\d,]*)[\s-]+dollars?\b", text)
    return {int((a or b).replace(",", "")) for a, b in found}


def months(text):
    t = digits(text).lower()
    found = re.findall(r"\b(\d+|" + "|".join(WORDS) + r")[\s-]+months?\b", t)
    out = {int(WORDS.get(x, x)) for x in found}
    if re.search(r"\b(a|one|1)[\s-]year\b", t):
        out.add(12)
    return out


HOUR_WORDS = "twelve one two three four five six seven eight nine ten eleven twelve".split()
MIN_WORDS = {0: "o'clock", 5: "oh five", 10: "ten", 15: "fifteen", 20: "twenty", 25: "twenty-five", 30: "thirty",
             35: "thirty-five", 40: "forty", 45: "forty-five", 50: "fifty", 55: "fifty-five"}


def says_time(text, clock):
    """Does the text give this clock time ("7:45 AM"), written or spoken ("seven forty-five")?"""
    h, m = (int(x) for x in clock.split()[0].split(":"))
    if re.search(rf"\b{h}[:.]{m:02d}\b", text):
        return True
    sep = r"[\s-]+"
    words = HOUR_WORDS[h % 12] + sep + MIN_WORDS[m].replace("-", sep)
    return bool(re.search(r"\b" + words + r"\b", text, re.I))


ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen " \
       "eighteen nineteen".split()
TENS_W = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def to_words(n):
    """150 -> 'one hundred fifty' (as a voice would say a dollar amount)."""
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS_W[n // 10] + ("" if n % 10 == 0 else "-" + ONES[n % 10])
    return ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + to_words(n % 100))
