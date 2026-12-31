"""Eligibility text to criterion records.

`RuleExtractor` is deterministic and offline, and everything on the page comes
from it. It handles the criteria that are written formulaically:

    measures.py   lab thresholds, ECOG, age, life expectancy
    timing.py     waiting periods ("within 4 weeks before the first dose")
    disease.py    markers, earlier therapies, stage, histology
    title.py      what the trial's title says about who it is for
    numbers.py    what the three share: numbers, comparison words, units

`ClaudeExtractor` (model.py) asks the Anthropic API for the same records. It
needs ANTHROPIC_API_KEY, which is read from the environment and never stored.
It has never been run.

Neither is trusted. Every record goes through verify.py, which re-reads it
against its own sentence without a model. A record that does not survive that
is not used for or against anyone.

The rule extractor was measured on the lines in data/label_task.json before
anything was tuned on them. Fixes after that first measurement drew on every
trial, so later scores on those lines are optimistic.
"""
from __future__ import annotations

import json

from ..criteria import Line, split
from ..schema import Criterion
from .disease import (brain_records, driver_records, histology_records, marker_records, metastasis_records,
                      operation_records, prior_line_records, stage_records, stage_values)
from .measures import age_records, clearance_by_unit, ecog_records, lab_records, mark_either
from .model import DEFAULT_MODEL, ClaudeExtractor, parse_model_output, response_text
from .timing import except_named, timed_records
from .title import title_records

__all__ = ["DEFAULT_MODEL", "ClaudeExtractor", "RuleExtractor", "except_named", "extract_line",
           "parse_model_output", "response_text", "stage_values", "title_records"]


def extract_line(line: Line) -> list[Criterion]:
    records = (lab_records(line) + ecog_records(line) + age_records(line)
               + timed_records(line) + marker_records(line) + driver_records(line)
               + prior_line_records(line) + histology_records(line) + stage_records(line)
               + metastasis_records(line) + operation_records(line) + brain_records(line))
    records += clearance_by_unit(line, {r.variable for r in records})
    unique: dict[tuple, Criterion] = {}
    for record in records:
        # The qualifier is part of a record's identity: "palliative radiation or
        # stereotactic radiosurgery within 7 days" is two rules with one window.
        key = (record.variable, record.operator, json.dumps(record.value, sort_keys=True),
               json.dumps(record.qualifier))
        unique.setdefault(key, record)
    mark_either(line, list(unique.values()))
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
