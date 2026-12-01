// Plays sessions and importer calls with the TypeScript code on a copy of tests/fixture.sqlite and
// records what is stored after every step in tests/session-oracle.json. tests/test_session.py and
// tests/test_api.py replay the same steps through the Python routes and assert the same rows.
//   TZ=Europe/London LC_ALL=en_US.UTF-8 node tests/py/gen-session-oracle.mjs
//   npx --yes prettier@3 --write tests/session-oracle.json   # the lint gate checks its formatting
// The stack traces it prints are the TypeScript app's own 500s, for the inputs the importer cases
// list as deviations.
// Needs the TypeScript dependencies installed. No real exam content: every row is invented.
//
// What runs for real: server/db.ts (sync, resetProgress, importBank, putImage), server/app.ts (the
// two PUT routes through Hono), shared/*.ts and web/src/logic.ts (grading, picking, scheduling).
// What is mirrored: the bodies of grade, reveal, pick, finish and start in Player.tsx and
// main.tsx, because those files import Preact and the browser store and cannot load in Node. Keep
// them in step with those files by hand.
import { copyFileSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { randomBytes } from "node:crypto";
import { openDb } from "../../server/db.ts";
import { createApp } from "../../server/app.ts";
import {
  effectiveAnswer,
  isCorrect,
  isFlagged,
  isInteractive,
  nextSrs,
  pickQuestions,
  playable,
  reconcile,
  SEP,
  togglePick,
} from "../../web/src/logic.ts";

const here = (f) => fileURLToPath(new URL(`../${f}`, import.meta.url));
const CODE = "xx-100";

// --- a clock the steps set, and dice that are a fixed list ---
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
const dice = [];
let seed = 12345;
Math.random = () => {
  seed = (seed * 1103515245 + 12345) % 2147483648;
  const x = seed / 2147483648;
  dice.push(x);
  return x;
};

// ======================== sessions ========================
const dir = mkdtempSync(join(tmpdir(), "examprep-oracle-"));
const file = join(dir, "work.db");
copyFileSync(here("fixture.sqlite"), file);
const db = openDb(file);
const user = 1;
const state = () => db.state(user, CODE);
const bank = () => db.bank(CODE);
const iso = () => new Date().toISOString();

const complete = (q, g) =>
  isInteractive(q) ? g.split(SEP).length === q.enrichment.interactive.items.length && g.split(SEP).every(Boolean) : g.length >= q.pick;

function loadSession() {
  const st = state();
  const data = st.session?.data;
  if (!data) return null;
  return reconcile(data, { questions: bank().questions.filter((q) => playable(q, st)) });
}
function saveSession(s) {
  const at = iso();
  const data = s && { ...s, updatedAt: at };
  db.sync(user, { sessions: [{ exam: CODE, data, at }] });
  return data;
}

// Player.tsx grade(): one answer per question per session, and the card moves.
function grade(b, st, s, ids) {
  const at = new Date();
  const answers = [];
  const srs = [];
  let next = st;
  for (const id of ids) {
    const q = b.questions.find((x) => x.id === id);
    if (!q) continue;
    const given = s.given[id] ?? "";
    const correct = !!given && isCorrect(q, next, given);
    answers.push({ id: `${s.id}:${id}`, questionId: id, exam: s.exam, mode: s.mode, given, correct, at: at.toISOString() });
    const row = nextSrs(q, s.exam, next, correct, at);
    srs.push(row);
    next = { ...next, srs: [...next.srs.filter((r) => r.questionId !== id), row] };
  }
  db.sync(user, { answers, srs });
}

function reveal(s, q, g) {
  const next = { ...s, given: { ...s.given, [q.id]: g } };
  if (playable(q, state())) grade(bank(), state(), next, [q.id]);
  saveSession({ ...s, given: { ...s.given, [q.id]: g }, checked: { ...s.checked, [q.id]: true } });
}

function finish(s) {
  if (s.finished) return;
  const b = bank();
  const st = state();
  if (s.mode === "exam") {
    grade(
      b,
      st,
      s,
      s.ids.filter((id) => s.given[id]),
    );
    const live = s.ids.filter((id) => b.questions.some((x) => x.id === id));
    const correct = live.filter(
      (id) =>
        s.given[id] &&
        isCorrect(
          b.questions.find((x) => x.id === id),
          st,
          s.given[id],
        ),
    ).length;
    const result = {
      id: s.id,
      exam: s.exam,
      at: new Date().toISOString(),
      total: live.length,
      correct,
      seconds: Math.round((Date.now() - Date.parse(s.startedAt)) / 1000),
    };
    db.sync(user, { results: [result] });
  }
  saveSession({ ...s, finished: true });
}

function resultsPage(s) {
  const b = bank();
  const st = state();
  const qs = s.ids.map((id) => b.questions.find((q) => q.id === id)).filter(Boolean);
  const right = qs.filter((q) => s.given[q.id] && isCorrect(q, st, s.given[q.id]));
  const exact = qs.length ? (right.length / qs.length) * 100 : 0;
  return {
    right: right.length,
    total: qs.length,
    pct: Math.round(exact),
    pass: exact >= b.exam.settings.passPct,
    rows: qs.map((q) => ({ id: q.id, ok: right.includes(q), given: s.given[q.id] ?? "" })),
  };
}

const snapshot = () => {
  const st = state();
  const byQ = (a, b) => (a.questionId < b.questionId ? -1 : 1);
  return {
    session: st.session,
    answers: [...st.answers].sort((a, b) => (a.id < b.id ? -1 : 1)),
    srs: db.raw
      .prepare(`SELECT question_id AS questionId, card, due, at FROM srs WHERE user_id = ? AND exam = ? ORDER BY question_id`)
      .all(user, CODE)
      .map((r) => ({ ...r })),
    results: [...st.results].sort((a, b) => (a.id < b.id ? -1 : 1)),
    flags: [...st.flags].sort(byQ),
    notes: [...st.notes].sort(byQ),
    overrides: [...st.overrides].sort(byQ),
  };
};

const steps = [];
function run(op) {
  clock = RealDate.parse(op.now);
  const rec = { ...op };
  const st = state();
  const b = bank();
  const s = loadSession();
  const qs = s ? s.ids.map((id) => b.questions.find((q) => q.id === id)).filter(Boolean) : [];
  const q = s ? qs[s.index] : null;
  const isExam = s?.mode === "exam";
  switch (op.op) {
    case "start": {
      const mode = op.start === "study-number" ? "study" : op.start;
      const picked = pickQuestions(b.questions, st, {
        mode,
        count: mode === "exam" ? op.count : undefined,
        topic: op.topic || undefined,
        order: op.start === "study-number" ? "number" : undefined,
      });
      const t = new Date();
      saveSession({
        id: op.id,
        exam: CODE,
        mode,
        ids: picked.map((x) => x.id),
        given: {},
        checked: {},
        marked: [],
        index: 0,
        startedAt: t.toISOString(),
        updatedAt: t.toISOString(),
        deadline: mode === "exam" ? new Date(t.getTime() + op.minutes * 60000).toISOString() : undefined,
      });
      break;
    }
    case "pick": {
      rec.qid = q.id;
      if (!isExam && s.checked[q.id]) break; // locked once revealed
      const given = s.given[q.id] ?? "";
      let g;
      if (op.letter) g = togglePick(q, given, op.letter);
      else {
        const items = q.enrichment.interactive.items;
        const parts = given ? given.split(SEP) : items.map(() => "");
        parts[op.item] = items[op.item].options[op.option];
        g = parts.join(SEP);
      }
      if (!isExam && complete(q, g)) reveal(s, q, g);
      else saveSession({ ...s, given: { ...s.given, [q.id]: g } });
      break;
    }
    case "show":
      rec.qid = q.id;
      reveal(s, q, s.given[q.id] ?? "");
      break;
    case "mark":
      rec.qid = q.id;
      saveSession({ ...s, marked: s.marked.includes(q.id) ? s.marked.filter((x) => x !== q.id) : [...s.marked, q.id] });
      break;
    case "go":
      saveSession({ ...s, index: Math.max(0, Math.min(qs.length - 1, op.to)) });
      break;
    case "finish":
    case "expire":
      finish(s);
      rec.results = resultsPage(loadSession());
      break;
    case "done":
      saveSession(null);
      break;
    case "flag": {
      const row = { questionId: op.qid, flagged: !isFlagged(st, op.qid), at: iso() };
      db.sync(user, { flags: [row] });
      break;
    }
    case "note": {
      const old = st.notes.find((n) => n.questionId === op.qid)?.text ?? "";
      if (op.text !== old) db.sync(user, { notes: [{ questionId: op.qid, text: op.text, at: iso() }] });
      break;
    }
    case "override": {
      const answer = [...new Set(op.text.toUpperCase().replace(/[^A-Z]/g, ""))].sort().join("") || null;
      db.sync(user, { overrides: [{ questionId: op.qid, answer, at: iso() }] });
      break;
    }
    case "reset":
      rec.deleted = db.resetProgress(user, CODE).deleted;
      break;
    default:
      throw new Error(`unknown step ${op.op}`);
  }
  rec.after = snapshot();
  steps.push(rec);
}

// A right pick, a wrong pick or none, for the question the session is on.
const current = () => {
  const s = loadSession();
  const b = bank();
  const st = state();
  const q = b.questions.find((x) => x.id === s.ids[s.index]);
  return { s, q, st };
};
const T = (min, sec = 0) => new RealDate(RealDate.parse("2026-11-02T09:00:00.000Z") + (min * 60 + sec) * 1000).toISOString();
const play = (start, how) => {
  // how: "right" | "wrong"; each pick is its own step, a millisecond apart (a save with the same
  // time as the last one loses, as it does in the app)
  let ms = RealDate.parse(start);
  const now = () => new RealDate(ms++).toISOString();
  const { q, st } = current();
  const want = effectiveAnswer(q, st);
  if (isInteractive(q)) {
    const items = q.enrichment.interactive.items;
    const answers = want.split(SEP);
    items.forEach((it, i) => {
      const k = how === "right" || i === 0 ? it.options.indexOf(answers[i]) : it.options.findIndex((o) => o !== answers[i]);
      run({ op: "pick", item: i, option: k, now: now() });
    });
    return;
  }
  const right = [...want];
  if (how === "right") right.forEach((letter) => run({ op: "pick", letter, now: now() }));
  else {
    const letters = q.choices.map((c) => c.letter).filter((l) => !want.includes(l));
    for (let i = 0; i < q.pick; i++) run({ op: "pick", letter: letters[i], now: now() });
  }
};

// 1. the weak-spots session the fixture was written with; question 104 is on screen (index 1)
run({ op: "pick", letter: "C", now: T(1) }); // right (the user's own override is C): graded, card moves
run({ op: "pick", letter: "C", now: T(2) }); // the same pick again: locked, nothing changes
run({ op: "flag", qid: "104", now: T(3) }); // was flagged: off
run({ op: "flag", qid: "104", now: T(4) }); // on again
run({ op: "note", qid: "104", text: "first note\nsecond line", now: T(5) });
run({ op: "note", qid: "104", text: "first note\nsecond line", now: T(6) }); // unchanged: no write
run({ op: "note", qid: "104", text: "changed", now: T(7) });
run({ op: "override", qid: "109", text: "dba ", now: T(8) });
run({ op: "override", qid: "109", text: "", now: T(9) }); // clears it
run({ op: "go", to: 2, now: T(10) });
run({ op: "show", now: T(11) }); // nothing picked on 109: a miss
run({ op: "finish", now: T(12) });
run({ op: "done", now: T(13) });

// 2. an exam over every playable question, in the order the dice give
run({ op: "start", start: "exam", count: 10, minutes: 30, topic: "", id: "oracle-exam-1", now: T(60) });
const examIds = loadSession().ids;
let tick = 61 * 60;
const at = () => T(0, tick++);
examIds.forEach((id, i) => {
  run({ op: "go", to: i, now: at() });
  if (i === 3 || i === 7) return; // left unanswered
  play(at(), i % 3 === 2 ? "wrong" : "right");
  if (i === 0) play(at(), "right"); // the same picks again
  if (i === 1) {
    run({ op: "mark", now: at() });
    run({ op: "mark", now: at() }); // unmarked
    run({ op: "mark", now: at() }); // marked, and stays so
  }
});
run({ op: "finish", now: T(72) });
run({ op: "done", now: T(73) });

// 3. an exam that runs out of time: the clock stops at its deadline
run({ op: "start", start: "exam", count: 3, minutes: 5, topic: "", id: "oracle-exam-2", now: T(100) });
play(T(101), "right");
run({ op: "expire", now: T(105), via: "post", lookedAt: T(108) });
run({ op: "done", now: T(109) });
run({ op: "start", start: "exam", count: 3, minutes: 5, topic: "", id: "oracle-exam-3", now: T(120) });
run({ op: "go", to: 1, now: T(121) });
play(T(122), "wrong");
run({ op: "expire", now: T(125), via: "get", lookedAt: T(130) });
run({ op: "done", now: T(131) });

// 4. study in question order, then spaced repetition (due cards first, topped up with new ones)
run({ op: "start", start: "study-number", count: 0, minutes: 30, topic: "", id: "oracle-study-1", now: T(200) });
play(T(201), "wrong");
run({ op: "go", to: 1, now: T(202) });
play(T(203), "right");
run({ op: "start", start: "srs", count: 0, minutes: 30, topic: "Topic 1, Design identity", id: "oracle-srs-1", now: T(210) });
play(T(211), "right");
run({ op: "start", start: "weak", count: 0, minutes: 30, topic: "", id: "oracle-weak-1", now: T(215) });

// 5. reset: attempts, schedule, flags, history and the session go; notes and overrides stay
run({ op: "reset", now: T(220) });

db.raw.close();
rmSync(dir, { recursive: true, force: true });
const sessions = { dice, steps };

// ======================== the importer's routes ========================
const KEY = randomBytes(16).toString("hex");
const adb = openDb(":memory:");
const api = createApp({ db: adb, uploadKey: KEY });
const rows = (sql) =>
  adb.raw
    .prepare(sql)
    .all()
    .map((r) => ({ ...r }));
const stored = () => ({
  exams: rows(`SELECT code, meta, imported_at AS importedAt FROM exams ORDER BY code`),
  questions: rows(`SELECT id, exam, number, data, archived FROM questions ORDER BY id`),
  reviews: rows(`SELECT question_id AS questionId, status, items FROM reviews ORDER BY question_id`),
  images: rows(`SELECT exam, name, mime, hex(bytes) AS hex FROM images ORDER BY exam, name`),
});
const question = (id, number) => ({
  id,
  number,
  topic: "",
  kind: "single",
  stemHtml: "?",
  images: [],
  choices: [],
  pick: 1,
  suggested: "A",
  suggestedImage: null,
  votes: [],
  discussionId: null,
  enrichment: null,
  resolved: { answer: "A", items: null, basis: "suggested", disputed: false },
});
const hotspot = (id, answer) => ({
  ...question(id, 1),
  kind: "hotspot",
  enrichment: {
    id,
    explanation: "",
    docsAnswer: null,
    docsVerdict: "agrees",
    sources: [],
    review: "unreviewed",
    interactive: { type: "hotspot", items: [{ label: "x", options: ["a", "b", answer], answer }] },
  },
});
const payload = (qs, code = CODE) => ({
  exam: { code, vendor: "v", title: "XX", totalOnSite: 9, settings: { examQuestions: 5, minutes: 10, passPct: 70 } },
  importedAt: "2026-10-08T00:00:00Z",
  questions: qs,
});
const bytes = {
  png: [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0],
  jpeg: [0xff, 0xd8, 0xff, 0xe0, 0, 0],
  gif: [0x47, 0x49, 0x46, 0x38, 0x39, 0x61],
  webp: [0x52, 0x49, 0x46, 0x46, 1, 2, 3, 4, 0x57, 0x45, 0x42, 0x50],
  riff: [0x52, 0x49, 0x46, 0x46, 1, 2, 3, 4, 0x41, 0x56, 0x49, 0x20],
  html: [...new TextEncoder().encode("<script>alert(1)</script>")],
};
const authHeader = (kind) =>
  ({
    none: {},
    ok: { authorization: `Bearer ${KEY}` },
    raw: { authorization: KEY }, // no "Bearer " prefix: the TypeScript strips it only if present
    same: { authorization: `Bearer ${KEY.split("").reverse().join("")}` },
    short: { authorization: "Bearer x" },
  })[kind];

const cases = [];
// A review row as the review screen's sync would leave it, set by SQL on both sides.
const reviewSql = (name, status, at) => {
  adb.raw.prepare(`INSERT OR REPLACE INTO reviews (question_id, user_id, status, items, at) VALUES ('h1', 1, ?, NULL, ?)`).run(status, at);
  cases.push({ name, sql: "review", status, at, after: stored() });
};
async function call(c) {
  const headers = { ...authHeader(c.auth), ...(c.type ? { "content-type": c.type } : {}) };
  const body = c.bytes ? new Uint8Array(c.bytes) : c.raw !== undefined ? c.raw : c.body === undefined ? undefined : JSON.stringify(c.body);
  const res = await api.request(c.path, { method: "PUT", headers, body });
  const text = await res.text();
  let json = null;
  try {
    json = JSON.parse(text);
  } catch {
    /* not JSON */
  }
  cases.push({ ...c, status: res.status, json, after: stored() });
}
const imgPath = (name, code = CODE) => `/api/exams/${code}/images/${name}`;
const put = `/api/exams/${CODE}`;
await call({ name: "no key", path: put, auth: "none", body: payload([]) });
await call({ name: "wrong key, same length", path: put, auth: "same", body: payload([]) });
await call({ name: "wrong key, other length", path: put, auth: "short", body: payload([]) });
await call({ name: "key without the Bearer prefix", path: put, auth: "raw", body: payload([]) });
await call({ name: "upper-case code", path: "/api/exams/XX-100", auth: "ok", body: payload([], "XX-100") });
await call({ name: "code in the body differs", path: put, auth: "ok", body: payload([], "zz-100") });
await call({ name: "questions is not a list", path: put, auth: "ok", body: { ...payload([]), questions: "no" } });
await call({ name: "first import", path: put, auth: "ok", body: payload([question("1", 1), question("2", 2)]) });
await call({
  name: "re-import merges by id and archives the missing",
  path: put,
  auth: "ok",
  body: payload([question("1", 1), question("3", 3)]),
});
await call({
  name: "an archived question comes back",
  path: put,
  auth: "ok",
  body: payload([question("1", 1), question("2", 2), question("3", 3)]),
});
// a changed transcription sends the question back for review (a review row is set by SQL, as the
// review screen would, because the review route is a later change)
await call({ name: "hotspot imported", path: put, auth: "ok", body: payload([hotspot("h1", "c")]) });
reviewSql("a reviewer confirms it", "reviewed", "2026-10-08T01:00:00Z");
await call({ name: "unchanged transcription keeps the review", path: put, auth: "ok", body: payload([hotspot("h1", "c")]) });
await call({ name: "changed transcription drops the review", path: put, auth: "ok", body: payload([hotspot("h1", "d")]) });
// images
await call({ name: "image without the key", path: imgPath("a.png"), auth: "none", bytes: bytes.png });
await call({ name: "image under an upper-case code", path: imgPath("a.png", "XX-100"), auth: "ok", bytes: bytes.png });
await call({ name: "image name that is not an image name", path: imgPath("a.exe"), auth: "ok", bytes: bytes.png });
await call({ name: "image path with dot segments", path: "/api/exams/xx-100/images/../x.png", auth: "ok", bytes: bytes.png });
await call({ name: "html sent as a png", path: imgPath("x.png"), auth: "ok", type: "image/png", bytes: bytes.html });
await call({ name: "riff that is not webp", path: imgPath("r.webp"), auth: "ok", bytes: bytes.riff });
await call({ name: "empty body", path: imgPath("e.png"), auth: "ok", bytes: [] });
for (const kind of ["png", "jpeg", "gif", "webp"]) {
  await call({
    name: `a real ${kind}, sent as text/html`,
    path: imgPath(`${kind}.${kind === "jpeg" ? "JPG" : kind}`),
    auth: "ok",
    type: "text/html",
    bytes: bytes[kind],
  });
}
// Input the TypeScript answers 500 to, or accepts and stores badly; the Python answers 400 (listed in
// the test). Last, because the TypeScript leaves a question with a NULL id behind.
await call({ name: "body is not JSON", path: put, auth: "ok", raw: "{not json", deviation: true });
await call({ name: "body is null", path: put, auth: "ok", raw: "null", deviation: true });
await call({ name: "no importedAt", path: put, auth: "ok", body: { ...payload([]), importedAt: undefined }, deviation: true });
await call({
  name: "a question has no id",
  path: put,
  auth: "ok",
  body: payload([{ ...question("1", 1), id: undefined }]),
  deviation: true,
});
const served = [];
for (const name of ["png.png", "jpeg.JPG", "gif.gif", "webp.webp", "x.png"]) {
  const r = await api.request(`/img/${CODE}/${name}`);
  served.push({
    name,
    status: r.status,
    type: r.headers.get("content-type"),
    nosniff: r.headers.get("x-content-type-options"),
    cache: r.headers.get("cache-control"),
    hex: r.status === 200 ? Buffer.from(await r.arrayBuffer()).toString("hex") : null,
  });
}
writeFileSync(here("session-oracle.json"), JSON.stringify({ sessions, cases, served }, null, 1) + "\n");
console.log(`session-oracle.json written (${steps.length} session steps, ${cases.length} importer cases)`);
