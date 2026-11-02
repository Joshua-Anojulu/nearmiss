"""Timed failures to dates: the output is a calendar, not a match list.

A trial whose only failures are timed opens on a computable date, the latest
of its timed failures' dates. Grouping those by date is the whole interface
idea: the screen fills with days a patient becomes eligible instead of with
rejections.
"""
from __future__ import annotations

from collections import defaultdict


def build_calendar(verdicts) -> list[dict]:
    by_day: dict = defaultdict(list)
    for verdict in verdicts:
        if verdict.status == "eligible_on" and verdict.eligible_on:
            by_day[verdict.eligible_on].append(verdict)
    out = []
    for day in sorted(by_day):
        trials = sorted(by_day[day], key=lambda v: v.rank_key())
        out.append({"date": day.isoformat(),
                    "trials": [{"nct": v.nct, "title": v.title,
                                "blocking": [o.criterion.variable for o in v.timed],
                                "unknown": len(v.unknown)} for v in trials]})
    return out
