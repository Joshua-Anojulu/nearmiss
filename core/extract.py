"""Eligibility text to criterion records.

Two extractors behind one interface:

`RuleExtractor` is deterministic and offline. It handles the criteria that are
written formulaically: lab thresholds, ECOG, age, life expectancy, the timing
rules ("within 4 weeks before the first dose"), common biomarkers and prior
therapies. It is the baseline, it powers the demo without credentials, and it
is what `eval.py` scores by default.

`ClaudeExtractor` sends a trial's criteria to the Anthropic API and asks for
the same records. It is what the spec describes. It needs ANTHROPIC_API_KEY,
which is read from the environment and never stored.

Neither is trusted. Every record either one produces goes through
`verify.py`, which re-reads the record against its raw sentence without a
model, and a record that does not survive that is excluded from scoring
rather than believed.

The rule extractor was developed only on trials outside the labelled holdout
in data/label_task.json, so its score on that holdout is a score on text it
was not tuned against.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

from .criteria import Line, split
from .schema import Criterion, validate

# ---------------------------------------------------------------------------
# numbers, comparators, units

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
    (r"(?:≥|>=|=>|>\s*/\s*=|at\s+least|no\s+less\s+than|not\s+less\s+than|minimum(?:\s+of)?|"
     r"greater\s+than\s+or\s+equal\s+to|more\s+than\s+or\s+equal\s+to|equal\s+to\s+or\s+(?:greater|more)\s+than)\s*$", ">="),
    (r"(?:≤|<=|=<|<\s*/\s*=|no\s+more\s+than|not\s+more\s+than|no\s+longer\s+than|not\s+longer\s+than|not\s+(?:to\s+)?exceed(?:ing)?|up\s+to|at\s+most|"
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


UNIT = (r"(?:\s*(?:x|×|\*)\s*10\s*\\?\^?\s*\(?\s*9\s*\)?\s*(?:cells\s*)?/\s*L"
        r"|\s*(?:x|×|\*)?\s*109\s*/\s*L"
        r"|\s*(?:x|×|\*)\s*10\s*\\?\^?\s*3\s*(?:cells\s*)?/\s*(?:µL|uL|mcL|mm3|mm\^3|mm³|microliter)"
        r"|\s*(?:cells\s*)?/\s*(?:µL|uL|mcL|mm3|mm\^3|mm³|cmm|microliter)"
        r"|\s*g\s*/\s*dL|\s*g\s*/\s*L|\s*mmol\s*/\s*L|\s*µmol\s*/\s*L|\s*umol\s*/\s*L|\s*mg\s*/\s*dL"
        r"|\s*mL\s*/\s*min(?:\s*/\s*1\.73\s*m(?:2|²|\^2))?"
        r"|\s*(?:x|×|\*|times)\s*(?:the\s+)?(?:institutional\s+)?(?:upper\s+limit\s+of\s+(?:the\s+)?normal|ULN)(?:\s*\(ULN\))?"
        r"|\s*ULN"
        r"|\s*%|\s*percent|\s*ms(?:ec)?\b"
        r"|\s*(?:days?|weeks?|wks?|months?|years?|yrs?)\b)?")


def unit_text(raw: str) -> str:
    u = raw.strip()
    u = re.sub(r"\s+", " ", u)
    if re.search(r"upper\s+limit|ULN", u, re.I):
        return "x ULN"
    return u


# ---------------------------------------------------------------------------
# lab and score thresholds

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


def _numeric_records(line: Line) -> list[Criterion]:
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
            raw = _clause(text, start, end + number.end())
            out.append(Criterion(line.section, spec.variable, op, clean_number(value),
                                 unit, raw, 0.9 if unit else 0.75, source="rules"))
            taken.add(spec.variable)
            break
    return out


_CLEARANCE_BY_UNIT = re.compile(
    r"(≥|>=|=>|at\s+least|>|greater\s+than|more\s+than)\s*(\d+(?:\.\d+)?)\s*m[lL]\s*/\s*min", re.I)


def _clearance_by_unit(line: Line, already: set[str]) -> list[Criterion]:
    """A threshold in mL/min near a creatinine cue is a clearance, named or not."""
    if "creatinine_clearance" in already or not re.search(r"creatinine|renal", line.text, re.I):
        return []
    match = _CLEARANCE_BY_UNIT.search(line.text)
    if not match:
        return []
    op = ">" if re.match(r">|greater|more", match.group(1), re.I) and not re.match(r"≥|>=|=>", match.group(1)) else ">="
    return [Criterion(line.section, "creatinine_clearance", op, clean_number(float(match.group(2))), "mL/min",
                      _clause(line.text, match.start(), match.end()), 0.75, source="rules")]


def _clause(text: str, start: int, end: int) -> str:
    """The smallest span around [start, end) bounded by ; or sentence breaks."""
    left = max(text.rfind(";", 0, start), text.rfind(". ", 0, start))
    right_candidates = [p for p in (text.find(";", end), text.find(". ", end)) if p != -1]
    right = min(right_candidates) if right_candidates else len(text)
    return text[left + 1 if left >= 0 else 0: right].strip(" ;.")


# ---------------------------------------------------------------------------
# ECOG and age

_ECOG = re.compile(
    r"(?:\bECOG\b|eastern\s+cooperative\s+oncology\s+group|(?<!karnofsky\s)performance\s+(?:status|score)|\bPS\b)"
    r"[^.;\d]{0,60}?"
    r"(?P<body>(?:≤|<=|=<|<|≥|>=|>|of|score|is|:|\(|\s|ps|status)*\s*"
    r"[0-4](?:\s*(?:-|–|~|to|or|and|,|/)\s*[0-4])*(?:\s*(?:,\s*)?(?:or|and)\s*[0-4])?)", re.I)


def _ecog_records(line: Line) -> list[Criterion]:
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
    raw = _clause(line.text, match.start(), match.end())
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


def _age_records(line: Line) -> list[Criterion]:
    text = line.text
    if not re.search(r"\bage[ds]?\b|years?[\s-]+(?:old|of\s+age)|\byrs\b|older|younger", text, re.I):
        return []
    out = []
    span = _AGE_RANGE.search(text)
    if span and int(span.group(1)) < int(span.group(2)) <= 120:
        raw = _clause(text, span.start(), span.end())
        out.append(Criterion(line.section, "age_years", ">=", int(span.group(1)), "years", raw, 0.85, source="rules"))
        out.append(Criterion(line.section, "age_years", "<=", int(span.group(2)), "years", raw, 0.85, source="rules"))
        return out
    for pattern in _AGE_MIN:
        found = pattern.search(text)
        if found and 12 <= int(found.group(1)) <= 90:
            op = ">" if re.search(r"(?:>|over|older\s+than|above)\s*\d", found.group(0), re.I) and not re.search(r"≥|>=", found.group(0)) else ">="
            raw = _clause(text, found.start(), found.end())
            out.append(Criterion(line.section, "age_years", op, int(found.group(1)), "years", raw, 0.9, source="rules"))
            break
    found = _AGE_MAX.search(text)
    if found and 30 <= int(found.group(1)) <= 120:
        raw = _clause(text, found.start(), found.end())
        op = "<" if re.search(r"under|younger\s+than|<(?!=)", found.group(0), re.I) else "<="
        out.append(Criterion(line.section, "age_years", op, int(found.group(1)), "years", raw, 0.85, source="rules"))
    return out


# ---------------------------------------------------------------------------
# timing rules: the washouts

EVENTS = [
    # priority order: the first event whose cue appears in the clause wins
    ("washout_investigational_days",
     r"investigational|another\s+(?:[\w-]+\s+){0,2}(?:clinical\s+)?(?:trial|study)"
     r"|other\s+(?:[\w-]+\s+){0,3}(?:clinical\s+)?(?:trials?|stud(?:y|ies))"
     r"|clinical\s+(?:trial|study)\s+(?:drug|agent)|experimental\s+(?:drug|agent|therap|anti)|research\s+drugs?"
     r"|participat\w*\s+in\s+(?!the\b|this\b)(?:(?:a|an|any|other|another)\s+)?(?:[\w-]+\s+){0,3}?"
     r"(?:clinical\s+)?(?:trials?|stud(?:y|ies)|research)|clinical\s+research"
     r"|take\s+part\s+in\s+(?:[\w-]+\s+){0,3}?(?:clinical\s+)?(?:trials?|stud(?:y|ies))"),
    ("washout_live_vaccine_days", r"vaccin"),
    ("washout_radiotherapy_days", r"radiotherap|radiation|irradiat|\bSBRT\b|\bSRS\b|\bWBRT\b|stereotactic|\bRT\b|radiosurgery"),
    ("washout_surgery_days", r"\bsurger(?:y|ies)\b|\bsurgical\b|post-?operative|\boperations?\b|thoracotomy|major\s+procedure"),
    ("washout_steroid_days", r"corticosteroid|glucocorticoid|\bsteroids?\b|prednison|dexamethason|immunosuppress"),
    ("days_since_cardiac_event",
     r"myocardial\s+infarction|\bMI\b|unstable\s+angina|\bangina\b|\bstroke\b|cerebrovascular|transient\s+isch|\bTIA\b"
     r"|coronary|bypass|\bstent|angioplasty|arterial\s+thrombo|arteriovenous\s+thrombo|thromboembol|\bembol(?:us|ism|i)\b"
     r"|cardiac\s+event|heart\s+failure"),
    ("days_since_other_malignancy",
     r"malignan|other\s+(?:primary\s+)?(?:cancers?|tumou?rs?)|another\s+(?:primary\s+)?(?:cancer|malignan)"
     r"|second\s+(?:primary\s+)?(?:cancer|malignan)|prior\s+(?:invasive\s+)?(?:cancer|malignan)"
     r"|invasive\s+(?:cancer|malignan)"),
    ("washout_systemic_days",
     r"chemotherap|systemic|anti[\s-]?cancer|anti[\s-]?tumou?r|anti[\s-]?neoplastic|immunotherap|targeted|\bTKIs?\b|tyrosine\s+kinase"
     r"|inhibitor|antibod|biologic|endocrine|hormonal|cell(?:ular)?[- ]therap"
     # agents named by drug: "Osimertinib no longer than 10 weeks before ..."
     r"|\b[a-z]{3,}(?:nib|mab|lisib|ciclib|parib)\b|docetaxel|pemetrexed|carboplatin|cisplatin|oxaliplatin"
     r"|paclitaxel|gemcitabine|vinorelbine|etoposide|irinotecan|topotecan|FOLFIRINOX"
     r"|nitrosourea|mitomycin|fluoropyrimidine|capecitabine|topoisomerase|\bTOP1i?\b"),
]
# Generic words that name a treatment without saying which. They only decide
# the event when no specific cue is present. As a first-tier cue, "therapy" in
# "radiation therapy" was nearer the duration than "radiation" and turned a
# radiotherapy washout into a systemic one; "requiring therapy" outranked
# "another malignancy" the same way.
WEAK_SYSTEMIC = (r"\bdrugs?\b|\bagents?\b|\bmedications?\b|\bmedicines?\b|\btreatments?\b|\btreated\s+with\b"
                 r"|\btherap(?:y|ies)\b|\bdoses?\b|\bregimens?\b")

_DURATION = re.compile(
    r"(?P<num>\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|twelve)\s*"
    r"(?:-|to)?\s*(?:\d+\s*)?(?P<unit>days?|weeks?|wks?|months?|years?|yrs?)\b", re.I)
# The reference point of a washout ("prior to the first dose of study drug")
# names a drug too, so the event is looked for before the duration, and after
# it only when the sentence says "since" or "from".
_AFTER_EVENT = re.compile(r"^\W{0,3}(?:(?:prior\s+to|before)\s+[^,;()]{0,40}?\s+)?(?:after|since|from|following)\s+"
                          r"(?:the\s+)?(?:last|final|completion\s+of|end\s+of)?", re.I)
_REFERENCE = re.compile(
    r"(?:first|initial|1st)\s+(?:dose|administration|infusion)|study\s+(?:entry|start|enrol|treatment|drug|day)"
    r"|randomi[sz]|enrol|registration|cycle\s+1|C1D1|screening|informed\s+consent|day\s+1"
    # "within the past 2 years before the start of therapy" made a GI-disease
    # clause into a two-year chemotherapy washout.
    r"|(?:start|initiation|beginning|commencement)\s+of\s+(?:the\s+)?(?:study\s+|protocol\s+|trial\s+|investigational\s+)?"
    r"(?:therapy|treatment|drug|medication|intervention)"
    r"|(?:starting|initiating|beginning|receiving)\s+(?:the\s+)?(?:study\s+|protocol\s+|trial\s+)?(?:therapy|treatment|drug)"
    r"|(?:protocol|study|trial)\s+(?:therapy|treatment|intervention)", re.I)
# A duration that is someone's age: "Age ≥18 years and suitable for lung
# cancer surgery" became 18 years since surgery.
_AGE_BEFORE = re.compile(r"\b(?:age[ds]?|adults?)\b[^.;]{0,25}$", re.I)
_AGE_AFTER = re.compile(r"^\s*-?\s*(?:old\b|of\s+age\b|or\s+(?:older|above|over)\b|and\s+(?:older|above|over)\b)", re.I)
# Diseases other than the cancer. "Active inflammatory bowel disease, including
# subjects requiring immunosuppressive therapy within the past 2 years" is a
# rule about the disease, not a steroid washout.
_DISEASE = re.compile(
    r"autoimmun|inflammatory\s+bowel|\bIBD\b|crohn|ulcerative|colitis|psoria|arthritis|lupus|\bSLE\b|vasculitis"
    r"|sarcoid|multiple\s+sclerosis|myasthen|peptic|gastritis|diverticul|gastrointestinal\s+disease|\bGI\s+disease"
    r"|hepatitis|interstitial|pneumonitis|transplant|graft|asthma|\bCOPD\b|dermatitis|eczema", re.I)


def _clauses(text: str) -> list[tuple[int, str]]:
    out, start = [], 0
    for match in re.finditer(r";|\.\s+(?=[A-Z(])|\s+(?:and|but)\s+(?=(?:no|not|any)\b)", text):
        out.append((start, text[start:match.start()]))
        start = match.end()
    out.append((start, text[start:]))
    return [(offset, chunk) for offset, chunk in out if chunk.strip()]


# A clause about treating something other than the cancer. "Active autoimmune
# disease that required systemic treatment in the past 2 years" is in nearly
# every PD-1 trial, and reading it as a two-year anticancer washout pushed a
# fictional patient's opening dates out to 2028 in the first full run.
_OTHER_CONDITION = re.compile(
    r"autoimmun|disease[- ]modifying|immunosuppress|adverse\s+(?:event|reaction)|\bi?r?AEs?\b|toxicit|recover"
    r"|infection|antibiotic|anti-?viral|antifungal|anti-?infective|tubercul|bleeding|ha?emorrhag|anticoagul|\bINR\b|aPTT"
    r"|transfusion|growth\s+factor|G-?CSF|colony[- ]stimulating|hepatitis|\bHIV\b|(?-i:\bHBV\b|\bHCV\b)|pneumonitis"
    r"|interstitial|replacement\s+therapy|thyroid|diabet|insulin|hypertensi|blood\s+pressure"
    r"|\bim?AEs?\b|imAE|immune[- ](?:mediated|related)\s+(?:adverse|toxicit|event)"
    r"|CYP\w*|P-?gp|proton\s+pump|\binducers?\b|strong\s+inhibitor|moderate\s+inhibitor|concomitant|warfarin"
    r"|bone[- ]\w+|bisphosphonat|denosumab|zoledron|parathyroid|calcitonin|osteoporo"
    r"|inflammatory\s+bowel|crohn|colitis|peptic|gastritis|diverticul|gastrointestinal|psoria|arthritis|lupus"
    # From the calendar audit: each of these made a non-cancer treatment into a
    # chemotherapy washout for at least one fictional patient.
    r"|anti-?retroviral|(?-i:\bART\b)|HAART|antiplatelet|clopidogrel|aspirin|salicyl|heparin|(?-i:\bNSAIDs?\b)"
    r"|\bnitrates?\b|nitroglycerin|appetite|weight\s+(?:loss|gain)|megestrol|anamorelin|cachexia"
    r"|\bQTc?\b|torsade|arrhythm", re.I)
# A duration that measures how long something lasted or a definition, rather
# than how long ago a treatment ended: "clinical benefit lasting at least 3
# months", "progressed more than 365 days from adjuvant therapy", "stable
# disease for 6 months", "clinically stable for at least 4 weeks".
_NOT_ELAPSED = re.compile(
    r"benefit|lasting|\bresponse|stable\s+disease|disease\s+control|duration\s+of|progress\w*|"
    r"treated\s+for|on\s+(?:treatment|therapy)\s+for|exposure|maintained|sustained|relapse\w*|recurr\w*|"
    r"history\s+of\s+(?:a\s+)?(?:prior|previous|another)|prior\s+(?:lung\s+)?cancer|previous\s+(?:lung\s+)?cancer"
    r"|second(?:ary)?\s+primary|survival|follow-?up|\bstable\b|stability", re.I)
_NOT_ELAPSED_AFTER = re.compile(r"^\W*(?:of\s+)?(?:clinical\s+)?(?:benefit|response|stable|disease\s+control|treatment\s+duration)", re.I)
# How long a treatment was given: "received a PD-(L)1 inhibitor ... for at least
# 12 weeks". Read as a washout, it told a patient to wait 12 weeks after her
# last dose. "Off steroids for at least 14 days" is elapsed time, and so is
# anything negated ("has not received chemotherapy for 4 weeks").
_EXPOSURE_BEFORE = re.compile(
    r"\bfor\s+(?:a\s+(?:minimum|total|period|duration)\s+of\s+|at\s+least\s+|≥\s*|>\s*|more\s+than\s+|over\s+"
    r"|longer\s+than\s+|a\s+)?$", re.I)
_EXPOSURE_CONTEXT = re.compile(r"receiv|treated|\bon\s|taken|\bused?\b|exposure|continuous|administ|maintain", re.I)
_ELAPSED_WORDS = re.compile(r"\boff\b|\bfree\b|discontinu|stopp?ed|\bstop\b|(?<!or )without|withdr[ae]w|abstain|wash-?out"
                            r"|interval|since|elapsed|\bwait|\bnot\b|\bno\b|\bnever\b|n't\b", re.I)
_ANTICANCER = re.compile(
    r"chemotherap|cytotoxic|anti[\s-]?cancer|anti[\s-]?tumou?r|anti[\s-]?neoplastic|immunotherap|targeted|\bTKIs?\b"
    r"|tyrosine\s+kinase|antibod|\bADCs?\b|PD-?L?1|checkpoint|CTLA|platinum|small[- ]molecule", re.I)
_GENERIC_SYSTEMIC = re.compile(r"systemic|anti[\s-]?cancer|anti[\s-]?tumou?r|anti[\s-]?neoplastic|cancer\s+(?:therap|treatment|drug)"
                               r"|oncolog", re.I)

SYSTEMIC_CLASSES = [
    ("chemotherapy", r"chemotherap|cytotoxic|platinum|cisplatin|carboplatin|docetaxel|pemetrexed|paclitaxel|gemcitabine"
                     r"|vinorelbine|etoposide|irinotecan|topotecan|oxaliplatin|fluorouracil|5-?FU\b|FOLFIRINOX|FOLFOX"),
    ("immunotherapy", r"immunotherap|PD-?L?1|checkpoint|CTLA|\bICIs?\b|\bICBs?\b|pembrolizumab|nivolumab|atezolizumab"
                      r"|durvalumab"),
    # Cell therapy is not checkpoint immunotherapy, and a three-month cell-therapy
    # washout must not block someone whose last treatment was pembrolizumab.
    ("cell_therapy", r"cell(?:ular)?[- ](?:based\s+)?therap|CAR-?T|chimeric\s+antigen|\bTILs?\b|\bNK\s+cell"
                     r"|T[- ]cell\s+(?:[\w-]+\s+)?(?:immuno)?therap|allogeneic"),
    # Not after a hyphen: "checkpoint-targeted agents" are checkpoint inhibitors.
    ("targeted", r"\bTKIs?\b|tyrosine\s+kinase|small[- ]molecule|(?<!-)\btargeted|kinase\s+inhibitor|osimertinib|gefitinib"
                 r"|erlotinib|afatinib|alectinib|lorlatinib|crizotinib|sotorasib|adagrasib"),
    ("antibody", r"antibod|\bADCs?\b|antibody[- ]drug|monoclonal|biologic|bevacizumab|ramucirumab|amivantamab"
                 r"|anti-?angiogen|long\s+half[- ]li(?:fe|ves)"),
    ("hormonal", r"hormon(?:e|al)\s+therap|hormonal|endocrine|anti-?estrogen|aromatase|tamoxifen|fulvestrant"
                 r"|anti-?androgen|enzalutamide|abiraterone|\bLHRH|\bGnRH"),
]
# Rules about one kind of agent. "Mitomycin and nitrosoureas within 6 weeks"
# exists because those agents need a longer gap; it says nothing about a
# patient whose last chemotherapy was carboplatin.
SPECIFIC_AGENTS = [
    ("nitrosourea", r"nitrosourea"),
    ("mitomycin", r"mitomycin"),
    ("fluoropyrimidine", r"fluoropyrimidine|capecitabine|\bT?S-1\b|tegafur"),
    ("traditional Chinese medicine", r"chinese|herbal|\bTCMs?\b|traditional\s+medicine|patent\s+medicine"),
    ("topoisomerase inhibitor", r"topoisomerase|\bTOP1i?\b"),
    ("immunomodulator", r"immunomodulat|immunoregulat|immune[- ]regulat|immune\s+modulat|thymosin|thymalfasin"
                        r"|interferon|interleukin|dupilumab"),
]
_TARGET_AGENT = re.compile(
    r"\b(EGFR|ALK|ROS-?1|c-?MET|MET|RET|KRAS(?:\s*G12C)?|BRAF|HER-?2|NTRK|FGFR\d?|KIT|PI3K|mTOR|PARP|TROP-?2|AXL|VEGFR?\d?)"
    r"\s*[- ]?\s*(?:TKIs?|tyrosine\s+kinase\s+inhibitors?|inhibitors?|targeted|directed|antibod\w*|ADCs?)\b", re.I)
_SPECIFIC_TARGET = re.compile(r"\b([A-Z][A-Za-z0-9]{1,8}(?:\s?[A-Z0-9]{1,4})?)[- ]targeting\b|\banti-([A-Z][A-Za-z0-9-]{1,10})\b")
_GENERIC_TARGET = re.compile(r"^(?:PD-?L?1|CTLA-?4|EGFR|VEGFR?|HER2|ALK|ROS1|KRAS|MET|RET|cancer|tumou?r|neoplastic)$", re.I)

RADIOTHERAPY_INTENT = [
    ("palliative", r"palliat|limited[- ]field"),
    ("radical", r"radical|curative|definitive|high[- ]dose|>\s*30\s*Gy|>\s*50\s*Gy|stereotactic\s+body"
                r"|wide[- ]field|extended[- ]field|large[- ](?:area|field)|extensive|bone\s+marrow|>\s*\d+\s*%\s*of"),
]
# Radiotherapy rules aimed at brain metastases do not apply to radiation
# elsewhere: "previously received treatment for brain metastases (e.g. whole
# brain radiotherapy) within 28 days" says nothing about a rib.
BRAIN_RT = r"whole[- ]brain|\bWBRT\b|\bSRS\b|radiosurgery|\bcranial|brain\s+(?:metasta|radio|irradiat|lesion)|\bCNS\b"
# The same for the chest. "Radiotherapy to the contralateral lung is allowed if
# completed more than 3 years before" gave a palliative rib and a brain
# radiosurgery course each a three-year wait.
THORAX_RT = r"thora|\bchest\b|\blungs?\b|mediastin|contralateral|pulmonary"
BONE_RT = r"\bbones?\b(?!\s+marrow)|osseous|skeletal|vertebra|\bspine\b|\bribs?\b|femur|pelvi"
NON_BONE_RT = r"non[- ]?bone|other\s+than\s+bone|except\s+(?:for\s+)?bone|excluding\s+bone"
_EXCLUDES_PALLIATIVE = re.compile(
    r"(?:except(?:ing)?|excluding|other\s+than|apart\s+from|not\s+including|\bnon)[\s-]+(?:for\s+)?(?:[\w-]+\s+){0,3}?palliat", re.I)
# Exceptions name treatments the rule does not cover: "(except ... short-course
# supportive medication such as chemotherapy)", "other than monoclonal antibodies".
_EXCEPTION_PAREN = re.compile(r"\(\s*(?:except|excluding|other\s+than|unless|not\s+including|with\s+the\s+exception)[^()]*\)", re.I)
_INLINE_EXCEPTION = re.compile(r"\b(?:other\s+than|except(?:\s+for)?|excluding|apart\s+from|not\s+including)\s+[^,;()]{0,60}", re.I)

_SKIP_CLAUSE = re.compile(
    r"contracept|birth\s+control|pregnan|sperm|breast-?feed|lactat|menopaus|amenorrh|childbearing|\bdonat", re.I)
_RADIATION_HARM = re.compile(r"radiation[- ](?:pneumonitis|induced|dermatitis|fibrosis|recall|toxicit|necrosis)", re.I)
_OTHER_CANCER = re.compile(
    r"history\s+of\s+(?:a\s+|an\s+)?(?:prior|previous|another|other|invasive)|prior\s+(?:lung\s+)?cancer"
    r"|previous\s+(?:lung\s+)?cancer|second(?:ary)?\s+primary|(?:different|other|another)\s+primary"
    r"|other\s+malignan|another\s+malignan|prior\s+malignan|previous\s+malignan", re.I)
_ADJUVANT = re.compile(r"\b(?:neo-?)?adjuvant|perioperative|curative[- ]intent|disease[- ]free\s+interval"
                       r"|early[- ]stage|non-?metastatic", re.I)
# "3 months of chemotherapy" is a course length. "10 weeks before start of
# chemotherapy" is not, so the words before "of" may not be a reference point.
_DURATION_OF_TREATMENT = re.compile(
    r"^\s*(?:(?!before\b|prior\b|after\b|since\b|from\b|start\b|initiation\b|beginning\b)\w+\s+){0,2}?"
    r"of\s+(?:[\w-]+\s+){0,4}?(?:chemo|therap|treatment|immunotherap|induction|maintenance|exposure|dosing)", re.I)
# "Completed at least 28 days prior to registration" is a washout, so finishing
# is not in this list: an earlier version suppressed it on 47 lines.
_FUTURE = re.compile(r"\bplan\w*|\bcontinue|\bexpected\s+to\s+receive|\bwill\s+receive"
                     r"|during\s+the\s+(?:study|trial|treatment\s+period)|throughout\s+the\s+study|after\s+the\s+study"
                     # "the first dose of sugemalimab shall be administered within 42 days"
                     r"|\b(?:shall|must|will|should)\s+be\s+(?:administered|initiated|started|given|begun)\b", re.I)
_FUTURE_AFTER = re.compile(
    r"^\W*(?:after|following)\s+(?:the\s+)?(?:last|final)\s+(?:dose|administration)\s+of\s+(?:the\s+)?"
    r"(?:study|investigational|trial|IMP\b|IP\b)|^\W*after\s+(?:the\s+)?(?:end|completion|discontinuation)\s+of\s+"
    r"(?:the\s+)?(?:study|trial)", re.I)
# Rules a washout reading gets wrong. A change in dose is not receipt; an
# unresolved toxicity is not a washout; a rule the sponsor "may" apply is not
# a rule; a radiotherapy rule about one lesion is not about every course.
_CHANGE = re.compile(r"\bchange\w*\s+(?:in|of|to)\b|\binitiat\w*\s+or\s+increas|\bincreas\w*\s+(?:the\s+)?doses?\b"
                     r"|\bdose\s+(?:change|modification|adjustment|increase|escalation)|\bmodif(?:y|ied|ication)", re.I)
_RECOVERY = re.compile(r"unresolved|not\s+(?:yet\s+)?(?:fully\s+)?(?:recovered|resolved)|resolved\s+to"
                       r"|recover\w*\s+(?:from|to)|toxicit\w*\s+(?:from|due|related|of)", re.I)
_DISCRETION = re.compile(r"sponsor\s+may|may\s+opt|at\s+the\s+discretion|investigator'?s?\s+discretion|case[- ]by[- ]case", re.I)
_LESION = re.compile(r"\blesions?\b|previously\s+irradiated|irradiated\s+(?:field|area|site|region|lesion)"
                     r"|same\s+(?:site|area|field|region)|radiation\s+field|treatment\s+field|target\s+(?:lesion|site)", re.I)
_EXCEPT_WHO = re.compile(r"\b(?:except|unless|with\s+the\s+exception\s+of)\s+(?:for\s+)?(?:patients|subjects|participants"
                         r"|those|when|if|in\s+(?:the\s+)?case|where|cases)", re.I)
_LOCAL_THERAPY = re.compile(r"\blocal[\s-]+(?:anti[\s-]?tumou?r|anti[\s-]?cancer|ablati|therap|treatment|intervention|control)"
                            r"|locoregional|loco-regional|\bablati|emboli[sz]|\bTACE\b|\bRFA\b|interventional\s+(?:therap|treatment)", re.I)
# "Patients may have undergone minor surgical procedures within the past 3
# weeks" permits recent treatment. Read as a rule, it required it.
# "No live vaccine within 30 days" and "must not have received chemotherapy
# within 21 days" negate the window: the sentence asks for at least that long
# since the treatment. Read by the comparison word alone, each demanded recent
# treatment, and ruled out anyone treated longer ago, or never. (A requirement
# stated under the exclusion heading, "must be completed at least 2 weeks
# before", stays literal; Criterion.inclusion_form reads it.)
COMPLEMENT = {"<": ">=", "<=": ">", ">=": "<", ">": "<="}
_WAIT_NEGATION = re.compile(r"\b(?:no|not|never|none|without)\b|n't\b", re.I)
_NOT_A_NEGATION = re.compile(
    r"\bnot\s+(?:be\s+)?(?:limited|including|includ\w*|only|otherwise|applicable|more|less|longer|shorter|greater|fewer|"
    r"exceed\w*|to\s+exceed|counted|eligible|candidates?|suitable|amenable|recovered|resolved)|\b(?:if|or|whether(?:\s+or)?)\s+not\b"
    r"|\bno\s+(?:more|less|longer|shorter|greater|fewer)\s+than|\bnone\s+of\s+the\s+following", re.I)
_NEGATION_BLOCK = re.compile(r"\b(?:unless|except|provided|if|but|however|allowed|permitted|as\s+long\s+as)\b|,\s*and\b"
                     r"|\b(?:is|are|was|were)\s+(?:within|less|more|no|not|at)\b|\b(?:should|must|shall|will|can|may)\s+be\b", re.I)


def _wait_negated(before: str) -> bool:
    """Whether a negation scopes over the window that ends this text."""
    text = _NOT_A_NEGATION.sub(lambda m: " " * len(m.group(0)), _outside(before)[-160:])
    found = list(_WAIT_NEGATION.finditer(text))
    return bool(found) and not _NEGATION_BLOCK.search(text[found[-1].end():])


_PERMISSION = re.compile(r"\bmay\s+have\b|\bmay\s+(?:be\s+)?(?:allowed|permitted|enrolled|included|eligible)"
                         r"|\b(?:is|are)\s+(?:allowed|permitted|acceptable)|\bas\s+long\s+as\b|\bprovided\s+that\b", re.I)
# "Within 2 weeks or 5 half-lives, whichever is shorter". Without the
# half-lives a short-lived drug's date came out late: osimertinib clears in
# about 10 days, not 14. Only read when the sentence says which window wins.
_HALF_LIVES = re.compile(r"(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten)\s*"
                         r"(?:times\s+(?:the\s+|its\s+)?)?(?:\w+\s+){0,2}?half[- ]?li(?:fe|ves)", re.I)
_WHICHEVER = re.compile(r"whichever\s+(?:is\s+|comes\s+)?(?:the\s+)?(shorter|shortest|less|lesser|earlier|first|longer|longest|"
                        r"greater|later|more)|the\s+(shorter|longer)\s+of", re.I)
_FOLLOWING = re.compile(r"\b(?:the|any\s+of\s+the|one\s+of\s+the|either\s+of\s+the)\s+following\b", re.I)
_FOR_AGENTS = re.compile(r"^\W{0,3}(?:for|in\s+(?:the\s+)?case\s+of|with)\s+([^();:\d≥≤<>]{3,100})", re.I)
_SAID = re.compile(r"\b(?:said|these|such|the\s+above|aforementioned|this|those)\s+(?:[\w-]+\s+)?$", re.I)
_EXAMPLES = re.compile(r"\b(?:including|such\s+as|e\.\s?g\.?|i\.\s?e\.?|for\s+example|like)\b", re.I)
_SEPARATOR = re.compile(r",|;|\band/or\b|\bor\b|\band\b|/(?=\s*[A-Za-z])", re.I)
_EVENT_CUE = dict(EVENTS)


def _outside(text: str) -> str:
    """The text with every bracketed span blanked, so positions still line up."""
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", lambda m: " " * len(m.group(0)), text)
    return text


def _items(text: str) -> list[str]:
    """Split a list of treatments at commas, "or" and "and", outside brackets.
    Words after "a trial of another drug or ..." stay with the trial: "biologic
    therapy" there is what the other trial tested, not a treatment of its own."""
    masked = _outside(text)
    pieces, start = [], 0
    for match in _SEPARATOR.finditer(masked):
        pieces.append(text[start:match.start()])
        start = match.end()
    pieces.append(text[start:])
    merged: list[str] = []
    for piece in pieces:
        if merged and re.search(r"(?:trials?|stud(?:y|ies)|research)\s+(?:of|with|using|for)\s+(?:[\w-]+\s+){0,3}[\w-]+\s*$",
                                merged[-1], re.I):
            merged[-1] = merged[-1] + " or " + piece
        else:
            merged.append(piece)
    return [p for p in merged if p.strip()]


