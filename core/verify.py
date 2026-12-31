"""The second pass: re-read every record against its own source sentence.

An extracted record is a claim about a sentence. This module checks the claim
against the sentence, field by field, without a model:

  raw         is the quoted span actually in the trial's text?
  polarity    does it match the heading the line sits under?
  variable    does the sentence mention the thing the record is about?
  value       does the number appear in the sentence, in the stated unit or an
              equivalent one ("28 days" is grounded by "4 weeks")?
  attachment  is that number attached to this variable, and not to a
              neighbouring one? "ANC >= 1.5, platelets >= 100" grounds both
              1.5 and 100, and a record saying platelets >= 1.5 must fail
  operator    does the comparison in the text match the record's operator?
              "within 4 weeks" is "<", and a record saying ">=" must fail
  negation    does a "present" record contradict a "no"/"without" in front of
              its subject, or an "absent" record lack one?
  sense       could anybody have meant it? A neutrophil count of 1500 billion
              per litre, or a trial that turns people away for a good one, is
              a slip in the text or in the reading

Every check is a vote. A record is verified only if every vote passes, and an
unverified record is excluded from matching: it becomes "unknown" for the
patient rather than a pass or a fail. That is the honest behaviour the spec
asks for: disagreement means the criterion is not trusted.

Two deliberate choices:

The comparator reading here is written separately from the extractor's. If
the verifier imported the extractor's parser, the two would agree whenever
they shared a bug, and agreement would measure nothing.

A record whose operator was inferred rather than read ("4 weeks prior to the
first dose", with no "within" or "at least") fails the operator check. The
inference is usually right. It is still an inference, and the point of this
layer is to keep inferences out of a patient's eligibility date.
"""
from __future__ import annotations

import re

from .criteria import ALTERNATIVES, split
from .schema import EITHER_OF, LESS_IS_BETTER, MORE_IS_BETTER, POSSIBLE, PRESENCE, Criterion, VARIABLES, validate
from .units import normalise

LAB_LIKE = {"anc", "platelets", "hemoglobin", "creatinine_clearance", "serum_creatinine",
            "bilirubin", "ast_alt", "albumin", "qtc_ms", "lvef_percent", "pd_l1_tps",
            "karnofsky", "ecog", "life_expectancy_weeks"}

# Independent of extract.py on purpose; see the module docstring.
_OPS_BEFORE = (
    ("<", r"within\s+(?:at\s+least|a\s+minimum\s+of|a\s+(?:period|time|window)\s+of)\s*$"),
    (">=", r"(?:≥|>=|=>|>\s*/\s*=|at least|n(?:o|ot) (?:less|lower|fewer) than|not below|minimum(?: of)?|greater than or equal to|more than or equal to)\s*$"),
    ("<=", r"(?:≤|<=|=<|<\s*/\s*=|n(?:o|ot) (?:more|longer|greater|higher|larger) than|not (?:above|over)|not (?:to )?exceed(?:ing)?|up to|at most|maximum(?: of)?|less than or equal to|equals? to or (?:less|lower) than)\s*$"),
    ("<", r"(?:within the (?:shorter|longer|lesser|greater) of [^;]{0,40}?\bor|within(?: the (?:last|past|previous|preceding))?|in the (?:last|past|previous|preceding)|<|less than|lower than|below|under|fewer than|shorter than)\s*$"),
    (">", r"(?:>|greater than|more than|higher than|above|over|exceed(?:s|ing)?|longer than)\s*$"),
)
# A unit may sit between the number and "or less": "40% or less", "100 mg/dL or more".
_OPS_AFTER = ((">=", r"^\s*(?:[\w%/^.×]+\s+){0,3}?or (?:more|greater|higher|older|longer|above)\b"),
              ("<=", r"^\s*(?:[\w%/^.×]+\s+){0,3}?or (?:less|lower|fewer|younger|below)\b"))
_RANGE_UPPER = re.compile(r"[0-9]\s*,?\s*(?:-|–|~|to|or|and|,)\s*$")
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
          "eight": 8, "nine": 9, "ten": 10, "twelve": 12}
_NUMBER = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twelve)\b)"
                     r"\s*([^\d;,.()]{0,30})", re.I)
# "Treatment-naive" states a value of zero without writing a zero.
# "Prior therapy for stage IV disease" states one or more lines without a numeral.
_IMPLICIT_ONE = re.compile(r"\bprior(?:\s*/\s*concomitant)?\s+(?:systemic\s+)?(?:anti-?cancer\s+)?(?:therapy|treatment|"
                           r"chemotherapy)\s+for\s+(?:the\s+)?(?:stage\s+IV|metastatic|advanced|recurrent)"
                           r"|\b(?:has|have)\s+(?:undergone|received)\s+any\s+(?:prior\s+)?(?:systemic\s+)?anti-?(?:cancer|tumou?r)\s+"
                           r"(?:treatment|therapy)\s+for\s+(?:the\s+)?(?:NSCLC|lung\s+cancer|stage\s+IV|metastatic|advanced|recurrent)"
                           # "failed standard therapy" says there was at least one
                           r"|\b(?:progress\w*|fail\w*|refractory|relapse\w*|exhausted|resistant)\b[^.;]{0,60}\bstandard\b"
                           r"|\bstandard\b[^.;]{0,20}\b(?:therapy|treatment)\s+ha(?:s|ve)\s+failed", re.I)
_IMPLICIT_ZERO = re.compile(r"na[iï]ve|newly[- ]diagnosed|no\s+(?:prior|previous)|not\s+(?:have\s+)?(?:previously\s+)?received|"
                            r"untreated|previously\s+untreated|no\s+previous\s+line", re.I)
# "Patients with ROS1 fusions are eligible provided they progressed on a TKI"
# allows a fusion; it does not require one. Recording it as a requirement would
# exclude every patient without the fusion, which is the opposite of the text.
_ALLOWANCE = re.compile(
    r"\b(?:are|is|will\s+be|may\s+be)\s+(?:also\s+)?(?:eligible|allowed|permitted|acceptable|included)\b"
    r"|\beligible\s+(?:provided|if)\b|\bmay\s+(?:enrol|enroll|participate)\b|\bare\s+not\s+excluded\b", re.I)
