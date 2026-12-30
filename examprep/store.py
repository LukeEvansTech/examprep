"""The live file's queries, in the shapes the TypeScript server returns.

``exams``, ``bank`` and ``state`` are ``db.exams()``, ``db.bank()`` and ``db.state()`` of
``server/db.ts``. They read through a ``Reader``: a ``fieldkit`` ``DB`` (one connection per call) or
a ``Conn`` over one open transaction. The ``put_*`` functions are the writes of ``db.sync``,
``importBank``, ``putImage`` and ``resetProgress``; each takes the open connection, so a request
reads and writes in one transaction and never from a second connection.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import quote

from examprep import rules
from fieldkit.db import (  # type: ignore[import-untyped,import-not-found]
    fingerprint,
    matches_fingerprint,
)

IN_EXAM = "question_id IN (SELECT id FROM questions WHERE exam = ?)"


class Reader(Protocol):
    """Anything that can run a query: ``fieldkit.db.DB`` or ``Conn``."""

    def all(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        """Every row."""

    def one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        """The first row, or ``None``."""


class Conn:
    """A ``Reader`` over one open connection, so reads see the transaction's own writes."""

    def __init__(self, c: sqlite3.Connection):
        self.c = c

    def all(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        """Every row."""
        return self.c.execute(sql, args).fetchall()

    def one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        """The first row, or ``None``."""
        return self.c.execute(sql, args).fetchone()


def dumps(value: Any) -> str:
    """``JSON.stringify``: no spaces, and non-ASCII text as it is."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def exams(db: Reader) -> list[dict[str, Any]]:
    """Every exam: its meta, when it was imported and how many live questions it has."""
    rows = db.all(
        "SELECT e.meta, e.imported_at AS importedAt,"
        " (SELECT COUNT(*) FROM questions q WHERE q.exam = e.code AND q.archived = 0) AS count"
        " FROM exams e ORDER BY e.code"
    )
    return [
        {**json.loads(r["meta"]), "importedAt": r["importedAt"], "count": r["count"]}
        for r in rows
    ]


def bank(db: Reader, code: str) -> dict[str, Any] | None:
    """The exam and its live questions in number order, or ``None`` for an unknown code."""
    e = db.one("SELECT meta, imported_at FROM exams WHERE code = ?", code)
    if e is None:
        return None
    rows = db.all(
        "SELECT data FROM questions WHERE exam = ? AND archived = 0 ORDER BY number",
        code,
    )
    return {
        "exam": json.loads(e["meta"]),
        "importedAt": e["imported_at"],
        "questions": [json.loads(r["data"]) for r in rows],
    }


def state(db: Reader, user_id: int, exam: str) -> dict[str, Any]:
    """One person's progress in one exam, plus the bank-wide reviews and everyone's votes."""
    answers = [
        {
            "id": r["id"],
            "questionId": r["question_id"],
            "exam": r["exam"],
            "mode": r["mode"],
            "given": r["given"],
            "correct": bool(r["correct"]),
            "at": r["at"],
        }
        for r in db.all(
            "SELECT id, question_id, exam, mode, given, correct, at FROM answers"
            " WHERE user_id = ? AND exam = ? ORDER BY at",
            user_id,
            exam,
        )
    ]
    srs = [
        {
            "questionId": r["question_id"],
            "exam": r["exam"],
            "card": json.loads(r["card"]),
            "due": r["due"],
            "at": r["at"],
        }
        for r in db.all(
            "SELECT question_id, exam, card, due, at FROM srs WHERE user_id = ? AND exam = ?",
            user_id,
            exam,
        )
    ]
    overrides = [
        {"questionId": r["question_id"], "answer": r["answer"], "at": r["at"]}
        for r in db.all(
            f"SELECT question_id, answer, at FROM overrides WHERE user_id = ? AND {IN_EXAM}",
            user_id,
            exam,
        )
    ]
    notes = [
        {"questionId": r["question_id"], "text": r["text"], "at": r["at"]}
        for r in db.all(
            f"SELECT question_id, text, at FROM notes WHERE user_id = ? AND {IN_EXAM}",
            user_id,
            exam,
        )
    ]
    flags = [
        {"questionId": r["question_id"], "flagged": bool(r["flagged"]), "at": r["at"]}
        for r in db.all(
            f"SELECT question_id, flagged, at FROM flags WHERE user_id = ? AND {IN_EXAM}",
            user_id,
            exam,
        )
    ]
    reviews = []
    for r in db.all(
        f"SELECT question_id, status, items, at FROM reviews WHERE {IN_EXAM}", exam
    ):
        row: dict[str, Any] = {
            "questionId": r["question_id"],
            "status": r["status"],
            "at": r["at"],
        }
        if r["items"]:  # TypeScript leaves the key out (undefined) when there are none
            row["items"] = json.loads(r["items"])
        reviews.append(row)
    our_votes: dict[str, dict[str, int]] = {}
    for r in db.all(
        "SELECT question_id, answer, COUNT(*) AS n FROM overrides"
        f" WHERE answer IS NOT NULL AND {IN_EXAM} GROUP BY question_id, answer",
        exam,
    ):
        our_votes.setdefault(r["question_id"], {})[r["answer"]] = r["n"]
    sess = db.one(
        "SELECT exam, data, at FROM sessions WHERE user_id = ? AND exam = ?",
        user_id,
        exam,
    )
    session = (
        {
            "exam": sess["exam"],
            "data": json.loads(sess["data"]) if sess["data"] else None,
            "at": sess["at"],
        }
        if sess
        else None
    )
    results = [
        {key: r[key] for key in r.keys() if key != "pass_mark" or r[key] is not None}
        for r in db.all(
            "SELECT id, exam, at, total, correct, seconds, kv.value AS pass_mark FROM results"
            " LEFT JOIN kv ON kv.key = 'pass:' || user_id || ':' || id"
            " WHERE user_id = ? AND exam = ? ORDER BY at",
            user_id,
            exam,
        )
    ]
    return {
        "session": session,
        "results": results,
        "answers": answers,
        "srs": srs,
        "overrides": overrides,
        "notes": notes,
        "flags": flags,
        "reviews": reviews,
        "ourVotes": our_votes,
    }


def gauges(db: Reader) -> dict[str, float]:
    """The three scrape figures, each one bounded query: questions in the banks, sessions open,
    and the unix time of the newest answer or result (0 when there is none)."""
    q = db.one("SELECT COUNT(*) n FROM questions WHERE archived = 0")
    # A finished session keeps its data until the person presses Done: it is not in progress.
    o = db.one(
        "SELECT COUNT(*) n FROM sessions WHERE data IS NOT NULL AND json_valid(data)"
        " AND COALESCE(json_extract(data, '$.finished'), 0) = 0"
    )
    a = db.one("SELECT MAX(at) t FROM answers")
    r = db.one("SELECT MAX(at) t FROM results")
    newest = max((x["t"] for x in (a, r) if x and x["t"]), default=None)
    seen = datetime.fromisoformat(newest).timestamp() if newest else 0
    return {
        "questions_loaded": q["n"] if q else 0,
        "sessions_in_progress": o["n"] if o else 0,
        "last_activity_timestamp_seconds": seen,
    }


def image(db: Reader, exam: str, name: str) -> tuple[str, bytes] | None:
    """An uploaded image's type and bytes."""
    r = db.one("SELECT mime, bytes FROM images WHERE exam = ? AND name = ?", exam, name)
    return None if r is None else (r["mime"], bytes(r["bytes"]))


# --- writes: the TypeScript server's own statements, one connection, no second writer ---


def _last_write_wins(
    c: sqlite3.Connection, table: str, user_id: int, qid: str, cols: dict[str, Any]
) -> None:
    """``lww`` of ``db.ts``: a row is replaced only by one with a later ``at``."""
    names = list(cols)
    sets = ", ".join(f"{n} = excluded.{n}" for n in names)
    c.execute(
        f"INSERT INTO {table} (user_id, question_id, {', '.join(names)})"
        f" VALUES (?, ?, {', '.join('?' for _ in names)})"
        f" ON CONFLICT (user_id, question_id) DO UPDATE SET {sets}"
        f" WHERE excluded.at > {table}.at",
        (user_id, qid, *cols.values()),
    )


def put_answer(c: sqlite3.Connection, user_id: int, a: dict[str, Any]) -> bool:
    """Record an answer once by its id (``{session}:{question}``); False when it was there."""
    cur = c.execute(
        "INSERT OR IGNORE INTO answers (id, user_id, question_id, exam, mode, given, correct, at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            a["id"],
            user_id,
            a["questionId"],
            a["exam"],
            a["mode"],
            a["given"],
            1 if a["correct"] else 0,
            a["at"],
        ),
    )
    return cur.rowcount > 0