def _item_event(item: str) -> str | None:
    """The event one list item names. Outside brackets first: a cue inside is
    often an example or an exception. Investigational and vaccine cues win
    within the item; otherwise the cue nearest the item's end."""
    for text in (_outside(item), item):
        for name in ("washout_investigational_days", "washout_live_vaccine_days"):
            if re.search(_EVENT_CUE[name], text, re.I):
                return name
        best, best_pos = None, -1
        for name, cue in EVENTS:
            source = _REFERENCE.sub(lambda m: " " * len(m.group(0)), text) if name == "washout_systemic_days" else text
            for match in re.finditer(cue, source, re.I):
                if match.start() > best_pos:
                    best, best_pos = name, match.start()
        if best:
            return best
    return None


def _events_from(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for item in _items(text):
        event = _item_event(item)
        if event:
            out.setdefault(event, []).append(item)
    return out


def _last_item_events(text: str) -> dict[str, list[str]]:
    for item in reversed(_items(text)):
        event = _item_event(item)
        if event:
            return {event: [item]}
    return {}


def _weak(text: str) -> bool:
    cleaned = _REFERENCE.sub(lambda m: " " * len(m.group(0)), text)
    return any(not _SAID.search(cleaned[max(0, m.start() - 30):m.start()])
               for m in re.finditer(WEAK_SYSTEMIC, cleaned, re.I))


def _local(segment: str) -> tuple[str, str]:
    """The part of the text before a duration that the duration belongs to,
    and the subject it hangs from. Inside an unclosed bracket, "chemotherapy
    (≥6 weeks for nitrosoureas", only the bracket; after a colon introducing a
    list, only the list."""
    stack = []
    for i, ch in enumerate(segment):
        if ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            stack.pop()
    if stack:
        return segment[stack[-1] + 1:], segment[:stack[0]]
    colon = _outside(segment).rfind(":")
    if colon != -1 and segment[colon + 1:].strip():
        return segment[colon + 1:], segment[:colon]
    return segment, ""


_FILLER = {"within", "at", "least", "more", "less", "than", "no", "not", "over", "under", "up", "to", "or", "and",
           "the", "a", "an", "of", "for", "prior", "before", "after", "minimum", "maximum", "greater", "longer",
           "shorter", "equal", "last", "past", "previous", "in", "is", "be", "must", "should", "e", "g", "i"}


def _content_words(text: str) -> list[str]:
    return [w for w in re.findall(r"[A-Za-z]+", text) if w.lower() not in _FILLER]


def _find_events(local: str, subject: str, segment: str, before: str, after: str) -> dict[str, list[str]]:
    """Every event a duration measures from, each with the list items naming it.

    "Chemotherapy, radiotherapy, or surgery within 21 days" is three rules. The
    first version kept only the cue nearest the duration, so a patient whose
    radiotherapy and chemotherapy both counted was given the radiotherapy date,
    four days before the chemotherapy rule cleared.
    """
    if _FOLLOWING.search(local):
        # "Received the following medications <= 14 days prior:" names its
        # events in the list after the colon, or nowhere on this line.
        listed = after.split(":", 1)[1] if ":" in after else ""
        return _events_from(re.split(r";|\.\s", listed, maxsplit=1)[0][:200])
    events = _events_from(local)
    if events:
        return events
    phrase = _AFTER_EVENT.match(after)
    after_phrase = re.split(r"[();]|\.\s", after[phrase.end():], maxsplit=1)[0][:100] if phrase else ""
    events = _events_from(after_phrase)
    if events:
        return events
    agents = _FOR_AGENTS.match(after)
    if agents:
        events = _events_from(agents.group(1))
        if events:
            return events
    if subject and not _content_words(local):
        # "chemotherapy (≥6 weeks ..." but not "Complete surgical resection
        # (MRI-verified within 14 days": there the bracket has its own subject.
        events = _last_item_events(subject)
        if events:
            return events
    for text in (local, after_phrase):
        if text and _weak(text):
            return {"washout_systemic_days": [text]}
    events = _last_item_events(before[:len(before) - len(segment)])
    if events:
        return events
    # The event named after its duration ("Within 2 weeks before starting, it
    # has been treated with ...") only when the clause opens with the
    # duration. Otherwise an unrelated noun after it ("GI disease which affects
    # oral drug absorption") must not stand in.
    if len(re.findall(r"[A-Za-z]+", segment)) <= 3:
        tail = _REFERENCE.sub(" ", re.split(r";|\.\s", after, maxsplit=1)[0][:120])
        events = _events_from(tail)
        if events:
            return events
        if _weak(tail):
            return {"washout_systemic_days": [tail]}
    return {}


def _strip_exceptions(text: str) -> str:
    return _INLINE_EXCEPTION.sub(" ", _EXCEPTION_PAREN.sub(" ", text))


def _specifics(text: str) -> list[str]:
    out = [f"specific:{name}" for name, cue in SPECIFIC_AGENTS if re.search(cue, text, re.I)]
    for match in _TARGET_AGENT.finditer(text):
        name = re.sub(r"[-\s]", "", match.group(1)).upper()
        out.append(f"specific:{'MET' if name == 'CMET' else name}")
    target = _SPECIFIC_TARGET.search(text)
    name = (target.group(1) or target.group(2)) if target else ""
    if name and not _GENERIC_TARGET.match(name):
        out.append(f"specific:{name}")
    return list(dict.fromkeys(out))


def _classes(text: str) -> list[str]:
    found = [name for name, cue in SYSTEMIC_CLASSES if re.search(cue, text, re.I)]
    if "cell_therapy" in found and not re.search(r"PD-?L?1|checkpoint|CTLA|\bICIs?\b", text, re.I):
        found = [c for c in found if c != "immunotherapy"]
    return found


def _systemic_qualifier(items: list[str]) -> list | None:
    """Which systemic treatments a washout covers. One item that names
    treatment in general ("other anti-tumor therapy") makes it cover any."""
    found: list[str] = []
    for item in items:
        text = _strip_exceptions(item)
        if _ADJUVANT.search(text):
            return ["adjuvant"]
        # "Anti-cancer therapy including chemotherapy, ..." covers any
        # anticancer therapy; the list after "including" only gives examples.
        head = _EXAMPLES.split(_outside(text), maxsplit=1)[0]
        if _GENERIC_SYSTEMIC.search(head) and not (_specifics(head) or _classes(head)):
            return None
        kinds = None
        for view in (_outside(text), text):
            kinds = _specifics(view) or _classes(view) or ("any" if _GENERIC_SYSTEMIC.search(view) else None)
            if kinds:
                break
        if kinds in (None, "any"):
            return None
        found += [k for k in kinds if k not in found]
    return found or None


_CURATIVE_CONTEXT = re.compile(r"curative[- ]intent|with\s+curative|for\s+non-?metastatic|neo-?adjuvant|\badjuvant\b"
                               r"|definitive\s+(?:chemo-?)?radi", re.I)


def _radiotherapy_qualifier(item: str, context: str = "") -> list | None:
    """Site and intent of one radiotherapy item; both must hold for a course.

    "Neo-adjuvant, adjuvant chemotherapy, radiotherapy, or chemo-radiotherapy
    with curative intent for non-metastatic disease" makes every item in the
    list curative; read alone, "radiotherapy" covered a palliative rib course
    and held a patient for six months."""
    text = _strip_exceptions(item)
    if _ADJUVANT.search(text):
        return ["radical"]
    sites = (["site:non-bone"] if re.search(NON_BONE_RT, item, re.I) else
             ["site:brain"] if re.search(BRAIN_RT, text, re.I) else
             ["site:thorax"] if re.search(THORAX_RT, text, re.I) else
             ["site:bone"] if re.search(BONE_RT, text, re.I) else [])
    if _EXCLUDES_PALLIATIVE.search(item):
        intent = ["radical"]
    else:
        found = [name for name, cue in RADIOTHERAPY_INTENT if re.search(cue, text, re.I)]
        intent = found if len(found) == 1 else []
        if not intent and _CURATIVE_CONTEXT.search(_strip_exceptions(context)):
            intent = ["radical"]
    return (sites + intent) or None


def _qualifiers(event: str, items: list[str], context: str = "") -> list:
    """The qualifier of each record to emit for an event. Systemic classes in
    one list are alternatives a course may match; radiotherapy items with
    different sites or intents ("palliative radiation or stereotactic
    radiosurgery") are separate rules."""
    if event == "washout_systemic_days":
        return [_systemic_qualifier(items)]
    if event == "washout_radiotherapy_days":
        found = [_radiotherapy_qualifier(item, context) for item in items]
        if any(q is None for q in found):
            return [None]
        return [list(q) for q in dict.fromkeys(tuple(q) for q in found)]
    return [None]


def _keep_items(event: str, items: list[str], local: str) -> list[str]:
    if event == "washout_systemic_days":
        kept = []
        for item in items:
            other = [m.start() for m in _OTHER_CONDITION.finditer(item)]
            cancer = [m.start() for m in _ANTICANCER.finditer(item)]
            if other and (not cancer or max(other) > max(cancer)):
                continue                   # treatment of another condition, not the cancer
            if _LOCAL_THERAPY.search(_outside(item)):
                continue                   # ablation, embolisation: local, not systemic
            kept.append(item)
        return kept
    if event == "washout_radiotherapy_days":
        return [i for i in items if not _RADIATION_HARM.search(i)]
    if event == "washout_surgery_days":
        return [i for i in items if not re.search(r"\bminor\b", i, re.I)]
    return items


def _half_life_window(event: str, op: str, after: str, clause: str, before: str = "") -> tuple[float | None, str | None]:
    """The half-life alternative stated next to a duration ("4 weeks or 5
    half-lives", "the shorter of 5 half-lives or 4 weeks"), if the sentence
    also says which of the two windows applies."""
    if event != "washout_systemic_days":
        return None, None
    near = re.match(r"^[^;.]{0,40}?\bor\b[^;.]{0,25}?", after)
    found = _HALF_LIVES.search(after[:90]) if near else None
    if found is None:
        lead = re.search(r"\bof\s+([^;.]{0,50}?)\bor\s*$", before[-70:])
        found = _HALF_LIVES.search(lead.group(1)) if lead else None
    rule = _WHICHEVER.search(clause)
    if not (found and rule):
        return None, None
    word = (rule.group(1) or rule.group(2)).lower()
    which = "shorter" if word in ("shorter", "shortest", "less", "lesser", "earlier", "first") else "longer"
    return to_number(found.group(1)), which


def _timed_records(line: Line) -> list[Criterion]:
    out: list[Criterion] = []
    seen: set[tuple] = set()
    for offset, clause in _clauses(line.text):
        if _SKIP_CLAUSE.search(clause) or _DISCRETION.search(_outside(clause)):
            continue                       # contraception windows; rules a sponsor "may" apply
        previous_end = 0
        for dur in _DURATION.finditer(clause):
            unit = dur.group("unit").lower()
            segment = clause[previous_end:dur.start()]
            previous_end = dur.end()
            before = clause[:dur.start()]
            after = clause[dur.end():]
            if re.search(r"life\s+expectancy|expected\s+survival|survival\s+time|estimated\s+survival", before, re.I):
                continue
            if unit.startswith("y") and (_AGE_BEFORE.search(before) or _AGE_AFTER.match(after)):
                continue                   # an age, not a time since anything
            if _NOT_ELAPSED.search(segment[-70:]) or _NOT_ELAPSED_AFTER.search(after[:40]):
                continue                   # how long something lasted, not time since it
            if _DURATION_OF_TREATMENT.search(after) or _FUTURE.search(segment) or _FUTURE_AFTER.search(after[:90]):
                continue                   # "3 months of chemotherapy", a planned course, after the study
            if _EXPOSURE_BEFORE.search(before) and _EXPOSURE_CONTEXT.search(segment) \
                    and not _ELAPSED_WORDS.search(segment):
                continue                   # "received ... for at least 12 weeks"
            local, subject = _local(segment)
            if _CHANGE.search(local) or _RECOVERY.search(local) or _EXCEPT_WHO.search(_outside(local)):
                continue
            events = _find_events(local, subject, segment, before, after)
            context = local
            # A clause about another disease: its last non-cancer cue comes
            # after its last anticancer cue ("Active inflammatory bowel
            # disease, including subjects requiring ... immunosuppressive
            # therapy within the past 2 years").
            other = [m.start() for m in _OTHER_CONDITION.finditer(context)]
            cancer = [m.start() for m in _ANTICANCER.finditer(context)]
            other_disease = bool(other and (not cancer or max(other) > max(cancer)))
            for event, items in events.items():
                if event == "washout_systemic_days" and other_disease:
                    continue
                if event == "washout_steroid_days" and _DISEASE.search(context):
                    continue               # treatment of another disease, not a washout
                if event == "washout_radiotherapy_days" and _LESION.search(_outside(clause)):
                    continue               # about one lesion or field, not every course
                items = _keep_items(event, items, local)
                if not items:
                    continue
                if _OTHER_CANCER.search(clause):
                    if event in ("washout_systemic_days", "washout_radiotherapy_days", "washout_surgery_days") \
                            and re.search(_EVENT_CUE["days_since_other_malignancy"], before, re.I):
                        event = "days_since_other_malignancy"
                    elif event != "days_since_other_malignancy":
                        continue           # treatment of a different cancer
                op = comparator(before, after)
                confidence = 0.85
                if op is None:
                    if re.search(r"^\s*(?:prior|before|preceding|of\s+(?:the\s+)?(?:first|start|study|enrol|random))",
                                 after, re.I):
                        op = "<" if line.section == "exclusion" else ">="
                        confidence = 0.6
                    else:
                        continue
                else:
                    if op in ("<", "<=") and _PERMISSION.search(clause):
                        continue           # permits recent treatment; does not require or exclude it
                    # Under an exclusion heading either reading gives the same
                    # requirement (Criterion.inclusion_form), so only
                    # inclusion lines are turned round.
                    if line.section == "inclusion" and op in ("<", "<=") and _wait_negated(before):
                        op = COMPLEMENT[op]                     # "no live vaccine within 30 days"
                value = to_number(dur.group("num"))
                if value is None or value == 0:
                    continue
                half_lives, rule = _half_life_window(event, op, after, clause, before)
                for qualifier in _qualifiers(event, items, local):
                    key = (event, op, value, unit[0], tuple(qualifier or ()), segment[-40:])
                    if key in seen:
                        continue
                    seen.add(key)
                    record = Criterion(line.section, event, op, clean_number(value),
                                       _plural(unit), clause.strip(" ;."), confidence, source="rules")
                    record.qualifier = qualifier
                    record.half_lives, record.half_life_rule = half_lives, rule
                    out.append(record)
    # "Radiotherapy within 2 weeks (palliative radiation ... within 7 days)": a
    # window stated for palliative courses is an exception to the general one,
    # which then covers the other courses. Applied to everything, the general
    # window held a patient back a week after her palliative course had cleared.
    if any(r.variable == "washout_radiotherapy_days" and r.qualifier == ["palliative"] for r in out) \
            or _PALLIATIVE_EXEMPT.search(line.text):
        for record in out:
            if record.variable == "washout_radiotherapy_days" and record.qualifier is None:
                record.qualifier = ["radical"]
    return out


# "Palliative radiation therapy for bone, skin or symptomatic metastases with
# 10 fractions or less is not subject to a washout period."
_PALLIATIVE_EXEMPT = re.compile(r"palliative\s+(?:radiation|radiotherapy|RT|irradiation)\b[^.;]{0,120}?\b(?:is|are)\s+"
                                r"(?:not\s+subject\s+to|exempt|allowed|permitted|acceptable)", re.I)


def _plural(unit: str) -> str:
    u = unit.lower()
    for full in ("day", "week", "month", "year"):
        if u.startswith(full[:2]):
            return full + "s"
    return u


# ---------------------------------------------------------------------------
# categorical criteria

_NEGATED = re.compile(
    r"\b(?:no|not|(?<!or )without|negative|wild[- ]?type|absence|absent|lack\w*|free\s+of|naive|naïve|never|"
    r"unknown|non-?(?:mutated|amplified))\b", re.I)

# "Negative for epidermal growth factor receptor (EGFR) and anaplastic lymphoma
# kinase (ALK)" negates both. The 40-character window in front of the marker
# missed ALK and recorded it as required, ruling a patient out of a trial for
# lacking the fusion the trial excludes.
_LIST_NEGATION = re.compile(r"\b(?:negative\s+for|wild[- ]?type\s+for|absence\s+of|no\s+(?:known\s+|documented\s+)?"
                            r"|without\s+(?:known\s+)?)", re.I)


def _negated_list(text: str, start: int) -> bool:
    window = text[max(0, start - 140):start]
    for negation in reversed(list(_LIST_NEGATION.finditer(window))):
        between = _outside(window[negation.end():])
        if not re.search(r"[.;]|\b(?:but|however|positive|must|should|is|are|with|has|have)\b", between, re.I) \
                and re.fullmatch(r"[\w\s,/\-]*", between):
            return True
        break
    return False


BIOMARKERS = [
    ("egfr_mutation", r"\bEGFR\b(?![^.;]{0,25}?(?:antibod|inhibitor\s+(?!-?resist)|TKI|tyrosine))|epidermal\s+growth\s+factor\s+receptor"),
    ("alk_fusion", r"\bALK\b|anaplastic\s+lymphoma\s+kinase"),
    ("ros1_fusion", r"\bROS-?1\b"),
    ("kras_g12c", r"\bKRAS\s*(?:p\.)?\s*G12C\b|\bG12C\b"),
    ("braf_v600e", r"\bBRAF\s*(?:p\.)?\s*V600E?\b|\bBRAF\b"),
    ("met_exon14", r"\bMET\s*(?:exon\s*14|ex14|Δex14)|\bMETex14\b"),
    ("ret_fusion", r"\bRET\b(?:\s*(?:fusion|rearrangement|gene))?"),
    ("her2_mutation", r"\bHER-?2\b|\bERBB2\b"),
    ("ntrk_fusion", r"\bNTRK\d?\b"),
]
_ALTERATION = re.compile(r"mutat|alteration|rearrang|fusion|translocation|positive|negative|wild[- ]?type|status|amplif|exon|variant|driver|del|insertion|L858R|T790M|G12C|V600|skipping|aberration", re.I)

PRIOR = [
    ("prior_immunotherapy", r"anti-?PD-?(?:L)?1|PD-?1\s*/\s*PD-?L1|PD-?(?:L)?1\s+(?:inhibitor|antibod|blockade|agent)|immune\s+checkpoint|checkpoint\s+inhibitor|\bICIs?\b|pembrolizumab|nivolumab|atezolizumab|durvalumab|cemiplimab|tislelizumab|sintilimab|camrelizumab|toripalimab"),
    ("prior_platinum", r"platinum|cisplatin|carboplatin"),
    ("prior_egfr_tki", r"EGFR[- ]?TKIs?|EGFR\s+tyrosine\s+kinase\s+inhibitor|osimertinib|gefitinib|erlotinib|afatinib|dacomitinib|almonertinib|aumolertinib|furmonertinib|lazertinib"),
    ("prior_docetaxel", r"docetaxel"),
]
_PRIOR_CONTEXT = re.compile(r"prior|previous|previously|received|treated\s+with|treatment\s+with|exposure|progress|naive|naïve|refractory|failed|after", re.I)

PRESENCE = [
    ("brain_metastases_active",
     r"(?:untreated|active|symptomatic|unstable|progressive|uncontrolled)\s+(?:\w+\s+){0,2}(?:brain|CNS|central\s+nervous\s+system|intracranial)\s+metasta"
     r"|(?:brain|CNS|central\s+nervous\s+system|intracranial)\s+metasta\w*[^.;]{0,50}?(?:untreated|symptomatic|active|unstable|progressive|uncontrolled)"
     r"|leptomeningeal|meningeal\s+(?:carcinomatosis|metasta)"),
    ("interstitial_lung_disease", r"interstitial\s+lung\s+disease|\bILD\b|pneumonitis|pulmonary\s+fibrosis"),
    ("autoimmune_disease", r"autoimmune\s+disease"),
    ("hiv", r"\bHIV\b|human\s+immunodeficiency\s+virus"),
    ("hepatitis_b", r"hepatitis\s+B|\bHBV\b|HBsAg"),
    ("hepatitis_c", r"hepatitis\s+C|\bHCV\b"),
    ("pregnant", r"pregnant\s+or\s+(?:breast-?feeding|lactating|nursing)|(?:breast-?feeding|lactating|nursing)\s+or\s+pregnant|\bare\s+pregnant\b|negative\s+(?:serum\s+|urine\s+)?pregnancy\s+test"),
    ("measurable_disease", r"measurable\s+(?:disease|lesion|target\s+lesion)"),
]


def _categorical_records(line: Line) -> list[Criterion]:
    out: list[Criterion] = []
    text = line.text
    for name, cue in BIOMARKERS:
        for match in re.finditer(cue, text, re.I):
            window = text[max(0, match.start() - 50): match.end() + 60]
            if not _ALTERATION.search(window):
                continue
            clause = _clause(text, match.start(), match.end())
            if name == "egfr_mutation" and re.search(r"EGFR[- ]?TKI|tyrosine\s+kinase\s+inhibitor|osimertinib|gefitinib|erlotinib|afatinib", clause, re.I) \
                    and not re.search(r"mutat|exon|L858R|del", clause, re.I):
                break
            # Negation counts only in front of the marker, or as a status word
            # straight after it ("EGFR wild-type", "ALK-negative"). A wider
            # window picked up a "no" from the next clause.
            in_front = text[max(0, match.start() - 40): match.start()]
            in_front = in_front[max(in_front.rfind(";"), in_front.rfind(". ")) + 1:]
            right_after = text[match.end(): match.end() + 18]
            negated = bool(_NEGATED.search(in_front)) or bool(
                re.match(r"^[\s-]*(?:\w+\s+)?(?:negative|wild[- ]?type|non-?mutated)", right_after, re.I)) \
                or _negated_list(text, match.start())
            op = "absent" if negated else "present"
            out.append(Criterion(line.section, name, op, None, "", clause, 0.7, source="rules"))
            break
    for name, cue in PRIOR:
        match = re.search(cue, text, re.I)
        if not match:
            continue
        clause = _clause(text, match.start(), match.end())
        if not _PRIOR_CONTEXT.search(clause):
            continue
        if re.search(r"(?:combination|plus|followed\s+by|in\s+this\s+study|study\s+treatment|will\s+receive"
                     r"|after\s+the\s+(?:last|final)\s+dose\s+of)", clause, re.I) \
                and not re.search(r"prior|previous|received|progress", clause, re.I):
            continue
        # A washout ("an anti-PD-L1 agent within 5 half-lives") is a waiting
        # period, already read as a timing rule; as a prior-therapy record it
        # ruled a patient out for good.
        if re.search(r"half[- ]?li|\binterval\b|\bwash-?out\b|\bwithin\s+(?:the\s+)?(?:last\s+|past\s+)?(?:\d+|one|two|three|four|five|six)\s*"
                     r"(?:days?|weeks?|months?)|\b\d+\s*(?:days?|weeks?|months?)\s+(?:before|prior)", clause, re.I):
            continue
        # A rule about CTLA-4 blockade alone is narrower than "any prior
        # immunotherapy" and excluded a patient whose checkpoint inhibitor was PD-1.
        if name == "prior_immunotherapy" and re.search(r"CTLA|ipilimumab|tremelimumab", clause, re.I) \
                and not re.search(r"PD-?\(?L?\)?-?1|pembrolizumab|nivolumab|atezolizumab|durvalumab|cemiplimab", clause, re.I):
            continue
        negated = bool(re.search(r"\b(?:no|not|(?<!or )without|naive|naïve|never)\b[^.;]{0,70}$",
                                 text[max(0, match.start() - 90):match.start()], re.I)) \
            or bool(re.search(r"naive|naïve", clause, re.I))
        # "Participants must not have received prior ... immunotherapy" under
        # an exclusion heading excludes those who have; read as "absent" it
        # excluded everyone who had not.
        if negated and line.section == "exclusion" and re.search(
                r"\b(?:must|should|shall)\s+not\b|\bmustn't\b", text[max(0, match.start() - 90):match.start()], re.I):
            negated = False
        out.append(Criterion(line.section, name, "absent" if negated else "present", None, "",
                             clause, 0.7, source="rules"))
    for name, cue in PRESENCE:
        match = re.search(cue, text, re.I)
        if not match:
            continue
        clause = _clause(text, match.start(), match.end())
        if name == "pregnant" and re.search(r"negative", match.group(0), re.I):
            # "Must have a negative pregnancy test" requires not being pregnant
            # wherever it is filed. Under an exclusion heading, "absent" read as
            # excluding everyone who is not pregnant.
            op = "absent" if line.section == "inclusion" else "present"
            out.append(Criterion(line.section, name, op, None, "", clause, 0.75, source="rules"))
            continue
        if name == "measurable_disease":
            negated = bool(re.search(r"\b(?:no|non-?|without)\s*$", text[max(0, match.start() - 12):match.start()], re.I))
            out.append(Criterion(line.section, name, "absent" if negated else "present", None, "", clause, 0.8, source="rules"))
            continue
        if line.section == "exclusion":
            out.append(Criterion(line.section, name, "present", None, "", clause, 0.75, source="rules"))
        elif re.search(r"\b(?:no|not|(?<!or )without|free\s+of|absence\s+of)\b", text[max(0, match.start() - 60):match.start()], re.I):
            out.append(Criterion(line.section, name, "absent", None, "", clause, 0.75, source="rules"))
    return out


_PRIOR_LINES = [
    (re.compile(r"(?:at\s+least|≥|>=|a\s+minimum\s+of)\s*(one|two|three|1|2|3)\s+(?:prior\s+|previous\s+)?(?:\w+\s+){0,3}?(?:lines?|regimens?)", re.I), ">="),
    (re.compile(r"(?:no\s+more\s+than|not\s+more\s+than|≤|<=|up\s+to|a\s+maximum\s+of|at\s+most)\s*(one|two|three|four|1|2|3|4)\s+(?:prior\s+|previous\s+)?(?:\w+\s+){0,3}?(?:lines?|regimens?)", re.I), "<="),
    # "no more than 3 lines" contains "more than 3 lines"; the lookbehind keeps
    # the upper bound from also being read as a lower one.
    (re.compile(r"(?<!no\s)(?<!not\s)(?:more\s+than|>)\s*(one|two|three|1|2|3)\s+(?:prior\s+|previous\s+)?(?:\w+\s+){0,3}?(?:lines?|regimens?)", re.I), ">"),
]
_TREATMENT_NAIVE = re.compile(
    r"treatment[- ]na[iï]ve|no\s+prior\s+(?:systemic\s+)?(?:anti-?cancer\s+|anticancer\s+)?(?:therapy|treatment|chemotherapy)\s+for\s+(?:advanced|metastatic|recurrent|stage\s+IV)"
    r"|not\s+(?:have\s+)?(?:previously\s+)?received\s+(?:any\s+)?(?:prior\s+)?systemic\s+(?:therapy|treatment)\s+for\s+(?:advanced|metastatic)"
    r"|no\s+previous\s+line\s+of\s+treatment|first[- ]line\s+treatment\s+na[iï]ve"
    r"|(?:no|absence\s+of|without)\s+(?:any\s+)?(?:previous|prior)\s+(?:systemic\s+)?(?:anti-?cancer\s+)?"
    r"(?:treatment|therapy|chemotherapy)\s+for\s+(?:(?:or|the)\s+)?(?:[\w-]+\s+){0,4}?(?:advanced|metastatic|recurrent|stage\s+IV)"
    # "No prior treatment with systemic therapy for advanced NSCLC", "No prior
    # systemic anti-tumor therapy for the studied disease"
    r"|\bno\s+(?:prior|previous)\s+(?:treatment\s+with\s+)?(?:(?:systemic|anti-?tumou?r|antitumou?r|anti-?cancer|anticancer"
    r"|anti-?neoplastic|antineoplastic|NSCLC)\s+){0,3}(?:treatment|therapy|therapies)\s+for\s+"
    r"(?:the\s+)?(?:[\w-]+\s+){0,3}?(?:advanced|metastatic|recurrent|stage\s+IV|NSCLC|lung\s+cancer|stud(?:ied|y)\s+disease)"
    # "... non-small cell lung cancer with no prior systemic anti-cancer therapy"
    r"|\bwith\s+no\s+prior\s+systemic\s+(?:anti-?cancer\s+|anti-?tumou?r\s+)?(?:therapy|treatment)\b(?!\s+(?:for|within|in\s+the))", re.I)


def _prior_line_records(line: Line) -> list[Criterion]:
    text = line.text
    out = []
    for pattern, op in _PRIOR_LINES:
        match = pattern.search(text)
        if match:
            value = to_number(match.group(1))
            if value is not None:
                out.append(Criterion(line.section, "prior_lines", op, clean_number(value), "lines",
                                     _clause(text, match.start(), match.end()), 0.7, source="rules"))
    match = _TREATMENT_NAIVE.search(text)
    # "Treatment naive or have received prior standard therapy" is one of two
    # alternatives, not a first-line requirement.
    if match and re.match(r"[^.;]{0,30}?\bor\s+(?:have\s+|has\s+)?(?:received|progressed|failed|been\s+treated)",
                          text[match.end():], re.I):
        match = None
    if match and not out:
        out.append(Criterion(line.section, "prior_lines", "==", 0, "lines",
                             _clause(text, match.start(), match.end()), 0.7, source="rules"))
    # "Prior/concomitant therapy for stage IV disease" under exclusion rules out
    # anyone already treated for advanced disease; it was missed entirely.
    match = _PRIOR_FOR_ADVANCED.search(text)
    if match and _DURATION.search(_clause(text, match.start(), match.end())):
        match = None                       # a washout, read elsewhere
    if match and not out and not re.search(r"\b(?:no|not|without|absence\s+of)\b[^.;]{0,20}$", text[:match.start()], re.I):
        out.append(Criterion(line.section, "prior_lines", ">=", 1, "lines",
                             _clause(text, match.start(), match.end()), 0.65, source="rules"))
    return out


_PRIOR_FOR_ADVANCED = re.compile(
    r"\bprior(?:\s*/\s*concomitant)?\s+(?:systemic\s+)?(?:anti-?cancer\s+)?(?:therapy|treatment|chemotherapy)\s+for\s+"
    r"(?:the\s+)?(?:stage\s+IV|metastatic|advanced|recurrent)"
    # "The patient has undergone any systemic anti-cancer treatment for NSCLC"
    r"|\b(?:has|have)\s+(?:undergone|received)\s+any\s+(?:prior\s+)?(?:systemic\s+)?anti-?(?:cancer|tumou?r)\s+"
    r"(?:treatment|therapy)\s+for\s+(?:the\s+)?(?:NSCLC|lung\s+cancer|stage\s+IV|metastatic|advanced|recurrent)", re.I)


_HISTOLOGY = [
    ("non-squamous", r"non-?\s*squamous|nonsquamous"),
    ("squamous", r"(?<![A-Za-z])(?<!non-)(?<!non )squamous(?:\s+cell)?(?:\s+(?:carcinoma|histology|NSCLC|non-small))"),
    ("adenocarcinoma", r"adenocarcinoma"),
    ("nsclc", r"\bNSCLC\b|non-?\s*small[- ]cell\s+lung\s+(?:cancer|carcinoma)"),
]


_OTHER_SITES = re.compile(
    r"head\s+and\s+neck|\bHNSCC\b|breast|gastric|stomach|colorectal|\bcolon\b|rectal|ovar|prostat|melanoma|pancrea"
    r"|hepatocellular|\bHCC\b|renal|bladder|urothelial|cervical\s+(?:cancer|carcinoma)|cervix|endometri|esophag"
    r"|oesophag|glioblastoma|glioma|thyroid\s+(?:cancer|carcinoma)|sarcoma|mesothelioma|cholangio|biliary", re.I)


_STAGE_ROMAN = re.compile(r"\bstages?\s+((?:I{1,3}V?|IV)[ABC]?(?:\s*(?:,|/|-|–|or|and|to)\s*(?:stage\s+)?(?:I{1,3}V?|IV)[ABC]?)*)", re.I)
_STAGE_WORDS = re.compile(r"\b(metastatic|unresectable|locally\s+advanced|recurrent|advanced)\b", re.I)


def _stage_values(span: str) -> list[str]:
    """Stages in a span, with "IIIB/C or IV" read as IIIB, IIIC and IV.

    A bare letter after a slash inherits the numeral before it. Reading only
    the first token dropped "or IV", and a trial that names stage IV would
    have excluded every stage IV patient.
    """
    out, numeral, previous_end = [], "", 0
    for match in re.finditer(r"\b(IV|I{1,3})([ABC])?\b|(?<=/)\s*([ABC])\b", span, re.I):
        if match.group(1):
            numeral = match.group(1).upper()
            token = numeral + (match.group(2) or "").upper()
            if out and re.fullmatch(r"\s*(?:-|–|to|through)\s*(?:stage\s+)?", span[previous_end:match.start()], re.I):
                out.extend(_stage_range(out[-1], token)[1:])      # "II-IIIB" includes IIIA
            else:
                out.append(token)
        elif numeral:
            out.append(numeral + match.group(3).upper())
        previous_end = match.end()
        if re.match(r"\s*(?:non|NSCLC|lung|disease|cancer|carcinoma|\()", span[match.end():], re.I):
            break
    return list(dict.fromkeys(out))


STAGE_ORDER = ["I", "IA", "IB", "II", "IIA", "IIB", "III", "IIIA", "IIIB", "IIIC", "IV", "IVA", "IVB", "IVC"]


def _stage_range(low: str, high: str) -> list[str]:
    if low not in STAGE_ORDER or high not in STAGE_ORDER:
        return [low, high]
    a, b = STAGE_ORDER.index(low), STAGE_ORDER.index(high)
    return STAGE_ORDER[a:b + 1] if a <= b else [low, high]


_UNICODE_ROMAN = str.maketrans({"Ⅰ": "I", "Ⅱ": "II", "Ⅲ": "III", "Ⅳ": "IV", "Ⅴ": "V"})
_ARABIC_STAGE = re.compile(r"\b(stages?\s+)([1-4])([ABC])?\b", re.I)


def _stage_text(text: str) -> str:
    """Stage numerals as Roman capitals: "Stage 1", "stage Ⅱ, ⅢA" and "stage
    (9th edition: IB-IIIB)" were all missed, and each left a stage-IV patient
    open to a trial for resected early disease."""
    text = text.translate(_UNICODE_ROMAN)
    text = _ARABIC_STAGE.sub(lambda m: m.group(1) + ["I", "II", "III", "IV"][int(m.group(2)) - 1] + (m.group(3) or ""), text)
    return re.sub(r"\b(stages?)\s*\([^():]{0,30}:\s*", r"\1 ", text, flags=re.I)


def _stage_records(line: Line) -> list[Criterion]:
    """Disease stage, as the set of stages or descriptors the line allows.

    Only from lines that state the diagnosis, or name a stage outright, so
    "metastatic" in a sentence about prior treatment does not become a stage
    requirement.
    """
    text = _stage_text(line.text)
    if not re.search(r"histolog|cytolog|patholog|confirmed|diagnos|documented|target\s+population", text, re.I) \
            and not _STAGE_ROMAN.search(text):
        return []
    if not re.search(r"NSCLC|non-?\s*small[- ]cell|lung\s+(?:cancer|carcinoma)|tumou?r|carcinoma", text, re.I) \
            and not re.match(r"\W*(?:at\s+|clinical\s+|pathological\s+)?stages?\s+(?:I|V)", text, re.I):
        return []                      # "At stage II-IIIA (TNM Staging, Version 8)" names its stage first
    values = []
    roman = _STAGE_ROMAN.search(text)
    if roman:
        values += _stage_values(text[roman.start(1): roman.start(1) + 48])
    # "Unresectable locally advanced (stage III)" is stage III; the words
    # qualify the stage, they are not alternatives to it. As alternatives,
    # "unresectable" let a patient with stage IV disease through. Only "or
    # metastatic" and "or recurrent" next to a stage add to it.
    roman_values = bool(values)
    for m in _STAGE_WORDS.finditer(text):
        word = re.sub(r"\s+", " ", m.group(1).lower())
        if roman_values and not (word in ("metastatic", "recurrent")
                                 and re.search(r"(?:\bor|/)\s*(?:\w+\s+){0,2}$", text[max(0, m.start() - 25):m.start()], re.I)):
            continue
        values.append(word)
    values = list(dict.fromkeys(values))
    if not values:
        return []
    anchor = roman or _STAGE_WORDS.search(text)
    raw = _clause(line.text, anchor.start(), anchor.end()) if text == line.text else line.text
    return [Criterion(line.section, "stage", "in", values, "", raw, 0.6, source="rules")]


# "No systemic metastasis", "clinical stage T1N0M0": early-stage trials say
# "not stage IV" without naming a stage, and each one stayed open to a patient
# with metastatic disease.
STAGE_IV = ["IV", "IVA", "IVB", "IVC", "metastatic"]
_NO_DISTANT = re.compile(r"^\W*(?:no|without|absence\s+of)\s+(?:evidence\s+of\s+)?(?:any\s+)?(?:distant|systemic|extra-?thoracic)"
                         r"\s+metasta|\b(?:T\w{0,3}\s*N\w{0,3}\s*)?M0\b(?![^.;]{0,20}M1)", re.I)
_DISTANT = re.compile(r"^\W*(?:(?:presence|evidence)\s+of\s+|patients\s+with\s+|known\s+)?(?:(?:regional|nodal|local)\s+or\s+)?"
                      r"(?:distant|systemic|extra-?thoracic)\s+metasta", re.I)


def _metastasis_records(line: Line) -> list[Criterion]:
    text = line.text
    if re.search(r"eligible|allowed|permitted|except|unless|provided|brain|CNS|M1", text, re.I):
        return []
    if line.section == "inclusion":
        match = _NO_DISTANT.search(text)
        if match and (match.group(0).strip().upper().endswith("M0") is False or re.search(r"stage|TNM|cT|clinical", text, re.I)):
            return [Criterion(line.section, "stage", "not in", list(STAGE_IV), "",
                              _clause(text, match.start(), match.end()), 0.6, source="rules")]
    elif _DISTANT.search(text):
        match = _DISTANT.search(text)
        return [Criterion(line.section, "stage", "in", list(STAGE_IV), "",
                          _clause(text, match.start(), match.end()), 0.6, source="rules")]
    return []


def _histology_records(line: Line) -> list[Criterion]:
    text = line.text
    if re.search(r"other\s+than|another\s+malignan|second\s+primary", text, re.I):
        return []                  # about a different cancer, not this one's histology
    small_cell = re.search(r"(?<!non-)(?<!non )(?<!non)small[- ]cell\s+lung\s+(?:cancer|carcinoma)|\bSCLC\b", text, re.I)
    # "Histologically transformed SCLC, i.e. tumors initially diagnosed as
    # NSCLC" is about how the cancer arose, not a rule against small-cell.
    transformed = small_cell and (
        re.search(r"transform|mixed|combined|composite", text[max(0, small_cell.start() - 40):small_cell.start()], re.I)
        or re.match(r"\W{0,3}transform", text[small_cell.end():], re.I))
    if transformed:
        return []
    if small_cell and line.section == "exclusion":
        return [Criterion(line.section, "histology", "in", ["sclc"], "",
                          _clause(text, small_cell.start(), small_cell.end()), 0.7, source="rules")]
    if not re.search(r"histolog|cytolog|patholog|confirmed|diagnos|documented|target\s+population", text, re.I):
        return []
    # A line naming other cancers lists a basket trial's cohorts: "Head and Neck
    # Squamous Cell Carcinoma, Non-small Cell..." is not a squamous-only rule.
    if _OTHER_SITES.search(text):
        return []
    # A small-cell trial: "Histologically confirmed extensive-stage Small Cell
    # Lung Cancer (SCLC)" was read as no histology rule at all, and the trial
    # was dated for a patient with non-small-cell cancer.
    if small_cell and line.section == "inclusion" \
            and not re.search(dict(_HISTOLOGY)["nsclc"], text, re.I) \
            and not re.search(r"\b(?:not|other\s+than|excluding|except)\s+(?:\w+\s+){0,2}$",
                              text[max(0, small_cell.start() - 30):small_cell.start()], re.I):
        return [Criterion(line.section, "histology", "in", ["sclc"], "",
                          _clause(text, small_cell.start(), small_cell.end()), 0.7, source="rules")]
    # "Subjects with non-squamous NSCLC must have documented negative test
    # results for EGFR" sets a condition on a subgroup; it does not restrict
    # histology. Read as one, it excluded every patient with squamous cancer.
    if re.search(r"^\W*(?:for|in)\s+(?:subjects|patients|participants)\s+with\b|\b(?:subjects|patients|participants)\s+with\s+"
                 r"[^,;]{0,40}?\s+(?:must|should|need|are\s+required)\b|mutation\s+status|determination\s+of|test\s+results",
                 text, re.I):
        return []
    found = []
    for value, cue in _HISTOLOGY:
        match = re.search(cue, text, re.I)
        if match and re.search(r"(?:mixed|transformed|combined|component|element|features?)\s+(?:\w+\s+){0,2}$",
                               text[max(0, match.start() - 40):match.start()], re.I):
            continue                   # "mixed non-small cell lung cancer" qualifies another histology
        if match:
            found.append((match, value))
    if not found:
        return []
    # "NSCLC (adenocarcinoma or squamous cell carcinoma)" allows both subtypes;
    # reading the first in the table kept only squamous and ruled out two
    # patients with adenocarcinoma. A list that runs on to large-cell or "not
    # otherwise specified" allows any NSCLC.
    subtypes = [(m, v) for m, v in found if v != "nsclc"]
    if subtypes and not re.search(r"large[- ]cell|not\s+otherwise\s+specified|\bNOS\b|(?:any|all)\s+(?:\w+\s+)?(?:histolog|subtype)"
                                  r"|\b(?:or|versus|and)\s+others?\b|\bother\s+(?:histolog|subtype)", text, re.I):
        chosen = sorted(subtypes, key=lambda mv: mv[0].start())
    else:
        chosen = [(m, v) for m, v in found if v == "nsclc"] or sorted(found, key=lambda mv: mv[0].start())[:1]
    first = chosen[0][0]
    # "Not NSCLC in pathological analysis" under exclusion keeps NSCLC in; read
    # as "in" it excluded every NSCLC patient.
    negated = re.search(r"(?:^|[\s(])(?:not|non-?(?!small|squamous)|other\s+than)\s*$",
                        text[max(0, first.start() - 12):first.start()], re.I) \
        or re.search(r"\bnot\s+(?:predominantly|primarily|mainly)\s*$", text[max(0, first.start() - 30):first.start()], re.I)
    raw = _clause(text, first.start(), first.end())
    values = [v for m, v in chosen if _norm_ws(m.group(0)) in _norm_ws(raw)] or [chosen[0][1]]
    return [Criterion(line.section, "histology", "not in" if negated else "in", values, "", raw, 0.7, source="rules")]


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).lower()


