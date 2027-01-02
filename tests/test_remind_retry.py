# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""Tests for scheduled retries. FieldKit handles delivery with a fake clock and replies."""

import contextlib
import dataclasses
import socket
import sqlite3
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from examprep import __main__ as cli
from examprep import remind, store
from examprep.config import Settings
from examprep.db import open_db
from fieldkit import notify, push, runs, scheduler
from test_remind import bank, card, question

EIGHT = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
YESTERDAY = EIGHT.timestamp() - 86400
MINUTE = 60


def _response(said: Exception | int | tuple[int, str]) -> httpx.Response:
    if isinstance(said, Exception):
        raise said
    if isinstance(said, tuple):
        return httpx.Response(said[0], json={"reason": said[1]})
    return httpx.Response(said, json={} if said == 200 else {"reason": "Invented"})


class World:
    """One due question, one phone, and Apple's answers in ``says`` (the last one repeats)."""

    # pylint: disable=too-many-instance-attributes

    def __init__(self, s, db):
        self.s, self.db = s, db
        self.thread = None
        self.now = EIGHT.timestamp()
        self.says = [200]
        self.sent = []  # minutes after eight of each request that left for Apple
        self.waited = []  # minutes of each wait the scheduler's thread was held for
        self.meanwhile = lambda: None  # runs during each wait

    def apple(self, _request):
        self.sent.append((self.now - EIGHT.timestamp()) / MINUTE)
        said = self.says.pop(0) if len(self.says) > 1 else self.says[0]
        return _response(said)

    def eight(self, **changes):
        """The scheduler's job at eight, on a scheduler thread that never really waits."""
        world = self

        class Clocked(scheduler.Handle):
            """Runs its job once; a wait moves the clock."""

            answer = None

            def run(self):
                self.answer = self._job()

            def pause(self, seconds):
                world.now += seconds
                world.waited.append(seconds / MINUTE)
                world.meanwhile()
                return self.stopped

        s = dataclasses.replace(self.s, **changes)
        self.thread = Clocked(
            s.reminder, "UTC", lambda: remind.scheduled(self.db, s), "t"
        )
        self.thread.start()
        self.thread.join(20)
        assert not self.thread.is_alive()
        return self.thread.answer

    @property
    def recorded(self):
        return self.db.get(remind.LAST, None) != YESTERDAY


@pytest.fixture
def world(tmp_path, monkeypatch):
    def no_network(*_args):
        raise AssertionError("a connection was attempted")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setenv("EXAMPREP_DB", str(tmp_path / "r.db"))
    monkeypatch.setenv("EXAMPREP_REMINDER", "0 8 * * *")
    monkeypatch.setenv("EXAMPREP_TZ", "UTC")
    s = Settings.load()
    invented = dict.fromkeys(
        ("apns_key_id", "apns_team_id", "apns_key", "apns_topic"), "invented"
    )
    s = dataclasses.replace(
        s, common=dataclasses.replace(s.common, apprise_urls="", **invented)
    )
    db = open_db(s.db_path)
    with db.tx() as c:
        store.import_bank(
            c, bank("one-1", [question("one-1", 1)]), "2026-01-01T00:00:00.000Z"
        )
    card(db, "one-1", 1, EIGHT)
    push.register(db, "ab" * 32, "production")
    db.put(remind.LAST, YESTERDAY)
    w = World(s, db)

    @contextlib.contextmanager
    def client(_):
        with httpx.Client(transport=httpx.MockTransport(w.apple)) as c:
            yield c

    monkeypatch.setattr(push, "_client", client)
    monkeypatch.setattr(push, "provider_token", lambda *_: "invented")
    monkeypatch.setattr(remind, "time", SimpleNamespace(time=lambda: w.now))
    return w


def test_a_refused_reminder_is_tried_again_until_a_phone_takes_it(world):
    world.says = [503, (429, "TooManyRequests"), 200]
    assert world.eight() == "sent"
    assert world.sent == [0, 15, 45]
    assert world.recorded


