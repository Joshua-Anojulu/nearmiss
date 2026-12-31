"""Does a date keep its promise?

Nearmiss says "this trial opens on 21 November". That is a claim the matcher
can be asked about directly: run it as of 21 November and the trial must be
open, run it as of 20 November and it must not be. Nothing here says the
sentence was read correctly, only that the date follows from the reading.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from core.match import evaluate, match_trial
from core.pipeline import load_profile, profiles
from core.schema import Criterion

DAY = timedelta(days=1)


@pytest.mark.parametrize("name", profiles())
def test_every_date_holds_on_the_day_and_not_the_day_before(built, name):
    studies, extracted = built
    profile = load_profile(name)
    as_of = date.fromisoformat(profile["as_of"])
    checked, broken = 0, []
    for study in studies:
        records = extracted[study["nct"]]
        verdict = match_trial(study["nct"], study["title"], records, profile, as_of)
        if verdict.status != "eligible_on":
            continue
        checked += 1
        on, before = (match_trial(study["nct"], study["title"], records, profile, day).status
                      for day in (verdict.eligible_on, verdict.eligible_on - DAY))
        if on != "eligible_now" or before == "eligible_now":
            broken.append((study["nct"], verdict.eligible_on.isoformat(), f"on the day: {on}", f"day before: {before}"))
    assert checked > 0
    assert broken == []


def _age(operator: str, value: int, day: str) -> str:
    record = Criterion("inclusion", "age_years", operator, value, "years", "age", verified=True)
    return evaluate(record, {"dob": "1950-05-21"}, date.fromisoformat(day)).result


@pytest.mark.parametrize("operator,value,last_day_out,first_day_in", [
    (">=", 70, "2020-05-20", "2020-05-21"),      # the 70th birthday
    (">", 70, "2021-05-20", "2021-05-21"),       # "over 70": the 71st, not the day after turning 70
])
def test_a_minimum_age_opens_on_a_birthday(operator, value, last_day_out, first_day_in):
    assert _age(operator, value, last_day_out) == "fail"
    assert _age(operator, value, first_day_in) == "pass"


def test_a_maximum_age_covers_the_whole_year():
    """"18 to 75 years" includes someone who is 75 and a half. Counted in
    fractions of a year, it stopped on the 75th birthday."""
    assert _age("<=", 75, "2026-05-20") == "pass"
    assert _age("<=", 75, "2026-05-21") == "fail"
    assert _age("<", 75, "2025-05-20") == "pass"
    assert _age("<", 75, "2025-05-21") == "fail"


def test_a_leap_day_birthday_opens_on_the_day_it_says():
    record = Criterion("inclusion", "age_years", ">=", 65, "years", "age", verified=True)
    born = {"dob": "1964-02-29"}
    opens = evaluate(record, born, date(2028, 12, 1)).resolves_on
    assert opens == date(2029, 3, 1)
    assert evaluate(record, born, opens).result == "pass"
    assert evaluate(record, born, opens - DAY).result == "fail"
