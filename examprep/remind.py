"""The one alert this app sends on a schedule: how many questions are due for review."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

from fieldkit import notify, scheduler  # type: ignore[import-untyped,import-not-found]
from fieldkit.config import Common  # type: ignore[import-untyped,import-not-found]
from fieldkit.db import DB  # type: ignore[import-untyped,import-not-found]

from . import rules, store, words
from .config import Settings

log = logging.getLogger("examprep")
USER_ID = 1  # the seeded local user, which the first sign-in takes over
LAST = "reminder_checked"  # kv: when the last check that did not have to be tried again ran


def due(db: DB, now: datetime) -> list[tuple[str, int]]:
    """Each exam with questions a spaced repetition session would serve as due, and how many."""
    out = []
    for e in store.exams(db):
        bank = store.bank(db, e["code"])
        if bank is None:
            continue
        st = store.state(db, USER_ID, e["code"])
        ids = rules.due_ids(st, now)
        n = sum(
            1 for q in bank["questions"] if q["id"] in ids and rules.playable(q, st)
        )
        if n:
            out.append((e["code"], n))
    return out


def check(db: DB, common: Common, now: datetime | None = None) -> str:
    """Send the reminder if anything is due. Returns ``notify.send``'s answer, or "nothing due".
    The check is recorded unless the alert was due and arrived nowhere, so a restart later that
    day tries again. An alert a phone took is not sent again when a channel refused it, though
    the answer still says "failed".
    """
    at = now or datetime.now(UTC)
    exams = due(db, at)
    answer = "nothing due"
    if exams:
        title, body, button = notify.compose(
            words.DUE_ALERT,
            words.counted(sum(n for _, n in exams), "question", "questions"),
            [f"{n} in {code.upper()}" for code, n in exams],
            "Examprep" if len(exams) > 1 else exams[0][0].upper(),
        )
        one = exams[0][0] if len(exams) == 1 else None
        answer = notify.send(
            common.apprise_urls,
            title,
            body,
            common.link(f"/x/{one}" if one else "/"),
            button,
            db=db,
            common=common,
            open=f"exams/{one}" if one else "exams",
            collapse="due",
        )
    if getattr(answer, "took", False) or not answer.startswith("failed"):
        db.put(LAST, at.timestamp())
    log.info("reminder: %s", answer)
    return answer


def start(db: DB, s: Settings) -> scheduler.Handle | None:
    """Check on ``EXAMPREP_REMINDER``'s schedule, and now if a restart went over a check.
    With no schedule set, nothing runs."""
    if not s.reminder:
        return None
    last = db.get(LAST, None)
    if last is None:  # a first start is not a missed check
        db.put(LAST, time.time())
    elif scheduler.missed(s.reminder, s.common.timezone, last):
        try:
            check(db, s.common)
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("the reminder missed at a restart was not sent")
    return scheduler.start(
        s.reminder, s.common.timezone, lambda: check(db, s.common), "reminder"
    )
