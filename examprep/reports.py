"""The Reports page: one person's figures across every exam, as the sections
``fieldkit.reports`` draws and the phone reads from ``/api/v1/reports``.

An exam's own page shows that exam's tiles, topics and attempts; this is the view across exams.
Every figure is counted from the rows still kept: "Start over" deletes an exam's answers, timed
results and schedule, and an archived question leaves these counts as it leaves the exam page:
only the answers of each week still count the ones it was given.
The sections carry their own words, written here beside the figures they describe, so the page
and the phone word nothing themselves.

``fieldkit.reports.mount`` builds one report for everyone and gives its ``build`` no request, so
the two routes are the app's own: they build for the person asking, in one read transaction.
"""

from __future__ import annotations

import math
import sqlite3
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import HTMLResponse
from fieldkit import (  # type: ignore[import-untyped,import-not-found]
    api,
    guard,
    pages,
)
from fieldkit import reports as fk  # type: ignore[import-untyped,import-not-found]

from . import play_web, views, words
from .jsx import js_round, parse_date_ms

# questions answered before a topic's share is shown: fewer make a wild percent
MIN_TOPIC = 5
MIN_WRONG = 2  # wrong answers before a question is one missed again and again ("twice")
TOP = 10  # the rows of the topic bars and of the most-missed table
AHEAD = 14  # the days of reviews shown, today included
# What the shared report macro draws its charts with: fieldkit's own mount would set it.
GLOBALS = {"fk_reports": {"chart": fk.drawn}}

EXAMS = (
    "SELECT e.code, CASE WHEN json_valid(e.meta)"
    " THEN json_extract(e.meta, '$.settings.passPct') END AS mark,"
    " (SELECT COUNT(*) FROM questions q WHERE q.exam = e.code AND q.archived = 0) AS total"
    " FROM exams e ORDER BY e.code"
)
ANSWERS = "SELECT question_id, correct, at FROM answers WHERE user_id = ?"
# Only the live questions this person answered: the topic is read from a few rows, not a bank.
ASKED = (
    "SELECT id, exam, number,"
    " CASE WHEN json_valid(data) THEN json_extract(data, '$.topic') END AS topic"
    " FROM questions WHERE archived = 0"
    " AND id IN (SELECT question_id FROM answers WHERE user_id = ?)"
)
# The pass mark a result was scored against, where a later import changed the exam's: store.state
RESULTS = (
    "SELECT r.exam, r.at, r.total, r.correct, kv.value AS mark FROM results r"
    " LEFT JOIN kv ON kv.key = 'pass:' || r.user_id || ':' || r.id WHERE r.user_id = ?"
)
# A bank may give two questions one number: those are told apart by their id.
TWINS = (
    "SELECT exam, number FROM questions WHERE archived = 0"
    " GROUP BY exam, number HAVING COUNT(*) > 1"
)
# As the exam page's Due tile counts: every card of a live question, one whose transcription
# waits for review included, which no session serves until it is confirmed.
CARDS = (
    "SELECT s.exam, s.due FROM srs s"
    " JOIN questions q ON q.id = s.question_id AND q.archived = 0 WHERE s.user_id = ?"
)