def put_srs(
    c: sqlite3.Connection, user_id: int, row: dict[str, Any], card: str
) -> None:
    """Move a question's card; ``card`` is the JSON text ``ts-fsrs`` shape."""
    _last_write_wins(
        c,
        "srs",
        user_id,
        row["questionId"],
        {"exam": row["exam"], "card": card, "due": row["due"], "at": row["at"]},
    )


def put_override(
    c: sqlite3.Connection, user_id: int, qid: str, answer: str | None, at: str
) -> None:
    """Set (or clear, with ``None``) the person's own answer."""
    # The editor checked the prior value in this transaction. Two ordered writes
    # can share a millisecond, including a save immediately followed by a clear.
    c.execute(
        "INSERT INTO overrides (user_id, question_id, answer, at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (user_id, question_id) DO UPDATE SET answer = excluded.answer,"
        " at = excluded.at WHERE excluded.at >= overrides.at",
        (user_id, qid, answer, at),
    )


def put_note(c: sqlite3.Connection, user_id: int, qid: str, text: str, at: str) -> None:
    """Save a note."""
    _last_write_wins(c, "notes", user_id, qid, {"text": text, "at": at})


def put_flag(
    c: sqlite3.Connection, user_id: int, qid: str, flagged: bool, at: str
) -> None:
    """Set or clear the weak-spot flag."""
    _last_write_wins(
        c, "flags", user_id, qid, {"flagged": 1 if flagged else 0, "at": at}
    )


