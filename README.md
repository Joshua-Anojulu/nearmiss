# Nearmiss

Some cancer trials turn a patient away today and could take them in two weeks, because the last treatment has to be a certain time ago. A search that answers yes or no leaves those trials out. Nearmiss reads the entry rules of 1,087 lung cancer trials that are looking for patients, and works out the day each one opens.

![The Nearmiss page for Dana, an invented patient. Its headline says that 79 trials turn her away today and the only reason found is that it is too soon. Below it, yellow bars run from her last treatment to the day each group of trials opens. The day moves from 7 November to 7 December, and one bar after another turns green: 66 of the 79 are open on 21 November.](docs/days.gif)

The dates are not perfect. In two blind checks 20 of 23 were right, and in 4 of the 23 the trial had another rule against the patient that Nearmiss had missed. [How that was checked](#how-good-it-is).

This is a prototype. It is not medical advice, no clinician has reviewed it, and all three patients in it are invented.

## Try it

```
git clone https://github.com/Joshua-Anojulu/nearmiss
```

Then open `nearmiss/web/index.html` in a browser. There is nothing to install and no server to start.

Drag the day and trials open. Or change the patient, and all 1,087 trials are matched again in the browser. Marcus has 92 platelets, just under the limit of 100 that many trials set. With 100, 40 more trials are open to him today and 16 more get a date:

![A sentence with boxes to fill in: "What if Marcus were 55, had his last dose 5 days ago and his radiotherapy 145 days ago, with 100 platelets and a performance score of 1?" Below it a bar divides the 1,087 trials: 260 open, 40 more than before, 67 open on a known date, 16 more, 9 hinge on a test result, 56 fewer, and 751 ruled out.](docs/what-if.png)

Every date shows the trial's own sentence that sets it, and the sum:

![One opening date on the page: Sunday 8 November, the AURORA trial. The sentence "Cytotoxic chemotherapy: > 14 days from the last dose" is marked, then the sum, 24 October plus 15 days, then the note "32 other rules met, none left unchecked".](docs/trial.png)

## What a yes/no search leaves out

The three invented patients on 7 November 2026, against the same 1,087 trials:

| Patient | Open today | Open on a known date | Hinge on a test result | Ruled out | First date |
|---|---|---|---|---|---|
| Dana R., 62, last chemotherapy and immunotherapy 14 days ago | 258 | 79 (80) | 4 | 745 | Sun 8 Nov 2026 |
| Marcus T., 55, stopped osimertinib 5 days ago, platelets 92 | 220 | 48 (51) | 65 | 751 | Sun 8 Nov 2026 |
| Helen K., 76, untreated, performance score 2 | 101 | 2 (5) | 127 | 854 | Wed 11 Nov 2026 |

Known dates are those within 12 months, in brackets all of them. A yes/no search shows the first column and nothing else.

## How it works

1. **Split** (`core/criteria.py`). A trial's rules are free text. It becomes numbered lines, each under its inclusion or exclusion heading. Sponsors write those headings many ways, and in 48 trials the exclusion heading is one that a plain match misses. Lines nested under "one of the following" or "with these exceptions" are marked, because none of them is a requirement on its own.

2. **Read** (`core/extract/`). Written patterns, no model, turn each line into records: one of 52 variables, a comparison, a value with its unit, which treatments a waiting period covers, and the exact words. That gives 18,237 records. What a trial says only in its title ("for early-stage disease") adds 273, and the age and sex fields of the registry's form add 597.

3. **Check** (`core/verify.py`). A second reader, written separately so that it does not share the first one's blind spots, holds every record against its own sentence. Is the number there, and does it belong to this variable? Does the comparison match? Could anybody have meant it? 2,034 of the 18,237 fail, 11.2%. A record that fails is never used for or against anyone. The page lists it as not checked, with the reason.

4. **Match** (`core/match.py`). A rule the patient fails is sorted by what would have to happen. If time is enough, it gets a date. A blood count or a performance score might change, but nobody knows when, so it gets no date. A mutation or an earlier treatment stays. "Within 2 weeks or 5 half-lives, whichever is shorter" is worked out for each drug, and windows in months run to the calendar date. A trial opens when its last waiting period is over, unless something else has run out by then.

5. **Show** (`web/`). The page does the matching again in JavaScript, so that you can move the day and change the patient. `tests/test_page.py` runs both versions on 24 patients and days against every trial, and each rule has to come out the same.

## How good it is

| Judged blind against the trials' text | First round | Second round | Third round, this version |
|---|---|---|---|
| The date was right | 18 of 20 | 16 of 19 | 4 of 4 |
| With a date, but shut out by another rule that was missed | 9 of 20 | 3 of 19 | 1 of 4 |
| The test result named does stand in the way | not judged | not judged | 12 of 14 |
| With a test result, but shut out by another rule that was missed | not judged | not judged | 5 of 14 |
| Rightly ruled out | 12 of 12 | 2 of 4 | 5 of 5 |
| Shown as open: open, not settled by the record, not open | 3, 7, 2 | 3, 0, 1 | 1, 2, 2 |

An AI agent judged 99 pairs of a patient and a trial and wrote down its answer before it saw the tool's. It was the same agent that had changed the rules, so it only got trials that had not been used for that. The first two rounds led to fixes. Every verdict is in `data/audit/`, with the reason and the guide it followed.

So the dates are the strongest thing here. "Open today" is the weakest: of 21 such trials 7 were clearly open, 9 turned on something the record does not say, such as an antigen on the tumour, and 5 were not open. The page says so where it lists them.

**What no round had found.** Listing every rule that no patient could meet turned up 93 limits on blood counts that were a thousand times too high. The registry writes `1500/mm\^3` with a stray backslash, or with a Greek letter where the micro sign should be, and the unit fell back to billions per litre. Of the 16 trials that seemed to hinge on a test result for Dana, 12 did so only because of mistakes like this. No earlier round had included that group. Now the second reader refuses a limit nobody could have.

**Reading the rules.** 60 lines from 10 trials were drawn before any code existed, and labelled by a separate AI agent that never saw it.

| | First run, held out | Now, same lines |
|---|---|---|
| Precision | 0.793 [0.62, 0.90] (23 of 29) | 0.921 [0.79, 0.97] (35 of 38) |
| Recall | 0.575 [0.42, 0.71] (23 of 40) | 0.875 [0.74, 0.94] (35 of 40) |
| Right comparison and value, of those found | 23 of 23 | 35 of 35 |

Brackets are 95% intervals. Only the first column is a fair estimate, because the fixes were made by looking at its failures. Three of the five misses are "male and female", which restricts nothing.

**The second reader.** Each correct record was spoiled in every way the format allows: 869 planted errors, 869 caught. That sounds better than it is. An earlier test tried fewer errors and caught them all too. Trying every one found 11 misses, and the check that closed them was written for those 11. On real output it is weaker: of the 36 records it passed on the 60 lines, 3 were wrong. It also refuses 4 of the 40 correct ones.

<details>
<summary>The four audits of November 2026, on earlier versions</summary>

Separate AI agents that never saw the code judged samples of the tool's answers. Their verdict files are not in this repository, so for these numbers there is only this summary.

| | Dates right | With a date, but shut out anyway | Rule-outs that held | Shown as open, and clearly open |
|---|---|---|---|---|
| First, 65 answers, one rule at a time | 16 of 25 | not judged | 19 of 25 | not judged |
| Second, 50 answers, whole trials | 16 of 20 | 5 of 20 | 12 of 15 | 3 of 15 |
| Third, 50 answers | 12 of 20 | not counted | 10 of 15 | 4 of 15 |
| Fourth, 49 answers | 15 of 19 | 6 of 19 | 12 of 15 | 3 of 15 |

The first one showed the judge a single rule at a time, so six of its seven "too lenient" verdicts were covered by another rule it could not see. The later ones judged whole trials.

</details>

## Run it yourself

```
python build_web.py     # reads and checks all 1,087 trials, writes web/data.js (about 20 s)
python eval.py          # every number above, except the November audits (about 20 s)
python -m pytest        # 351 tests (about a minute)
```

Python 3.10 or later and its standard library are enough for the first two. The tests need `pytest`, and Node for the comparison of the two matchers. Twelve of them open the page in a browser and are skipped without Playwright.

**This never ran at all.** The project was planned around a model reading the rules, and `core/extract/model.py` has that path (`--extractor claude`). It has never been called with a key, and there is no result from it here.

## Limits

- The labels and the verdicts are by AI agents, not by clinicians. A trial coordinator's reading would be the real test.
- The format has one "or": two kidney values or two performance scores, of which one is enough. Any other "or", and any rule for some patients only, is refused and counts as not checked.
- Some rules it cannot hold at all: an antigen on the tumour, "no progression within the last three months", "scheduled for lobectomy". Trials that rest on them can show as open.
- Known misses from the last round, left as they are so that its numbers stay true: "relapsed or refractory disease" does not shut out an untreated patient, "RET-gene abnormalities" is not read as a RET fusion, and "NSCLC adenocarcinoma" does not shut out a squamous one.
- Half-lives are known for four drugs. For any other, and where a sentence does not say which of two windows wins, the window stated in days or weeks is used.
- The trials are a snapshot of 30 October 2026. Some will have closed since, and most will have before a date a year away.

## Data

`data/studies.json` holds every study that the ClinicalTrials.gov API returned for `query.cond=non-small cell lung cancer`, `filter.overallStatus=RECRUITING`, interventional, on 31 October 2026. The text was only cleaned: HTML entities decoded, `<=` written as `≤`, spaces tidied, most backslash escapes removed, and 9 web links replaced with `[link removed]`. The full list is in the file's `normalisation` field. The escapes that were left, and full-width signs such as `：`, are undone when a trial is read.

`data/profiles/` has the three patients. Every fact in them was made up for this project. `data/half_lives.csv` has four half-lives with the US label each comes from, `data/sigma.csv` how much each value usually varies, and `data/label_task.json`, `labeled.json` and `LABELLING_GUIDE.md` the 60 lines and how they were labelled.

## Files

```
build_web.py             runs the pipeline and writes web/data.js
eval.py                  the measurements
core/criteria.py         lines, sections, lists of alternatives and exceptions
core/extract/            the reader, by topic, and the model path that has never run
core/verify.py           the second reader
core/registry.py         age and sex from the registry's form
core/schema.py, units.py what a record can hold, and unit conversion
core/match.py            pass, fail or unknown; permanent, a date, or a test result
core/pipeline.py         one path for the page, eval.py and the tests
web/                     the page: page.js, the matcher match.js, and data.js, which is built
data/audit/              99 blind verdicts and their guide
tests/                   most are named after the mistake they guard against
Nearmiss_one_page.pdf    a one-page summary, printed from docs/one_page.html
```

`.github/workflows/check.yml` runs the tests, `eval.py` and `build_web.py` on Python 3.10 and 3.13 for every push to main and every pull request. It needs no key and costs nothing. The page's two typefaces are in `web/fonts/` with their Open Font License.

## How this was made

I set the project and its specification. Claude wrote the code, the evaluation, the page and this README under my direction. Separate Claude agents labelled the 60 lines and judged the November audits without seeing the code. The agent that judged the three rounds of December had changed the code itself, which is why it judged blind and on trials it had not used. No clinician has reviewed any of it.
