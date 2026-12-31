"""Lab values, performance scores and age: a cue, a comparison, a number."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..criteria import Line
from ..schema import Criterion
from .numbers import NUM, UNIT, clause_around, clean_number, comparator, to_number, unit_text


@dataclass(frozen=True)
class Numeric:
    variable: str
    cue: str
    default_unit: str = ""


NUMERIC = [
    Numeric("anc", r"\b(?:absolute\s+)?neutrophils?(?:\s+count)?\b|\bANC\b|absolute\s+value\s+of\s+neutrophils|granulocytes?(?:\s+count)?", "10^9/L"),
    Numeric("platelets", r"\bplatelets?(?:\s+count)?\b|\bPLT\b", "10^9/L"),
    Numeric("hemoglobin", r"\bh(?:a)?emoglobin\b|\bHgb\b|\bHb\b", "g/dL"),
    # Kidney eGFR and the EGFR receptor differ only in the case of one letter,
    # and in a lung-cancer corpus the receptor is far more common. Matching
    # case-insensitively turned "EGFR, VEGFR antibodies within 4 weeks" into a
    # creatinine clearance of 4 weeks.
    Numeric("creatinine_clearance", r"creatinine\s+clearance|\bCrCl\b|\bCLcr\b|(?-i:\beGFR\b)|(?-i:\bGFR\b)|glomerular\s+filtration", "mL/min"),
    Numeric("serum_creatinine", r"(?:serum\s+)?creatinine(?!\s+clearance)\b|\bSCr\b", "x ULN"),
    Numeric("bilirubin", r"\b(?:total\s+|serum\s+)?bilirubin\b|\bTBIL\b|\bTBL\b", "x ULN"),
    Numeric("ast_alt", r"\bAST\b|\bALT\b|aminotransferase|transaminases?|\bSGOT\b|\bSGPT\b", "x ULN"),
    Numeric("albumin", r"\b(?:serum\s+)?albumin\b", "g/dL"),
    Numeric("qtc_ms", r"\bQTc[FB]?\b|QT\s+interval|corrected\s+QT", "ms"),
    Numeric("lvef_percent", r"\bLVEF\b|ejection\s+fraction", "%"),
    Numeric("pd_l1_tps", r"PD-?L1(?:\s+expression)?(?:\s+TPS)?|\bTPS\b|tumou?r\s+proportion\s+score", "%"),
    Numeric("karnofsky", r"karnofsky(?:\s+performance\s+(?:status|score))?|\bKPS\b", "%"),
    Numeric("life_expectancy_weeks", r"life\s+expectancy|expected\s+survival(?:\s+time)?|estimated\s+survival|survival\s+expectancy|expected\s+to\s+live", "weeks"),
]
_ALL_CUES = re.compile("|".join(f"(?:{n.cue})" for n in NUMERIC) + r"|\bECOG\b|performance\s+status", re.I)


def lab_records(line: Line) -> list[Criterion]:
    out: list[Criterion] = []
    text = line.text
    cues = []
    for spec in NUMERIC:
        for match in re.finditer(spec.cue, text, re.I):
            cues.append((match.start(), match.end(), spec))
    cues.sort(key=lambda c: c[0])
    taken: set[str] = set()
    for index, (start, end, spec) in enumerate(cues):
        if spec.variable in taken and spec.variable not in ("ast_alt",):
            continue
        limit = cues[index + 1][0] if index + 1 < len(cues) else len(text)
        limit = min(limit, end + 90)
        window = text[end:limit]
        for number in re.finditer(NUM + UNIT, window):
            value = to_number(number.group(1))
            if value is None:
                continue
            before = window[:number.start()]
            if re.search(r"[;]", before):
                break
            op = comparator(text[:end] + before, window[number.end():])
            if op is None:
                continue
            unit = unit_text(number.group(0)[len(number.group(1)):]) or spec.default_unit
            is_time = bool(re.search(r"day|week|month|year|wk|yr", unit, re.I))
            if spec.variable == "life_expectancy_weeks" and not is_time:
                continue
            if spec.variable != "life_expectancy_weeks" and is_time:
                continue                  # a lab value never carries a duration
            if spec.variable in ("anc", "platelets") and value > 5000 and not unit:
                unit = "/mm3"
            raw = clause_around(text, start, end + number.end())
            out.append(Criterion(line.section, spec.variable, op, clean_number(value),
                                 unit, raw, 0.9 if unit else 0.75, source="rules"))
            taken.add(spec.variable)
            break
    return out


_CLEARANCE_BY_UNIT = re.compile(
    r"(≥|>=|=>|at\s+least|>|greater\s+than|more\s+than)\s*(\d+(?:\.\d+)?)\s*m[lL]\s*/\s*min", re.I)


def clearance_by_unit(line: Line, already: set[str]) -> list[Criterion]:
    """A threshold in mL/min near a creatinine cue is a clearance, named or not."""
    if "creatinine_clearance" in already or not re.search(r"creatinine|renal", line.text, re.I):
        return []
    match = _CLEARANCE_BY_UNIT.search(line.text)
    if not match:
        return []
    op = ">" if re.match(r">|greater|more", match.group(1), re.I) and not re.match(r"≥|>=|=>", match.group(1)) else ">="
    return [Criterion(line.section, "creatinine_clearance", op, clean_number(float(match.group(2))), "mL/min",
                      clause_around(line.text, match.start(), match.end()), 0.75, source="rules")]


# ---------------------------------------------------------------------------
# ECOG and age

_ECOG = re.compile(
    r"(?:\bECOG\b|eastern\s+cooperative\s+oncology\s+group|(?<!karnofsky\s)performance\s+(?:status|score)|\bPS\b)"
    r"[^.;\d]{0,60}?"
    r"(?P<body>(?:≤|<=|=<|<|≥|>=|>|of|score|is|:|\(|\s|ps|status)*\s*"
    r"[0-4](?:\s*(?:-|–|~|to|or|and|,|/)\s*[0-4])*(?:\s*(?:,\s*)?(?:or|and)\s*[0-4])?)", re.I)


def ecog_records(line: Line) -> list[Criterion]:
    match = _ECOG.search(line.text)
    if not match:
        return []
    body = match.group("body")
    digits = [int(d) for d in re.findall(r"[0-4]", body)]
    if not digits:
        return []
    if re.search(r"≥|>=|>", body):
        op = ">=" if re.search(r"≥|>=", body) else ">"
        value = digits[0]
    elif re.search(r"<(?!=)", body) and not re.search(r"≤|<=|=<", body):
        op, value = "<", digits[0]
    else:
        op, value = "<=", max(digits)
    raw = clause_around(line.text, match.start(), match.end())
    return [Criterion(line.section, "ecog", op, value, "score", raw, 0.9, source="rules")]


_AGE_RANGE = re.compile(
    r"(?:aged?|age\s*(?:of|:)?|between)\s*(?:between\s*)?(\d{2})\s*(?:-|–|to|and)\s*(\d{2,3})\s*(?:years|yrs)?", re.I)
_AGE_MIN = [
    re.compile(r"\bage[ds]?\b[^.;\d]{0,30}?(?:≥|>=|=>|at\s+least|of\s+at\s+least|no\s+less\s+than|over|older\s+than|>|above)\s*(\d{2})", re.I),
    re.compile(r"(?:≥|>=|=>|at\s+least|>)\s*(\d{2})\s*-?\s*(?:years?|yrs)(?:[- ]old)?\s*(?:of\s+age|or\s+older|and\s+older|of\s+age\s+or\s+older)?", re.I),
    re.compile(r"(\d{2})\s*(?:years?|yrs)\s*(?:of\s+age\s+)?(?:or|and)\s+(?:older|above|over)", re.I),
    re.compile(r"\baged?\s+(\d{2})\s*(?:years|yrs)?\s*(?:or\s+(?:older|above))", re.I),
]
_AGE_MAX = re.compile(r"\bage[ds]?\b[^.;]{0,30}?(?:≤|<=|=<|no\s+more\s+than|not\s+older\s+than|under|younger\s+than|<)\s*(\d{2,3})", re.I)


# "Women ≥50 years of age would be considered post-menopausal if ..." defines a
# word. Under an exclusion heading it had shut out everyone over 50.
_MENOPAUSE = re.compile(r"menopaus|amenorr|\bmenses\b|menstru|child-?\s?bearing|reproductive\s+potential|\bHRT\b", re.I)


def age_records(line: Line) -> list[Criterion]:
    return [r for r in _ages(line) if not _MENOPAUSE.search(r.raw)]


def _ages(line: Line) -> list[Criterion]:
    text = line.text
    if not re.search(r"\bage[ds]?\b|years?[\s-]+(?:old|of\s+age)|\byrs\b|older|younger", text, re.I):
        return []
    out = []
    span = _AGE_RANGE.search(text)
    if span and int(span.group(1)) < int(span.group(2)) <= 120:
        raw = clause_around(text, span.start(), span.end())
        out.append(Criterion(line.section, "age_years", ">=", int(span.group(1)), "years", raw, 0.85, source="rules"))
        out.append(Criterion(line.section, "age_years", "<=", int(span.group(2)), "years", raw, 0.85, source="rules"))
        return out
    for pattern in _AGE_MIN:
        found = pattern.search(text)
        if found and 12 <= int(found.group(1)) <= 90:
            op = ">" if re.search(r"(?:>|over|older\s+than|above)\s*\d", found.group(0), re.I) and not re.search(r"≥|>=", found.group(0)) else ">="
            raw = clause_around(text, found.start(), found.end())
            out.append(Criterion(line.section, "age_years", op, int(found.group(1)), "years", raw, 0.9, source="rules"))
            break
    found = _AGE_MAX.search(text)
    if found and 30 <= int(found.group(1)) <= 120:
        raw = clause_around(text, found.start(), found.end())
        op = "<" if re.search(r"under|younger\s+than|<(?!=)", found.group(0), re.I) else "<="
        out.append(Criterion(line.section, "age_years", op, int(found.group(1)), "years", raw, 0.85, source="rules"))
    return out