def test_the_tries_are_bounded(world):
    world.says = [503]
    assert world.eight() == remind.RETRY
    assert world.sent == [0, 15, 45]
    assert world.recorded


def test_a_reminder_that_arrived_is_sent_once(world):
    assert world.eight() == "sent"
    assert world.sent == [0] and world.recorded
    assert not world.waited


@pytest.mark.parametrize(
    "lost", [httpx.ReadTimeout("x"), httpx.RemoteProtocolError("x"), OSError("x")]
)
def test_a_lost_answer_is_not_tried_again(world, lost):
    world.says = [lost, 200]
    assert world.eight() == "failed: push"
    assert world.sent == [0] and not world.waited


def test_a_lost_answer_after_a_refusal_ends_the_tries(world):
    world.says = [503, httpx.ReadTimeout("x"), 200]
    assert world.eight() == "failed: push"
    assert world.sent == [0, 15] and world.waited == [15]


@pytest.mark.parametrize(
    "answers, said",
    [
        ([503, 200], "sent"),
        ([200, 503], "sent"),
        ([503, httpx.ReadTimeout("x")], "failed: push"),
        ([httpx.ReadTimeout("x"), 503], "failed: push"),
    ],
)
def test_one_of_two_phones_that_has_it_or_may_ends_the_tries(world, answers, said):
    push.register(world.db, "cd" * 32, "production")
    world.says = [*answers, 200]
    assert world.eight() == said
    assert world.sent == [0, 0] and not world.waited


@pytest.mark.parametrize(
    "answer",
    ["sent", notify.REFUSED, f"{notify.REFUSED} (connection error)", "failed: OSError"],
)
@pytest.mark.parametrize("phone", [200, 503, httpx.ReadTimeout("x")])
def test_with_a_channel_there_is_one_try(world, monkeypatch, answer, phone):
    tried = []
    monkeypatch.setattr(notify, "_apprise", lambda *_: tried.append(1) or answer)
    world.says = [phone]
    common = dataclasses.replace(world.s.common, apprise_urls="json://channel.invalid")
    assert world.eight(common=common) == answer
    assert tried == [1] and world.sent == [0] and not world.waited


def test_push_off_is_one_check(world):
    common = dataclasses.replace(world.s.common, apns_key="")
    assert world.eight(common=common) == "off"
    assert not world.sent and world.recorded and not world.waited


def test_a_phone_apple_retired_is_not_tried_again(world):
    world.says = [410, 200]
    assert world.eight() == "failed: push"
    assert world.sent == [0] and world.recorded


def test_nothing_due_any_more_ends_the_tries(world):
    world.says = [503, 200]
    world.meanwhile = lambda: world.db.run("UPDATE questions SET archived = 1")
    assert world.eight() == "nothing due"
    assert world.sent == [0] and world.recorded


def test_a_reminder_sent_by_hand_meanwhile_ends_the_tries(world):
    world.says = [503, 200]
    world.meanwhile = lambda: remind.check(world.db, world.s.common)
    world.eight()
    assert world.sent == [0, 15] and world.recorded  # the second is the command's


@pytest.mark.parametrize(
    "schedule, sent, waited",
    [
        ("0,15 8 * * *", [0], []),  # the first wait would end at the next time
        ("0,16 8 * * *", [0, 15], [15]),
        ("0,45 8 * * *", [0, 15], [15]),
        ("* * * * *", [0], []),
    ],
)
def test_no_try_reaches_the_next_scheduled_time(world, schedule, sent, waited):
    world.says = [503]
    world.eight(reminder=schedule)
    assert world.sent == sent and world.waited == waited