# Written here independently of extract.py, for the same reason as the
# comparator table: the check must not share the extractor's blind spots.
_OTHER_TREATMENT = re.compile(
    r"autoimmun|immunosuppress|adverse\s+(?:event|reaction)|\birAEs?\b|toxicit|infection|antibiotic|antiviral"
    r"|tubercul|bleeding|anticoagul|\bINR\b|transfusion|growth\s+factor|G-?CSF|hepatitis|\bHIV\b"
    r"|replacement\s+therapy|blood\s+pressure|hypertensi|imAE|immune[- ](?:mediated|related)\s+(?:adverse|toxicit|event)"
    r"|CYP\w*|P-?gp|proton\s+pump|\binducers?\b|concomitant"
    r"|anti-?retroviral|(?-i:\bART\b)|HAART|anti-?viral|antiplatelet|clopidogrel|anti-?infective|nitroglycerin"
    r"|appetite|alcohol|addict|drug\s+abuse|\bsubstrates?\b|conazole", re.I)
# "Subjects must not be more than 24 weeks from standard of care treatment",
# filed under exclusion, requires recent treatment; read with the exclusion
# heading's usual negation it became a 24-week wait.
_NEGATED_REQUIREMENT = re.compile(r"\b(?:must|should|may|can|will)\s*(?:not|n't)\s+(?:be\s+|have\s+been\s+)?"
                                  r"(?:more|less|longer|shorter|greater|fewer)\s+than", re.I)
ELAPSED = {v for v in VARIABLES if v.startswith("washout") or v.startswith("days_since")}
# A limit for one part of the trial: "≤75 years old (stage Ia); ≥18 years old
# (stage Ib)". The schema has no parts, so the record would apply to everyone.
_PART_LIMIT = re.compile(r"^[^;.]{0,30}?\(\s*(?:stage|phase|part|cohort|arm|group|module)\s+[\w-]{1,5}\s*\)", re.I)
# "Cohort 1: Subjects with ... who have failed prior immunotherapy and/or
# platinum" is that cohort's rule, and other parts of the trial do not ask it.
_PART_LABEL = re.compile(
    r"^\W*(?:(?:dose[- ])?(?:expansion|escalation)\s+(?:phase|part|cohorts?)|(?:expansion\s+)?(?:cohorts?|parts?|arms?|"
    r"groups?|modules?)\s+[\w.-]{1,6}(?:\s*(?:and|,|&)\s*[\w.-]{1,6})*|phase\s+(?:1|2|I|II)[ab]?)\b[^:]{0,60}:"
    r"|\b(?:for|in)\s+(?:patients\s+in\s+|participants\s+in\s+)?(?:cohorts?|parts?|arms?)\s+[\w.-]{1,6}\s+only\b"
    r"|\b(?:cohorts?|parts?|arms?)\s+[\w.-]{1,6}\s+only\s*:"
    r"|^\W*(?:cohorts?|parts?|arms?|phase)\s+[\w.-]{1,6}\s+only\s*\)"
    r"|^\W*(?:(?:cohorts?|parts?|arms?|groups?|modules?)\s+[\w.-]{1,6}(?:\s*(?:,|and|&)\s*(?:(?:cohorts?|parts?|arms?|groups?"
    r"|modules?)\s+)?[\w.-]{1,6})*)\s+(?:patients|participants|subjects)\b"
    r"|^\W*(?:in|for)\s+(?:cohorts?|parts?|arms?|groups?|modules?)\s+[\w.-]{1,6}\b[^:,]{0,30},", re.I)
# A rule for a cohort with a different cancer, in a basket trial.
# Each site needs its cancer noun: "breastfeeding", "pancreatitis", "ovarian
# failure" and "non-melanoma skin cancer" are not cohorts.
_CANCER_NOUN = r"\s+(?:cancer|carcinoma|adenocarcinoma|tumou?rs?|neoplasm)"
_OTHER_CANCER_SITE = re.compile(
    r"(?:pancreatic|breast|prostate|colorectal|colon|gastric|stomach|ovarian|bladder|renal\s+cell|endometrial"
    r"|cervical|esophageal|oesophageal|thyroid|biliary|head\s+and\s+neck)" + _CANCER_NOUN +
    r"|\bLAPC\b|\bPDAC\b|\bTNBC\b|\bHNSCC\b|\bHCC\b|hepatocellular|urothelial|(?<!non-)(?<!non )melanoma"
    r"|glioblastoma|glioma|mesothelioma|(?<!Kaposi's )(?<!Kaposi )(?<!rat )sarcoma|(?<!anaplastic )lymphoma(?!\s+kinase)"
    r"|leuka?emia|myeloma", re.I)
_LUNG = re.compile(r"NSCLC|non[\s-]?small[\s-]?cell|\blung\b|solid\s+tumou?rs?", re.I)
# "Patients with treated brain metastases are eligible if stable for 4 weeks
# and off steroids for 14 days" sets timings for one group of patients. The
# schema cannot attach a rule to a condition, so the record is not trusted.
_BRAIN_CONDITION = re.compile(
    r"(?:brain|CNS|intracranial)\s+metasta\w*[^.;]{0,120}?(?:eligible|allowed|permitted|may\s+(?:participate|be\s+"
    r"enrolled|be\s+included)|provided|stable|stability)"
    r"|(?:eligible|may\s+(?:participate|be\s+enrolled|be\s+included))[^.;]{0,120}?(?:brain|CNS|intracranial)\s+metasta"
    r"|(?:brain|CNS)\s+metasta\w*\s+(?:subjects|patients|participants)"
    r"|(?:cerebral|meningeal|leptomeningeal)\s+metasta\w*.{0,160}?\b(?:eligible|allowed|permitted|stable|asymptomatic)\b", re.I)
# "Major surgery of the GI tract in the past five years": the profile says when
# the last operation was, not what was operated on.
_ONE_ORGAN = re.compile(r"\b(?:GI\s+tract|gastro-?intestinal|gastric|bowel|abdominal|intestinal|cardiac|heart|coronary|"
                        r"intracranial|brain|cranial|spinal|hepatic|liver|bariatric|orthop\w+)\b[^.;]{0,25}?\b(?:surger|operation|resection|procedure)"
                        r"|\b(?:surger\w*|operation|resection)\s+(?:of|on|to|involving)\s+the\s+(?:GI|gastro|bowel|abdom|heart|brain|spine|liver)", re.I)
_CANCER_TREATMENT = re.compile(
    r"chemo|cytotoxic|anti-?cancer|anticancer|anti-?tumou?r|antitumou?r|anti-?neoplastic|immunotherap"
    r"|\bTKI|tyrosine|antibod|\bADC|PD-?L?1|checkpoint|platinum|targeted", re.I)
