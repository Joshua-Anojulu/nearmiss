"""Evaluate a patient against a trial's criteria, and say what each failure means.

Every verified criterion is evaluated to pass, fail or unknown. Unknown is not
a failure: it means the profile does not say, or the criterion did not survive
verification and is therefore not trusted. Failures are then classified by
what would have to happen for them to stop being failures:

  fixed     nothing. A mutation, a histology, a maximum age, a prior therapy
  timed     time passing. A washout, days since surgery, a minimum age. Each
            one resolves on a date this module computes
  mutable   something changing that nobody can schedule. A platelet count,
            ECOG. Reported with how far off it is, never with a date

A timed criterion only resolves if time moves the patient towards it. "At
least 28 days since chemotherapy" resolves; "radiotherapy within the last 3
months" (an inclusion requiring recent treatment) gets further away every day,
so its failure is treated as fixed.

The ranking is the spec's: fewest fixed failures, then timed, then mutable,
then the summed distance of the mutable gaps, scaled per variable so a
2-point BMI gap and a 2-point eGFR gap are not treated as the same size.
"""
from __future__ import annotations

import csv
import re
import math
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path

from .schema import EITHER_OF, Criterion
from .units import normalise

EVENT_FOR = {
    "washout_systemic_days": "last_systemic",
    "washout_radiotherapy_days": "last_radiotherapy",
    "washout_surgery_days": "last_surgery",
    "washout_investigational_days": "last_investigational",
    "washout_live_vaccine_days": "last_live_vaccine",
    "washout_steroid_days": "last_steroid",
    "days_since_cardiac_event": "last_cardiac_event",
    "days_since_other_malignancy": "other_malignancy",
}

TIME_MOVES = {*EVENT_FOR, "age_years"}        # rules whose answer depends on the day

_SIGMA_PATH = Path(__file__).resolve().parent.parent / "data" / "sigma.csv"


def load_sigma(path: Path = _SIGMA_PATH) -> dict[str, float]:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as handle:
        return {row["variable"]: float(row["sigma"]) for row in csv.DictReader(handle)}


SIGMA = load_sigma()

_HALF_LIFE_PATH = Path(__file__).resolve().parent.parent / "data" / "half_lives.csv"


def load_half_lives(path: Path = _HALF_LIFE_PATH) -> dict[str, float]:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as handle:
        return {row["agent"].lower(): float(row["half_life_hours"]) for row in csv.DictReader(handle)}


HALF_LIVES = load_half_lives()


def course_half_life(course: dict) -> float | None:
    """Hours, for a course's longest-lived drug; None if any drug in it is not
    in the table, since a guessed half-life could move a date earlier."""
    agent = str(course.get("agent", "")).lower()
    drugs = [d.strip() for d in re.split(r",|\band\b|\+|/", agent) if d.strip()]
    hours = [HALF_LIVES.get(d) for d in drugs]
    if not hours or any(h is None for h in hours):
        return None
    return max(hours)


@dataclass
class Outcome:
    criterion: Criterion
    result: str                    # pass | fail | unknown
    kind: str = ""                 # fixed | timed | mutable, for failures
    patient_value: object = None
    required: str = ""             # the requirement in words
    resolves_on: date | None = None
    distance: float | None = None
    why_unknown: str = ""
    note: str = ""                 # why a rule that holds today still shuts the patient out

    def as_dict(self) -> dict:
        return {"criterion": self.criterion.as_dict(), "result": self.result,
                "kind": self.kind, "patient_value": _show(self.patient_value),
                "required": self.required,
                "resolves_on": self.resolves_on.isoformat() if self.resolves_on else None,
                "distance": None if self.distance is None else round(self.distance, 2),
                "why_unknown": self.why_unknown}


