# Nearmiss

Nearmiss reads the eligibility criteria of 1,087 recruiting lung cancer trials and, for one patient, shows the day each trial that turns them away only because of timing will open, with the protocol sentence and the arithmetic behind every date.

A yes/no trial search answers "can this patient enroll today?". For someone two weeks out from chemotherapy, most of the honest answers are "not yet": a four-week washout, a radiotherapy interval, a birthday. Those trials come back as "no" and vanish. Nearmiss keeps them and puts them on a calendar.

## What it shows

Three invented patients, as of 7 November 2026, against the same 1,087 trials:

| Patient | A yes/no search | Open on a known date (next 12 months) | Hinge on a lab value or score | Ruled out | First date |
|---|---|---|---|---|---|
| Dana R., 62, progressed on chemo-immunotherapy, last dose 14 days ago | 324 | 85 (89 including later dates) | 25 | 649 | Sun 8 Nov 2026 |
| Marcus T., 55, EGFR-mutant, progressed on osimertinib 5 days ago | 282 | 57 (61) | 81 | 663 | Sun 8 Nov 2026 |
| Helen K., 76, untreated, ECOG 2, palliative radiotherapy 10 days ago | 120 | 1 (9) | 211 | 747 | Wed 11 Nov 2026 |

Dana's first date is a phase 3 trial for non-squamous NSCLC progressing on pembrolizumab, her exact situation (NCT07660094). It requires more than 14 days since cytotoxic chemotherapy; her last dose was 24 October, so it opens on 8 November. A yes/no search run on 7 November says no.

For each date the page quotes the sentence the rule was read from, marks the words, and shows the sum: "24 Oct, last dose of carboplatin and pemetrexed, plus 15 days: clears Sun 8 Nov". Every trial also lists what was not checked and why.

## Run it

```
python build_web.py     # extract, verify and match all 1,087 trials; writes web/data.js (about 25 s)
open web/index.html      # opens from disk, no server
python eval.py           # the extraction, verifier and matching numbers below, offline, no key
python -m pytest         # 191 tests
```

Python 3.10 or later, standard library only. `pytest` runs the tests; `anthropic` is needed only for the optional model extractor (`python eval.py --extractor claude`, key read from `ANTHROPIC_API_KEY`).

## How it works

1. **Split** (`core/criteria.py`). Each trial's free-text criteria become numbered lines, each under its inclusion or exclusion heading. Sponsors write those headings many ways ("Select Exclusion Criteria:", "4.2 Exclusion Criteria", "Participants are excluded from the study if any of the following criteria apply:"); until the second audit, 43 trials' exclusions were read as inclusions because of this. Lines nested under "one of the following" or "with the following exceptions" are marked, because none of them is a requirement on its own: 111 trials have such lists, and reading each alternative separately demanded "no brain metastases" and "untreated brain metastases" of the same patient. So are lines under a heading for one cohort ("Module 2 specific inclusion criteria") or for someone other than the patient ("Caregiver inclusion criteria").
2. **Extract** (`core/extract.py`). Rules turn each line into records: the variable (48 of them, from ECOG to time since radiotherapy), the comparison, the value and unit, which treatments a washout covers ("chemotherapy, radiotherapy, or surgery within 21 days" is three rules; "6 weeks for nitrosoureas" applies only to nitrosoureas), and the exact words it came from. An optional model extractor (Claude) produces the same records through the same schema; no number in this README uses it.
3. **Verify** (`core/verify.py`). A second reader, written separately so it does not share the extractor's blind spots, checks every record against its own sentence: is the quote there, is the number stated (allowing unit conversion), is it attached to this variable and not its neighbour, does the sentence's comparison match, is the value in the variable's domain, is it an age rather than a duration, is it one of several alternatives. It also refuses records that read their sentence correctly but cannot be applied to this patient: a limit for one part of a trial ("≤75 years old (stage Ia)", "Cohort 1: ..."), or a rule for a cohort with another cancer in a basket trial. A record that demands recent treatment, and so rules out everyone treated longer ago or never, is refused when its sentence is about a tissue sample, a permission, one of several alternatives or a condition. A record that fails any check is never used for or against a patient: it becomes "not checked". 1,848 of 17,889 records (10.3%) fail.
4. **Match** (`core/match.py`). Each verified record is a pass, a fail or unknown for the patient. A fail is classified by what would have to happen for it to stop failing: time passing (a washout, an interval since another cancer, a minimum age) gives a date; a lab value or performance score might change but gets no date; anything else will not change. A washout counts only the treatments it covers: a cell-therapy washout does not apply to pembrolizumab, a palliative radiotherapy rule does not apply to radical radiotherapy. "Within 2 weeks or 5 half-lives, whichever is shorter" is worked out per drug from the half-lives in `data/half_lives.csv`, taken from the US labels; osimertinib (48 hours) clears in 10 days. A drug that is not in the table, or a sentence that does not say which window wins ("21 days (or 5 half-lives)"), gets the stated window. A drug or class given its own window ("EGFR TKIs within 7 days") is not also held by a general one on the same line or by "any other systemic therapy"; a shorter window or an exemption for palliative radiotherapy leaves the general window to the other courses. Windows in months or years run to the calendar date.
5. **Show** (`build_web.py`, `web/index.html`). A trial whose only failures are timing opens on the latest of their dates. The page leads with those dates.

