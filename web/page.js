/* The page: one patient and one day, and everything on it follows from those two. */
"use strict";
(() => {
  const D = window.NEARMISS, N = window.Nearmiss || Nearmiss;
  const trials = N.unpack(D);
  const DAYS_SHOWN = 56, YEAR = 365, FIRST_FEW = 3;
  const $ = id => document.getElementById(id);
  const calm = matchMedia("(prefers-reduced-motion: reduce)");

  /* ---- words ---- */
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
  const num = n => n.toLocaleString("en-GB");
  const plural = (n, one, many) => `${num(n)} ${n === 1 ? one : many || one + "s"}`;
  const FORMATS = Object.fromEntries(Object.entries({
    short: {weekday: "short", day: "numeric", month: "short"}, long: {weekday: "long", day: "numeric", month: "long"},
    bare: {day: "numeric", month: "short"}, year: {day: "numeric", month: "short", year: "numeric"},
  }).map(([name, o]) => [name, new Intl.DateTimeFormat("en-GB", {timeZone: "UTC", ...o})]));
  const say = (day, how) => FORMATS[how].format(new Date(day * 864e5)).replace(",", "");
  const yearOf = day => N.iso(day).slice(0, 4);
  const sayFull = (day, how) => say(day, how) + (yearOf(day) === yearOf(state.base) ? "" : " " + yearOf(day));
  const OPS = {">=": "at least", ">": "more than", "<=": "at most", "<": "less than", "==": "exactly", "!=": "not",
    present: "has", absent: "does not have", in: "one of", "not in": "none of"};
  const tidy = x => typeof x === "number" ? String(Math.round(x * 100) / 100)
    : Array.isArray(x) ? x.map(w => /^[iv]+[abc]?$/.test(w) ? w.toUpperCase() : w).join(", ") : x;      // "stage iiia"
  /* The registry has "x 10\\^9/L", "*109 / L" and a dozen more for the same unit. */
  function unitWords(unit) {
    const bare = unit.replace(/[\\^\s]/g, "").replace(/^[x×*]/i, "");
    if (/^10[9⁹](cells)?\/L$/i.test(bare)) return "× 10⁹/L";
    if (/^10[3³]\/([uµμ]L|mcL|mm3)$/i.test(bare)) return "× 10³/µL";
    if (/^(cells?|platelets)?(\/|per)?(mm[3³]|[uµμ]L|mcL|microl(iter|itre)?s?|cubicmillimeters?)$/i.test(bare)) return "per µL";
    return /^uln$/i.test(bare) ? "times the upper limit of normal" : unit.trim();
  }
  const amount = (value, unit) => `${tidy(value)}${unit ? " " + unitWords(unit) : ""}`;

  /* ---- state ---- */
  const state = {patient: null, base: 0, day: 0, changes: {}};
  let now, then, original;            // every verdict: on the first day, on the chosen day, and before any change
  const name = () => state.patient.name.split(" ")[0];
  const she = () => state.patient.sex === "female" ? ["she", "her"] : ["he", "his"];

  /* What a visitor may change, and where it lands in the record. */
  const CONTROLS = {
    age: {min: 18, max: 95, get: p => N.age(N.day(p.dob), state.base),
      set: (p, v) => { p.dob = String(+p.dob.slice(0, 4) + N.age(N.day(p.dob), state.base) - v) + p.dob.slice(4); }},
    dose: {min: 0, max: 400, has: p => p.events.systemic.length, get: p => state.base - Math.max(...p.events.systemic.map(c => N.day(c.last_dose))),
      set: (p, v) => p.events.systemic.forEach(c => { c.last_dose = N.iso(state.base - v); })},
    radio: {min: 0, max: 400, has: p => p.events.radiotherapy.length, get: p => state.base - Math.max(...p.events.radiotherapy.map(c => N.day(c.end))),
      set: (p, v) => p.events.radiotherapy.forEach(c => { c.end = N.iso(state.base - v); })},
    platelets: {min: 5, max: 600, get: p => p.facts.platelets, set: (p, v) => { p.facts.platelets = v; }},
    ecog: {min: 0, max: 4, get: p => p.facts.ecog, set: (p, v) => { p.facts.ecog = v; }},
  };
  const TRY = {dana: ["dose", 28, "28 days since her last dose"], marcus: ["platelets", 100, "100 platelets"], helen: ["age", 75, "an age of 75"]};

  function changed() {
    const p = structuredClone(state.patient);
    for (const [key, value] of Object.entries(state.changes)) CONTROLS[key].set(p, value);
    return p;
  }
  const tally = verdicts => {
    const t = {open: 0, dated: 0, hinges: 0, "ruled out": 0};
    for (const v of verdicts) t[v.status]++;
    return t;
  };

  /* ---- a trial, in the list ---- */
  const quoted = (trial, rule) => typeof rule.from === "string" ? {text: rule.from, from: 0, to: rule.from.length}
    : {text: rule.line === -1 ? trial.title : trial.lines[rule.line], from: rule.from, to: rule.to};

  function said(trial, rule, pen) {
    const q = quoted(trial, rule);
    const where = rule.line === -1 ? "The trial's title" : rule.line === 0 ? "The trial's registry form"
      : `${cap(rule.section)} criteria, line ${rule.line}`;
    return `<blockquote class="said"><span class="where">${where}</span>${esc(q.text.slice(0, q.from))}<mark class="${pen}">${esc(q.text.slice(q.from, q.to))}</mark>${esc(q.text.slice(q.to))}</blockquote>`;
  }
  const needs = r => ["present", "absent"].includes(r.op) ? "" : `${OPS[r.op]} ${amount(r.asked, r.askedUnit)}`;
  function ruleWords(r) {
    const verb = r.section === "exclusion" ? "excludes" : "requires";
    if (r.said === "present" || r.said === "absent") return `${verb}: ${r.said === "absent" ? "no " : ""}${r.label}`;
    return `${verb}: ${r.label} ${OPS[r.said]} ${amount(r.value, r.unit)}`;
  }
  const head = t => `<h4><a href="https://clinicaltrials.gov/study/${t.nct}" target="_blank" rel="noopener">${esc(t.title)}</a></h4><p class="meta">${
    esc([t.nct, t.phase.toLowerCase().replace("_", " ").replace(/phase(\d), phase(\d)/, "phase $1 and $2").replace(/phase(\d)/, "phase $1"), t.sponsor].filter(Boolean).join(", "))}</p>`;

  /* "24 Oct, last dose of carboplatin, plus 28 days (the rule says 4 weeks): clears Sat 21 Nov" */
  function sum(rule, o, p) {
    if (o.turns) return `${cap(she()[0])} turns ${o.turns} on <b>${say(o.opens, "year")}</b>`;
    const on = d => N.day(d) === o.since;
    const covered = (list, column) => p.covers[rule.covers][column].map(i => p.events[list][i]);
    const event = rule.variable === "washout_systemic_days"
      ? `last dose of ${(o.drug ? [o.drug] : covered("systemic", 0).filter(c => on(c.last_dose)).map(c => c.agent)).join(" and ")}`
      : rule.variable === "washout_radiotherapy_days"
        ? `end of ${covered("radiotherapy", 1).filter(c => on(c.end)).map(c => `${c.intent} radiotherapy to the ${c.site}`)[0]}`
        : {washout_surgery_days: "last operation", washout_steroid_days: "last steroid dose", washout_investigational_days: "last trial drug",
          washout_live_vaccine_days: "last live vaccine", days_since_cardiac_event: "last heart event",
          days_since_other_malignancy: "diagnosis of the earlier cancer"}[rule.variable];
    const why = o.hours ? ` (${rule.halfLives} half-lives of ${o.hours} hours)`
      : rule.unit && !/^days?$/.test(rule.unit) ? ` (the rule says ${rule.value} ${rule.unit})` : "";
    const from = yearOf(o.since) === yearOf(state.base) ? say(o.since, "bare") : say(o.since, "year");
    return `${from}, ${esc(event)}, plus ${plural(o.opens - o.since, "day")}${esc(why)}: clears <b>${sayFull(o.opens, "short")}</b>`;
  }
  /* "Platelet count: at least 100 10^9/L. Marcus: 92." */
  function gap(rule, o) {
    const want = rule.op === "present" ? "asked for" : rule.op === "absent" ? "not allowed" : needs(rule);
    const have = o.have === true ? "yes" : o.have === false ? "no" : typeof o.have === "number" && rule.kind === "timed" && rule.variable !== "age_years"
      ? plural(o.have, "day") : o.have === "not covered" ? "never had that kind" : tidy(o.have);
    return `${esc(cap(rule.label))}: ${esc(want)}. ${esc(name())}: ${esc(have)}.${o.closes ? " It holds today, but no longer on the day the rest clears." : ""}`;
  }
  const each = (v, kind, make) => v.trial.rules.map((r, i) => v.outcomes[i].result === "fail" && v.outcomes[i].kind === kind ? [r, v.outcomes[i]] : null)
    .filter(Boolean).sort((a, b) => (b[1].opens || 0) - (a[1].opens || 0)).map(([r, o]) => make(r, o)).join("");
  const waits = (v, p) => each(v, "timed", (r, o) => `${said(v.trial, r, "m-wait")}<p class="sum">${sum(r, o, p)}</p>`);

  function checks(v, other = "other ") {
    if (!v.trial.rules.length) return `<p class="sum">No rule could be read from its text, so nothing was checked.</p>`;
    const met = [], open = [];
    v.trial.rules.forEach((r, i) => {
      const o = v.outcomes[i];
      if (o.result === "pass") met.push(`<li>${esc(ruleWords(r))}${o.instead ? ", or the other limit in that sentence, which is met" : ""}</li>`);
      if (o.result === "unknown") open.push(`<li class="u"><span class="m-doubt">${esc(ruleWords(r))}</span>: ${esc(o.why)}</li>`);
    });
    return `<details><summary>${plural(met.length, other + "rule")} met, ${open.length ? open.length + " not checked" : "none left unchecked"}</summary><ul class="checks">${open.concat(met).join("")}</ul></details>`;
  }
  const byTrust = (a, b) => a.unchecked - b.unchecked || b.met - a.met || (a.trial.nct < b.trial.nct ? 1 : -1);

  /* Long lists are written only when somebody opens them. */
  const later = new Map();
  let laterId = 0;
  function more(label, make) {
    later.set(String(++laterId), make);
    return `<details class="more" data-later="${laterId}"><summary>${label}</summary><div></div></details>`;
  }
  document.addEventListener("toggle", e => {
    const make = e.target.open && later.get(e.target.dataset?.later);
    if (make) { e.target.lastElementChild.innerHTML = make(); later.delete(e.target.dataset.later); }
  }, true);
  const listOf = items => `<ul class="list">${items.map(x => `<li>${x}</li>`).join("")}</ul>`;

  /* ---- the chart ---- */
  let chart = null;
  const ruler = document.createElement("canvas").getContext("2d");
  const widthOf = text => { ruler.font = `13px "Instrument Sans", sans-serif`; return ruler.measureText(text).width; };

  function datesOf(verdicts) {
    const groups = new Map();
    for (const v of verdicts) {
      if (v.status !== "dated" || v.opens > state.base + YEAR) continue;
      const g = groups.get(v.opens) || {date: v.opens, start: Infinity, trials: []};
      for (const o of v.outcomes) if (o.opens === v.opens && o.since !== undefined) g.start = Math.min(g.start, o.since);
      g.trials.push(v);
      groups.set(v.opens, g);
    }
    return [...groups.values()].sort((a, b) => a.date - b.date).map(g => ({...g, start: Number.isFinite(g.start) ? g.start : state.base, trials: g.trials.sort(byTrust)}));
  }

  function drawChart(p) {
    const host = $("plot"), rows = datesOf(now);
    chart = null;
    $("play").hidden = $("chart-hint").hidden = !rows.length;
    if (!rows.length) {
      $("chart-title").textContent = "No waiting period left to show";
      host.style.height = "";
      host.innerHTML = `<p class="nothing">What does stand in ${esc(name())}'s way is listed below.</p>`;
      return;
    }
    const events = [];
    const doses = p.events.systemic.map(c => N.day(c.last_dose)), radio = p.events.radiotherapy.map(c => N.day(c.end));
    if (doses.length) events.push({day: Math.max(...doses), text: "last dose"});
    if (radio.length) events.push({day: Math.max(...radio), text: "radiotherapy"});
    const near = events.filter(e => e.day > state.base - 100).sort((a, b) => a.day - b.day);
    const from = Math.min(state.base, ...near.map(e => e.day), ...rows.map(r => r.start).filter(s => s > state.base - 100)) - 3;
    const last = rows[rows.length - 1].date, to = last <= state.base + DAYS_SHOWN - 7 ? Math.max(last + 7, state.base + 28) : state.base + DAYS_SHOWN;
    const width = host.clientWidth, narrow = width < 560, x = day => Math.max(0, Math.min(1, (day - from) / (to - from))) * width;
    const TOP = 34, FLAG = 20, ROW = 27;

    // the treatments the waits count from, each on a line of its own
    const flags = near.map((e, i) => {
      const text = `${e.text}, ${say(e.day, "bare")}`;
      return {...e, text, top: TOP + 14 + i * FLAG, left: Math.max(0, Math.min(width - widthOf(text) - 4, x(e.day) + 5))};
    });
    const rowsTop = TOP + 16 + flags.length * FLAG, height = rowsTop + rows.length * ROW;
    const html = flags.map(f => `<span class="line" style="left:${x(f.day)}px;top:${f.top + 3}px;height:${height - f.top - 3}px"></span><span class="flag" style="left:${f.left}px;top:${f.top}px">${esc(f.text)}</span>`);
    rows.forEach((r, i) => {
      const beyond = r.date > to, end = x(r.date), n = r.trials.length;
      const room = beyond ? 9e3 : width - end - 8, label = say(r.date, beyond ? "year" : narrow ? "bare" : "short");
      const pitch = narrow ? 6.5 : 9, labelWidth = widthOf(label) + (n > 3 ? 32 : 10), fewest = Math.ceil(n / (narrow ? 4 : 2));
      const perLine = Math.min(n, Math.max(fewest, Math.floor((room - labelWidth) / pitch)));
      const dots = `<span class="dots" style="width:${Math.ceil(perLine * pitch)}px">${"<i></i>".repeat(n)}</span>`;
      const tag = `<span>${label}</span>${dots}${n > 3 ? `<b>${n}</b>` : ""}`;
      // a label that has no room to the right of its bar goes inside it
      const inside = beyond || room < labelWidth + fewest * pitch;
      html.push(`<button type="button" class="row${beyond ? " beyond" : ""}" data-date="${r.date}" style="top:${rowsTop + i * ROW}px" aria-label="${esc(`${say(r.date, "long")} ${yearOf(r.date)}: ${plural(n, "trial")} open. Go to the list.`)}">
        <span class="stroke" style="left:${x(r.start)}px;width:${Math.max(6, end - x(r.start))}px"></span>
        <span class="tag${inside ? " inside" : ""}" style="${inside ? `right:${width - end + (beyond ? 6 : 8)}px;color:#1E2B45` : `left:${end + 8}px`}">${tag}</span></button>`);
    });
    const ticks = [];
    for (let d = from + 1; d < to; d++) if (/-(01|15)$/.test(N.iso(d)) && x(d) > 18 && x(d) < width - 22) ticks.push(d);
    html.push(`<div class="ticks" style="top:${height + 4}px">${(narrow ? ticks.filter(d => N.iso(d).endsWith("-01") || ticks.length < 4) : ticks).map(d => `<span style="left:${x(d)}px">${say(d, "bare")}</span>`).join("")}</div>`);
    const left = x(state.base), run = x(to) - left;
    html.push(`<div class="track" style="top:${TOP - 6}px;left:${left}px;width:${run}px"></div><div class="now" style="top:14px;height:${height - 10}px"></div><div class="pill" style="top:-6px"></div>
      <input type="range" id="day" min="0" max="${to - state.base}" step="1" value="0" aria-label="The day" style="top:${TOP - 20}px;left:${left - 14}px;width:${run + 28}px">`);
    host.style.height = `${height + 30}px`;
    host.innerHTML = html.join("");

    chart = {rows, x, to, width, total: rows.reduce((s, r) => s + r.trials.length, 0), buttons: [...host.querySelectorAll(".row")], slider: $("day")};
    chart.slider.addEventListener("input", () => { moveTo(state.base + +chart.slider.value); stop(); });
    chart.slider.addEventListener("change", settle);
    const tip = document.createElement("div");
    tip.className = "tip"; tip.hidden = true;
    host.append(tip);
    chart.buttons.forEach((button, i) => {
      const r = rows[i];
      const show = () => {
        tip.innerHTML = `<b>${say(r.date, "long")} ${yearOf(r.date)}</b>: ${plural(r.trials.length, "trial")}<ul>${r.trials.slice(0, 3).map(v => `<li>${esc(v.trial.title)}</li>`).join("")}</ul>${r.trials.length > 3 ? `and ${r.trials.length - 3} more` : ""}`;
        tip.hidden = false;
        tip.style.top = `${rowsTop + i * ROW + ROW}px`;
        tip.style.left = `${Math.max(0, Math.min(width - tip.offsetWidth, x(r.date) - 130))}px`;
      };
      const hide = () => { tip.hidden = true; };
      if (matchMedia("(hover: hover)").matches) { button.addEventListener("mouseenter", show); button.addEventListener("mouseleave", hide); }
      button.addEventListener("focus", () => button.matches(":focus-visible") && show()); button.addEventListener("blur", hide);
      button.addEventListener("click", () => goTo(`d-${r.date}`));
    });
  }
  const goTo = id => $(id)?.scrollIntoView({behavior: calm.matches ? "auto" : "smooth"});

  /* ---- the day ---- */
  function moveTo(day) {
    state.day = day;
    then = day === state.base ? now : N.matchAll(trials, changed(), day);
    drawStand();
    if (!chart) return;
    const status = new Map(then.map(v => [v.trial.nct, v.status])), at = chart.x(day);
    const open = chart.rows.reduce((s, r) => s + r.trials.filter(v => status.get(v.trial.nct) === "open").length, 0);
    const {total} = chart;
    const words = total === 1 ? `the one trial is ${open ? "open" : "not open yet"}` : open === 0 ? `none of the ${total} is open yet`
      : open === total ? `all ${total} are open` : `${open} of the ${total} ${open === 1 ? "is" : "are"} open`;
    $("chart-title").textContent = `${say(day, "long")}: ${words}`;
    chart.buttons.forEach((b, i) => b.classList.toggle("on", chart.rows[i].date <= day));
    chart.slider.value = day - state.base;
    chart.slider.setAttribute("aria-valuetext", `${say(day, "long")}, ${words}`);
    const plot = $("plot"), pill = plot.querySelector(".pill");
    plot.querySelector(".now").style.left = `${at}px`;
    pill.textContent = say(day, "short");
    pill.style.left = `${Math.max(pill.offsetWidth / 2, Math.min(chart.width - pill.offsetWidth / 2, at))}px`;
  }
  /* When the day has come to rest, the lists and the address follow. */
  function settle() {
    drawLists();
    $("spoken").textContent = $("chart-title").textContent;
    history.replaceState(null, "", `#${state.patient.id}${state.day === state.base ? "" : "/" + N.iso(state.day)}`);
  }

  let timer = null;
  function stop() {
    clearInterval(timer);
    timer = null;
    $("play").textContent = state.day === state.base ? "Let the days pass" : `Back to ${say(state.base, "bare")}`;
  }
  $("play").addEventListener("click", () => {
    if (timer) { stop(); settle(); return; }
    if (state.day !== state.base) { moveTo(state.base); stop(); settle(); return; }
    $("play").textContent = "Stop here";
    timer = setInterval(() => {
      if (state.day >= chart.to) { stop(); settle(); } else moveTo(state.day + 1);
    }, 130);
  });

  /* ---- where all trials stand ---- */
  const GROUPS = [
    ["open", "g-open", "open", "open", "Nothing that was checked rules them out. A yes/no search shows these and nothing else."],
    ["dated", "g-dated", "dates", "open on a known date", "Only a waiting period was found in the way."],
    ["hinges", "g-hinges", "values", "hinge on a test result", "A blood count or a performance score. Nobody can say when it will change."],
    ["ruled out", "g-out", "out", "ruled out", "By a mutation, a stage or an earlier treatment. Waiting does not change that."],
  ];
  function drawStand() {
    const t = tally(then), was = tally(original), moved = state.day !== state.base || Object.keys(state.changes).length;
    $("stand-title").textContent = `Where all ${num(trials.length)} trials stand for ${name()} on ${say(state.day, "long")}`;
    $("bar").innerHTML = GROUPS.map(([key, colour]) => `<span class="${colour}" style="flex:${t[key]} 0 0"></span>`).join("");
    $("groups").innerHTML = GROUPS.map(([key, colour, target, label, words]) => {
      const by = t[key] - was[key], far = key === "dated" ? then.filter(v => v.opens > state.base + YEAR).length : 0;
      return `<li><a href="#${target}" data-go="${target}"><i class="${colour}"></i><b class="n">${num(t[key])}</b><span>${label}</span></a>${moved && by ? `<span class="delta">${by > 0 ? "+" : "−"}${num(Math.abs(by))}</span>` : ""}<p>${words}${far ? ` ${far === 1 ? "One opens" : `${num(far)} open`} more than a year from now.` : ""}</p></li>`;
    }).join("");
  }
  $("groups").addEventListener("click", e => {
    const link = e.target.closest("[data-go]");
    if (link) { e.preventDefault(); goTo(link.dataset.go); }
  });

  /* ---- what if ---- */
  function drawWhatIf() {
    const p = changed(), [he, his] = she();
    const box = (key, label) => {
      const c = CONTROLS[key], cls = key in state.changes ? ' class="changed"' : "";
      return `<input type="number" inputmode="numeric" data-key="${key}" min="${c.min}" max="${c.max}" value="${c.get(p)}" aria-label="${label}"${cls}>`;
    };
    const had = [["dose", `${his} last dose`, "Days since the last dose"], ["radio", `${his} radiotherapy`, "Days since the radiotherapy"]]
      .filter(([key]) => CONTROLS[key].has(p)).map(([key, words, label]) => `${words} ${box(key, label)} days ago`).join(" and ");
    const score = `<select data-key="ecog" aria-label="Performance score"${"ecog" in state.changes ? ' class="changed"' : ""}>${[0, 1, 2, 3, 4].map(n => `<option${n === p.facts.ecog ? " selected" : ""}>${n}</option>`).join("")}</select>`;
    const [key, value, words] = TRY[state.patient.id] || [];
    $("whatif").innerHTML = `<p>What if ${esc(name())} were ${box("age", "Age")}, had ${had}, with ${box("platelets", "Platelet count")} platelets and a performance score of ${score}?</p>
      <p class="hint">Change a number and all ${num(trials.length)} trials are matched again. Platelets are a blood count in billions per litre. The performance score runs from 0, fully active, to 4, in bed all day.</p>
      <div class="try">${key && state.changes[key] !== value ? `<button type="button" class="plain" data-try="${key}" data-value="${value}">Try ${words}</button>` : ""}${
        Object.keys(state.changes).length ? `<button type="button" class="plain" data-reset>Put ${esc(name())}'s record back</button>` : ""}</div>`;
  }
  function change(key, value) {
    const c = CONTROLS[key], v = Math.round(Math.max(c.min, Math.min(c.max, value)));
    if (!Number.isFinite(value)) { drawWhatIf(); return; }
    if (v === c.get(state.patient)) delete state.changes[key]; else state.changes[key] = v;
    recompute(state.day);
  }
  $("whatif").addEventListener("submit", e => e.preventDefault());
  $("whatif").addEventListener("change", e => e.target.dataset.key && change(e.target.dataset.key, e.target.value === "" ? NaN : +e.target.value));
  $("whatif").addEventListener("click", e => {
    const t = e.target.dataset;
    if (t.try) change(t.try, +t.value);
    if ("reset" in t) { state.changes = {}; recompute(state.day); }
  });

  /* ---- the lists ---- */
  function drawLists() {
    const p = changed(), who = esc(name()), today = esc(say(state.day, "long"));
    later.clear();
    const groups = datesOf(now), far = now.filter(v => v.status === "dated" && v.opens > state.base + YEAR).sort((a, b) => a.opens - b.opens);
    const trial = v => `<article class="trial">${head(v.trial)}${waits(v, p)}${checks(v)}</article>`;
    $("dates").innerHTML = groups.length || far.length ? `<h2 id="h-dates">Opening dates</h2>
      <p class="intro">Each date is the day a trial's last waiting period ends for ${who}. The marked words set the wait, and the line below them is the sum.</p>${
      groups.map(g => `<div class="day" id="d-${g.date}"><h3><time datetime="${N.iso(g.date)}">${sayFull(g.date, "long")}</time><small>${plural(g.trials.length, "trial")}, in ${plural(g.date - state.base, "day")}</small></h3><div class="trials">${
        g.trials.slice(0, FIRST_FEW).map(trial).join("")}${g.trials.length > FIRST_FEW ? more(`Show the other ${g.trials.length - FIRST_FEW}`, () => g.trials.slice(FIRST_FEW).map(trial).join("")) : ""}</div></div>`).join("")}${
      far.length ? `<div class="day"><h3>More than a year away<small>${plural(far.length, "trial")}</small></h3><div class="trials"><p class="intro" style="margin-top:0">Most trials stop taking patients long before. They are listed so that nothing is hidden.</p>${
        more(`Show ${far.length === 1 ? "it" : "all " + far.length}`, () => far.map(trial).join(""))}</div></div>` : ""}` : "";

    const pick = status => then.filter(v => v.status === status);
    const long = v => v.outcomes.some(o => o.opens > state.base + YEAR) ? 1 : 0;
    const values = pick("hinges").sort((a, b) => long(a) - long(b) || a.gap - b.gap || (a.trial.nct < b.trial.nct ? 1 : -1));
    const value = v => `${head(v.trial)}${each(v, "mutable", (r, o) => `${said(v.trial, r, "m-value")}<p class="sum">${gap(r, o)}</p>`)}${waits(v, p)}${checks(v)}`;
    $("values").innerHTML = `<h2 id="h-values">If a test result changes</h2>
      <p class="intro">On ${today} a test result or a performance score stands in the way of these, and for some a waiting period too. Closest first: each gap is measured against how much that value usually varies.</p>${
      values.length ? listOf(values.slice(0, FIRST_FEW).map(value)) + (values.length > FIRST_FEW ? more(`Show the other ${num(values.length - FIRST_FEW)}`, () => listOf(values.slice(FIRST_FEW).map(value))) : "") : `<p class="intro">None on that day.</p>`}`;

    const open = pick("open").sort((a, b) => b.met - a.met || a.unchecked - b.unchecked), judged = audited();
    $("open").innerHTML = `<h2 id="h-open">Open on ${today}</h2>
      <p class="intro">No rule that could be checked shuts ${who} out of these. That is not a promise. Of ${judged.open + judged.open_unsettled + judged.not_open} such trials in blind checks, ${judged.open} were open, ${judged.open_unsettled} turned on something the record does not say, such as an antigen on the tumour, and ${judged.not_open} were not open.</p>${
      open.length ? more(`Show all ${num(open.length)}, those with the most rules met first`, () => listOf(open.map(v => head(v.trial) + checks(v, "")))) : `<p class="intro">None on that day.</p>`}`;

    const out = pick("ruled out").sort((a, b) => a.trial.nct < b.trial.nct ? 1 : -1), firstRule = v => v.trial.rules[v.outcomes.findIndex(o => o.kind === "fixed" && o.result === "fail")];
    const reasons = new Map();
    for (const v of out) { const l = firstRule(v).label; reasons.set(l, (reasons.get(l) || 0) + 1); }
    $("out").innerHTML = `<h2 id="h-out">Ruled out</h2>
      <p class="intro">By something waiting does not change. The first reason found, most common first:</p>
      <ul class="reasons">${[...reasons].sort((a, b) => b[1] - a[1]).slice(0, 6).map(([l, n]) => `<li>${esc(l)}: ${plural(n, "trial")}</li>`).join("")}</ul>${
      more(`Show all ${num(out.length)}, each with the sentence that rules it out`, () => listOf(out.map(v => {
        const i = v.outcomes.findIndex(o => o.kind === "fixed" && o.result === "fail"), others = v.outcomes.filter(o => o.kind === "fixed" && o.result === "fail").length - 1;
        return `${head(v.trial)}${said(v.trial, v.trial.rules[i], "m-never")}<p class="sum">${gap(v.trial.rules[i], v.outcomes[i])}${others ? ` And ${plural(others, "other rule")} of this kind.` : ""}</p>`;
      })))}`;
  }

  /* The blind checks added up, all of them or only the named ones. */
  function audited(...names) {
    const rounds = names.length ? names.map(n => D.audit[n]) : Object.values(D.audit), sum = {};
    for (const round of rounds) for (const [key, n] of Object.entries(round)) sum[key] = (sum[key] || 0) + n;
    return sum;
  }

  function drawMethod() {
    const r = D.read, all = audited(), rounds = [D.audit.first, D.audit.second, D.audit.third];
    const row = (label, right, of) => `<tr><th>${label}</th>${rounds.map(a => `<td>${a[of] ? `${a[right]} of ${a[of]}` : "not judged"}</td>`).join("")}</tr>`;
    const example = e => {
      const at = e.text.indexOf(e.raw);
      return `<blockquote class="said"><span class="where">${esc(e.nct)}</span>${esc(e.text.slice(0, at))}<span class="m-doubt">${esc(e.raw)}</span>${esc(e.text.slice(at + e.raw.length))}</blockquote><p class="sum">Read as "${esc(e.record)}". Refused: ${esc(e.reason)}.</p>`;
    };
    $("how").innerHTML = `<h2 id="h-how">How it works, and how far to trust it</h2>
      <p>Every sentence in the entry rules of ${num(trials.length)} lung cancer trials was read into small rules: what is measured, the comparison, the number, and the words it came from. That gave ${num(r.criteria)} rules, with ${num(r.title)} more from the trials' titles and ${num(r.form)} age and sex limits from the registry's form. No model does the reading, only written patterns.</p>
      <p>A second reader, written separately, checks each rule against its own sentence. It refused ${num(r.refused)}. A refused rule is never used for or against anyone, it is listed as not checked. The most common reasons:</p>
      <ul class="reasons">${r.refused_kinds.slice(0, 5).map(([k, n]) => `<li>${esc(k)}: ${num(n)}</li>`).join("")}</ul>
      <details class="more"><summary>${plural(r.refused_examples.length, "example")} of a refused rule</summary>${listOf(r.refused_examples.map(example))}</details>
      <p>What is left is held against the patient. A rule that fails is sorted by what would have to happen for it to stop failing. If time is enough, it gets a date. A test result might change, but nobody knows when. A mutation or a treatment already given stays.</p>
      <h3>Checked against the trials' own text</h3>
      <p>An AI agent read ${all.dated + all.ruled_out + all.limits + all.open + all.open_unsettled + all.not_open} pairs of a patient and a trial and wrote down its answer without seeing this page's. The first two rounds led to fixes, the third judged the page as it is now. No clinician has checked any of it.</p>
      <table><thead><tr><th></th><th>First round, before its fixes</th><th>Second round, before its fixes</th><th>Third round, this version</th></tr></thead><tbody>
        ${row("The date was right", "dates_right", "dated")}
        ${row("With a date, but shut out by another rule this page missed", "shut_out_anyway", "dated")}
        ${row("The test result named does stand in the way", "limit_holds", "limits")}
        ${row("With a test result, but shut out by another rule this page missed", "limit_but_shut_out_anyway", "limits")}
        ${row("Ruled out, and rightly", "ruled_out_holds", "ruled_out")}</tbody></table>
      <p>Every verdict, the code and the tests are in <a href="https://github.com/Joshua-Anojulu/nearmiss">the repository</a>.</p>`;
  }

  /* ---- put together ---- */
  function drawLead() {
    const groups = datesOf(now), n = groups.reduce((s, g) => s + g.trials.length, 0), p = state.patient, who = esc(name());
    $("headline").innerHTML = n ? `<span>${n === 1 ? "One trial turns" : `${num(n)} trials turn`} ${who} away today.</span> <span>The only reason found: it is too soon.</span>`
      : `Waiting alone opens no trial to ${who} within a year.`;
    const [first] = groups, most = [...groups].sort((a, b) => b.trials.length - a.trials.length)[0];
    const wait = first && first.date - state.base;
    $("first").textContent = !first ? "" : `${n === 1 ? "It" : "The first"} opens ${wait === 1 ? "tomorrow, " : "on "}${say(first.date, "long")}${wait === 1 ? "" : `, in ${plural(wait, "day")}`}.${
      most !== first && most.trials.length >= 5 ? ` ${most.trials.length} open together on ${say(most.date, "long")}.` : ""}`;
    const touched = Object.keys(state.changes).length;
    $("who").innerHTML = `${touched ? `You have changed ${who}'s record.` : esc(p.plain)} ${cap(she()[0])} is invented, and today is ${say(state.base, "bare")} ${yearOf(state.base)} here. <details><summary>${cap(she()[1])} record${touched ? " before that" : ""}</summary><span class="record">${esc(p.summary)}</span></details>`;
    const B = audited("second", "third");
    $("trust").innerHTML = `<strong>How far to trust a date:</strong> in two blind checks ${B.dates_right} of ${B.dated} were right, and in ${B.shut_out_anyway} the trial had another rule against the patient that this page had missed. No clinician has reviewed it, and it is not medical advice.`;
  }
  function recompute(day) {
    const p = changed();
    now = N.matchAll(trials, p, state.base);
    drawLead();
    drawChart(p);
    drawWhatIf();
    moveTo(chart ? Math.min(day, chart.to) : state.base);
    stop();
    settle();
  }
  function choose(hash) {
    const [id, date] = hash.replace(/^#/, "").split("/");
    state.patient = D.patients.find(p => p.id === id) || D.patients[0];
    state.base = N.day(state.patient.as_of);
    state.changes = {};
    original = N.matchAll(trials, state.patient, state.base);
    document.querySelectorAll(".patients button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.id === state.patient.id)));
    recompute(/^\d{4}-\d\d-\d\d$/.test(date) ? Math.max(state.base, N.day(date)) : state.base);
  }

  for (const p of D.patients) {
    const b = document.createElement("button");
    b.type = "button"; b.dataset.id = p.id; b.textContent = p.name;
    b.addEventListener("click", () => choose(p.id));
    document.querySelector(".patients").append(b);
  }
  document.querySelector(".brand").addEventListener("click", e => { e.preventDefault(); choose(D.patients[0].id); scrollTo(0, 0); });
  $("source").textContent = `Trials: ClinicalTrials.gov, recruiting interventional studies that match "${D.source.query["query.cond"]}", as of ${say(N.day(D.source.data_timestamp.slice(0, 10)), "year")}. Some will have closed since.`;
  drawMethod();
  choose(location.hash);
  addEventListener("hashchange", () => { if (D.patients.some(p => location.hash.startsWith("#" + p.id))) choose(location.hash); });
  let resized, width = innerWidth;
  addEventListener("resize", () => {
    if (innerWidth === width) return;          // a phone's address bar sliding away is no reason to draw again
    width = innerWidth;
    clearTimeout(resized);
    resized = setTimeout(() => { const day = state.day; drawChart(changed()); moveTo(chart ? Math.min(day, chart.to) : day); }, 150);
  });
  document.fonts?.ready.then(() => { const day = state.day; drawChart(changed()); moveTo(chart ? Math.min(day, chart.to) : day); });
})();