@dataclass
class Verdict:
    nct: str
    title: str
    outcomes: list[Outcome] = field(default_factory=list)

    def _of(self, result, kind=None):
        return [o for o in self.outcomes if o.result == result and (kind is None or o.kind == kind)]

    @property
    def fixed(self): return self._of("fail", "fixed")
    @property
    def timed(self): return self._of("fail", "timed")
    @property
    def mutable(self): return self._of("fail", "mutable")
    @property
    def unknown(self): return self._of("unknown")
    @property
    def passed(self): return self._of("pass")

    @property
    def status(self) -> str:
        if self.fixed:
            return "ineligible"
        if self.mutable:
            return "eligible_if"
        if self.timed:
            return "eligible_on"
        return "eligible_now"

    @property
    def eligible_on(self) -> date | None:
        dates = [o.resolves_on for o in self.timed if o.resolves_on]
        return max(dates) if dates else None

    @property
    def gap(self) -> float:
        return sum(o.distance or 0.0 for o in self.mutable)

    def rank_key(self) -> tuple:
        return (len(self.fixed), len(self.timed), len(self.mutable), round(self.gap, 3),
                self.eligible_on or date.max, -len(self.passed), self.nct)

    def as_dict(self) -> dict:
        return {"nct": self.nct, "title": self.title, "status": self.status,
                "eligible_on": self.eligible_on.isoformat() if self.eligible_on else None,
                "gap": round(self.gap, 2),
                "counts": {"pass": len(self.passed), "fixed": len(self.fixed),
                           "timed": len(self.timed), "mutable": len(self.mutable),
                           "unknown": len(self.unknown)},
                "outcomes": [o.as_dict() for o in self.outcomes]}


def _show(value):
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _date(text) -> date | None:
    if not text:
        return None
    return date.fromisoformat(str(text)[:10])


def _age(born: date, on: date) -> int:
    """Whole years, as people and protocols count them: "18 to 75 years" covers
    someone who is 75 and a half, and "over 70" starts on the 71st birthday."""
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def _calendar_months(record: Criterion) -> int | None:
    """Whole months for a window stated in months or years, else None."""
    unit = (record.unit or "").strip().lower()
    try:
        value = float(record.value)
    except (TypeError, ValueError):
        return None
    if not value.is_integer():
        return None
    if unit.startswith(("year", "yr")) or unit == "y":
        return int(value) * 12
    if unit.startswith(("month", "mo", "mth")):
        return int(value)
    return None


def _add_months(start: date, months: int) -> date:
    year, month = divmod(start.month - 1 + months, 12)
    year, month = start.year + year, month + 1
    for day in (start.day, 30, 29, 28):
        try:
            return date(year, month, min(start.day, day))
        except ValueError:
            continue
    return date(year, month, 28)


def _birthday(born: date, age: int) -> date:
    try:
        return born.replace(year=born.year + age)
    except ValueError:                       # born on 29 February
        return date(born.year + age, 3, 1)


def _compare(op: str, x: float, threshold: float) -> bool:
    return {">=": x >= threshold, ">": x > threshold, "<=": x <= threshold,
            "<": x < threshold, "==": abs(x - threshold) < 1e-9,
            "!=": abs(x - threshold) >= 1e-9}[op]


def _words(op: str, value, unit: str) -> str:
    symbol = {">=": "at least", ">": "more than", "<=": "at most", "<": "less than",
              "==": "exactly", "!=": "not", "present": "has", "absent": "does not have",
              "in": "one of", "not in": "none of"}.get(op, op)
    if op in ("present", "absent"):
        return symbol
    if isinstance(value, (list, tuple)):
        return f"{symbol} {', '.join(str(v) for v in value)}"
    shown = value if not isinstance(value, float) else (int(value) if value.is_integer() else round(value, 2))
    return f"{symbol} {shown}{(' ' + unit) if unit else ''}"


SITES = {"site:brain": r"brain|cranial|radiosurgery|\bSRS\b|\bCNS\b",
         "site:thorax": r"lung|thora|chest|mediastin|hil(?:um|ar)|pulmonary",
         "site:bone": r"bone|\bribs?\b|femur|vertebra|spine|spinal|pelvi|sacr|humer|skull|sternum|scapul|clavic"
                      r"|osseous|skeletal"}
# A course counts for every class it belongs to: checkpoint inhibitors are
# monoclonal antibodies, and CAR-T is an immunotherapy.
CLASS_IMPLIES = {"immunotherapy": {"immunotherapy", "antibody"},
                 "cell_therapy": {"cell_therapy", "immunotherapy"}}
_RULE_WORDS = {"site:brain": "radiotherapy to the brain", "site:thorax": "radiotherapy to the chest",
               "site:bone": "radiotherapy to bone", "site:non-bone": "radiotherapy outside bone",
               "adjuvant": "adjuvant or neoadjuvant treatment", "cell_therapy": "cell therapy", "adc": "antibody-drug conjugates"}