_LASTED = re.compile(r"clinical\s+benefit|benefit\s+lasting|lasting\s+(?:for\s+)?(?:at\s+least|≥|>)"
                     r"|stable\s+disease\s+(?:for|lasting)|duration\s+of\s+(?:response|benefit|treatment)"
                     r"|progressed\s+(?:more|less|>|<|≥|≤|within)", re.I)
_NEGATION = re.compile(r"\b(?:no|not|without|negative|wild[- ]?type|absence|absent|free of|naive|naïve|never|lack\w*)\b", re.I)
# "Age ≥ 18 years and suitable for lung cancer surgery" names surgery and
# states 18 years, so it grounds a record saying 18 years since surgery. The
# number is an age. Three such records put a patient's opening dates in 2043.
_AGE_BEFORE = re.compile(r"\b(?:age[ds]?|adults?)\b[^.;]{0,25}$", re.I)
_ADULTS_FROM = re.compile(r"\b(?:patients?|participants?|subjects?|persons?|people|men|women)\s*(?:aged\s*)?(?:≥|>|at\s+least|over)\s*$", re.I)
_AGE_AFTER = re.compile(r"^\s*-?\s*(?:years?|yrs?)?\s*-?\s*(?:old\b|of\s+age\b|or\s+(?:older|above|over)\b)", re.I)


def numeric_value(record: Criterion) -> bool:
    return isinstance(record.value, (int, float)) and not isinstance(record.value, bool)


def _fmt(value) -> str:
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _cue_positions(variable: str, text: str) -> list[int]:
    spec = VARIABLES.get(variable)
    if not spec:
        return []
    out = []
    for cue in spec.cues:
        if variable == "creatinine_clearance" and cue == "gfr":
            pattern = r"(?<![A-Za-z])e?GFR\b"            # case matters: EGFR is the receptor
            flags = 0
        else:
            # Hyphens and spaces are interchangeable ("non-small cell", "non-small-cell"),
            # and a short gene name may carry a digit ("NTRK1"), so the right-hand
            # boundary only refuses letters.
            body = re.escape(cue).replace(r"\-", r"[\s-]?").replace(r"\ ", r"[\s-]?")
            pattern = (r"(?<![a-z0-9])" + body + r"s?(?![a-z])") if len(cue) <= 4 else body
            flags = re.I
        out.extend(m.start() for m in re.finditer(pattern, text, flags))
    return sorted(out)


# The unit a number carries says which measurement it can be. A record that
# claims "serum creatinine >= 60 ml/min" names the right words and a stated
# number, and still cannot be right: ml/min is a clearance.
_UNIT_FAMILY = (
    ("clearance", r"m[lL]\s*/\s*min"),
    ("uln", r"ULN|upper\s+limit"),
    ("count", r"(?-i:G)\s*/\s*L|10\s*\^?\s*\(?\s*[39³⁹]|109\s*/|(?:/|per\b)\s*(?:[uµμ]L|mcL|mm\s*\^?[3³]|cmm|cubic|microl|L\b)|cells"),
    ("mass_conc", r"m?g\s*/\s*d?L|mmol\s*/\s*L|[uµμ]mol\s*/\s*L|grams?\s+per"),
    ("percent", r"%|percent"),
    ("ms", r"\bms(?:ec)?\b"),
    ("time", r"\b(?:days?|weeks?|wks?|months?|years?|yrs?)\b|half[- ]?li"),
)
_ALLOWED_FAMILIES = {
    "creatinine_clearance": {"clearance"}, "serum_creatinine": {"uln", "mass_conc"},
    "anc": {"count"}, "platelets": {"count"}, "hemoglobin": {"mass_conc"},
    "bilirubin": {"uln", "mass_conc"}, "ast_alt": {"uln"}, "albumin": {"mass_conc"},
    "qtc_ms": {"ms"}, "lvef_percent": {"percent"}, "pd_l1_tps": {"percent"},
    "karnofsky": {"percent"}, "life_expectancy_weeks": {"time"},
}


def _unit_family(text: str) -> str | None:
    head = text.strip()[:24]
    for family, pattern in _UNIT_FAMILY:
        if re.match(r"\s*(?:x|×|\*|times)?\s*(?:" + pattern + ")", head, re.I):
            return family
    return None


_SYNONYMS = {
    "nsclc": r"nsclc|non[\s-]?small[\s-]?cell",
    "sclc": r"(?<!non-)(?<!non )\bsclc\b|(?<!non-)(?<!non )small[\s-]?cell",
    "non-squamous": r"non[\s-]?squamous|nonsquamous",
    "squamous": r"squamous",
    "locally advanced": r"locally[\s-]+advanced",
}


def _value_named(value: str, raw: str) -> bool:
    pattern = _SYNONYMS.get(value.lower())
    if pattern is None:
        pattern = r"(?<![A-Za-z])" + re.escape(value).replace(r"\ ", r"[\s-]+") + r"(?:e?s)?(?![A-Za-z])"
    return bool(re.search(pattern, raw, re.I))


# Written apart from the extractor's stage reader. Trials write the stage as
# "Stage 1", "stage Ⅱ, ⅢA" or "IB-IIIB"; a stage inside a stated range is named
# by that range.
_STAGES = ["0", "I", "IA", "IA1", "IA2", "IA3", "IB", "II", "IIA", "IIB", "III", "IIIA", "IIIB", "IIIC",
           "IV", "IVA", "IVB", "IVC"]
_GLYPHS = {"Ⅰ": "I", "Ⅱ": "II", "Ⅲ": "III", "Ⅳ": "IV"}
_ROMAN = r"(?:IV|I{1,3})(?:[ABC][123]?)?"


