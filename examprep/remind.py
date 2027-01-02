"""The one alert this app sends on a schedule: how many questions are due for review."""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime

from fieldkit import (  # type: ignore[import-untyped,import-not-found]
    notify,
    push,
    runs,
    scheduler,
    traces,
)
from fieldkit.config import Common  # type: ignore[import-untyped,import-not-found]
from fieldkit.db import DB  # type: ignore[import-untyped,import-not-found]

from . import rules, store, words
from .config import Settings

log = logging.getLogger("examprep")
USER_ID = 1  # the seeded local user, which the first sign-in takes over
LAST = "reminder_checked"  # kv: the last check a restart must not repeat
RETRY = "failed: temporary push refusal"
UNSENT = "failed: no phone connection"
WAITS = (15 * 60, 30 * 60)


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


def _temporary(reply: push.Result) -> bool:
    """Only retry a failed connection or an explicit temporary refusal from Apple."""
    # FieldKit uses status 0 for both connection and response failures. Only the
    # former can be retried. OutOfTime means the request was never attempted.
    if reply.status == 0:
        return reply.reason in (
            "ConnectError",
            "ConnectTimeout",
            "PoolTimeout",
            "OutOfTime",
        )
    if reply.status == 429:
        return reply.reason == "TooManyRequests"
    return 500 <= reply.status < 600 and reply.reason not in (
        "BadDeviceToken",
        "DeviceTokenNotForTopic",
        "Forbidden",
        "ExpiredToken",
        "Unregistered",
        "PayloadTooLarge",
    )


@traces.measured("notification.send", traces.delivery)
def _phones(
    db: DB, common: Common, message: tuple[str, str, str], link: str, opens: str
) -> str:
    """An aggregate failure from notify.send can also mean a lost reply."""
    title, body, _ = message
    replies = push.send(db, common, title, body, open=opens, collapse="due")
    if not replies and not push.phones(db):
        return "off"
    took = any(reply.status == 200 for reply in replies)
    notify.record_attempt(
        db, title, body, took, link="" if link.startswith("/") else link, opens=opens
    )
    if took:
        return "sent"
    # A failure removing a retired phone can cut the list of replies short.
    if (
        replies
        and len(replies) >= len(push.phones(db))
        and all(_temporary(reply) for reply in replies)
    ):
        return UNSENT if all(reply.status == 0 for reply in replies) else RETRY
    return "failed: push"


def _send(db: DB, common: Common, at: datetime, exams: list[tuple[str, int]]) -> str:
    if not exams:
        db.put(LAST, at.timestamp())
        return "nothing due"
    message = notify.compose(
        words.DUE_ALERT,
        words.counted(sum(n for _, n in exams), "question", "questions"),
        [f"{n} in {code.upper()}" for code, n in exams],
        "Examprep" if len(exams) > 1 else exams[0][0].upper(),
    )
    one = exams[0][0] if len(exams) == 1 else None
    link = common.link(f"/x/{one}" if one else "/")
    opens = f"exams/{one}" if one else "exams"
    if common.push_on and not common.apprise_urls:
        # Reserve this check before sending. A lost response or a crash cannot tell a
        # restart whether Apple accepted it.
        db.put(LAST, at.timestamp())
        return _phones(db, common, message, link, opens)
    title, body, button = message
    answer = notify.send(
        common.apprise_urls,
        title,
        body,
        link,
        button,
        db=db,
        common=common,
        open=opens,
        collapse="due",
    )
    if getattr(answer, "took", False) or not answer.startswith("failed"):
        db.put(LAST, at.timestamp())
    return answer


def _report(answer: str) -> str:
    log.info("reminder: %s", answer)
    return answer


def check(
    db: DB,
    common: Common,
    now: datetime | None = None,
    *,
    expected: float | None = None,
    before: float | None = None,
    catching_up: bool = False,
) -> str:
    """Recheck the previous attempt under the same lock that manual reminders use."""
    with runs.only(db, "reminder") as mine:
        if not mine:
            return _report("failed: reminder already running")
        if expected is not None and db.get(LAST, None) != expected:
            return _report("superseded")
        at = now or datetime.fromtimestamp(time.time(), UTC)
        exams = due(db, at)
        if before is not None:
            me = threading.current_thread()
            if time.time() >= before or (
                isinstance(me, scheduler.Handle) and me.stopped
            ):
                return _report("cancelled")
        answer = _send(db, common, at, exams)
        if catching_up and answer == UNSENT and expected is not None:
            # Startup makes one attempt. A later restart can safely try a missed
            # check again only if it never reached Apple on any connection.
            db.put(LAST, expected)
        return _report(answer)


def scheduled(db: DB, s: Settings) -> str:
    """Wait interruptibly between attempts, never holding the lock across a wait."""
    me = threading.current_thread()
    if (
        s.common.apprise_urls
        or not s.common.push_on
        or not isinstance(me, scheduler.Handle)
    ):
        return check(db, s.common)
    while True:
        at = datetime.fromtimestamp(time.time(), UTC)
        following = scheduler.next_time(s.reminder, s.common.timezone, at).timestamp()
        answer = _slot(db, s, me, at, following)
        if me.stopped or time.time() < following:
            return answer
        # If the host slept past the next run, the scheduler would advance
        # straight to tomorrow. Start the most recent check with fresh dates.


def _slot(
    db: DB, s: Settings, me: scheduler.Handle, at: datetime, following: float
) -> str:
    last = db.get(LAST, None)
    if last is not None:
        previous = datetime.fromtimestamp(last, UTC)
        if scheduler.next_time(s.reminder, s.common.timezone, previous) > at:
            return _report("superseded")
    answer = check(db, s.common, at, expected=last, before=following)
    for wait in WAITS:
        if answer not in (RETRY, UNSENT) or time.time() + wait >= following:
            break
        if me.pause(wait) or time.time() >= following:
            break
        previous = at
        at = datetime.fromtimestamp(time.time(), UTC)
        answer = check(
            db, s.common, at, expected=previous.timestamp(), before=following
        )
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
            check(db, s.common, expected=last, catching_up=True)
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("the reminder missed at a restart was not sent")
    return scheduler.start(
        s.reminder, s.common.timezone, lambda: scheduled(db, s), "reminder"
    )
