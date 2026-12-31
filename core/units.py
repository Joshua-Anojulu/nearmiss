"""Unit normalisation, shared by the extractor, the verifier and the evaluation.

Records keep the unit their sentence used, because that is what the verifier
checks against the raw text. Comparison happens after normalising both sides
with this module, so "4 weeks" and "28 days" are the same requirement and a
labeller who wrote one and an extractor who wrote the other do not disagree.

A month is 30 days and a year 365 here, for comparing like with like.
Eligibility dates are not computed from these: match.py counts a whole number
of months or years on the calendar, so "within 5 years" ends on the fifth
anniversary.
"""
from __future__ import annotations

import re

DAYS_PER = {"day": 1, "week": 7, "month": 30, "year": 365}


def _unit_key(unit: str) -> str:
    u = (unit or "").strip().lower()
    # The multiplication sign and the mu each come as two characters that look
    # alike: × and the Cyrillic х, the micro sign µ and the Greek μ.
    for spelled, plain in (("×", "x"), ("х", "x"), ("µ", "u"), ("μ", "u"), ("³", "3"), ("⁹", "9"), ("\\", "")):
        u = u.replace(spelled, plain)
    u = re.sub(r"\bper\s+", "/", u)
    u = re.sub(r"cubic millimet(?:er|re)s?|mm\s*\^?\s*3", "mm3", u)
    u = re.sub(r"microlit(?:er|re)s?|\bmicrol\b|mcl", "ul", u)
    u = re.sub(r"\bgrams?\b", "g", re.sub(r"\blit(?:er|re)s?\b", "l", u))
    return re.sub(r"\s+", " ", u)


def time_in_days(value: float, unit: str) -> float | None:
    u = _unit_key(unit)
    for name, days in DAYS_PER.items():
        if u.startswith(name) or u in (name[0], name[:2] + "s"):
            return value * days
    if u in ("d",):
        return value
    if u in ("wk", "wks", "w"):
        return value * 7
    if u in ("mo", "mos", "mth", "mths"):
        return value * 30
    if u in ("yr", "yrs", "y"):
        return value * 365
    return None


def count_in_10e9_per_l(value: float, unit: str) -> float | None:
    """Blood counts. 1,500 /mm3 is 1.5 x 10^9/L; 100 x 10^3/uL is 100 x 10^9/L."""
    u = _unit_key(unit).replace(" ", "")
    if not u:
        return None
    if re.search(r"10\^?9|10e9|109/l|g/l$", u) and "/l" in u:
        return value
    if re.search(r"10\^?3|10e3|103/", u) and re.search(r"/(?:ul|mm3|cmm)", u):
        return value
    if re.search(r"(?:^|/)(?:ul|mm3|cmm)$|cells/", u):
        return value / 1000.0
    return None


def hemoglobin_g_dl(value: float, unit: str) -> float | None:
    u = _unit_key(unit).replace(" ", "")
    if u in ("g/dl", "gm/dl", "g/100ml"):
        return value
    if u in ("g/l",):
        return value / 10.0
    if u in ("mmol/l",):
        return round(value * 1.611, 2)
    return None


def albumin_g_dl(value: float, unit: str) -> float | None:
    u = _unit_key(unit).replace(" ", "")
    if u in ("g/dl",):
        return value
    if u in ("g/l",):
        return value / 10.0
    return None


def uln_multiple(value: float, unit: str) -> float | None:
    u = _unit_key(unit)
    if "uln" in u or "upper limit" in u or u in ("x", "times"):
        return value
    return None


def normalise(variable: str, value, unit: str):
    """(value, canonical unit) for comparison, or (None, reason) if impossible.

    Non-numeric values (a histology, a mutation flag) pass through unchanged.
    """
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return value, ""
    if variable.endswith("_days") or variable.startswith("days_since"):
        days = time_in_days(value, unit or "days")
        return (days, "days") if days is not None else (None, f"no time unit in {unit!r}")
    if variable == "age_years":
        days = time_in_days(value, unit or "years")
        return (round(days / 365, 2), "years") if days is not None else (value, "years")
    if variable == "life_expectancy_weeks":
        days = time_in_days(value, unit or "weeks")
        return (round(days / 7, 2), "weeks") if days is not None else (None, f"no time unit in {unit!r}")
    if variable in ("anc", "platelets"):
        out = count_in_10e9_per_l(value, unit)
        return (out, "10^9/L") if out is not None else (None, f"cannot convert {unit!r}")
    if variable == "hemoglobin":
        out = hemoglobin_g_dl(value, unit)
        return (out, "g/dL") if out is not None else (None, f"cannot convert {unit!r}")
    if variable == "albumin":
        out = albumin_g_dl(value, unit)
        return (out, "g/dL") if out is not None else (None, f"cannot convert {unit!r}")
    if variable in ("bilirubin", "ast_alt"):
        out = uln_multiple(value, unit)
        return (out, "x ULN") if out is not None else (None, f"not a multiple of ULN: {unit!r}")
    if variable == "serum_creatinine":
        out = uln_multiple(value, unit)
        if out is not None:
            return out, "x ULN"
        # Read as mg/dL, whose upper limit of normal is close to 1.
        per = {"umol/l": 88.4, "mg/l": 10}.get(_unit_key(unit).replace(" ", ""))
        return (round(value / per, 2), "mg/dL") if per else (value, _unit_key(unit) or "mg/dL")
    return value, _unit_key(unit)