def extract_line(line: Line) -> list[Criterion]:
    records = (_numeric_records(line) + _ecog_records(line) + _age_records(line)
               + _timed_records(line) + _categorical_records(line)
               + _prior_line_records(line) + _histology_records(line) + _stage_records(line)
               + _metastasis_records(line))
    records += _clearance_by_unit(line, {r.variable for r in records})
    unique: dict[tuple, Criterion] = {}
    for record in records:
        # The qualifier is part of a record's identity: "palliative radiation or
        # stereotactic radiosurgery within 7 days" is two rules with one window.
        key = (record.variable, record.operator, json.dumps(record.value, sort_keys=True),
               json.dumps(record.qualifier))
        unique.setdefault(key, record)
    for record in unique.values():
        record.line = line.number
    return list(unique.values())


class RuleExtractor:
    name = "rules"

    def extract(self, nct: str, criteria_text: str) -> list[Criterion]:
        out = []
        for line in split(nct, criteria_text):
            out.extend(extract_line(line))
        return out


_ANY_OTHER = re.compile(r"\b(?:any|all)\s+other\b|\bother\s+(?:systemic|anti-?cancer|anti-?tumou?r|anti-?neoplastic)", re.I)


def except_named(records: list[Criterion]) -> list[Criterion]:
    """"EGFR-targeted TKI within 7 days" and "Any other systemic anticancer
    therapy within 28 days": the second does not cover what the first names.
    Applied to osimertinib it held a patient a week past the 7-day rule. The
    same holds within one line: "systemic therapy within 28 days ... small
    molecule kinase inhibitors within 14 days"."""
    def named(pool):
        return {q for r in pool if r.variable == "washout_systemic_days" and r.qualifier and r.verified
                and r.inclusion_form()[0] in (">=", ">") and not _ANY_OTHER.search(r.raw)
                for q in r.qualifier if not q.startswith("except:") and q != "adjuvant"}
    everywhere = named(records)
    for record in records:
        if record.variable != "washout_systemic_days" or record.qualifier is not None \
                or record.inclusion_form()[0] not in (">=", ">"):
            continue
        excepted = named([r for r in records if r.line == record.line])
        if _ANY_OTHER.search(record.raw):
            excepted |= everywhere
        if excepted:
            record.qualifier = ["except:" + q for q in sorted(excepted)]
    return records


