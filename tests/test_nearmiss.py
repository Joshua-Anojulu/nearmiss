"""Tests for Nearmiss.

Most of these pin a specific bug found while building it, named in the test's
docstring, so the failure that motivated each rule cannot quietly return.
"""
from __future__ import annotations

from datetime import date

import pytest

from core.calendar import build_calendar
from core.criteria import Line, split
from core.extract import extract_line, parse_model_output, response_text, stage_values, title_records
from core.match import evaluate, match_trial
from core.pipeline import load_profile
from core.registry import form_records
from core.schema import Criterion, validate
from core.units import normalise
from core.verify import verify, verify_title, verify_trial


def records(text: str, section: str = "inclusion") -> list[Criterion]:
    return extract_line(Line("NCT0", 1, section, text))


def one(text: str, variable: str, section: str = "inclusion") -> Criterion:
    found = [r for r in records(text, section) if r.variable == variable]
    assert len(found) == 1, f"expected one {variable}, got {[(r.variable, r.operator, r.value) for r in records(text, section)]}"
    return found[0]


# --- splitting ---------------------------------------------------------------

def test_sections_follow_headings():
    lines = split("NCT0", "Inclusion Criteria:\n* Age >= 18 years\nExclusion Criteria:\n* Pregnant")
    assert [(l.section, l.text) for l in lines] == [("inclusion", "Age >= 18 years"), ("exclusion", "Pregnant")]


def test_heading_with_text_on_the_same_line():
    """The independent labeller found this one, in NCT07145255: a heading with
    its preamble on the same line was too long to read as a bare heading, so
    every exclusion line under it was filed as inclusion."""
    text = ("Inclusion Criteria: Patients are eligible to be included in the study only if all of the following "
            "criteria apply:\n1. Age >= 18 years\nExclusion Criteria: Patients are excluded from the study if any "
            "of the following criteria apply:\n1. Active hepatitis B infection")
    sections = {l.text: l.section for l in split("NCT0", text)}
    assert sections["Age >= 18 years"] == "inclusion"
    assert sections["Active hepatitis B infection"] == "exclusion"


ALTERNATIVES_TEXT = """Inclusion Criteria:
* Phase 3: patients must have one of the following:

 1. No evidence of brain metastases
 2. Untreated brain metastases not needing immediate local therapy
* ECOG performance status 0-1
Exclusion Criteria:
* History of another malignancy within 3 years, with the following exceptions:
 1. Non-melanoma skin cancer considered completely cured
* Known HIV infection"""


def test_alternatives_and_exceptions_are_marked():
    """Alternatives nested under 'one of the following' were read as separate
    requirements: 'no brain metastases' and 'untreated brain
    metastases' demanded of the same patient."""
    by_text = {l.text: l for l in split("NCT0", ALTERNATIVES_TEXT)}
    assert by_text["No evidence of brain metastases"].context == "alternatives"
    assert by_text["Untreated brain metastases not needing immediate local therapy"].context == "alternatives"
    assert by_text["ECOG performance status 0-1"].context == ""
    assert by_text["Non-melanoma skin cancer considered completely cured"].context == "exception"
    assert by_text["Known HIV infection"].context == ""


def test_bullets_under_an_unbulleted_introducer_end_at_a_blank_line():
    text = ("Inclusion Criteria:\nThe prior therapy can be one of the following:\n\n1. Osimertinib failure\n"
            "2. Gefitinib failure\n\n1. ECOG 0-1")
    contexts = {l.text: l.context for l in split("NCT0", text)}
    assert contexts == {"The prior therapy can be one of the following:": "", "Osimertinib failure": "alternatives",
                        "Gefitinib failure": "alternatives", "ECOG 0-1": ""}


# --- units --------------------------------------------------------------------

@pytest.mark.parametrize("variable,value,unit,expected", [
    ("washout_systemic_days", 4, "weeks", 28),
    ("washout_systemic_days", 3, "months", 90),
    ("anc", 1500, "/mm3", 1.5),
    ("anc", 1.5, "×109/L", 1.5),
    ("platelets", 100, "x 10\\^9/L", 100),
    ("platelets", 100000, "cells/mm3", 100),
    ("hemoglobin", 90, "g/L", 9.0),
    ("life_expectancy_weeks", 3, "months", 90 / 7),
])
def test_normalise(variable, value, unit, expected):
    assert normalise(variable, value, unit)[0] == pytest.approx(expected, rel=1e-3)


# --- extraction: the ordinary cases ----------------------------------------------

@pytest.mark.parametrize("text,op,value", [
    ("ECOG performance status of 0 or 1", "<=", 1),
    ("ECOG performance status 0-2", "<=", 2),
    ("ECOG PS 0, 1, or 2", "<=", 2),
    ("ECOG PS Scoring: 0~1 point", "<=", 1),
])
def test_ecog(text, op, value):
    record = one(text, "ecog")
    assert (record.operator, record.value) == (op, value)


def test_age_range_is_two_records():
    ages = sorted((r.operator, r.value) for r in records("Male or female aged between 18 and 75 years old.")
                  if r.variable == "age_years")
    assert ages == [("<=", 75), (">=", 18)]


def test_age_maximum_written_after_the_minimum():
    """'aged >=18 years, < 75 years' lost the maximum: the pattern refused digits
    between 'aged' and the second comparator."""
    ages = {(r.operator, r.value) for r in records("Male and female patients aged ≥18 years, < 75 years.")
            if r.variable == "age_years"}
    assert ages == {(">=", 18), ("<", 75)}


def test_hyphenated_age():
    assert one("Males and females ≥ 19-year-old", "age_years").value == 19


def test_three_labs_in_one_line():
    found = {r.variable: (r.operator, r.value) for r in records(
        "ANC ≥1.5×109/L; Platelet ≥100×109/L; Hemoglobin ≥ 9 g/dL")}
    assert found == {"anc": (">=", 1.5), "platelets": (">=", 100), "hemoglobin": (">=", 9)}


def test_washout_within_is_written_as_stated():
    record = one("Chemotherapy within 3 weeks before the first dose", "washout_systemic_days", "exclusion")
    assert (record.operator, record.value, record.unit) == ("<", 3, "weeks")


def test_washout_at_least_after_the_event():
    record = one("At least 4 weeks since the last dose of chemotherapy", "washout_systemic_days")
    assert (record.operator, record.value) == (">=", 4)


def test_event_named_after_its_duration():
    """'Within 2 weeks before starting, it has been treated with ... medicines'
    was missed: the event was only looked for before the duration."""
    record = one("Within 2 weeks before starting the administration, it has been treated with "
                 "Chinese patent medicines", "washout_systemic_days", "exclusion")
    assert record.value == 2


# --- extraction: the bugs ---------------------------------------------------

def test_egfr_receptor_is_not_kidney_function():
    """'EGFR, VEGFR antibodies within 4 weeks' became a creatinine clearance of
    4 weeks when the eGFR cue matched case-insensitively."""
    found = records("Treatment with molecules such as EGFR, VEGFR antibodies within 4 weeks prior to "
                    "the first dose of study drug.", "exclusion")
    assert "creatinine_clearance" not in {r.variable for r in found}


def test_autoimmune_treatment_is_not_an_anticancer_washout():
    """In nearly every PD-1 trial. Read as a two-year washout, it pushed a
    patient's opening dates to 2028."""
    found = records("Active autoimmune disease that has required systemic treatment in the past 2 years",
                    "exclusion")
    assert "washout_systemic_days" not in {r.variable for r in found}


def test_duration_of_benefit_is_not_a_washout():
    found = records("Prior first-line chemotherapy with clinical benefit lasting for ≥3 months")
    assert not any(r.variable.startswith("washout") for r in found)


def test_menopause_definition_is_not_a_washout():
    found = records("Post-menopausal defined as aged 50 years or more and amenorrhoeic for at least "
                    "12 months following cessation of all exogenous hormonal treatments")
    assert not any(r.variable.startswith("washout") for r in found)


def test_no_longer_than_is_an_upper_bound():
    """'a washout period no longer than 10 weeks' was read as 'longer than'."""
    record = one("Completion of at least 3 months of standard induction chemotherapy for LAPC, which should consist "
                 "of either FOLFIRINOX, gemcitabine and nab-paclitaxel, or another standard combination of induction "
                 "chemotherapy agent, with a washout period no longer than 10 weeks prior to first dose of study drug.",
                 "washout_systemic_days")
    assert (record.operator, record.value) == ("<=", 10)


def test_agent_named_by_drug():
    record = one("Osimertinib no longer than 10 weeks before start of chemotherapy in the treatment phase",
                 "washout_systemic_days")
    assert (record.operator, record.value, record.qualifier) == ("<=", 10, ["targeted"])


def test_no_more_than_three_lines_is_not_more_than_three():
    found = {(r.operator, r.value) for r in records("treated with no more than 3 prior lines of therapy")
             if r.variable == "prior_lines"}
    assert found == {("<=", 3)}