def _stage_named(value: str, raw: str) -> bool:
    if value.upper() in ("IV", "IVA", "IVB", "IVC", "METASTATIC") and re.search(
            r"(?:distant|systemic|extra-?thoracic)\s+metasta|\bM[01]\b", raw, re.I):
        return True
    text = "".join(_GLYPHS.get(ch, ch) for ch in raw)
    text = re.sub(r"\b(IV|I{1,3})([abc])\b", lambda m: m.group(1) + m.group(2).upper(), text)      # "Stage II-IIIb"
    text = re.sub(r"\b(IV|I{1,3})([ABC])/([ABC])\b", r"\1\2/\1\3", text)        # "IIIB/C"
    text = re.sub(r"\b(stages?\s+)([1-4])([ABC])?\b",
                  lambda m: m.group(1) + ("I", "II", "III", "IV")[int(m.group(2)) - 1] + (m.group(3) or ""),
                  text, flags=re.I)
    if _value_named(value, text):
        return True
    value = value.upper()
    if value not in _STAGES:
        return False
    for m in re.finditer(r"\b(" + _ROMAN + r")\s*(?:-|–|to|through)\s*(?:stage\s+)?(" + _ROMAN + r")\b", text):
        low, high = m.group(1), m.group(2)
        if low in _STAGES and high in _STAGES and _STAGES.index(low) <= _STAGES.index(value) <= _STAGES.index(high):
            return True
    return False


def _main_clause(raw: str, position: int) -> str:
    """The clause holding the cue, with parentheticals removed.

    "Untreated brain metastases (patients with treated ones are eligible
    provided ...)" is an exclusion of untreated metastases. The allowance lives
    in the parenthesis and in a different clause, and judging the record by it
    blocked a correct criterion. The first version of this check did exactly
    that, on roughly a third of what it flagged.
    """
    start = max(raw.rfind(";", 0, position), raw.rfind(". ", 0, position)) + 1
    ends = [p for p in (raw.find(";", position), raw.find(". ", position)) if p != -1]
    clause = raw[start:min(ends) if ends else len(raw)]
    for _ in range(2):
        clause = re.sub(r"\([^()]*\)", " ", clause)
    return clause


# Written apart from the extractor's version. A time limit on an event runs
# the other way from its comparison word when the event is negated: "no live
# vaccine within 30 days" asks for at least 30 days since one.
_FLIP = {"<": ">=", "<=": ">", ">=": "<", ">": "<="}
_NEGATORS = re.compile(r"\b(?:no|not|never|none|without)\b|n't\b", re.I)
_NOT_NEGATORS = re.compile(
    r"\bnot\s+(?:be\s+)?(?:limited|including|includ\w*|only|otherwise|applicable|more|less|longer|shorter|greater|fewer|"
    r"exceed\w*|to\s+exceed|counted|eligible|candidates?|suitable|amenable|recovered|resolved)"
    r"|\b(?:if|or|whether(?:\s+or)?)\s+not\b|\bno\s+(?:more|less|longer|shorter|greater|fewer)\s+than", re.I)
_UNNEGATE = re.compile(r"\b(?:unless|except|provided|if|but|however|allowed|permitted|as\s+long\s+as)\b|,\s*and\b"
                     r"|\b(?:is|are|was|were)\s+(?:within|less|more|no|not|at)\b|\b(?:should|must|shall|will|can|may)\s+be\b", re.I)


# A record that demands recent treatment rules out everyone treated longer ago,
# and everyone never treated. Of the sentences that produced one, most were
# about something else: when a tissue sample was taken, what a note permits,
# one of several alternatives, a planned course.
_SPECIMEN = re.compile(r"\b(?:specimens?|samples?|sampling|archiv\w*|slides|tissue\s+(?:samples?|specimens?|blocks?)|"
                       r"biops(?:y|ies)\s+(?:samples?|specimens?|tissue)|imaging|scans?|MRI|PET|CT\s+(?:chest|scan)|"
                       r"laborator\w*|lab\s+values|blood\s+(?:count|test\w*|sampl\w*)|physical\s+exam\w*|"
                       r"history\s+(?:&|\\&|and)\s+physical|assessments?)\b", re.I)
_SOFT_RULE = re.compile(r"\b(?:allowed|permitted|acceptable|eligible|may\s+be\s+used|however|ideally|preferably)\b", re.I)
_RECENCY_ALTERNATIVES = re.compile(r"^\W*(?:or|either)\b|\(a\)[^.;]*\bor\b|\b(?:newly\s+diagnosed|na[iï]ve|planned|plan\s+to|"
                                   r"currently\s+(?:being\s+)?(?:receiving|administered))\b", re.I)
_RECENCY_LASTED = re.compile(r"\bfor\s+(?:a\s+maximum\s+of|up\s+to|no\s+more\s+than|at\s+most|less\s+than)\b"
                             r"|\brecover\w*\s+within|\bimproved\s+to\b", re.I)
_RECENCY_FUTURE = re.compile(r"\b(?:must|will|should|shall)\s+be\s+(?:initiated|started|administered|given|begun)\b", re.I)


def _recency_doubts(raw: str, line_text: str) -> list[str]:
    if _SPECIMEN.search(raw):
        return ["the time limit is on a specimen or a test, not on a treatment"]
    if _SOFT_RULE.search(raw):
        return ["the sentence permits or prefers something here; it does not require recent treatment"]
    if re.match(r"\W*if\b", raw, re.I) or re.search(r",\s*if\b", raw, re.I):
        return ["the time limit applies only if the treatment was given; the schema cannot attach a rule to a condition"]
    if _RECENCY_ALTERNATIVES.search(raw) or re.match(r"\W*(?:or|either)\b", line_text, re.I):
        return ["recent treatment is one of several alternatives here; the schema has no OR"]
    if _RECENCY_LASTED.search(raw):
        return ["the duration measures how long something lasted or a recovery, not time since a treatment"]
    if _RECENCY_FUTURE.search(raw):
        return ["the time limit is on treatment given in the study, not on past treatment"]
    return []


_MUTATION = {"ras_mutation", "driver_mutation"}
_ONE_GROUP = re.compile(r"\b(?:patients|participants|subjects|people)\s+(?:with(?:out)?|who|whose|harbou?ring)\b[^.;]{0,200}?"
                        r"\b(?:must|should|need\s+to|are\s+(?:eligible|required|allowed|permitted)|may|have\s+(?:received|progressed|failed))\b", re.I)


def _mutation_doubts(record: Criterion, raw: str, line_text: str) -> list[str]:
    """Sentences that name a mutation without asking anyone to have it or not."""
    if re.search(r"\bdefined\s+as\b", raw, re.I):
        return ["the sentence defines a term"]
    if record.polarity == "exclusion" and re.search(r"\b(?:unless|except(?:ions?)?)\b", line_text, re.I):
        return ["the exclusion has an exception; the schema cannot hold one"]
    if _ONE_GROUP.search(raw):
        return ["the rule is for patients with or without such a mutation, not a demand to have one"]
    if re.search(r"\bor\b[^.;]{0,30}\b(?:targeted\s+(?:drug\s+)?therapy|progress\w*|failed|failure)\b", raw, re.I):
        return ["treatment for the mutation is offered as an alternative; the schema has no OR"]
    return []


