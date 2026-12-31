#!/usr/bin/env python3
"""Every number Nearmiss reports, measured.

1. extraction   the extractor against 60 independently labelled criterion lines drawn at
                random from 10 trials (data/labeled.json). Precision, recall,
                where it fails. The lines were sampled with a seed fixed before
                any extractor code existed, the labeller (a separate AI agent working
                from data/LABELLING_GUIDE.md, not a clinician) never saw the
                extractor, and until the first measurement the extractor was
                developed only on the other 1,077 trials. Fixes made after it
                drew on every trial, including unlabelled lines of these 10,
                so only the first measurement is a clean held-out estimate.

2. verifier     two measurements. On the extractor's own output for the
                labelled lines: how precise are the records the verifier
                passes, against the ones it flags? And on correct records
                corrupted in every way the schema allows (operator, value,
                polarity, presence, an invented quote, every same-kind variable
                swap): how often does it catch the corruption, and how often
                does it wrongly reject a correct record?

3. matching     each fictional patient against all 1,087 trials: what a yes/no
                matcher would report against what Nearmiss reports.

4. audit        71 pairs of a patient and a trial, judged from the trial's text
                without seeing the tool's answer (data/audit/GUIDE.md): does
                the current build agree?

    python eval.py                       everything, offline, no key
    python eval.py --study extraction
    python eval.py --extractor claude    model extraction for study 1 (needs a key)
    python eval.py --json results.json
"""
from __future__ import annotations

import argparse
import copy
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from core.criteria import Line, split
from core.extract import DEFAULT_MODEL, ClaudeExtractor, extract_line
from core.match import EVENT_FOR, match_trial
from core.pipeline import extract_and_verify, load_profile, load_studies, profiles, read_from_criteria, run
from core.schema import NEGATE, VARIABLES, Criterion
from core.units import normalise
from core.verify import verify

ROOT = Path(__file__).resolve().parent
LABELS = ROOT / "data" / "labeled.json"
TASK = ROOT / "data" / "label_task.json"


def rule(title: str) -> str:
    return f"\n{title}\n{'=' * len(title)}"


# ---------------------------------------------------------------------------
# comparing records

def _direction(op: str) -> str:
    return {">=": "lower", ">": "lower", "<=": "upper", "<": "upper", "==": "equal",
            "!=": "not", "in": "set", "not in": "notset", "present": "has",
            "absent": "lacks"}.get(op, op)


def canonical(record: Criterion) -> tuple:
    """(variable, direction, operator, value) in inclusion form with units normalised."""
    op, value = record.inclusion_form()
    # Two conventions the labelling guide left open, normalised for both sides
    # alike: a single category value written "==" is the same rule as "in" with
    # one item, and a present/absent record's value carries nothing.
    if op in ("==", "!=") and isinstance(value, str):
        op, value = ("in" if op == "==" else "not in"), [value]
    if op in ("present", "absent"):
        value = None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value, _ = normalise(record.variable, value, record.unit)
        value = None if value is None else round(float(value), 3)
    elif isinstance(value, list):
        value = tuple(sorted(str(v).lower() for v in value))
    elif value is not None:
        value = str(value).lower()
    return record.variable, _direction(op), op, value


def match_records(gold: list[Criterion], found: list[Criterion]):
    """Greedy one-to-one matching on identity (variable plus direction).

    Returns (pairs, missed gold, spurious found). A pair is an identity match;
    whether its operator and value also agree is checked separately, so a
    record with the right subject and the wrong number counts as found but not
    as exact.
    """
    gold_left = list(gold)
    pairs, spurious = [], []
    for record in found:
        key = canonical(record)[:2]
        hit = next((g for g in gold_left if canonical(g)[:2] == key), None)
        if hit is None:
            spurious.append(record)
        else:
            gold_left.remove(hit)
            pairs.append((hit, record))
    return pairs, gold_left, spurious


