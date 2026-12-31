# Nearmiss

Nearmiss reads the entry rules of 1,087 lung cancer trials that are looking for patients, and finds the ones that are turning a particular patient away only because something happened too recently. For each of those it gives the day the wait is over, the sentence in the trial's own rules that sets the wait, and the sum behind the date.

![The Nearmiss page for Dana R., an invented patient, on 7 November 2026. The headline says 85 trials turn her away today only because it is too soon, and the first opens the next day. Under it a chart of yellow bars runs from her last treatment to the day each group of trials opens, from 8 November to October 2027.](docs/page.png)

Each bar runs from the treatment that blocks a group of trials to the day those trials open. A separate AI agent that never saw the code judged 19 dates like these, drawn across the three invented patients, on the build in this repository. 15 were right, 1 was early, and 3 should not have been dates at all. In 6 of the 19, some other rule of the trial shuts the patient out anyway, so "only because it is too soon" is an upper bound. [What it found](#the-audits).

This is a prototype. It is not medical advice, no clinician has reviewed it, and all three patients in it are invented.

## What is measured here, and what is not

- **You can re-run this.** `python eval.py` scores the extractor against 60 criterion lines labelled by a separate AI agent that never saw it, puts the verifier against 769 corrupted rules, and matches all three patients against all 1,087 trials. `python -m pytest` runs 198 tests, 7 of which pin the numbers on this page to a real run of the whole pipeline.
- **You cannot re-run this.** The four independent audits below. Their verdict files are not in this repository, so for those numbers you have my summary and nothing to check it against.
- **This never ran at all.** The project was specified around a model reading the criteria, and `core/extract/model.py` has that path (`--extractor claude`). It has never been called with an API key, and there is no result from it in this repository. Every number on this page comes from the rule extractor instead.

## Try it

```
git clone https://github.com/Joshua-Anojulu/nearmiss
```

Then open `nearmiss/web/index.html` in a browser. There is nothing to install and no server to start: the page reads a data file that is already in the repository.

To build that file and the measurements yourself:

```
python build_web.py     # extract, verify and match all 1,087 trials, writes web/data.js (about 20 s)
python eval.py          # the extraction, verifier and matching numbers below, offline, no key (about 20 s)
python -m pytest        # 198 tests (about 20 s)
```

Python 3.10 or later and the standard library. `pytest` is needed for the tests, `anthropic` only for the model extractor that has never run. I ran all three commands on Python 3.10 and 3.13.

## What one patient sees

The three invented patients, as of 7 November 2026, against the same 1,087 trials:

| Patient | A yes/no search | Opens on a known date, next 12 months | Hinges on a lab value or score | Ruled out | First date |
|---|---|---|---|---|---|
| Dana R., 62, progressed on chemo-immunotherapy, last dose 14 days ago | 324 | 85 (89 counting later dates) | 25 | 649 | Sun 8 Nov 2026 |
| Marcus T., 55, EGFR-mutant, progressed on osimertinib 5 days ago | 282 | 57 (61) | 81 | 663 | Sun 8 Nov 2026 |
| Helen K., 76, untreated, ECOG 2, palliative radiotherapy 10 days ago | 120 | 1 (9) | 211 | 747 | Wed 11 Nov 2026 |

A yes/no search reports the first column and nothing else. Everything to the right of it is what Nearmiss adds.

Dana's first date is a phase 3 trial for non-squamous NSCLC progressing on pembrolizumab, which is her situation (NCT07660094). It asks for more than 14 days since cytotoxic chemotherapy. Her last dose was 24 October, so it opens on 8 November, the day after the search was run.

![One opening date on the page: Sunday 8 November, the AURORA trial. Under the title the protocol sentence "Cytotoxic chemotherapy: > 14 days from the last dose" is marked, then the sum, then the note "31 other criteria met, nothing left unchecked".](docs/trial.png)

Every trial on the page also says how many of its criteria were not checked, and why.

## How it works

1. **Split** (`core/criteria.py`). Each trial's free text becomes numbered lines, each under its inclusion or exclusion heading. Sponsors write those headings many ways ("Select Exclusion Criteria:", "4.2 Exclusion Criteria", "Participants are excluded from the study if any of the following criteria apply:"). 48 trials use one that a plain heading match misses, and until the second audit every exclusion in them was read as a requirement. Lines nested under "one of the following" or "with the following exceptions" are marked, because none of them is a requirement on its own: 151 trials have such a list, and reading each alternative separately demanded "no brain metastases" and "untreated brain metastases" of the same patient. Lines under a heading for one cohort ("Module 2 specific inclusion criteria") or for someone other than the patient ("Caregiver inclusion criteria") are marked the same way.

2. **Extract** (`core/extract/`). Rules turn each line into records: the variable (48 of them, from ECOG to time since radiotherapy), the comparison, the value and unit, which treatments a washout covers ("chemotherapy, radiotherapy, or surgery within 21 days" is three rules; "6 weeks for nitrosoureas" applies only to nitrosoureas), and the exact words it came from. 17,889 records over the 1,087 trials.

3. **Verify** (`core/verify.py`). A second reader, written separately so that it does not share the extractor's blind spots, checks every record against its own sentence. Is the quote there, is the number stated (allowing unit conversion), is it attached to this variable and not its neighbour, does the sentence's comparison match, is the value in the variable's domain, is it an age rather than a duration, is it one of several alternatives. It also refuses records that read their sentence correctly but cannot be applied to this patient: a limit for one part of a trial ("≤75 years old (stage Ia)"), or a rule for a cohort with another cancer in a basket trial. A record that fails any check is never used for or against anyone. It becomes "not checked". 1,848 of the 17,889 records fail, 10.3%.

4. **Match** (`core/match.py`). Each verified record is a pass, a fail or unknown. A fail is sorted by what would have to happen for it to stop failing. Time passing (a washout, an interval since another cancer, a minimum age) gives a date; a lab value or performance score might change but gets no date; anything else will not change. A washout counts only the treatments it covers: a cell therapy washout does not apply to pembrolizumab, a palliative radiotherapy rule does not apply to radical radiotherapy, and a drug given its own window ("EGFR TKIs within 7 days") is not also held by a general one on the same line. "Within 2 weeks or 5 half-lives, whichever is shorter" is worked out per drug from `data/half_lives.csv`, taken from the US labels, so osimertinib (48 hours) clears in 10 days. Windows in months or years run to the calendar date, not to a count of days.

5. **Show** (`build_web.py`, `web/index.html`). A trial whose only failures are timing opens on the latest of their dates. The page leads with those dates.

The same path runs for the page, for `eval.py` and for the tests (`core/pipeline.py`), so none of them can be measuring something the others are not.

## Measured

### Extraction

60 criterion lines from 10 trials, drawn with a seed fixed before any extractor code existed. They were labelled by a separate AI agent working only from `data/LABELLING_GUIDE.md`, never shown the extractor. No clinician labelled them. The extractor was developed on the other 1,077 trials until the first measurement.

| | First run, held out | After fixes, same lines |
|---|---|---|
| Precision | 0.793 [0.62, 0.90] (23 of 29) | 0.919 [0.79, 0.97] (34 of 37) |
| Recall | 0.575 [0.42, 0.71] (23 of 40) | 0.850 [0.71, 0.93] (34 of 40) |
| Right operator and value, of those found | 23 of 23 | 34 of 34 |

Brackets are 95% Wilson intervals; 40 records is a small sample. Only the first column is a held-out estimate. The fixes after it were made by looking at its failures, and later fixes drew on every trial, including unlabelled lines of these 10. Recall by kind after the fixes: timing 10 of 10, lab and score 4 of 4, permanent 20 of 26.

`eval.py` prints every remaining failure. Three of the six misses are "male and female" read as no restriction rather than as a record about sex, which is by design, since it restricts nothing. Of the three spurious records, two read a condition on a subgroup as a rule for everyone. 36 requirements in those 60 lines cannot be held by the schema at all: rules joined by "or", conditions on a subgroup, requirements about consent or procedures.

### The verifier

On the extractor's own output for those lines, after fixes: of the 36 records it passed, 33 are right and 3 are spurious. In the first run it passed all 6 spurious records, so it is no substitute for a better extractor.

Then every correct labelled record was corrupted in each way the schema allows: operator, value, polarity, presence, an invented quote, and every swap to another variable of the same kind. 769 corruptions, 769 caught. That is a weaker result than it sounds. An earlier version of this test picked one swap per record with Python's `hash()`, which changes between runs, and reported 164 of 164. Made exhaustive it found 11 misses, and the domain check that closed them was written for those 11 records, so the 769 is measured on the records the fix was made for. The verifier also refuses 4 of the 40 correct records.

### The dates

I read every distinct timing rule behind a date for the three patients, 156 at the first pass. About 45 were wrong in recurring ways: ages read as washouts ("Age ≥18 years and suitable for surgery" became 18 years since surgery), co-listed treatments reduced to the one nearest the duration, which gave dates up to a week early, rules about one drug family applied to all therapy, lengths of exposure ("received a PD-1 inhibitor for at least 12 weeks") read as waits, treatments for HIV or angina read as cancer therapy. Each pattern is fixed and has a test. That pass graded my own work, so it is not an estimate of accuracy. The audits below are.

### The audits

Four audits by separate AI agents that never saw the code. Each was given the trials' text, the profiles and the system's conclusions, with the sample drawn by a seed fixed before the results were seen. The numbers are always those of the build the auditor saw, and each round of fixes came after.

| | Dates right | Permanent rule-outs that held | Shown as open today, and really open |
|---|---|---|---|
| First, 65 verdicts, one rule at a time | 16 of 25 | 19 of 25 | not judged |
| Second, 50 verdicts, whole trials | 16 of 20 | 12 of 15 | 3 of 15 |
| Third, 50 verdicts, trials not seen before | 12 of 20 | 10 of 15 | 4 of 15 |
| Fourth, 49 verdicts, on the build in this repository | 15 of 19 | 12 of 15 | 3 of 15 |

The first audit also judged 15 decisions that a washout does not cover this patient's treatment, and found 9 of them right. It had a flaw of my own making: each item showed one rule, and when a sentence holds several ("chemotherapy, targeted therapy or radiation within 21 days") the system stores the others separately, where the judge could not see them. Six of its seven "too lenient" verdicts were covered by a sibling rule. The later audits judge whole trials instead.

What the audits kept finding, in order of how much it mattered:

- **Dates that should not be dates.** An age limit shown as a birthday, a five-year window after gastrointestinal surgery applied to an operation for breast cancer, a radiotherapy rule for curative-intent courses applied to a palliative one. Most of the fourth audit's four wrong dates are of this kind.
- **Criteria the system misses, so a trial shows as open when it is not.** Stage written without a number ("T1N0M0", "no systemic metastasis"), new wordings of "no prior systemic therapy", cohort structures where no part fits the patient, and requirements the schema cannot hold at all ("an actionable driver mutation", "scheduled for lobectomy").
- **Rules for one part of a trial applied to the whole of it**, lists read as one item ("adenocarcinoma or squamous cell carcinoma" read as squamous only), and half-life clauses where the sentence does not say which window wins.

Everything the schema can hold is fixed, with a test named after the audit that found it. On the fixed build the second audit's trials agree with the auditor on 47 of 50 and the third audit's on 45 of 50, but those are my check of my own fixes, so they are not estimates. The fourth audit is.

A right date is not yet a trial that would take the patient. In 5 of the 20 dates of the second audit and 6 of the 19 of the fourth, a rule of another kind rules the patient out anyway, such as a required mutation the profile says they lack.

Read together: the dates are the strongest claim on the page, a permanent rule-out holds about four times in five, and "open today" is the weakest thing here. In the last audit 3 of 15 trials shown as open were clearly open, 6 more could not be settled from a profile at all, and 6 were not open. That is why the page leads with dates and labels "open today" as unchecked rather than as eligible.

## Limits

- The labels and the audits are by AI agents working from written guides, not by clinicians. A trial coordinator's reading would be the real test.
- The schema cannot hold requirements such as "an actionable driver mutation", "a known KRAS alteration", "scheduled for lobectomy" or "has received all appropriate therapies", so trials that rest on them can show as open.
- The schema has no "or" and no conditions. "Patients with treated brain metastases are eligible if stable for 4 weeks" sets a rule for some patients only. Such records are refused, so they count as not checked for everyone.
- "Open now" means no verified record rules the trial out. Criteria the profile does not cover, or that failed verification, are left unchecked, so it is an upper bound and not a promise.
- Washout dates come from the profile's last-dose dates. Half-lives are known for four drugs only. Everywhere else the doubtful reading is the one that pushes a date later, never earlier: an unknown half-life gets the stated window, a label with two half-lives (carboplatin: hours for the drug, days for bound platinum) gets the longer, "4 weeks (or 5 half-lives)" with no "whichever" gets the stated window, and a shorter window written for one kind of course at one site ("palliative radiation to the skeleton within 14 days") does not displace the general one.
- Dates more than 12 months away are listed separately. Most trials will have closed by then.
- The trials are a snapshot from 30 October 2026. Recruitment changes; a trial on this page may have closed.

## Data

`data/studies.json`: the ClinicalTrials.gov API v2 (`/api/v2/studies`), every study matching `query.cond=non-small cell lung cancer`, `filter.overallStatus=RECRUITING`, interventional. Data timestamp 2026-10-30, pulled 2026-10-31, 1,087 studies. The only changes to the text: HTML entities decoded until stable (the API returns some `>` as `&amp;amp;amp;gt;`), markdown backslash escapes removed, `<=` and `>=` written as `≤` and `≥`, `=` and `&` given surrounding spaces, runs of spaces collapsed, and 9 web links replaced with `[link removed]`. The full list is in the file's `normalisation` field.

`data/profiles/`: the three invented patients. Every fact in them was made up for this project. `data/half_lives.csv`: four drug half-lives with the label each comes from. `data/sigma.csv`: how much each lab value or score usually varies, used to rank "if a value changes" gaps so that a platelet gap and a creatinine gap are comparable. `data/label_task.json`, `data/labeled.json`, `data/LABELLING_GUIDE.md`: the held-out lines, their labels and the guide the labeller worked from.

## Files

```
build_web.py          page data: runs the pipeline, writes web/data.js
eval.py               every measurement above
core/criteria.py      lines, sections, lists of alternatives and exceptions
core/extract/         rule extractor by topic, and the model extractor that has never run
core/verify.py        the independent second reading
core/schema.py        variables, record format, domains
core/units.py         unit conversion
core/match.py         pass, fail, unknown; fixed, timed, mutable; dates
core/calendar.py      dates to calendar entries
core/pipeline.py      one path shared by the page, eval and the tests
web/index.html        the calendar page
web/data.js           built by build_web.py
tests/                198 tests, most named after the bug they pin
Nearmiss_one_page.pdf the one-page summary
```

`.github/workflows/check.yml` runs the tests, `eval.py` and `build_web.py` on Python 3.10 and 3.13 for every push to main and every pull request. No key, no network, nothing paid.

## How this was made

I set the project and its specification. Claude wrote the code, the evaluation, the page and this README in one session under my direction. Separate Claude agents did the checking: one labelled the held-out lines from the guide alone, without seeing the extractor, and four judged sampled verdicts from the sentences and profiles alone, without seeing the code. No clinician has reviewed any of it.
