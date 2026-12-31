#!/usr/bin/env python3
"""Build web/data.js, the data the page reads.

Runs the same pipeline as eval.py up to the verified rules and writes them for
every trial, with the three invented patients beside them. The matching itself
happens in the page (web/match.js), so that a visitor can move the day or
change the patient. tests/test_page.py holds that matcher to core/match.py.

    python build_web.py

The result is one JavaScript file, so web/index.html opens straight from disk
with no server.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from core.criteria import TITLE_LINE, split
from core.match import SIGMA, course_applies, course_half_life, demand
from core.pipeline import extract_and_verify, load_profile, load_studies, profiles, read_from_criteria
from core.schema import VARIABLES, Criterion
from eval import AUDITS, score_audit

ROOT = Path(__file__).resolve().parent
OPS = [">=", "<=", ">", "<", "==", "!=", "in", "not in", "present", "absent"]
ASKED = 10                          # the column of a rule's row that holds the threshold
SHOWN_FIRST = ("dana", "marcus", "helen")

LABEL = {
    "washout_systemic_days": "time since systemic therapy",
    "washout_radiotherapy_days": "time since radiotherapy",
    "washout_surgery_days": "time since major surgery",
    "washout_investigational_days": "time since an investigational agent",
    "washout_live_vaccine_days": "time since a live vaccine",
    "washout_steroid_days": "time since steroids",
    "days_since_cardiac_event": "time since a cardiac event",
    "days_since_other_malignancy": "time since another cancer",
    "age_years": "age", "ecog": "ECOG performance status", "karnofsky": "Karnofsky score",
    "life_expectancy_weeks": "life expectancy", "anc": "neutrophil count", "platelets": "platelet count",
    "hemoglobin": "haemoglobin", "creatinine_clearance": "creatinine clearance",
    "serum_creatinine": "serum creatinine", "bilirubin": "bilirubin", "ast_alt": "AST/ALT", "albumin": "albumin",
    "qtc_ms": "QTc interval", "lvef_percent": "ejection fraction",
    "brain_metastases_active": "active brain metastases", "pregnant": "pregnancy", "sex": "sex",
    "histology": "histology", "stage": "stage", "egfr_mutation": "EGFR mutation", "alk_fusion": "ALK fusion",
    "ros1_fusion": "ROS1 fusion", "kras_g12c": "KRAS G12C", "braf_v600e": "BRAF V600E",
    "met_exon14": "MET exon 14 skipping", "ret_fusion": "RET fusion", "her2_mutation": "HER2 mutation",
    "ntrk_fusion": "NTRK fusion", "ras_mutation": "KRAS or RAS mutation", "driver_mutation": "a driver mutation",
    "brain_metastases": "brain metastases", "lung_surgery_planned": "a planned lung operation", "pd_l1_tps": "PD-L1 score", "prior_lines": "prior lines of therapy",
    "prior_immunotherapy": "prior immunotherapy", "prior_platinum": "prior platinum chemotherapy",
    "prior_egfr_tki": "prior EGFR inhibitor", "prior_docetaxel": "prior docetaxel",
    "measurable_disease": "measurable disease", "interstitial_lung_disease": "interstitial lung disease",
    "autoimmune_disease": "autoimmune disease", "hiv": "HIV", "hepatitis_b": "hepatitis B",
    "hepatitis_c": "hepatitis C",
}


def _reason_kind(reason: str) -> str:
    """Group verifier reasons into a few kinds for the summary."""
    for pattern, kind in (
            (r"no patient could have|more than ten years", "a number no patient could have"),
            (r"as read it would", "a limit that is the wrong way round"),
            (r"men and women|raised creatinine|one of two limits|time limit on it", "a condition the rule could not hold"),
            (r"specimen or a test|two treatments|only one end|about radiotherapy|measured in urine|glycated|defines", "the number is about something else"),
            (r"inferred", "no comparison stated; the direction was guessed"),
            (r"alternatives", "one of several alternatives"),
            (r"exception", "an exception to another rule"),
            (r"brain metastases", "applies only to patients with brain metastases"),
            (r"is an age", "a number that is an age"),
            (r"not stated", "the number is not in the sentence"),
            (r"different measurement", "the number belongs to another measurement"),
            (r"units cannot", "the unit does not fit"),
            (r"sentence says", "the sentence states a different comparison"),
            (r"another condition", "treatment for another condition"),
            (r"names", "the sentence is about something else"),
            (r"permits", "the sentence allows something rather than asks for it"),
            (r"lasted", "a duration of treatment, not time since"),
            (r"negat", 'a "no" or "not" that was misread or is unclear'),
            (r"sits under", "wrong section"),
            (r"not a valid record", "not valid under the schema"),
            (r"does not mention", "a listed value is not named"),
            (r"cohort or part|one part", "a rule for one cohort or part of the trial"),
            (r"another cancer", "a rule for another cancer's cohort"),
            (r"such a mutation|with or without", "a rule for some patients only")):
        if re.search(pattern, reason):
            return kind
    return "other"


class _Index:
    """A list of things that repeat, each written once and referred to by number."""

    def __init__(self) -> None:
        self.items: list = []
        self._at: dict[str, int] = {}

    def __call__(self, item) -> int:
        key = json.dumps(item, ensure_ascii=False)
        if key not in self._at:
            self._at[key] = len(self.items)
            self.items.append(item)
        return self._at[key]


def _rule(record: Criterion, text: str, variables: list[str], qualifiers: _Index, reasons: _Index) -> list:
    """One rule as a row. web/match.js names the columns in the same order."""
    start = text.find(record.raw)
    # Where the quote sits in its line. The form's fields are no line of the
    # criteria, so those rules carry their own words.
    quote = [start, start + len(record.raw)] if start >= 0 else [record.raw, 0]
    op, asked, unit, months = demand(record)
    kind = {"fixed": 0, "timed": 1, "mutable": 2}[record.kind]
    row = [record.line, 0 if record.polarity == "inclusion" else 1, variables.index(record.variable), kind,
           OPS.index(record.operator), record.value, record.unit, *quote,
           OPS.index(op), asked, unit if unit != record.unit else 0, months or 0,
           qualifiers(record.qualifier) if record.qualifier else 0,
           record.half_lives if record.half_life_rule else 0, int(record.half_life_rule == "longer"),
           0 if record.verified else reasons(record.verify_reasons[0]), int(record.either)]
    # What a column leaves out at the end means "nothing", but a threshold of 0
    # ("no earlier treatment") is a threshold, so the cut stops after it.
    while len(row) > ASKED + 1 and row[-1] in (0, None):
        row.pop()
    return row


def _patient(name: str, qualifiers: list) -> dict:
    """A profile, with what the page would otherwise have to work out itself:
    which of the patient's treatments each qualified rule covers, and how long
    each drug stays."""
    profile = load_profile(name)
    events = profile["events"]
    systemic = [{**c, "hours": course_half_life(c)} for c in events["systemic"]]
    covers = [[[i for i, c in enumerate(events["systemic"]) if course_applies(q, "class", c)],
               [i for i, c in enumerate(events["radiotherapy"]) if course_applies(q, "intent", c)]]
              for q in qualifiers]
    return {**profile, "events": {**events, "systemic": systemic}, "covers": covers}


# Records the second pass refused, chosen by hand as cases where refusing is
# plainly right, and shown only if they are still refused in this run.
REFUSED_EXAMPLES = [("NCT05654454", "washout_surgery_days", 28), ("NCT04270591", "met_exon14", None),
                    ("NCT06612840", "age_years", 75), ("NCT04789486", "washout_systemic_days", 10)]


def _refused_examples(by_id: dict, extracted: dict) -> list[dict]:
    examples = []
    for nct, variable, value in REFUSED_EXAMPLES:
        record = next((r for r in extracted.get(nct, []) if r.variable == variable and not r.verified
                       and (value is None or r.value == value)), None)
        if record is None:
            continue
        line = {l.number: l for l in split(nct, by_id[nct]["criteria"])}.get(record.line)
        examples.append({"nct": nct, "text": line.text if line else record.raw, "raw": record.raw,
                         "reason": record.verify_reasons[0],
                         "record": f"{record.polarity}: {LABEL.get(variable, variable)} {record.operator} "
                                   f"{'' if record.value is None else record.value} {record.unit or ''}".strip()})
    return examples


def _audits() -> dict:
    """The audits' own answers, as judged. The page quotes them."""
    out = {}
    for path in sorted(AUDITS.glob("*.json")):
        items = json.loads(path.read_text(encoding="utf-8"))["items"]
        out[path.stem.split("-")[-1]] = score_audit(items, [i["tool_said"] for i in items])
    return out


