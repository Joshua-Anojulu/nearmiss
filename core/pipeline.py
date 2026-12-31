"""Load the cached trials, extract and verify every one, match a patient.

Everything a caller needs in one place, so eval.py, the web data builder and
the tests all run the identical path.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .calendar import build_calendar
from .extract import RuleExtractor, except_named, title_records
from .match import match_all
from .registry import form_records
from .schema import Criterion
from .verify import verify_title, verify_trial

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def load_studies() -> list[dict]:
    return json.load(open(DATA / "studies.json", encoding="utf-8"))["studies"]


def load_profile(name: str) -> dict:
    return json.load(open(DATA / "profiles" / f"{name}.json", encoding="utf-8"))


def profiles() -> list[str]:
    return sorted(p.stem for p in (DATA / "profiles").glob("*.json"))


def extract_and_verify(studies: list[dict], extractor=None) -> dict[str, list[Criterion]]:
    extractor = extractor or RuleExtractor()
    out = {}
    for study in studies:
        records = extractor.extract(study["nct"], study["criteria"])
        # Verified first: only a rule that holds up can take its agents out of
        # "any other systemic therapy".
        records = except_named(verify_trial(study["nct"], study["criteria"], records))
        records += _from_title(study["title"], records)
        out[study["nct"]] = records + form_records(study, records)
    return out


def read_from_criteria(extracted: dict[str, list[Criterion]]) -> list[Criterion]:
    """The records read out of the criteria text: not the title, not the form."""
    return [r for records in extracted.values() for r in records if r.source not in ("title", "registry")]


def _from_title(title: str, from_text: list[Criterion]) -> list[Criterion]:
    """What only the title says; a verified sentence in the criteria comes first."""
    stated = {(r.variable, r.operator) for r in from_text if r.verified and r.polarity == "inclusion"}
    out = [r for r in title_records(title) if (r.variable, r.operator) not in stated]
    for record in out:
        record.verified, record.verify_reasons = verify_title(record, title)
    return out


def run(profile: dict, studies: list[dict] | None = None,
        extracted: dict[str, list[Criterion]] | None = None,
        as_of: date | None = None) -> dict:
    studies = studies if studies is not None else load_studies()
    extracted = extracted if extracted is not None else extract_and_verify(studies)
    verdicts = match_all(studies, extracted, profile, as_of)
    statuses = {}
    for verdict in verdicts:
        statuses[verdict.status] = statuses.get(verdict.status, 0) + 1
    return {"profile": profile["id"], "as_of": (as_of or date.fromisoformat(profile["as_of"])).isoformat(),
            "trials": len(verdicts), "statuses": statuses,
            "calendar": build_calendar(verdicts), "verdicts": verdicts}
