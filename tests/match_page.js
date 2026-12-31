/* Run the page's matcher on patients and days given as JSON on stdin, and print
   every verdict. Called by tests/test_page.py. */
const fs = require("fs"), path = require("path");
const web = path.join(__dirname, "..", "web");
const Nearmiss = require(path.join(web, "match.js"));
const {data, cases} = JSON.parse(fs.readFileSync(0, "utf8"));
const trials = Nearmiss.unpack(data);
const out = cases.map(({patient, day}) => Nearmiss.matchAll(trials, patient, Nearmiss.day(day)).map(v => [
  v.status, v.opens === null ? null : Nearmiss.iso(v.opens),
  v.outcomes.map(o => o.result[0] + (o.result === "fail" ? o.kind[0] + (o.opens ? Nearmiss.iso(o.opens) : "") : "")).join(" "),
]));
process.stdout.write(JSON.stringify(out));
