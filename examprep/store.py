"""Reads from the live file, in the shapes the TypeScript server returns.

``exams``, ``bank`` and ``state`` are ``db.exams()``, ``db.bank()`` and ``db.state()`` of
``server/db.ts``. Nothing here writes.
"""

from __future__ import annotations

import json
from typing import Any

from fieldkit.db import DB  # type: ignore[import-untyped,import-not-found]

IN_EXAM = "question_id IN (SELECT id FROM questions WHERE exam = ?)"


def exams(db: DB) -> list[dict[str, Any]]:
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


def bank(db: DB, code: str) -> dict[str, Any] | None:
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


def state(db: DB, user_id: int, exam: str) -> dict[str, Any]:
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
        dict(r)
        for r in db.all(
            "SELECT id, exam, at, total, correct, seconds FROM results"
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


def image(db: DB, exam: str, name: str) -> tuple[str, bytes] | None:
    """An uploaded image's type and bytes."""
    r = db.one("SELECT mime, bytes FROM images WHERE exam = ? AND name = ?", exam, name)
    return None if r is None else (r["mime"], bytes(r["bytes"]))
