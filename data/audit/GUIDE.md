# Audit guide, December 2026

Who judged, what, and how.

**Who.** One AI agent (Claude), the same one that had just changed the reading
rules. It is not a clinician, and it is not independent of the code. To make up
for the second, it judged blind, and on trials it had not used:

- The samples were drawn only from trials with an even registry number, leaving
  out every trial named in the code, the tests or the labels. For the first two
  samples the rules had been changed while looking only at odd numbers.
- Each item was the patient and the trial's title, registry form and criteria
  text. The tool's answer was not shown, and the items were shuffled, so a trial
  with a date could not be told from one without.

**The samples**

| File | Items | Build |
|---|---|---|
| `2026-12-first.json` | 44, seed 20261231: 20 the tool gave a date, 12 it showed as open, 12 it ruled out | before the fixes this sample led to |
| `2026-12-second.json` | 27, seed 20270102: all 19 dated trials with an even number that nobody had looked at yet, 4 open, 4 ruled out | before the fixes this sample led to |
| `2026-12-third.json` | 28, seed 20270103: 14 that hinge on a test result, which no audit had looked at before, 4 dated, 5 open, 5 ruled out, and for the first time Helen | the build in this repository |

The second sample had used up the unseen dated trials, so the third holds only
the few that were new or left over. Trials whose verdict changed in the fixes
between the two were left out as well.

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
3. `value`, third sample only: a limit on a test result or a score that this
   patient misses today, quoted.
4. `unknown`: what the answer turns on that the profile does not say, such as an
   antigen on the tumour.

`why` is the arithmetic or the reason. `tool_said` was added afterwards.

These rules were written before the first trial was read, with three exceptions.
"Or whether it covers this treatment" was added for the second sample, and `value`
for the third. In both of these, lines about nothing that is written down here
(infections, contraception, consent) were left out of the reading. One answer was
changed after the comparison, against the tool: NCT07255950 names a platelet limit
that counts only together with a clotting value, so its `value` is empty.

**How an answer is scored**

- A date from the tool is right if it is the day in `date` or `also`. Whether some
  other rule shuts the patient out anyway is counted separately, from `out`.
- "Hinges on a test result" is right if `value` is not empty. Again, `out` is
  counted separately.
- "Open today" is right if `date` and `out` are empty. If `unknown` is not empty,
  it counts as unsettled.
- "Ruled out" holds if `out` is not empty.

`python eval.py --study audit` compares the current build with every verdict.
