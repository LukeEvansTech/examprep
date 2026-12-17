# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order,line-too-long
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""The phone's JSON under /api/v1. ``tests/fixtures/phone/*.json`` are the exact answers to the
invented exam below; the phone app decodes copies of the same files.

Set ``RECORD_PHONE=1`` to write the fixtures again from the current answers, then run prettier
on them. The exam, its questions and every answer are made up: no real exam content.
"""

import json
import os
import random
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import pytest
from examprep import play, store, words
from examprep.config import Settings
from examprep.db import open_db
from examprep.web import create_app
from fastapi.testclient import TestClient

FIXTURES = Path(__file__).parent / "fixtures" / "phone"
CODE = "enb-101"
HOME = "http://localhost"
KEY = "made-up-upload-key-for-tests"
V1 = "/api/v1"


def choices(*texts):
    return [{"letter": "ABCD"[i], "html": t} for i, t in enumerate(texts)]


def question(n, topic, kind, stem, **over):
    base = {
        "id": f"enb-{n}",
        "number": n,
        "topic": topic,
        "kind": kind,
        "stemHtml": stem,
        "images": [],
        "choices": [],
        "pick": 1,
        "suggested": None,
        "suggestedImage": None,
        "votes": [],
        "discussionId": None,
        "enrichment": None,
        "resolved": {
            "answer": None,
            "items": None,
            "basis": "suggested",
            "disputed": False,
        },
    }
    return {**base, **over}


def enrich(n, explanation, review="reviewed", interactive=None, docs=None):
    return {
        "id": f"enb-{n}",
        "explanation": explanation,
        "docsAnswer": docs,
        "docsVerdict": "agrees",
        "sources": [
            {"title": "Example docs", "url": "https://docs.example.org/networking"},
            {"title": "Course notes, chapter 2", "url": "notes/chapter-2"},
        ],
        "review": review,
        **({"interactive": interactive} if interactive else {}),
    }


A1, A2 = "Topic 1, Addressing", "Topic 2, Routing"
BANK = {
    "exam": {
        "code": CODE,
        "vendor": "Example",
        "title": "Example Networking Basics",
        "totalOnSite": 8,
        "settings": {"examQuestions": 3, "minutes": 20, "passPct": 70},
    },
    "importedAt": "2026-01-02T08:00:00.000Z",
    "questions": [
        question(
            1,
            A1,
            "single",
            "<p>Which address is a <b>private</b> IPv4 address?</p>",
            choices=choices("8.8.8.8", "10.0.0.1", "1.1.1.1", "203.0.113.9"),
            suggested="B",
            votes=[
                {"answer": "B", "votes": 9, "percent": 90},
                {"answer": "C", "votes": 1, "percent": 10},
            ],
            enrichment=enrich(1, "**10.0.0.0/8** is a private range.", docs="B"),
            communitySummary="Most pick B: 10.0.0.0/8 is private. One picks C <unexplained>.",
            resolved={
                "answer": "B",
                "items": None,
                "basis": "community",
                "disputed": False,
            },
        ),
        question(
            2,
            A1,
            "multi",
            "<p>Which two are transport protocols?</p>",
            choices=choices("TCP", "IP", "UDP", "ARP"),
            pick=2,
            suggested="AC",
            resolved={
                "answer": "AC",
                "items": None,
                "basis": "suggested+docs",
                "disputed": True,
            },
        ),
        question(
            3,
            A2,
            "single",
            "<p>What does a default route match?</p>",
            choices=choices("Any destination", "Only local hosts", "Only multicast"),
            suggested="A",
            resolved={
                "answer": "A",
                "items": None,
                "basis": "suggested",
                "disputed": False,
            },
        ),
        question(
            4,
            A2,
            "hotspot",
            "<p>Choose the protocol and area for router R1.</p>",
            enrichment=enrich(
                4,
                "R1 runs a link-state protocol in the backbone.",
                interactive={
                    "context": "Router R1, example lab",
                    "items": [
                        {
                            "label": "Protocol",
                            "options": ["OSPF", "RIP"],
                            "answer": "OSPF",
                            "docsAnswer": "OSPF",
                        },
                        {
                            "label": "Area",
                            "options": ["0", "1"],
                            "answer": "0",
                            "docsAnswer": "0",
                        },
                    ],
                },
            ),
            resolved={
                "answer": None,
                "items": ["OSPF", "0"],
                "basis": "docs",
                "disputed": False,
            },
        ),
        question(
            5,
            A2,
            "dragdrop",
            "<p>Place TCP in its layer.</p>",
            suggestedImage="enb-5-answer.png",
            enrichment=enrich(
                5,
                "TCP is a transport protocol.",
                review="unreviewed",
                interactive={
                    "context": None,
                    "items": [
                        {
                            "label": "Layer of TCP",
                            "options": ["Transport", "Network"],
                            "answer": "Network",
                            "docsAnswer": "Transport",
                        },
                    ],
                },
            ),
            resolved={
                "answer": None,
                "items": ["Transport"],
                "basis": "docs",
                "disputed": False,
            },
        ),
    ],
}


class World:
    """An app over a fresh file holding the invented exam, with a clock and ids the test sets."""

    def __init__(self, tmp: Path, monkeypatch):
        path = tmp / "examprep.db"
        db = open_db(path)
        with db.tx() as c:
            store.import_bank(c, BANK, "2026-01-02T08:00:00.000Z")
        self.now = datetime(2026, 1, 2, 9, 0, tzinfo=UTC)
        self.ids = iter(f"s-{n}" for n in range(1, 100))
        for name in [k for k in os.environ if k.startswith("EXAMPREP_")]:
            monkeypatch.delenv(name)
        monkeypatch.setenv("EXAMPREP_DB", str(path))
        monkeypatch.setenv("EXAMPREP_TZ", "Europe/London")
        monkeypatch.setenv("EXAMPREP_UPLOAD_KEY", KEY)
        monkeypatch.setenv("APP_VERSION", "1.2.3")
        self.app = create_app(
            Settings.load(),
            db,
            clock=lambda: self.now,
            rng=random.Random(7),
            new_id=lambda: next(self.ids),
        )
        self.db = db
        self.client = TestClient(self.app, base_url=HOME)

    def get(self, path, **params):
        return self.client.get(V1 + path, params=params)

    def post(self, path, body):
        return self.client.post(V1 + path, json=body)

    def put(self, path, body):
        return self.client.put(V1 + path, json=body)

    def session(self):
        r = self.get(f"/exams/{CODE}/session")
        assert r.status_code == 200, r.text
        return r.json()

    def start(self, start="study-number", **more):
        r = self.post(f"/exams/{CODE}/sessions", {"start": start, **more})
        assert r.status_code == 200, r.text
        return r.json()

    def move(self, s, action, **body):
        return self.post(
            f"/exams/{CODE}/sessions/{s['sid']}/{action}", {"seen": s["seen"], **body}
        )

    def stored(self):
        """Every progress row and the open session, for "nothing was written" checks."""
        out = {}
        for t in (
            "answers",
            "srs",
            "results",
            "flags",
            "notes",
            "overrides",
            "reviews",
            "sessions",
        ):
            out[t] = [
                dict(r) for r in self.db.all(f"SELECT * FROM {t} ORDER BY 1, 2")
            ]  # nosec B608
        return out


@pytest.fixture
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def check(name, got):
    path = FIXTURES / f"{name}.json"
    if os.environ.get("RECORD_PHONE"):
        FIXTURES.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(got, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    assert got == json.loads(path.read_text(encoding="utf-8")), name


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def test_reads_match_fixtures(w):
    check("status", ok(w.get("/status")))
    check("runs", ok(w.get("/runs")))
    check("exams", ok(w.get("/exams")))
    check("questions", ok(w.get(f"/exams/{CODE}/questions")))
    check("question", ok(w.get(f"/exams/{CODE}/questions/enb-1")))
    check("review", ok(w.get(f"/exams/{CODE}/review")))
    check("review-item", ok(w.get(f"/exams/{CODE}/review/enb-5")))
    check("notifications", ok(w.get("/notifications")))


def test_a_played_exam_and_study_session_match_fixtures(w):
    s = w.start("exam", count=3, minutes=20)
    check("session-exam", s)
    s = ok(w.move(s, "go", to=1))
    q = s["question"]
    if q["interactive"]:
        s = ok(w.move(s, "pick", qid=q["id"], item=[0, 0]))
    else:
        s = ok(w.move(s, "pick", qid=q["id"], letter=q["choices"][0]["letter"]))
    s = ok(w.move(s, "mark", qid=q["id"]))
    check("session-exam-answered", s)
    w.now += timedelta(minutes=5)
    check("results", ok(w.move(s, "finish")))
    check("exam", ok(w.get(f"/exams/{CODE}")))
    done = ok(w.move(w.session(), "done"))
    assert done["in_progress"] is None and done["history"][0]["time_text"] == "5m"
    s = w.start("study-number")
    s = ok(w.move(s, "pick", qid="enb-1", letter="B"))
    check("session-study-revealed", s)


def test_an_exam_never_sends_the_answer_or_the_explanation(w):
    s = w.start("exam", count=5)
    for i in range(s["total"]):
        s = ok(w.move(s, "go", to=i))
        q = s["question"]
        assert q["outcome"] is None and q["reveal"] is None and q["revealed"] is False
        assert all(c["right"] is None for c in q["choices"])
        assert all(
            o["right"] is None
            for it in (q["interactive"] or {"items": []})["items"]
            for o in it["options"]
        )
        text = json.dumps(s)
        assert "private range" not in text and "link-state" not in text
    assert w.move(s, "show", qid=s["question"]["id"]).status_code == 422


def test_study_reveals_only_once_complete(w):
    s = w.start("study-number")
    s = ok(w.move(s, "go", to=1))  # choose two
    s = ok(w.move(s, "pick", qid="enb-2", letter="A"))
    assert s["question"]["revealed"] is False and s["question"]["reveal"] is None
    assert s["actions"]["show_answer"] == "Show answer"
    s = ok(w.move(s, "pick", qid="enb-2", letter="B"))
    # Both are picked, and nothing is graded: a choose-two answer can still be changed.
    assert s["question"]["revealed"] is False
    assert s["actions"]["show_answer"] == "Check answer"
    s = ok(w.move(s, "pick", qid="enb-2", letter="B"))
    s = ok(w.move(s, "pick", qid="enb-2", letter="C"))
    s = ok(w.move(s, "show", qid="enb-2"))
    assert s["question"]["outcome"]["text"] == "Correct"
    assert s["question"]["outcome"]["disputed"] == "Disputed"


def reimport(w, bank):
    with w.db.tx() as c:
        store.import_bank(c, bank, play.stamp(w.now))


def test_old_positions_fail_after_reimport_but_the_open_session_can_continue(w):
    s = ok(w.move(w.start(), "go", to=3))
    s = ok(w.move(s, "pick", qid="enb-4", item=[0, 0]))
    bank = deepcopy(BANK)
    reimport(w, bank)
    assert w.session()["seen"] == s["seen"]  # an identical import
    items = bank["questions"][3]["enrichment"]["interactive"]["items"]
    items[0]["options"].reverse()
    reimport(w, bank)
    before = w.stored()
    response = w.move(s, "pick", qid="enb-4", item=[0, 0])
    assert response.status_code == 409
    for seen in (s["seen"], ""):
        form = {"sid": s["sid"], "seen": seen, "qid": "enb-4", "opt": "0.0"}
        page = w.client.post(
            f"/x/{CODE}/play/pick",
            data=form,
            headers={"origin": HOME},
            follow_redirects=False,
        )
        assert page.status_code == 303
    assert w.stored() == before
    refreshed = w.session()
    assert refreshed["sid"] == s["sid"]
    assert response.json()["current"]["version"] == refreshed["seen"] != s["seen"]
    options = refreshed["question"]["interactive"]["items"][0]["options"]
    assert [o["text"] for o in options if o["chosen"]] == ["OSPF"]
    done = ok(w.move(refreshed, "pick", qid="enb-4", item=[1, 0]))
    assert done["question"]["outcome"]["text"] == "Correct"
    assert len(w.db.all("SELECT * FROM answers")) == 1


def test_relabelled_choices_keep_a_live_pick_and_do_not_rewrite_graded_answers(w):
    with w.db.tx() as c:
        store.put_override(c, 1, "enb-2", "AC", play.stamp(w.now))
    s = ok(w.move(w.start(), "pick", qid="enb-1", letter="B"))
    graded = w.stored()["answers"]
    s = ok(w.move(s, "go", to=1))
    s = ok(w.move(s, "pick", qid="enb-2", letter="A"))
    bank = deepcopy(BANK)
    q = bank["questions"][1]
    q["choices"] = choices("IP", "TCP", "UDP", "ARP")
    q["resolved"]["answer"] = "BC"
    reimport(w, bank)
    assert w.move(s, "pick", qid="enb-2", letter="C").status_code == 409
    assert w.stored()["answers"] == graded
    assert w.stored()["overrides"][0]["answer"] == "BC"
    current = w.session()
    selected = [c["letter"] for c in current["question"]["choices"] if c["chosen"]]
    assert selected == ["B"]
    current = ok(w.move(current, "pick", qid="enb-2", letter="C"))
    done = ok(w.move(current, "show", qid="enb-2"))
    assert done["question"]["outcome"]["text"] == "Correct"


def test_a_reimported_item_keeps_the_selection_for_its_label_even_at_the_same_clock_time(
    w,
):
    current = ok(w.move(w.start(), "go", to=3))
    old = ok(w.move(current, "pick", qid="enb-4", item=[0, 0]))
    bank = deepcopy(BANK)
    bank["questions"][3]["enrichment"]["interactive"]["items"].reverse()
    reimport(w, bank)
    moved = w.session()
    assert moved["question"]["interactive"]["items"][1]["options"][0]["chosen"]
    reimport(w, BANK)
    restored = w.session()
    assert restored["question"] == old["question"]
    assert len({old["seen"], moved["seen"], restored["seen"]}) == 3


def test_removed_choices_do_not_occupy_a_pick_or_grade_an_invisible_answer(w):
    s = ok(w.move(w.start(), "go", to=1))
    s = ok(w.move(s, "pick", qid="enb-2", letter="D"))
    s = ok(w.move(s, "go", to=3))
    ok(w.move(s, "pick", qid="enb-4", item=[0, 0]))
    bank = deepcopy(BANK)
    bank["questions"][1]["choices"].pop()
    items = bank["questions"][3]["enrichment"]["interactive"]["items"]
    items.reverse()
    items[1]["options"] = ["RIP"]
    reimport(w, bank)
    s = ok(w.move(w.session(), "pick", qid="enb-4", item=[0, 0]))
    assert not s["question"]["revealed"]
    assert not w.stored()["answers"]
    s = ok(w.move(s, "go", to=1))
    for letter in "AC":
        s = ok(w.move(s, "pick", qid="enb-2", letter=letter))
    done = ok(w.move(s, "show", qid="enb-2"))
    assert done["question"]["outcome"]["text"] == "Correct"


@pytest.mark.parametrize("other_exam", [False, True])
def test_a_question_id_can_only_belong_to_one_question_in_one_exam(w, other_exam):
    old = w.start()
    bank = deepcopy(BANK)
    bank["questions"][0]["choices"].reverse()
    if other_exam:
        bank["exam"]["code"] = "other-100"
    else:
        bank["questions"].append(BANK["questions"][0])
    code = bank["exam"]["code"]
    r = w.client.put(
        f"/api/exams/{code}", json=bank, headers={"Authorization": f"Bearer {KEY}"}
    )
    assert r.status_code == 400 and r.json() == {"error": "bad payload"}
    assert w.session() == old
    assert not w.db.all("SELECT * FROM exams WHERE code != ?", CODE)


def test_a_failed_import_rolls_back_the_position_change_with_the_question(w):
    old = w.start()
    bank = deepcopy(BANK)
    bank["questions"][0]["choices"].reverse()
    with pytest.raises(RuntimeError, match="rollback"), w.db.tx() as c:
        store.import_bank(c, bank, play.stamp(w.now))
        raise RuntimeError("rollback")
    assert w.session() == old


def test_two_devices_a_stale_move_is_409_and_writes_nothing(w):
    phone = w.start("study-number")
    other = dict(phone)  # the second device loaded the same screen
    phone = ok(w.move(phone, "pick", qid="enb-1", letter="B"))
    before = w.stored()
    r = w.move(other, "pick", qid="enb-1", letter="C")
    assert r.status_code == 409
    assert r.json()["current"] == {"sid": phone["sid"], "version": phone["seen"]}
    assert w.stored() == before
    assert ok(w.move(phone, "go", to=1))["position"] == "2 / 4"


def test_a_move_for_another_session_is_409(w):
    s = w.start("study-number")
    r = w.post(f"/exams/{CODE}/sessions/s-other/go", {"seen": s["seen"], "to": 1})
    assert r.status_code == 409 and r.json()["current"]["sid"] == s["sid"]


def test_after_the_deadline_a_move_is_422_and_the_exam_is_finished_as_of_the_deadline(
    w,
):
    s = w.start("exam", count=3, minutes=1)
    assert s["seconds_left"] == 60 and s["time_left"] == "1:00 left"
    assert s["deadline_at"] == "2026-01-02T09:01:00Z"
    w.now += timedelta(seconds=30)
    assert w.session()["seconds_left"] == 30
    w.now += timedelta(minutes=5)
    q = s["question"]
    body = (
        {"item": [0, 0]} if q["interactive"] else {"letter": q["choices"][0]["letter"]}
    )
    r = w.move(s, "pick", qid=q["id"], **body)
    assert r.status_code == 422 and r.json() == {"error": "This session has finished."}
    assert not w.db.all("SELECT 1 FROM answers")  # the late pick was not recorded
    res = w.db.all("SELECT seconds FROM results")
    assert [r["seconds"] for r in res] == [60]
    assert w.session()["state"] == "finished"


def test_a_finished_session_refuses_moves(w):
    s = w.start("study-number")
    s = ok(w.move(s, "finish"))
    assert s["state"] == "finished"
    r = w.move(s, "go", to=0)
    assert r.status_code == 422
    r = w.move(s, "pick", qid="enb-1", letter="A")
    assert r.status_code == 422


def test_bad_choices_and_items_are_422_and_write_nothing(w):
    s = w.start("study-number")
    before = w.stored()
    for body in (
        {"qid": "enb-1", "letter": "Z"},
        {"qid": "enb-1", "item": [0, 0]},
        {"qid": "enb-2", "letter": "A"},  # not the question the session is on
        {"qid": "enb-1", "letter": "A", "item": [0, 0]},
        {"qid": "enb-1"},
    ):
        r = w.move(s, "pick", **body)
        assert r.status_code == 422, body
        assert set(r.json()) == {"error"}
    assert w.move(s, "go", to=99).status_code == 422
    assert w.move(s, "mark", qid="enb-1").status_code == 422  # not an exam
    s = ok(w.move(s, "go", to=3))  # the hotspot
    assert w.move(s, "pick", qid="enb-4", item=[2, 0]).status_code == 422
    assert w.move(s, "pick", qid="enb-4", item=[0, 5]).status_code == 422
    r = w.post(
        f"/exams/{CODE}/sessions/{s['sid']}/pick",
        {"seen": s["seen"], "qid": "enb-4", "item": [0]},
    )
    assert r.status_code == 422 and set(r.json()) == {"error"}
    after = w.stored()
    after["sessions"] = before["sessions"] = (
        []
    )  # the go moved the position, nothing else
    assert after == before


def test_starting_over_an_open_session_needs_its_id(w):
    s = w.start("study-number")
    r = w.post(f"/exams/{CODE}/sessions", {"start": "srs"})
    assert r.status_code == 409 and r.json()["current"]["sid"] == s["sid"]
    assert w.session()["sid"] == s["sid"]
    new = w.start("srs", seen=s["sid"])
    assert new["sid"] != s["sid"] and new["mode"] == "Spaced repetition"


def test_start_refuses_what_the_form_cannot_send(w):
    for body in (
        {"start": "nonsense"},
        {"start": "exam", "count": 0},
        {"start": "exam", "minutes": 20000},
        {"start": "exam", "topic": "Topic 9, Nowhere"},
        {"start": "weak"},  # nothing weak yet: no questions match
    ):
        r = w.post(f"/exams/{CODE}/sessions", body)
        assert r.status_code == 422, body
    assert (
        w.post(f"/exams/{CODE}/sessions", {"start": "exam", "extra": 1}).status_code
        == 422
    )
    assert not w.db.all("SELECT 1 FROM sessions WHERE data IS NOT NULL")


def test_no_session_and_unknowns_are_404_with_the_error_shape(w):
    assert w.get(f"/exams/{CODE}/session").json() == {
        "error": "No session is in progress."
    }
    for path in (
        "/exams/zz-999",
        f"/exams/{CODE}/questions/nope",
        f"/exams/{CODE}/review/enb-1",
        "/nope",
    ):
        r = w.get(path)
        assert r.status_code == 404 and set(r.json()) == {"error"}, path


def test_a_phone_registers_and_is_forgotten(w):
    token = "ab12" * 16
    path = f"{V1}/devices/{token.upper()}"
    r = w.put(path[len(V1) :], {"environment": "production"})
    assert r.status_code == 204 and not r.content, r.text
    rows = [tuple(r) for r in w.db.all("SELECT token, environment FROM fk_devices")]
    assert rows == [(token, "production")]
    assert w.put(path[len(V1) :], {"environment": "production"}).status_code == 204
    assert len(w.db.all("SELECT 1 FROM fk_devices")) == 1
    assert w.client.delete(path).status_code == 204
    assert not w.db.all("SELECT 1 FROM fk_devices")
    assert w.client.delete(path).status_code == 204  # forgetting twice changes nothing
    # a browser on another site cannot register or forget a phone
    foreign = {"origin": "https://other.example"}
    assert w.client.put(path, json={}, headers=foreign).status_code == 403
    assert w.client.delete(path, headers=foreign).status_code == 403


@pytest.mark.parametrize("token", ["nope", "ab" * 31, "zz" * 32])
def test_a_bad_device_token_is_400_with_the_error_shape(w, token):
    for r in (
        w.put(f"/devices/{token}", {"environment": "production"}),
        w.client.delete(f"{V1}/devices/{token}"),
    ):
        assert r.status_code == 400 and set(r.json()) == {"error"}, r.text
    r = w.put(f"/devices/{'ab' * 32}", {"environment": "moon"})
    assert r.status_code == 400 and set(r.json()) == {"error"}
    assert not w.db.all("SELECT name FROM sqlite_master WHERE name = 'fk_devices'") or (
        not w.db.all("SELECT 1 FROM fk_devices")
    )


def test_no_notification_has_been_sent(w):
    assert ok(w.get("/notifications")) == {
        "items": [],
        "page": 1,
        "pages": 1,
        "per_page": 50,
        "total": 0,
    }
    assert w.get("/notifications", page="0").status_code == 400


@pytest.mark.parametrize("page", ["0", "x", "-1"])
def test_a_bad_page_is_400(w, page):
    assert w.get("/exams", page=page).status_code == 400
    assert w.get("/runs", page=page).status_code == 400


def test_a_bad_filter_is_400_and_a_filter_narrows(w):
    assert w.get(f"/exams/{CODE}/questions", filter="nope").status_code == 400
    got = ok(w.get(f"/exams/{CODE}/questions", filter="disputed"))
    assert [r["id"] for r in got["items"]] == ["enb-2"] and got[
        "shown"
    ] == "1 of 5 shown"


def test_reset_needs_the_mark_it_was_shown(w):
    s = w.start("study-number")
    ok(w.move(s, "pick", qid="enb-1", letter="B"))
    mark = ok(w.get(f"/exams/{CODE}"))["reset"]["seen"]
    s = ok(w.move(w.session(), "go", to=1))  # another device answers one more
    s = ok(w.move(s, "pick", qid="enb-2", letter="A"))
    s = ok(w.move(s, "pick", qid="enb-2", letter="C"))
    ok(w.move(s, "show", qid="enb-2"))
    before = w.stored()
    r = w.post(f"/exams/{CODE}/reset", {"seen": mark})
    assert r.status_code == 409 and r.json()["error"].startswith(
        "Your progress changed"
    )
    assert w.stored() == before
    exam = ok(w.post(f"/exams/{CODE}/reset", {"seen": r.json()["current"]}))
    assert exam["in_progress"] is None and not w.db.all("SELECT 1 FROM answers")


def test_review_is_bound_to_the_transcription_it_showed(w):
    item = ok(w.get(f"/exams/{CODE}/review/enb-5"))
    assert (
        w.post(
            f"/exams/{CODE}/review/enb-5",
            {"seen": "0" * 16, "action": "accept", "items": [0]},
        ).status_code
        == 409
    )
    assert (
        w.post(
            f"/exams/{CODE}/review/enb-5",
            {"seen": item["seen"], "action": "accept", "items": [5]},
        ).status_code
        == 422
    )
    assert (
        w.post(
            f"/exams/{CODE}/review/enb-5",
            {"seen": item["seen"], "action": "accept", "items": []},
        ).status_code
        == 422
    )
    assert not w.db.all("SELECT 1 FROM reviews")
    queue = ok(
        w.post(
            f"/exams/{CODE}/review/enb-5",
            {"seen": item["seen"], "action": "accept", "items": [0]},
        )
    )
    assert (
        queue["items"] == []
        and w.db.all("SELECT status FROM reviews")[0]["status"] == "reviewed"
    )
    r = w.post(
        f"/exams/{CODE}/review/enb-5", {"seen": item["seen"], "action": "reject"}
    )
    assert r.status_code == 422  # no longer waits


def test_the_synopsis_is_on_the_web_page_as_text(w):
    page = w.client.get(f"/x/{CODE}/q/enb-1").text
    assert "What people say" in page
    assert "One picks C &lt;unexplained&gt;." in page
    assert "What people say" not in w.client.get(f"/x/{CODE}/q/enb-2").text


def test_note_override_and_flag(w):
    q = ok(
        w.put(
            f"/exams/{CODE}/questions/enb-1/note",
            {"seen": "", "text": "Remember 10/8."},
        )
    )
    assert q["reveal"]["note"] == "Remember 10/8."
    r = w.put(
        f"/exams/{CODE}/questions/enb-1/note", {"seen": "", "text": "Something else"}
    )
    assert r.status_code == 409 and r.json()["current"] == "Remember 10/8."
    q = ok(
        w.put(f"/exams/{CODE}/questions/enb-1/override", {"seen": None, "answer": "c"})
    )
    assert q["reveal"]["override"] == "C" and q["basis"] == "Your override"
    assert (
        w.put(
            f"/exams/{CODE}/questions/enb-1/override", {"seen": None, "answer": "D"}
        ).status_code
        == 409
    )
    assert (
        w.put(
            f"/exams/{CODE}/questions/enb-1/override", {"seen": "C", "answer": "12"}
        ).status_code
        == 422
    )
    assert (
        w.put(
            f"/exams/{CODE}/questions/enb-4/override", {"seen": None, "answer": "A"}
        ).status_code
        == 422
    )
    q = ok(w.put(f"/exams/{CODE}/questions/enb-1/flag", {"flagged": True}))
    assert q["flagged"] == "Flagged"
    assert (
        ok(w.put(f"/exams/{CODE}/questions/enb-1/flag", {"flagged": True}))["flagged"]
        == "Flagged"
    )


def test_a_cross_site_write_is_refused_and_another_host_is_not_answered(w):
    r = w.client.post(
        f"{V1}/exams/{CODE}/sessions",
        json={"start": "study"},
        headers={"sec-fetch-site": "cross-site"},
    )
    assert r.status_code == 403 and set(r.json()) == {"error"}
    assert (
        w.client.get(f"{V1}/status", headers={"host": "elsewhere.example"}).status_code
        == 400
    )
    assert not w.db.all("SELECT 1 FROM sessions WHERE data IS NOT NULL")
    device = f"{V1}/devices/{'ab12' * 16}"
    assert w.client.put(device, json={"environment": "production"}).status_code == 204
    for r in (
        w.client.put(
            f"{V1}/devices/{'cd34' * 16}",
            json={"environment": "production"},
            headers={"sec-fetch-site": "cross-site"},
        ),
        w.client.delete(device, headers={"origin": "https://other.example"}),
    ):
        assert r.status_code == 403 and set(r.json()) == {"error"}
    assert [r["token"] for r in w.db.all("SELECT token FROM fk_devices")] == [
        "ab12" * 16
    ]


def test_no_answer_holds_the_upload_key(w):
    s = w.start("exam")
    for path in ("/status", "/exams", f"/exams/{CODE}", f"/exams/{CODE}/session"):
        assert KEY not in w.get(path).text
    assert KEY not in json.dumps(s)


def test_the_player_page_shares_the_version_and_refuses_an_older_copy(w):
    s = w.start("study-number")
    page = w.client.get(f"/x/{CODE}/play")
    assert f'name="seen" value="{s["seen"]}"' in page.text
    ok(w.move(s, "go", to=2))  # the phone moved on

    def form(path, **data):
        return w.client.post(
            path,
            content=urlencode(data),
            headers={
                "content-type": "application/x-www-form-urlencoded",
                "origin": HOME,
            },
            follow_redirects=False,
        )

    before = w.stored()
    r = form(
        f"/x/{CODE}/play/pick", sid=s["sid"], seen=s["seen"], qid="enb-3", pick="A"
    )
    assert r.status_code == 303 and w.stored() == before
    now = w.session()
    form(f"/x/{CODE}/play/pick", sid=s["sid"], seen=now["seen"], qid="enb-3", pick="A")
    assert w.session()["question"]["revealed"] is True


def test_pages_and_phone_use_the_same_words(w):
    s = w.start("exam", count=3)
    page = w.client.get(f"/x/{CODE}/play").text
    for text in (
        s["position"],
        s["time_left"],
        s["actions"]["mark"],
        s["actions"]["end_exam"],
    ):
        assert text in page
    exam = ok(w.get(f"/exams/{CODE}"))
    page = w.client.get(f"/x/{CODE}").text
    assert exam["in_progress"]["text"] in page and exam["to_review_text"] in page
    assert all(b["label"] in page for m in exam["start"]["modes"] for b in m["buttons"])
    assert play.MODE_NAME["exam"] == s["mode"]


def test_lists_send_their_titles_counts_and_empty_states(w):
    exams = ok(w.get("/exams"))
    assert exams["title"] == "Exams" and exams["titles"]["settings"] == "Settings"
    assert exams["count_text"] == "1 exam" and exams["empty"] is None
    assert exams["items"][0]["code_label"] == "ENB-101"
    qs = ok(w.get(f"/exams/{CODE}/questions"))
    assert (
        qs["title"] == "Questions" and qs["search_prompt"] == "Search text, or #number"
    )
    assert qs["filter_label"] == "Filter"
    assert [c["key"] for c in qs["filter_choices"]] == qs["filters"]
    assert {"key": "unseen", "label": "Unseen"} in qs["filter_choices"]
    assert qs["count_text"] == "5 questions" and qs["empty"] is None
    row = qs["items"][1]
    assert row["short_label"] == "Q2" and row["last_try_tone"] == "plain"
    assert {"key": "disputed", "label": "Disputed", "tone": "warn"} in row[
        "mark_badges"
    ]
    none = ok(w.get(f"/exams/{CODE}/questions", q="nothing like this"))
    assert (
        none["empty"] == "No question matches." and none["count_text"] == "0 questions"
    )
    queue = ok(w.get(f"/exams/{CODE}/review"))
    assert queue["title"] == "Review transcriptions" and queue["lead"].startswith(
        "A hotspot"
    )
    assert queue["empty"] is None and queue["items"][0]["short_label"] == "Q5"


def test_the_exam_page_sends_its_headings_tones_and_empty_states(w):
    exam = ok(w.get(f"/exams/{CODE}"))
    assert exam["headings"] == {
        "practise": "Practise",
        "by_topic": "By topic",
        "history": "Exam history",
        "start_over": "Start over",
    }
    assert exam["browse_label"] == "Browse and search all questions"
    assert exam["topics_empty"] is None
    assert exam["history_empty"].startswith("No exams taken yet.")
    assert {t["seen_label"] for t in exam["topics"]} == {"Seen"}
    assert {t["tone"] for t in exam["topics"]} == {"plain"}
    s = w.start("exam", count=3, minutes=20)
    assert ok(w.get(f"/exams/{CODE}"))["in_progress"]["text"].startswith(
        "An exam session is in progress"
    )
    r = ok(w.move(s, "finish"))["results"]
    assert r["pass_text"] == "Failed · pass mark 70%" and r["tone"] == "bad"
    assert {x["tone"] for x in r["rows"]} == {"bad"} and r["rows"][0]["short_label"]
    exam = ok(w.get(f"/exams/{CODE}"))
    assert exam["history_empty"] is None and exam["history"][0]["tone"] == "bad"
    assert {t["tone"] for t in exam["topics"] if t["passed"] is not None} <= {
        "ok",
        "bad",
    }


def test_the_player_sends_its_labels_and_right_wrong_words(w):
    s = w.start("exam", count=3)
    assert s["navigator_close"] == "Close"
    assert s["navigator"][0]["label"] == "Question 1"
    assert s["question"]["short_label"] == f"Q{s['question']['number']}"
    q = s["question"]
    parts = q["choices"] + [
        x
        for it in (q["interactive"] or {}).get("items", [])
        for x in [it, *it["options"]]
    ]
    assert parts and {x["result"] for x in parts} == {None}  # an exam reveals nothing
    ok(w.move(s, "finish"))
    ok(w.move(w.session(), "done"))
    s = ok(w.move(w.start("study-number"), "pick", qid="enb-1", letter="A"))
    got = {c["letter"]: (c["result"], c["tone"]) for c in s["question"]["choices"]}
    assert got == {
        "A": ("Wrong", "bad"),
        "B": ("Right", "ok"),
        "C": (None, None),
        "D": (None, None),
    }
    assert s["question"]["outcome"]["tone"] == "bad" and s["navigator_close"] is None


def test_review_sends_its_instruction_badges_and_image_label(w):
    item = ok(w.get(f"/exams/{CODE}/review/enb-5"))
    assert item["short_label"] == "Q5" and item["instruction"].startswith("Check each")
    assert item["suggested_image_label"] == "ExamTopics answer image"
    it = item["items"][0]
    assert it["docs_differ_text"] == "docs differ from ExamTopics"
    assert [o["badges"] for o in it["options"]] == [
        [{"label": "docs", "tone": "ok"}],
        [{"label": "ExamTopics", "tone": "plain"}],
    ]
    q = ok(w.get(f"/exams/{CODE}/questions/enb-1"))
    assert q["short_label"] == "Q1" and q["after"]["short_label"] == "Q2"


def test_the_new_words_are_the_pages_own(w):
    page = w.client.get(f"/x/{CODE}").text
    exam = ok(w.get(f"/exams/{CODE}"))
    assert all(f"<h2>{h}</h2>" in page for h in exam["headings"].values())
    assert exam["history_empty"] in page and exam["browse_label"] in page
    qs = ok(w.get(f"/exams/{CODE}/questions"))
    page = w.client.get(f"/x/{CODE}/browse").text
    assert all(c["label"] in page for c in qs["filter_choices"])
    assert qs["search_prompt"] in page
    page = w.client.get(f"/x/{CODE}/review").text
    assert ok(w.get(f"/exams/{CODE}/review"))["lead"] in page
    s = w.start("exam", count=3)
    assert s["navigator"][0]["label"] in w.client.get(f"/x/{CODE}/play").text


def test_result_names_the_pass_mark():
    assert words.pass_at(True, 70) == "Passed · pass mark 70%"
    assert words.pass_at(False, 70) == "Failed · pass mark 70%"