def test_radiation_therapy_is_a_radiotherapy_washout():
    """'therapy' in 'radiation therapy' was nearer the duration than 'radiation'
    and made it a systemic washout."""
    record = one("Pulmonary radiation therapy > 30 Gy within 6 months prior to the first dose",
                 "washout_radiotherapy_days", "exclusion")
    assert record.qualifier == ["site:thorax", "radical"]


def test_each_duration_gets_its_own_therapy_class():
    found = [r for r in records("Chemotherapy within 21 days, or cell therapy within 3 months", "exclusion")
             if r.variable == "washout_systemic_days"]
    classes = {r.value: r.qualifier for r in found}
    assert classes == {21: ["chemotherapy"], 3: ["cell_therapy"]}


def test_brain_radiotherapy_carries_its_site():
    record = one("Whole brain radiotherapy within 14 days before the first dose", "washout_radiotherapy_days",
                 "exclusion")
    assert record.qualifier == ["site:brain"]


def test_drug_interaction_rule_is_not_a_washout():
    found = records("Use of strong CYP3A4 inhibitors within 14 days prior to the first dose", "exclusion")
    assert "washout_systemic_days" not in {r.variable for r in found}


@pytest.mark.parametrize("text", [
    "Age ≥18 years and suitable for lung cancer surgery",
    "Must be adult patients (≥ 18 years old) who have received definitive surgery",
    "Patients (>18 years old) with a histologically confirmed NSCLC and a candidate to receive immunotherapy",
])
def test_an_age_is_not_a_washout(text):
    """Each became an 18-year wait for one patient: 18 years since surgery."""
    assert not any(r.variable.startswith("washout") for r in records(text))


def test_start_of_study_therapy_is_not_the_event():
    """A GI-disease rule became a two-year chemotherapy washout through the
    word 'therapy' in 'before the start of therapy'."""
    found = records("Active peptic ulcer disease or gastritis, active diverticulitis, or other serious "
                    "gastrointestinal disease associated with diarrhea within the past 2 years before the start of "
                    "therapy or GI disease which affects oral drug absorption", "exclusion")
    assert not any(r.variable.startswith("washout") for r in found)


def test_treatment_of_another_disease_is_not_a_steroid_washout():
    found = records("Active inflammatory bowel disease unfit for trial in the opinion of the investigator, including "
                    "subjects requiring systemic therapy with biologics or immunosuppressive therapy within the past "
                    "2 years", "exclusion")
    assert not any(r.variable.startswith("washout") for r in found)


def test_treatment_named_in_an_exception_is_not_the_event():
    record = one("Systemic use of immunosuppressant drugs such as steroids (except as hormone replacement therapy or "
                 "short-course supportive medication such as chemotherapy or drug allergy, etc.), azathioprine, "
                 "tacrolimus, cyclosporine, etc. within 4 weeks before the first dose", "washout_steroid_days",
                 "exclusion")
    assert record.value == 4


def test_invasive_cancer_is_another_malignancy():
    record = one("Patients diagnosed with an invasive cancer within 2 years prior to starting protocol therapy with "
                 "the following exceptions: non-melanoma skin cancers", "days_since_other_malignancy", "exclusion")
    assert record.value == 2


def test_every_listed_treatment_gets_its_own_washout():
    """The calendar audit's main finding: one event per duration kept only the
    cue nearest the duration, so a patient was given the radiotherapy date four
    days before the chemotherapy rule in the same sentence cleared."""
    found = {r.variable for r in records("Antineoplastic therapies, surgery, radiotherapy, or radiopharmaceuticals "
                                         "within 21 days", "exclusion")}
    assert found == {"washout_systemic_days", "washout_surgery_days", "washout_radiotherapy_days"}
    after = {r.variable for r in records("At least 4 weeks after the last dose of chemotherapy or radiation therapy")}
    assert after == {"washout_systemic_days", "washout_radiotherapy_days"}


@pytest.mark.parametrize("text,expected", [
    ("chemotherapy, targeted small molecule therapy, hormonal therapy or radiation therapy within 21 days prior to "
     "the first dose of ADU-1805 and within 42 days for nitrosoureas and mitomycin C",
     ["specific:nitrosourea", "specific:mitomycin"]),
    ("Received traditional Chinese medicine or patent medicine with anti-tumor indications within 1 week prior to the "
     "first dose", ["specific:traditional Chinese medicine"]),
    ("MET TKI within 7 days prior to the first dose of VERT-002", ["specific:MET"]),
    ("Received chimeric antigen receptor T-cell (CAR-T) immunotherapy within 3 months prior to the first dose",
     ["cell_therapy"]),
    ("Hormonal therapy <21 days", ["hormonal"]),
])
def test_washout_names_the_treatments_it_covers(text, expected):
    """Each of these applied to every patient's last treatment and set a date
    for a rule about a drug family the patient never had."""
    found = [r.qualifier for r in records(text, "exclusion") if r.variable == "washout_systemic_days"]
    assert expected in found


def test_general_head_with_examples_covers_any_treatment():
    record = one("Anti-tumor therapy such as chemotherapy or biological therapy has been used within 4 weeks",
                 "washout_systemic_days", "exclusion")
    assert record.qualifier is None


@pytest.mark.parametrize("text", [
    "Subjects must have received a PD-(L)1 inhibitor-based therapy, either alone or in combination with other "
    "anti-cancer agents, for at least 12 weeks",
    "NSCLC with 1-5 sites of disease progression while on or following systemic therapy with a checkpoint inhibitor "
    "with or without chemotherapy for at least 3 months",
    "Participants who are HBsAg positive are eligible if they have received HBV anti-viral therapy for at least 4 weeks",
    "Clopidogrel or other new antiplatelet drugs within 7 days before biopsy",
    "Agree to not donate eggs during the study and for at least 6 months after the last dose of study drug",
    "Radiotherapy within 4 weeks prior to randomization, or other local anti tumor therapy within 4 weeks",
    "Change in anticancer therapy within 2 weeks prior to imaging agent administration",
    "Received the following medications ≤ 14 days prior to the first dose of study treatment:",
])
def test_not_an_anticancer_washout(text):
    assert not any(r.variable == "washout_systemic_days" for r in records(text, "exclusion"))


def test_off_treatment_for_a_period_is_still_a_washout():
    record = one("Must have not received any cancer treatment for at least 2 weeks", "washout_systemic_days")
    assert (record.operator, record.value) == (">=", 2)


def test_radiotherapy_alternatives_are_separate_rules():
    text = ("Radiotherapy within 2 weeks prior to start of study drug treatment (palliative radiation or stereotactic "
            "radiosurgery within 7 days prior to start of study treatment)")
    week = sorted(map(str, (r.qualifier for r in records(text, "exclusion") if r.value == 7)))
    assert week == ["['palliative']", "['site:brain']"]


def test_excluding_palliative_means_radical():
    found = [r for r in records("Receipt of chemotherapy, targeted therapy, or radiotherapy (excluding palliative "
                                "radiation) within 4 weeks", "exclusion") if r.variable == "washout_radiotherapy_days"]
    assert [r.qualifier for r in found] == [["radical"]]


@pytest.mark.parametrize("span,expected", [
    ("IIIB/C or IV non-small cell", ["IIIB", "IIIC", "IV"]),
    ("II-IIIB (N2) disease", ["II", "IIA", "IIB", "III", "IIIA", "IIIB"]),
    ("IV (metastatic)", ["IV"]),
])
def test_stage_lists(span, expected):
    """'IIIB/C or IV' lost 'or IV', which would have excluded every stage IV patient."""
    assert stage_values(span) == expected


def test_negation_covers_a_list_of_markers():
    """'Negative for EGFR and ALK' recorded ALK as required: the patient was
    ruled out of a trial for lacking the fusion it excludes."""
    found = {r.variable: r.operator for r in records(
        "Histologically confirmed NSCLC, a histological biopsy is mandatory, negative for epidermal growth factor "
        "receptor (EGFR) and anaplastic lymphoma kinase (ALK) genomic tumor aberrations")}
    assert found.get("egfr_mutation") == "absent" and found.get("alk_fusion") == "absent"


@pytest.mark.parametrize("text,variable", [
    ("Prior treatment with CTLA-4 inhibitor (e.g., ipilimumab)", "prior_immunotherapy"),
    ("Patients must remain on antiviral therapy for at least 6 months after the last dose of cemiplimab",
     "prior_immunotherapy"),
    ("Histologically or cytologically documented metastatic or locally advanced solid tumors including: Head and Neck "
     "Squamous Cell Carcinoma, Non-small Cell Lung Cancer", "histology"),
    ("Prior pathological diagnosis of mixed non-small cell lung cancer or any transformed non-small cell lung cancer",
     "histology"),
    ("Patients may have undergone minor surgical procedures within the past 3 weeks, as long as all toxicities have "
     "recovered to grade 1 or less", "washout_surgery_days"),
    ("Complete surgical resection (MRI-verified within 14 days prior randomization)", "washout_surgery_days"),
])
def test_not_a_rule_about_this_patient(text, variable):
    """Each ruled a fictional patient out of a trial permanently."""
    section = "exclusion" if text.startswith(("Prior", "Patients must remain")) else "inclusion"
    assert variable not in {r.variable for r in records(text, section)}