# Written apart from the title reader: words that say the trial is, or is not,
# for people who have had no treatment, or whose cancer has not spread.
_TITLE_SAYS = {
    "prior_lines": (r"first[- ]?line|\b1L\b|na[iï]ve|untreated",
                    r"\b(?:after|since|following|failure|failed|progress\w*|second|maintenance|re-?challenge|response\s+to|relapsed|"
                    r"refractory|resistan(?:t|ce)|(?<!un)(?<!na[iï]ve )treated)\b"),
    "stage": (r"resect|early|adjuvant|operati|lobectomy|segmentectomy|surgery|surgical|\bVATS\b|stage\s+(?:I|1|2|3)|locally[- ]advanced|operable",
              r"\b(?:metasta\w*|stage\s+IV|unresectable|inoperable|recurren\w*|oligomet\w*|solid\s+tumou?rs?)\b"),
}


def verify_title(record: Criterion, title: str) -> tuple[bool, list[str]]:
    """The second reading of what the title was taken to say."""
    reasons = [f"not a valid record: {p}" for p in validate(record.as_dict())]
    if record.raw != title:
        reasons.append("the quoted text is not the title")
    if record.variable in _TITLE_SAYS:
        needed, spoiled = _TITLE_SAYS[record.variable]
        if not re.search(needed, title, re.I):
            reasons.append(f"nothing in the title says anything about {record.variable.replace('_', ' ')}")
        if re.search(spoiled, title, re.I):
            reasons.append("other words in the title speak against it")
    elif record.operator == "present":
        cues = _cue_positions(record.variable, title)
        if not cues:
            reasons.append(f"nothing in the title names {record.variable.replace('_', ' ')}")
        elif re.search(r"\b(?:negative|without|wild|lacking)\b", title[max(0, cues[0] - 20):cues[0] + 30], re.I):
            reasons.append("the title negates it")
    else:
        reasons.append("the title is not read for this")
    return not reasons, reasons


def _offered_as_either(variable: str, line_text: str) -> bool:
    """Is this limit one of two ways to qualify, "A or B"? The extractor asks one
    pattern; this takes the line apart into clauses and looks between the names."""
    for clause in re.split(r";|\.\s|\band\b(?!\s*/\s*or)", line_text, flags=re.I):
        # "Creatinine clearance" does not name the creatinine, nor "Karnofsky performance status" the ECOG score.
        named = {v: [p for p in _cue_positions(v, clause)
                     if not (v == "serum_creatinine" and re.match(r"\w+\s*(?:clearance|CL\b)", clause[p:], re.I))
                     and not (v == "ecog" and re.search(r"karnofsky\s+$", clause[:p], re.I))]
                 for v in (variable, EITHER_OF[variable])}
        for a in named[variable]:
            for b in named[EITHER_OF[variable]]:
                between = clause[min(a, b):max(a, b)]
                if re.search(r"\bor\b", between, re.I) or (variable in ("ecog", "karnofsky") and between.rstrip().endswith("(")):
                    return True
    return False


# "Clearance ≥ 60 for participants with creatinine above normal": the others have no such limit.
_IF_CREATININE = re.compile(r"\b(?:for|if|in|when)\b[^.;]{0,40}\bcreatinine\b(?!\s*clearance)[^.;]{0,20}(?:>|above|greater|higher|exceed)", re.I)
_BOTH_SEXES = re.compile(r"\b(?:males?|men)\b.*\b(?:females?|women)\b|\b(?:females?|women)\b.*\b(?:males?|men)\b", re.I | re.S)


_TREATED_BEFORE = {"prior_immunotherapy", "prior_platinum", "prior_egfr_tki", "prior_docetaxel"}
# "Checkpoint inhibitors received less than 6 months from screening" is a wait, not a never.
_TIME_LIMIT = re.compile(r"(?:less\s+than|fewer\s+than|<|≤|within|in\s+the\s+(?:last|past))\s*(?:the\s+(?:last|past)\s+)?(?:≤\s*)?"
                         r"(?:\d+|one|two|three|four|five|six|twelve)\s*-?\s*(?:day|week|month|year)", re.I)
_SYSTEMIC_WORDS = re.compile(r"chemo|systemic|anti-?\s?(?:cancer|tumou?r|neoplastic)|immun|PD-?L?1|targeted|TKI|kinase|antibod|biologic|drug"
                             r"|agent|hormon|endocrin|cytotox|medic|inhibitor|pharmaceutic", re.I)


_NAMED_DISORDER = re.compile(r"thrombocytopeni|neutropeni|cytopeni|\bana?emi[ac]", re.I)
_WITHIN_YEARS = re.compile(r"\bwithin\b|\b(?:last|past|previous|preceding)\s+(?:\d|ten|twenty)", re.I)
_DENIED_BEFORE = re.compile(r"\b(?:no|not|without|absence of|free of)\b[^.;:]*$", re.I)


def _limit_operator(op: str, raw: str, position: int) -> str:
    """"Must not have a QTc > 470" asks for one of at most 470."""
    return _FLIP[op] if op in (">", ">=") and _DENIED_BEFORE.search(raw[:position]) else op


def _sense_doubts(record: Criterion, raw: str) -> list[str]:
    """Rules read as their words stand that nobody can have meant."""
    op, _ = record.inclusion_form()
    floor, ceiling = op in (">", ">="), op in ("<", "<=")
    asked, unit = normalise(record.variable, record.value, record.unit)
    if record.variable in POSSIBLE and asked is not None:
        low, high = POSSIBLE[record.variable]
        if not low <= asked <= high:
            return [f"no patient could have {_fmt(asked)} {unit}; the unit is a slip in the text or was misread"]
    if record.variable in MORE_IS_BETTER and ceiling or record.variable in LESS_IS_BETTER and floor:
        if record.polarity == "exclusion":
            return ["as read it would turn patients away for a good value; it is likely a requirement under the wrong heading"]
        if not _NAMED_DISORDER.search(raw):
            return ["as read it would ask for a poor value; it is likely one of several ways to qualify, or a slip"]
    if record.variable == "age_years" and ceiling and asked <= 21:
        return ["as read it would turn every adult away; the limit is one group's, or under the wrong heading"]
    return []


