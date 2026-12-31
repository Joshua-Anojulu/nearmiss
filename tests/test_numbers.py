"""The numbers the README puts on its front, checked against a real run.

Every other test works on a handful of lines. These run the whole pipeline
over all 1,087 trials once, about 20 seconds, so that the README cannot
quietly drift away from the code. A change to the extractor, the verifier or
the matcher that moves any of these numbers makes this file fail: that is the
point. When the change is wanted, fix the README in the same commit.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from core.pipeline import load_profile, read_from_criteria, run
from eval import AUDITS, study_audit

HORIZON_DAYS = 365          # the page's "next 12 months", build_web.py

# profile: trials nothing rules out, trials with a date, trials that hinge on a
# lab value or score, trials ruled out, trials with a date inside 12 months,
# the first of those dates.
EXPECTED = {
    "dana": (258, 80, 4, 745, 79, "2026-11-08"),
    "helen": (101, 5, 127, 854, 2, "2026-11-11"),
    "marcus": (220, 51, 65, 751, 48, "2026-11-08"),
}


def test_the_cached_trials_are_the_set_the_readme_names(built):
    studies, _ = built
    assert len(studies) == 1087
    assert len({s["nct"] for s in studies}) == 1087


def test_how_many_records_survive_verification(built):
    _, extracted = built
    records = read_from_criteria(extracted)
    verified = [r for r in records if r.verified]
    assert len(records) == 18237
    assert len(verified) == 16203
    refused = (len(records) - len(verified)) / len(records)
    assert round(refused * 100, 1) == 11.2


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
    assert len(dated) == 80


def test_the_audit_figures(built):
    """The third sample was judged on this build. If a rule changes, its numbers
    stop being an estimate and the README has to say so."""
    results = study_audit(built[1])
    first, second = results["2026-12-first when judged"], results["2026-12-second when judged"]
    third = results["2026-12-third now, as when judged"]
    rounds = (first, second, third)
    assert [(r["dates_right"], r["dated"], r["shut_out_anyway"]) for r in rounds] == [(18, 20, 9), (16, 19, 3), (4, 4, 1)]
    assert [(r["ruled_out_holds"], r["ruled_out"]) for r in rounds] == [(12, 12), (2, 4), (5, 5)]
    assert [(r["limit_holds"], r["limits"], r["limit_but_shut_out_anyway"]) for r in rounds] == [(0, 0, 0), (0, 0, 0), (12, 14, 5)]
    assert [sum(r[k] for r in rounds) for k in ("open", "open_unsettled", "not_open")] == [7, 9, 5]


def test_the_readme_and_the_summary_quote_this_run(built):
    """Both are written by hand, so every figure is looked for in their text."""
    root = Path(__file__).resolve().parent.parent
    readme = (root / "README.md").read_text(encoding="utf-8")
    summary = (root / "docs" / "one_page.html").read_text(encoding="utf-8")
    for name, (now, dated, labs, out, soon, _) in EXPECTED.items():
        who = name.capitalize()
        assert re.search(rf"\| {who} [^|]*\| {now} \| {soon} \({dated}\) \| {labs} \| {out} \|", readme), who
        assert re.search(rf"<th>{who}[^<]*</th><td>{now}</td><td><mark>{soon}</mark></td><td>{labs}</td>", summary), who

    records = read_from_criteria(built[1])
    refused = sum(1 for r in records if not r.verified)
    assert f"{refused:,} of the {len(records):,} fail, {refused / len(records):.1%}" in readme
    assert f"{len(records):,} rules" in summary and f"{refused / len(records):.1%}" in summary

    rounds = [r for when, r in study_audit(built[1]).items() if not when.endswith(" now")]
    cells = lambda right, of: " | ".join(f"{r[right]} of {r[of]}" if r[of] else "not judged" for r in rounds)  # noqa: E731
    for label, right, of in (("The date was right", "dates_right", "dated"),
                             ("With a date, but shut out by another rule that was missed", "shut_out_anyway", "dated"),
                             ("The test result named does stand in the way", "limit_holds", "limits"),
                             ("With a test result, but shut out by another rule that was missed", "limit_but_shut_out_anyway", "limits"),
                             ("Rightly ruled out", "ruled_out_holds", "ruled_out")):
        assert f"| {label} | {cells(right, of)} |" in readme
    later = rounds[1:]
    dates = f"{sum(r['dates_right'] for r in later)} of {sum(r['dated'] for r in later)}"
    assert f"{dates} were right" in readme and f"{dates} right" in summary


def test_every_rule_the_audit_quotes_is_in_the_trial(built):
    def flat(text):
        return " ".join(text.replace("*", " ").replace("\\", "").lower().split())
    trials = {s["nct"]: flat(s["title"] + " " + s["criteria"]) for s in built[0]}
    for path in AUDITS.glob("*.json"):
        for item in json.loads(path.read_text(encoding="utf-8"))["items"]:
            for part in item.get("out", "").split(" ... "):
                assert flat(part).strip(" .,") in trials[item["nct"]], (path.name, item["nct"], part)
