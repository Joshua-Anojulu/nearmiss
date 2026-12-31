"""Limits on blood values and scores: the unit, the direction, what a limit can be.

Every sentence here is from one of the trials, and every one of them was
misread until the rules that no patient could meet were listed. "Neutrophils
≥ 1500/mm\\^3" had become 1500 billion per litre, a thousand times what anyone
has, because of the backslash. Trials with such a rule looked like trials that
hinge on a blood test.
"""
from __future__ import annotations

from datetime import date

import pytest

from core.criteria import split
from core.extract import extract_line
from core.match import demand, match_trial
from core.verify import verify


def read(text: str, section: str = "inclusion") -> list[tuple]:
    """What a sentence asks of a patient once both readings agree."""
    asked = []
    for line in split("NCT00000000", f"{section.capitalize()} Criteria:\n\n* {text}"):
        for record in extract_line(line):
            if verify(record, line.text, line.section)[0]:
                asked.append((record.variable, *demand(record)[:2]))
    return asked


@pytest.mark.parametrize("text, section, expected", [
    (r"Absolute neutrophil count > 1000/mm\^3 without support of filgrastim", "inclusion", ("anc", ">", 1.0)),
    (r"Platelet count ≥ 80,000/mm\^3", "inclusion", ("platelets", ">=", 80.0)),
    ("Absolute neutrophil count (ANC) > 1500/μl", "inclusion", ("anc", ">", 1.5)),                 # a Greek mu
    ("absolute neutrophil count (ANC) at least 1500/microl", "inclusion", ("anc", ">=", 1.5)),
    ("Platelet count ≥ 100,000 per mm3", "inclusion", ("platelets", ">=", 100.0)),
    (r"Platelets ≥ 150,000mm\^3 or 150 x 10\^9/L", "inclusion", ("platelets", ">=", 150.0)),
    (r"START OF TREATMENT: Hematologic: ANC ≥ 1000 cells/ mm\^3", "inclusion", ("anc", ">=", 1.0)),
    (r"Absolute neutrophil count (ANC) <1,500 per cubic millimeters (mm\^3)", "exclusion", ("anc", ">=", 1.5)),
    ("Platelet count ≥100,000 with no platelet transfusions in the past 7 days", "inclusion", ("platelets", ">=", 100.0)),
    ("Platelet count > 100,000/mm", "inclusion", ("platelets", ">", 100.0)),
    ("Platelet count < 100 × 10³/μL", "exclusion", ("platelets", ">=", 100)),
    ("neutrophils ≥1.5 G/L", "inclusion", ("anc", ">=", 1.5)),                                     # giga, not grams
    ("hemoglobin ≥ 90 g/l", "inclusion", ("hemoglobin", ">=", 9.0)),
    ("Albumin <30 grams per liter (g/L)", "exclusion", ("albumin", ">=", 3.0)),
    ("Creatinine ≤15mg/L", "inclusion", ("serum_creatinine", "<=", 1.5)),
])
def test_one_unit_in_its_many_spellings(text, section, expected):
    assert read(text, section) == [expected]


@pytest.mark.parametrize("text", [
    "Hemoglobin ≥ 9.0 g/L (within 4 weeks before registration)",       # meant g/dL
    "neutrophils ≥ 1500 x 109/L",
    "Albumin ≥28g/dl",
    "Positive for HBsAg, but for > 6 months have had transaminases levels below ULN and HBV DNA levels below <100 IU/mL",
])
def test_a_limit_no_patient_could_have_is_refused(text):
    assert read(text) == []