# ---------------------------------------------------------------------------
# model-backed extraction

DEFAULT_MODEL = "claude-sonnet-5-5"

SYSTEM_PROMPT = """\
You convert clinical-trial eligibility criteria into structured records.

Return one JSON array. Each element is one criterion:
{"line": <line number>, "polarity": "inclusion"|"exclusion", "variable": <name>,
 "operator": ">="|"<="|">"|"<"|"=="|"in"|"absent"|"present", "value": <number,
 string, list or null>, "unit": <unit exactly as written>, "raw": <the exact span
 of the line this record comes from, copied character for character>,
 "confidence": <0 to 1>}

Rules:
- polarity is the section heading the line sits under, never the wording.
- Encode what the sentence says. "Chemotherapy within 4 weeks" under exclusion
  is exclusion, washout_systemic_days, "<", 4, "weeks". Do not invert it.
- value and unit as written: 4 weeks stays 4 "weeks"; 1,500/mm3 stays 1500 "/mm3".
- "ECOG 0-1" is "<=" 1. "18 to 75 years" is two records.
- One record per criterion. A line with three lab thresholds is three records.
- If a requirement fits no variable, leave it out. Never force a near match.
- raw must be copied exactly from the line. It is checked character for character.

Variables: {variables}

Output only the JSON array."""