def put_session(
    c: sqlite3.Connection, user_id: int, exam: str, data: dict[str, Any] | None, at: str
) -> None:
    """Store the open session (``None`` for none). The server is the only writer now, so unlike
    ``db.sync`` this does not compare ``at``."""
    c.execute(
        "INSERT INTO sessions (user_id, exam, data, at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (user_id, exam) DO UPDATE SET data = excluded.data, at = excluded.at",
        (user_id, exam, None if data is None else dumps(data), at),
    )


def put_result(c: sqlite3.Connection, user_id: int, r: dict[str, Any]) -> None:
    """Record a finished exam once by its id (the session's)."""
    c.execute(
        "INSERT OR IGNORE INTO results (id, user_id, exam, at, total, correct, seconds)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (r["id"], user_id, r["exam"], r["at"], r["total"], r["correct"], r["seconds"]),
    )


def put_review(c: sqlite3.Connection, user_id: int, row: dict[str, Any]) -> None:
    """Record a transcription review (``db.sync``'s ``put.review``): a row is replaced only by one
    with a later timestamp or confirming an import at the same instant. The items are
    corrected answers or None when none were changed."""
    items = row["items"]
    c.execute(
        "INSERT INTO reviews (question_id, user_id, status, items, at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (question_id) DO UPDATE SET user_id = excluded.user_id,"
        " status = excluded.status, items = excluded.items, at = excluded.at"
        " WHERE excluded.at > reviews.at OR "
        "(excluded.at = reviews.at AND reviews.status = 'unreviewed')",
        (
            row["questionId"],
            user_id,
            row["status"],
            None if items is None else dumps(items),
            row["at"],
        ),
    )


def _changed(db: Reader, qid: str) -> bool:
    return db.one("SELECT 1 FROM kv WHERE key = ?", f"changed:{qid}") is not None


def transcription_rev(db: Reader, q: rules.Q) -> str:
    """Keep prior marks valid until an import changes the question or its transcription."""
    if _changed(db, q["id"]):
        return question_rev(q)
    return fingerprint(dumps(q["enrichment"]["interactive"]), short=True)


