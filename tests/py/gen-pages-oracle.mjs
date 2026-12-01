// Builds tests/fixture.sqlite with the REAL TypeScript server code (openDb, importBank, sync) on
// synthetic rows, then records what the TypeScript returns for it in tests/pages-oracle.json:
// db.exams(), db.bank(), db.state(), and the figures the Preact screens derive from them
// (the exam page, the browse list, a question's reveal panel). tests/test_pages.py asserts the
// Python pages show the same values.
//   TZ=Europe/London LC_ALL=en_US.UTF-8 node tests/py/gen-pages-oracle.mjs
//   npx --yes prettier@3 --write tests/pages-oracle.json   # the lint gate checks its formatting
// Needs the TypeScript dependencies installed. No real exam content: every row is invented.
import { rmSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { openDb } from "../../server/db.ts";
import { resolve } from "../../shared/resolve.ts";
import { transcriptionRev } from "../../shared/rev.ts";
import { effectiveAnswer, isFlagged, lastAnswers, needsReview, stats, topicStats } from "../../web/src/logic.ts";
import { md } from "../../web/src/md.ts";

const here = (f) => fileURLToPath(new URL(`../${f}`, import.meta.url));
const FIXTURE = here("fixture.sqlite");
for (const s of ["", "-wal", "-shm"]) rmSync(FIXTURE + s, { force: true });
const db = openDb(FIXTURE);

const CODE = "xx-100";
const q = (id, number, topic, over = {}, enr = null) => {
  const base = {
    id,
    number,
    topic,
    kind: "single",
    stemHtml: `<p>Stem ${number}: which <b>option</b> is right?</p>`,
    images: [],
    choices: ["A", "B", "C", "D"].map((letter) => ({ letter, html: `Choice ${letter} of ${number}` })),
    pick: 1,
    suggested: "A",
    suggestedImage: null,
    votes: [],
    discussionId: null,
    ...over,
  };
  return { ...base, enrichment: enr, resolved: resolve(base, enr ?? undefined) };
};
const enr = (id, over = {}) => ({
  id,
  explanation: "It is **A** because of [the docs](https://example.com/docs).\n\n- one\n- two",
  docsAnswer: "A",
  docsVerdict: "agrees",
  sources: [{ title: "Docs page", url: "https://example.com/docs" }],
  review: "unreviewed",
  ...over,
});
const hot = (review, over = {}) =>
  enr("x", {
    review,
    interactive: {
      type: "hotspot",
      context: "code <here>",
      items: [
        { label: "First", options: ["Yes", "No"], answer: "Yes" },
        { label: "Second", options: ["On", "Off"], answer: "On", docsAnswer: "Off" },
      ],
    },
    docsVerdict: "disagrees",
    docsAnswer: null,
    ...over,
  });

const questions = [
  q("101", 1, "Topic 1, Design identity", { votes: [{ answer: "A", percent: 80, votes: 10 }, { answer: "B", percent: 20, votes: 2 }] }, enr("101")),
  q("102", 2, "Topic 1, Design identity", { stemHtml: "<p>Needs <code>a &lt; b</code> &amp; <i>care</i></p>", votes: [{ answer: "C", percent: 55, votes: 5 }], suggested: "C" }, enr("102", { docsAnswer: "B", docsVerdict: "disagrees" })),
  q("103", 3, "Topic 2, Manage resources", { kind: "multi", pick: 2, suggested: "AC", votes: [{ answer: "AC", percent: 90, votes: 9 }] }, enr("103", { docsAnswer: "AC" })),
  q("104", 4, "Topic 2, Manage resources", { suggested: "D" }),
  q("105", 5, "Topic 10, Plan & design", { votes: [] }, enr("105", { docsVerdict: "unclear", docsAnswer: null, sources: [] })),
  q("106", 6, "Topic 10, Plan & design", { kind: "hotspot", suggested: null, suggestedImage: "ans-106.png" }, hot("reviewed")),
  q("107", 7, "Topic 10, Plan & design", { kind: "dragdrop", suggested: null }, hot("unreviewed")),
  q("108", 8, "Topic 2, Manage resources", { stemHtml: "<p>Mentions café costs and the numbers 12 and 112.</p>", suggested: "B", votes: [{ answer: "B", percent: 100, votes: 3 }] }),
  q("109", 9, "Topic 1, Design identity", { suggested: "A", votes: [{ answer: "A", percent: 60, votes: 4 }, { answer: "D", percent: 40, votes: 3 }] }),
  q("110", 10, "Topic 3, Misc", { suggested: "B" }),
  // A transcription nobody has confirmed (107 is confirmed and corrected by a reviews row; 106 arrives reviewed).
  q("111", 11, "Topic 3, Misc", { kind: "hotspot", suggested: null }, hot("unreviewed")),
];
const bank = {
  exam: { code: CODE, vendor: "Acme", title: "Fictional exam XX-100", totalOnSite: 40, settings: { examQuestions: 5, minutes: 30, passPct: 70 } },
  importedAt: "2026-10-08T00:00:00Z",
  questions: [...questions, q("199", 99, "Topic 3, Misc")],
};
db.importBank(bank);
// A later import leaves question 199 out: it is archived, so it is on no page.
db.importBank({ ...bank, importedAt: "2026-10-09T08:30:00Z", questions });
// A second exam with nothing imported yet from it but its card on the list.
db.importBank({
  exam: { code: "yy-200", vendor: "Acme", title: "Other exam <YY>", totalOnSite: 7, settings: { examQuestions: 3, minutes: 10, passPct: 65 } },
  importedAt: "2026-09-01T12:00:00Z",
  questions: [q("201", 1, "")],
});
db.putImage(CODE, "stem-1.png", "image/png", new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3, 4]));