def build() -> dict:
    studies = load_studies()
    meta = json.loads((ROOT / "data" / "studies.json").read_text(encoding="utf-8"))
    extracted = extract_and_verify(studies)
    variables, qualifiers, reasons = list(VARIABLES), _Index(), _Index()
    qualifiers([])                      # row 0: covers everything
    reasons("")                         # row 0: not refused

    trials = []
    for study in studies:
        lines = {l.number: l.text for l in split(study["nct"], study["criteria"])}
        lines[TITLE_LINE] = study["title"]
        records = extracted[study["nct"]]
        rules = [_rule(r, lines.get(r.line, ""), variables, qualifiers, reasons) for r in records]
        used = sorted({r.line for r in records if r.line in lines and r.line != TITLE_LINE})
        trials.append([study["nct"], study["title"], ", ".join(p for p in study["phases"] if p != "NA"), study["sponsor"],
                       {n: lines[n] for n in used}, rules])

    from_text = read_from_criteria(extracted)
    refused = [r for r in from_text if not r.verified]
    sources = Counter(r.source for records in extracted.values() for r in records)
    order = sorted(profiles(), key=lambda n: SHOWN_FIRST.index(n) if n in SHOWN_FIRST else len(SHOWN_FIRST))
    return {
        "generated": date.today().isoformat(),
        "source": {"name": meta["source"], "query": meta["query"], "data_timestamp": meta["data_timestamp"],
                   "pulled": meta["pulled"]},
        "read": {"criteria": len(from_text), "refused": len(refused), "title": sources["title"],
                 "form": sources["registry"], "refused_examples": _refused_examples({s["nct"]: s for s in studies}, extracted),
                 "refused_kinds": Counter(_reason_kind(r.verify_reasons[0]) for r in refused).most_common()},
        "audit": _audits(),
        "ops": OPS,
        "variables": [[name, LABEL.get(name, name.replace("_", " ")), SIGMA.get(name)] for name in variables],
        "reasons": reasons.items,
        "patients": [_patient(name, qualifiers.items) for name in order],
        "trials": trials,
    }


def main() -> None:
    data = build()
    text = "window.NEARMISS = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n"
    out = ROOT / "web" / "data.js"
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} ({len(text.encode()) / 1e6:.1f} MB): {len(data['trials'])} trials, "
          f"{sum(len(t[5]) for t in data['trials'])} rules, {len(data['patients'])} patients")


if __name__ == "__main__":
    main()