@pytest.mark.parametrize("section,op", [("inclusion", "absent"), ("exclusion", "present")])
def test_negative_pregnancy_test_means_not_pregnant_under_either_heading(section, op):
    """Filed under exclusion, 'must have a negative pregnancy test' was read as
    excluding everyone who is not pregnant, and showed up as a male patient's
    closest gap."""
    record = one("Premenopausal persons of childbearing potential must have a negative pregnancy test within 14 days "
                 "of enrollment", "pregnant", section)
    assert record.operator == op
    assert record.inclusion_form()[0] == "absent"


# --- found by the independent audit of 65 verdicts ------------------------------------------

def test_half_life_window_when_the_sentence_says_which_wins():
    """'2 weeks or 5 half-lives, whichever is shorter': osimertinib (48 h) clears
    in 10 days. Ignoring the half-lives put the patient's date four days late."""
    text = "Has received targeted agents and small molecules within 2 weeks or 5 half-lives, whichever is shorter"
    record = one(text, "washout_systemic_days", "exclusion")
    assert (record.half_lives, record.half_life_rule) == (5, "shorter")
    record.verified, record.verify_reasons = verify(record, text, "exclusion")
    assert record.verified
    marcus = {"events": {"systemic": [{"class": "targeted", "agent": "osimertinib", "last_dose": "2026-11-02"}]}}
    assert evaluate(record, marcus, AS_OF).resolves_on == date(2026, 11, 12)


def test_half_life_unread_when_the_sentence_does_not_say_which_wins():
    record = one("Any anticancer therapy within 28 days or 5 half-lives prior to the first dosing",
                 "washout_systemic_days", "exclusion")
    assert record.half_life_rule is None


def test_unknown_half_life_never_moves_a_date_earlier():
    text = "Prior anticancer therapy within 4 weeks or 5 half-lives, whichever is shorter"
    record = one(text, "washout_systemic_days", "exclusion")
    record.verified = True
    patient = {"events": {"systemic": [{"class": "chemotherapy", "agent": "an unlisted drug", "last_dose": "2026-10-24"}]}}
    assert evaluate(record, patient, AS_OF).resolves_on == date(2026, 11, 21)


@pytest.mark.parametrize("text,variable,section", [
    ("Patients who received drugs with a known risk of QT interval prolongation or Torsades de pointes within 14 days "
     "or 5 half-lives, whichever is shorter", "washout_systemic_days", "exclusion"),
    ("Participation in a clinical trial of another drug or biologic therapy within 28 days prior to infusion",
     "washout_systemic_days", "exclusion"),
])
def test_audit_found_not_a_cancer_washout(text, variable, section):
    assert variable not in {r.variable for r in records(text, section)}


def test_with_or_without_is_not_a_negation():
    """'First-line immunotherapy with or without platinum' was read as requiring
    no prior platinum."""
    found = {r.variable: r.operator for r in records(
        "Previously treated with first-line immunotherapy (pembrolizumab, nivolumab) with or without platinum-based "
        "chemotherapy")}
    assert found.get("prior_platinum") != "absent"


def test_not_nsclc_keeps_nsclc_in():
    """'Not NSCLC in pathological analysis' under exclusion was read as excluding NSCLC."""
    record = one("Not NSCLC in pathological analysis.", "histology", "exclusion")
    assert record.operator == "not in"
    assert record.inclusion_form() == ("in", ["nsclc"])


def test_absence_of_previous_treatment_is_first_line_only():
    found = {(r.variable, r.operator, r.value) for r in records(
        "Absence of previous treatment for or locally advanced or metastatic non-small cell lung cancer.")}
    assert ("prior_lines", "==", 0) in found


def test_limit_for_one_part_of_the_trial_is_refused():
    text = "Age: ≥18 years old and ≤75 years old (stage Ia); ≥18 years old (stage Ib);"
    ok, reasons = verify(Criterion("inclusion", "age_years", "<=", 75, "years", "≤75 years old"), text, "inclusion")
    assert not ok and "one part of the trial" in reasons[0]


def test_rule_for_another_cancer_cohort_is_refused():
    text = ("Completion of at least 3 months of standard induction chemotherapy for LAPC, with a washout period no "
            "longer than 10 weeks prior to first dose of study drug.")
    record = Criterion("inclusion", "washout_systemic_days", "<=", 10, "weeks", text)
    ok, reasons = verify(record, text, "inclusion")
    assert not ok and any("another cancer" in r for r in reasons)


@pytest.mark.parametrize("text", [
    "Participants with known epidermal growth factor receptor (EGFR) mutations or anaplastic lymphoma kinase (ALK) "
    "translocation",
    "Has HIV-infection with a history of Kaposi's sarcoma",
    "Participant must have received ≥2 prior lines of cancer therapy except for patient with synovial sarcoma",
    "Histopathologically confirmed advanced cancer (colorectal cancer, head and neck squamous cell cancer, "
    "non-small cell lung cancer and gastric cancer)",
])
def test_not_a_rule_for_another_cancer(text):
    """Each was refused as another cancer's rule when the cohort check first ran:
    ALK's 'lymphoma kinase', Kaposi's sarcoma, an exception, a basket that
    includes lung cancer."""
    for record in records(text, "exclusion" if "HIV" in text else "inclusion"):
        ok, reasons = verify(record, text, record.polarity)
        assert not any("another cancer" in r for r in reasons), (record.variable, reasons)


def test_biomarker_negation():
    found = {r.variable: r.operator for r in records("Documented EGFR wild-type and ALK-negative status")}
    assert found == {"egfr_mutation": "absent", "alk_fusion": "absent"}


# --- verification ----------------------------------------------------------------

LINE = ("Absolute value of neutrophils (ANC) ≥1.5×109/L in the absence of G-CSF for the past 14 days; "
        "Platelet ≥100×109/L in the last 14 days without blood transfusion")
ANC = "Absolute value of neutrophils (ANC) ≥1.5×109/L in the absence of G-CSF for the past 14 days"


def test_correct_record_is_verified():
    assert verify(Criterion("inclusion", "anc", ">=", 1.5, "×109/L", ANC), LINE, "inclusion")[0]


@pytest.mark.parametrize("record,why", [
    (Criterion("inclusion", "platelets", ">=", 1.5, "×109/L", LINE), "different measurement"),
    (Criterion("inclusion", "anc", "<=", 1.5, "×109/L", ANC), "the record says <="),
    (Criterion("inclusion", "anc", ">=", 2.0, "×109/L", ANC), "not stated"),
    (Criterion("exclusion", "anc", ">=", 1.5, "×109/L", ANC), "sits under inclusion"),
    (Criterion("inclusion", "anc", ">=", 1.5, "×109/L", "ANC at least 1.5"), "does not appear"),
])
def test_planted_errors_are_caught(record, why):
    ok, reasons = verify(record, LINE, "inclusion")
    assert not ok and any(why in r for r in reasons), reasons


def test_value_in_another_unit_is_grounded():
    text = "Participation in another clinical trial within 4 weeks before the first dose"
    record = Criterion("exclusion", "washout_investigational_days", "<", 28, "days", text)
    assert verify(record, text, "exclusion")[0]


def test_inferred_operator_is_not_trusted():
    text = "Palliative radiotherapy 2 weeks prior to the first dose"
    record = Criterion("exclusion", "washout_radiotherapy_days", "<", 2, "weeks", text)
    ok, reasons = verify(record, text, "exclusion")
    assert not ok and "inferred" in reasons[0]


def test_comparator_after_the_number():
    """'aged 18 years or older' failed: the comparator was read after the unit,
    and the unit had already consumed 'years or older'."""
    text = "Age Range: Males or females aged 18 years or older."
    record = Criterion("inclusion", "age_years", ">=", 18, "years", "aged 18 years or older")
    assert verify(record, text, "inclusion")[0]


def test_unit_must_fit_the_variable():
    """A planted swap to 'serum creatinine >= 60 ml/min' passed: ml/min is a
    clearance, not a creatinine level."""
    text = "Adequate renal function: Serum creatinine ≤ 1.25 x ULN, or ≥ 60 ml/min."
    wrong = Criterion("inclusion", "serum_creatinine", ">=", 60, "ml/min", "≥ 60 ml/min")
    right = Criterion("inclusion", "creatinine_clearance", ">=", 60, "ml/min", "≥ 60 ml/min")
    assert not verify(wrong, text, "inclusion")[0]
    assert verify(right, text, "inclusion")[0]


def test_clearance_named_by_its_unit_is_not_blamed_on_a_neighbour():
    text = "Adequate renal function: Serum creatinine ≤ 1.25 x ULN, or ≥ 60 ml/min."
    record = Criterion("inclusion", "creatinine_clearance", ">=", 60, "ml/min", text)
    assert verify(record, text, "inclusion")[0]


