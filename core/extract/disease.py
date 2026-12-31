"""What a patient has and has had: markers, earlier therapies, stage, histology."""
from __future__ import annotations

import re

from ..criteria import Line
from ..schema import Criterion
from .numbers import DURATION, clause_around, clean_number, outside_brackets, to_number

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
        between = outside_brackets(window[negation.end():])
        if not re.search(r"[.;]|\b(?:but|however|positive|must|should|is|are|with|has|have)\b", between, re.I) \
                and re.fullmatch(r"[\w\s,/\-]*", between):
            return True
        break
    return False


BIOMARKERS = [
    ("egfr_mutation", r"\bEGFRm?\b(?![^.;]{0,25}?(?:antibod|inhibitor\s+(?!-?resist)|TKI|tyrosine))|epidermal\s+growth\s+factor\s+receptor"),
    ("alk_fusion", r"\bALK\b|anaplastic\s+lymphoma\s+kinase"),
    ("ros1_fusion", r"\bROS-?1\b"),
    ("kras_g12c", r"\bKRAS\s*(?:p\.)?\s*G12C\b|\bG12C\b"),
    ("braf_v600e", r"\bBRAF\s*(?:p\.)?\s*V600E?\b|\bBRAF\b"),
    ("met_exon14", r"\bMET\s*(?:exon\s*14|ex14|Δex14)|\bMETex14\b"),
    ("ret_fusion", r"\bRET\b(?:\s*(?:fusion|rearrangement|gene))?"),
    ("her2_mutation", r"\bHER-?2\b|\bERBB2\b"),
    ("ntrk_fusion", r"\bNTRK\d?\b"),
]
_ALTERATION = re.compile(r"mutat|mutant|alteration|rearrang|fusion|translocation|positive|negative|wild[- ]?type|status|amplif|exon|variant|driver|del|insertion|L858R|T790M|G12C|V600|skipping|aberration", re.I)

# "EGFR, anaplastic lymphoma kinase (ALK) and c-ros oncogene (ROS1) mutations":
# the word that makes it a rule stands at the end of the list.
_GENE_LIST = re.compile(r"^[)\s]*(?:,|/|and|or)(?:(?!\b(?:inhibitor|therap|treat|antibod|must|who|with|is|are|in)\w*\b)[\w\s,()/&+-]){0,170}?"
                        r"\b(?:mutations?|alterations?|fusions?|re-?arrangements?|translocations?|aberrations?)\b", re.I)
# "Harboring a KRAS G12D mutation", "RAS-mutated", "KRAS mutation positive". A
# G12C mutation has its own variable. Until December 2026 none of these had a
# place in the schema, and a trial for KRAS G12D stayed open to everybody.
_RAS = re.compile(r"(?:\b(?:K-?RAS|RAS)\b|\bKirsten\b[^.;]{0,50}?\(KRAS\))(?P<after>[^.;,]{0,40})", re.I)
_RAS_ALTERED = re.compile(r"^\W{0,3}(?:p\.)?(?:G1[23][A-Z]?|Q61[A-Z]?)?[\s-]*(?:or\s+\w+\s+)?(?:\w+\s+)?(?:mutation|mutant|mutated|alteration|altered|activating)"
                          r"|^\s+gene\b", re.I)
# "Without actionable genomic alterations (AGA)", "driver gene negative". The
# words before it decide whether it is about any driver or about a further one.
_DRIVER = re.compile(r"\b(?:(?:known|classic|common|oncogenic|genomic|genetic|main)\s+)*(?:actionable|targetable|driver|oncogenic)\s+"
                     r"(?:(?:driver|oncogenic|genomic|genetic|gene|molecular|activating|tumou?r)\s+)*"
                     r"(?:mutations?|alterations?|aberrations?|abnormalit\w+|oncogenes?|genes?|kinases?|drivers?)\b(?:\s+mutations?)?|\bAGAs?\b", re.I)
_ANOTHER = re.compile(r"\b(?:other|another|additional|second|concurrent\w*|concomitant|co-?occurring|except|excluding|besides|than)\b", re.I)
# "Patients with actionable mutations must have received ..." sets a condition
# for some patients; it asks nobody to have a mutation, or not to.
_SOME_PATIENTS = re.compile(r"(?:\b(?:patients?|participants?|subjects?|those|tumou?rs?|cancers?|nsclc)\s+(?:who\s+(?:have|has)|with|without|whose|harbou?ring)\b|^\W*(?:if|for)\b)", re.I)
_CONDITION = re.compile(r"\b(?:must|should|need|required?|eligible|allowed|permitted|may|enrolled|progress\w*|received|failed)\b", re.I)