def question_rev(q: rules.Q) -> str:
    """The question and ordered choices shown to the override editor."""
    return fingerprint(dumps(q), short=True)


def current_question(c: sqlite3.Connection, q: rules.Q, seen: str | None) -> bool:
    """Legacy clients can edit only until this question is first changed by an import."""
    if seen is not None:
        return matches_fingerprint(c, seen, question_rev(q))
    return not _changed(Conn(c), q["id"])


def archived_override(db: Reader, user_id: int, code: str, qid: str) -> rules.Q | None:
    """A person's own correction can be inspected and cleared after archival."""
    row = db.one(
        "SELECT q.data FROM questions q JOIN overrides o ON o.question_id = q.id"
        " WHERE q.id = ? AND q.exam = ? AND q.archived = 1"
        " AND o.user_id = ? AND o.answer IS NOT NULL",
        qid,
        code,
        user_id,
    )
    return json.loads(row["data"]) if row else None


def progress_mark(st: dict[str, Any]) -> str:
    """A fingerprint of the progress a reset would delete (the ids and times of the answers,
    cards, flags, results and open session), so a confirmation can tell the progress changed.
    """
    seen = [
        [(a["id"], a["at"]) for a in st["answers"]],
        [(r["questionId"], r["at"]) for r in st["srs"]],
        [(f["questionId"], f["at"]) for f in st["flags"]],
        [r["id"] for r in st["results"]],
        (st["session"] or {}).get("at"),
    ]
    session = (st["session"] or {}).get("data")
    if isinstance(session, dict) and session.get("bankRevision"):
        seen.append(session["bankRevision"])
    return fingerprint(dumps(seen), short=True)


def reset_progress(c: sqlite3.Connection, user_id: int, exam: str, at: str) -> int:
    """Start an exam over: attempts, schedule, flags, history and the session go; notes and
    answer overrides stay. Returns the number of rows touched, as ``resetProgress`` does.
    """
    c.execute(
        "INSERT INTO resets (user_id, exam, at) VALUES (?, ?, ?)"
        " ON CONFLICT (user_id, exam) DO UPDATE SET at = excluded.at",
        (user_id, exam, at),
    )
    c.execute(
        "DELETE FROM kv WHERE key IN (SELECT 'pass:' || user_id || ':' || id FROM results"
        " WHERE user_id = ? AND exam = ?)",
        (user_id, exam),
    )
    n = 0
    for sql in (
        "DELETE FROM answers WHERE user_id = ? AND exam = ?",
        "DELETE FROM srs WHERE user_id = ? AND exam = ?",
        f"DELETE FROM flags WHERE user_id = ? AND {IN_EXAM}",
        "DELETE FROM results WHERE user_id = ? AND exam = ?",
    ):
        n += c.execute(sql, (user_id, exam)).rowcount
    # a timestamped empty session, not a deleted row, so a stale copy elsewhere loses
    put_session(c, user_id, exam, None, at)
    return n + 1


def removal_mark(c: sqlite3.Connection, b: dict[str, Any], st: dict[str, Any]) -> str:
    """A fingerprint of what removing an exam deletes: its bank and images, the progress a reset
    would delete, and the notes, own answers and reviews, which a reset keeps."""
    exam = b["exam"]["code"]
    kept = [[(r["questionId"], r["at"]) for r in st[k]] for k in ("notes", "overrides")]
    for sql in (
        f"SELECT question_id, at FROM reviews WHERE {IN_EXAM} ORDER BY 1",
        "SELECT name, length(bytes) FROM images WHERE exam = ? ORDER BY 1",
    ):
        kept.append([tuple(r) for r in c.execute(sql, (exam,))])
    # Older banks have no revision until their next upload.
    revision = Conn(c).one("SELECT value FROM kv WHERE key = ?", f"images:{exam}")
    if revision:
        kept.append([tuple(revision)])
    return fingerprint(dumps([question_rev(b), progress_mark(st), kept]), short=True)


