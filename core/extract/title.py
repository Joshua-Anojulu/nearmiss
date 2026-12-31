"""What a trial's title says about who it is for.

"First-Line Treatment for Patients With KRAS G12D-Mutant ..." states two
requirements as plainly as any sentence in the criteria, and sponsors often
leave them out of the criteria because the title already says so. Only four
things are read here, and only in wordings that leave no doubt: treatment for
people who have had none, an operation or an early stage, a mutation, and
metastases in the brain.
"""
from __future__ import annotations

import re

from ..criteria import TITLE_LINE
from ..schema import Criterion
from .disease import STAGE_IV

_FIRST_LINE = re.compile(r"\bfirst[- ]line\b|\b1L\b|treatment[- ]na[iï]ve|(?:previously|systemically)[- ]untreated", re.I)
# "After first-line", "response to first-line", "first-line maintenance"
_LATER_LINE = re.compile(r"\b(?:after|following|progress\w*|fail\w*|refractory|resistan\w*|relapsed|beyond|second|2L|later|"
                         r"previously\s+treated|pre-?treated|maintenance|consolidat\w*|oligo-?progress\w*|re-?challenge|"
                         r"response\s+to)\b", re.I)

_EARLY = re.compile(r"\b(?<!un)(?<!non-)(?<!non )resectable\b|\bearly[- ]stage\b|\bneo-?\s?adjuvant\b|(?<!neo)(?<!neo-)\badjuvant\b"
                    r"|\bperi-?operative|\bpre-?operative|\bpost-?operative|\blobectomy\b|\bsegmentectomy\b|\bsublobar\b"
                    r"|\bpulmonary\s+resection|\blung\s+(?:cancer\s+)?(?:resection|surgery)|\bthoracic\s+surgery|\bVATS\b"
                    r"|\bstage\s+(?:I{1,3}|[123])[ABC]?\d?\b(?!\s*(?:-|–|/|to|or|and|,)\s*(?:stage\s+)?(?:IV|4))", re.I)
_LOCALLY_ADVANCED = re.compile(r"\blocally[- ]advanced\b", re.I)
_ADVANCED = re.compile(r"\bmetasta\w*|\bstage\s+(?:IV|4)\b|\bstage\s+I{1,3}[ABC]?\s*(?:-|–|/|to|or|and)\s*(?:stage\s+)?IV\b|(?<!locally )(?<!locally-)"
                       r"\badvanced\b|\bunresectable\b|\binoperable\b|\brecurren(?:t|ce)\b|\boligomet\w*|\bsolid\s+tumou?rs?\b", re.I)

_BRAIN = re.compile(r"\b(?:brain|intracranial|cerebral|leptomeningeal|meningeal)\s+(?:(?:parenchymal|and|or|leptomeningeal)\s+)*(?:metasta\w+|disease)", re.I)
_BRAIN_TO_COME = re.compile(r"prevent|prophyla|incidence|\brisk\b|without|surveillance|reduc", re.I)

_MARKERS = (
    ("egfr_mutation", r"EGFR"), ("alk_fusion", r"ALK"), ("ros1_fusion", r"ROS-?1"), ("braf_v600e", r"BRAF"),
    ("ret_fusion", r"RET"), ("ntrk_fusion", r"NTRK\d?"), ("ras_mutation", r"(?:pan-?)?K?RAS"),
)
# The words right after a gene that make it a requirement: "EGFR-mutant",
# "KRAS G12D-Mutated", "ALK-positive", "EGFR Exon 20 Insertion", "EGFRm+".
_ALTERED = re.compile(r"^(?:m\b|m?\+|[^,;:.]{0,28}?(?:\bmuta(?:nt|ted|tions?)|positive\b|re-?arrang|\bfusions?\b|\balter(?:ed|ation)"
                      r"|\binsertions?))", re.I)
_OTHER_GENE = re.compile(r"\b(?:HER-?2|c-?MET|MET|ERBB2|NRAS|STK11|KEAP1|TP53)\b")
_NOT_THE_PATIENT = re.compile(r"\b(?:without|negative|wild[- ]?type|lacking|no|regardless|or\s+without|resistan\w*)\b", re.I)


def title_records(title: str) -> list[Criterion]:
    out: list[Criterion] = []

    def add(variable, operator, value=None, unit=""):
        out.append(Criterion("inclusion", variable, operator, value, unit, title, 0.8, source="title", line=TITLE_LINE))

    if _FIRST_LINE.search(title) and not _LATER_LINE.search(title):
        add("prior_lines", "==", 0, "lines")
    if (_EARLY.search(title) or _LOCALLY_ADVANCED.search(title)) and not _ADVANCED.search(title):
        add("stage", "not in", list(STAGE_IV))
    if _BRAIN.search(title) and not _BRAIN_TO_COME.search(title):
        add("brain_metastases", "present")
    genes = [(variable, m) for variable, gene in _MARKERS for m in re.finditer(r"\b" + gene + r"(?![a-ln-z])", title)]
    # Two genes in one title are usually alternatives ("NTRK or ROS1 fusion
    # positive"), and the schema has no OR.
    if len({variable for variable, _ in genes}) == 1 and not _OTHER_GENE.search(title):
        variable, found = genes[0]
        after = title[found.end():]
        if _ALTERED.search(after) and not _NOT_THE_PATIENT.search(title[max(0, found.start() - 25):found.end() + 35]):
            add("kras_g12c" if variable == "ras_mutation" and re.match(r"\W{0,3}G12C", after) else variable, "present")
    return out