## Measured

The extraction, verifier and matching numbers are printed by `eval.py`. The audits are summarised from their verdict files, which are not part of this repository.

### Extraction

60 criterion lines from 10 trials, drawn with a seed fixed before any extractor code existed. They were labelled by a separate AI agent working only from `data/LABELLING_GUIDE.md`, never shown the extractor. They were not labelled by a clinician. The extractor was developed on the other 1,077 trials until the first measurement.

| | First run, held out | After fixes, same lines |
|---|---|---|
| Precision | 0.793 [0.62, 0.90] (23 of 29) | 0.919 [0.79, 0.97] (34 of 37) |
| Recall | 0.575 [0.42, 0.71] (23 of 40) | 0.850 [0.71, 0.93] (34 of 40) |
| Right operator and value, of those found | 23 of 23 | 34 of 34 |

Brackets are 95% Wilson intervals; 40 records is a small sample. Only the first column is a held-out estimate: the fixes after it were made by looking at its failures, and later fixes drew on every trial, including unlabelled lines of these 10. Recall by kind after fixes: timing 10 of 10, lab and score 4 of 4, permanent 20 of 26.

Every remaining failure:

- Missed, 3 times: "male and female" read as no restriction rather than as a sex record (by design: it restricts nothing).
- Missed: "No prior (or up to one course of chemotherapy) systemic therapy for advanced urothelial carcinoma, or disease progression more than 12 months..." (a prior-lines rule with an exception).
- Missed, twice: "Solid tumors including NSCLC for which standard therapy has failed": the labeller recorded "solid tumor" histology and at least one prior line. The second is an inference; the verifier refuses it too, as nothing in the sentence counts lines.
- Spurious: "Patients with pre-existing meningeal metastases" read as active brain metastases.
- Spurious: "progressive disease during first-line osimertinib-chemotherapy" read as requiring a prior EGFR inhibitor. Arguably correct; the labeller left it out.
- Spurious: "subjects with NSCLC with documented actionable genetic alterations must have failed..." read as an NSCLC histology requirement; it is a condition on a subgroup.

36 requirements in the 60 lines cannot be held by the schema at all: rules joined by "or", conditions on a subgroup, requirements about consent or procedures.

### The verifier

On the extractor's own output for those lines, after fixes: of 36 records it passed, 33 are correct and 3 are spurious; the 1 it refused reads its sentence correctly but is a rule for a bladder-cancer cohort, which cannot apply to a lung cancer patient. In the first run it passed all 6 spurious records, so it is no substitute for a better extractor.