const answer = (id, qid, correct, at, mode = "study") => ({ id, questionId: qid, exam: CODE, mode, given: correct ? "A" : "B", correct, at });
const card = (due) => ({ due, stability: 3.1, difficulty: 5.2, elapsed_days: 0, scheduled_days: 3, reps: 1, lapses: 0, state: 2, last_review: "2026-10-01T10:00:00.000Z" });
db.sync(1, {
  answers: [
    answer("s1:101", "101", false, "2026-10-01T10:00:00Z"),
    answer("s2:101", "101", true, "2026-10-02T10:00:00Z"),
    answer("s1:102", "102", false, "2026-10-01T10:05:00Z"),
    answer("s1:103", "103", true, "2026-10-01T10:06:00Z", "exam"),
    answer("s1:108", "108", true, "2026-10-01T10:07:00Z"),
    answer("s1:109", "109", false, "2026-10-01T10:08:00Z"),
    answer("s1:106", "106", true, "2026-10-01T10:09:00Z"),
  ],
  srs: [
    { questionId: "101", exam: CODE, card: card("2000-01-01T00:00:00.000Z"), due: "2000-01-01T00:00:00.000Z", at: "2026-10-02T10:00:00Z" },
    { questionId: "102", exam: CODE, card: card("2999-01-01T00:00:00.000Z"), due: "2999-01-01T00:00:00.000Z", at: "2026-10-01T10:05:00Z" },
    { questionId: "103", exam: CODE, card: card("2000-02-01T00:00:00.000Z"), due: "2000-02-01T00:00:00.000Z", at: "2026-10-01T10:06:00Z" },
  ],
  overrides: [
    { questionId: "104", answer: "C", at: "2026-10-03T10:00:00Z" },
    { questionId: "109", answer: "D", at: "2026-10-03T10:00:00Z" },
  ],
  notes: [
    { questionId: "102", text: "Check <b>the</b> docs\nagain", at: "2026-10-03T10:00:00Z" },
    { questionId: "105", text: "   ", at: "2026-10-03T10:00:00Z" },
  ],
  flags: [
    { questionId: "104", flagged: true, at: "2026-10-03T10:00:00Z" },
    { questionId: "110", flagged: false, at: "2026-10-03T10:00:00Z" },
  ],
  results: [
    { id: "r1", exam: CODE, at: "2026-09-15T11:00:00Z", total: 5, correct: 4, seconds: 1500 },
    { id: "r2", exam: CODE, at: "2026-10-08T23:30:00Z", total: 6, correct: 4, seconds: 59 },
    { id: "r3", exam: CODE, at: "2026-01-02T09:00:00Z", total: 3, correct: 1, seconds: 3600 },
    { id: "r4", exam: CODE, at: "2026-03-29T00:30:00Z", total: 7, correct: 5, seconds: 61 },
  ],
  sessions: [
    {
      exam: CODE,
      at: "2026-10-04T10:00:00Z",
      data: { id: "sess", exam: CODE, mode: "weak", ids: ["102", "104", "109"], given: { 102: "A" }, checked: {}, marked: [], index: 1, startedAt: "2026-10-04T10:00:00Z", updatedAt: "2026-10-04T10:00:00Z" },
    },
  ],
});
// Question 107 is reviewed by the user with a corrected answer (a reviews row, bank-wide).
const rev107 = transcriptionRev(questions[6].enrichment.interactive);
db.sync(1, { reviews: [{ questionId: "107", status: "reviewed", items: ["No", "Off"], rev: rev107, at: "2026-10-05T10:00:00Z" }] });
// A second person's votes feed "our votes" for all users.
const two = db.userId("https://id.example", "two", "Two");
db.sync(two, { overrides: [{ questionId: "101", answer: "B", at: "2026-10-03T10:00:00Z" }, { questionId: "104", answer: "C", at: "2026-10-03T10:00:00Z" }, { questionId: "109", answer: "A", at: "2026-10-03T10:00:00Z" }] });
db.sync(1, { overrides: [{ questionId: "101", answer: "A", at: "2026-10-03T10:00:00Z" }] });
db.raw.exec("PRAGMA wal_checkpoint(TRUNCATE); PRAGMA journal_mode = DELETE;");
db.raw.close();