def _elapsed_operator(op: str, raw: str, position: int, polarity: str) -> str:
    plain = raw
    for _ in range(3):
        plain = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", lambda m: " " * len(m.group(0)), plain)
    window = _NOT_NEGATORS.sub(lambda m: " " * len(m.group(0)), plain[max(0, position - 160):position])
    negators = list(_NEGATORS.finditer(window))
    if op in ("<", "<=") and negators and not _UNNEGATE.search(window[negators[-1].end():]):
        op = _FLIP[op]
    return op


def _textual_operator(text: str, start: int, end: int) -> str | None:
    before = text[max(0, start - 48):start]
    after = text[end:end + 40]
    for op, pattern in _OPS_BEFORE:
        if re.search(pattern, before, re.I):
            return op
    for op, pattern in _OPS_AFTER:
        if re.search(pattern, after, re.I):
            return op
    if _RANGE_UPPER.search(before):
        return "<="                                       # "0-1", "18 to 75": the upper end
    return None


def _grounding_numbers(record: Criterion, raw: str) -> list[re.Match]:
    """Number occurrences in raw that state the record's value, directly or
    after unit conversion."""
    target, _ = normalise(record.variable, record.value, record.unit)
    hits = []
    for match in _NUMBER.finditer(raw):
        token = match.group(1).lower()
        try:
            number = float(_WORDS[token]) if token in _WORDS else float(token.replace(",", ""))
        except ValueError:
            continue
        if abs(number - float(record.value)) < 1e-9:
            hits.append(match)
            continue
        unit = match.group(2).strip()
        converted, _ = normalise(record.variable, number, unit) if unit else (None, "")
        if target is not None and converted is not None and abs(converted - target) < 1e-6:
            hits.append(match)
    return hits


