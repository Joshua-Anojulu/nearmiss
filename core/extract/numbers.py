"""Numbers, comparison words and units, as eligibility sentences write them."""
from __future__ import annotations

import re

NUM = r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12}


def to_number(token: str) -> float | None:
    token = token.strip().lower()
    if token in WORD_NUM:
        return float(WORD_NUM[token])
    try:
        return float(token.replace(",", ""))
    except ValueError:
        return None


def clean_number(value: float):
    return int(value) if float(value).is_integer() else value


# Comparators read from the text immediately before a number. Order matters:
# the two-word forms have to be tried before the single symbols they contain.
_BEFORE = [
    (r"(?:≥|>=|=>|>\s*/\s*=|at\s+least|(?:no|not)\s+(?:less|lower|fewer|shorter)\s+than|not\s+below|minimum(?:\s+of)?|"
     r"greater\s+than\s+or\s+equal\s+to|more\s+than\s+or\s+equal\s+to|equal\s+to\s+or\s+(?:greater|more)\s+than)\s*$", ">="),
    (r"(?:≤|<=|=<|<\s*/\s*=|(?:no|not)\s+(?:more|greater|higher|larger|longer)\s+than|not\s+(?:above|over)|not\s+(?:to\s+)?exceed(?:ing)?|up\s+to|at\s+most|"
     r"maximum(?:\s+of)?|less\s+than\s+or\s+equal\s+to|equal\s+to\s+or\s+less\s+than)\s*$", "<="),
    (r"(?:within\s+the\s+(?:shorter|longer|lesser|greater)\s+of\s+[^;]{0,40}?\bor|"
     r"within(?:\s+the\s+(?:last|past|previous|preceding))?|in\s+the\s+(?:last|past|previous|preceding)|"
     r"<|less\s+than|lower\s+than|below|under|fewer\s+than|shorter\s+than)\s*$", "<"),
    (r"(?:>|greater\s+than|more\s+than|higher\s+than|above|over|exceed(?:s|ing)?|longer\s+than)\s*$", ">"),
]
_AFTER = [
    (r"^\s*(?:\w+\s+){0,2}?or\s+(?:more|greater|higher|above|longer|older)\b", ">="),
    (r"^\s*(?:\w+\s+){0,2}?or\s+(?:less|lower|fewer|below|younger)\b", "<="),
]


def comparator(before: str, after: str = "") -> str | None:
    # "Systemic therapy within at least 2 weeks" is a "within" window.
    tail = re.sub(r"within\s+(?:at\s+least|a\s+minimum\s+of|a\s+(?:period|time|window)\s+of)\s*$", "within ",
                  before[-48:], flags=re.I)
    for pattern, op in _BEFORE:
        if re.search(pattern, tail, re.I):
            return op
    for pattern, op in _AFTER:
        if re.search(pattern, after[:40], re.I):
            return op
    return None


# "/mm3" in all its spellings, a cubic millimetre being a microlitre. The mu is
# the micro sign in some texts and the Greek letter in others.
_MICROLITRE = r"(?:[uµμ]L|mcL|microl(?:it(?:er|re)s?)?\b|mm\s*\^?\s*[3³]|cmm|cubic\s+millimet(?:er|re)s?)"
_PER = r"(?:/|\bper\b)\s*"
_TIMES = r"(?:x|×|х|\*)"                            # the third one is a Cyrillic letter
UNIT = (r"(?:\s*" + _TIMES + r"\s*10\s*\^?\s*\(?\s*[9⁹]\s*\)?\s*(?:cells\s*)?/\s*L"
        r"|\s*" + _TIMES + r"?\s*109\s*(?:cells\s*)?/\s*L"
        r"|\s*" + _TIMES + r"\s*10\s*\^?\s*[3³]\s*(?:cells\s*)?/\s*" + _MICROLITRE +
        r"|\s*(?:cells?\s*|platelets\s*)?" + _PER + _MICROLITRE +
        r"|\s*mm\s*\^?\s*[3³]"
        r"|\s*g\s*/\s*dL|\s*g\s*/\s*L|\s*grams?\s+per\s+lit(?:er|re)|\s*mmol\s*/\s*L|\s*[uµμ]mol\s*/\s*L|\s*mg\s*/\s*d?L"
        r"|\s*mL\s*/\s*min(?:\s*/\s*1\.73\s*m(?:2|²|\^2))?"
        r"|\s*(?:" + _TIMES + r"|times)\s*(?:the\s+)?(?:institutional\s+)?(?:upper\s+limit\s+of\s+(?:the\s+)?normal|ULN)(?:\s*\(ULN\))?"
        r"|\s*ULN"
        r"|\s*%|\s*percent|\s*ms(?:ec)?\b"
        r"|\s*(?:days?|weeks?|wks?|months?|years?|yrs?)\b)?")


def unit_text(raw: str) -> str:
    u = raw.strip()
    u = re.sub(r"\s+", " ", u)
    if re.search(r"upper\s+limit|ULN", u, re.I):
        return "x ULN"
    return u


# "4 weeks", "six months", "14-day"
DURATION = re.compile(
    r"(?P<num>\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|twelve)\s*"
    r"(?:-|to)?\s*(?:\d+\s*)?(?P<unit>days?|weeks?|wks?|months?|years?|yrs?)\b", re.I)


def clause_around(text: str, start: int, end: int) -> str:
    """The smallest span around [start, end) bounded by ; or sentence breaks."""
    left = max(text.rfind(";", 0, start), text.rfind(". ", 0, start))
    right_candidates = [p for p in (text.find(";", end), text.find(". ", end)) if p != -1]
    right = min(right_candidates) if right_candidates else len(text)
    return text[left + 1 if left >= 0 else 0: right].strip(" ;.")


def outside_brackets(text: str) -> str:
    """The text with every bracketed span blanked, so positions still line up."""
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", lambda m: " " * len(m.group(0)), text)
    return text