Planted errors: each correct labelled record was corrupted in every way the schema allows (operator, value, polarity, presence, an invented quote, and every swap to another variable of the same kind), 769 corruptions in all. An earlier version of this test picked one swap per record with Python's `hash()`, which changes between runs; it reported 164 of 164 caught. Made exhaustive, it found 11 misses (758 of 769): values outside the variable's domain ("stage == nsclc") and "Active Hepatitis B" relabelled as hepatitis C because the next clause names C. After adding domain checks it catches 769 of 769, but that is measured on the same records the fix was made for. It refuses 4 of the 40 correct records: the inferred "at least one prior line" above, the two bladder-cancer cohort rules, and "solid tumors including NSCLC", which its line labels as Part 1's rule only.

### The dates

I read every distinct timing rule behind a date for the three patients (156 at the first pass). About 45 were wrong in recurring ways: ages read as washouts ("Age ≥18 years and suitable for surgery" became 18 years since surgery), co-listed treatments reduced to the one nearest the duration, which gave dates up to a week early, rules about one drug family (nitrosoureas, traditional Chinese medicine, MET inhibitors) applied to all therapy, exposure lengths ("received a PD-1 inhibitor for at least 12 weeks") read as waits, treatments for HIV, angina or appetite read as cancer therapy. Each pattern is fixed and has a test. That audit graded my own fixes, so it is not an estimate of accuracy; the independent audit below is.

### Independent audits

Four audits by separate AI agents that never saw the code, each given the trials' text, the profiles and the system's conclusions, with samples drawn by a seed fixed before the results were seen. Each found real errors; each round of fixes is listed, and the numbers are always those of the build the auditor saw.

**First audit, per rule (65 verdicts).** 44 correct, 16 wrong, 5 unclear: 16 of 25 dates, 19 of 25 permanent rule-outs and 9 of 15 "this washout does not apply" decisions were right. Of the 16 wrong, 9 were too strict and 7 too lenient. The design had a flaw: each item showed one rule, and when a sentence holds several ("chemotherapy, targeted therapy or radiation within 21 days"), the system stores the others as separate rules. For 6 of the 7 too-lenient verdicts, a sibling rule covered what the judge said was missing, and the trial's date was the one the judge computed; the seventh was a real miss ("Absence of previous treatment for ... metastatic NSCLC" was not read as first-line only). The too-strict errors were real: "Not NSCLC" read backwards, "with or without platinum" read as "without", a pancreatic-cohort rule and a phase-Ia-only age cap applied to a lung patient, QT-prolonging drugs read as cancer therapy, and "whichever is shorter" half-life clauses ignored. All are fixed, with tests.

**Second audit, per trial (50 verdicts).** This judged whole trials: whether the date is right, whether a permanent rule-out holds, whether a trial shown as open really is. Of 20 dates, 16 were right; 2 were too early (a "whichever longer" half-life clause and "within the shorter of 5 half-lives or 4 weeks" were missed) and 2 too late ("2 weeks or 3 half-lives, whichever is shorter" read without the half-lives, and a 7-day window for palliative radiotherapy inside a 2-week rule). In 5 of the 20, a criterion of another kind rules the patient out anyway, such as a required mutation the profile says they lack. Of 15 permanent rule-outs, 12 held; the 3 that did not were an anti-PD-L1 washout read as a lifetime ban on immunotherapy, "must not have received" under an exclusion heading read backwards, and a cohort-1 rule applied to the whole trial. Of 15 trials shown as open today, only 3 were open: 7 were ruled out by criteria the system missed, 1 was held by a timing rule it had refused, and 4 hinged on facts the profiles do not record. The 7 misses were stage written as "Stage 1", "stage Ⅱ, ⅢA" or "stage (9th edition: IB-IIIB)", "KPS >/ = 70", "Prior/concomitant therapy for stage IV disease", and two requirements the schema cannot hold ("an actionable driver mutation", "a known KRAS alteration"). "Open today" was the weakest claim on the page.

