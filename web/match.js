/* Hold a patient against the rules of every trial, on any day.
 *
 * The same decisions as core/match.py, in the browser. The Python side has done
 * the reading and the interpreting: every rule arrives as an operator, a
 * threshold in one unit and, for windows in months or years, the number of
 * calendar months. tests/test_page.py runs both on changed patients and other
 * days and compares every answer.
 *
 * Days are whole numbers since 1970, so that adding 28 is adding 28.
 */
"use strict";

const Nearmiss = (() => {
  const day = iso => Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10)) / 864e5;
  const iso = n => new Date(n * 864e5).toISOString().slice(0, 10);

  function addMonths(n, months) {
    const d = new Date(n * 864e5), y = d.getUTCFullYear(), m = d.getUTCMonth() + months;
    const last = new Date(Date.UTC(y, m + 1, 0)).getUTCDate();          // 31 January plus one month is 28 February
    return Date.UTC(y, m, Math.min(d.getUTCDate(), last)) / 864e5;
  }

  function age(born, on) {
    const b = new Date(born * 864e5), d = new Date(on * 864e5);
    const before = d.getUTCMonth() < b.getUTCMonth() || (d.getUTCMonth() === b.getUTCMonth() && d.getUTCDate() < b.getUTCDate());
    return d.getUTCFullYear() - b.getUTCFullYear() - (before ? 1 : 0);
  }
  // Born on 29 February: Date.UTC rolls over to 1 March by itself.
  const birthday = (born, years) => {
    const b = new Date(born * 864e5);
    return Date.UTC(b.getUTCFullYear() + years, b.getUTCMonth(), b.getUTCDate()) / 864e5;
  };

  const KINDS = ["fixed", "timed", "mutable"];
  const EVENT = {washout_surgery_days: "last_surgery", washout_investigational_days: "last_investigational",
    washout_live_vaccine_days: "last_live_vaccine", washout_steroid_days: "last_steroid",
    days_since_cardiac_event: "last_cardiac_event", days_since_other_malignancy: "other_malignancy"};
  const COURSES = {washout_systemic_days: ["systemic", 0, "last_dose"], washout_radiotherapy_days: ["radiotherapy", 1, "end"]};

  const compare = {">=": (a, b) => a >= b, ">": (a, b) => a > b, "<=": (a, b) => a <= b, "<": (a, b) => a < b,
    "==": (a, b) => Math.abs(a - b) < 1e-9, "!=": (a, b) => Math.abs(a - b) >= 1e-9};

  /* The rows of data.js, with names. The order is that of _rule() in build_web.py. */
  function unpack(data) {
    return data.trials.map(([nct, title, phase, sponsor, lines, rows]) => ({
      nct, title, phase, sponsor, lines,
      rules: rows.map(([line, section, variable, kind, said, value, unit, from, to, op, asked, askedUnit, months, covers,
        halfLives, longer, refused, either]) => {
        const [name, label, sigma] = data.variables[variable];
        return {line, section: section ? "exclusion" : "inclusion", variable: name, label, sigma, kind: KINDS[kind || 0],
          said: data.ops[said], value, unit: unit || "", from, to, op: data.ops[op], asked: asked ?? null,
          askedUnit: askedUnit || unit || "", months: months || 0, covers: covers || 0, halfLives: halfLives || 0,
          halfLifeRule: halfLives ? (longer ? "longer" : "shorter") : "", refused: refused ? data.reasons[refused] : "", either: Boolean(either)};
      }),
    }));
  }

  const pass = (have, extra) => ({result: "pass", have, ...extra});
  const fail = (kind, have, extra) => ({result: "fail", kind, have, ...extra});
  const unknown = why => ({result: "unknown", why});

  /* One rule, one patient, one day. A failure of the kind "timed" carries the
     day it ends (opens) and the event it counts from (since). */
  function evaluate(rule, patient, today) {
    if (rule.refused) return unknown("did not pass verification: " + rule.refused);
    const {op, asked, variable} = rule, wait = op === ">=" || op === ">";
    if (["present", "absent", "in", "not in"].includes(op)) {
      const fact = variable === "sex" ? patient.sex : patient.facts[variable];
      if (fact === undefined || fact === null) return unknown("not in the profile");
      if (asked === null) {
        return Boolean(fact) === (op === "present") ? pass(Boolean(fact)) : fail(rule.kind === "mutable" ? "mutable" : "fixed", Boolean(fact));
      }
      const have = [].concat(fact).map(x => String(x).toLowerCase());
      return have.some(x => asked.includes(x)) === (op === "in") ? pass(have) : fail("fixed", have);
    }
    if (asked === null) return unknown("unit not understood");

    if (variable === "age_years") {
      if (!patient.dob) return unknown("no date of birth");
      const born = day(patient.dob), years = age(born, today);
      if (compare[op](years, asked)) return pass(years);
      if (!wait) return fail("fixed", years);
      const turns = op === ">=" ? Math.ceil(asked) : Math.floor(asked) + 1;
      return fail("timed", years, {opens: birthday(born, turns), turns});
    }

    let when;
    if (COURSES[variable]) {
      const [list, column, end] = COURSES[variable];
      const had = patient.events[list] || [];
      const covered = patient.covers[rule.covers][column].map(i => had[i]).filter(Boolean);
      if (!covered.length) return wait ? pass(had.length ? "not covered" : "never") : fail("fixed", had.length ? "not covered" : "never");
      if (rule.halfLives && wait && list === "systemic") return halfLives(rule, covered, today);
      when = Math.max(...covered.map(c => day(c[end])));
    } else if (EVENT[variable]) {
      const happened = patient.events[EVENT[variable]];
      if (happened === undefined) return unknown("the profile does not record this event");
      if (happened === null) return wait ? pass("never") : fail("fixed", "never");
      when = day(happened);
    } else {
      const have = patient.facts[variable];
      if (have === undefined || have === null || typeof have === "boolean") return unknown("not in the profile");
      if (compare[op](have, asked)) return pass(have);
      return fail(rule.kind, have, {distance: rule.kind === "mutable" && rule.sigma ? Math.abs(have - asked) / rule.sigma : 0});
    }
    const clears = rule.months ? addMonths(when, rule.months) : when + Math.ceil(asked);
    const holds = {">=": today >= clears, ">": today > clears, "<": today < clears, "<=": today <= clears,
      "==": today === clears, "!=": today !== clears}[op];
    if (holds) return pass(today - when);
    return wait ? fail("timed", today - when, {opens: op === ">" ? clears + 1 : clears, since: when}) : fail("fixed", today - when);
  }

  /* "4 weeks or 5 half-lives, whichever is shorter": each drug clears on its
     own day, and the rule clears with the last one. */
  function halfLives(rule, courses, today) {
    let last = null;
    for (const c of courses) {
      let days = rule.asked;
      if (c.hours) days = Math[rule.halfLifeRule === "shorter" ? "min" : "max"](days, rule.halfLives * c.hours / 24);
      const opens = day(c.last_dose) + Math.ceil(days) + (rule.op === ">" && days === rule.asked ? 1 : 0);
      if (!last || opens > last.opens || (opens === last.opens && day(c.last_dose) > last.since)) last = {opens, since: day(c.last_dose), drug: c.agent, hours: days < rule.asked || days > rule.asked ? c.hours : 0};
    }
    return last.opens <= today ? pass(today - last.since) : fail("timed", today - last.since, last);
  }

  const STATUS = {fixed: "ruled out", mutable: "hinges", timed: "dated"};
  const movesWithTime = v => v === "age_years" || v in COURSES || v in EVENT;

  /* "Creatinine ≤ 1.5 x ULN or creatinine clearance ≥ 50": a limit that is not
     met stops counting if the other one is. */
  const EITHER_OF = {serum_creatinine: "creatinine_clearance", creatinine_clearance: "serum_creatinine", ecog: "karnofsky", karnofsky: "ecog"};
  function oneOfTwoIsEnough(rules, outcomes) {
    rules.forEach((rule, i) => {
      if (!rule.either || outcomes[i].result !== "fail") return;
      const other = outcomes.filter((_, j) => rules[j].either && rules[j].line === rule.line && rules[j].variable === EITHER_OF[rule.variable]).map(o => o.result);
      if (other.includes("pass")) outcomes[i] = pass(outcomes[i].have, {instead: true});
      else if (!other.length || other.includes("unknown")) outcomes[i] = unknown("one of two ways to meet this, and the other could not be read");
    });
  }

  function verdict(trial, patient, today) {
    const outcomes = trial.rules.map(r => evaluate(r, patient, today));
    oneOfTwoIsEnough(trial.rules, outcomes);
    const failed = kind => outcomes.some(o => o.result === "fail" && o.kind === kind);
    let status = failed("fixed") ? "fixed" : failed("mutable") ? "mutable" : failed("timed") ? "timed" : "";
    let opens = null;
    if (status === "timed") {
      opens = Math.max(...outcomes.map(o => o.opens || 0));
      // Something that holds today may have run out by then: a maximum age, or
      // "within 12 weeks of the last dose". Then there is no date to give.
      trial.rules.forEach((r, i) => {
        if (outcomes[i].result === "pass" && movesWithTime(r.variable)) {
          const then = evaluate(r, patient, opens);
          if (then.result === "fail") { outcomes[i] = {...then, kind: "fixed", opens: undefined, closes: true}; status = "fixed"; }
        }
      });
    }
    return {trial, outcomes, status: STATUS[status] || "open", opens: status === "timed" ? opens : null,
      gap: outcomes.reduce((sum, o) => sum + (o.kind === "mutable" && o.distance || 0), 0),
      met: outcomes.filter(o => o.result === "pass").length, unchecked: outcomes.filter(o => o.result === "unknown").length};
  }

  const matchAll = (trials, patient, today) => trials.map(t => verdict(t, patient, today));

  return {day, iso, age, unpack, evaluate, verdict, matchAll};
})();

if (typeof module !== "undefined") module.exports = Nearmiss;
