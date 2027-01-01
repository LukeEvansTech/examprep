# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""The due-for-review alert: what it counts, what it says, and when it is sent."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest
from examprep import __main__ as cli
from examprep import remind, store
from examprep.config import Settings
from examprep.db import open_db
from examprep.web import create_app
from fastapi.testclient import TestClient
from fieldkit import notify, push, scheduler

SEND = notify.send  # the library's own, which ``world`` replaces
NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)


def question(code, n, kind="single"):
    return {
        "id": f"{code}-{n}",
        "number": n,
        "topic": "Topic 1, Invented",
        "kind": kind,
        "stemHtml": f"<p>Invented {n}?</p>",
        "images": [],
        "choices": [{"letter": "A", "html": "Yes"}, {"letter": "B", "html": "No"}],
        "pick": 1,
        "suggested": "A",
        "suggestedImage": None,
        "votes": [],
        "discussionId": None,
        "enrichment": None,
        "resolved": {
            "answer": "A",
            "items": None,
            "basis": "suggested",
            "disputed": False,
        },
    }


def bank(code, questions):
    return {
        "exam": {
            "code": code,
            "vendor": "Example",
            "title": f"Example {code}",
            "totalOnSite": len(questions),
            "settings": {"examQuestions": 2, "minutes": 5, "passPct": 70},
        },
        "importedAt": "2026-01-01T00:00:00.000Z",
        "questions": questions,
    }


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Two exams, with settings that name a public address and no channel; alerts are caught."""
    monkeypatch.setenv("EXAMPREP_DB", str(tmp_path / "r.db"))
    monkeypatch.setenv("EXAMPREP_PUBLIC_URL", "https://examprep.example.com")
    monkeypatch.setenv("EXAMPREP_REMINDER", "0 8 * * *")
    monkeypatch.setenv("EXAMPREP_TZ", "UTC")
    s = Settings.load()
    db = open_db(s.db_path)
    with db.tx() as c:
        for code in ("one-1", "two-2"):
            qs = [question(code, 1), question(code, 2), question(code, 3, "hotspot")]
            store.import_bank(c, bank(code, qs), "2026-01-01T00:00:00.000Z")
    sent = []

    def send(urls, title, body, link, button, **more):
        sent.append((title, body, link, button, more["open"], more["collapse"]))
        return send.answer

    send.answer = "sent"
    monkeypatch.setattr(notify, "send", send)
    return s, db, sent, send


def card(db, code, n, due):
    with db.tx() as c:
        store.put_srs(
            c,
            1,
            {
                "questionId": f"{code}-{n}",
                "exam": code,
                "due": due.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "at": "2026-01-02T00:00:00.000Z",
            },
            "{}",
        )


def test_nothing_due_sends_nothing(world):
    s, db, sent, _ = world
    card(db, "one-1", 1, NOW + timedelta(seconds=1))
    assert remind.check(db, s.common, NOW) == "nothing due"
    assert not sent


def test_one_exam_opens_that_exam(world):
    s, db, sent, _ = world
    card(db, "one-1", 1, NOW)
    assert remind.check(db, s.common, NOW) == "sent"
    assert sent == [
        (
            "Due for review: 1 question",
            "1 in ONE-1",
            "https://examprep.example.com/x/one-1",
            "Open ONE-1",
            "exams/one-1",
            "due",
        )
    ]


def test_several_exams_are_one_alert_that_opens_the_list(world):
    s, db, sent, _ = world
    for code, n in (("one-1", 1), ("one-1", 2), ("two-2", 1)):
        card(db, code, n, NOW - timedelta(days=n))
    remind.check(db, s.common, NOW)
    assert len(sent) == 1
    assert sent[0][0] == "Due for review: 3 questions"
    assert sent[0][1] == "2 in ONE-1 · 1 in TWO-2"
    assert sent[0][4] == "exams"


def test_a_question_no_session_would_serve_is_not_counted(world):
    """An archived question, and a hotspot with no reviewed transcription."""
    s, db, sent, _ = world
    card(db, "one-1", 3, NOW)
    card(db, "one-1", 2, NOW)
    with db.tx() as c:
        c.execute("UPDATE questions SET archived = 1 WHERE id = 'one-1-2'")
    assert remind.check(db, s.common, NOW) == "nothing due"
    assert not sent


@pytest.fixture
def started(monkeypatch):
    """What ``start`` hands to the scheduler, without a thread."""
    calls = []
    monkeypatch.setattr(scheduler, "start", lambda *a: calls.append(a) or "handle")
    return calls


def test_no_schedule_starts_nothing(world, started):
    s, db, _, _ = world
    assert remind.start(db, dataclasses.replace(s, reminder="")) is None
    assert not started and db.get(remind.LAST, None) is None


def test_a_first_start_does_not_send(world, started):
    s, db, sent, _ = world
    card(db, "one-1", 1, NOW)
    assert remind.start(db, s) == "handle"
    assert not sent and started[0][:2] == ("0 8 * * *", "UTC")


def test_a_restart_over_the_time_sends_once(world, started):
    s, db, sent, _ = world
    card(db, "one-1", 1, NOW)
    db.put(remind.LAST, NOW.timestamp())
    remind.start(db, s)
    remind.start(db, s)
    assert len(sent) == 1 and len(started) == 2


def test_a_failed_send_is_tried_again_at_the_next_start(world, started):
    s, db, sent, send = world
    card(db, "one-1", 1, NOW)
    db.put(remind.LAST, NOW.timestamp())
    send.answer = "failed: push"
    remind.start(db, s)
    remind.start(db, s)
    assert len(sent) == 2 and len(started) == 2


@pytest.fixture
def routes(world, monkeypatch):
    """FieldKit's own ``send`` over a channel and a phone that are both invented: what each
    answers is set here, and nothing leaves the process."""
    s, db, _, _ = world
    common = dataclasses.replace(
        s.common,
        apprise_urls="json://channel.invalid",
        apns_key_id="invented",
        apns_team_id="invented",
        apns_key="invented",
        apns_topic="invented",
    )
    push.register(db, "ab" * 32, "production")
    card(db, "one-1", 1, NOW)
    db.put(remind.LAST, NOW.timestamp())
    says = {"channel": "sent", "phone": 200}
    tried = []

    def channel(urls, *_):
        if not urls:
            return "off"
        tried.append("channel")
        return says["channel"]

    def phone(*_, **__):
        tried.append("phone")
        return [push.Result("abababab", says["phone"], "")]

    monkeypatch.setattr(notify, "send", SEND)
    monkeypatch.setattr(notify, "_apprise", channel)
    monkeypatch.setattr(push, "send", phone)
    return dataclasses.replace(s, common=common), db, says, tried


@pytest.mark.parametrize(
    "channel, phone, rounds",
    [
        ("sent", 200, 1),
        (notify.REFUSED, 200, 1),  # the phone has it: a restart must not send it again
        ("sent", 500, 1),
        (notify.REFUSED, 500, 2),  # it arrived nowhere
    ],
)
def test_a_restart_sends_again_only_what_arrived_nowhere(
    routes, started, channel, phone, rounds
):
    s, db, says, tried = routes
    says.update(channel=channel, phone=phone)
    remind.start(db, s)
    assert (db.get(remind.LAST, None) > NOW.timestamp()) is (rounds == 1)
    remind.start(db, s)
    assert tried == ["channel", "phone"] * rounds and len(started) == 2


def test_a_total_refusal_is_not_tried_again_once_it_arrives(routes, started):
    s, db, says, tried = routes
    says.update(channel=notify.REFUSED, phone=500)
    remind.start(db, s)
    says["phone"] = 200
    remind.start(db, s)
    remind.start(db, s)
    assert tried == ["channel", "phone"] * 2 and len(started) == 3


def test_a_part_refusal_is_still_reported(routes, caplog):
    s, db, says, _ = routes
    says["channel"] = notify.REFUSED
    with caplog.at_level("INFO", "examprep"):
        assert remind.check(db, s.common, NOW) == notify.REFUSED
    assert f"reminder: {notify.REFUSED}" in caplog.text


def test_nothing_due_and_nowhere_to_send_are_checks(routes, started):
    s, db, _, tried = routes
    nowhere = dataclasses.replace(s.common, apprise_urls="", apns_key="")
    db.put(remind.LAST, 0)
    assert remind.check(db, nowhere, NOW) == "off"
    assert db.get(remind.LAST, None) == NOW.timestamp()
    db.put(remind.LAST, 0)
    early = NOW - timedelta(days=1)
    assert remind.check(db, s.common, early) == "nothing due"
    assert db.get(remind.LAST, None) == early.timestamp()
    assert not tried and not started


def test_the_command_checks_now(world, capsys):
    _, db, sent, send = world
    card(db, "one-1", 1, NOW)
    assert cli.main(["remind"]) == 0
    send.answer = "failed: push"
    assert cli.main(["remind"]) == 1
    assert len(sent) == 2 and "failed: push" in capsys.readouterr().out
    assert cli.main(["push-test"]) == 0
    assert "No alert sent" in capsys.readouterr().out
    assert cli.main(["nothing"]) == 2


def test_the_command_removes_one_phone(world, capsys):
    _, db, _, _ = world
    first, twin, other = "ab" * 32, "ab" * 4 + "ef" * 28, "cd" * 32
    for token in (first, twin, other):
        push.register(db, token, "production")

    def left():
        return {r["token"] for r in db.all("SELECT token FROM fk_devices")}

    for device, why in (
        ("abababab", "2 phones start with that"),
        ("ffff", "no phone starts with that"),
        ("", "no device given"),
    ):
        assert cli.main(["push-forget", device]) == 1
        assert why in capsys.readouterr().out
        assert left() == {first, twin, other}
    assert cli.main(["push-forget"]) == 2
    assert cli.main(["push-test", "cdcdcdcd"]) == 2
    assert "push-forget DEVICE" in capsys.readouterr().err
    assert left() == {first, twin, other}
    assert cli.main(["push-forget", "cdcdcdcd"]) == 0
    assert capsys.readouterr().out == "removed\n"
    assert left() == {first, twin}


def test_the_notifications_page_lists_a_kept_alert(world):
    s, db, _, _ = world
    client = TestClient(create_app(s, db), base_url="https://examprep.example.com")
    assert 'href="/notifications"' in client.get("/x/one-1").text
    notify.keep(db, "Due for review: 1 question", "1 in ONE-1", "sent")
    assert "Due for review: 1 question" in client.get("/notifications").text