def driver_records(line: Line) -> list[Criterion]:
    """A mutation in RAS, and any mutation that has a targeted drug."""
    text, out = line.text, []

    def add(variable, operator, found):
        out.append(Criterion(line.section, variable, operator, None, "", clause_around(text, found.start(), found.end()),
                             0.7, source="rules"))

    for found in _RAS.finditer(text):
        after = found.group("after")
        if not _RAS_ALTERED.search(after) or re.match(r"\W{0,3}(?:p\.)?G12C\b", after, re.I):
            continue
        clause = clause_around(text, found.start(), found.end())
        others = {m.group(0).upper() for m in re.finditer(r"\b(?:EGFR|ALK|ROS-?1|BRAF|MET|HER-?2|NTRK|RET)\b", clause)}
        if line.section == "inclusion" and (others or _is_condition(clause, found.group(0))):
            continue                       # one of several genes, or a rule for those who have it
        if re.search(r"\b(?:inhibitors?|treat\w*|therap\w*)\b[^.;]{0,30}$", text[:found.start()], re.I):
            continue                       # "treated with inhibitors against KRAS G12D"
        add("ras_mutation", "present", found)
        break
    found = _DRIVER.search(text)
    if found:
        clause = clause_around(text, found.start(), found.end())
        start = clause.find(found.group(0))
        before, after = clause[:start], clause[start + len(found.group(0)):]
        absent = re.search(r"\b(?:without|no|not|absence\s+of|negative|lack\w*)\b[^,.;()]{0,45}$", before, re.I) \
            or re.match(r"[^,.;()]{0,25}[\s-]negative\b", after, re.I)
        if _ANOTHER.search(before[-40:]) or re.match(r"[^.;]{0,40}\b(?:other\s+than|except|excluding)\b", after, re.I):
            pass                           # a further mutation beside the one the trial is about
        elif _is_condition(clause, found.group(0)) or text.rstrip().endswith(":") and line.section == "inclusion":
            pass                           # a rule for some patients, or the heading over one
        elif line.section == "exclusion" and not absent:
            add("driver_mutation", "present", found)
        elif line.section == "inclusion" and absent:
            add("driver_mutation", "absent", found)
        elif line.section == "inclusion" and re.search(r"\bmust\s+have\s+an?\s+(?:known\s+)?$|\bpositive\s+for\s+(?:known\s+)?$", before, re.I):
            add("driver_mutation", "present", found)
    return out


# "Scheduled for elective lobectomy", "candidate for pulmonary resection". The
# opposite, "not amenable to curative surgery", is far more common.
_LUNG_OPERATION = re.compile(
    r"\b(?:scheduled|planned|planning|elective|candidates?|eligible|suitable|amenable|undergoing|referred)\b[^.;]{0,60}?"
    r"\b(?:lobectom\w*|segmentectom\w*|segmental\s+resection|pneumonectom\w*|sleeve\s+resection"
    r"|(?:lung|pulmonary|curative|radical|definitive|anatomic(?:al)?|R0)\s+(?:\w+\s+){0,2}?(?:resections?|surgery))"
    r"|\bsurgical\s+candidates?\b|\bcandidates?\s+for\s+(?:surgery|(?:surgical\s+)?resection)\b", re.I)
_NO_OPERATION = re.compile(r"\b(?:not|no|never|without|unsuitable|ineligible|inoperable|unresectable|refus\w*|unwilling|decline\w*|neither"
                           r"|metasta\w*|advanced|stage\s+IV|biopsy|if|whether|both)\b", re.I)


# "At least one untreated brain metastasis": a trial for people who have one.
_NEEDS_BRAIN_METASTASIS = re.compile(r"^\W*(?:(?:must\s+have|has|have|with|presence\s+of)\s+)?(?:at\s+least\s+(?:one|1)|one\s+or\s+more|≥\s*1|1\s*(?:-|to)\s*\d+)"
                                     r"\s+(?:[\w-]+\s+){0,4}?(?:brain|intracranial|cerebral)\s+(?:metasta|lesion)", re.I)


def brain_records(line: Line) -> list[Criterion]:
    found = _NEEDS_BRAIN_METASTASIS.search(line.text) if line.section == "inclusion" else None
    if not found:
        return []
    return [Criterion(line.section, "brain_metastases", "present", None, "",
                      clause_around(line.text, found.start(), found.end()), 0.7, source="rules")]


