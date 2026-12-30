"""Grading, picking and statistics, with no I/O.

Port of ``web/src/logic.ts`` apart from the spaced-repetition step. Questions and user state are
the bank's JSON shapes (dicts with the TypeScript field names).
"""

from __future__ import annotations

import random
from datetime import UTC, datetime
from functools import cached_property
from typing import Any

from examprep.jsx import locale_sorted, parse_date_ms, sort_chars, u16

SEP = "\u001f"

Q = dict[str, Any]
State = dict[str, Any]


def is_interactive(q: Q) -> bool:
    """True for questions answered per item (hotspot, drag-drop with a transcription)."""
    return (q.get("enrichment") or {}).get("interactive") is not None


def _first(rows: list[Q], qid: str) -> Q | None:
    return next((r for r in rows if r["questionId"] == qid), None)


def effective_answer(q: Q, s: State) -> str | None:
    """What the user is scored against: override, reviewed correction, then the resolved answer."""
    override = (_first(s["overrides"], q["id"]) or {}).get("answer")
    if override:
        return override
    fixed = (_first(s["reviews"], q["id"]) or {}).get("items")
    if fixed is not None:
        return SEP.join(fixed)
    items = q["resolved"]["items"]
    return SEP.join(items) if items is not None else q["resolved"]["answer"]


def normalise(given: str, q: Q) -> str:
    """Put a pick in comparison order (letters sorted; interactive answers as given)."""
    return given if is_interactive(q) else "".join(sort_chars(given))


def is_correct(q: Q, s: State, given: str) -> bool:
    """Whether ``given`` matches the effective answer."""
    want = effective_answer(q, s)
    return want is not None and normalise(given, q) == normalise(want, q)


def playable(q: Q, s: State) -> bool:
    """Image-only questions count only once transcribed and reviewed."""
    image_only = q["kind"] in ("hotspot", "dragdrop")
    if not image_only and not is_interactive(q):
        return True
    if not is_interactive(q):
        return False
    return q["enrichment"]["review"] == "reviewed" or any(
        r["questionId"] == q["id"] and r["status"] == "reviewed" for r in s["reviews"]
    )


def needs_review(q: Q, s: State) -> bool:
    """A transcription waiting to be confirmed."""
    return is_interactive(q) and not playable(q, s)


def last_answers(s: State) -> dict[str, Q]:
    """The latest answer per question (``at`` compared as JavaScript compares strings)."""
    last: dict[str, Q] = {}
    for a in s["answers"]:
        cur = last.get(a["questionId"])
        if cur is None or u16(a["at"]) > u16(cur["at"]):
            last[a["questionId"]] = a
    return last


def is_flagged(s: State, qid: str) -> bool:
    """Whether the first flag row for the question is set."""
    row = _first(s["flags"], qid)
    return bool(row and row["flagged"])


def due_ids(s: State, now: datetime | None = None) -> set[str]:
    """Questions whose card is due at ``now``; an unreadable date is never due."""
    t = (now or datetime.now(UTC)).timestamp() * 1000
    out = set()
    for r in s["srs"]:
        d = parse_date_ms(r["due"])
        if d is not None and d <= t:
            out.add(r["questionId"])
    return out


def _slice(xs: list[Q], count: Any) -> list[Q]:
    return xs[: int(count)] if count else xs


class QuestionPicker:
    """One request's playable groups. Prepare history only for modes that use it."""

    def __init__(self, qs: list[Q], state: State, now: datetime | None = None):
        self.state = state
        self.now = now
        self.all_questions: list[Q] = []
        self.by_topic: dict[str, list[Q]] = {}
        for q in qs:
            # A topic with only pending transcriptions must still be listed.
            group = self.by_topic.setdefault(q["topic"], [])
            if playable(q, state):
                self.all_questions.append(q)
                group.append(q)

    @property
    def topics(self) -> list[str]:
        """All questions first, then each topic in the phone's order."""
        return ["", *sorted(self.by_topic)]

    @cached_property
    def _weak(self) -> set[str]:
        flags: dict[str, bool] = {}
        for row in self.state["flags"]:
            flags.setdefault(row["questionId"], row["flagged"])  # first flag wins
        missed = {
            k for k, a in last_answers(self.state).items() if a.get("correct") is False
        }
        return missed | {k for k, flagged in flags.items() if flagged}

    @cached_property
    def _due(self) -> set[str]:
        return due_ids(self.state, self.now)

    @cached_property
    def _seen(self) -> set[str]:
        return {r["questionId"] for r in self.state["srs"]}

    def pick(self, p: dict[str, Any], rng: random.Random | None = None) -> list[Q]:
        """Apply the session's order and cap to its own pool, never to a wider one."""
        topic = p.get("topic")
        pool = self.by_topic.get(topic, []) if topic else self.all_questions
        shuffle = (rng or random).shuffle
        if p["mode"] == "srs":
            due = [q for q in pool if q["id"] in self._due]
            shuffle(due)
            fresh = sorted(
                (q for q in pool if q["id"] not in self._seen),
                key=lambda q: q["number"],
            )
            return _slice(due + fresh[: max(0, 10 - len(due))], p.get("count"))
        if p["mode"] == "weak":
            pool = [q for q in pool if q["id"] in self._weak]
        if p.get("order") == "number":
            pool = sorted(pool, key=lambda q: q["number"])
        else:
            pool = list(pool)
            shuffle(pool)
        return _slice(pool, p.get("count"))


def pick_questions(
    qs: list[Q],
    s: State,
    p: dict[str, Any],
    now: datetime | None = None,
    rng: random.Random | None = None,
) -> list[Q]:
    """Choose a session's questions. Shuffles use ``rng`` (TypeScript: Math.random)."""
    return QuestionPicker(qs, s, now).pick(p, rng)