def test_a_wait_that_ends_late_starts_the_next_days_check(world):
    """The machine slept through the wait and past the next scheduled time."""

    def slept():
        world.now += 86400

    world.says, world.meanwhile = [503, 200], slept
    assert world.eight() == "sent"
    assert world.sent == [0, 1440 + 15]
    assert world.db.get(remind.LAST, None) == world.now


def test_stopping_during_a_wait_sends_nothing(world):
    world.says = [503, 200]
    world.meanwhile = lambda: world.thread.stop(timeout=0)
    assert world.eight() == remind.RETRY
    assert world.sent == [0]


def test_the_real_wait_ends_at_once_when_stopped(world):
    """Stop the real scheduler during its first wait."""
    world.says = [503, 200]

    class Once(scheduler.Handle):
        """Runs its job once, at once."""

        def run(self):
            self._job()

    thread = Once("0 8 * * *", "UTC", lambda: remind.scheduled(world.db, world.s), "t")
    thread.start()
    until = time.monotonic() + 10
    while not world.sent and time.monotonic() < until:
        time.sleep(0.01)
    thread.stop(10)
    assert not thread.is_alive() and world.sent == [0]


def test_a_check_that_cannot_be_recorded_is_not_sent_again(world, monkeypatch):
    put = world.db.put

    def full(key, value):
        if key == remind.LAST:
            raise sqlite3.OperationalError("disk full")
        put(key, value)

    monkeypatch.setattr(world.db, "put", full)
    caught = []

    def job():
        try:
            return remind.scheduled(world.db, world.s)
        except sqlite3.OperationalError as e:
            caught.append(e)  # the scheduler logs it and waits for the next time
            return None

    thread = scheduler.Handle("0 8 * * *", "UTC", job, "t")
    monkeypatch.setattr(thread, "run", job)
    monkeypatch.setattr(remind.threading, "current_thread", lambda: thread)
    job()
    assert caught and not world.sent


def test_off_the_scheduler_thread_there_is_one_try(world):
    world.says = [503]
    assert remind.scheduled(world.db, world.s) == remind.RETRY
    assert world.sent == [0]


def test_the_schedule_runs_the_check_that_tries_again(world, monkeypatch):
    jobs, ran = [], []
    monkeypatch.setattr(scheduler, "start", lambda *a: jobs.append(a[2]) or "handle")
    monkeypatch.setattr(remind, "scheduled", lambda *a: ran.append(a))
    world.db.put(remind.LAST, time.time())  # no check was missed
    remind.start(world.db, world.s)
    jobs[0]()
    assert ran == [(world.db, world.s)]


def test_a_signing_error_requires_a_fix(world, monkeypatch):
    """Nothing left for Apple, so no phone can have it."""

    def unsigned(*_):
        monkeypatch.setattr(push, "provider_token", lambda *_: "invented")
        raise ValueError("invented")

    monkeypatch.setattr(push, "provider_token", unsigned)
    assert world.eight() == "failed: push"
    assert not world.sent and not world.waited


@pytest.mark.parametrize(
    "error", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout]
)
def test_no_connection_then_recovery(world, error):
    world.says = [error("offline"), 200]
    assert world.eight() == "sent"
    assert world.sent == [0, 15]


@pytest.mark.parametrize(
    "reply",
    [
        (400, "BadDeviceToken"),
        (400, "DeviceTokenNotForTopic"),
        (403, "Forbidden"),
        (410, "ExpiredToken"),
        (410, "Unregistered"),
        (413, "PayloadTooLarge"),
        (429, "TooManyProviderTokenUpdates"),
        429,
        400,
        httpx.WriteTimeout("uncertain"),
        httpx.ReadError("uncertain"),
    ],
)
def test_rejection_or_an_uncertain_reply_stops_automatic_retries(world, reply):
    world.says = [reply, 200]
    assert world.eight() == "failed: push"
    assert world.sent == [0] and not world.waited


def test_a_manual_attempt_with_no_answer_cancels_the_pending_try(world):
    world.says = [503, httpx.ReadTimeout("unknown"), 200]
    world.meanwhile = lambda: remind.check(world.db, world.s.common)
    world.eight()
    assert world.sent == [0, 15]