def describe(qualifier: list) -> str:
    """A qualifier in words, for the note shown when a washout does not apply."""
    words = []
    for w in qualifier:
        if w.startswith("except:"):
            words.append("anything but " + describe([w.split(":", 1)[1]]))
        elif w in _RULE_WORDS:
            words.append(_RULE_WORDS[w])
        elif w.startswith("specific:"):
            words.append(w.split(":", 1)[1])
        else:
            words.append(w)
    return ", ".join(words)


def course_applies(wanted: list | None, field_name: str, course: dict) -> bool:
    """Whether a washout with this qualifier covers this treatment course."""
    if not wanted:
        return True
    excepted = [w.split(":", 1)[1] for w in wanted if w.startswith("except:")]
    if excepted:
        # "Any other systemic therapy": everything but what has its own rule.
        if course_applies(excepted, field_name, course):
            return False
        wanted = [w for w in wanted if not w.startswith("except:")]
        if not wanted:
            return True
    if "adjuvant" in wanted:
        return course.get("setting") in ("adjuvant", "neoadjuvant", "perioperative")
    if field_name == "class":
        # Systemic: the listed classes and agents are alternatives.
        have = CLASS_IMPLIES.get(course.get("class"), {course.get("class")})
        agent = str(course.get("agent", "")).lower()
        targets = {str(t).lower() for t in course.get("targets", [])}
        for w in wanted:
            if w.startswith("specific:"):
                name = w.split(":", 1)[1].lower()
                if name in targets or name in agent:
                    return True
            elif w in have:
                return True
        return False
    # Radiotherapy: a site and an intent must both hold. "Thoracic
    # radiotherapy > 30 Gy" is radical radiotherapy to the chest.
    site = str(course.get("site", ""))
    for w in (x for x in wanted if x.startswith("site:")):
        if w == "site:non-bone":
            if re.search(SITES["site:bone"], site, re.I):
                return False
        elif not re.search(SITES[w], site, re.I):
            return False
    kinds = [w for w in wanted if not w.startswith("site:")]
    return not kinds or course.get(field_name) in kinds


def _relevant_course(record: Criterion, events: dict):
    """The date of the last treatment this washout applies to.

    Returns (date or None, note). A note means the washout does not apply to
    anything the patient has had, which is a pass, and the note says why.
    """
    if record.variable == "washout_systemic_days":
        courses, field_name, date_key = events.get("systemic") or [], "class", "last_dose"
    else:
        courses, field_name, date_key = events.get("radiotherapy") or [], "intent", "end"
    if not courses:
        return None, ""                                     # never had any
    wanted = record.qualifier

    relevant = [c for c in courses if course_applies(wanted, field_name, c)]
    if not relevant:
        if field_name == "class":
            had = ", ".join(sorted({f"{c.get('class')} in the {c.get('setting', 'unrecorded')} setting"
                                    for c in courses}))
        else:
            had = ", ".join(sorted({f"{c.get(field_name)} to {c.get('site', 'an unrecorded site')}" for c in courses}))
        rule = describe(wanted)
        return None, f"applies only to {rule}; this patient's was {had}"
    return max(str(c[date_key]) for c in relevant), ""


def demand(record: Criterion) -> tuple[str, object, str, int | None]:
    """What a record asks of a patient, ready to compare: the operator as an
    inclusion requirement, the threshold in the variable's own unit (None if the
    unit was not understood), that unit, and the window in whole calendar months
    where it was stated in months or years. The page gets exactly this."""
    op, value = record.inclusion_form()
    if op in ("present", "absent"):
        return op, None, "", None
    if op in ("in", "not in"):
        return op, sorted({str(v).lower() for v in (value if isinstance(value, list) else [value])}), "", None
    threshold, unit = normalise(record.variable, value, record.unit)
    return op, threshold, unit, _calendar_months(record) if record.variable in EVENT_FOR else None


