"""Lab values, performance scores and age: a cue, a comparison, a number."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..criteria import Line
from ..schema import LESS_IS_BETTER, Criterion
from .numbers import NUM, UNIT, clause_around, clean_number, comparator, to_number, unit_text


@dataclass(frozen=True)
class Numeric:
    variable: str
    cue: str
    default_unit: str = ""


NUMERIC = [
    Numeric("anc", r"\b(?:absolute\s+)?neutrophils?(?:\s+count)?\b|\bANC\b|absolute\s+value\s+of\s+neutrophils|granulocytes?(?:\s+count)?", "10^9/L"),
    Numeric("platelets", r"\bplatelets?(?:\s+count)?\b|\bPLT\b", "10^9/L"),
    Numeric("hemoglobin", r"(?<!glycated\s)(?<!glycosylated\s)\bh(?:a)?emoglobin\b(?!\s*A1c)|\bHgb\b|\bHb\b", "g/dL"),
    # Kidney eGFR and the EGFR receptor differ only in the case of one letter,
    # and in a lung-cancer corpus the receptor is far more common. Matching
    # case-insensitively turned "EGFR, VEGFR antibodies within 4 weeks" into a
    # creatinine clearance of 4 weeks.
    Numeric("creatinine_clearance", r"creatinine\s+clearance|\bCrCl\b|\bCLcr\b|(?-i:\beGFR\b)|(?-i:\bGFR\b)|glomerular\s+filtration", "mL/min"),
    Numeric("serum_creatinine", r"(?<!protein/)(?<!protein to )(?:serum\s+)?creatinine(?!\s+(?:clearance|ratio))\b|\bSCr\b", "x ULN"),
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


# "Platelets ≥ 100,000" states no unit and needs none: nobody has 100,000
# billion in a litre. Above the first number the second is the unit meant.
_NO_UNIT_ABOVE = {"anc": (50, "/mm3"), "platelets": (2000, "/mm3"), "hemoglobin": (25, "g/L"), "albumin": (10, "g/L")}
# "Must not have a QTc > 470", "without a prolonged QTc > 460": the limit is the
# other side of the comparison.
_DENIED = re.compile(r"\b(?:no|not|without|absence\s+of|free\s+of)\b[^.;:]{0,90}$", re.I)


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
        for number in re.finditer(NUM + UNIT, window, re.I):
            value = to_number(number.group(1))
            if value is None:
                continue
            before = window[:number.start()]
            if re.search(r"[;]", before):
                break
            op = comparator(text[:end] + before, window[number.end():])
            if op is None:
                continue
            if op in (">", ">=") and spec.variable in LESS_IS_BETTER and line.section == "inclusion" \
                    and _DENIED.search(text[:start]):
                op = "<=" if op == ">" else "<"
            unit = unit_text(number.group(0)[len(number.group(1)):])
            above, meant = _NO_UNIT_ABOVE.get(spec.variable, (value, ""))
            unit = unit or (meant if value > above else "") or spec.default_unit
            is_time = bool(re.search(r"day|week|month|year|wk|yr", unit, re.I))
            if spec.variable == "life_expectancy_weeks" and not is_time:
                continue
            if spec.variable != "life_expectancy_weeks" and is_time:
                continue                  # a lab value never carries a duration
            raw = clause_around(text, start, end + number.end())
            out.append(Criterion(line.section, spec.variable, op, clean_number(value),
                                 unit, raw, 0.9 if unit else 0.75, source="rules"))
            taken.add(spec.variable)
            break
    return out


_CREATININE = r"(?:creatinine(?!\s*(?:clearance|CL\b|ratio))|\bS?Cr\b)"
_CLEARANCE = r"(?:creatinine\s+(?:clearance|CL\b)|\bCr?CL\b|\bCCr\b|\bCLcr\b|(?-i:\be?GFR\b)|glomerular|clearance)"


def _offered(first: str, second: str) -> str:
    """"first ... or ... second", in one clause and with no "and" between them."""
    step = r"(?:(?!\band\b(?!\s*/\s*or)|;|\.\s|" + second + r").)"
    return first + step + r"{0,140}?\bor\b" + step + r"{0,60}?" + second


_EITHER = (
    ({"serum_creatinine", "creatinine_clearance"},
     re.compile(_offered(_CREATININE, _CLEARANCE) + "|" + _offered(_CLEARANCE, _CREATININE), re.I)),
    ({"ecog", "karnofsky"},
     re.compile(_offered(r"(?:\bECOG\b|performance\s+status|\bPS\b)", r"(?:karnofsky|\bKPS\b)")
                + "|" + _offered(r"(?:karnofsky|\bKPS\b)", r"(?:\bECOG\b)")
                + r"|\bECOG\b\)?[^;()]{0,80}\(\s*(?:or\s+)?(?:karnofsky|KPS)", re.I)),
)


def mark_either(line: Line, records: list[Criterion]) -> None:
    """Under an exclusion heading "A or B" turns away on each, so nothing is marked there."""
    if line.section == "exclusion":
        return
    for names, offered in _EITHER:
        if offered.search(line.text):
            for record in records:
                record.either = record.either or record.variable in names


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
    r"(?P<body>(?:≤|<=|=<|<|≥|>=|>|(?:greater|higher|more|less|lower)\s+than|of|score|is|:|\(|\s|ps|status)*\s*"
    r"[0-4](?:\s*(?:-|–|~|to|or|and|,|/)\s*[0-4])*(?:\s*(?:,\s*)?(?:or|and)\s*[0-4])?)", re.I)


def ecog_records(line: Line) -> list[Criterion]:
    match = _ECOG.search(line.text)
    if not match:
        return []
    body = match.group("body")
    digits = [int(d) for d in re.findall(r"[0-4]", body)]
    if not digits:
        return []
    or_equal = "=" if re.search(r"\bequals?\s+(?:to\s+)?or\s*$", line.text[:match.start("body")], re.I) else ""
    if re.search(r"≥|>=", body) or re.match(r"\s*or\s+(?:higher|greater|more|above|worse)\b", line.text[match.end():], re.I):
        op, value = ">=", digits[0]
    elif re.search(r">|(?:greater|higher|more)\s+than", body, re.I):
        op, value = ">" + or_equal, digits[0]
    elif re.search(r"<(?!=)|(?:less|lower)\s+than", body, re.I) and not re.search(r"≤|<=|=<", body):
        op, value = "<" + or_equal, digits[0]
    elif line.section == "exclusion" and len(set(digits)) > 1:
        op, value = ">=", min(digits)                # "performance status of 2-4" names who is turned away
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
