# Audit guide, December 2026

Who judged, what, and how. The rules below were written down before the first
trial was read.

**Who.** One AI agent (Claude), the same one that had just changed the reading
rules. It is not a clinician, and it is not independent of the code. To make up
for the second, it judged blind, and on trials it had not used:

- The rules were changed while looking only at trials with an odd registry
  number. The samples were drawn only from even numbers, leaving out every trial
  named in the code, the tests or the labels.
- Each item was the patient and the trial's title, registry form and criteria
  text. The tool's answer was not shown, and the items were shuffled, so a trial
  with a date could not be told from one without.

**The samples**

| File | Items | Build |
|---|---|---|
| `2026-12-first.json` | 44, seed 20261231: 20 the tool gave a date, 12 it showed as open, 12 it ruled out | before the fixes this sample led to |
| `2026-12-second.json` | 27, seed 20270102: all 19 dated trials with an even number that nobody had looked at yet, 4 open, 4 ruled out | the build in this repository |

The items of the four audits of November 2026 are not in the repository, so some
of these trials may have been in one of those.

**What was written down for each item**

1. `date`: the first day on which every waiting period in the text is over for
   this patient, or null if no waiting period applies. "Within 28 days before the
   first dose" is over on day 28, "more than 28 days" on day 29. Months and years
   run to the calendar date. Half-lives come from `data/half_lives.csv`. Where a
   sentence does not say which of two windows wins, or whether it covers this
   treatment, the second answer is in `also`, and either counts.
2. `out`: a rule of another kind that this patient cannot meet, quoted.
3. `unknown`: what the answer turns on that the profile does not say, such as an
   antigen on the tumour.

`why` is the arithmetic or the reason. `tool_said` was added afterwards.

**How an answer is scored**

- A date from the tool is right if it is the day in `date` or `also`. Whether some
  other rule shuts the patient out anyway is counted separately, from `out`.
- "Open today" is right if `date` and `out` are empty. If `unknown` is not empty,
  it counts as unsettled.
- "Ruled out" holds if `out` is not empty.

Lab values and performance scores are not part of this audit. In the second
sample, lines about nothing else (blood counts, infections, heart disease,
contraception, consent) were left out of the reading.

`python eval.py --study audit` compares the current build with every verdict.