def test_fragment_context_stays_in_its_sentence():
    """A fixed-width window reached the next sentence's 'previously' and let a
    planted swap to prior_lines through."""
    text = ("Measurable Disease: At least one measurable target lesion as per RECIST v1.1. "
            "Lesions previously treated with radiotherapy cannot be target lesions.")
    swapped = Criterion("inclusion", "prior_lines", "present", None, "",
                        "At least one measurable target lesion as per RECIST v1.1")
    assert not verify(swapped, text, "inclusion")[0]


def test_allowance_in_a_parenthesis_does_not_void_the_rule():
    text = ("Untreated brain or meningeal metastases (i.e., subjects with history of metastases are "
            "eligible provided they do not require ongoing steroid treatment)")
    record = Criterion("exclusion", "brain_metastases_active", "present", None, "", text)
    assert verify(record, text, "exclusion")[0]


def test_allowance_is_not_a_requirement():
    text = "Participants with treated brain metastases that are asymptomatic at screening are eligible"
    record = Criterion("exclusion", "brain_metastases_active", "present", None, "", text)
    ok, reasons = verify(record, text, "exclusion")
    assert not ok and "permits" in reasons[0]


def test_alternative_is_not_verified_as_a_requirement():
    text = "No evidence of brain metastases"
    record = Criterion("inclusion", "brain_metastases_active", "absent", None, "", text)
    assert verify(record, text, "inclusion")[0]
    ok, reasons = verify(record, text, "inclusion", context="alternatives")
    assert not ok and "alternatives" in reasons[0]


def test_alternative_on_the_same_line_is_flagged():
    text = ("Female participants of nonchildbearing potential must meet at least 1 of the following criteria: "
            "Age ≥ 60 years or age <60 years with absence of menstruation for at least 12 months")
    ok, reasons = verify(Criterion("inclusion", "age_years", ">=", 60, "years", "Age ≥ 60 years"), text, "inclusion")
    assert not ok and "alternatives" in reasons[0]


def test_requirement_before_the_alternatives_still_stands():
    text = ("A female participant is eligible to participate if she is not pregnant, not breastfeeding, and at "
            "least one of the following conditions applies:")
    record = Criterion("inclusion", "pregnant", "absent", None, "", "not pregnant")
    assert verify(record, text, "inclusion")[0]


def test_verifier_refuses_an_age_as_a_washout():
    text = "Age ≥18 years and suitable for lung cancer surgery"
    record = Criterion("inclusion", "washout_surgery_days", ">=", 18, "years", text)
    ok, reasons = verify(record, text, "inclusion")
    assert not ok and "is an age" in reasons[0]


def test_treatment_for_another_condition_is_flagged():
    text = "Active autoimmune disease that has required systemic treatment in the past 2 years"
    record = Criterion("exclusion", "washout_systemic_days", "<", 2, "years", text)
    assert not verify(record, text, "exclusion")[0]


# --- interpretation ------------------------------------------------------------------

def test_exclusion_negates_into_a_requirement():
    assert Criterion("exclusion", "washout_systemic_days", "<", 4, "weeks").inclusion_form() == (">=", 4)
    assert Criterion("exclusion", "age_years", ">=", 75, "years").inclusion_form() == ("<", 75)


def test_time_since_exception_is_read_as_the_requirement():
    """'Must be off corticosteroids for at least 14 days' under exclusion was
    negated into 'eligible only if steroids in the last 14 days', which ruled
    a patient who never took steroids out of 114 trials."""
    assert Criterion("exclusion", "washout_steroid_days", ">=", 14, "days").inclusion_form() == (">=", 14)
    assert Criterion("inclusion", "washout_steroid_days", "<", 14, "days").inclusion_form() == (">=", 14)


def test_recent_treatment_requirement_survives():
    """Consolidation trials do require recent treatment, so this one stays."""
    assert Criterion("inclusion", "washout_radiotherapy_days", "<", 3, "months").inclusion_form() == ("<", 3)


# --- matching ---------------------------------------------------------------------------

AS_OF = date(2026, 11, 7)
PROFILE = {
    "id": "t", "dob": "1964-03-14", "as_of": "2026-11-07",
    "facts": {"ecog": 1, "platelets": 92, "histology": ["nsclc", "non-squamous"],
              "egfr_mutation": False, "stage": ["IV", "metastatic"]},
    "events": {
        "systemic": [{"class": "chemotherapy", "setting": "metastatic", "last_dose": "2026-10-24"},
                     {"class": "immunotherapy", "setting": "metastatic", "last_dose": "2026-10-24"}],
        "radiotherapy": [{"intent": "palliative", "site": "rib", "end": "2026-10-20"}],
        "last_surgery": None, "last_steroid": None, "last_investigational": None,
        "last_live_vaccine": None, "last_cardiac_event": None, "other_malignancy": None},
}


def verified(*args, **kwargs) -> Criterion:
    record = Criterion(*args, **kwargs)
    record.verified = True
    return record


def test_washout_failure_gets_a_date():
    outcome = evaluate(verified("exclusion", "washout_systemic_days", "<", 28, "days"), PROFILE, AS_OF)
    assert (outcome.result, outcome.kind, outcome.resolves_on) == ("fail", "timed", date(2026, 11, 21))


def test_minimum_age_resolves_on_a_birthday():
    outcome = evaluate(verified("inclusion", "age_years", ">=", 65, "years"), PROFILE, AS_OF)
    assert (outcome.kind, outcome.resolves_on) == ("timed", date(2029, 3, 14))


def test_maximum_age_never_resolves():
    outcome = evaluate(verified("inclusion", "age_years", "<=", 60, "years"), PROFILE, AS_OF)
    assert (outcome.result, outcome.kind, outcome.resolves_on) == ("fail", "fixed", None)


def test_lab_gap_is_mutable_with_a_distance():
    outcome = evaluate(verified("inclusion", "platelets", ">=", 100, "10^9/L"), PROFILE, AS_OF)
    assert outcome.kind == "mutable" and outcome.resolves_on is None
    assert outcome.distance == pytest.approx(8 / 75)


def test_unverified_criterion_is_unknown_not_a_failure():
    record = Criterion("inclusion", "platelets", ">=", 500, "10^9/L")
    record.verified, record.verify_reasons = False, ["test"]
    assert evaluate(record, PROFILE, AS_OF).result == "unknown"


def test_never_happened_passes_a_washout():
    assert evaluate(verified("exclusion", "washout_steroid_days", "<", 14, "days"), PROFILE, AS_OF).result == "pass"


@pytest.mark.parametrize("qualifier,applies", [
    (["targeted"], False), (["immunotherapy"], True), (["adjuvant"], False), (["cell_therapy"], False),
])
def test_systemic_washout_applies_only_to_matching_therapy(qualifier, applies):
    record = verified("exclusion", "washout_systemic_days", "<", 28, "days", qualifier=qualifier)
    assert (evaluate(record, PROFILE, AS_OF).result == "fail") == applies


@pytest.mark.parametrize("qualifier,applies", [(["radical"], False), (["palliative"], True), (["site:brain"], False),
                                               (["site:thorax"], False), (["site:thorax", "radical"], False)])
def test_radiotherapy_washout_applies_by_intent_and_site(qualifier, applies):
    record = verified("exclusion", "washout_radiotherapy_days", "<", 28, "days", qualifier=qualifier)
    assert (evaluate(record, PROFILE, AS_OF).result == "fail") == applies


def test_recent_treatment_of_a_kind_never_had_is_a_fixed_failure():
    """An inclusion requiring osimertinib in the last 10 weeks passed a patient
    who never had targeted therapy, because 'does not apply' was read as a pass."""
    record = verified("inclusion", "washout_systemic_days", "<=", 10, "weeks", qualifier=["targeted"])
    outcome = evaluate(record, PROFILE, AS_OF)
    assert (outcome.result, outcome.kind) == ("fail", "fixed")


def test_trial_status_and_calendar():
    trial = match_trial("NCT1", "t", [verified("exclusion", "washout_systemic_days", "<", 28, "days"),
                                      verified("inclusion", "ecog", "<=", 1, "score")], PROFILE, AS_OF)
    assert trial.status == "eligible_on" and trial.eligible_on == date(2026, 11, 21)
    assert build_calendar([trial])[0]["date"] == "2026-11-21"


def test_fixed_failure_outranks_everything():
    trial = match_trial("NCT2", "t", [verified("inclusion", "egfr_mutation", "present", None, "")], PROFILE, AS_OF)
    assert trial.status == "ineligible"


# --- the model path, without a key ---------------------------------------------------------

def test_model_output_is_schema_validated():
    lines = [Line("NCT0", 3, "inclusion", "Age >= 18 years")]
    rejected = []
    out = parse_model_output(
        '[{"line": 3, "polarity": "inclusion", "variable": "age_years", "operator": ">=", "value": 18,'
        ' "unit": "years", "raw": "Age >= 18 years", "confidence": 0.9},'
        ' {"line": 3, "polarity": "inclusion", "variable": "favourite_colour", "operator": ">=", "value": 1,'
        ' "unit": "", "raw": "x", "confidence": 0.5},'
        ' {"line": 99, "polarity": "inclusion", "variable": "ecog", "operator": "<=", "value": 1,'
        ' "unit": "", "raw": "ECOG", "confidence": 0.5}]', lines, rejected)
    assert [r.variable for r in out] == ["age_years"]
    assert len(rejected) == 2


