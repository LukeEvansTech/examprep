// Runs the REAL ts-fsrs 6.0.1 (the version in package-lock.json) over generated review
// sequences and writes tests/srs-oracle.json, which tests/test_srs.py replays in Python.
//   TS_FSRS_DIR=<dir with `npm install ts-fsrs@6.0.1`> TZ=Europe/London \
//     node tests/py/gen-srs-oracle.mjs [--full]
// Without --full a deterministic sample under 1 MB is written (every hand-picked sequence plus a
// seeded random subset); --full writes all of them (several MB, not checked in).
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";

const dir = process.env.TS_FSRS_DIR;
if (!dir) throw new Error("set TS_FSRS_DIR to a directory holding node_modules/ts-fsrs@6.0.1");
const { fsrs, createEmptyCard, generatorParameters, Rating } = await import(pathToFileURL(`${dir}/node_modules/ts-fsrs/dist/index.mjs`).href);
const version = JSON.parse((await import("node:fs")).readFileSync(`${dir}/node_modules/ts-fsrs/package.json`, "utf8")).version;
const full = process.argv.includes("--full");

let seed = 20261201;
const rnd = () => ((seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 2 ** 32);
const ri = (n) => Math.floor(rnd() * n);
const pickOf = (xs) => xs[ri(xs.length)];
const SEC = 1000, MIN = 60 * SEC, HOUR = 60 * MIN, DAY = 24 * HOUR;

// Review gaps from seconds to years, and the due date itself (early, on time, late).
const gap = (card) => {
  const k = ri(10);
  if (k === 0) return 1 + ri(59) * SEC;
  if (k === 1) return MIN + ri(59) * MIN;
  if (k === 2) return HOUR + ri(23) * HOUR;
  if (k === 3) return Math.max(1, new Date(card.due).getTime() - cardAt(card));
  if (k === 4) return DAY * (1 + ri(30)) + ri(DAY);
  if (k === 5) return DAY * (30 + ri(700));
  if (k === 6) return DAY * (365 * (1 + ri(5)) + ri(365));
  if (k === 7) return Math.max(0, new Date(card.due).getTime() - cardAt(card) + pickOf([-1, 0, 1, DAY, -DAY, 3 * DAY]));
  if (k === 8) return DAY - 1 + ri(3);
  return Math.floor(Math.exp(rnd() * Math.log(5 * 365 * DAY)));
};
const cardAt = (c) => (c.last_review ? new Date(c.last_review).getTime() : new Date(c.due).getTime());
// Starts near the British clock changes (29 Mar and 25 Oct 2026) and at random.
const STARTS = [Date.UTC(2026, 2, 28, 23, 59, 59), Date.UTC(2026, 2, 29, 0, 59, 59, 999), Date.UTC(2026, 9, 24, 23, 30), Date.UTC(2026, 9, 25, 0, 59, 59), Date.UTC(2026, 11, 31, 23, 59, 59, 999), Date.UTC(2028, 1, 29, 12), Date.UTC(2026, 9, 1)];

function run(fuzz, startMs, plan, opts = {}) {
  const f = fsrs(generatorParameters({ enable_fuzz: fuzz }));
  let at = startMs;
  let card = createEmptyCard(new Date(at));
  const steps = [];
  for (let k = 0; k < plan.length; k++) {
    const rating = plan[k].rating;
    if (k > 0) at += plan[k].gap ?? gap(card);
    const before = JSON.stringify(card);
    card = f.next(card, new Date(at), rating).card;
    steps.push({ at, rating, before, after: JSON.stringify(card) });
  }
  return { fuzz, start: startMs, steps, ...opts };
}
const rate = (hard) => (hard && rnd() < 0.1 ? pickOf([Rating.Hard, Rating.Easy]) : rnd() < 0.7 ? Rating.Good : Rating.Again);
const randomPlan = (hard) => Array.from({ length: 1 + ri(30) }, () => ({ rating: rate(hard) }));

const seqs = [];
const add = (s, edge) => seqs.push({ ...s, edge });
// Hand-picked: lapses after years, repeated Again, immediate repeats, every rating, clock changes.
const G = Rating.Good, A = Rating.Again;
for (const fuzz of [true, false]) {
  for (const start of STARTS) {
    add(run(fuzz, start, [G, G, G, G, G, G, G, G].map((rating) => ({ rating }))), true);
    add(run(fuzz, start, [G, G, G, G, G, A, G, G].map((rating, i) => ({ rating, gap: i === 5 ? 3 * 365 * DAY : undefined }))), true);
  }
  add(run(fuzz, STARTS[0], [A, A, A, A, A, A].map((rating) => ({ rating, gap: 1 }))), true);
  add(run(fuzz, STARTS[6], [G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G, G].map((rating) => ({ rating, gap: undefined }))), true);
  add(run(fuzz, STARTS[6], [G, G, G, G, A, A, G, G].map((rating, i) => ({ rating, gap: i < 4 ? 20 * DAY : 0 }))), true);
  add(run(fuzz, STARTS[6], [G, G, G, G, G, G, G].map((rating) => ({ rating, gap: 400 * DAY }))), true);
  add(run(fuzz, STARTS[6], [1, 2, 3, 4, 1, 2, 3, 4, 3, 3, 3, 3].map((rating) => ({ rating }))), true);
}
// Random: 500 with fuzz on (the app's setting), 250 with fuzz off, Again/Good only; then 100 with all four ratings.
for (let n = 0; n < 500; n++) add(run(true, pickOf(STARTS.concat([Date.UTC(2026, ri(12), 1 + ri(28), ri(24), ri(60), ri(60), ri(1000))])), randomPlan(false)), false);
for (let n = 0; n < 250; n++) add(run(false, Date.UTC(2026, ri(12), 1 + ri(28), ri(24), ri(60), ri(60), ri(1000)), randomPlan(false)), false);
for (let n = 0; n < 100; n++) add(run(rnd() < 0.7, Date.UTC(2026, ri(12), 1 + ri(28)), randomPlan(true), { allRatings: true }), false);

// A legacy-shaped card as ts-fsrs 5 wrote it (extra elapsed_days, null last_review) must pass through too.
const legacy = [];
{
  const f = fsrs(generatorParameters({ enable_fuzz: true }));
  const c = { due: "2026-10-01T10:00:00.000Z", stability: 12.5, difficulty: 5.5, elapsed_days: 4, scheduled_days: 12, reps: 6, lapses: 1, state: 2, learning_steps: 0, last_review: "2026-09-19T10:00:00.000Z" };
  for (const rating of [G, A]) legacy.push({ before: JSON.stringify(c), at: Date.UTC(2026, 9, 2, 8), rating, after: JSON.stringify(f.next(c, new Date(Date.UTC(2026, 9, 2, 8)), rating).card) });
}

const meta = { tsFsrs: version, tz: process.env.TZ ?? null, node: process.version, full, generated: seqs.length, steps: seqs.reduce((n, s) => n + s.steps.length, 0), w: generatorParameters({ enable_fuzz: true }).w };
let keep = seqs;
if (!full) {
  const pick = seqs.filter((s) => s.edge);
  const rest = seqs.filter((s) => !s.edge);
  for (let i = rest.length - 1; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [rest[i], rest[j]] = [rest[j], rest[i]]; }
  const quota = { on: 55, off: 30, all: 8 };
  const left = { ...quota };
  keep = pick.concat(rest.filter((s) => { const k = s.allRatings ? "all" : s.fuzz ? "on" : "off"; return left[k]-- > 0; }));
}
meta.kept = keep.length;
// Plain ASCII, then formatted the way the repository's JSON formatter expects (npx fetches prettier).
const file = fileURLToPath(new URL("../srs-oracle.json", import.meta.url));
const ascii = JSON.stringify({ meta, legacy, seqs: keep.map(({ edge, ...s }) => s) }, null, 2).replace(/[\u007f-\uffff]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`);
writeFileSync(file, `${ascii}\n`);
execFileSync("npx", ["--yes", "prettier@3", "--write", file], { stdio: "inherit" });
console.log(JSON.stringify({ ...meta, w: undefined }));