def remove_exam(c: sqlite3.Connection, exam: str) -> None:
    """Delete an exam, its images and everyone's progress, notes and own answers in it."""
    c.execute("DELETE FROM kv WHERE key = ?", (f"images:{exam}",))
    c.execute(
        "DELETE FROM kv WHERE key IN (SELECT 'pass:' || user_id || ':' || id FROM results"
        " WHERE exam = ?) OR key IN (SELECT 'changed:' || id FROM questions WHERE exam = ?)",
        (exam, exam),
    )
    for table in ("overrides", "notes", "flags", "reviews"):
        c.execute(f"DELETE FROM {table} WHERE {IN_EXAM}", (exam,))
    for table in (
        "answers",
        "srs",
        "results",
        "sessions",
        "resets",
        "images",
        "questions",
    ):
        c.execute(f"DELETE FROM {table} WHERE exam = ?", (exam,))
    c.execute("DELETE FROM exams WHERE code = ?", (exam,))


def put_image(
    c: sqlite3.Connection, exam: str, name: str, mime: str, data: bytes
) -> None:
    """Store an uploaded image under its exam and name."""
    c.execute(
        "INSERT INTO images (exam, name, mime, bytes) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (exam, name) DO UPDATE SET mime = excluded.mime, bytes = excluded.bytes",
        (exam, name, mime, data),
    )
    # Replacements can keep both the name and the size. Change the bank's
    # revision in this transaction so confirmation never needs to read the blobs.
    c.execute(
        "INSERT OR REPLACE INTO kv (key, value) VALUES (?, json_quote(hex(randomblob(16))))",
        (f"images:{exam}",),
    )


class ConflictingQuestion(ValueError):
    """An upload repeats a question id or tries to change another exam's question."""


class OverrideConflict(ValueError):
    """An import would silently attach a personal correction to another answer."""


def results_to_check(c: sqlite3.Connection, code: str) -> list[int]:
    """Existing scores and timed exams may need preserving before this bank changes."""
    return [
        r[0]
        for r in c.execute(
            "SELECT user_id FROM sessions WHERE exam = ? AND json_valid(data)"
            " AND json_extract(data, '$.recordedResults') IS NULL"
            " AND (json_extract(data, '$.mode') = 'exam' OR json_extract(data, '$.finished'))",
            (code,),
        )
    ]


def _move_overrides(
    c: sqlite3.Connection, code: str, old: rules.Q, new: rules.Q
) -> None:
    """Move an explicit correction only if every chosen answer is still identifiable."""
    if rules.same_prompt(old, new) and old.get("choices") == new.get("choices"):
        return
    rows = c.execute(
        "SELECT user_id, answer FROM overrides WHERE question_id = ? AND answer IS NOT NULL",
        (new["id"],),
    ).fetchall()
    for user, answer in rows:
        moved = rules.remap_letters(old, new, answer)
        if not rules.same_prompt(old, new) or len(moved) != len(answer):
            raise OverrideConflict(
                f"Review the answer override on question {old['number']} at "
                f"/x/{code}/q/{quote(old['id'], safe='')} before importing."
            )
        if moved != answer:
            c.execute(
                "UPDATE overrides SET answer = ? WHERE user_id = ? AND question_id = ?",
                (moved, user, new["id"]),
            )


def keep_reveal(s: rules.Q, old: rules.Q, st: rules.State) -> None:
    """Keep the original question and key with an already graded study answer."""
    qid = old["id"]
    s.setdefault("reveals", {}).setdefault(
        qid,
        {
            "question": old,
            "overrides": [o for o in st["overrides"] if o["questionId"] == qid],
            "reviews": [r for r in st["reviews"] if r["questionId"] == qid],
            "ourVotes": {qid: st["ourVotes"].get(qid, {})},
        },
    )