def operation_records(line: Line) -> list[Criterion]:
    found = _LUNG_OPERATION.search(line.text) if line.section == "inclusion" else None
    if not found:
        return []
    clause = clause_around(line.text, found.start(), found.end())
    if _NO_OPERATION.search(clause):
        return []
    return [Criterion(line.section, "lung_surgery_planned", "present", None, "", clause, 0.7, source="rules")]


def _is_condition(clause: str, named: str) -> bool:
    who = _SOME_PATIENTS.search(clause[:clause.find(named)] if named in clause else clause)
    return bool(who) and bool(_CONDITION.search(clause[clause.find(named) + len(named):]))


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


def marker_records(line: Line) -> list[Criterion]:
    out: list[Criterion] = []
    text = line.text
    for name, cue in BIOMARKERS:
        for match in re.finditer(cue, text, re.I):
            window = text[max(0, match.start() - 50): match.end() + 60]
            if not _ALTERATION.search(window) and not _GENE_LIST.match(text[match.end():]):
                continue
            clause = clause_around(text, match.start(), match.end())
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
        clause = clause_around(text, match.start(), match.end())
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
        clause = clause_around(text, match.start(), match.end())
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
    r"|not\s+(?:have\s+)?(?:previously\s+)?received\s+(?:any\s+)?(?:prior\s+)?systemic\s+(?:therapy|treatment)\s+for\s+(?:(?:their|the)\s+)?"
    r"(?:advanced|metastatic)"
    r"|\bna[iï]ve\s+to\s+(?:any\s+)?(?:prior\s+)?systemic\s+(?:anti-?\s?cancer\s+|anti-?\s?tumou?r\s+)?(?:treatment|therapy)"
    # "Newly diagnosed, histologically verified NSCLC", but not "newly
    # diagnosed brain metastases" or "newly diagnosed or recurrent"
    r"|^\W*(?:(?:patients?|participants?|subjects?|has|have|must|with|histologically|cytologically|pathologically|or|confirmed)\W+){0,6}?newly[- ]diagnosed\b"
    r"(?![^.;]{0,60}(?:\bbrain\b|leptomening|metastas[ie]s|recurren|\bor\s+(?:receiving|patients|treated|on)\b|\bor\s+not\b))"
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


def prior_line_records(line: Line) -> list[Criterion]:
    text = line.text
    out = []
    for pattern, op in _PRIOR_LINES:
        match = pattern.search(text)
        if match:
            value = to_number(match.group(1))
            if value is not None:
                out.append(Criterion(line.section, "prior_lines", op, clean_number(value), "lines",
                                     clause_around(text, match.start(), match.end()), 0.7, source="rules"))
    match = _TREATMENT_NAIVE.search(text)
    # "Treatment naive or have received prior standard therapy" is one of two
    # alternatives, not a first-line requirement.
    if match and re.match(r"[^.;]{0,30}?\bor\s+(?:have\s+|has\s+)?(?:received|progressed|failed|been\s+treated)",
                          text[match.end():], re.I):
        match = None
    if match and not out:
        out.append(Criterion(line.section, "prior_lines", "==", 0, "lines",
                             clause_around(text, match.start(), match.end()), 0.7, source="rules"))
    # "Who have failed standard therapy or for whom none is available" leaves out
    # a patient who has had no treatment at all.
    match = _FAILED_STANDARD.search(text) if line.section == "inclusion" and not out else None
    if match:
        clause = clause_around(text, match.start(), match.end())
        if not _MAY_REFUSE.search(clause):
            out.append(Criterion(line.section, "prior_lines", ">=", 1, "lines", clause, 0.6, source="rules"))
    # "Prior/concomitant therapy for stage IV disease" under exclusion rules out
    # anyone already treated for advanced disease; it was missed entirely.
    match = _PRIOR_FOR_ADVANCED.search(text)
    if match and DURATION.search(clause_around(text, match.start(), match.end())):
        match = None                       # a washout, read elsewhere
    if match and not out and not re.search(r"\b(?:no|not|without|absence\s+of)\b[^.;]{0,20}$", text[:match.start()], re.I):
        out.append(Criterion(line.section, "prior_lines", ">=", 1, "lines",
                             clause_around(text, match.start(), match.end()), 0.65, source="rules"))
    return out


