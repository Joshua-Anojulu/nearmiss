# Labelling guide: eligibility criteria to records

You are producing ground truth. An extractor will be scored against your labels,
so label what each sentence says, not what you think a tool would produce.

## The unit of work

`data/label_task.json` holds 10 trials. For each trial you get its full
eligibility text with line numbers, and 6 lines to label. Read the full text for
context (mainly to know whether a line sits under the inclusion or the exclusion
heading), but label only the 6 selected lines.

**Label each selected line exhaustively.** Every criterion in the line that fits
the schema below becomes one record. A line can produce zero records (consent,
contraception, "willing to comply"), one, or several ("ANC ≥ 1.5 × 10^9/L,
platelets ≥ 100 × 10^9/L, hemoglobin ≥ 9 g/dL" is three). A line with zero
records still needs an entry, with an empty list. Those empty lines are what make
it possible to measure false positives.

## A record

```json
{
  "polarity": "inclusion" | "exclusion",
  "variable": "one of the names below",
  "operator": ">=" | "<=" | ">" | "<" | "==" | "in" | "absent" | "present",
  "value": 28,
  "unit": "days",
  "raw": "the part of the line this record comes from, copied exactly",
  "comment": "optional: anything awkward about this one"
}
```

**polarity** is the section the line sits under, never the line's wording. "Must
not have untreated brain metastases" under an inclusion heading is polarity
`inclusion`, operator `absent`.

**Encode what the sentence says, from the sentence's point of view.**
"Chemotherapy within 4 weeks before the first dose" under the exclusion heading
is `exclusion`, `washout_systemic_days`, `<`, `4`, `weeks`. Do not convert it into
the inclusion requirement it implies; the scorer does that for both sides.

**value and unit as stated.** "4 weeks" is `4`, `"weeks"`, not 28 days. "1,500
/mm3" is `1500`, `"/mm3"`. "1.5 × ULN" is `1.5`, `"x ULN"`. The scorer converts
units, and copying them as written is less error-prone than converting by hand.

**Operators.**
- "≥", "at least", "no less than", "or more", "minimum" → `>=`
- "≤", "no more than", "not exceeding", "or less", "maximum" → `<=`
- "within N days/weeks" (of a dose, of surgery) → `<`
- "more than", "greater than", "over" → `>`; "less than", "under", "below" → `<`
- "ECOG 0-1" → `<=`, `1`. "ECOG 0 or 1" → `<=`, `1`. "ECOG 0, 1 or 2" → `<=`, `2`
- presence of a condition, mutation or prior therapy → `present`; its absence → `absent`
- a set of allowed values (stages, histologies) → `in`, with a list value

**Age.** "Age ≥ 18 years" → `age_years`, `>=`, `18`, `"years"`. "18 to 75 years"
is two records, `>=` 18 and `<=` 75.

## Variables

Timed (time since an event; value is a duration):

| name | the event |
|---|---|
| washout_systemic_days | last dose of any systemic anticancer therapy: chemotherapy, immunotherapy, targeted therapy, TKI, antibody, "anti-tumor treatment" |
| washout_radiotherapy_days | last radiotherapy |
| washout_surgery_days | last major surgery |
| washout_investigational_days | last investigational agent or device, or another interventional trial |
| washout_live_vaccine_days | last live vaccine |
| washout_steroid_days | last systemic corticosteroid or immunosuppressant |
| days_since_cardiac_event | myocardial infarction, unstable angina, stroke, arterial thrombosis, cardiac surgery |
| days_since_other_malignancy | diagnosis or treatment of another cancer ("no other malignancy within 5 years") |
| age_years | age |

Mutable (lab values, performance, things that change):

`ecog`, `karnofsky`, `life_expectancy_weeks` (record the unit as stated, e.g. 3 months),
`anc`, `platelets`, `hemoglobin`, `creatinine_clearance` (also eGFR), `serum_creatinine`,
`bilirubin`, `ast_alt`, `albumin`, `qtc_ms`, `lvef_percent`,
`brain_metastases_active` (untreated or symptomatic brain or CNS metastases), `pregnant`

Fixed:

`sex`, `histology` (value e.g. "nsclc", "squamous", "non-squamous", "adenocarcinoma"),
`stage` (value e.g. ["IIIB", "IIIC", "IV"] or "metastatic"),
`egfr_mutation`, `alk_fusion`, `ros1_fusion`, `kras_g12c`, `braf_v600e`, `met_exon14`,
`ret_fusion`, `her2_mutation`, `ntrk_fusion`,
`pd_l1_tps` (numeric, %),
`prior_lines` (number of prior lines of therapy, e.g. "at least one prior line" → `>=` 1;
"treatment-naive" → `==` 0),
`prior_immunotherapy`, `prior_platinum`, `prior_egfr_tki`, `prior_docetaxel`,
`measurable_disease`, `interstitial_lung_disease`, `autoimmune_disease`,
`hiv`, `hepatitis_b`, `hepatitis_c`

A lab threshold that applies only conditionally ("AST ≤ 5 × ULN if liver
metastases") is a record of its own with a comment saying what the condition is.

## When nothing fits

If a selected line contains a real eligibility requirement that no variable can
hold (a drug-interaction rule, "able to swallow tablets", a specific prior
surgery), do not force it into the nearest variable. Add the line's text to that
line's `unclassifiable` list instead. Those are data about where the schema falls
short, and they are as useful as the records.

## Output

Write `data/labeled.json`:

```json
{
  "labeller_notes": "anything about the task as a whole",
  "lines": [
    {"nct": "NCT...", "line": 14, "section": "inclusion",
     "text": "the line as given",
     "records": [ {...}, {...} ],
     "unclassifiable": []},
    ...
  ]
}
```

All 60 selected lines, in the order given, including the ones with no records.