@pytest.mark.parametrize("reply", [httpx.ReadTimeout("lost"), 503, 200])
def test_restart_does_not_repeat_an_attempt_but_the_next_day_can_send(
    world, monkeypatch, reply
):
    world.says = [reply, 200]
    world.meanwhile = lambda: world.thread.stop(timeout=0)
    world.eight()
    missed = scheduler.missed
    monkeypatch.setattr(
        scheduler,
        "missed",
        lambda expr, tz, last: missed(
            expr, tz, last, datetime.fromtimestamp(world.now, UTC)
        ),
    )
    monkeypatch.setattr(scheduler, "start", lambda *_: None)
    world.now += 60
    remind.start(open_db(world.s.db_path), world.s)
    assert world.sent == [0]
    world.now = EIGHT.timestamp() + 86400
    assert world.eight() == "sent"
    assert world.sent == [0, 1440]


def test_late_start_still_catches_a_missed_slot_once(world, monkeypatch):
    monkeypatch.setattr(scheduler, "start", lambda *_: None)
    missed = scheduler.missed
    world.now += 60
    monkeypatch.setattr(
        scheduler,
        "missed",
        lambda expr, tz, last: missed(
            expr, tz, last, datetime.fromtimestamp(world.now, UTC)
        ),
    )
    remind.start(world.db, world.s)
    remind.start(world.db, world.s)
    assert world.sent == [1]


def test_simultaneous_reminder_does_not_send_during_another_attempt(world):
    with runs.only(world.db, "reminder") as mine:
        assert mine
        assert world.eight().startswith("failed")
    assert not world.sent and not world.waited
    assert world.eight() == "sent"


def test_repeated_scheduler_entry_is_ignored_for_the_same_slot(world):
    world.eight()
    world.now += 60
    world.eight()
    assert world.sent == [0]


@pytest.mark.parametrize("crash", [False, True])
def test_server_stops_the_handle_even_on_an_error(world, monkeypatch, crash):
    handle = scheduler.Handle(world.s.reminder, "UTC", lambda: None, "example")

    def serve(*_args, **_kwargs):
        assert not handle.stopped
        if crash:
            raise RuntimeError("stand-in")

    monkeypatch.setattr("uvicorn.run", serve)
    monkeypatch.setattr(cli, "create_app", lambda *_: None)
    monkeypatch.setattr(remind, "start", lambda *_: handle)
    if crash:
        with pytest.raises(RuntimeError, match="stand-in"):
            cli.main(["serve"])
    else:
        assert cli.main(["serve"]) == 0
    assert handle.stopped


def test_each_attempt_is_listed_with_its_own_outcome(world):
    world.says = [httpx.ConnectTimeout("offline"), 200]
    assert world.eight() == "sent"
    rows, total = notify.history(world.db, 10)
    assert total == 2
    assert [row["status"] for row in rows] == ["sent", "failed"]
    assert {row["open"] for row in rows} == {"exams/one-1"}


def test_a_second_phone_with_a_permanent_error_prevents_retry(world):
    push.register(world.db, "cd" * 32, "production")
    world.says = [httpx.ConnectError("offline"), (400, "DeviceTokenNotForTopic"), 200]
    assert world.eight() == "failed: push"
    assert world.sent == [0, 0] and not world.waited


def test_the_new_slot_gets_its_own_recount_if_the_old_one_finishes_late(
    world, monkeypatch
):
    due = remind.due

    counted = []

    def slow(db, at):
        counted.append(at.minute)
        if at.minute == 15:
            world.now += 120
        return due(db, at)

    monkeypatch.setattr(remind, "due", slow)
    world.says = [503, 200]
    assert world.eight(reminder="0,16 8 * * *") == "sent"
    assert counted == [0, 15, 17]
    assert world.sent == [0, 17]