def test_validate_requires_raw_and_a_numeric_comparison():
    problems = validate({"polarity": "inclusion", "variable": "ecog", "operator": "<=", "value": "one", "raw": ""})
    assert any("numeric" in p for p in problems) and any("raw" in p for p in problems)


class _Block:
    def __init__(self, kind, text=""):
        self.type, self.text = kind, text


class _Response:
    def __init__(self, stop, *blocks):
        self.stop_reason, self.content = stop, list(blocks)


@pytest.mark.parametrize("response", [_Response("max_tokens", _Block("thinking")), _Response("refusal"),
                                      _Response("end_turn", _Block("thinking"))])
def test_truncated_model_output_is_never_used(response):
    with pytest.raises(RuntimeError):
        response_text(response)


# --- found by the second independent audit -----------------------------------
# Fifty trial verdicts on the build before these fixes; each test names the miss.

def test_stage_after_an_edition_note():
    """NCT07584239: "stage (9th edition: IB-IIIB)" was not read, and a stage IV
    patient stayed open to a trial for resectable disease."""
    text = "Diagnosed with: potentially resectable non small cell lung cancer (NSCLC) stage (9th edition: IB-IIIB)"
    record = one(text, "stage")
    assert record.value == ["IB", "II", "IIA", "IIB", "III", "IIIA", "IIIB"]
    assert verify(record, text, "inclusion")[0]


@pytest.mark.parametrize("text,stages", [
    ("Clinical Stage 1 Non-Small Cell Lung Cancer (NSCLC)", ["I"]),
    ("Non-tumor patients with stage Ⅱ, ⅢA, ⅢB (N2) non-small cell lung cancer diagnosed by pathology", ["II", "IIIA", "IIIB"]),
])
def test_stage_in_arabic_or_unicode_numerals(text, stages):
    """NCT03953144 and NCT07034326: "Stage 1" and "stage Ⅱ, ⅢA" were missed."""
    record = one(text, "stage")
    assert record.value == stages
    assert verify(record, text, "inclusion")[0]


def test_garbled_comparator():
    """NCT05010109: "KPS >/ = 70" was read as no rule at all."""
    record = one("Karnofsky performance status KPS >/ = 70", "karnofsky")
    assert (record.operator, record.value) == (">=", 70)


def test_prior_therapy_for_stage_iv_disease():
    """NCT05864794: "Prior/concomitant therapy for stage IV disease" under
    exclusion was missed, leaving an already-treated patient open."""
    text = "Prior/concomitant therapy for stage IV disease."
    record = one(text, "prior_lines", "exclusion")
    assert (record.operator, record.value) == (">=", 1)
    assert verify(record, text, "exclusion")[0]


def test_must_not_have_received_under_exclusion():
    """NCT05570825: "must not have received prior ... immunotherapy" under an
    exclusion heading excludes those who have; it was read the other way."""
    text = "Participants must not have received prior chemotherapy or immune checkpoint inhibitor for metastatic NSCLC"
    record = one(text, "prior_immunotherapy", "exclusion")
    assert record.operator == "present"


def test_washout_sentence_is_not_a_lifetime_rule():
    """NCT05208762: "an anti-PD-L1 agent within 5 half-lives" became a
    permanent prior-immunotherapy exclusion, and "5 half-lives" a PD-L1 limit."""
    text = "Treatment with an anti-PD-L1 agent within 5 half-lives of the first dose"
    assert not [r for r in records(text, "exclusion") if r.variable == "prior_immunotherapy"]
    tps = Criterion("exclusion", "pd_l1_tps", "<", 5, "%", text)
    assert not verify(tps, text, "exclusion")[0]


@pytest.mark.parametrize("text,rule,half_lives", [
    ("Checkpoint inhibitors within the shorter of 5 half-lives or 4 weeks prior to the first dose", "shorter", 5),
    ("The interval from prior antitumor treatment should be at least 4 weeks or 5 half-lives, whichever longer", "longer", 5),
])
def test_half_life_windows_on_either_side(text, rule, half_lives):
    """NCT07348211 and NCT06931626: the half-life alternative before the
    duration, and "whichever longer" without "is", were both missed."""
    section = "exclusion" if text.startswith("Checkpoint") else "inclusion"
    record = [r for r in records(text, section) if r.variable == "washout_systemic_days"][0]
    assert (record.half_lives, record.half_life_rule) == (half_lives, rule)
    assert verify(record, text, section)[0]


def test_cohort_label_line_is_refused():
    """NCT07793500: "Cohort 1: ... failed prior platinum" ruled a patient out of
    a trial whose escalation phase does not ask it."""
    text = "Cohort 1: Subjects with advanced NSCLC who have failed prior immunotherapy and/or platinum-based chemotherapy"
    record = Criterion("inclusion", "prior_platinum", "present", None, "", text)
    ok, reasons = verify(record, text, "inclusion")
    assert not ok and any("cohort or part" in r for r in reasons)


def test_small_cell_trial_is_read_as_such():
    """NCT06931626: a small-cell trial had no histology rule, and was dated for
    a patient with non-small-cell cancer."""
    text = "Histologically confirmed extensive-stage Small Cell Lung Cancer (SCLC); must have failed prior therapy"
    record = one(text, "histology")
    assert (record.operator, record.value) == ("in", ["sclc"])
    assert not [r for r in records("Histologically transformed SCLC, i.e. tumors initially diagnosed as "
                                   "Non-Small Cell Lung Cancer (NSCLC)", "exclusion") if r.variable == "histology"]


def test_palliative_window_is_an_exception_to_the_general_one():
    """NCT07207395: "Radiotherapy within 2 weeks (palliative radiation ...
    within 7 days)" held a patient a week after her palliative course cleared."""
    text = ("Radiotherapy within 2 weeks prior to start of study drug treatment (palliative radiation or "
            "stereotactic radiosurgery within 7 days prior to start of study treatment).")
    found = {(r.value, r.unit, tuple(r.qualifier or ())) for r in records(text, "exclusion")
             if r.variable == "washout_radiotherapy_days"}
    assert (2, "weeks", ("radical",)) in found and (7, "days", ("palliative",)) in found
    general = verified("exclusion", "washout_radiotherapy_days", "<", 2, "weeks", qualifier=["radical"])
    assert evaluate(general, PROFILE, AS_OF).result == "pass"     # her course was palliative


# --- section headings ----------------------------------------------------------

@pytest.mark.parametrize("heading", [
    "Select Exclusion Criteria:", "4.2 Exclusion Criteria", "Major Exclusion Criteria:",
    "Core Exclusion Criteria (Radiation Phase)", "Parts A, B, C and D Exclusion Criteria:",
    "The main exclusion criteria include but are not limited to the following:",
    "Participants are excluded from the study if any of the following criteria apply:",
    "Randomized Pilot Exclusion",
])
def test_prefixed_exclusion_headings(heading):
    """48 trials head their exclusions this way, and every exclusion under
    them was read as an inclusion requirement: "Major surgery within 4 weeks"
    demanded recent surgery."""
    lines = split("NCT0", f"Inclusion Criteria:\n* Age >= 18 years\n{heading}\n* Major surgery within 4 weeks")
    assert {l.text: l.section for l in lines}["Major surgery within 4 weeks"] == "exclusion"


def test_heading_run_into_its_first_criterion():
    lines = split("NCT0", "Inclusion Criteria:\n* Age >= 18 years\n"
                          "Exclusion criteria Subjects meeting any of the following will be excluded\n* Pregnant")
    assert {l.text: l.section for l in lines}["Pregnant"] == "exclusion"


def test_protocol_note_is_not_a_heading():
    lines = split("NCT0", "Inclusion Criteria:\n* Age >= 18 years\n"
                          "* Other protocol defined exclusion criteria could apply\n* ECOG 0-1")
    assert {l.text: l.section for l in lines}["ECOG 0-1"] == "inclusion"


@pytest.mark.parametrize("heading,scope", [
    ("Module 2 specific inclusion criteria:", "part"), ("Cohort 2a and b Only: Exclusion Criteria:", "part"),
    ("Caregiver inclusion criteria:", "other"),
    ("Key Inclusion Criteria (applicable to all participants and all parts unless otherwise specified):", ""),
    ("Inclusion criteria for screening part 1", ""),
])
def test_headings_for_some_participants_only(heading, scope):
    lines = split("NCT0", f"{heading}\n* ECOG 0-1")
    assert lines[0].context == scope
    if scope:
        record = Criterion("inclusion", "ecog", "<=", 1, "score", "ECOG 0-1")
        assert not verify(record, "ECOG 0-1", "inclusion", scope)[0]


# --- which way a waiting period runs --------------------------------------------

