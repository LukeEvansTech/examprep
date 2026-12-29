"""Playing a session: start, pick, reveal, mark, move, finish, and the results figures.

Port of the session code the browser ran: ``Player.tsx`` (``grade``, ``reveal``, ``pick``,
``finish``), ``main.tsx`` (``start``) and ``QuestionView.tsx`` (flag, note, override). The saved
session is the JSON the Preact app saved, key for key, so a session started in either app resumes
in the other. Grading, picking and scheduling are ``rules`` and ``srs``; nothing here reads the
clock or the dice: the caller passes ``Ctx.now`` and the ``rng``.

Every function writes through ``Ctx.c``, the one open write transaction of the request.
"""

from __future__ import annotations

import math
import random
import re
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from examprep import rules, srs, store
from examprep.jsx import js_round, parse_date_ms
from fieldkit.db import fingerprint  # type: ignore[import-untyped,import-not-found]

Session = dict[str, Any]
SEP = rules.SEP
MODE_NAME = {
    "exam": "Exam",
    "study": "Study",
    "weak": "Weak spots",
    "srs": "Spaced repetition",
}
_LETTERS = re.compile(r"[^A-Z]")


def stamp(t: datetime) -> str:
    """``t.toISOString()``: whole milliseconds, ``Z``."""
    return str(srs.iso_ms(math.floor(t.timestamp() * 1000)))


@dataclass
class Ctx:
    """One request's view of one exam for one person."""

    c: sqlite3.Connection
    user_id: int
    code: str
    bank: dict[str, Any]
    state: dict[str, Any]
    now: datetime
    by_id: dict[str, dict[str, Any]] = field(init=False)

    def __post_init__(self) -> None:
        self.by_id = {q["id"]: q for q in self.bank["questions"]}

    def reload(self) -> None:
        """Read the person's state again, after writes this request made to it."""
        self.state = store.state(store.Conn(self.c), self.user_id, self.code)

    def at(self) -> str:
        """The request's time as the stored ``at``."""
        return stamp(self.now)


def is_session(s: Any) -> bool:
    """Whether stored JSON has the shape of a session (anything else is not resumed)."""
    return (
        isinstance(s, dict)
        and isinstance(s.get("ids"), list)
        and isinstance(s.get("index"), int)
        and isinstance(s.get("given"), dict)
        and isinstance(s.get("checked"), dict)
        and isinstance(s.get("marked"), list)
        and isinstance(s.get("id"), str)
        and s.get("mode") in MODE_NAME
    )


def saved(ctx: Ctx) -> Session | None:
    """The open session as stored, reconciled the way the player did on load: questions a
    re-import archived, or that wait for transcription review, are dropped and the position stays
    on the same question. ``None`` when there is none or its JSON is not a session."""
    data = (ctx.state["session"] or {}).get("data")
    if data is None or not is_session(data):
        return None
    if data.get("finished") and data.get("recordedResults"):
        return data
    # A replacement awaiting review cannot erase the question already graded.
    reveals = data.get("reveals", {})
    ok = {
        "questions": [
            q
            for q in questions(ctx, data)
            if q["id"] in reveals or rules.playable(q, ctx.state)
        ]
    }
    return rules.reconcile(data, ok)


def version(s: Session) -> str:
    """A fingerprint of the session as stored, rendered into every player form and sent to the
    phone as ``seen``: a move made on an older copy is refused instead of applied."""
    return fingerprint(store.dumps(s), short=True)


def questions(ctx: Ctx, s: Session) -> list[dict[str, Any]]:
    """The session's questions in order."""
    reveals = s.get("reveals", {})
    return [
        reveals[i]["question"] if i in reveals else ctx.by_id[i]
        for i in s["ids"]
        if i in reveals or i in ctx.by_id
    ]


def save(ctx: Ctx, s: Session) -> Session:
    """Store the session with a fresh ``updatedAt`` (the newest copy wins between devices)."""
    data = {**s, "updatedAt": ctx.at()}
    store.put_session(ctx.c, ctx.user_id, ctx.code, data, ctx.at())
    return data


def clear(ctx: Ctx) -> None:
    """Leave the finished session: the stored copy becomes empty."""
    store.put_session(ctx.c, ctx.user_id, ctx.code, None, ctx.at())


def default_count(bank: dict[str, Any], st: dict[str, int]) -> int:
    """How many questions an exam asks for until told otherwise."""
    return min(bank["exam"]["settings"]["examQuestions"], st["total"] - st["toReview"])