Fixed after it, with tests: every miss the schema can hold. Fixing them turned up a bigger bug, the 43 trials with unrecognised exclusion headings above. Negated windows ("no live vaccine within 30 days", "must not have received ... within 21 days") are now read as waiting periods, and records demanding recent treatment are refused when the sentence is about something else. On the fixed build, the 50 audited trials agree with the auditor on 47; the other 3 are the two schema gaps and one washout the verifier refuses by design ("chemotherapy ... 28 days before first dose" states no comparison). That is my check of my own fixes, so it is not an estimate.

**Third audit, per trial (50 verdicts, stratified by patient, none of the trials seen before).** Run on the build with the fixes above. Of 20 dates, 12 were right: 3 were two days early (a five-year window counted as 1,825 days, across two leap days), 3 too late (a general washout applied to osimertinib when the trial gives EGFR inhibitors or small molecules their own shorter window, and "21 days (or 5 half-lives)" read with the stated window, which the auditor read as the shorter), and 2 were not timing questions at all (radiotherapy rules for curative-intent treatment, or that exempt palliative courses, applied to palliative radiotherapy). Of 15 permanent rule-outs, 10 held: 2 read "adenocarcinoma or squamous cell carcinoma" as squamous only, 1 applied a rule for Parts 3 to 5 to the whole trial, 1 read "treatment naive or have received prior standard therapy" as first-line only, and 1 is a judgement call on a "locally advanced" trial that admits controlled metastases. Of 15 trials shown as open today, 4 were open, 8 were ruled out by criteria the system missed, 1 was held by a washout written "within a period of 28 days", and 2 hinged on facts the profiles do not record. The 8 misses were mostly stage written without a stage number ("T1N0M0", "no systemic metastasis", "At stage II-IIIA" with no cancer named), "no prior systemic therapy" in new wordings, and two the schema cannot hold (a planned lobectomy; "has received all appropriate systemic therapies").

Fixed after it, with tests: calendar years, every histology in a list, rules for named parts, drugs with their own window, curative-intent and palliative-exempt radiotherapy, stage IV by "distant metastasis" or M0, and the new first-line wordings. Stage words beside a stage number ("unresectable locally advanced (stage III)") now qualify the stage instead of standing as alternatives to it. On the fixed build, the third audit's 50 trials agree with the auditor on 45, and the second audit's on 47. The 5 left are two schema gaps, one rule refused by design, the "or 5 half-lives" policy and the "locally advanced" judgement call. Again my own check; the fourth audit below measures the build as shipped.

**Fourth audit, per trial (49 verdicts, stratified by patient, none of the trials seen before), on the build as shipped.** No code has changed since. Of 19 dates, 15 were right. One was early: "within 4 weeks ... or within 5 half-lives" with no "whichever", which the auditor read as both windows applying (110 days for pembrolizumab) and the rule here reads as the stated 4 weeks. Three were not timing questions: two age limits shown as birthdays (an "over 70, after discussion with the medical monitor" allowance, and the lower end of a 65 to 85 age range in a trial of exercise before lung surgery) and a five-year window after gastrointestinal surgery applied to an operation for breast cancer. In 6 of the 19, a criterion of another kind rules the patient out anyway. Of 15 permanent rule-outs, 12 held: two applied a colorectal cohort's rule to a lung cancer patient, and one read a line about second cancers as a stage rule; in two of the three, other criteria still rule the patient out. Of 15 trials shown as open today, 3 were open and 6 hinged on facts the profiles do not record (a planned treatment, a symptom score, a spinal lesion); 5 were ruled out by criteria the system missed (a required mutation subtype, cohort structures where no part fits, an early-stage radiotherapy trial, a squamous-only escalation phase, an exclusion of exon 19 deletions) and 1 was held by a washout it missed.

