"""Who can join, as the registry's own form says it: age limits and sex.

ClinicalTrials.gov asks a sponsor for a minimum age, a maximum age and a sex in
fields of their own, next to the free text. Nothing has to be read out of a
sentence here, so there is nothing for the second pass to doubt either.

The first version read only the free text. It showed a 76-year-old 30 trials
whose form says she is too old, or that they are for men.
"""
from __future__ import annotations

import re

from .schema import Criterion

LINE = 0        # these come from the form, not from a line of the criteria


def _years(text: str) -> int | None:
    """"75 Years" to 75. The few limits in months or minutes are for infants or
    slips of the pen, and say nothing about an adult."""
    found = re.fullmatch(r"(\d{1,3}) Years?", (text or "").strip())
    return int(found.group(1)) if found else None


def _record(variable: str, operator: str, value, unit: str, raw: str) -> Criterion:
    return Criterion("inclusion", variable, operator, value, unit, raw, source="registry", verified=True, line=LINE)


def form_records(study: dict, from_text: list[Criterion]) -> list[Criterion]:
    """The form's limits, except where the trial's own sentence states that limit:
    the sentence is more exact, and in a few trials the two disagree."""
    stated = {(r.variable, r.inclusion_form()[0][0]) for r in from_text if r.verified}
    out = []
    for field, label, operator in (("min_age", "Minimum age", ">="), ("max_age", "Maximum age", "<=")):
        limit = _years(study.get(field, ""))
        if limit is not None and ("age_years", operator[0]) not in stated:
            out.append(_record("age_years", operator, limit, "years", f"{label}: {study[field]}"))
    sex = (study.get("sex") or "ALL").lower()
    if sex != "all" and not any(r.variable == "sex" and r.verified for r in from_text):
        out.append(_record("sex", "in", [sex], "", f"Sex: {sex}"))
    return out