@pytest.mark.parametrize("text, expected", [
    ("Total bilirubin no greater than 1.5 times the upper limit of normal", ("bilirubin", "<=", 1.5)),
    ("serum creatinine no higher than 1.5 times the ULN", ("serum_creatinine", "<=", 1.5)),
    ("Alanine aminotransferase no greater than 2.5 times ULN", ("ast_alt", "<=", 2.5)),
    ("Patient must not have mean resting corrected QT interval (QTc) > 470 msec obtained from 3 electrocardiograms",
     ("qtc_ms", "<=", 470)),
    ("baseline electrocardiogram (EKG) without evidence of acute ischemia or prolonged QTc interval > 460 msec",
     ("qtc_ms", "<=", 460)),
])
def test_no_greater_than_is_not_greater_than(text, expected):
    assert read(text) == [expected]


@pytest.mark.parametrize("text, section", [
    ("Cardiac function indices: Electrocardiogram (ECG) QTc interval > 480 msec", "inclusion"),
    ("Hemoglobin < 9.0 g/dL (within 28 days prior to sub-study randomization)", "inclusion"),      # in a list of minimums
    ("Unfit for platinum is defined by a creatinine clearance of <50 ml/min or age 80 years", "inclusion"),
    ("Eastern Cooperative Oncology Group (ECOG) PS ≥ 2 at the time of inclusion and/or", "inclusion"),
    ("absolute neutrophil count ≥1,000/mcL,", "exclusion"),
    ("Patients with a significant cardiac history, even if controlled, should have a LVEF > 50%", "exclusion"),
    ("Hemoglobin >8.0 g/dL", "exclusion"),
    ("Age > 18 *", "exclusion"),
])
def test_a_limit_the_wrong_way_round_is_refused(text, section):
    """A trial that turns people away for enough neutrophils, or asks for a slow
    heart signal, has a line under the wrong heading or a slip in it."""
    assert read(text, section) == []


def test_a_trial_for_low_platelets_may_ask_for_low_platelets():
    text = r"Persistent isolated chemotherapy-induced thrombocytopenia, defined as platelet count <30 x 10\^9/L on two blood tests"
    assert read(text) == [("platelets", "<", 30)]


def test_glycated_haemoglobin_is_a_measure_of_sugar():
    text = "Uncontrolled type I or type II diabetes mellitus (glycosylated hemoglobin [HbA1C] > 8.5 at screening)"
    assert read(text, "exclusion") == []


@pytest.mark.parametrize("text, expected", [
    ("World Health Organization (WHO) Performance Status of 2-4", [("ecog", "<", 2)]),
    ("Baseline ECOG performance status of 3-4", [("ecog", "<", 3)]),
    ("Eastern Cooperative Oncology Group (ECOG) performance status 3 or higher", [("ecog", "<", 3)]),
    ("ECOG Performance Status 0-1", []),                               # a requirement under the wrong heading
])
def test_scores_that_are_turned_away(text, expected):
    """"Performance status of 2-4" under exclusion had become "must be above 4"."""
    assert read(text, "exclusion") == expected


@pytest.mark.parametrize("text, expected", [
    ("ECOG score of equals to or lower than 1", ("ecog", "<=", 1)),
    ("Eastern Cooperative Oncology Group (ECOG) Performance Status less than 2", ("ecog", "<", 2)),
])
def test_scores_in_words(text, expected):
    assert read(text) == [expected]


@pytest.mark.parametrize("text", [
    "Any patient ≥18yrs who has received 6 months of pembrolizumab treatment with or without chemotherapy",
    "Participants treated with prior EGFR TKI in the adjuvant setting are allowed to enroll provided that ≥ 126 months "
    "(since last dose of e.g., osimertinib)",
])
def test_no_wait_of_a_lifetime(text):
    assert not [rule for rule in read(text) if rule[0].startswith("washout")]


@pytest.mark.parametrize("text", [
    "At least one measurable (not previously irradiated) and/or non-measurable lesions per RECIST 1.1",
    "Participants with mCRPC can be enrolled without measurable disease",
])
def test_taking_patients_without_measurable_disease_is_not_asking_for_them(text):
    assert ("measurable_disease", "absent", None) not in read(text)


# --- "A or B" ------------------------------------------------------------------------

