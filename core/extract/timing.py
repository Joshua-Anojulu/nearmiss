"""Timing rules: how long ago a treatment, an operation or another cancer must be.

One duration can govern several events ("chemotherapy, radiotherapy, or
surgery within 21 days" is three rules), and each rule covers only the
treatments its sentence names, which travel along as the record's qualifier.
"""
from __future__ import annotations

import re

from ..criteria import Line
from ..schema import Criterion
from .numbers import DURATION, clean_number, comparator, outside_brackets, to_number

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
     r"|inhibitor|antibod|\bADCs?\b|biologic|endocrine|hormonal|cell(?:ular)?[- ]therap"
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
    r"|\bQTc?\b|torsade|arrhythm"
    # "Drug addiction within 1 year", "ketoconazole ... at least 2 weeks before",
    # "substrates of organic anion transporting peptide within 14 days"
    r"|alcohol|addict|(?:drug|substance)\s+(?:abuse|use|misuse|dependen)|\b\w+conazole\b|\brifamp|macrolide"
    r"|\bsubstrates?\b|\btransport(?:er|ing)\b|\bBCRP\b|\bOATP|\bUGT", re.I)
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
    # An antibody that carries chemotherapy is no checkpoint inhibitor, although it is an antibody.
    ("adc", r"\bADCs?\b|antibody[- ]drug"),
    ("antibody", r"antibod(?:y|ies)?(?!y?[- ]drug)|monoclonal|biologic|bevacizumab|ramucirumab|amivantamab"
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
    r"contracept|birth\s+control|father\w*\s+(?:a\s+)?child|pregnan|sperm|breast-?feed|lactat|menopaus|amenorrh|childbearing|\bdonat", re.I)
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
    text = _NOT_A_NEGATION.sub(lambda m: " " * len(m.group(0)), outside_brackets(before)[-160:])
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


# "Another clinical study with a cytotoxic, investigational product (IP) or": the list goes on.
_WHAT_A_STUDY_TESTS = re.compile(r"(?:trials?|stud(?:y|ies)|research)\s+(?:of|with|using|for)\s+(?:[\w-]+\s+){0,8}[\w-]+\s*$", re.I)


def _items(text: str) -> list[str]:
    """Split a list of treatments at commas, "or" and "and", outside brackets.
    Words after "a trial of another drug or ..." stay with the trial: "biologic
    therapy" there is what the other trial tested, not a treatment of its own."""
    masked = outside_brackets(text)
    pieces, start = [], 0
    for match in _SEPARATOR.finditer(masked):
        pieces.append(text[start:match.start()])
        start = match.end()
    pieces.append(text[start:])
    merged: list[str] = []
    for piece in pieces:
        if merged and _WHAT_A_STUDY_TESTS.search(outside_brackets(merged[-1])) \
                and not re.match(r"\s*(?:receipt|received|receiving|prior|previous|treat)", piece, re.I):
            merged[-1] = merged[-1] + " or " + piece
        else:
            merged.append(piece)
    return [p for p in merged if p.strip()]


def _item_event(item: str) -> str | None:
    """The event one list item names. Outside brackets first: a cue inside is
    often an example or an exception. Investigational and vaccine cues win
    within the item; otherwise the cue nearest the item's end."""
    for text in (outside_brackets(item), item):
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
    colon = outside_brackets(segment).rfind(":")
    # The list may also stand before it: "Targeted drugs, palliative radiation: at least 2 weeks".
    if colon != -1 and segment[colon + 1:].strip() and (_content_words(segment[colon + 1:]) or _FOLLOWING.search(segment[:colon])):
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
    phrase = _AFTER_EVENT.match(after)
    after_phrase = re.split(r"[();]|\.\s", after[phrase.end():], maxsplit=1)[0][:100] if phrase else ""
    # "2 weeks since last radiotherapy, or 6 weeks since last systemic therapy
    # with nitrosoureas": what the six weeks count from stands behind them.
    said_after = re.match(r"\W{0,3}since\s+(?:the\s+)?(?:last|final|completion|end)\b", after, re.I)
    here, behind = _events_from(local), _events_from(after_phrase)
    if said_after and behind and "days_since_other_malignancy" not in here:
        return behind
    if here or behind:
        return here or behind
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


# "... within 14 days, with the exception of osimertinib, which may continue."
_EXEMPT_DRUG = re.compile(r"\b(?:except(?:\s+for|ion\s+of)?|excluding|other\s+than|apart\s+from)\s+(?:the\s+)?(?:[\w-]+\s+){0,2}?"
                          r"(?:(EGFR|ALK|KRAS)[- ]?(?:TKIs?|inhibitors?)|([a-z]{3,}(?:nib|mab|platin|taxel|trexed))\b)", re.I)


def _exempt_drugs(clause: str) -> list[str]:
    return [f"except:specific:{(m.group(1) or '').upper() or m.group(2).lower()}" for m in _EXEMPT_DRUG.finditer(clause)]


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
        head = _EXAMPLES.split(outside_brackets(text), maxsplit=1)[0]
        if _GENERIC_SYSTEMIC.search(head) and not (_specifics(head) or _classes(head)):
            return None
        kinds = None
        for view in (outside_brackets(text), text):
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
        # "Adjuvant or additive systemic treatment within 6 months"
        if re.match(r"\W*(?:prior\s+)?(?:neo-?)?adjuvant\s+(?:and/or|or|and|/)\s+(?:\w+\s+){0,2}?systemic", context, re.I):
            return [["adjuvant"]]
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
            if _LOCAL_THERAPY.search(outside_brackets(item)):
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
    # "Within 2 weeks prior to the first dose (or 4 weeks for antibodies), or
    # within 5 half-lives": what stands in brackets is not in the way.
    after = re.sub(r"\s*\([^()]*\)", lambda m: m.group(0) if _HALF_LIVES.search(m.group(0)) else "", after)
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


def timed_records(line: Line) -> list[Criterion]:
    out: list[Criterion] = []
    seen: set[tuple] = set()
    for offset, clause in _clauses(line.text):
        if _SKIP_CLAUSE.search(clause) or _DISCRETION.search(outside_brackets(clause)):
            continue                       # contraception windows; rules a sponsor "may" apply
        previous_end = 0
        for dur in DURATION.finditer(clause):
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
            if _CHANGE.search(local) or _RECOVERY.search(local) or _EXCEPT_WHO.search(outside_brackets(local)):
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
                if event == "washout_radiotherapy_days" and _LESION.search(outside_brackets(clause)):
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
                    exempt = _exempt_drugs(clause) if event == "washout_systemic_days" else []
                    record.qualifier = (qualifier or []) + exempt or None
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
