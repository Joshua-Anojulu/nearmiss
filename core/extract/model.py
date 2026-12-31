"""The optional model extractor. It has never been run.

Its parsing and its refusals are tested with made-up responses, nothing more.
"""
from __future__ import annotations

import json
import os
import re

from ..criteria import Line, split
from ..schema import Criterion, validate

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
        from ..schema import VARIABLES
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