@pytest.mark.parametrize("text,variable", [
    ("No live vaccine within 30 days prior to registration", "washout_live_vaccine_days"),
    ("Participants must not have received any prior systemic therapy (systemic chemotherapy, immunotherapy or "
     "investigational drug) within 21 days prior to randomization", "washout_systemic_days"),
    ("The patient has not received any other anti-cancer treatment within four weeks.", "washout_systemic_days"),
])
def test_negated_window_is_a_waiting_period(text, variable):
    """Read by "within" alone, each of these demanded recent treatment and
    ruled out a patient who had none."""
    record = [r for r in records(text) if r.variable == variable][0]
    assert record.operator == ">=" and record.inclusion_form()[0] == ">="
    assert verify(record, text, "inclusion")[0]
    inverted = Criterion("inclusion", variable, "<", record.value, record.unit, record.raw)
    assert not verify(inverted, text, "inclusion")[0]


def test_within_at_least_is_a_within_window():
    text = "Systemic therapy within at least 2 weeks or 3 half-lives, whichever is shorter, prior to enrollment"
    record = one(text, "washout_systemic_days", "exclusion")
    assert (record.operator, record.half_lives, record.half_life_rule) == ("<", 3, "shorter")
    assert verify(record, text, "exclusion")[0]


@pytest.mark.parametrize("text,value,unit,why", [
    ("Pre Treatment biopsy or archive tissue within 6 months without intervening treatment", 6, "months", "specimen"),
    ("Or within 12 weeks after last dose of anti-PD-1/PD-L1 blocking antibody", 12, "weeks", "alternatives"),
    ("If chemotherapy has been given previously, the maximum interval between the last day of chemotherapy and "
     "the start of RT <10 weeks.", 10, "weeks", "only if"),
    ("Patients who received SRS within 4 weeks prior to registration are eligible provided they are "
     "neurologically stable", 4, "weeks", "permits"),
    ("Received 4 cycles of chemotherapy concurrent with radiotherapy, which must be completed within 1 to 42 days "
     "prior to enrolment", 1, "days", "range"),
])
def test_doubtful_recency_requirements_are_refused(text, value, unit, why):
    """Records demanding recent treatment rule out everyone treated longer ago
    and everyone never treated; most sentences that produced one meant
    something else."""
    record = Criterion("inclusion", "washout_systemic_days", "<", value, unit, text)
    ok, reasons = verify(record, text, "inclusion")
    assert not ok and any(why in r for r in reasons), reasons


def test_adjuvant_timing_still_demands_recent_surgery():
    text = "Surgery for lung cancer must be completed ≤ 60 days prior to study treatment"
    record = one(text, "washout_surgery_days")
    assert record.inclusion_form() == ("<=", 60)
    assert verify(record, text, "inclusion")[0]


# --- found by the third independent audit ------------------------------------

def test_year_windows_count_calendar_years():
    """Three dates came out two days early: "within the last 5 years" was 1,825
    days, and the five years from 20 March 2023 cross two leap days."""
    profile = dict(PROFILE, events=dict(PROFILE["events"], other_malignancy="2023-03-20"))
    record = verified("exclusion", "days_since_other_malignancy", "<", 5, "years")
    assert evaluate(record, profile, AS_OF).resolves_on == date(2028, 3, 20)
    record = verified("exclusion", "days_since_other_malignancy", "<=", 5, "years")
    assert evaluate(record, profile, AS_OF).resolves_on == date(2028, 3, 21)


@pytest.mark.parametrize("text,section,operator,values", [
    ("Histologically or cytologically confirmed, unresectable locally advanced (stage III) non-small cell lung cancer "
     "(adenocarcinoma or squamous cell carcinoma)", "inclusion", "in", ["adenocarcinoma", "squamous"]),
    ("However, all primary non-small cell lung cancers otherwise of following types are eligible: squamous cell "
     "carcinoma, adenocarcinoma, large cell carcinoma, or non-small cell carcinoma not otherwise specified. "
     "Histological confirmation is required.", "inclusion", "in", ["nsclc"]),
    ("Histologically confirmed: the tumors are not predominantly non-squamous or squamous NSCLC", "exclusion",
     "not in", ["non-squamous", "squamous"]),
])
def test_every_histology_in_the_list_is_kept(text, section, operator, values):
    """NCT07150663 and NCT03706027: the first subtype in the table was kept
    and the rest dropped, which ruled out two patients with adenocarcinoma."""
    record = one(text, "histology", section)
    assert (record.operator, record.value) == (operator, values)


@pytest.mark.parametrize("text", [
    "Subjects with non-squamous NSCLC must have documented negative test results for EGFR and ALK alterations",
    "Diagnosed with adenosquamous carcinoma of the lung, histologically confirmed",
])
def test_no_squamous_rule_from_a_subgroup_or_inside_a_word(text):
    found = [r for r in records(text, "exclusion") if r.variable == "histology"]
    assert not any("squamous" in r.value for r in found)


def test_treatment_naive_as_one_alternative():
    """NCT05379985: "Treatment naive or have received prior standard therapy"
    was read as first-line only."""
    text = "Treatment naive or have received prior standard therapy appropriate for tumor type and stage"
    assert not [r for r in records(text) if r.variable == "prior_lines"]
    record = Criterion("inclusion", "prior_lines", "==", 0, "lines", "Treatment naive")
    assert not verify(record, text, "inclusion")[0]


def test_rule_for_named_parts_is_refused():
    """NCT04686305: a prior-immunotherapy exclusion for Parts 3, 4 and 5 ruled
    a patient out of Part 1, which does not ask it."""
    text = ("Part 3, Part 4 and Part 5 patients must not have had prior exposure to anti-PD-1, anti-PD-L1 or "
            "any other experimental immunotherapy in any setting.")
    record = Criterion("exclusion", "prior_immunotherapy", "present", None, "", text)
    ok, reasons = verify(record, text, "exclusion")
    assert not ok and any("cohort or part" in r for r in reasons)


def test_any_other_therapy_leaves_out_what_has_its_own_rule():
    """NCT06567015: "EGFR-targeted TKI within 7 days" and "Any other systemic
    anticancer therapy within 28 days": the second held a patient on
    osimertinib a week past the first."""
    from core.extract import except_named
    specific = verified("exclusion", "washout_systemic_days", "<", 7, "days",
                        "EGFR-targeted TKI within 7 days", qualifier=["specific:EGFR"])
    general = verified("exclusion", "washout_systemic_days", "<", 28, "days",
                       "Any other systemic anticancer therapy within 28 days")
    except_named([specific, general])
    assert general.qualifier == ["except:specific:EGFR"]
    osimertinib = dict(PROFILE, events=dict(PROFILE["events"], systemic=[
        {"class": "targeted", "agent": "osimertinib", "targets": ["EGFR"], "last_dose": "2026-11-02"}]))
    assert evaluate(general, osimertinib, AS_OF).result == "pass"
    assert evaluate(general, PROFILE, AS_OF).result == "fail"           # chemotherapy is still covered


@pytest.mark.parametrize("text", [
    "Patients who have received prior neo-adjuvant, adjuvant chemotherapy, radiotherapy, or chemo-radiotherapy with "
    "curative intent for non-metastatic disease less than 6 months before enrollment",
    "Anti-cancer therapy including chemotherapy, radiation therapy, or any investigational therapy within 28 days "
    "prior to the first dose. Palliative radiation therapy for bone, skin or symptomatic metastases with 10 fractions "
    "or less is not subject to a washout period.",
])
def test_radiotherapy_rule_that_does_not_cover_palliative_courses(text):
    """NCT06917573 and NCT07241039: a curative-intent rule and a rule that
    exempts palliative courses both held patients whose only radiotherapy was
    palliative."""
    found = [r for r in records(text, "exclusion") if r.variable == "washout_radiotherapy_days"]
    assert found and all(r.qualifier == ["radical"] for r in found)


def test_long_half_life_drugs_are_antibodies():
    """NCT06955988: "anti-tumor drugs with long half-life, such as immune
    checkpoint inhibitors, within 4 weeks" was applied to osimertinib."""
    text = ("Have received any systemic anti-tumor treatment within 2 weeks before the first administration; Or "
            "receiving anti-tumor drugs with long half-life, such as immune checkpoint inhibitors, within 4 weeks "
            "before the first administration")
    four = [r for r in records(text, "exclusion") if r.variable == "washout_systemic_days" and r.value == 4][0]
    assert "antibody" in four.qualifier


@pytest.mark.parametrize("text,section,operator", [
    ("At stage II-IIIA (TNM Staging, Version 8) as identified by chest CT, PET-CT or/and EBUS", "inclusion", "in"),
    ("No systemic metastasis (confirmed by head MRI, whole body bone scan, PET-CT, liver and adrenal CT, etc.)",
     "inclusion", "not in"),
    ("Patients with clinical stage T1N0M0 surgically resectable", "inclusion", "not in"),
    ("Presence of distant metastases", "exclusion", "in"),
])
def test_stage_without_a_stage_iv_word(text, section, operator):
    """NCT06755684 and NCT06634979: early-stage trials that say "no systemic
    metastasis" or "T1N0M0" stayed open to patients with stage IV disease."""
    record = one(text, "stage", section)
    assert record.operator == operator
    assert verify(record, text, section)[0]


