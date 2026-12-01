// Runs the TypeScript review logic on a copy of tests/fixture.sqlite and records the review rows
// after every step in tests/review-oracle.json. tests/test_review.py replays the same steps
// through the Python routes (the review queue and its forms) and asserts the same rows.
//   TZ=Europe/London LC_ALL=en_US.UTF-8 node tests/py/gen-review-oracle.mjs
//   npx --yes prettier@3 --write tests/review-oracle.json   # the lint gate checks its formatting
// Needs the TypeScript dependencies installed. No real exam content: every row is invented.
//
// What runs for real: server/db.ts (importBank, sync with its fingerprint check) and
// shared/rev.ts. What is mirrored: the body of confirm() in Review.tsx, which imports Preact and
// the browser store and cannot load in Node. Keep it in step with that file by hand.
import { copyFileSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { openDb } from "../../server/db.ts";
import { transcriptionRev } from "../../shared/rev.ts";

const here = (f) => fileURLToPath(new URL(`../${f}`, import.meta.url));
const CODE = "xx-100";

// a clock the steps set
const RealDate = Date;
let clock = RealDate.parse("2026-11-02T09:00:00.000Z");
globalThis.Date = class extends RealDate {
  constructor(...a) {
    if (a.length) super(...a);
    else super(clock);
  }
  static now() {
    return clock;
  }
};
const T = (min) => new RealDate(RealDate.parse("2026-11-02T09:00:00.000Z") + min * 60000).toISOString();

const dir = mkdtempSync(join(tmpdir(), "examprep-review-"));
const file = join(dir, "work.db");
copyFileSync(here("fixture.sqlite"), file);
const db = openDb(file);
const user = 1;
const current = (id) => db.bank(CODE).questions.find((q) => q.id === id);

const reviews = () =>
  db.raw
    .prepare(`SELECT question_id AS questionId, status, items, at FROM reviews ORDER BY question_id`)
    .all()
    .map((r) => ({ ...r }));

// two new transcribed questions cloned from fixture question 111, and a changed transcription
const base = current("111");
const clone = (id, number, items, resolvedItems) => ({
  ...base,
  id,
  number,
  resolved: { ...base.resolved, items: resolvedItems },
  enrichment: { ...base.enrichment, id, interactive: { ...base.enrichment.interactive, items } },
});
const it = (label, options, answer, docsAnswer) => ({ label, options, answer, ...(docsAnswer ? { docsAnswer } : {}) });
const q112 = clone("112", 12, [it("Alpha", ["Yes", "No"], "Yes"), it("Beta", ["On", "Off"], "On", "Off")], ["Yes", "Off"]);
const q113 = clone("113", 13, [it("Gamma", ["Red", "Blue", "Green"], "Red", "Blue")], null);
const q113b = clone("113", 13, [it("Gamma", ["Red", "Blue", "Green", "Pink"], "Pink", "Blue")], null);

const steps = [];
const run = (op) => {
  clock = RealDate.parse(op.now);
  const rec = { ...op };
  if (op.op === "import") {
    const b = db.bank(CODE);
    const byId = new Map(b.questions.map((q) => [q.id, q]));
    for (const q of op.upserts) byId.set(q.id, q);
    db.importBank({ ...b, questions: [...byId.values()].sort((x, y) => x.number - y.number) });
  } else if (op.op === "hold") {
    // the page is drawn now: the form carries this fingerprint
    held[op.qid] = transcriptionRev(current(op.qid).enrichment.interactive);
  } else {
    // Review.tsx confirm(): the row a reviewer's browser would push
    const q = current(op.qid);
    const rev = op.stale ? held[op.qid] : transcriptionRev(q.enrichment.interactive);
    const row =
      op.op === "reject"
        ? { questionId: op.qid, status: "unreviewed", items: undefined, rev, at: new Date().toISOString() }
        : {
            questionId: op.qid,
            status: "reviewed",
            items: op.picks.some((v, i) => v !== q.resolved.items?.[i]) ? op.picks : undefined,
            rev,
            at: new Date().toISOString(),
          };
    db.sync(user, { reviews: [row] });
  }
  rec.after = reviews();
  steps.push(rec);
};
const held = {};

run({ op: "confirm", now: T(1), qid: "111", picks: ["Yes", "Off"] }); // the resolved answers, unchanged
run({ op: "import", now: T(2), upserts: [q112, q113] });
run({ op: "confirm", now: T(3), qid: "112", picks: ["No", "On"] }); // both corrected
run({ op: "reject", now: T(4), qid: "113" });
run({ op: "hold", now: T(5), qid: "113" });
run({ op: "import", now: T(6), upserts: [q113b] }); // the transcription changes under that page
run({ op: "confirm", now: T(7), qid: "113", picks: ["Red"], stale: true }); // its confirmation is refused
run({ op: "confirm", now: T(8), qid: "113", picks: ["Pink"] }); // no resolved items: the pick is stored

db.raw.close();
rmSync(dir, { recursive: true, force: true });
writeFileSync(here("review-oracle.json"), JSON.stringify({ steps }, null, 1) + "\n");
console.log(`review-oracle.json written (${steps.length} steps)`);