def verify(record: Criterion, line_text: str, section: str, context: str = "") -> tuple[bool, list[str]]:
    reasons: list[str] = []
    raw = record.raw or ""
    if not raw.strip():
        return False, ["the record quotes no source text"]
    if _norm(raw) not in _norm(line_text):
        reasons.append("the quoted text does not appear in the trial's criteria")
    if section in ("inclusion", "exclusion") and record.polarity != section:
        reasons.append(f"the line sits under {section}, the record says {record.polarity}")
    # Lists the schema cannot hold. The record may be read perfectly and still
    # not be a requirement: it is one alternative of several, or an exception.
    if context == "alternatives" and record.polarity == "inclusion":
        reasons.append("it is one of several alternatives listed together; the schema has no OR, "
                       "so it is not a requirement by itself")
    elif context == "exception":
        reasons.append("it is listed as an exception to the rule above it; it permits rather than requires")
    elif context == "part":
        reasons.append("it sits under a heading for one cohort or part of the trial")
    elif context == "other":
        reasons.append("it sits under a heading for people other than the patient")
    elif record.polarity == "inclusion" and not (record.operator in ("in", "not in")
                                                 and isinstance(record.value, list) and len(record.value) >= 2):
        # A list record holds alternatives only if it holds more than one.
        offered = ALTERNATIVES.search(line_text)
        if offered:
            positions = _cue_positions(record.variable, line_text)
            if positions and min(positions) > offered.start():
                reasons.append("the sentence offers it as one of several alternatives; the schema has no OR, "
                               "so it is not a requirement by itself")

    reasons += [f"not a valid record: {p}" for p in validate(record.as_dict())
                if "raw is empty" not in p]

    cues = _cue_positions(record.variable, raw)
    named_by_unit = False
    if not cues and record.variable == "creatinine_clearance" and re.search(r"m[lL]\s*/\s*min", raw):
        cues, named_by_unit = [0], True     # mL/min can only be a clearance; the unit names the variable
    if not cues and record.variable in PRESENCE:
        # A quote that names a different condition is about that condition,
        # even when the rest of the sentence names this one: "Active Hepatitis
        # B" is not a hepatitis C record because the next clause says C.
        # The condition named first in the quote; sorted so the reason is the
        # same on every run (iterating the set gave a different one each time).
        named = sorted((min(_cue_positions(v, raw)), v) for v in PRESENCE
                       if v != record.variable and _cue_positions(v, raw))
        if named:
            reasons.append(f"the quoted text names {named[0][1].replace('_', ' ')}, "
                           f"not {record.variable.replace('_', ' ')}")
            cues = [-1]
    if not cues:
        # A quoted fragment ("< 75 years") may leave its subject just outside
        # the quote. The subject still has to be in the same clause of the line.
        text = _norm(line_text)
        where = text.find(_norm(raw))
        if where >= 0:
            # Bounded by the fragment's own sentence. A fixed-width window ran
            # into the next sentence, found "previously", and let a planted
            # swap to prior_lines through.
            left = max(text.rfind(". ", 0, where), text.rfind(";", 0, where)) + 1
            ends = [p for p in (text.find(". ", where + len(_norm(raw))),
                                text.find(";", where + len(_norm(raw)))) if p != -1]
            clause = text[left:min(ends) if ends else len(text)]
            if _cue_positions(record.variable, clause):
                cues = [0]
    if not cues:
        reasons.append(f"nothing in the sentence names {record.variable.replace('_', ' ')}")
    cues = [c for c in cues if c >= 0]

    if numeric_value(record):
        reasons += _sense_doubts(record, raw)
    if record.variable == "hemoglobin" and re.search(r"glyc\w*\s+h(?:a)?emoglobin|\bA1c\b|HbA1c", raw, re.I) \
            and len(_cue_positions("hemoglobin", raw)) <= len(re.findall(r"A1c", raw, re.I)) + 1:
        reasons.append("glycated haemoglobin measures blood sugar, not the blood count")
    if record.variable in EITHER_OF and record.polarity == "inclusion":
        if record.either != _offered_as_either(record.variable, line_text):
            reasons.append("the two readings disagree on whether one of two limits is enough here")
        elif record.variable == "creatinine_clearance" and not record.either and _IF_CREATININE.search(raw):
            reasons.append("the limit is only for patients with a raised creatinine; the schema cannot attach a rule to a condition")
    if record.variable == "serum_creatinine" and re.search(r"(?:protein|albumin)\W{0,3}(?:to\W)?creatinine|creatinine\s+ratio", raw, re.I):
        reasons.append("the ratio is measured in urine, not in blood")
    if record.variable == "qtc_ms" and _BOTH_SEXES.search(raw) and len(set(re.findall(r"\b[45]\d\d\b", raw))) > 1:
        reasons.append("the limit differs for men and women; the schema holds one limit")
    if record.variable == "measurable_disease" and record.operator == "absent" and record.polarity == "inclusion":
        reasons.append("the sentence takes patients without measurable disease too; it does not ask for that")
    if record.variable == "age_years" and re.search(r"\bmay\s+(?:also\s+)?be\s+(?:allowed|enrolled|included|eligible|considered)\b", raw, re.I):
        reasons.append("the sentence permits an age rather than requiring one")
    if record.variable in _MUTATION:
        reasons += _mutation_doubts(record, raw, line_text)
    if record.variable == "lung_surgery_planned" and re.search(r"\bnot\b|unsuitable|ineligible|inoperable|unresectable|"
                                                               r"metasta|stage\s+IV|\badvanced\b", raw, re.I):
        reasons.append("the sentence is about patients who will not have the operation")
    if record.variable == "age_years" and re.search(r"post-?\s?menopaus|amenorr|\bmenstru|child-?\s?bearing", raw, re.I):
        reasons.append("the age defines menopause here, not who can join")

    if record.variable in _TREATED_BEFORE and record.operator == "present" and record.polarity == "exclusion" and _TIME_LIMIT.search(raw):
        reasons.append("the sentence sets a time limit on it; having had it at any time is not what it excludes")
    if record.variable == "washout_systemic_days" and not record.qualifier and re.search(r"radiotherap|radiation|irradiat", raw, re.I) \
            and not _SYSTEMIC_WORDS.search(raw):
        reasons.append("the sentence is about radiotherapy")
    if record.variable == "washout_surgery_days" and _ONE_ORGAN.search(raw):
        reasons.append("the rule is about an operation on one organ, and the profile does not say what was operated on")
    if record.variable == "washout_systemic_days" and _OTHER_TREATMENT.search(raw) \
            and not _CANCER_TREATMENT.search(raw):
        reasons.append("the treatment in this sentence is for another condition, not the cancer")

    if record.variable.startswith("washout") and _LASTED.search(raw):
        reasons.append("the duration here measures how long something lasted, not time since a treatment")
    if record.variable in ELAPSED and record.inclusion_form()[0] in ("<", "<="):
        reasons += _recency_doubts(raw, line_text)
    if record.half_life_rule:
        rule_words = {"shorter": r"shorter|shortest|less|lesser|earlier|first",
                      "longer": r"longer|longest|greater|later|more"}[record.half_life_rule]
        if not (re.search(r"half[- ]?li(?:fe|ves)", raw, re.I)
                and re.search(r"whichever\s+(?:is\s+|comes\s+)?(?:the\s+)?(?:" + rule_words + r")|the\s+(?:"
                              + rule_words + r")\s+of", raw, re.I)):
            reasons.append(f"the sentence does not say the half-life window applies if {record.half_life_rule}")
    if _PART_LABEL.search(line_text):
        reasons.append("the line is labelled for one cohort or part of the trial")
    if numeric_value(record) and any(_PART_LIMIT.match(line_text[m.end():])
                                     for m in re.finditer(re.escape(_fmt(record.value)), line_text)):
        reasons.append("the limit is stated for one part of the trial only")
    # Only when another cancer is the line's subject: named near its start, with
    # no lung cancer in the line. A basket trial's "PDAC, CRC and NSCLC" line
    # applies to lung cancer too, and a washout list that mentions "hormonal
    # therapy for prostate cancer" near its end is still a washout.
    site = _OTHER_CANCER_SITE.search(line_text[:110])
    if site and re.search(r"\b(?:except|excluding|other\s+than|unless)\b[^.;]{0,40}$", line_text[:site.start()], re.I):
        site = None                    # "except for patients with synovial sarcoma"
    if record.variable not in ("days_since_other_malignancy", "histology") \
            and site and not _LUNG.search(line_text) \
            and not re.search(r"malignan|other\s+cancer|another\s+cancer|second\s+primary", line_text, re.I):
        reasons.append("the line is about another cancer, likely one cohort's rule")
    if record.variable in ELAPSED and record.polarity == "exclusion" and _NEGATED_REQUIREMENT.search(raw):
        reasons.append("a negated requirement under the exclusion heading; which way the time limit runs is ambiguous")
    if record.variable.startswith("washout") and _BRAIN_CONDITION.search(raw):
        reasons.append("the timing applies only to patients with brain metastases; the schema cannot attach "
                       "a rule to a condition")

    if record.variable == "prior_lines" and re.search(r"\bna[iï]ve\s+or\b|\bor\s+(?:have|has)\s+(?:received|been\s+treated)",
                                                      line_text, re.I):
        reasons.append("treatment-naive is one of several alternatives here; the schema has no OR")
    numeric = isinstance(record.value, (int, float)) and not isinstance(record.value, bool) \
        and record.operator in (">=", "<=", ">", "<", "==")
    if numeric and record.variable == "prior_lines" and record.operator == "==" \
            and float(record.value) == 0 and _IMPLICIT_ZERO.search(raw):
        numeric = False                                  # grounded by the wording itself
    if numeric and record.variable == "prior_lines" and record.operator == ">=" \
            and float(record.value) == 1 and _IMPLICIT_ONE.search(raw):
        numeric = False
    if numeric:
        hits = _grounding_numbers(record, raw)
        if hits and (record.variable.startswith("washout") or record.variable.startswith("days_since")):
            durations = [h for h in hits if not (_AGE_BEFORE.search(raw[:h.start()]) or _AGE_AFTER.match(raw[h.end(1):])
                                                  or (_ADULTS_FROM.search(raw[:h.start()]) and re.match(r"\s*-?\s*y", raw[h.end(1):], re.I)))]
            if not durations:
                reasons.append(f"{record.value} {record.unit} in the sentence is an age, not a time since an event")
            hits = durations
            days, _ = normalise(record.variable, record.value, record.unit)
            if hits and days and days > 3650 and not _WITHIN_YEARS.search(raw):
                reasons.append("no trial asks for a wait of more than ten years; the number is something else")
            # "One or more new lesions ... within 1 year": the "one" is not the
            # duration, and its "or more" is not the window's comparison.
            timed = [h for h in hits if _unit_family(raw[h.end(1):]) == "time"]
            if hits and not timed:
                reasons.append(f"{record.value} in the sentence is not a length of time")
            hits = timed or hits
        if hits and record.variable in ELAPSED and all(re.match(r"\s*(?:to|-|–)\s*\d", raw[h.end(1):]) for h in hits):
            reasons.append("the sentence states a range of times; the record keeps only one end")
        if hits and record.variable in ELAPSED and re.search(r"\binterval\s+between\b[^.;]{0,90}\b(?:beginning|start)\s+of\s+"
                                                             r"(?:radiotherapy|radiation|RT|chemotherapy)\b", raw, re.I):
            reasons.append("the interval is between two treatments, not up to the start of the study")
        if not hits:
            if not reasons or "is an age" not in reasons[-1]:
                reasons.append(f"the value {record.value} {record.unit} is not stated in the sentence")
        else:
            if record.variable in LAB_LIKE and cues and named_by_unit:
                # "Serum creatinine ≤ 1.25 x ULN, or ≥ 60 ml/min": the number
                # is attached by its own unit, not by the nearest name. Reading
                # it by position blamed the creatinine and refused a correct
                # clearance record.
                hits = [h for h in hits if re.match(r"\s*m[lL]\s*/\s*min", raw[h.end(1):])]
                if not hits:
                    reasons.append(f"{record.value} in the sentence is not in mL/min")
            elif record.variable in LAB_LIKE and cues:
                others = sorted(p for name in LAB_LIKE if name != record.variable
                                for p in _cue_positions(name, raw))
                attached = [h for h in hits
                            if any(c < h.start() and not any(c < o < h.start() for o in others)
                                   for c in cues)]
                if not attached:
                    reasons.append(f"{record.value} in the sentence belongs to a different measurement")
                hits = attached or hits
            # The comparator is read around the number itself. Reading it from
            # the end of the unit missed "18 years or older": the unit had
            # already consumed "years or older".
            allowed = _ALLOWED_FAMILIES.get(record.variable)
            if allowed:
                families = {_unit_family(raw[h.end(1):]) for h in hits} - {None}
                if families and not families & allowed:
                    reasons.append(f"a value in {', '.join(sorted(families))} units cannot be "
                                   f"{record.variable.replace('_', ' ')}")
            stated = {_textual_operator(raw, h.start(), h.end(1)) for h in hits} - {None}
            if record.variable in LESS_IS_BETTER and record.polarity == "inclusion":
                stated = {_limit_operator(op, raw, hits[0].start()) for op in stated}
            if record.variable == "ecog" and record.polarity == "exclusion" \
                    and any(re.match(r"\s*(?:-|–|~|to|or|,)\s*[3-5]\b", raw[h.end(1):]) for h in hits):
                stated = {">="}            # "performance status 2-4": from 2 upwards is turned away
            if record.variable in ELAPSED and stated and record.polarity == "inclusion":
                literal = set(stated)
                stated = {_elapsed_operator(op, raw, hits[0].start(), record.polarity) for op in stated}
                if stated != literal and _SPECIMEN.search(raw):
                    reasons.append("the time limit is on a specimen or a test, not on a treatment")
            if record.variable == "ecog" and not stated:
                stated = {"=="}
            if not stated:
                reasons.append("the sentence states no comparison for this value; the operator was inferred")
            elif record.operator not in stated and not (record.operator == "==" and "<=" in stated
                                                        and record.variable == "prior_lines"):
                reasons.append(f"the sentence says {' / '.join(sorted(stated))}, the record says {record.operator}")
    elif record.operator in ("in", "==") and isinstance(record.value, (list, str)) and cues:
        named = _stage_named if record.variable == "stage" else _value_named
        missing = [str(v) for v in (record.value if isinstance(record.value, list) else [record.value])
                   if not named(str(v), raw)]
        if missing:
            reasons.append(f"the sentence does not mention {', '.join(missing)}")
    elif record.operator == "present" and cues and _ALLOWANCE.search(_main_clause(raw, cues[0])):
        reasons.append("the sentence permits this rather than requiring or excluding it")
    elif record.operator in ("present", "absent") and cues:
        window = raw[max(0, cues[0] - 45): cues[0] + 30]
        negated = bool(_NEGATION.search(window))
        # Written separately from the extractor's list rule: "negative for EGFR
        # and anaplastic lymphoma kinase" negates the second marker too.
        lead = re.search(r"\b(?:negative\s+for|wild[- ]?type\s+for|absence\s+of)\s+([^.;:]{0,140})$",
                         raw[:cues[0]], re.I)
        if lead and not re.search(r"\b(?:but|positive|must|is|are|has|have)\b", lead.group(1), re.I):
            negated = True
        if record.operator == "present" and negated and record.polarity == "inclusion":
            reasons.append("the sentence negates what the record says is present")
        if record.operator == "absent" and not negated:
            reasons.append("the record says absent but the sentence has no negation")
    return (not reasons), reasons