Read together: the dates are the strongest claim, and most of their misses were dates that should not have been dates at all. A permanent rule-out holds about four times in five. "Open today" is an upper bound in fact as well as in name: in the last audit, 3 of 15 were clearly open and 6 more could not be settled from a profile. That is why the page leads with dates and labels "open today" as unchecked, not as eligible.

## Limits

- The labels and the audits are by AI agents working from written guides, not by clinicians. A coordinator's reading would be the real test.
- The schema cannot hold requirements such as "an actionable driver mutation", "a known KRAS alteration", "scheduled for lobectomy" or "has received all appropriate therapies", so trials that rest on them can show as open.
- The schema has no "or" and no conditions. "Patients with treated brain metastases are eligible if stable for 4 weeks" sets a rule for some patients only; such records are refused, so they count as not checked for everyone.
- "Open now" means no verified record rules the trial out. Criteria the profile does not cover, or that failed verification, are left unchecked, so it is an upper bound, not a promise. Every trial on the page says how many of its criteria were not checked.
- Washout dates come from the profile's last-dose dates. Half-lives are known for four drugs only; for anything else the stated window is used, which can only make a date later than the true one. Where a label gives two half-lives (carboplatin: hours for the drug, days for bound platinum) the longer is used, for the same reason.
- When a shorter window is given for one kind of course and also one site ("palliative radiation to the skeleton within 14 days"), the general window still applies to that kind of course, so those dates can be late. Only a palliative window with no site is read as an exception.
- "4 weeks (or 5 half-lives)" with no "whichever" gets the stated window. An auditor read one such sentence as the shorter of the two; the date here is then late, never early.
- Dates more than 12 months away are listed separately; most trials will have closed by then.
- The patients are invented. Nothing here is medical advice; a trial's own team decides eligibility.

## Data

`data/studies.json`: the ClinicalTrials.gov API v2 (`/api/v2/studies`), every study matching `query.cond=non-small cell lung cancer`, `filter.overallStatus=RECRUITING`, interventional, data timestamp 2026-10-30, pulled 2026-10-31: 1,087 studies. The only changes to the text: HTML entities decoded until stable (the API returns some `>` as `&amp;amp;amp;gt;`), markdown backslash escapes removed, `<=` and `>=` written as `≤` and `≥`, `=` and `&` given surrounding spaces, runs of spaces collapsed, and 9 web links replaced with `[link removed]`. The full list is in the file's `normalisation` field.

`data/profiles/`: the three invented patients. `data/half_lives.csv`: four drug half-lives with the label each comes from. `data/sigma.csv`: how much each lab value or score usually varies, used to rank "if a value changes" gaps so a platelet gap and a creatinine gap are comparable. `data/label_task.json`, `data/labeled.json`, `data/LABELLING_GUIDE.md`: the held-out lines, their labels and the guide the labeller worked from.

## Files

```
build_web.py         page data: runs the pipeline, writes web/data.js
eval.py              every measurement above
core/criteria.py     lines, sections, lists of alternatives and exceptions
core/extract.py      rule extractor, optional model extractor
core/verify.py       the independent second reading
core/schema.py       variables, record format, domains
core/units.py        unit conversion
core/match.py        pass, fail, unknown; fixed, timed, mutable; dates
core/calendar.py     dates to calendar entries
core/pipeline.py     one path shared by the page, eval and tests
web/index.html       the calendar page
web/data.js          built by build_web.py
tests/               191 tests, most named after the bug they pin
Nearmiss_one_page.pdf  the one-page summary
```

## How this was made

Joshua Anojulu set the project and its specification. Claude (Anthropic's AI model) wrote the code, the evaluation, the page and this README in an agentic session under his direction. Further, separate Claude agents did the checking: one labelled the held-out lines from the guide alone, without seeing the extractor; four judged sampled verdicts from the sentences and profiles alone, without seeing the code. No clinician has reviewed the output.