def start(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    ctx: Ctx,
    mode: str,
    *,
    count: int,
    minutes: int,
    topic: str,
    order: str,
    session_id: str,
    rng: random.Random | None = None,
) -> Session | None:
    """Pick the questions and open a session; ``None`` when none match."""
    picked = rules.pick_questions(
        ctx.bank["questions"],
        ctx.state,
        {
            "mode": mode,
            "count": count if mode == "exam" else None,
            "topic": topic or None,
            "order": order,
        },
        ctx.now,
        rng,
    )
    if not picked:
        return None
    s: Session = {
        "id": session_id,
        "exam": ctx.code,
        "mode": mode,
        "ids": [q["id"] for q in picked],
        "given": {},
        "checked": {},
        "marked": [],
        "index": 0,
        "startedAt": ctx.at(),
        "updatedAt": ctx.at(),
    }
    if mode == "exam":
        s["deadline"] = stamp(ctx.now + timedelta(minutes=minutes))
    return save(ctx, s)


def grade(ctx: Ctx, s: Session, ids: list[str], at: datetime) -> bool:
    """Grade the given answers: one ``answers`` row per question per session (so a repeat adds
    nothing) and one move of the question's card. True when any was not there before."""
    added = False
    cards = {r["questionId"]: r for r in ctx.state["srs"]}
    answered_at = stamp(at)
    for qid in ids:
        q = ctx.by_id.get(qid)
        if q is None:
            continue  # archived by a re-import since the session started
        given = s["given"].get(qid, "")
        correct = bool(given) and rules.is_correct(q, ctx.state, given)
        fresh = store.put_answer(
            ctx.c,
            ctx.user_id,
            {
                "id": f"{s['id']}:{qid}",
                "questionId": qid,
                "exam": s["exam"],
                "mode": s["mode"],
                "given": given,
                "correct": correct,
                "at": answered_at,
            },
        )
        if not fresh:
            continue  # this session already graded the question: do not move the card twice
        added = True
        card = cards.get(qid)
        if card and card["at"] >= answered_at:
            continue  # an answer sent late: the card has moved since
        row = srs.next_srs(qid, s["exam"], card["card"] if card else None, correct, at)
        store.put_srs(ctx.c, ctx.user_id, row, srs.card_json(row["card"]))
        # As before, a moved card goes to the end in grading order.
        cards.pop(qid, None)
        cards[qid] = row
    if added:
        ctx.state["srs"] = list(cards.values())
    return added


def complete(q: dict[str, Any], g: str) -> bool:
    """A pick that is finished: one letter, all N for "choose N", or every item filled."""
    if rules.is_interactive(q):
        parts = g.split(SEP)
        return len(parts) == len(q["enrichment"]["interactive"]["items"]) and all(parts)
    return len(g) >= q["pick"]


def _reveal(ctx: Ctx, s: Session, q: dict[str, Any], g: str) -> Session:
    given = {**s["given"], q["id"]: g}
    if rules.playable(q, ctx.state):
        grade(ctx, {**s, "given": given}, [q["id"]], ctx.now)
    return {**s, "given": given, "checked": {**s["checked"], q["id"]: True}}


def here(ctx: Ctx, s: Session) -> dict[str, Any] | None:
    """The question the session is on."""
    qs = questions(ctx, s)
    return qs[s["index"]] if 0 <= s["index"] < len(qs) else None


def pick(  # pylint: disable=too-many-return-statements
    ctx: Ctx, s: Session, qid: str, letter: str, item: tuple[int, int] | None
) -> Session | None:
    """One tap: a letter (single answer replaces, "choose N" toggles) or an option for an item.
    Study modes reveal as soon as a single answer or the last item is picked; a "choose N" answer
    stays open to change until ``show``. ``None`` when nothing changes: a stale
    page, a question already revealed, or a choice the question does not have."""
    q = here(ctx, s)
    if q is None or q["id"] != qid:
        return None
    exam = s["mode"] == "exam"
    if not exam and s["checked"].get(qid):
        return None  # revealed: locked, so a repeated pick changes nothing
    given = s["given"].get(qid, "")
    if rules.is_interactive(q):
        items = q["enrichment"]["interactive"]["items"]
        if item is None or not 0 <= item[0] < len(items):
            return None
        options = items[item[0]]["options"]
        if not 0 <= item[1] < len(options):
            return None
        parts = given.split(SEP) if given else [""] * len(items)
        parts += [""] * (len(items) - len(parts))
        parts[item[0]] = options[item[1]]
        g = SEP.join(parts)
    else:
        if letter not in {c["letter"] for c in q["choices"]}:
            return None
        g = rules.toggle_pick(q, given, letter)
    several = q["pick"] > 1 and not rules.is_interactive(q)
    if not exam and not several and complete(q, g):
        return _reveal(ctx, s, q, g)
    return {**s, "given": {**s["given"], qid: g}}