def test_stop_during_a_recount_cancels_the_retry(world, monkeypatch):
    due = remind.due

    def stop(db, at):
        if world.sent:
            world.thread.stop()
        return due(db, at)

    monkeypatch.setattr(remind, "due", stop)
    world.says = [503, 200]
    assert world.eight() == "cancelled"
    assert world.sent == [0]


@pytest.mark.parametrize(
    "reply, sends",
    [
        (httpx.ConnectError("offline"), [5, 65]),
        (httpx.ConnectTimeout("offline"), [5, 65]),
        (httpx.PoolTimeout("before send"), [5, 65]),
        (httpx.ReadTimeout("lost"), [5]),
        (503, [5]),
        (200, [5]),
    ],
)
def test_a_failed_startup_can_recover_only_if_no_phone_was_reached(
    world, monkeypatch, reply, sends
):
    missed = scheduler.missed
    monkeypatch.setattr(
        scheduler,
        "missed",
        lambda expr, tz, last: missed(
            expr, tz, last, datetime.fromtimestamp(world.now, UTC)
        ),
    )
    monkeypatch.setattr(scheduler, "start", lambda *_: None)
    world.now += 5 * MINUTE
    world.says = [reply, 200]
    remind.start(world.db, world.s)
    world.now += 60 * MINUTE
    remind.start(open_db(world.s.db_path), world.s)
    assert world.sent == sends


def test_a_manual_connection_failure_still_cancels_a_pending_retry(world):
    world.says = [503, httpx.ConnectError("offline"), 200]
    world.meanwhile = lambda: remind.check(world.db, world.s.common)
    world.eight()
    assert world.sent == [0, 15]


@pytest.mark.parametrize("locked", [True, False])
def test_incomplete_phone_results_and_retirement_prevent_retry(
    world, monkeypatch, locked
):
    push.register(world.db, "cd" * 32, "production")

    def unavailable(*_args):
        raise sqlite3.OperationalError("locked")

    if locked:
        monkeypatch.setattr(push, "forget", unavailable)
    world.says = [503, (410, "Unregistered"), 200]
    assert world.eight() == "failed: push"
    assert world.sent == [0, 0] and not world.waited
    assert len(push.phones(world.db)) == (2 if locked else 1)


def test_resume_after_the_next_scheduled_time_runs_the_latest_check_once(
    world, monkeypatch
):
    """Run the real scheduler loop from just before eight through a simulated sleep."""
    world.says = [503, 200]
    next_time = scheduler.next_time
    times = []
    world.now -= 1

    class WakeTomorrow(scheduler.Handle):
        """The machine sleeps during the retry delay."""

        def pause(self, seconds):
            world.now = EIGHT.timestamp() + 25 * 3600
            return False

    worker = WakeTomorrow(
        "0 8 * * *", "UTC", lambda: remind.scheduled(world.db, world.s), "t"
    )

    def next_check(expr, tz, now=None):
        if now is not None:
            return next_time(expr, tz, now)
        at = next_time(expr, tz, datetime.fromtimestamp(world.now, UTC))
        times.append(at.day)
        if len(times) >= 2:
            worker.stop()
        return at

    def advance(seconds=None):
        world.now += seconds or 0
        return worker.stopped

    monkeypatch.setattr(scheduler, "time", SimpleNamespace(time=lambda: world.now))
    monkeypatch.setattr(scheduler, "next_time", next_check)
    halt = worker._halt  # pylint: disable=protected-access
    monkeypatch.setattr(halt, "wait", advance)
    worker.start()
    worker.join(10)
    assert not worker.is_alive()
    assert times == [5, 7]
    assert world.sent == [0, 25 * 60]


def test_lock_contention_is_logged(world, caplog):
    with caplog.at_level("INFO", "examprep"), runs.only(world.db, "reminder"):
        world.eight()
    assert "reminder already running" in caplog.text