// --- read it back through a fresh connection and record what the server serves ---
const rd = openDb(FIXTURE);
const exams = rd.exams();
const out = { exams, banks: {}, states: {}, pages: {} };
for (const e of exams) {
  const b = rd.bank(e.code);
  const s = rd.state(1, e.code);
  out.banks[e.code] = b;
  out.states[e.code] = s;
  if (e.code !== CODE) continue;

  // -- the exam page (main.tsx ExamHome)
  const st = stats(b.questions, s);
  const results = [...s.results].sort((a, b2) => b2.at.localeCompare(a.at));
  const sess = s.session?.data;
  out.pages.exam = {
    head: { code: b.exam.code.toUpperCase(), title: b.exam.title, count: b.questions.length, totalOnSite: b.exam.totalOnSite, imported: b.importedAt.slice(0, 10) },
    stats: { ...st, pct: st.seen ? Math.round((st.correct / st.seen) * 100) : 0 },
    resume: sess && !sess.finished ? { mode: { exam: "Exam", study: "Study", weak: "Weak spots", srs: "Spaced repetition" }[sess.mode], answered: Object.keys(sess.given).length, total: sess.ids.length } : null,
    topics: topicStats(b.questions, s).map((t) => {
      const exact = t.seen ? (t.correct / t.seen) * 100 : null;
      return { topic: t.topic, name: t.topic.replace(/^Topic \d+,\s*/, ""), seen: t.seen, total: t.total, pct: exact == null ? null : Math.round(exact), cls: exact == null ? "" : exact >= b.exam.settings.passPct ? "ok" : "bad" };
    }),
    history: results.map((r) => {
      const exact = (r.correct / r.total) * 100;
      return { date: new Date(r.at).toLocaleDateString("en-GB", { day: "numeric", month: "short" }), pct: Math.round(exact), correct: r.correct, total: r.total, mins: Math.floor(r.seconds / 60), cls: exact >= b.exam.settings.passPct ? "ok" : "bad" };
    }),
  };

  // -- browse (Browse.tsx): same filter, same text search
  const plain = (html) => html.replace(/<[^>]+>/g, " ").replace(/&[a-z]+;/g, " ").replace(/\s+/g, " ").trim();
  const last = lastAnswers(s);
  const noted = new Set(s.notes.filter((n) => n.text.trim()).map((n) => n.questionId));
  const texts = new Map(b.questions.map((x) => [x.id, plain(x.stemHtml + " " + x.choices.map((c) => c.html).join(" ")).toLowerCase()]));
  const browse = (filter, query) => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return b.questions
      .filter((x) => {
        const a = last.get(x.id);
        const pass =
          filter === "all" ||
          (filter === "unseen" && !a) ||
          (filter === "wrong" && a && !a.correct) ||
          (filter === "right" && a?.correct) ||
          (filter === "flagged" && isFlagged(s, x.id)) ||
          (filter === "disputed" && x.resolved.disputed) ||
          (filter === "notes" && noted.has(x.id));
        const num = /^#?\d+$/.test(query.trim()) ? x.number === Number(query.trim().replace("#", "")) : false;
        return pass && (num || words.every((w) => texts.get(x.id).includes(w)));
      })
      .map((x) => {
        const a = last.get(x.id);
        return { id: x.id, number: x.number, dot: !a ? "" : a.correct ? "ok" : "bad", flagged: isFlagged(s, x.id), noted: noted.has(x.id), disputed: x.resolved.disputed, needsReview: needsReview(x, s), text: plain(x.stemHtml).slice(0, 120) };
      });
  };
  out.pages.browse = [];
  for (const filter of ["all", "unseen", "wrong", "right", "flagged", "disputed", "notes"])
    for (const query of ["", "option", "OPTION  stem", "#8", "12", "#12", "café", "a < b", "nothing matches this", "  "]) out.pages.browse.push({ filter, query, rows: browse(filter, query) });

  // -- one question's reveal panel (QuestionView.tsx, Reveal)
  const BASIS = { community: "Community vote", "suggested+docs": "ExamTopics, confirmed by docs", docs: "Docs (overrules ExamTopics)", suggested: "ExamTopics only (unverified)" };
  out.pages.questions = {};
  for (const x of b.questions) {
    const override = s.overrides.find((o) => o.questionId === x.id)?.answer ?? null;
    const ours = s.ourVotes[x.id] ?? {};
    const oursTotal = Object.values(ours).reduce((a, c) => a + c, 0);
    const etTotal = x.votes.reduce((a, v) => a + v.votes, 0);
    out.pages.questions[x.id] = {
      want: effectiveAnswer(x, s),
      badge: override ? "Your override" : BASIS[x.resolved.basis],
      disputed: x.resolved.disputed,
      suggested: x.suggested,
      suggestedImage: x.suggestedImage,
      docsAnswer: x.enrichment?.docsAnswer ?? null,
      etTotal,
      community: etTotal ? x.votes.map((v) => [v.answer, v.percent]) : [],
      oursTotal,
      ours: oursTotal ? Object.entries(ours).map(([a, n]) => [a, Math.round((n / oursTotal) * 100)]) : [],
      explanation: x.enrichment ? md(x.enrichment.explanation) : null,
      sources: x.enrichment?.sources ?? [],
      note: s.notes.find((n) => n.questionId === x.id)?.text ?? "",
      flagged: isFlagged(s, x.id),
      override,
      needsReview: needsReview(x, s),
    };
  }
}
writeFileSync(here("pages-oracle.json"), JSON.stringify(out, null, 1) + "\n");
console.log(`fixture.sqlite and pages-oracle.json written (${out.pages.browse.length} browse cases)`);