def show(ctx: Ctx, s: Session, qid: str) -> Session | None:
    """ "Show answer" in a study mode, with whatever is picked (nothing counts as a miss)."""
    q = here(ctx, s)
    if q is None or q["id"] != qid or s["mode"] == "exam" or s["checked"].get(qid):
        return None
    return _reveal(ctx, s, q, s["given"].get(qid, ""))


def mark(ctx: Ctx, s: Session, qid: str) -> Session | None:
    """Mark the current question for review, or take the mark off (exam mode)."""
    q = here(ctx, s)
    if q is None or q["id"] != qid or s["mode"] != "exam":
        return None
    marked = s["marked"]
    return {
        **s,
        "marked": [m for m in marked if m != qid] if qid in marked else [*marked, qid],
    }


def go(ctx: Ctx, s: Session, to: int) -> Session:
    """Move to question ``to`` (counted from 0), kept inside the session."""
    n = len(questions(ctx, s))
    return {**s, "index": max(0, min(n - 1, to))}


def finish(ctx: Ctx, s: Session, at: datetime) -> Session | None:
    """End the session. An exam is graded now (answered questions only, unanswered ones score
    zero but are not logged as wrong) and its result recorded under the session's id."""
    if s.get("finished"):
        return None
    if s["mode"] == "exam":
        grade(ctx, s, [i for i in s["ids"] if s["given"].get(i)], at)
        live = [i for i in s["ids"] if i in ctx.by_id]
        right = sum(
            1
            for i in live
            if s["given"].get(i)
            and rules.is_correct(ctx.by_id[i], ctx.state, s["given"][i])
        )
        started = parse_date_ms(s["startedAt"])
        took = (
            0 if started is None else js_round((at.timestamp() * 1000 - started) / 1000)
        )
        store.put_result(
            ctx.c,
            ctx.user_id,
            {
                "id": s["id"],
                "exam": s["exam"],
                "at": stamp(at),
                "total": len(live),
                "correct": right,
                "seconds": int(took),
            },
        )
    return {**s, "finished": True}


def expire(ctx: Ctx, s: Session) -> Session | None:
    """An exam past its deadline is finished and saved as of the deadline, whoever looks next.
    Returns the saved session, or ``None`` when there is nothing to expire."""
    if s["mode"] != "exam" or s.get("finished"):
        return None
    deadline = parse_date_ms(s.get("deadline") or "")
    if deadline is None or ctx.now.timestamp() * 1000 < deadline:
        return None
    then = replace(ctx, now=datetime.fromtimestamp(deadline / 1000, UTC))
    done = finish(then, s, then.now)
    return None if done is None else save(then, done)


def preserve_results(
    c: sqlite3.Connection, payload: dict[str, Any], now: datetime
) -> None:
    """Grade expired exams on the old bank and retain the original results on re-import."""
    code = payload["exam"]["code"]
    users = store.results_to_check(c, code)
    if not users:
        return
    rd = store.Conn(c)
    bank = store.bank(rd, code)
    if bank is None:
        return
    changed = (
        bank["questions"] != payload["questions"] or bank["exam"] != payload["exam"]
    )
    for user in users:
        ctx = Ctx(c, user, code, bank, store.state(rd, user, code), now)
        session = ctx.state["session"]
        s = session["data"]
        if not is_session(s):
            continue
        if not s.get("finished"):
            if remaining_ms(s, now) != 0:
                continue
            active = saved(ctx)
            if active is None or not (s := expire(ctx, active)):
                continue
            ctx.reload()
        if changed:
            s["recordedResults"] = results(ctx, s)
            s["bankRevision"] = s.get("bankRevision", 0) + 1
            store.put_session(c, user, code, s, ctx.state["session"]["at"])


