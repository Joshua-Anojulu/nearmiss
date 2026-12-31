"""The numbers the README puts on its front, checked against a real run.

Every other test works on a handful of lines. These run the whole pipeline
over all 1,087 trials once, about 20 seconds, so that the README cannot
quietly drift away from the code. A change to the extractor, the verifier or
the matcher that moves any of these numbers makes this file fail: that is the
point. When the change is wanted, fix the README in the same commit.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from core.pipeline import extract_and_verify, load_profile, load_studies, run

HORIZON_DAYS = 365          # the page's "next 12 months", build_web.py

# profile: trials nothing rules out, trials with a date, trials that hinge on a
# lab value or score, trials ruled out, trials with a date inside 12 months,
# the first of those dates.
EXPECTED = {
    "dana": (324, 89, 25, 649, 85, "2026-11-08"),
    "helen": (120, 9, 211, 747, 1, "2026-11-11"),
    "marcus": (282, 61, 81, 663, 57, "2026-11-08"),
}


@pytest.fixture(scope="module")
def built():
    studies = load_studies()
    return studies, extract_and_verify(studies)


def test_the_cached_trials_are_the_set_the_readme_names(built):
    studies, _ = built
    assert len(studies) == 1087
    assert len({s["nct"] for s in studies}) == 1087


def test_how_many_records_survive_verification(built):
    _, extracted = built
    records = [r for trial in extracted.values() for r in trial]
    verified = [r for r in records if r.verified]
    assert len(records) == 17889
    assert len(verified) == 16041
    refused = (len(records) - len(verified)) / len(records)
    assert round(refused * 100, 1) == 10.3


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_what_each_patient_sees(built, name):
    studies, extracted = built
    now, dated, labs, out, within_a_year, first = EXPECTED[name]
    profile = load_profile(name)
    result = run(profile, studies, extracted)
    statuses = result["statuses"]
    assert statuses["eligible_now"] == now
    assert statuses["eligible_on"] == dated
    assert statuses["eligible_if"] == labs
    assert statuses["ineligible"] == out
    assert sum(statuses.values()) == len(studies)

    calendar = result["calendar"]
    assert calendar[0]["date"] == first
    horizon = date.fromisoformat(profile["as_of"]) + timedelta(days=HORIZON_DAYS)
    soon = sum(len(day["trials"]) for day in calendar
               if date.fromisoformat(day["date"]) <= horizon)
    assert soon == within_a_year


def test_danas_first_date_and_the_sum_behind_it(built):
    """The example the README works through: NCT07660094 wants more than 14
    days since chemotherapy, her last dose was 24 October, so it opens on the
    15th day after it."""
    studies, extracted = built
    result = run(load_profile("dana"), studies, extracted)
    first = result["calendar"][0]
    assert first["date"] == "2026-11-08"
    assert [t["nct"] for t in first["trials"]] == ["NCT07660094"]

    verdict = next(v for v in result["verdicts"] if v.nct == "NCT07660094")
    assert verdict.status == "eligible_on"
    assert [o.criterion.variable for o in verdict.timed] == ["washout_systemic_days"]
    assert date(2026, 10, 24) + timedelta(days=15) == verdict.eligible_on
    assert verdict.unknown == []


def test_a_yes_no_search_would_report_only_the_open_column(built):
    """Nearmiss is only worth something if the dated trials are ones a plain
    search drops. Nothing may appear in both columns."""
    studies, extracted = built
    result = run(load_profile("dana"), studies, extracted)
    open_now = {v.nct for v in result["verdicts"] if v.status == "eligible_now"}
    dated = {t["nct"] for day in result["calendar"] for t in day["trials"]}
    assert not (open_now & dated)
    assert len(dated) == 89