def evaluate(record: Criterion, profile: dict, as_of: date) -> Outcome:
    if record.verified is False:
        return Outcome(record, "unknown", why_unknown="did not pass verification: "
                       + "; ".join(record.verify_reasons))
    op, asked, unit, months = demand(record)
    if op in ("present", "absent", "in", "not in"):
        return _against_fact(record, op, asked, {"sex": profile.get("sex"), **profile.get("facts", {})})
    if asked is None:
        return Outcome(record, "unknown", why_unknown=f"unit not understood ({unit})")
    required = _words(op, asked, unit)
    if record.variable == "age_years":
        return _against_age(record, op, asked, required, profile, as_of)
    if record.variable in EVENT_FOR:
        return _against_event(record, op, asked, required, months, profile.get("events", {}), as_of)
    return _against_number(record, op, asked, required, profile.get("facts", {}))


def _against_fact(record: Criterion, op: str, asked: list | None, facts: dict) -> Outcome:
    """A mutation, an earlier therapy, a stage: there or not there."""
    have = facts.get(record.variable)
    if have is None:
        return Outcome(record, "unknown", why_unknown="not in the profile")
    if asked is None:
        ok, have = bool(have) == (op == "present"), bool(have)
        kind = "mutable" if record.kind == "mutable" else "fixed"
    else:
        have = sorted({str(x).lower() for x in (have if isinstance(have, list) else [have])})
        ok, kind = bool(set(have) & set(asked)) == (op == "in"), "fixed"
    return Outcome(record, "pass" if ok else "fail", kind, have, _words(op, asked, ""))


def _against_age(record: Criterion, op: str, asked: float, required: str, profile: dict, as_of: date) -> Outcome:
    born = _date(profile.get("dob"))
    if born is None:
        return Outcome(record, "unknown", why_unknown="no date of birth", required=required)
    age = _age(born, as_of)
    if _compare(op, age, asked):
        return Outcome(record, "pass", patient_value=age, required=required)
    if op in (">=", ">"):
        whole = math.ceil(asked) if op == ">=" else math.floor(asked) + 1
        return Outcome(record, "fail", "timed", age, required, resolves_on=_birthday(born, int(whole)))
    return Outcome(record, "fail", "fixed", age, required)


def _against_event(record: Criterion, op: str, asked: float, required: str, months: int | None, events: dict,
                   as_of: date) -> Outcome:
    """Time since a treatment, an operation, a heart attack, another cancer."""
    variable, wait = record.variable, op in (">=", ">")
    courses = {"washout_systemic_days": "systemic", "washout_radiotherapy_days": "radiotherapy"}.get(variable)
    if courses in events:
        happened, note = _relevant_course(record, events)
        if note:
            # Nothing this patient had is covered. A wait is then met; a demand
            # for recent treatment of that kind can never be.
            return Outcome(record, "pass", patient_value=note, required=required) if wait else \
                Outcome(record, "fail", "fixed", note, required)
    else:
        happened = events.get(EVENT_FOR[variable], "missing")
    if happened == "missing":
        return Outcome(record, "unknown", why_unknown="the profile does not record this event", required=required)
    if happened is None:                     # never happened
        return Outcome(record, "pass", patient_value="never", required=required) if wait else \
            Outcome(record, "fail", "fixed", "never", required)
    if record.half_life_rule and variable == "washout_systemic_days" and wait:
        return _half_life_outcome(record, events, op, asked, required, as_of)
    when = _date(happened)
    elapsed = f"{(as_of - when).days} days"
    if months is not None:
        # "Within the last 5 years" ends on the fifth anniversary, not
        # 1,825 days later: counted in days, three dates came out two days
        # early across leap years.
        clears, required = _add_months(when, months), _words(op, record.value, record.unit)
    else:
        clears = when + timedelta(days=math.ceil(asked))
    after = clears + timedelta(days=1)
    ok = {">=": as_of >= clears, ">": as_of >= after, "<": as_of < clears, "<=": as_of < after,
          "==": as_of == clears, "!=": as_of != clears}[op]
    if ok:
        return Outcome(record, "pass", patient_value=elapsed, required=required)
    if wait:
        return Outcome(record, "fail", "timed", elapsed, required, resolves_on=after if op == ">" else clears)
    return Outcome(record, "fail", "fixed", elapsed, required)


