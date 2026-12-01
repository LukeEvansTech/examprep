// Runs the REAL TypeScript rules over a fixed battery of inputs and writes the results to
// tests/oracle.json, which tests/test_oracle.py asserts the Python port reproduces exactly.
//   TZ=Europe/London LC_ALL=en_US.UTF-8 node tests/py/gen-oracle.mjs
// Needs the TypeScript dependencies installed (ts-fsrs is imported by logic.ts).
// Without --full it writes a deterministic sample under 1 MB: every hand-picked case plus a
// seeded random subset of each area. With --full it writes the whole battery (about 8 MB).
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { resolve } from "../../shared/resolve.ts";
import * as L from "../../web/src/logic.ts";
import { md } from "../../web/src/md.ts";

let seed = 20261201;
const rnd = () => ((seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 2 ** 32);
const ri = (n) => Math.floor(rnd() * n);
const pickOf = (xs) => xs[ri(xs.length)];

const LETTERS = ["A", "B", "C", "D", "E", "F", "é", "Z", "a", "😀", "～", "\ud83d", "́"];
const word = (n) => Array.from({ length: 1 + ri(n) }, () => pickOf(LETTERS)).join("");
const TOPICS = ["Topic 1", "topic 1", "Topic 10", "Topic 2", "Éclair", "eclair", "Eclair", "zebra", "Zebra", "_x", "-x", "a b", "ab", "a-b", "a_b", "1", "10", "2", "Ä", "Z", "ä", "ß", "ss", "ñ", "n", "o", "😀", "", " ", "Topic  1", "A", "a", "B", "b", "éclair", "éclair", "Alpha (1)", "Alpha 1", "alpha", "Beta", "beta ", "Design identity", "Manage resources", "Plan & design", "Plan and design", "Q&A"];
const full = process.argv.includes("--full");
const cases = {};
let hand = true; // false while a loop of generated cases runs
const add = (area, input, output) => (cases[area] ??= []).push({ in: input, out: output, ...(hand ? { hand: true } : {}) });
const out = (x) => JSON.parse(JSON.stringify(x === undefined ? null : x));

// ---- resolve ----
hand = true;
const mkQuestion = (over = {}) => ({ id: "1", number: 1, topic: "", kind: "single", stemHtml: "", images: [], choices: [], pick: 1, suggested: "D", suggestedImage: null, votes: [], discussionId: null, ...over });
const mkEnrichment = (over = {}) => ({ id: "1", explanation: "", docsAnswer: "D", docsVerdict: "agrees", sources: [], review: "unreviewed", ...over });
const verdicts = ["agrees", "disagrees", "unclear"];
const resolveCase = (q, e) => add("resolve", { q, e: e ?? null }, resolve(q, e ?? undefined));
// the six cases of resolve.test.ts
resolveCase(mkQuestion({ votes: [{ answer: "A", percent: 100, votes: 3 }] }), mkEnrichment({ docsAnswer: "A", docsVerdict: "disagrees" }));
resolveCase(mkQuestion({ votes: [{ answer: "A", percent: 60, votes: 3 }, { answer: "B", percent: 40, votes: 2 }] }), mkEnrichment({ docsAnswer: "A" }));
resolveCase(mkQuestion({ votes: [{ answer: "A", percent: 100, votes: 4 }] }), mkEnrichment({ docsAnswer: "D" }));
resolveCase(mkQuestion({ votes: [{ answer: "A", percent: 100, votes: 2 }] }), mkEnrichment());
resolveCase(mkQuestion(), mkEnrichment({ docsAnswer: "CA", docsVerdict: "disagrees" }));
resolveCase(mkQuestion());
resolveCase(mkQuestion({ kind: "hotspot", suggested: null }), mkEnrichment({ docsAnswer: null, docsVerdict: "disagrees", interactive: { type: "hotspot", items: [{ label: "1", options: ["x", "y"], answer: "x", docsAnswer: "y" }, { label: "2", options: ["a", "b"], answer: "a" }] } }));
for (let n = 0; n < 500; n++) {
  hand = false;
  const nv = ri(4);
  const votes = Array.from({ length: nv }, () => ({ answer: word(3), percent: pickOf([0, 33.3, 50, 69.99, 70, 70.01, 100, ri(101)]), votes: ri(5) }));
  const q = mkQuestion({ votes, suggested: pickOf([null, "", word(3)]) });
  let e = null;
  if (rnd() < 0.85) {
    e = mkEnrichment({ docsAnswer: pickOf([null, "", word(3)]), docsVerdict: pickOf(verdicts) });
    if (rnd() < 0.2) e.interactive = { type: "hotspot", items: Array.from({ length: ri(4) }, () => ({ label: "l", options: ["x", "y"], answer: pickOf(["x", "y", ""]), ...(rnd() < 0.5 ? { docsAnswer: pickOf(["x", "y", "", null]) } : {}) })) };
    if (rnd() < 0.05) e.interactive = {};
  }
  if (e?.interactive && !e.interactive.items) e.interactive.items = [];
  resolveCase(q, e);
}

// ---- grading ----
hand = true;
const mkBq = (id, topic, over = {}) => ({ ...mkQuestion({ id, number: Number(id) || 0, topic }), enrichment: null, resolved: { answer: "A", items: null, basis: "suggested", disputed: false }, ...over });
const emptyState = () => ({ session: null, results: [], answers: [], srs: [], overrides: [], notes: [], flags: [], reviews: [], ourVotes: {} });
const interactiveEnr = (review) => ({ id: "x", explanation: "", docsAnswer: null, docsVerdict: "agrees", sources: [], review, interactive: { type: "hotspot", items: [{ label: "x", options: ["a", "b"], answer: "a" }] } });
const randBq = (id) => {
  const kind = pickOf(["single", "multi", "hotspot", "dragdrop"]);
  const inter = rnd() < 0.3;
  const items = inter ? Array.from({ length: ri(3) }, () => pickOf(["a", "b", "é", "😀"])) : null;
  return mkBq(id, pickOf(TOPICS), {
    kind,
    number: pickOf([ri(20), ri(20) + 0.5, -ri(3)]),
    pick: pickOf([0, 1, 2, 3]),
    enrichment: inter ? interactiveEnr(pickOf(["reviewed", "unreviewed"])) : null,
    resolved: inter && rnd() < 0.8 ? { answer: null, items, basis: "docs", disputed: false } : { answer: pickOf([null, "", word(3)]), items: null, basis: "suggested", disputed: false },
  });
};
const randState = (qs) => {
  const s = emptyState();
  for (const q of qs) {
    if (rnd() < 0.2) s.overrides.push({ questionId: q.id, answer: pickOf([null, "", word(3)]), at: "2026-10-08T01:00:00Z" });
    if (rnd() < 0.2) s.reviews.push({ questionId: q.id, status: pickOf(["reviewed", "unreviewed"]), ...(rnd() < 0.5 ? { items: Array.from({ length: ri(3) }, () => pickOf(["a", "b", "é"])) } : {}), at: "2026-10-08T01:00:00Z" });
    if (rnd() < 0.3) s.flags.push({ questionId: q.id, flagged: rnd() < 0.5, at: "x" });
    if (rnd() < 0.1) s.flags.push({ questionId: q.id, flagged: rnd() < 0.5, at: "y" });
  }
  return s;
};
add("grading", { fn: "togglePick", q: mkBq("1", "t"), given: "A", letter: "C" }, L.togglePick(mkBq("1", "t"), "A", "C"));
for (let n = 0; n < 600; n++) {
  hand = false;
  const q = randBq(String(n % 7));
  const s = randState([q]);
  const given = word(4);
  add("grading", { fn: "isCorrect", q, s, given }, L.isCorrect(q, s, given));
  add("grading", { fn: "effectiveAnswer", q, s }, out(L.effectiveAnswer(q, s)));
  add("grading", { fn: "normalise", q, given }, L.normalise(given, q));
  add("grading", { fn: "playable", q, s }, [L.playable(q, s), L.needsReview(q, s)]);
  add("grading", { fn: "togglePick", q, given: word(3), letter: pickOf(LETTERS) }, null);
  const last = cases.grading.at(-1);
  last.out = L.togglePick(q, last.in.given, last.in.letter);
}

// ---- pick, stats, topic stats ----
hand = true;
const FAR_PAST = "2000-01-01T00:00:00.000Z";
const FAR_FUTURE = "2999-01-01T00:00:00.000Z";
const ats = ["2026-10-08T01:00:00Z", "2026-10-08T02:00:00Z", "2026-10-08T01:00:00.000Z", "2026-10-08T01:00:00.001Z", "～", "😀", "", "2026-10-08", "z"];
const randBank = () => {
  const qs = Array.from({ length: 1 + ri(14) }, (_, i) => randBq(String(i + 1)));
  const s = randState(qs);
  for (const q of qs) {
    for (let k = ri(3); k > 0; k--) s.answers.push({ id: `${q.id}-${k}`, questionId: q.id, exam: "x", mode: "study", given: "A", correct: rnd() < 0.5, at: pickOf(ats) });
    if (rnd() < 0.4) s.srs.push({ questionId: q.id, exam: "x", card: {}, due: pickOf([FAR_PAST, FAR_FUTURE, "not a date"]), at: "x" });
  }
  return { qs, s };
};
for (let n = 0; n < 300; n++) {
  hand = false;
  const { qs, s } = randBank();
  add("stats", { qs, s }, { stats: L.stats(qs, s), topics: L.topicStats(qs, s), last: [...L.lastAnswers(s)].map(([k, v]) => [k, v.id]) });
  for (const mode of ["exam", "study", "weak", "srs"]) {
    const p = { mode, order: pickOf(["number", "shuffle", undefined]), count: pickOf([undefined, 0, 1, 3, 2.7, -1]), topic: pickOf([undefined, "", pickOf(TOPICS)]) };
    const ids = L.pickQuestions(qs, s, p).map((q) => q.id);
    const dueSet = L.dueIds(s);
    add("pick", { qs, s, p }, { ids, dueCount: mode === "srs" ? ids.filter((i) => dueSet.has(i)).length : 0 });
  }
}
// the cases of logic.test.ts, verbatim
hand = true;
{
  const qs = [mkBq("1", "T1"), mkBq("2", "T1"), mkBq("3", "T2")];
  const s = emptyState();
  const row = (questionId, correct, at) => ({ id: `${questionId}-${at}`, questionId, exam: "x", mode: "study", given: correct ? "A" : "B", correct, at });
  s.answers = [row("1", false, "2026-10-08T01:00:00Z"), row("1", true, "2026-10-08T02:00:00Z"), row("2", false, "2026-10-08T01:00:00Z")];
  add("stats", { qs, s }, { stats: L.stats(qs, s), topics: L.topicStats(qs, s), last: [...L.lastAnswers(s)].map(([k, v]) => [k, v.id]) });
}

// ---- topic order (localeCompare) ----
hand = true;
for (let n = 0; n < 60; n++) {
  hand = false;
  const topics = Array.from({ length: 2 + ri(8) }, () => pickOf(TOPICS));
  const qs = topics.map((t, i) => mkBq(String(i + 1), t));
  add("topics", { qs, s: emptyState() }, L.topicStats(qs, emptyState()).map((t) => t.topic));
}

// ---- dueIds against a fixed clock, in a zone with daylight saving ----
hand = true;
const NOWS = ["2026-10-08T12:00:00.000Z", "2026-03-29T01:30:00.000Z", "2026-10-25T00:30:00.000Z", "2026-10-25T01:30:00.000Z", "2026-06-15T23:30:00.000Z"];
const DUES = ["2026-10-08T12:00:00.000Z", "2026-10-08T12:00:00.001Z", "2026-10-08T11:59:59.999Z", "2026-10-08T12:00:00Z", "2026-10-08T12:00:00.0009Z", "2026-10-08T12:00:00.1Z", "2026-10-08", "2026-10-08T00:00", "2026-10-08T13:00:00", "2026-10-08T13:00", "2026-10-08 13:00:00", "2026-10-08T14:00:00+02:00", "2026-10-08T14:00:00+0200", "2026-10-08T05:00:00-07:00", "2026-03-29T01:30:00", "2026-03-29T00:30:00", "2026-03-29T02:30:00", "2026-10-25T01:30:00", "2026-10-25T00:30:00", "2026-10-25T00:30:00Z", "2026-06-16T00:30:00", "2026-02-30T00:00:00Z", "2026-13-01", "not a date", "", "2026-10-08T12:00:00+24:00", "2026-10-08T12:00:00+00:60", "2026-10-08T11:00:00+23:59", "2026-10-08T24:00:00Z", "2026-10-08T12:00:60Z", "+002026-10-08T12:00:00Z", "2026-10-08T12:00:00.123456Z", "2026-10-08T12", "2026-10-08T12:00:00z", "2026-10-08T12:00:00 Z", "2026-10-08T12:00:00+24:00", "2026-10-08T12:00:00+00:60"];
for (const now of NOWS) {
  const s = emptyState();
  s.srs = DUES.map((due, i) => ({ questionId: `q${i}`, exam: "x", card: {}, due, at: "x" }));
  add("due", { now, s }, [...L.dueIds(s, new Date(now))].sort());
}

// ---- Date.parse: invalid offsets and fields must be NaN, as in JavaScript ----
hand = true;
const dateCase = (str) => add("dates", { s: str }, Number.isNaN(Date.parse(str)) ? null : Date.parse(str));
for (const str of ["2026-10-08T12:00:00+24:00", "2026-10-08T12:00:00-24:00", "2026-10-08T12:00:00+24:01", "2026-10-08T12:00:00+00:60", "2026-10-08T12:00:00-00:60", "2026-10-08T12:00:00+2400", "2026-10-08T12:00:00+0060", "2026-10-08T12:00:00+99:99", "2026-10-08T12:00:00+23:59", "2026-10-08T12:00:00-23:59", "2026-10-08T12:00:00+00:59", "2026-10-08T12:00:00+0100", "2026-10-08T12:00:00+01", "2026-10-08T12:00:00+1:00", "2026-10-08T12:00:00-00:00", "2026-10-08T12:00+24:00", "2026-10-08T12:00:00.123+00:60", "2026-13-01", "2026-00-10", "2026-10-00", "2026-10-32", "2026-02-30", "2026-02-31", "2026-02-32", "2026-04-31", "2026-10-08T24:00:00Z", "2026-10-08T24:00:00.000Z", "2026-10-08T24:00:00.001Z", "2026-10-08T24:00:01Z", "2026-10-08T24:01:00Z", "2026-10-08T24:00:00", "2026-10-08T25:00:00Z", "2026-10-08T12:60:00Z", "2026-10-08T12:00:60Z", "2026-10-08T12:00:99Z", "2026-10-08T12:00:00.123456789Z", "2026-03-29T01:30:00", "2026-10-25T01:30:00", "2026", "2026-10", "2026-10-08Z", "2026-10-08z", "2026-10-08+01:00", "+002026-10-08T12:00:00Z", "2026-10-08T12:00:00z", "2026-10-08 13:00:00", "2026-10-08T12:00:00 Z", "2026-10-08T12", "", "not a date"]) dateCase(str);
hand = false;
{
  const parts = { mo: ["01", "00", "02", "12", "13"], d: ["01", "00", "29", "30", "31", "32"], h: ["00", "12", "23", "24", "25"], mi: ["00", "59", "60"], s: ["00", "59", "60"], z: ["Z", "", "+00:00", "+01:00", "+14:00", "+23:59", "+24:00", "+00:60", "-23:59", "-24:00", "+0100", "+2400", "+0060"] };
  for (const mo of parts.mo) for (const d of parts.d) dateCase(`2026-${mo}-${d}`);
  for (const h of parts.h) for (const mi of parts.mi) for (const sec of parts.s) for (const z of parts.z) dateCase(`2026-10-08T${h}:${mi}:${sec}${z}`);
}
hand = true;

// ---- reconcile ----
hand = true;
for (let n = 0; n < 300; n++) {
  hand = false;
  const ids = Array.from({ length: ri(7) }, (_, i) => pickOf(["a", "b", "c", "d", "e", "f", "g", "😀", "a"]) + (rnd() < 0.8 ? i : ""));
  const bank = { questions: ids.filter(() => rnd() < 0.6).map((id) => ({ id })) };
  const s = { ids, index: pickOf([0, 1, 2, ri(ids.length + 1), ids.length, -1, ids.length + 2]), extra: "kept" };
  const r = L.reconcile(s, bank);
  add("reconcile", { s, bank }, { r, same: r === s });
}
hand = true;
add("reconcile", { s: { ids: ["a", "b", "c"], index: 1 }, bank: { questions: [{ id: "b" }, { id: "c" }] } }, out({ r: L.reconcile({ ids: ["a", "b", "c"], index: 1 }, { questions: [{ id: "b" }, { id: "c" }] }), same: false }));

// ---- md ----
hand = true;
const MD = ["", "  ", "plain", "a\n\nb", "a\nb", "- one\n- two", "* one\n* two", "• one\n• two", "1. one\n2) two", "1. one\n- two", "**bold** and *em* and `code`", "*a*b*", "**a**b**", "***x***", "* not em *", "a * b * c", "`a*b*c`", "[t](https://x.y/z?a=1&b=2)", "[t](http://x y)", "[t](ftp://x)", "[a](https://x)[b](https://y)", "<script>alert(\"x\")</script> & more", "1 < 2 > 0", "  nbsp  ", "﻿bom", " em space", "x\u001fy", "\x85next\x85", "line\r\nline two\r\n\r\nnext", "a\n\n\n\nb", "- a\n\n- b", "-  spaced", "- nbsp bullet", "-  x", "١. arabic digit", "1.x", "10. ten", "- **a** *b*\n- `c`", "😀 **😀** *😀*", "* x*", "*​x*", "*　x*", "*\x1cx*", "tab\there", "é *é*", "Ünïcode İ ß"];
hand = true;
for (const src of MD) add("md", { src }, md(src));
for (let n = 0; n < 300; n++) {
  hand = false;
  const parts = ["*", "**", "`", "[", "](", ")", "https://a.b", " ", "\n", "\n\n", "- ", "1. ", "x", "é", "😀", "<", "&", "\"", " ", " ", "﻿", "•", "_"];
  const src = Array.from({ length: 1 + ri(14) }, () => pickOf(parts)).join("");
  add("md", { src }, md(src));
}

// Sample: all hand-picked cases, then a seeded subset of the generated ones (full set unchanged).
const QUOTA = { resolve: 25, grading: 70, stats: 8, pick: 20, topics: 10, reconcile: 25, md: 25, dates: 60 };
if (!full) {
  let sseed = 7;
  const srnd = () => ((sseed = (Math.imul(sseed, 1664525) + 1013904223) >>> 0) / 2 ** 32);
  for (const [area, list] of Object.entries(cases)) {
    const rest = list.filter((c) => !c.hand);
    for (let i = rest.length - 1; i > 0; i--) { const j = Math.floor(srnd() * (i + 1)); [rest[i], rest[j]] = [rest[j], rest[i]]; }
    const keep = new Set(rest.slice(0, QUOTA[area] ?? 0));
    cases[area] = list.filter((c) => c.hand || keep.has(c));
  }
}
const meta = { full, node: process.version, tz: process.env.TZ ?? null, locale: Intl.DateTimeFormat().resolvedOptions().locale, counts: Object.fromEntries(Object.entries(cases).map(([k, v]) => [k, v.length])) };
// Plain ASCII (every non-ASCII character as \uXXXX, lone surrogates included), then formatted
// the way the repository's JSON formatter expects (needs network the first time, for npx).
const file = fileURLToPath(new URL("../oracle.json", import.meta.url));
const ascii = JSON.stringify({ meta, cases }, null, 2).replace(/[\u007f-\uffff]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`);
writeFileSync(file, `${ascii}\n`);
execFileSync("npx", ["--yes", "prettier@3", "--write", file], { stdio: "inherit" });
console.log(JSON.stringify(meta));