def stats(qs: list[Q], s: State, now: datetime | None = None) -> dict[str, int]:
    """Counts for the exam page, from each question's latest attempt."""
    last = last_answers(s)
    ids = {q["id"] for q in qs}
    seen = [a for a in last.values() if a["questionId"] in ids]
    return {
        "total": len(qs),
        "seen": len(seen),
        "correct": sum(1 for a in seen if a["correct"]),
        "weak": sum(
            1
            for q in qs
            if is_flagged(s, q["id"])
            or (last.get(q["id"]) or {}).get("correct") is False
        ),
        "due": sum(1 for i in due_ids(s, now) if i in ids),
        "toReview": sum(1 for q in qs if needs_review(q, s)),
    }


def toggle_pick(q: Q, given: str, letter: str) -> str:
    """Single answer replaces; choose-N toggles up to N."""
    if q["pick"] <= 1:
        return letter
    chosen = set(given)
    if letter in chosen:
        chosen.discard(letter)
    elif len(chosen) < q["pick"]:
        chosen.add(letter)
    return "".join(sort_chars(chosen))


def topic_stats(qs: list[Q], s: State) -> list[dict[str, Any]]:
    """Per-topic totals, ordered like ``localeCompare``."""
    last = last_answers(s)
    by: dict[str, dict[str, Any]] = {}
    for q in qs:
        t = by.setdefault(
            q["topic"], {"topic": q["topic"], "total": 0, "seen": 0, "correct": 0}
        )
        t["total"] += 1
        a = last.get(q["id"])
        if a:
            t["seen"] += 1
            if a["correct"]:
                t["correct"] += 1
    return locale_sorted(list(by.values()), lambda t: t["topic"])


def _positions(before: list[str], after: list[str]) -> dict[int, int]:
    """Map a choice or item to its new position only when its identity is clear."""
    return {
        i: after.index(value)
        for i, value in enumerate(before)
        if before.count(value) == after.count(value) == 1
    }


def same_prompt(old: Q, new: Q) -> bool:
    """A reused id alone does not identify the task the person answered."""
    if any(old.get(k) != new.get(k) for k in ("stemHtml", "images", "kind", "pick")):
        return False
    if is_interactive(old) != is_interactive(new):
        return False
    if not is_interactive(old):
        return True
    return old["enrichment"]["interactive"].get("context") == new["enrichment"][
        "interactive"
    ].get("context")


def answer_layout(q: Q) -> tuple[Any, ...]:
    """Question identity and ordered answers, excluding votes and commentary."""
    inter = (q.get("enrichment") or {}).get("interactive")
    choices = [(c.get("letter"), c.get("html")) for c in q.get("choices") or []]
    items = (
        None
        if inter is None
        else [
            (item.get("label"), item.get("options"))
            for item in inter.get("items") or []
        ]
    )
    return (
        q.get("stemHtml"),
        q.get("images"),
        q.get("kind"),
        q.get("pick"),
        choices,
        (inter or {}).get("context"),
        items,
    )


def review_changed(old: Q, new: Q) -> bool:
    """A local transcription approval belongs to the prompt, items and answer key."""
    was = (old.get("enrichment") or {}).get("interactive")
    now = (new.get("enrichment") or {}).get("interactive")
    return was != now or (
        now is not None
        and (
            not same_prompt(old, new)
            or old.get("suggestedImage") != new.get("suggestedImage")
            or (old.get("resolved") or {}).get("items")
            != (new.get("resolved") or {}).get("items")
        )
    )


def remap_letters(old: Q, new: Q, given: str) -> str:
    """Follow the selected text when a new bank assigns it a different letter."""
    before, after = old.get("choices") or [], new.get("choices") or []
    positions = _positions(
        [c.get("html") for c in before], [c.get("html") for c in after]
    )
    return "".join(
        sort_chars(
            after[j]["letter"]
            for i, j in positions.items()
            if before[i].get("html")
            and before[i].get("letter")
            and before[i]["letter"] in given
            and after[j].get("letter")
        )
    )


def reordered_pick(old: Q, new: Q, given: str) -> str:
    """Carry only choices still offered in the live session. Graded rows are immutable."""
    if answer_layout(old) == answer_layout(new):
        return given
    if not same_prompt(old, new):
        return ""
    if not is_interactive(old):
        letters = remap_letters(old, new, given)
        return letters if len(letters) <= new.get("pick", 1) else ""

    before = old["enrichment"]["interactive"].get("items") or []
    after = new["enrichment"]["interactive"].get("items") or []
    positions = _positions(
        [i.get("label") for i in before], [i.get("label") for i in after]
    )
    values = given.split(SEP)
    picks = [""] * len(after)
    for i, j in positions.items():
        if (
            before[i].get("label")
            and i < len(values)
            and values[i] in (after[j].get("options") or [])
        ):
            picks[j] = values[i]
    return SEP.join(picks) if any(picks) else ""


def reconcile(s: dict[str, Any], bank: dict[str, Any]) -> dict[str, Any]:
    """Drop archived questions from a saved session, keeping the position on the same question."""
    have = {q["id"] for q in bank["questions"]}
    live = [i for i in s["ids"] if i in have]
    if len(live) == len(s["ids"]):
        return s
    idx = s["index"]
    here = s["ids"][idx] if 0 <= idx < len(s["ids"]) else None
    before = sum(1 for i in s["ids"][:idx] if i in live)
    index = live.index(here) if here in live else min(before, max(0, len(live) - 1))
    return {**s, "ids": live, "index": index}