class ClaudeExtractor:
    """Model extraction. Key from ANTHROPIC_API_KEY, never stored or logged."""

    def __init__(self, model: str = DEFAULT_MODEL, max_tokens: int = 32000,
                 effort: str | None = None) -> None:
        try:
            import anthropic
        except ImportError as exc:                          # pragma: no cover
            raise RuntimeError("pip install anthropic for model extraction") from exc
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError("ANTHROPIC_API_KEY is not set; use RuleExtractor offline")
        self._client = anthropic.Anthropic()
        self.model, self.max_tokens, self.effort = model, max_tokens, effort
        self.name = f"claude ({model})"
        self.rejected: list[dict] = []

    def extract(self, nct: str, criteria_text: str) -> list[Criterion]:
        from .schema import VARIABLES
        lines = split(nct, criteria_text)
        # Lines nested under "one of the following" or "with the following
        # exceptions" say so, as they do for the verifier.
        listing = "\n".join(f"{l.number}| [{l.section}{', ' + l.context if l.context else ''}] {l.text}"
                             for l in lines)
        request = dict(
            model=self.model, max_tokens=self.max_tokens,
            system=SYSTEM_PROMPT.replace("{variables}", ", ".join(VARIABLES)),
            messages=[{"role": "user", "content": listing}])
        if self.effort:
            request["output_config"] = {"effort": self.effort}
        response = self._client.messages.create(**request)
        return parse_model_output(response_text(response), lines, self.rejected, self.name)