def _refresh_sessions(
    c: sqlite3.Connection, exam: str, changed: dict[str, tuple[rules.Q, rules.Q]]
) -> None:
    """Invalidate old forms and phone moves when a question keeps its id but changes.
    The revision lives in the saved session, so it advances even on same-clock imports.
    """
    if not changed:
        return
    rows = c.execute(
        "SELECT user_id, data, at FROM sessions WHERE exam = ? AND json_valid(data)",
        (exam,),
    ).fetchall()
    for user, raw, at in rows:
        s = json.loads(raw)
        if (
            not isinstance(s, dict)
            or s.get("finished")
            or not isinstance(s.get("ids"), list)
            or not isinstance(s.get("given"), dict)
        ):
            continue
        affected = changed.keys() & s["ids"]
        if not affected:
            continue
        s["bankRevision"] = s.get("bankRevision", 0) + 1
        checked = {qid for qid in affected if s.get("checked", {}).get(qid)}
        if checked:
            st = state(Conn(c), user, exam)
            for qid in checked:
                keep_reveal(s, changed[qid][0], st)
        for qid in affected - checked:
            if s["given"].get(qid):
                old, new = changed[qid]
                moved = rules.reordered_pick(old, new, s["given"][qid])
                if moved:
                    s["given"][qid] = moved
                else:
                    del s["given"][qid]
        put_session(c, user, exam, s, at)


def import_bank(c: sqlite3.Connection, p: dict[str, Any], now: str) -> dict[str, int]:
    """Merge a bank by question id: new and changed questions are written, missing ones archived.

    A changed transcription writes a timestamped ``unreviewed`` row over the review made against
    the old one. The caller has checked the payload's shape."""
    code = p["exam"]["code"]
    seen = {q["id"] for q in p["questions"]}
    if len(seen) != len(p["questions"]):
        raise ConflictingQuestion("Duplicate question id")
    # A later cut score must not change a recorded pass into a failure in history.
    c.execute(
        "INSERT OR IGNORE INTO kv(key, value)"
        " SELECT 'pass:' || r.user_id || ':' || r.id, json_extract(e.meta, '$.settings.passPct')"
        " FROM results r JOIN exams e ON r.exam = e.code WHERE e.code = ?"
        " AND json_extract(e.meta, '$.settings.passPct') != ?",
        (code, (p["exam"].get("settings") or {}).get("passPct")),
    )
    c.execute(
        "INSERT INTO exams (code, meta, imported_at) VALUES (?, ?, ?)"
        " ON CONFLICT (code) DO UPDATE SET meta = excluded.meta,"
        " imported_at = excluded.imported_at",
        (code, dumps(p["exam"]), p["importedAt"]),
    )
    before = {
        r[0] for r in c.execute("SELECT id FROM questions WHERE exam = ?", (code,))
    }
    changed = {}
    for q in p["questions"]:
        old = c.execute(
            "SELECT data, exam FROM questions WHERE id = ?", (q["id"],)
        ).fetchone()
        if old is not None:
            if old[1] != code:
                raise ConflictingQuestion("Question belongs to another exam")
            previous = json.loads(old[0])
            if previous != q and (
                rules.answer_layout(previous) != rules.answer_layout(q)
                or rules.review_changed(previous, q)
                or previous.get("resolved") != q.get("resolved")
                or previous.get("number") != q.get("number")
            ):
                changed[q["id"]] = (previous, q)
    _refresh_sessions(c, code, changed)
    for q in p["questions"]:
        if q["id"] in changed:
            previous = changed[q["id"]][0]
            c.execute(
                "INSERT OR IGNORE INTO kv(key,value) VALUES (?, '1')",
                (f"changed:{q['id']}",),
            )
            _move_overrides(c, code, previous, q)
            if rules.review_changed(previous, q):
                c.execute(
                    "INSERT INTO reviews (question_id, user_id, status, items, at)"
                    " VALUES (?, 1, 'unreviewed', NULL, ?)"
                    " ON CONFLICT (question_id) DO UPDATE SET status = 'unreviewed',"
                    " items = NULL, at = excluded.at",
                    (q["id"], now),
                )
        c.execute(
            "INSERT INTO questions (id, exam, number, data, archived) VALUES (?, ?, ?, ?, 0)"
            " ON CONFLICT (id) DO UPDATE SET number = excluded.number, data = excluded.data,"
            " archived = 0",
            (q["id"], code, q["number"], dumps(q)),
        )
    gone = before - seen
    for qid in gone:
        c.execute("UPDATE questions SET archived = 1 WHERE id = ?", (qid,))
    return {
        "added": sum(1 for q in p["questions"] if q["id"] not in before),
        "updated": len(p["questions"]),
        "archived": len(gone),
    }