def _against_number(record: Criterion, op: str, asked: float, required: str, facts: dict) -> Outcome:
    """A lab value, a score, a count of earlier treatments."""
    have = facts.get(record.variable)
    if have is None or isinstance(have, bool):
        return Outcome(record, "unknown", why_unknown="not in the profile", required=required)
    if _compare(op, float(have), asked):
        return Outcome(record, "pass", patient_value=have, required=required)
    sigma = SIGMA.get(record.variable) if record.kind == "mutable" else None
    return Outcome(record, "fail", record.kind, have, required,
                   distance=abs(float(have) - asked) / sigma if sigma else None)


def _half_life_outcome(record: Criterion, events: dict, op: str, threshold: float, required: str,
                       as_of: date) -> Outcome:
    """A washout of "N days or K half-lives, whichever is shorter (or longer)",
    worked out course by course: each course clears on its own date, and the
    rule clears when the last one does."""
    courses = [c for c in events.get("systemic") or [] if course_applies(record.qualifier, "class", c)]
    deadlines = []
    for course in courses:
        when = _date(course.get("last_dose"))
        if when is None:
            continue
        wait, note = threshold, ""
        hours = course_half_life(course)
        if hours is not None:
            by_half_life = record.half_lives * hours / 24
            wait = min(threshold, by_half_life) if record.half_life_rule == "shorter" else max(threshold, by_half_life)
            note = f"{record.half_lives:g} half-lives of {course.get('agent')} = {by_half_life:.1f} days"
        days = math.ceil(wait) + (1 if op == ">" and wait == threshold else 0)
        deadlines.append((when + timedelta(days=days), when, note))
    words = f"{required}, or {record.half_lives:g} half-lives if {record.half_life_rule}"
    if not deadlines:
        return Outcome(record, "pass", patient_value="never", required=words)
    due, when, note = max(deadlines)
    elapsed = (as_of - when).days
    words = f"{words}{' (' + note + ')' if note else ''}"
    if due <= as_of:
        return Outcome(record, "pass", patient_value=f"{elapsed} days", required=words)
    return Outcome(record, "fail", "timed", f"{elapsed} days", words, resolves_on=due)


def match_trial(nct: str, title: str, records: list[Criterion], profile: dict,
                as_of: date | None = None) -> Verdict:
    as_of = as_of or _date(profile.get("as_of")) or date.today()
    verdict = Verdict(nct, title, [evaluate(record, profile, as_of) for record in records])
    _one_of_two_is_enough(verdict)
    if verdict.status == "eligible_on":
        _shut_what_closes_first(verdict, profile)
    return verdict


def _one_of_two_is_enough(verdict: Verdict) -> None:
    """"Creatinine ≤ 1.5 x ULN or creatinine clearance ≥ 50": a limit that is not
    met stops counting if the other one is, and is left open if the other one
    could not be read."""
    for outcome in verdict.outcomes:
        rule = outcome.criterion
        if outcome.result != "fail" or not rule.either:
            continue
        other = [o.result for o in verdict.outcomes if o.criterion.either and o.criterion.line == rule.line
                 and o.criterion.variable == EITHER_OF[rule.variable]]
        if "pass" in other:
            outcome.result, outcome.kind, outcome.note = "pass", "", "the other of two ways to meet this is met"
        elif not other or "unknown" in other:
            outcome.result, outcome.kind = "unknown", ""
            outcome.why_unknown = "one of two ways to meet this, and the other could not be read"


def _shut_what_closes_first(verdict: Verdict, profile: dict) -> None:
    """A trial opens when its last waiting period clears, unless something that
    holds today has run out by then: a maximum age, or "within 12 weeks of the
    last dose". Then the two never overlap, and there is no date to give."""
    opens = verdict.eligible_on
    for i, outcome in enumerate(verdict.outcomes):
        if outcome.result == "pass" and outcome.criterion.variable in TIME_MOVES:
            then = evaluate(outcome.criterion, profile, opens)
            if then.result == "fail":
                verdict.outcomes[i] = replace(then, kind="fixed", resolves_on=None,
                                              note=f"holds today, but no longer on {opens.isoformat()}, when the rest clears")


def match_all(trials: list[dict], extracted: dict[str, list[Criterion]], profile: dict,
              as_of: date | None = None) -> list[Verdict]:
    verdicts = [match_trial(t["nct"], t["title"], extracted.get(t["nct"], []), profile, as_of)
                for t in trials]
    return sorted(verdicts, key=lambda v: v.rank_key())