def response_text(response) -> str:
    stop = getattr(response, "stop_reason", None)
    text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()
    if stop == "max_tokens":
        raise RuntimeError("model response hit max_tokens; raise it rather than score a truncated extraction")
    if stop == "refusal" or not text:
        raise RuntimeError(f"no usable model output (stop_reason={stop})")
    return text


def parse_model_output(text: str, lines: list[Line], rejected: list[dict],
                       source: str = "model") -> list[Criterion]:
    """Parse, then validate every record against the schema. Invalid records are
    dropped and kept in `rejected` with the reason, so a model that returns junk
    shows up as a count rather than as silently missing criteria."""
    match = re.search(r"\[.*\]", text, re.S)
    try:
        rows = json.loads(match.group(0)) if match else []
    except json.JSONDecodeError as exc:
        rejected.append({"error": f"unparseable JSON: {exc}"})
        return []
    by_number = {l.number: l for l in lines}
    out = []
    for row in rows if isinstance(rows, list) else []:
        problems = validate(row) if isinstance(row, dict) else ["not an object"]
        line = by_number.get(row.get("line")) if isinstance(row, dict) else None
        if line is None:
            problems.append("line number does not exist in this trial")
        if problems:
            rejected.append({"row": row, "problems": problems})
            continue
        record = Criterion.from_dict(row)
        record.source = source
        record.line = line.number
        out.append(record)
    return out