def verdict_on(text: str, **facts) -> str:
    """How one inclusion line turns out for a patient with these values."""
    records = []
    for line in split("NCT00000000", f"Inclusion Criteria:\n\n* {text}"):
        for record in extract_line(line):
            record.verified, record.verify_reasons = verify(record, line.text, line.section)
            records.append(record)
    outcomes = match_trial("NCT00000000", "", records, {"facts": facts}, date(2026, 11, 7)).outcomes
    results = {o.result for o in outcomes}
    return "fail" if "fail" in results else "unknown" if results <= {"unknown"} else "pass"


@pytest.mark.parametrize("text", [
    "Serum creatinine ≤ 1.5 x ULN or creatinine clearance ≥ 60 mL/min",
    "Creatinine clearance ≥ 60 mL/min or serum creatinine ≤ 1.5 x ULN",
    "Normal renal function: serum creatinine ≤ 1.5 mg/dl (133 μmol/L) and/or creatinine clearance ≥ 60 ml/min.",
    "Serum creatinine (Scr) ≤1.5 × ULN, or for patients with Scr >1.5 × ULN, creatinine clearance (Ccr) ≥60 mL/min",
])
def test_one_of_two_kidney_limits_is_enough(text):
    assert verdict_on(text, serum_creatinine=1.1, creatinine_clearance=48) == "pass"
    assert verdict_on(text, serum_creatinine=2.0, creatinine_clearance=75) == "pass"
    assert verdict_on(text, serum_creatinine=2.0, creatinine_clearance=48) == "fail"


def test_and_still_asks_for_both():
    text = "Serum creatinine ≤ 1.5 x ULN and calculated creatinine clearance ≥ 60 mL/min (measured or estimated)"
    assert verdict_on(text, serum_creatinine=1.1, creatinine_clearance=48) == "fail"


def test_or_among_the_exclusions_shuts_out_on_each():
    text = "Creatinine ≥1.5 × ULN or creatinine clearance <50 mL/min"
    assert sorted(read(text, "exclusion")) == [("creatinine_clearance", ">=", 50), ("serum_creatinine", "<", 1.5)]
    assert not any(r.either for line in split("NCT00000000", f"Exclusion Criteria:\n\n* {text}") for r in extract_line(line))


def test_an_alternative_nobody_could_read_leaves_the_question_open():
    """"≤ ULN" has no number, so whether the first half is met is not known."""
    text = "Creatinine ≤ ULN OR calculated creatinine clearance ≥ 60 ml/min"
    assert verdict_on(text, serum_creatinine=1.1, creatinine_clearance=48) == "unknown"
    assert verdict_on(text, serum_creatinine=1.1, creatinine_clearance=75) == "pass"


def test_two_scores_for_one_thing():
    text = "Karnofsky Performance Status ≥ 70% and/or ECOG 0-2"
    assert verdict_on(text, ecog=2, karnofsky=60) == "pass"
    assert verdict_on("ECOG performance status ≤ 1 (Karnofsky ≥ 70%)", ecog=2, karnofsky=60) == "fail"
    text = "Eastern Cooperative Oncology Group (ECOG) performance status ≤ 2 (Karnofsky ≥ 70%)"
    assert verdict_on(text, ecog=2, karnofsky=60) == "pass"
    assert read("Karnofsky performance status (KPS)≥70%") == [("karnofsky", ">=", 70)]


@pytest.mark.parametrize("text, section", [
    ("Average QTcF > 450 ms in males and > 470 ms in females", "exclusion"),
    ("showing an average QTc interval < 450 msec in males and < 470 msec in females", "inclusion"),
    ("Urine protein/creatinine ratio (UPCR): ≤ 1 mg/mg (≤ 113.2 mg/mmol), or 24-h urine protein ≤ 1 g", "inclusion"),
    ("creatinine clearance ≥60 mL/min for participants with creatinine levels above institutional normal", "inclusion"),
])
def test_what_the_schema_cannot_hold_is_refused(text, section):
    assert read(text, section) == []