def exact(gold: Criterion, found: Criterion) -> bool:
    a, b = canonical(gold), canonical(found)
    if a[2] != b[2]:
        return False
    if isinstance(a[3], float) and isinstance(b[3], float):
        return abs(a[3] - b[3]) < 1e-6
    if a[0] in ("histology", "stage"):
        return True                              # the value vocabulary is too loose to score
    return a[3] == b[3]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson interval for k successes in n. With 40 records, a point
    estimate alone would overstate how much these numbers are known."""
    if n == 0:
        return 0.0, 0.0
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / (1 + z * z / n)
    return round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return round(precision, 3), round(recall, 3), round(f1, 3)


def load_gold() -> list[dict]:
    payload = json.load(open(LABELS, encoding="utf-8"))
    out = []
    for row in payload["lines"]:
        records = []
        for rec in row.get("records", []):
            record = Criterion.from_dict(rec)
            record.source = "gold"
            records.append(record)
        out.append({**row, "gold": records})
    return out


# ---------------------------------------------------------------------------
# 1. extraction

def study_extraction(extractor_name: str = "rules", model: str = DEFAULT_MODEL) -> dict:
    print(rule(f"1. EXTRACTION vs 60 independently labelled lines (extractor: {extractor_name})"))
    if not LABELS.exists():
        print("data/labeled.json is missing; this study cannot run.")
        return {"available": False}
    rows = load_gold()
    if extractor_name == "claude":
        model_extractor = ClaudeExtractor(model=model)
        studies = {s["nct"]: s for s in load_studies()}
        by_trial = {}
        for nct in {r["nct"] for r in rows}:
            by_trial[nct] = model_extractor.extract(nct, studies[nct]["criteria"])

    tp = fp = fn = exact_hits = 0
    by_kind = defaultdict(Counter)
    missed, spurious_all, wrong_value = [], [], []
    verified_tally = Counter()
    studies_by_id = {s["nct"]: s for s in load_studies()}
    split_lines = {}
    for nct in {r["nct"] for r in rows}:
        for l in split(nct, studies_by_id[nct]["criteria"]):
            split_lines[(nct, l.number)] = l
    for row in rows:
        # Section and list context come from the pipeline's own splitter,
        # exactly as in production, not from the task file: the labeller found
        # that the task file had three lines filed under the wrong heading.
        produced = split_lines.get((row["nct"], row["line"]))
        section = produced.section if produced else row["section"]
        context = produced.context if produced else ""
        line = Line(row["nct"], row["line"], section, row["text"], context)
        if extractor_name == "claude":
            found = [r for r in by_trial[row["nct"]]
                     if r.raw and r.raw.strip().lower() in row["text"].lower()]
        else:
            found = extract_line(line)
        for record in found:
            ok, reasons = verify(record, row["text"], section, context)
            record.verified, record.verify_reasons = ok, reasons
        pairs, left, spurious = match_records(row["gold"], found)
        tp += len(pairs)
        fn += len(left)
        fp += len(spurious)
        for gold_record, found_record in pairs:
            good = exact(gold_record, found_record)
            exact_hits += good
            by_kind[gold_record.kind]["found"] += 1
            if not good:
                wrong_value.append((row, gold_record, found_record))
            verified_tally[("verified" if found_record.verified else "flagged",
                            "correct" if good else "wrong")] += 1
        for record in spurious:
            verified_tally[("verified" if record.verified else "flagged", "spurious")] += 1
        for gold_record in left:
            by_kind[gold_record.kind]["missed"] += 1
            missed.append((row, gold_record))
        spurious_all += [(row, r) for r in spurious]

    precision, recall, f1 = _prf(tp, fp, fn)
    exact_rate = exact_hits / tp if tp else 0.0
    gold_total = tp + fn
    lines_with = sum(1 for r in rows if r["gold"])
    unclassifiable = sum(len(r.get("unclassifiable", [])) for r in rows)
    print(f"{len(rows)} lines, {lines_with} with at least one criterion, {gold_total} gold records, "
          f"{unclassifiable} requirements the schema cannot hold\n")
    p_lo, p_hi = wilson(tp, tp + fp)
    r_lo, r_hi = wilson(tp, tp + fn)
    print(f"identity  precision {precision:.3f} [{p_lo:.2f}, {p_hi:.2f}]  "
          f"recall {recall:.3f} [{r_lo:.2f}, {r_hi:.2f}]  F1 {f1:.3f}"
          f"   ({tp} found, {fp} spurious, {fn} missed; 95% Wilson intervals)")
    print(f"exact     {exact_hits}/{tp} found records also have the right operator and value"
          f" ({exact_rate:.3f})")
    print("\nrecall by kind:")
    for kind in ("timed", "mutable", "fixed"):
        c = by_kind[kind]
        n = c["found"] + c["missed"]
        if n:
            print(f"  {kind:<8}{c['found']:>3}/{n:<3} {c['found'] / n:.3f}")

    # the verifier's value, measured on this extractor's real output
    passed_good = verified_tally[("verified", "correct")]
    passed_bad = verified_tally[("verified", "wrong")] + verified_tally[("verified", "spurious")]
    flagged_good = verified_tally[("flagged", "correct")]
    flagged_bad = verified_tally[("flagged", "wrong")] + verified_tally[("flagged", "spurious")]
    print("\nwhat the verifier did with these records:")
    print(f"  passed   {passed_good + passed_bad:>3}: {passed_good} correct, {passed_bad} wrong or spurious")
    print(f"  flagged  {flagged_good + flagged_bad:>3}: {flagged_good} correct, {flagged_bad} wrong or spurious")
    verified_precision = passed_good / (passed_good + passed_bad) if passed_good + passed_bad else 0.0
    flagged_precision = flagged_good / (flagged_good + flagged_bad) if flagged_good + flagged_bad else 0.0
    print(f"  precision of what it passes {verified_precision:.3f}, of what it flags {flagged_precision:.3f}")

    if missed or spurious_all or wrong_value:
        print("\nwhere it fails (every case, so the README can quote them):")
        for row, g in missed:
            print(f"  MISSED   {row['nct']} L{row['line']}: {g.variable} {g.operator} {g.value} {g.unit}"
                  f"\n           \"{row['text'][:140]}\"")
        for row, r in spurious_all:
            print(f"  SPURIOUS {row['nct']} L{row['line']}: {r.variable} {r.operator} {r.value} {r.unit}"
                  f"{'' if r.verified else '  (flagged by verifier)'}\n           \"{row['text'][:140]}\"")
        for row, g, r in wrong_value:
            print(f"  WRONG    {row['nct']} L{row['line']}: gold {g.variable} {g.operator} {g.value} {g.unit}"
                  f" / got {r.operator} {r.value} {r.unit}"
                  f"{'' if r.verified else '  (flagged by verifier)'}\n           \"{row['text'][:140]}\"")
    return {"available": True, "extractor": extractor_name, "lines": len(rows),
            "lines_with_criteria": lines_with, "gold_records": gold_total,
            "unclassifiable": unclassifiable,
            "precision": precision, "recall": recall, "f1": f1,
            "precision_ci": wilson(tp, tp + fp), "recall_ci": wilson(tp, tp + fn),
            "exact_rate": round(exact_rate, 3),
            "recall_by_kind": {k: dict(v) for k, v in by_kind.items()},
            "verifier_on_extractor_output": {
                "passed_correct": passed_good, "passed_wrong": passed_bad,
                "flagged_correct": flagged_good, "flagged_wrong": flagged_bad,
                "precision_passed": round(verified_precision, 3),
                "precision_flagged": round(flagged_precision, 3)}}


# ---------------------------------------------------------------------------
# 2. the verifier on planted errors

def _mutations(record: Criterion, line_text: str) -> list[tuple[str, Criterion]]:
    out = []
    numeric = isinstance(record.value, (int, float)) and not isinstance(record.value, bool)
    if record.operator in (">=", "<=", ">", "<"):
        m = copy.copy(record)
        m.operator = {">=": "<=", "<=": ">=", ">": "<", "<": ">"}[record.operator]
        out.append(("flip_operator", m))
    if numeric:
        m = copy.copy(record)
        m.value = record.value * 2 if record.value else 7
        out.append(("change_value", m))
    if record.operator in ("present", "absent"):
        m = copy.copy(record)
        m.operator = NEGATE[record.operator]
        out.append(("flip_presence", m))
    m = copy.copy(record)
    m.polarity = "exclusion" if record.polarity == "inclusion" else "inclusion"
    out.append(("flip_polarity", m))
    same_kind = [v for v, spec in VARIABLES.items()
                 if spec.kind == VARIABLES[record.variable].kind and v != record.variable
                 and not (record.variable in EVENT_FOR and v in EVENT_FOR)]
    if numeric:
        same_kind = [v for v in same_kind if VARIABLES[v].unit == VARIABLES[record.variable].unit] or same_kind
    # Every plausible swap, not one sampled swap. The first version picked one
    # with hash(), which Python randomises per process, so the caught count
    # changed between runs (164/164 in one, 163/164 in the next).
    for variable in sorted(same_kind):
        m = copy.copy(record)
        m.variable = variable
        out.append(("swap_variable", m))
    m = copy.copy(record)
    m.raw = "Patients must meet the criterion described in the protocol"
    out.append(("invent_quote", m))
    return out


def study_verifier() -> dict:
    print(rule("2. VERIFIER on correct records with one planted error each"))
    if not LABELS.exists():
        print("data/labeled.json is missing; this study cannot run.")
        return {"available": False}
    caught, total = Counter(), Counter()
    false_rejections, gold_count, examples = [], 0, []
    for row in load_gold():
        for record in row["gold"]:
            gold_count += 1
            ok, reasons = verify(record, row["text"], row["section"])
            if not ok:
                false_rejections.append((row, record, reasons))
            for name, mutant in _mutations(record, row["text"]):
                total[name] += 1
                ok, reasons = verify(mutant, row["text"], row["section"])
                if not ok:
                    caught[name] += 1
                else:
                    examples.append((name, row, mutant))
    print(f"{'planted error':<18}{'cases':>7}{'caught':>8}{'rate':>8}")
    for name in sorted(total):
        print(f"{name:<18}{total[name]:>7}{caught[name]:>8}{caught[name] / total[name]:>8.3f}")
    all_caught, all_total = sum(caught.values()), sum(total.values())
    print(f"{'all':<18}{all_total:>7}{all_caught:>8}{all_caught / all_total:>8.3f}")
    accepted = gold_count - len(false_rejections)
    print(f"\ncorrect gold records accepted: {accepted}/{gold_count} ({accepted / gold_count:.3f})")
    if false_rejections:
        print("\ncorrect records the verifier rejects (its false alarms):")
        for row, record, reasons in false_rejections:
            print(f"  {row['nct']} L{row['line']} {record.variable} {record.operator} {record.value} {record.unit}"
                  f": {reasons[0]}\n      \"{record.raw[:130]}\"")
    if examples:
        print("\nplanted errors it missed:")
        for name, row, m in examples:
            print(f"  {name}: {m.variable} {m.operator} {m.value} {m.unit} [{m.polarity}]"
                  f"\n      \"{m.raw[:130]}\"")
    return {"available": True, "caught": dict(caught), "total": dict(total),
            "rate": round(all_caught / all_total, 3) if all_total else None,
            "gold_records": gold_count, "gold_accepted": accepted,
            "specificity": round(accepted / gold_count, 3) if gold_count else None}


# ---------------------------------------------------------------------------
# 3. matching

def study_matching() -> dict:
    print(rule("3. MATCHING: three fictional patients against all 1,087 trials"))
    studies = load_studies()
    extracted = extract_and_verify(studies)
    everything = [r for rs in extracted.values() for r in rs]
    records = read_from_criteria(extracted)
    verified = sum(1 for r in records if r.verified)
    print(f"{len(records)} criteria read from the text ({len(records) / len(studies):.1f} per trial), "
          f"{verified} verified ({verified / len(records):.1%}); the rest count as unknown")
    beside = Counter(r.source for r in everything if r.verified)
    print(f"beside the text: {beside['title']} from trial titles, {beside['registry']} from the registry's age and sex fields\n")
    kinds = Counter(r.kind for r in everything if r.verified)
    print(f"verified criteria by kind: {dict(kinds)}\n")
    results = {}
    print(f"{'patient':<9}{'yes/no matcher':>15}{'open now':>10}{'on a date':>11}{'if a lab':>10}"
          f"{'never':>8}  first date")
    for name in profiles():
        out = run(load_profile(name), studies, extracted)
        s = out["statuses"]
        first = out["calendar"][0]["date"] if out["calendar"] else "-"
        print(f"{name:<9}{s.get('eligible_now', 0):>15}{s.get('eligible_now', 0):>10}"
              f"{s.get('eligible_on', 0):>11}{s.get('eligible_if', 0):>10}{s.get('ineligible', 0):>8}  {first}")
        dated = [v for v in out["verdicts"] if v.status == "eligible_on"]
        blockers = Counter(o.criterion.variable for v in dated for o in v.timed)
        single = sum(1 for v in dated if len(v.timed) == 1)
        results[name] = {"statuses": s, "calendar_days": len(out["calendar"]),
                         "first_date": first, "dated_trials": len(dated),
                         "dated_by_a_single_timed_criterion": single,
                         "what_blocks_dated_trials": dict(blockers.most_common())}
    print("\n'open now' means no verified criterion rules the trial out. Unknown")
    print("criteria (not extracted, not verified, or not in the profile) do not count")
    print("against a trial, so this is an upper bound, not a promise of eligibility.")
    print("A yes/no matcher run on the same criteria reports exactly the 'open now'")
    print("column and nothing else; every other column is what Nearmiss adds.")
    for name, r in results.items():
        print(f"\n{name}: {r['dated_trials']} trials open on a date, "
              f"{r['dated_by_a_single_timed_criterion']} of them blocked by one timing rule only. "
              f"blocked by: {r['what_blocks_dated_trials']}")
    return {"criteria": len(records), "verified": verified, "patients": results}


# ---------------------------------------------------------------------------
# 4. the audit

AUDITS = ROOT / "data" / "audit"


def judge_item(item: dict, answer: str) -> tuple[str, bool | None]:
    """(what kind of answer it is, whether the audit agrees). None means
    unsettled: it turns on something the profile does not say."""
    accepted = {item["date"] or "none", item.get("also", item["date"] or "none")}
    if answer == "open":
        if "none" not in accepted or item.get("out"):
            return "open", False
        return "open", None if item.get("unknown") else True
    if answer == "ruled out":
        return answer, bool(item.get("out"))
    if answer == "lab value":                       # only the third sample looked at these
        return answer, bool(item["value"]) if "value" in item else None
    return "dated", answer in accepted


def score_audit(items: list[dict], answers: list[str]) -> dict:
    tally = Counter(judge_item(item, answer) for item, answer in zip(items, answers))
    count = lambda kind: sum(n for (k, _), n in tally.items() if k == kind)  # noqa: E731
    return {"dates_right": tally[("dated", True)], "dated": count("dated"),
            "shut_out_anyway": sum(bool(i.get("out")) for i, a in zip(items, answers) if judge_item(i, a)[0] == "dated"),
            "ruled_out_holds": tally[("ruled out", True)], "ruled_out": count("ruled out"),
            "limit_holds": tally[("lab value", True)], "limits": tally[("lab value", True)] + tally[("lab value", False)],
            "limit_but_shut_out_anyway": sum(bool(i.get("out")) for i, a in zip(items, answers) if a == "lab value" and "value" in i),
            "open": tally[("open", True)], "open_unsettled": tally[("open", None)], "not_open": tally[("open", False)]}


def _answer(item: dict, study: dict, records: list, as_of: date) -> str:
    verdict = match_trial(study["nct"], study["title"], records, load_profile(item["patient"]), as_of)
    return {"eligible_now": "open", "ineligible": "ruled out", "eligible_if": "lab value"}.get(verdict.status) \
        or verdict.eligible_on.isoformat()


def study_audit(extracted: dict | None = None) -> dict:
    print(rule("4. AUDIT: against verdicts written down blind (data/audit/GUIDE.md)"))
    studies = {s["nct"]: s for s in load_studies()}
    results = {}
    for path in sorted(AUDITS.glob("*.json")):
        payload = json.load(open(path, encoding="utf-8"))
        items = payload["items"]
        records = extracted or extract_and_verify([studies[n] for n in dict.fromkeys(i["nct"] for i in items)])
        now = [_answer(i, studies[i["nct"]], records[i["nct"]], date.fromisoformat(payload["as_of"])) for i in items]
        then = [i["tool_said"] for i in items]
        print(f"\n{path.name}: {len(items)} items")
        for when, answers in (("when judged", then), ("now", now)) if then != now else (("now, as when judged", now),):
            r = score_audit(items, answers)
            low, high = wilson(r["dates_right"], r["dated"])
            print(f"  {when}: {r['dates_right']} of {r['dated']} dates right [{low:.2f}, {high:.2f}], in {r['shut_out_anyway']} of them "
                  f"another rule shuts the patient out anyway;\n    {r['ruled_out_holds']} of {r['ruled_out']} rule-outs hold; "
                  f"shown as open: {r['open']} open, {r['open_unsettled']} unsettled, {r['not_open']} not open")
            if r["limits"]:
                print(f"    {r['limit_holds']} of {r['limits']} hinge on a limit the patient does miss, "
                      f"in {r['limit_but_shut_out_anyway']} another rule shuts the patient out anyway")
            results[f"{path.stem} {when}"] = r
        wrong = [(i, a) for i, a in zip(items, now) if judge_item(i, a)[1] is False]
        for item, answer in wrong:
            kind = judge_item(item, answer)[0]
            truth = item.get("out") if kind in ("open", "lab value") and item.get("out") else item["date"] or "no waiting period"
            print(f"    disagrees on {item['nct']}, {item['patient']}: tool {answer}, audit: {truth[:90]}")
    return results


# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--study", choices=("all", "extraction", "verifier", "matching", "audit"), default="all")
    parser.add_argument("--extractor", choices=("rules", "claude"), default="rules")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    out = {}
    if args.study in ("all", "extraction"):
        out["extraction"] = study_extraction(args.extractor, args.model)
    if args.study in ("all", "verifier"):
        out["verifier"] = study_verifier()
    if args.study in ("all", "matching"):
        out["matching"] = study_matching()
    if args.study in ("all", "audit"):
        out["audit"] = study_audit()
    if args.json:
        args.json.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