@pytest.mark.parametrize("text,section,operator,value", [
    ("No prior systemic anti-tumor therapy for the studied disease.", "inclusion", "==", 0),
    ("No prior treatment with systemic therapy for advanced NSCLC, including TCM treatments;", "inclusion", "==", 0),
    ("The patient has undergone any systemic anti-cancer treatment for NSCLC, including cytotoxic drug treatment",
     "exclusion", ">=", 1),
])
def test_first_line_wording(text, section, operator, value):
    record = one(text, "prior_lines", section)
    assert (record.operator, record.value) == (operator, value)
    assert verify(record, text, section)[0]


def test_no_prior_adjuvant_therapy_is_not_first_line_only():
    assert not [r for r in records("No prior neoadjuvant or adjuvant therapy for current lung cancer diagnosis")
                if r.variable == "prior_lines"]


@pytest.mark.parametrize("text,values", [
    ("Histologically confirmed unresectable locally advanced (stage III) non-small cell lung cancer", ["III"]),
    ("Subjects with locally advanced/metastatic solid tumors confirmed by histology", ["locally advanced", "metastatic"]),
    ("Histologically confirmed stage IIIB or IV or recurrent NSCLC", ["IIIB", "IV", "recurrent"]),
])
def test_stage_words_qualify_a_stage_or_stand_alone(text, values):
    """NCT07150663 and NCT07164885: "unresectable" beside "stage III" let a
    patient with unresectable stage IV disease through. Without a stage
    number, the words are the requirement."""
    assert one(text, "stage").value == values


# --- found while checking the registry's own fields, December 2026 ------------

@pytest.mark.parametrize("text", [
    "Women ≥50 years of age would be considered postmenopausal if they have been amenorrheic for 12 months or more "
    "following cessation of all exogenous hormonal treatments",
    "Not of childbearing potential: premenarchal; postmenopausal (>45 years of age with amenorrhea for at least 12 "
    "months)",
])
def test_an_age_that_defines_menopause_is_not_an_age_limit(text):
    """NCT04933903 repeats this note under its exclusion heading, which shut out
    everyone over 50."""
    assert not [r for r in records(text, "exclusion") if r.variable == "age_years"]
    record = Criterion("exclusion", "age_years", ">=", 50, "years", "Women ≥50 years of age would be considered postmenopausal")
    ok, reasons = verify(record, "Women ≥50 years of age would be considered postmenopausal", "exclusion")
    assert not ok and "menopause" in reasons[0]


def test_an_age_limit_beside_a_pregnancy_rule_is_kept():
    record = one("Male or non-pregnant, non-breastfeeding female, age 18 years or older at the date of consent.", "age_years")
    assert (record.operator, record.value) == (">=", 18)


# --- the registry's own fields --------------------------------------------------

def _form(**fields) -> dict:
    return {"min_age": "", "max_age": "", "sex": "ALL", **fields}


def test_the_registry_form_sets_an_age_limit():
    """30 trials were open to a 76-year-old whose form says she is too old."""
    limit, = form_records(_form(max_age="75 Years"), [])
    assert (limit.operator, limit.value, limit.source, limit.verified) == ("<=", 75, "registry", True)
    outcome = evaluate(limit, {"dob": "1950-05-21"}, AS_OF)
    assert (outcome.result, outcome.kind) == ("fail", "fixed")


def test_a_limit_in_the_trials_own_sentence_wins_over_the_form():
    """NCT06037733: the text allows up to 80, the form says 75."""
    stated = verified("inclusion", "age_years", "<=", 80, "years", "aged 18 to 80")
    assert [r.raw for r in form_records(_form(min_age="18 Years", max_age="75 Years"), [stated])] == ["Minimum age: 18 Years"]


def test_a_trial_for_one_sex():
    record, = form_records(_form(sex="MALE"), [])
    assert evaluate(record, {"sex": "female"}, AS_OF).result == "fail"
    assert evaluate(record, {"sex": "male"}, AS_OF).result == "pass"


def test_limits_in_months_and_empty_fields_say_nothing():
    assert form_records(_form(min_age="18 Minutes", max_age="6 Months"), []) == []


# --- who a trial is for: mutations, an operation, the title ----------------------

@pytest.mark.parametrize("text,section,variable,operator", [
    ("Pathologically documented, locally advanced or metastatic solid tumor with a KRAS G12D-mutation", "inclusion",
     "ras_mutation", "present"),
    ("Histologically or pathologically confirmed solid tumors with RAS mutation via molecular tests.", "inclusion",
     "ras_mutation", "present"),
    ("KRAS mutation positive.", "inclusion", "ras_mutation", "present"),
    ("Metastatic non-squamous NSCLC without actionable genomic alterations (AGA)", "inclusion", "driver_mutation", "absent"),
    ("Driver gene mutation negative", "inclusion", "driver_mutation", "absent"),
    ("Known actionable genomic alterations.", "exclusion", "driver_mutation", "present"),
    ("Must have an actionable driver mutation for which a front-line TKI is available.", "inclusion", "driver_mutation", "present"),
    ("Histologically or cytologically confirmed metastatic EGFR mutant NSCLC.", "inclusion", "egfr_mutation", "present"),
    ("Patient scheduled to undergo lung resection for the treatment of bronchial cancer", "inclusion",
     "lung_surgery_planned", "present"),
    ("Confirmed primary non-small cell lung cancer (NSCLC), scheduled for elective curative-intent lobectomy", "inclusion",
     "lung_surgery_planned", "present"),
])
def test_requirements_the_schema_could_not_hold(text, section, variable, operator):
    """Each kept a trial open to a patient it is plainly not for. The README had
    listed them as things the schema cannot hold."""
    record = one(text, variable, section)
    assert record.operator == operator
    assert verify(record, text, section)[0]


@pytest.mark.parametrize("text,section,variable", [
    ("Patients with actionable genomic alterations must have received targeted therapy", "inclusion", "driver_mutation"),
    ("Participants either may have actionable genetic alterations (AGAs) or no AGAs.", "inclusion", "driver_mutation"),
    ("No other known actionable genomic alterations, such as ROS1, NTRK, BRAF", "inclusion", "driver_mutation"),
    ("Presence of another known driver oncogene alteration", "exclusion", "driver_mutation"),
    ("Prior treatment with a KRAS inhibitor.", "exclusion", "ras_mutation"),
    ("For RAS wild-type patients, an anti-EGFR monoclonal antibody must have been given", "inclusion", "ras_mutation"),
    ("Patients with actionable mutations including EGFR, ALK, KRAS mutation or BRAF must have progressed", "inclusion", "ras_mutation"),
    ("Stage IIIB/C or IV NSCLC not amenable to curative surgery", "inclusion", "lung_surgery_planned"),
])
def test_naming_a_mutation_is_not_asking_for_one(text, section, variable):
    kept = [r for r in records(text, section) if r.variable == variable and verify(r, text, section)[0]]
    assert kept == []


def test_a_trial_that_takes_both_groups_asks_for_neither():
    """NCT07660055 has one line for patients without such a mutation and another
    for patients with one."""
    text = ("Inclusion Criteria:\n* Advanced NSCLC without actionable genetic alterations (AGAs)\n"
            "* Advanced NSCLC with AGAs who have received prior treatment")
    found = [r for line in split("NCT0", text) for r in extract_line(line)]
    record, = [r for r in verify_trial("NCT0", text, found) if r.variable == "driver_mutation"]
    assert record.verified is False and "another line" in record.verify_reasons[0]


@pytest.mark.parametrize("title,expected", [
    ("Pembrolizumab as First Line Treatment for Patients With Metastatic NSCLC", {("prior_lines", "==")}),
    ("Neoadjuvant Osimertinib + Chemotherapy for EGFR-mutant Stage III NSCLC", {("stage", "not in"), ("egfr_mutation", "present")}),
    ("Hybrid Prehabilitation Before Thoracic Surgery", {("stage", "not in")}),
    ("A Study of RMC-9805 in Participants With KRAS G12D-Mutant Solid Tumors", {("ras_mutation", "present")}),
    ("Elironrasib in Participants With Advanced KRAS G12C Mutant Solid Tumors", {("kras_g12c", "present")}),
    # and what must not be read out of a title
    ("ICI Rechallenge for Advanced NSCLC With Long-Term Response to First-Line ICI", set()),
    ("EGFR-mutant Metastatic NSCLC After First-line Third-generation EGFR-TKIs", {("egfr_mutation", "present")}),
    ("Osimertinib in Patients Who Had Distant Recurrence After Adjuvant Osimertinib", set()),
    ("A Drug for Unresectable, Locally Advanced or Metastatic NSCLC", set()),
    ("Olanzapine for Advanced EGFR-negative NSCLC", set()),
    ("Patients With NTRK or ROS1 Fusion Positive Solid Tumors", set()),
    ("Radiosurgery Combined With Anlotinib for Brain Metastases From NSCLC", {("brain_metastases", "present")}),
    ("Reducing the Incidence of Symptomatic Brain Metastases With MRI Surveillance", set()),
    ("A Phase I Study of LM103 in Advanced Solid Tumors", set()),
])
def test_what_a_title_says(title, expected):
    found = title_records(title)
    assert {(r.variable, r.operator) for r in found} == expected
    assert all(verify_title(r, title)[0] for r in found)


