"""What an eligibility criterion is, as data.

One record per criterion, in the shape the spec asks for:

    polarity   inclusion | exclusion   which section of the trial it sits in
    variable   one of VARIABLES below
    operator   >= <= > < == in absent present
    value      number, string, or list, depending on the variable
    unit       as the sentence states it ("weeks", "x ULN", "10^9/L")
    raw        the exact source sentence. Always kept: it is how the
               verifier checks the record and how a person checks the verifier

The part that makes Nearmiss different from a yes/no matcher is the `kind` of
each variable, because it decides what a failure means:

    fixed     never resolves: histology, a mutation, a maximum age
    timed     resolves on a computable date: a washout, time since surgery,
              a minimum age, which resolves on a birthday
    mutable   may resolve, on no date anyone can compute: a lab value, ECOG

A minimum age is timed rather than fixed, which the spec's list does not say.
A 17-year-old failing "age >= 18" qualifies on their eighteenth birthday, and
that date is as computable as any washout. A maximum age never resolves.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

OPERATORS = (">=", "<=", ">", "<", "==", "in", "not in", "absent", "present")

# Negating an operator turns an exclusion into the inclusion it implies.
# "Exclude chemotherapy within 28 days" and "include if at least 28 days since
# chemotherapy" are the same rule written from two sides, and both an extractor
# and a labeller may legitimately write either.
NEGATE = {">=": "<", "<": ">=", "<=": ">", ">": "<=", "absent": "present",
          "present": "absent", "==": "!=", "in": "not in",
          "!=": "==", "not in": "in"}


@dataclass(frozen=True)
class Variable:
    name: str
    kind: str                  # fixed | timed | mutable
    unit: str                  # canonical unit after normalisation
    cues: tuple[str, ...]      # words that must be in the raw sentence
    note: str = ""


def _v(name, kind, unit, cues, note=""):
    return Variable(name, kind, unit, tuple(cues), note)


VARIABLES: dict[str, Variable] = {v.name: v for v in (
    # -- timed: days since an event ----------------------------------------
    _v("washout_systemic_days", "timed", "days",
       ("chemotherapy", "systemic", "anticancer", "anti-cancer", "antitumor",
        "anti-tumor", "anti-tumour", "immunotherapy", "targeted", "tki",
        "tyrosine kinase", "antibod", "biologic", "treatment", "therapy",
        "inhibitor", "drug", "agent", "dose", "therap", "treated", "medicine"),
       "last dose of any systemic anticancer therapy"),
    _v("washout_radiotherapy_days", "timed", "days",
       ("radiotherapy", "radiation", "irradiation", "sbrt", "srs", "rt"),
       "last radiotherapy"),
    _v("washout_surgery_days", "timed", "days",
       ("surgery", "surgical", "operation", "resection"),
       "last major surgery"),
    _v("washout_investigational_days", "timed", "days",
       ("investigational", "clinical trial", "clinical study", "study drug",
        "experimental", "research drug", "clinical research"),
       "last investigational agent or device"),
    _v("washout_live_vaccine_days", "timed", "days",
       ("vaccine", "vaccination"), "last live vaccine"),
    _v("washout_steroid_days", "timed", "days",
       ("corticosteroid", "glucocorticoid", "steroid", "prednisone", "dexamethasone",
        "immunosuppress"), "last systemic corticosteroid above physiological dose"),
    _v("days_since_cardiac_event", "timed", "days",
       ("myocardial", "infarction", "angina", "stroke", "cerebrovascular",
        "cardiac", "heart", "thrombo", "embol", "bypass", "stent"),
       "last myocardial infarction, stroke, unstable angina or arterial event"),
    _v("days_since_other_malignancy", "timed", "days",
       ("malignan", "cancer", "tumor", "tumour", "carcinoma"),
       "diagnosis of a different cancer"),
    _v("age_years", "timed", "years", ("age", "aged", "years old", "year-old"),
       "minimum age resolves on a birthday; a maximum age is treated as fixed"),

    # -- mutable: may change, no computable date ---------------------------
    _v("ecog", "mutable", "score", ("ecog", "performance status", "eastern cooperative", "ps")),
    _v("karnofsky", "mutable", "%", ("karnofsky", "kps")),
    _v("life_expectancy_weeks", "mutable", "weeks",
       ("life expectancy", "expected survival", "survival time", "expected to live")),
    _v("anc", "mutable", "10^9/L", ("neutrophil", "anc", "granulocyte")),
    _v("platelets", "mutable", "10^9/L", ("platelet", "plt")),
    _v("hemoglobin", "mutable", "g/dL", ("hemoglobin", "haemoglobin", "hgb", "hb")),
    _v("creatinine_clearance", "mutable", "mL/min",
       ("creatinine clearance", "crcl", "gfr", "glomerular", "clearance")),
    _v("serum_creatinine", "mutable", "x ULN", ("creatinine", "cr")),
    _v("bilirubin", "mutable", "x ULN", ("bilirubin", "tbil")),
    _v("ast_alt", "mutable", "x ULN",
       ("ast", "alt", "aminotransferase", "transaminase", "sgot", "sgpt")),
    _v("albumin", "mutable", "g/dL", ("albumin",)),
    _v("qtc_ms", "mutable", "ms", ("qtc", "qt interval", "qtcf")),
    _v("lvef_percent", "mutable", "%", ("lvef", "ejection fraction")),
    _v("brain_metastases_active", "mutable", "",
       ("brain", "cns", "central nervous system", "intracranial", "leptomeningeal",
        "meningeal", "cerebral"),
       "untreated or symptomatic brain metastases; resolves with treatment"),
    _v("pregnant", "mutable", "", ("pregnan", "breastfeed", "lactat", "nursing")),

    # -- fixed: never resolves ---------------------------------------------
    _v("sex", "fixed", "", ("male", "female", "men", "women", "sex", "gender")),
    _v("histology", "fixed", "",
       ("nsclc", "non-small cell", "non small cell", "squamous", "adenocarcinoma",
        "non-squamous", "nonsquamous", "histolog", "cytolog")),
    _v("stage", "fixed", "", ("stage", "metastatic", "advanced", "recurrent", "unresectable", "distant metasta",
                              "systemic metasta", "m0")),
    _v("egfr_mutation", "fixed", "", ("egfr", "epidermal growth factor")),
    _v("alk_fusion", "fixed", "", ("alk", "anaplastic lymphoma")),
    _v("ros1_fusion", "fixed", "", ("ros-1",)),
    _v("kras_g12c", "fixed", "", ("kras", "g12c")),
    _v("braf_v600e", "fixed", "", ("braf", "v600")),
    _v("met_exon14", "fixed", "", ("met", "exon 14", "ex14")),
    _v("ret_fusion", "fixed", "", ("ret",)),
    _v("her2_mutation", "fixed", "", ("her2", "erbb2")),
    _v("ntrk_fusion", "fixed", "", ("ntrk",)),
    _v("ras_mutation", "fixed", "", ("kras", "k-ras", "ras", "kirsten"), "any KRAS or RAS mutation, G12C included"),
    _v("driver_mutation", "fixed", "", ("driver", "actionable", "targetable", "oncogenic", "aga", "agas"),
       "any mutation with a targeted drug, EGFR and ALK included"),
    _v("brain_metastases", "fixed", "", ("brain", "intracranial", "cerebral", "meningeal"), "metastases in the brain, treated or not"),
    _v("lung_surgery_planned", "fixed", "", ("lobectom", "segmentectom", "resection", "pneumonectom", "surgical candidate",
                                             "surgery"), "an operation on the lung is planned"),
    _v("pd_l1_tps", "fixed", "%", ("pd-l1", "pdl1", "pd l1", "tps", "tumor proportion")),
    _v("prior_lines", "fixed", "lines",
       ("prior", "previous", "line", "regimen", "treatment-naive", "treatment naive",
        "treatment-naïve", "naive", "naïve",
        "untreated", "newly diagnosed", "standard treatment", "standard therap", "standard of care", "standard systemic", "first-line", "first line", "second-line", "undergone any", "received any")),
    _v("prior_immunotherapy", "fixed", "",
       ("pd-1", "pd-l1", "pd1", "pdl1", "ctla", "immune checkpoint", "checkpoint inhibitor",
        "ici", "icis", "immunotherapy", "pembrolizumab", "nivolumab", "atezolizumab",
        "durvalumab", "cemiplimab", "tislelizumab", "sintilimab", "camrelizumab",
        "toripalimab", "ipilimumab", "tremelimumab")),
    _v("prior_platinum", "fixed", "", ("platinum", "cisplatin", "carboplatin")),
    _v("prior_egfr_tki", "fixed", "",
       ("egfr-tki", "egfr tki", "osimertinib", "gefitinib", "erlotinib", "afatinib",
        "tyrosine kinase inhibitor")),
    _v("prior_docetaxel", "fixed", "", ("docetaxel",)),
    _v("measurable_disease", "fixed", "", ("measurable", "recist")),
    _v("interstitial_lung_disease", "fixed", "",
       ("interstitial lung", "ild", "pneumonitis", "pulmonary fibrosis")),
    _v("autoimmune_disease", "fixed", "", ("autoimmune",)),
    _v("hiv", "fixed", "", ("hiv", "human immunodeficiency")),
    _v("hepatitis_b", "fixed", "", ("hepatitis b", "hbv", "hbsag")),
    _v("hepatitis_c", "fixed", "", ("hepatitis c", "hcv")),
)}

KINDS = ("fixed", "timed", "mutable")

# What values each variable can take. A record outside its variable's domain
# cannot be matched correctly whatever its source says: "stage == nsclc" fails
# every patient. Swapping a correct record's variable for another of the same
# kind produced exactly these, and the verifier let six through.
CATEGORY_VALUES = {
    "sex": ("male", "female"),
    "histology": ("nsclc", "sclc", "squamous", "non-squamous", "adenocarcinoma", "large cell", "solid tumor"),
    "stage": ("I", "IA", "IB", "II", "IIA", "IIB", "III", "IIIA", "IIIB", "IIIC", "IV", "IVA", "IVB", "IVC",
              "metastatic", "unresectable", "advanced", "locally advanced", "recurrent"),
}
PRESENCE = {"egfr_mutation", "alk_fusion", "ros1_fusion", "kras_g12c", "braf_v600e", "met_exon14", "ret_fusion",
            "her2_mutation", "ntrk_fusion", "ras_mutation", "driver_mutation", "lung_surgery_planned", "brain_metastases", "prior_immunotherapy", "prior_platinum", "prior_egfr_tki",
            "prior_docetaxel", "measurable_disease", "interstitial_lung_disease", "autoimmune_disease", "hiv",
            "hepatitis_b", "hepatitis_c", "brain_metastases_active", "pregnant"}

# Which way a healthy value lies. Trials set a floor for the first group and a
# ceiling for the second.
MORE_IS_BETTER = {"anc", "platelets", "hemoglobin", "albumin", "creatinine_clearance", "lvef_percent",
                  "karnofsky", "life_expectancy_weeks"}
LESS_IS_BETTER = {"serum_creatinine", "bilirubin", "ast_alt", "qtc_ms", "ecog"}
# Limits a patient could be on either side of, in the variable's own unit.
POSSIBLE = {"anc": (0.1, 10), "platelets": (5, 500), "hemoglobin": (4, 18), "albumin": (1, 6),
            "creatinine_clearance": (5, 150), "serum_creatinine": (0.5, 10), "bilirubin": (0.5, 10),
            "ast_alt": (1, 25), "qtc_ms": (350, 600), "lvef_percent": (20, 80)}

# Two measures of one thing, which trials offer as "A or B".
EITHER_OF = {"serum_creatinine": "creatinine_clearance", "creatinine_clearance": "serum_creatinine",
             "ecog": "karnofsky", "karnofsky": "ecog"}

ELAPSED_TIME = {name for name, v in VARIABLES.items()
                if v.kind == "timed" and name != "age_years"}
ALWAYS_LOWER_BOUND = {"washout_steroid_days", "washout_investigational_days",
                      "washout_live_vaccine_days", "days_since_cardiac_event",
                      "days_since_other_malignancy"}


@dataclass
class Criterion:
    polarity: str              # inclusion | exclusion
    variable: str
    operator: str
    value: object = None
    unit: str = ""
    raw: str = ""
    confidence: float = 1.0
    # Which therapies a washout applies to. "Immunotherapy within 28 days" does
    # not apply to someone whose last treatment was a targeted pill, and
    # "radical radiotherapy within 3 months" does not apply to palliative
    # radiotherapy to a rib. None means it applies to any.
    qualifier: list | None = None
    source: str = ""           # which extractor produced it
    verified: bool | None = None
    verify_reasons: list[str] = field(default_factory=list)
    line: int | None = None    # the line of the trial's text it came from
    # "Within 4 weeks or 5 half-lives, whichever is shorter": the half-life
    # count and which of the two windows applies. None when not stated.
    half_lives: float | None = None
    half_life_rule: str | None = None   # "shorter" | "longer"
    # "Creatinine ≤ 1.5 x ULN or creatinine clearance ≥ 50 mL/min": one of the
    # two on this line is enough. The only "or" a record can hold.
    either: bool = False

    @property
    def kind(self) -> str:
        spec = VARIABLES.get(self.variable)
        if self.variable == "age_years" and self.inclusion_form()[0] in ("<=", "<"):
            return "fixed"         # a maximum age never resolves
        return spec.kind if spec else "fixed"

    def inclusion_form(self) -> tuple[str, object]:
        """The rule as an inclusion requirement: (operator, value).

        Records stay literal, so the verifier can check them against their
        sentence and labels compare like with like. Interpretation happens
        here, once, and for time-since variables it is not plain negation.

        Under an exclusion heading, "must be off corticosteroids for at least
        14 days" and "other malignancy unless disease-free for >= 2 years"
        state the exception that makes a patient eligible. Negating them read
        as "eligible only if steroids were taken in the last 14 days", and the
        first full run ruled a fictional patient who had never taken steroids
        out of 114 trials. No trial excludes people for having stopped a
        treatment long ago, so a lower bound on elapsed time is the
        requirement whichever section it sits in.

        For steroids, investigational agents, live vaccines, cardiac events
        and other cancers, no trial requires recent exposure either, so the
        requirement is always a lower bound. Systemic therapy, radiotherapy and
        surgery keep an inclusion upper bound, because consolidation and
        adjuvant trials do require a recent treatment.
        """
        op = self.operator
        if self.variable in ELAPSED_TIME and self.polarity == "exclusion" and op in (">=", ">"):
            return op, self.value                     # the exception, read as the requirement
        if self.polarity == "exclusion":
            op = NEGATE.get(op, op)
        if self.variable in ALWAYS_LOWER_BOUND and op in ("<", "<="):
            op = ">=" if op == "<" else ">"
        return op, self.value

    def as_dict(self) -> dict:
        out = asdict(self)
        out["kind"] = self.kind
        return out

    @staticmethod
    def from_dict(row: dict) -> "Criterion":
        keep = {k: row[k] for k in ("polarity", "variable", "operator", "value",
                                    "unit", "raw", "confidence", "qualifier", "source",
                                    "verified", "verify_reasons", "line", "half_lives", "half_life_rule", "either")
                if k in row}
        return Criterion(**keep)


def validate(record: dict) -> list[str]:
    """Schema problems with a record, as plain sentences. Empty means valid."""
    problems = []
    if record.get("polarity") not in ("inclusion", "exclusion"):
        problems.append(f"polarity {record.get('polarity')!r} is not inclusion or exclusion")
    if record.get("variable") not in VARIABLES:
        problems.append(f"variable {record.get('variable')!r} is not in the schema")
    if record.get("operator") not in OPERATORS:
        problems.append(f"operator {record.get('operator')!r} is not one of {OPERATORS}")
    if record.get("operator") in (">=", "<=", ">", "<"):
        if not isinstance(record.get("value"), (int, float)) or isinstance(record.get("value"), bool):
            problems.append("a comparison needs a numeric value")
    variable, op, value = record.get("variable"), record.get("operator"), record.get("value")
    if variable in CATEGORY_VALUES:
        if op not in ("in", "not in", "==", "!="):
            problems.append(f"{variable} takes a list of values, so {op} does not apply")
        else:
            allowed = {v.lower() for v in CATEGORY_VALUES[variable]}
            bad = [str(v) for v in (value if isinstance(value, list) else [value]) if str(v).lower() not in allowed]
            if bad:
                problems.append(f"{', '.join(bad)} is not a value of {variable}")
    elif variable in PRESENCE:
        if op not in ("present", "absent"):
            problems.append(f"{variable} is present or absent, so {op} does not apply")
    elif variable in VARIABLES and op in ("present", "absent", "in", "not in"):
        problems.append(f"{variable} is a number, so {op} does not apply")
    if not str(record.get("raw", "")).strip():
        problems.append("raw is empty; every record must carry its source sentence")
    confidence = record.get("confidence", 1.0)
    if not isinstance(confidence, (int, float)) or not 0.0 <= confidence <= 1.0:
        problems.append("confidence must be a number between 0 and 1")
    return problems
