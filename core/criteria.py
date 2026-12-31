"""Split a trial's eligibility text into lines, each with its section.

ClinicalTrials.gov returns one free-text block per trial, in loosely
structured markdown: an "Inclusion Criteria:" heading, bullets or numbers,
an "Exclusion Criteria:" heading, more bullets. Sponsors vary the headings
("Key Inclusion Criteria", "<Inclusion Criteria>", "INCLUSION:"), number with
circled digits, and occasionally nest sub-bullets. This module only finds the
lines and which section each belongs to. Turning a line into records is
extract.py's job.

Polarity comes from the heading above a line, never from the line's wording.
"Patients must not have ..." under an inclusion heading is still an inclusion
criterion phrased negatively, and the extractor encodes that through the
operator rather than by flipping the section.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# The registry escapes its markdown. Most of that was undone when the trials were
# saved; what was left ("1500/mm\^3", "II \& IIIA", one "\times") is undone here.
_ESCAPED = re.compile(r"\\([^\w\s]| )")
# Sponsors in China often type full-width signs. "Phase Ib：" is a label only to
# somebody who knows that the colon is one.
_FULL_WIDTH = str.maketrans("：；，、（）．。％＜＞＝≧≦", ":;,,()..%<>=≥≤")


def _plain(text: str) -> str:
    text = _ESCAPED.sub(r"\1", text.replace("\\times", "×"))
    return re.sub(r"(?m)^(\s*\d{1,2})、", r"\1.", text).translate(_FULL_WIDTH)


_HEADING = re.compile(
    r"^\W*(?:key\s+|main\s+|general\s+|additional\s+|specific\s+)?"
    r"(inclusion|exclusion|eligibility)\b[^.]{0,60}?(?:criteria|criterion)?\W*$", re.I)
# Headings with a sponsor's own prefix or a section number: "Select Exclusion
# Criteria:", "Core Inclusion Criteria (Radiation Phase)", "4.2 Exclusion
# Criteria", "The main exclusion criteria include but are not limited to the
# following:". 48 of the 1,087 cached trials are reached only through this
# pattern or the sentence one below; before they were, every exclusion under
# such a heading was read as an inclusion requirement, so "Major surgery
# within 4 weeks" demanded recent surgery.
_PREFIXED_HEADING = re.compile(
    r"^\W*(?:\d+(?:\.\d+)*\.?\s*)?(?:[A-Za-z0-9]+\s+){0,3}?(inclusion|exclusion)\s+criteri(?:a|on)\b"
    r"(?!\s+(?:as\s+defined|could\s+apply|may\s+apply|per\s+protocol|will\s+apply))[^.]{0,90}$"
    # a longer prefix ("Parts A, B, C and D Exclusion Criteria:") only when the
    # line ends with the heading word and a colon
    r"|^\W*(?:[\w,&/()-]+:?\s+){1,8}?(inclusion|exclusion)\s+criteri(?:a|on)\s*(?:\([^()]{0,60}\))?\s*:\s*$"
    # "Randomized Pilot Exclusion"
    r"|^\W*(?:[A-Za-z]+\s+){1,3}(inclusion|exclusion)\s*:?\s*$", re.I)
# "Participants are excluded from the study if any of the following criteria
# apply:" introduces the exclusion section in sentence form.
_SENTENCE_HEADING = re.compile(
    r"^\W*(?:\d+\.\s*)?(?:participants|patients|subjects)\s+(?:will\s+be|are\s+to\s+be|are|shall\s+be)\s+"
    r"(excluded|eligible|included)\b[^.]{0,90}\b(?:any|all|one\s+or\s+more|each)\s+of\s+the\s+following\b[^.]{0,60}$", re.I)
# A heading for one cohort, part or module ("Module 2 specific inclusion
# criteria:", "Cohort 2a and b Only: Exclusion Criteria:"), or for people other
# than the patient ("Caregiver inclusion criteria:"). Lines under it are not
# requirements on everyone in the trial.
_PART_HEADING = re.compile(
    r"\bspecific\b|\bonly\b|\bpart\s+[A-Z0-9]\b|^\W*(?:phase\s+(?:1|2|3|I{1,3})[ab]?|(?:cohorts?|modules?|parts?|arms?|groups?)"
    r"\s+[\w.-]{1,4})\b(?![^:]*(?:,|\band\b))", re.I)
# "Inclusion criteria for screening part 1" is a step every participant takes.
_ALL_PARTS = re.compile(r"\b(?:all|common|both|general|every)\b|screening\s+part|part\s+\d\s+screening", re.I)
_OTHER_PEOPLE = re.compile(r"\b(?:caregivers?|carers?|physicians?|clinicians?|providers?|staff|partners?|family\s+members?)\b", re.I)


def _heading_scope(text: str) -> str:
    if _OTHER_PEOPLE.search(text):
        return "other"
    if _PART_HEADING.search(text) and not _ALL_PARTS.search(text):
        return "part"
    return ""


_INLINE_HEADING = re.compile(
    r"^\W*(?:key\s+|main\s+|general\s+|additional\s+|specific\s+)?(inclusion|exclusion)"
    r"(?:\s+criteri(?:a|on)\s*[:\-]\s*|\s+criteri(?:a|on)\s+(?=(?-i:[A-Z][a-z]))|(?:\s+criteri(?:a|on))?\s*(?=\d{1,2}[.)]\s))", re.I)
_BULLET = re.compile(
    r"^\s*(?:[*\-•·●▪]+|\(?\d{1,2}[.)]|\(?[a-zA-Z][.)]|"
    r"[①-⑳]|#\.?)\s*")
# A line that introduces alternatives ("patients must have one of the
# following:") or exceptions ("... within 3 years, with the following
# exceptions:"). The lines nested under it are not requirements on their own:
# 151 of the 1,087 trials have such a list (65 of alternatives, 101 of
# exceptions), and reading each alternative as a separate inclusion criterion
# demanded "no brain metastases" and "untreated brain metastases" of the same
# patient.
ALTERNATIVES = re.compile(
    r"\b(?:at\s+least|only|any)\s+(?:1|one)\s+of\s+(?:the\s+)?(?:following|below)"
    r"|\bone\s+of\s+the\s+(?:following|below)|\beither\s+of\s+the\s+following", re.I)
_EXCEPTIONS = re.compile(
    r"\bexcept(?:ions?)?\b|\bexcluding\b|\bother\s+than\b|\bunless\b|\bwith\s+the\s+exception"
    r"|\bexempt|\ballowed\b|\bpermitted\b|\beligible\s+if\b|\bmay\s+(?:participate|be\s+(?:enrolled|included|eligible))"
    r"|\bprovided\b|\b(?:as|so)\s+long\s+as\b", re.I)
_LIST_TAIL = re.compile(r"^[\s:;,.)]*(?:criteria|conditions?|requirements?|applies|apply|must\s+be\s+met|"
                        r"(?:is|are)\s+met|is\s+true|[A-Za-z]+\s+alterations?)?[\s:;,.(]*$", re.I)


TITLE_LINE = -1          # the trial's title, read as a line of its own


@dataclass(frozen=True)
class Line:
    nct: str
    number: int          # 1-based line number within the trial's text
    section: str         # inclusion | exclusion | unknown
    text: str            # the line with its bullet stripped
    # "alternatives" or "exception" when the line is nested under a line that
    # introduces alternatives or exceptions; "part" or "other" under a heading
    # for one cohort or part of the trial, or for people other than the
    # patient; "" for an ordinary criterion.
    context: str = ""
    parent: str = ""     # the introducing line, for display


def _role(text: str) -> str | None:
    """What the lines nested under this one are, if it introduces a list."""
    alternatives = ALTERNATIVES.search(text)
    ends_list = text.rstrip().endswith(":") or (alternatives and _LIST_TAIL.match(text[alternatives.end():]))
    if not ends_list:
        return None
    if alternatives:
        return "alternatives"
    if _EXCEPTIONS.search(text[-160:]):
        return "exception"
    return ""


def _contains(parent: dict, indent: int, bulleted: bool) -> bool:
    if parent["closed"]:
        return False
    if parent["mode"] == "indent":
        return indent > parent["indent"]
    same = not parent["bulleted"] and bulleted and indent >= parent["indent"]
    if parent["mode"] == "same":
        return same
    return indent > parent["indent"] or same


def split(nct: str, criteria: str) -> list[Line]:
    out: list[Line] = []
    section = "unknown"
    scope = ""           # "part" or "other" under a heading for some participants only
    scope_text = ""
    parents: list[dict] = []
    for number, raw in enumerate(_plain(criteria).split("\n"), start=1):
        stripped = raw.strip()
        if not stripped:
            # Bullets at the same indent as an unbulleted introducer only count
            # as its list up to the first blank line after them; past that,
            # the registry's flattened markup is usually the next criterion.
            for p in parents:
                if p["mode"] == "same":
                    p["closed"] = True
            continue
        heading = _HEADING.match(stripped)
        if heading and len(stripped) < 90:
            word = heading.group(1).lower()
            if word in ("inclusion", "exclusion"):
                section = word
            scope, scope_text = _heading_scope(stripped), stripped
            parents = []
            continue
        prefixed = _PREFIXED_HEADING.match(stripped)
        sentence = _SENTENCE_HEADING.match(stripped)
        if (prefixed and len(stripped) < 140 and not re.match(r"\W*other\s+protocol", stripped, re.I)) or sentence:
            word = next(g for g in (prefixed or sentence).groups() if g).lower()
            section = "exclusion" if word in ("exclusion", "excluded") else "inclusion"
            scope, scope_text = _heading_scope(stripped), stripped
            parents = []
            continue
        # A heading followed on the same line by its first criterion:
        # "Exclusion Criteria: Patients with ...". Missing this filed every
        # line under it in the wrong section; the independent labeller found it.
        inline = _INLINE_HEADING.match(stripped)
        if inline:
            section = inline.group(1).lower()
            scope, scope_text = "", ""
            parents = []
            stripped = stripped[inline.end():].strip()
            if len(stripped) < 4:
                continue
        indent = len(raw) - len(raw.lstrip())
        bulleted = bool(_BULLET.match(stripped))
        # Nesting is read from indentation, or from bullets under an unbulleted
        # introducing line. The first nested line fixes which of the two a
        # list uses: the registry's flattened markup indents later, unrelated
        # criteria too, so a bullet list does not later admit indented lines.
        # Same-level bullets under a bulleted introducer cannot be told apart
        # from the next criterion and are not grouped.
        while parents and not _contains(parents[-1], indent, bulleted):
            parents.pop()
        for p in parents:
            if p["mode"] is None:
                p["mode"] = "indent" if indent > p["indent"] else "same"
        roles = [p for p in parents if p["role"]]
        context, parent = (roles[-1]["role"], roles[-1]["text"]) if roles else (scope, scope_text if scope else "")
        text = _BULLET.sub("", stripped).strip()
        role = _role(text)
        if role is not None:
            parents.append({"indent": indent, "bulleted": bulleted, "role": role, "text": text,
                            "mode": None, "closed": False})
        if len(text) < 4:
            continue
        out.append(Line(nct, number, section if section != "unknown" else "inclusion", text, context, parent))
    return out


def numbered(criteria: str) -> str:
    """The text with line numbers, as shown to the annotator."""
    return "\n".join(f"{n:>3}| {line}" for n, line in enumerate(criteria.split("\n"), start=1))