def test_the_second_reading_doubts_a_wrong_title_record():
    title = "ICI Rechallenge for Advanced NSCLC With Long-Term Response to First-Line ICI"
    wrong = Criterion("inclusion", "prior_lines", "==", 0, "lines", title)
    ok, reasons = verify_title(wrong, title)
    assert not ok and "speak against it" in reasons[0]


def test_an_age_the_sentence_permits_is_not_required():
    """NCT05361174: "over 70 ... may be allowed" had become a 71st birthday to wait for."""
    text = "Participants who are >70 years of age may be allowed to enroll after discussion with the medical monitor"
    record = one(text, "age_years")
    ok, reasons = verify(record, text, "inclusion")
    assert not ok and "permits an age" in reasons[0]


def test_a_rule_marked_for_one_phase_only():
    text = "(Phase 1b only) Participants who were previously exposed to atezolizumab"
    record = Criterion("inclusion", "prior_immunotherapy", "present", None, "", text)
    assert "cohort or part" in verify(record, text, "inclusion")[1][0]


# --- found by reading every timing sentence behind a date, December 2026 --------

@pytest.mark.parametrize("text", [
    "Having a history of alcoholism, drug addiction or drug abuse within 1 year before screening.",
    "Patients taking ketoconazole who have not completed their last dose at least 2 weeks before starting fingolimod.",
    "Received treatment with known substrates of organic anion transporting peptide or BCRP within 14 days before the first dose",
])
def test_other_drugs_are_not_cancer_treatment(text):
    """NCT06773507 gave a patient a date in October 2027 because of the word
    "drug" in "drug addiction"."""
    kept = [r for r in records(text, "exclusion") if r.variable == "washout_systemic_days"]
    assert kept == []


@pytest.mark.parametrize("text,refused", [
    ("Major surgery of the GI tract, with the exception of appendectomy, in the past five years", True),
    ("Major surgery within 4 weeks prior to the first dose", False),
])
def test_an_operation_on_one_organ_is_not_any_operation(text, refused):
    record = one(text, "washout_surgery_days", "exclusion")
    ok, reasons = verify(record, text, "exclusion")
    assert ok != refused
    assert not refused or "one organ" in reasons[0]


def test_a_wait_after_treating_meningeal_metastases_is_for_those_who_had_them():
    text = ("Cerebral or meningeal metastases with clinical symptoms. The below patients were allowed to be included: those who "
            "were asymptomatic, stable, and finished radiotherapy at least 1 month before")
    record = Criterion("exclusion", "washout_radiotherapy_days", ">=", 1, "months", text)
    ok, reasons = verify(record, text, "exclusion")
    assert not ok and any("brain metastases" in r for r in reasons)


# --- found by the blind audit of December 2026 -----------------------------------

@pytest.mark.parametrize("text,rule", [
    ("Receipt of systemic anticancer therapy within 2 weeks prior to first dose (or 4 weeks for long half-life biologics), or "
     "within 5 half-lives, whichever is shorter.", "shorter"),
    ("Receipt of systemic anti-tumor therapy within 4 weeks (or 5 half-lives of the drug, whichever is longer) prior to the "
     "first dose.", "longer"),
])
def test_half_lives_after_or_inside_a_bracket(text, rule):
    """NCT07339176 gave a patient on osimertinib a date four days late."""
    record = [r for r in records(text, "exclusion") if r.variable == "washout_systemic_days"][0]
    assert (record.half_lives, record.half_life_rule) == (5, rule)


def test_an_adjuvant_rule_with_a_second_adjective():
    """NCT07483112: "adjuvant or additive" treatment is not treatment for metastatic disease."""
    text = "Adjuvant or additive systemic ICB treatment within 6 months prior to inclusion"
    assert one(text, "washout_systemic_days", "exclusion").qualifier == ["adjuvant"]


def test_a_list_of_genes_with_the_word_at_its_end():
    """NCT06107608: "mutations" stands 100 characters after "EGFR"."""
    text = "Epidermal growth factor receptor (EGFR), anaplastic lymphoma kinase (ALK) and c-ros oncogene (ROS1) mutations."
    found = {r.variable for r in records(text, "exclusion")}
    assert {"egfr_mutation", "alk_fusion", "ros1_fusion"} <= found


def test_distant_metastases_with_a_word_in_brackets():
    """NCT04375904 and NCT07777614: radiotherapy trials for a cancer that has not spread."""
    text = "Evidence of regional (nodal) or distant metastases or metastatic pleural effusion for patients with primary NSCLC"
    record = one(text, "stage", "exclusion")
    assert record.operator == "in" and verify(record, text, "exclusion")[0]


@pytest.mark.parametrize("text", [
    "At least one untreated brain metastasis \u2265 5mm",
    "At least one brain metastasis measuring \u2265 1.0 cm in diameter",
])
def test_a_trial_for_people_with_brain_metastases(text):
    """NCT06401824 was given a date for a patient who has none."""
    record = one(text, "brain_metastases")
    assert record.operator == "present" and verify(record, text, "inclusion")[0]


@pytest.mark.parametrize("text,asked", [
    ("Advanced solid tumors who have failed standard treatment, or have no standard therapy.", True),
    ("Metastatic NSCLC refractory to standard treatment.", True),
    ("Patients who have progressed on standard therapy or refuse standard therapy", False),
    ("Disease progression on or after first-line standard chemotherapy is allowed", False),
])
def test_failing_the_standard_means_having_had_treatment(text, asked):
    """NCT06515990 was dated for a patient who has had no treatment at all."""
    found = [r for r in records(text) if r.variable == "prior_lines" and (r.operator, r.value) == (">=", 1)
             and verify(r, text, "inclusion")[0]]
    assert bool(found) == asked


# --- what the second December audit found, and what else had the same cause ----------

def waits(text: str, section: str = "exclusion") -> list[tuple]:
    """The waiting periods and earlier treatments a line sets, once verified."""
    out = []
    for line in split("NCT00000000", f"{section.capitalize()} Criteria:\n\n* {text}"):
        for record in extract_line(line):
            if verify(record, line.text, line.section)[0]:
                out.append((record.variable, record.value, record.unit, record.qualifier))
    return out


def test_an_antibody_drug_conjugate_is_not_any_antibody():
    """Six weeks after such a drug had held back someone on pembrolizumab, which
    is an antibody and carries nothing."""
    found = waits("prior systemic therapy with nitrosoureas or antibody-drug conjugate therapy within 6 weeks")
    assert found == [("washout_systemic_days", 6, "weeks", ["specific:nitrosourea", "adc"])]
    both = waits("Monoclonal antibodies or ADCs within 4 weeks")
    assert both == [("washout_systemic_days", 4, "weeks", ["antibody", "adc"])]


def test_what_a_window_counts_from_can_stand_behind_it():
    text = "Minimum of 2 weeks since last radiotherapy, or minimum of 6 weeks since last systemic therapy with nitrosoureas"
    assert [w for w in waits(text, "inclusion") if w[0] == "washout_radiotherapy_days"] == [
        ("washout_radiotherapy_days", 2, "weeks", None)]


def test_a_drug_that_may_go_on_is_not_waited_for():
    line = Line("NCT1", 1, "exclusion", "Any anticancer drugs within 14 days prior to the first dose of study treatment with the "
                                        "exception of monotherapy osimertinib which may continue uninterrupted during screening")
    [record] = [r for r in extract_line(line) if r.variable == "washout_systemic_days"]
    assert record.qualifier == ["except:specific:osimertinib"]
    assert evaluate(record, load_profile("marcus"), date(2026, 11, 7)).result == "pass"      # his last drug was osimertinib


def test_another_study_is_another_study_whatever_it_tested():
    text = ("Participation in another clinical study with a cytotoxic, investigational product (IP), or other anticancer drug "
            "within 14 days of the first dose of study treatment")
    assert {w[0] for w in waits(text)} == {"washout_investigational_days"}


def test_fathering_a_child_is_not_a_washout():
    assert waits("Patient is a man who plans to father a child within 6 months after the last dose of paclitaxel") == []


def test_a_time_limit_makes_it_a_wait_and_not_a_never():
    text = "Prior immune checkpoint inhibitors (ICI) treatment received less than 6 months from the time of screening"
    assert waits(text) == [("washout_systemic_days", 6, "months", ["immunotherapy"])]


def test_a_rule_about_radiotherapy_is_not_one_about_drugs():
    text = ("Prior palliative radiotherapy within 14 days prior to Cycle 1 Day 1 or within 42 days prior to Cycle 1 Day 1 from "
            "definitive local control radiation (any dose greater than 50 Gy)")
    assert "washout_systemic_days" not in {w[0] for w in waits(text)}


def test_a_label_with_a_full_width_colon_is_a_label():
    text = "Phase Ib： patients with disease progression previously treated with platinum-containing chemotherapy"
    assert waits(text, "inclusion") == []