def remaining_ms(s: Session, now: datetime) -> int | None:
    """Milliseconds left in an exam by the server's clock, or ``None`` with no deadline."""
    deadline = parse_date_ms(s.get("deadline") or "")
    if deadline is None:
        return None
    return max(0, int(deadline - now.timestamp() * 1000))


def clock_text(left_ms: int) -> str:
    """Time left as ``m:ss``, whole seconds rounded down (``static/countdown.js`` does the same)."""
    return f"{left_ms // 60000}:{left_ms % 60000 // 1000:02d}"


# --- flag, note, override: the question page's own actions ---


def toggle_flag(ctx: Ctx, qid: str, to: str = "") -> None:
    """Flag the question for weak-spot practice, or take the flag off. A form says which it
    wants (``on`` or ``off``), so a stale page repeats the same state instead of flipping it.
    """
    want = {"on": True, "off": False}.get(to, not rules.is_flagged(ctx.state, qid))
    store.put_flag(ctx.c, ctx.user_id, qid, want, ctx.at())


def save_note(ctx: Ctx, qid: str, text: str) -> bool:
    """Save a note unless it is what is already there; True when written."""
    old = next((n["text"] for n in ctx.state["notes"] if n["questionId"] == qid), "")
    if text == old:
        return False
    store.put_note(ctx.c, ctx.user_id, qid, text, ctx.at())
    return True


def letters(text: str) -> str | None:
    """What a person typed as an answer: capitals only, each once, sorted; ``None`` for none."""
    return "".join(sorted(set(_LETTERS.sub("", text.upper())))) or None


def save_override(ctx: Ctx, qid: str, text: str) -> None:
    """Set the person's own answer, or clear it with an empty one."""
    answer = letters(text)
    prior = next(
        (o["answer"] for o in ctx.state["overrides"] if o["questionId"] == qid), None
    )
    if prior == answer:
        return
    s = (ctx.state["session"] or {}).get("data")
    if (
        s is not None
        and is_session(s)
        and not s.get("finished")
        and s["checked"].get(qid)
    ):
        old = ctx.by_id.get(qid) or store.archived_override(
            store.Conn(ctx.c), ctx.user_id, ctx.code, qid
        )
        if old:
            store.keep_reveal(s, old, ctx.state)
            save(ctx, s)
    store.put_override(ctx.c, ctx.user_id, qid, answer, ctx.at())


# --- the results page ---


def grades(ctx: Ctx, s: Session) -> dict[str, dict[str, Any]]:
    """The original grades, independent of later imports or answer corrections."""
    return {
        a["questionId"]: a
        for a in ctx.state["answers"]
        if a["id"] == f"{s['id']}:{a['questionId']}"
    }


def layout_rev(q: rules.Q) -> str:
    """A fingerprint of what a person answers: the question and its choices, no votes."""
    return fingerprint(store.dumps(rules.answer_layout(q)), short=True)


def can_open(ctx: Ctx, row: dict[str, Any]) -> bool:
    """Only link to an answer layout that still matches the graded row."""
    current = ctx.by_id.get(row["id"])
    return current is not None and row["revision"] == layout_rev(current)


def results(ctx: Ctx, s: Session) -> dict[str, Any]:
    """The score of a finished session, as ``Results`` in ``Player.tsx`` works it out. The pass
    test uses the exact percentage; the rounded one is only shown."""
    if s.get("recordedResults"):
        return s["recordedResults"]
    qs = questions(ctx, s)
    rows = []
    recorded = grades(ctx, s)
    for q in qs:
        grade_row = recorded.get(q["id"])
        g = grade_row["given"] if grade_row else s["given"].get(q["id"], "")
        rows.append(
            {
                "id": q["id"],
                "number": q["number"],
                "revision": layout_rev(q),
                "ok": (
                    grade_row["correct"]
                    if grade_row
                    else bool(g) and rules.is_correct(q, ctx.state, g)
                ),
                "given": g.replace(SEP, " / "),
                "disputed": q["resolved"]["disputed"],
            }
        )
    right = sum(1 for r in rows if r["ok"])
    exact = right / len(qs) * 100 if qs else 0
    return {
        "sid": s["id"],
        "mode": MODE_NAME[s["mode"]],
        "is_exam": s["mode"] == "exam",
        "right": right,
        "total": len(qs),
        "pct": int(js_round(exact)),
        "pass": exact >= ctx.bank["exam"]["settings"]["passPct"],
        "pass_pct": ctx.bank["exam"]["settings"]["passPct"],
        "rows": rows,
    }
