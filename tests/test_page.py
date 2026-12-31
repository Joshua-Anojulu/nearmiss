"""The page matches in the browser. Does it decide what core/match.py decides?

Both are run on the three patients, on patients changed the way a visitor can
change them, and on other days, for all 1,087 trials. Every rule's outcome and
date has to agree, not only the counts.
"""
from __future__ import annotations

import copy
import json
import os
import random
import re
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

import build_web
from core.match import match_trial
from core.pipeline import load_profile, profiles

ROOT = Path(__file__).resolve().parent.parent
STATUS = {"eligible_now": "open", "eligible_on": "dated", "eligible_if": "hinges", "ineligible": "ruled out"}


def _changed(patient: dict, rng: random.Random) -> dict:
    patient = copy.deepcopy(patient)
    today = date.fromisoformat(patient["as_of"])
    ago = lambda most: (today - timedelta(days=rng.randrange(most))).isoformat()  # noqa: E731
    for course in patient["events"]["systemic"]:
        course["last_dose"] = ago(60)
    for course in patient["events"]["radiotherapy"]:
        course["end"] = ago(200)
    patient["events"]["last_surgery"] = rng.choice([None, ago(60)])
    patient["events"]["last_steroid"] = rng.choice([None, ago(40)])
    patient["events"]["other_malignancy"] = rng.choice([None, ago(2500)])
    patient["dob"] = date(rng.randrange(1936, 2006), rng.randrange(1, 13), rng.randrange(1, 29)).isoformat()
    patient["facts"].update(ecog=rng.randrange(4), platelets=rng.randrange(40, 300), hemoglobin=round(rng.uniform(7, 14), 1),
                            creatinine_clearance=rng.randrange(20, 110), prior_lines=rng.randrange(4),
                            egfr_mutation=rng.random() < 0.5, brain_metastases_active=rng.random() < 0.3)
    return patient


@pytest.fixture(scope="module")
def page_data(built):
    studies, extracted = built
    patch = pytest.MonkeyPatch()
    patch.setattr(build_web, "extract_and_verify", lambda _: extracted)
    data = json.loads(json.dumps(build_web.build()))
    patch.undo()
    return data


def test_the_browser_decides_what_python_decides(built, page_data):
    node = shutil.which("node")
    if node is None:
        assert not os.environ.get("CI"), "Node is needed to test the page's matcher"
        pytest.skip("needs Node")
    rng = random.Random(7)
    cases = []
    for patient in page_data["patients"]:
        start = date.fromisoformat(patient["as_of"])
        cases += [{"patient": patient, "day": (start + timedelta(days=d)).isoformat()} for d in (0, 1, 14, 200)]
        cases += [{"patient": _changed(patient, rng), "day": (start + timedelta(days=rng.randrange(90))).isoformat()}
                  for _ in range(4)]
    done = subprocess.run([node, str(ROOT / "tests" / "match_page.js")], input=json.dumps({"data": page_data, "cases": cases}),
                          capture_output=True, text=True, check=True)
    studies, extracted = built
    compared = 0
    for case, answers in zip(cases, json.loads(done.stdout)):
        for study, (status, opens, outcomes) in zip(studies, answers):
            python = match_trial(study["nct"], study["title"], extracted[study["nct"]], case["patient"], date.fromisoformat(case["day"]))
            expected = " ".join(o.result[0] + ((o.kind[0] + (o.resolves_on.isoformat() if o.resolves_on else "")) if o.result == "fail" else "")
                                for o in python.outcomes)
            where = (case["patient"]["id"], case["day"], study["nct"])
            assert outcomes == expected, where
            assert status == STATUS[python.status], where
            assert opens == (python.eligible_on.isoformat() if python.status == "eligible_on" else None), where
            compared += 1
    assert compared == 1087 * 24


def test_every_quote_is_where_the_page_marks_it(built, page_data):
    """The page cuts the marked words out of the sentence by position."""
    _, extracted = built
    for nct, title, _, _, lines, rows in page_data["trials"]:
        for record, row in zip(extracted[nct], rows):
            start = row[7]
            if isinstance(start, str):
                assert start == record.raw
            else:
                text = title if record.line == -1 else lines[str(record.line)]
                assert text[start:row[8] if len(row) > 8 else 0] == record.raw


def test_the_committed_data_is_what_the_code_builds(page_data):
    """web/data.js is built, not written. A change to the rules has to rebuild it."""
    committed = (ROOT / "web" / "data.js").read_text(encoding="utf-8")
    committed = json.loads(re.fullmatch(r"window\.NEARMISS = (.*);\n", committed, re.S).group(1))
    assert {**committed, "generated": ""} == {**page_data, "generated": ""}


def test_the_page_says_it_is_no_medical_advice_and_the_patients_are_invented():
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert "not medical advice" in page and "invented" in page
    assert all(load_profile(name)["fictional"] is True for name in profiles())
