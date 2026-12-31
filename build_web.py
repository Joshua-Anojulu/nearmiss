#!/usr/bin/env python3
"""Build web/data.js, the data the calendar page reads.

Runs the same pipeline as eval.py (extract, verify, match) for each fictional
patient and writes the result as one JavaScript file, so web/index.html opens
straight from disk with no server.

    python build_web.py
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from core.criteria import split
from core.match import course_applies, describe
from core.pipeline import extract_and_verify, load_profile, load_studies, profiles, read_from_criteria, run

ROOT = Path(__file__).resolve().parent
HORIZON_DAYS = 365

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
    "ntrk_fusion": "NTRK fusion", "pd_l1_tps": "PD-L1 score", "prior_lines": "prior lines of therapy",
    "prior_immunotherapy": "prior immunotherapy", "prior_platinum": "prior platinum chemotherapy",
    "prior_egfr_tki": "prior EGFR inhibitor", "prior_docetaxel": "prior docetaxel",
    "measurable_disease": "measurable disease", "interstitial_lung_disease": "interstitial lung disease",
    "autoimmune_disease": "autoimmune disease", "hiv": "HIV", "hepatitis_b": "hepatitis B",
    "hepatitis_c": "hepatitis C",
}


def _reason_kind(reason: str) -> str:
    """Group verifier reasons into a few kinds for the summary."""
    for pattern, kind in (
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
            (r"permits", "the sentence permits rather than requires"),
            (r"lasted", "a duration of treatment, not time since"),
            (r"negat", "negation does not match"),
            (r"sits under", "wrong section"),
            (r"not a valid record", "not valid under the schema"),
            (r"does not mention", "a listed value is not named")):
        if re.search(pattern, reason):
            return kind
    return "other"


def _event_text(variable: str, event_day: date, profile: dict, qualifier=None) -> str:
    """The treatment a date counts from: only the courses the rule covers."""
    events = profile.get("events", {})
    if variable == "washout_systemic_days":
        agents = [c["agent"] for c in events.get("systemic", []) if str(c.get("last_dose"))[:10] == event_day.isoformat()
                  and course_applies(qualifier, "class", c)]
        return f"last dose of {' and '.join(agents)}" if agents else "last systemic therapy"
    if variable == "washout_radiotherapy_days":
        sites = [f"{c.get('intent', '')} radiotherapy to the {c.get('site', '')}".strip()
                 for c in events.get("radiotherapy", []) if str(c.get("end"))[:10] == event_day.isoformat()
                 and course_applies(qualifier, "intent", c)]
        return f"end of {sites[0]}" if sites else "last radiotherapy"
    return {"washout_surgery_days": "last surgery", "washout_steroid_days": "last steroid dose",
            "washout_investigational_days": "last investigational agent",
            "washout_live_vaccine_days": "last live vaccine", "days_since_cardiac_event": "last cardiac event",
            "days_since_other_malignancy": "diagnosis of the earlier cancer"}.get(variable, "the event")


def _timing(outcome, profile: dict, as_of: date) -> dict:
    """How a timed date is computed, in parts the page can show."""
    c = outcome.criterion
    if c.variable == "age_years":
        age = outcome.resolves_on.year - date.fromisoformat(profile["dob"]).year
        return {"event": f"turns {age}", "event_date": None, "wait_days": None}
    elapsed = int(str(outcome.patient_value).split()[0])
    event_day = as_of - timedelta(days=elapsed)
    wait = (outcome.resolves_on - event_day).days
    event = _event_text(c.variable, event_day, profile, c.qualifier)
    return {"event": event, "event_date": event_day.isoformat(), "wait_days": wait}


def build() -> dict:
    studies = load_studies()
    meta = json.load(open(ROOT / "data" / "studies.json", encoding="utf-8"))
    extracted = extract_and_verify(studies)
    by_id = {s["nct"]: s for s in studies}

    used: set[str] = set()
    shown: set[tuple[str, int]] = set()          # criteria whose sentence the page can show
    referenced: dict[str, set[int]] = {}         # criteria the page refers to at all
    patients = []
    for name in profiles():
        profile = load_profile(name)
        as_of = date.fromisoformat(profile["as_of"])
        horizon = as_of + timedelta(days=HORIZON_DAYS)
        result = run(profile, studies, extracted, as_of)
        verdicts = result["verdicts"]
        index = {v.nct: {id(r): i for i, r in enumerate(extracted[v.nct])} for v in verdicts}

        def ref(verdict, outcome):
            return index[verdict.nct][id(outcome.criterion)]

        def outcome_row(verdict, o, text: bool = True):
            referenced.setdefault(verdict.nct, set()).add(ref(verdict, o))
            if text:
                shown.add((verdict.nct, ref(verdict, o)))
            row = {"c": ref(verdict, o), "r": o.result[0], "k": o.kind[:1], "req": o.required,
                   "v": o.patient_value if not isinstance(o.patient_value, float) else round(o.patient_value, 2)}
            if o.why_unknown:
                row["why"] = o.why_unknown
            if o.resolves_on:
                row["date"] = o.resolves_on.isoformat()
                row.update(_timing(o, profile, as_of))
            if o.distance is not None:
                row["distance"] = round(o.distance, 2)
            return row

        def trial_row(verdict, full: bool):
            used.add(verdict.nct)
            row = {"nct": verdict.nct, "met": len(verdict.passed), "unknown": len(verdict.unknown)}
            if full:
                # Failures and unknowns carry their sentences; criteria already
                # met travel as references only.
                row["outcomes"] = [outcome_row(verdict, o) for o in verdict.outcomes if o.result != "pass"]
                row["passed"] = [ref(verdict, o) for o in verdict.passed]
                referenced.setdefault(verdict.nct, set()).update(row["passed"])
            return row

        dated, later, labs, open_now, ruled_out = [], [], [], [], []
        for v in verdicts:
            if v.status == "eligible_on":
                row = trial_row(v, True)
                row["date"] = v.eligible_on.isoformat()
                (dated if v.eligible_on <= horizon else later).append(row)
            elif v.status == "eligible_if":
                row = trial_row(v, True)
                row["gap"] = round(v.gap, 2)
                labs.append(row)
            elif v.status == "eligible_now":
                open_now.append(trial_row(v, True))
            else:
                row = trial_row(v, False)
                row["fixed"] = [outcome_row(v, o) for o in v.fixed]
                ruled_out.append(row)
        dated.sort(key=lambda r: (r["date"], r["nct"]))
        later.sort(key=lambda r: (r["date"], r["nct"]))
        reasons = Counter(LABEL.get(extracted[r["nct"]][f["c"]].variable, "other")
                          for r in ruled_out for f in r["fixed"][:1])
        events = profile.get("events", {})
        doses: dict[str, list[str]] = {}
        for c in events.get("systemic", []):
            doses.setdefault(str(c["last_dose"])[:10], []).append(c["agent"])
        marks = [{"date": d, "text": f"last dose of {' and '.join(agents)}"} for d, agents in doses.items()]
        marks += [{"date": str(c["end"])[:10], "text": f"{c.get('intent', '')} radiotherapy to the {c.get('site', '')} ended"}
                  for c in events.get("radiotherapy", [])]
        patients.append({
            "id": profile["id"], "name": profile["name"], "summary": profile["summary"], "dob": profile["dob"],
            "as_of": profile["as_of"], "horizon": horizon.isoformat(), "statuses": result["statuses"],
            "marks": sorted(marks, key=lambda m: m["date"]),
            "dated": dated, "later": later, "labs": sorted(labs, key=lambda r: (r["gap"], r["nct"])),
            "open": open_now, "ruled_out": ruled_out,
            "ruled_out_reasons": reasons.most_common(),
        })

    from_text = read_from_criteria(extracted)
    criteria_total = len(from_text)
    unverified = [r for r in from_text if not r.verified]
    trials = {}
    for nct in sorted(used):
        study = by_id[nct]
        lines = {l.number: l for l in split(nct, study["criteria"])}
        crit, texts = {}, {}
        for i, r in enumerate(extracted[nct]):
            if i not in referenced.get(nct, set()):
                continue
            row = [r.line, r.polarity[0], r.variable, r.operator, r.value, r.unit,
                   describe(r.qualifier) if r.qualifier else None, int(bool(r.verified)),
                   r.verify_reasons or None]
            if (nct, i) in shown:
                line = lines.get(r.line)
                texts[r.line] = line.text if line else r.raw
                row.append(r.raw)
            crit[i] = row
        trials[nct] = {"title": study["title"], "phase": ", ".join(p for p in study.get("phases", []) if p != "NA"),
                       "sponsor": study.get("sponsor", ""), "lines": texts, "criteria": crit}
    # Records the second pass refused, chosen by hand as cases where refusing is
    # plainly right, and shown only if they are still refused in this run.
    curated = [("NCT05654454", "washout_surgery_days", 28), ("NCT04270591", "met_exon14", None),
               ("NCT06612840", "age_years", 75), ("NCT04789486", "washout_systemic_days", 10)]
    examples = []
    for nct, variable, value in curated:
        record = next((r for r in extracted.get(nct, []) if r.variable == variable and not r.verified
                       and (value is None or r.value == value)), None)
        if record is None:
            continue
        line = {l.number: l for l in split(nct, by_id[nct]["criteria"])}.get(record.line)
        examples.append({"nct": nct, "text": line.text if line else record.raw, "raw": record.raw,
                         "reason": record.verify_reasons[0],
                         "record": f"{record.polarity}: {LABEL.get(variable, variable)} {record.operator} "
                                   f"{'' if record.value is None else record.value} {record.unit or ''}".strip()})
    return {
        "generated": date.today().isoformat(),
        "source": {"name": meta["source"], "query": meta["query"], "data_timestamp": meta["data_timestamp"],
                   "pulled": meta["pulled"], "trials": len(studies)},
        "extraction": {"criteria": criteria_total, "verified": criteria_total - len(unverified),
                       "refused_examples": examples,
                       "unverified_kinds": Counter(_reason_kind(r.verify_reasons[0]) for r in unverified
                                                   if r.verify_reasons).most_common()},
        "labels": LABEL, "patients": patients, "trials": trials,
    }


def main() -> None:
    data = build()
    text = "window.NEARMISS = " + json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str) + ";\n"
    out = ROOT / "web" / "data.js"
    out.write_text(text, encoding="utf-8")
    sizes = {p["id"]: {k: len(p[k]) for k in ("dated", "later", "labs", "open", "ruled_out")} for p in data["patients"]}
    print(f"wrote {out.relative_to(ROOT)} ({len(text) / 1e6:.1f} MB, {len(data['trials'])} trials): {sizes}")


if __name__ == "__main__":
    main()