def when(text: Any) -> datetime | None:
    """A stored time in UTC; None for one that cannot be read, as a card that is never due."""
    ms = parse_date_ms(text) if isinstance(text, str) else None
    try:
        return None if ms is None else datetime.fromtimestamp(ms / 1000, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def local_day(at: datetime | None, zone: ZoneInfo) -> date | None:
    """The day of a time in the app's zone, as the pages show it; None at the calendar's edge,
    where a time has no day in every zone."""
    try:
        return at and at.astimezone(zone).date()
    except OverflowError:
        return None


def pass_mark(value: Any) -> int | float | None:
    """A pass mark as a number, whole when it is one; None for a bank that sets none."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


def percent(part: int, whole: int) -> int:
    """A whole percent, rounded as the exam page rounds it."""
    return int(js_round(part / whole * 100))


def share(part: int, whole: int) -> str:
    """ "3 of 7 (43%)": a percent beside the counts it is made of."""
    if not whole:
        return words.NOT_SEEN
    return f"{part:,} of {whole:,} ({percent(part, whole)}%)"


def timed_exams(
    con: sqlite3.Connection, user_id: int, exams: dict[str, Any], zone: ZoneInfo
) -> list[dict[str, Any]]:
    """One person's finished timed exams, oldest first, each with the pass mark it was sat
    under and whether it passed, as the exam page's history decides it."""
    timed = []
    for r in con.execute(RESULTS, (user_id,)):
        at = when(r["at"])
        on = local_day(at, zone)
        if on is None or r["exam"] not in exams or not r["total"] or r["total"] < 0:
            continue  # an attempt with no questions has no percent, as on the exam page
        need = pass_mark(r["mark"])
        need = exams[r["exam"]]["mark"] if need is None else need
        timed.append(
            {
                "exam": r["exam"],
                "at": at,
                "on": on,  # its day in the app's zone, which its label says
                "correct": r["correct"],
                "total": r["total"],
                "pct": percent(r["correct"], r["total"]),
                "need": need,
                "passed": need is not None and r["correct"] / r["total"] * 100 >= need,
            }
        )
    return sorted(timed, key=lambda r: r["at"])


def read(con: sqlite3.Connection, user_id: int, zone: ZoneInfo) -> dict[str, Any]:
    """Everything the sections count, for one person, in six bounded reads."""
    exams = {
        r["code"]: {"total": r["total"], "mark": pass_mark(r["mark"])}
        for r in con.execute(EXAMS)
    }
    asked = {r["id"]: r for r in con.execute(ASKED, (user_id,)) if r["exam"] in exams}
    stamps: list[str] = []
    seen: dict[str, dict[str, Any]] = {}
    for a in con.execute(ANSWERS, (user_id,)):
        stamps.append(a["at"])
        q = asked.get(a["question_id"])
        if q is None:  # archived since: it left the exam page's counts too
            continue
        one = seen.setdefault(
            q["id"],
            {
                "id": q["id"],
                "exam": q["exam"],
                "number": q["number"],
                "topic": str(q["topic"] or "No topic"),
                "answered": 0,
                "wrong": 0,
                "at": "",
                "right": False,
            },
        )
        one["answered"] += 1
        one["wrong"] += not a["correct"]
        if a["at"] > one["at"]:  # the latest answer, as rules.last_answers picks it
            one["at"], one["right"] = a["at"], bool(a["correct"])
    cards = [
        (r["exam"], due)
        for r in con.execute(CARDS, (user_id,))
        if r["exam"] in exams and (due := when(r["due"]))
    ]
    return {
        "exams": exams,
        "stamps": stamps,
        "seen": list(seen.values()),
        "timed": timed_exams(con, user_id, exams, zone),
        "cards": cards,
        "twins": {(r["exam"], r["number"]) for r in con.execute(TWINS)},
    }


def figures(d: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The tiles: how much of every bank is seen, how it went, and what waits."""
    seen, timed, cards = d["seen"], d["timed"], d["cards"]
    total = sum(e["total"] for e in d["exams"].values())
    right = sum(q["right"] for q in seen)
    due = sum(at <= now for _, at in cards)
    passed = sum(r["passed"] for r in timed)
    items: list[tuple[Any, ...]] = []
    if seen or timed or cards:
        items = [
            (
                "Questions seen",
                f"{len(seen):,} of {total:,}",
                f"{percent(len(seen), total)}%" if total else "",
            ),
            (
                words.TILES["accuracy"],
                f"{percent(right, len(seen))}%" if seen else None,
                f"{right:,} of {len(seen):,} right" if seen else "",
            ),
            ("Timed exams", len(timed), f"{passed:,} passed" if timed else ""),
            (words.DUE_ALERT, due, f"of {len(cards):,} scheduled"),
        ]
    return fk.stats(
        "Across all exams",
        items,
        note="Counted from the latest answer to each question now in a bank. Starting an exam"
        " over deletes its answers, timed results and schedule, so they leave every figure here.",
        empty="No question now in a bank has been answered yet.",
    )


def readiness(d: dict[str, Any], now: datetime) -> dict[str, Any]:
    """One row for each exam started, in the Exams page's order: seen, right, the newest timed
    exam and what is due."""
    seen, last = defaultdict(list), {}
    due: Counter[str] = Counter()
    for q in d["seen"]:
        seen[q["exam"]].append(q)
    for r in d["timed"]:  # oldest first, so the newest is the one kept
        last[r["exam"]] = r
    held = {exam for exam, _ in d["cards"]}
    for exam, at in d["cards"]:
        due[exam] += at <= now
    rows = []
    for code, e in d["exams"].items():
        mine, r = seen[code], last.get(code)
        if not (mine or r or code in held):
            continue
        need = r["need"] if r else e["mark"]  # the mark the last exam was sat under
        rows.append(
            (
                code.upper(),
                share(len(mine), e["total"]),
                share(sum(q["right"] for q in mine), len(mine)),
                f"{r['pct']}%" if r else "None yet",
                words.NOT_SEEN if need is None else f"{need}%",
                # said in a word: a rounded 70% can be a fail at a pass mark of 70%
                (
                    words.pass_word(r["passed"])
                    if r and need is not None
                    else words.NOT_SEEN
                ),
                f"{due[code]:,}",
            )
        )
    return fk.table(
        "Readiness by exam",
        ["Exam", "Seen", "Right", "Last exam", "Pass mark", "Result", "Due"],
        rows,
        note=f"Covers {len(rows)} of {pages.count(len(d['exams']), 'exam')}: those with an"
        " answer, a timed result or a review kept. Seen and Right count the latest answer to"
        " each question. Last exam is the newest timed exam and Due the reviews due now.",
        empty="No exam has an answer to a question now in its bank yet.",
    )


def long_day(on: date) -> str:
    """ "14 Oct 2026"."""
    return f"{on.day} {on:%b %Y}"


def score_panel(code: str, some: list[dict[str, Any]]) -> dict[str, Any]:
    """One exam's timed results, oldest first, as a chart. Each point says its own outcome:
    a rounded score can read as the mark it missed, and an import can change the mark between
    two exams."""
    newest = some[-1]
    need = newest["need"]  # the mark the latest was sat under, as Readiness shows it
    said = (
        f"{newest['pct']}% in the latest of {len(some)} timed exams"
        f" ({newest['correct']} of {newest['total']} right)"
    )
    if need is None:
        said += "."
    else:
        outcome = "pass" if newest["passed"] else "fail"
        said += f", a {outcome} against the pass mark of {need}%."
    moved = len({r["need"] for r in some}) > 1
    if moved:
        said += " An earlier exam had another pass mark: each point says its own."
    one = fk.panel(
        code.upper(),
        # At its instant, so two exams on one day keep their order and the phone places each
        # in its own zone; the label gives the day in the app's. The page's chart draws an
        # instant on its UTC day, which is at most the zone's offset from that label.
        # Plotted exactly: a rounded 69.6% would sit on a 70% line it did not reach.
        [(r["at"], r["correct"] / r["total"] * 100) for r in some],
        sentence=said,
        refs=(
            [(need, "Latest pass mark" if moved else "Pass mark")]
            if need is not None
            else ()
        ),
        join=True,
    )
    for point, r in zip(one["points"], some):  # both oldest first
        said = f"{long_day(r['on'])} · {r['pct']}% · {r['correct']} of {r['total']}"
        if r["need"] is not None:
            said += f" · {words.pass_at(r['passed'], r['need'])}"
        point["label"] = said
    return one


def scores(d: dict[str, Any]) -> dict[str, Any]:
    """The percent scored at each timed exam, one chart for each exam with two or more. A trend
    section built from panels by hand: a percent needs its sign and a pass mark its line.
    """
    by = defaultdict(list)
    for r in d["timed"]:
        by[r["exam"]].append(r)
    # not by[code]: the note counts the exams in by
    panels = [
        score_panel(code, by[code]) for code in d["exams"] if len(by.get(code, ())) > 1
    ]
    note = (
        "Each point is one finished timed exam: the percent of its questions answered right."
        f" Shows {len(panels)} of {pages.count(len(by), 'exam')} with a timed result kept:"
        " a chart needs two."
    )
    empty = "No exam has two timed results yet."
    return fk.trend("Timed exam scores", [], note=note, empty=empty) | {
        "panels": panels
    }


def weakest(d: dict[str, Any]) -> dict[str, Any]:
    """The topics whose latest answers were most often wrong, whichever exam they are in."""
    topics: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for q in d["seen"]:
        one = topics[q["exam"], q["topic"]]
        one[0] += 1
        one[1] += not q["right"]
    enough = [(k, n, wrong) for k, (n, wrong) in topics.items() if n >= MIN_TOPIC]
    enough.sort(key=lambda t: (-t[2] / t[1], -t[1], t[0]))
    note = (
        "The share of questions whose latest answer was wrong, for each topic with at least"
        f" {MIN_TOPIC} questions answered: {len(enough)} of"
        f" {pages.count(len(topics), 'topic')} answered in."
    )
    if len(enough) > TOP:
        note += f" The {TOP} weakest are shown."
    short = Counter((exam, views.short_topic(topic)) for exam, topic in topics)

    def name(exam: str, topic: str) -> str:
        # "Topic 1, Storage" and "Topic 2, Storage" would both read "Storage"
        brief = views.short_topic(topic)
        return f"{exam.upper()} · {brief if short[exam, brief] == 1 else topic}"

    return fk.bars(
        "Weakest topics",
        [
            (
                name(exam, topic),
                percent(wrong, n),
                f"{percent(wrong, n)}% · {wrong} of {n}",
            )
            for (exam, topic), n, wrong in enough[:TOP]
        ],
        of=100,
        note=note,
        empty=f"No topic has {MIN_TOPIC} questions answered yet.",
    )


def activity(d: dict[str, Any], tz: str, now: datetime) -> dict[str, Any]:
    """Answers given in each whole week, in the app's zone."""
    return fk.weekly(
        "Answers each week",
        d["stamps"],
        noun="answer",
        tz=tz,
        now=now,
        note="One for each question answered in a session, a question since archived"
        " included, in whole weeks, Monday to Sunday."
        " Only answers still kept are counted, and the week of the earliest one is left out as"
        " a part week.",
        empty="No whole week of answers yet.",
    )


def upcoming(d: dict[str, Any], tz: str, now: datetime) -> dict[str, Any]:
    """The reviews due now, then each of the next days that has any, in day order."""
    cards, zone = [at for _, at in d["cards"]], ZoneInfo(tz)
    today = now.astimezone(zone).date()
    due = sum(at <= now for at in cards)
    # only the near ones are given a local day: a date a century off needs none
    near = now + timedelta(days=AHEAD + 1)
    days = Counter(at.astimezone(zone).date() for at in cards if now < at < near)
    rows = [("Due now", due)] if due else []
    for i in range(AHEAD):
        one = today + timedelta(days=i)
        if days[one]:
            rows.append(
                ("Later today" if not i else f"{one:%a} {one.day} {one:%b}", days[one])
            )
    soon = sum(n for _, n in rows) - due
    scheduled = pages.count(len(cards), "question", sep=True)
    return fk.bars(
        "Reviews coming up",
        rows,
        note=f"Of {scheduled} in spaced repetition, {due:,} are due now, {soon:,} more in the"
        f" {AHEAD} days from today and {len(cards) - due - soon:,} later. A day with none due"
        " is left out.",
        empty=(
            f"None of the {scheduled} in spaced repetition is due in the next {AHEAD} days."
            if cards
            else "No question is in spaced repetition yet."
        ),
    )


def missed(d: dict[str, Any]) -> dict[str, Any]:
    """The questions answered wrong most often, by number: never their text."""
    again = [q for q in d["seen"] if q["wrong"] >= MIN_WRONG]
    again.sort(
        key=lambda q: (-q["wrong"], q["answered"], q["exam"], q["number"], q["id"])
    )

    def name(q: dict[str, Any]) -> str:
        said = words.qnum(q["number"])
        twin = (q["exam"], q["number"]) in d["twins"]
        return f"{said} (id {q['id']})" if twin else said

    return fk.table(
        "Most-missed questions",
        ["Question", "Exam", "Wrong"],
        [
            (name(q), q["exam"].upper(), f"{q['wrong']} of {q['answered']}")
            for q in again[:TOP]
        ],
        note="Questions now in a bank answered wrong at least twice, the most wrong first:"
        f" {min(TOP, len(again))} of {len(again)}.",
        empty="No question now in a bank has been answered wrong twice.",
    )


def build(
    con: sqlite3.Connection,
    user_id: int,
    *,
    tz: str = "UTC",
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Every section for one person, the most telling first, all read on ``con``."""
    now = now or datetime.now(UTC)
    d = read(con, user_id, ZoneInfo(tz))
    sections = [
        figures(d, now),
        readiness(d, now),
        scores(d),
        weakest(d),
        activity(d, tz, now),
        upcoming(d, tz, now),
        missed(d),
    ]
    for one in sections:
        full = one.get("items") or one.get("rows")
        if not full and not any(p["points"] for p in one.get("panels", ())):
            # an empty section says its empty words alone: its note counts what it lacks
            one.pop("note", None)
    return sections


def mount(app: FastAPI, env: play_web.Env, tz: str) -> None:
    """Add ``GET /reports`` and ``GET /api/v1/reports``: the same sections, for the person the
    app's other pages show, each answer read inside one transaction so its figures agree.
    """

    def sections() -> list[dict[str, Any]]:
        with env.db.tx() as con:
            con.execute("BEGIN")  # WAL: every read sees the first read's moment
            # read when asked, as the other routes read it: the person is not fixed at start
            return build(con, play_web.USER_ID, tz=tz, now=env.clock())

    @app.get("/reports", response_class=HTMLResponse)
    def _page(request: Request):
        return env.page(
            request,
            "fieldkit_reports.html",
            "reports",
            title=words.REPORTS,
            sections=sections(),
        )

    router = APIRouter(prefix=api.PREFIX, dependencies=[Depends(guard.same_origin)])

    @router.get("/reports")
    def _reports() -> dict[str, Any]:
        # fieldkit.reports.mount's own answer, so the phone reads this app's as any other's
        return {"generated": api.iso(env.clock()), "sections": sections()}

    app.include_router(router)