def verify_all(records: list[Criterion], lines_by_number: dict | None = None,
               trial_text: str = "") -> list[Criterion]:
    """Annotate each record in place with verified/verify_reasons."""
    for record in records:
        line_text, section, context = trial_text, record.polarity, ""
        if lines_by_number is not None:
            # The record's own line when it says which; otherwise the first line
            # that contains its quote.
            line = lines_by_number.get(record.line) if record.line is not None else None
            if line is None:
                line = next((l for l in lines_by_number.values()
                             if _norm(record.raw) and _norm(record.raw) in _norm(l.text)), None)
            if line is not None:
                line_text, section, context = line.text, line.section, line.context
        ok, reasons = verify(record, line_text, section, context)
        record.verified, record.verify_reasons = ok, reasons
    return records


_HAS_DRIVER = re.compile(r"\b(?:with|whose|harbou?ring|have|has)\s+(?:an?\s+|known\s+|other\s+|documented\s+)*(?:actionable|targetable|AGAs?\b|driver|oncogenic"
                         r"|EGFR|ALK|ROS-?1)", re.I)


def verify_trial(nct: str, criteria_text: str, records: list[Criterion]) -> list[Criterion]:
    lines = {l.number: l for l in split(nct, criteria_text)}
    verify_all(records, lines)
    # "NSCLC without AGAs" in one line and "NSCLC with AGAs who have received
    # targeted therapy" in the next: the trial takes both.
    welcome = [l.number for l in lines.values() if l.section == "inclusion" and _HAS_DRIVER.search(l.text)]
    for record in records:
        if record.variable == "driver_mutation" and record.operator == "absent" and record.verified \
                and any(number != record.line for number in welcome):
            record.verified = False
            record.verify_reasons = ["another line takes patients who have such a mutation"]
    return records