_FAILED_STANDARD = re.compile(
    r"\b(?:progress\w*|failed|fail|failure|refractory|relapsed?|exhausted|resistant)\b(?:(?!\bfirst\b)[^.;,]){0,45}?\bstandard\b[^.;]{0,25}?"
    r"\b(?:therap\w+|treatments?|care|chemotherap\w+)|\bstandard\s+(?:of\s+care\s+)?(?:therapy|treatment)\s+(?:has|have)\s+failed", re.I)
# Someone untreated can also refuse the standard, or not be suited to it.
_MAY_REFUSE = re.compile(r"refus\w*|declin\w*|unwilling|unsuit\w*|not\s+suit\w*|inappropriate|ineligible|not\s+eligible|unable|na[iï]ve|unless|no\s+prior", re.I)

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


def stage_values(span: str) -> list[str]:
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


def stage_records(line: Line) -> list[Criterion]:
    """Disease stage, as the set of stages or descriptors the line allows.

    Only from lines that state the diagnosis, or name a stage outright, so
    "metastatic" in a sentence about prior treatment does not become a stage
    requirement.
    """
    text = _stage_text(line.text)
    if not re.search(r"histolog|cytolog|patholog|confirmed|diagnos|documented|target\s+population", text, re.I) \
            and not _STAGE_ROMAN.search(text):
        return []
    if not re.search(r"NSCLC|non-?\s*small[- ]cell|lung\s+(?:cancer|carcinoma)|tumou?r|carcinoma|\bTNM\b|\bAJCC\b|\bN[0-3]\s*M[01]\b", text, re.I) \
            and not re.match(r"\W*(?:at\s+|clinical\s+|pathological\s+)?stages?\s+(?:I|V)", text, re.I):
        return []                      # "At stage II-IIIA (TNM Staging, Version 8)" names its stage first
    values = []
    roman = _STAGE_ROMAN.search(text)
    if roman:
        values += stage_values(text[roman.start(1): roman.start(1) + 48])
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
    raw = clause_around(line.text, anchor.start(), anchor.end()) if text == line.text else line.text
    return [Criterion(line.section, "stage", "in", values, "", raw, 0.6, source="rules")]


# "No systemic metastasis", "clinical stage T1N0M0": early-stage trials say
# "not stage IV" without naming a stage, and each one stayed open to a patient
# with metastatic disease.
STAGE_IV = ["IV", "IVA", "IVB", "IVC", "metastatic"]
_NO_DISTANT = re.compile(r"^\W*(?:no|without|absence\s+of)\s+(?:evidence\s+of\s+)?(?:any\s+)?(?:distant|systemic|extra-?thoracic)"
                         r"\s+metasta|\b(?:T\w{0,3}\s*N\w{0,3}\s*)?M0\b(?![^.;]{0,20}M1)", re.I)
_DISTANT = re.compile(r"^\W*(?:(?:presence|evidence)\s+of\s+|patients\s+with\s+|known\s+)?(?:(?:regional|nodal|local)\s*(?:\([^)]*\)\s*)?or\s+)?"
                      r"(?:distant|systemic|extra-?thoracic)\s+metasta", re.I)


def metastasis_records(line: Line) -> list[Criterion]:
    text = line.text
    if re.search(r"eligible|allowed|permitted|except|unless|provided|brain|CNS|M1", text, re.I):
        return []
    if line.section == "inclusion":
        match = _NO_DISTANT.search(text)
        if match and (match.group(0).strip().upper().endswith("M0") is False or re.search(r"stage|TNM|cT|clinical", text, re.I)):
            return [Criterion(line.section, "stage", "not in", list(STAGE_IV), "",
                              clause_around(text, match.start(), match.end()), 0.6, source="rules")]
    elif _DISTANT.search(text):
        match = _DISTANT.search(text)
        return [Criterion(line.section, "stage", "in", list(STAGE_IV), "",
                          clause_around(text, match.start(), match.end()), 0.6, source="rules")]
    return []


def histology_records(line: Line) -> list[Criterion]:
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
                          clause_around(text, small_cell.start(), small_cell.end()), 0.7, source="rules")]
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
                          clause_around(text, small_cell.start(), small_cell.end()), 0.7, source="rules")]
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
    raw = clause_around(text, first.start(), first.end())
    values = [v for m, v in chosen if _norm_ws(m.group(0)) in _norm_ws(raw)] or [chosen[0][1]]
    return [Criterion(line.section, "histology", "not in" if negated else "in", values, "", raw, 0.7, source="rules")]


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).lower()
