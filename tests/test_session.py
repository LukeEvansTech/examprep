# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order,line-too-long
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""Playing a session through the Python routes stores what the TypeScript stores.

``tests/session-oracle.json`` was written by ``tests/py/gen-session-oracle.mjs`` (removed with the TypeScript app, last
present at 4a74fb1): the TypeScript
server code and grading logic play sessions over a copy of ``tests/fixture.sqlite``, and after
every step the file's ``sessions.data``, ``answers``, ``srs`` (card JSON text), ``results``,
``flags``, ``notes`` and ``overrides`` are recorded. Each step is replayed here through the routes,
on a copy of the same fixture with the same clock, dice and session ids, and the same rows must
result. The fixture is synthetic: no real exam content.

Deviations from the TypeScript, each with its test below:

* a session past its deadline is finished as of the deadline, whoever looks next (the TypeScript
  finished it when its browser timer fired);
* a repeated grade of the same session and question does not move the card again;
* a reset is asked for and confirmed as two posts, as the browser does it; its row count is
  worked out here from the rows that went.
"""

import json
import math
import os
import random
import re
import shutil
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode

import pytest
from examprep import play, rules, store, words
from examprep.config import Settings
from examprep.web import create_app
from fastapi.testclient import TestClient

HERE = Path(__file__).parent
ORACLE = json.loads((HERE / "session-oracle.json").read_text(encoding="utf-8"))
SESSIONS = ORACLE["sessions"]
CODE = "xx-100"
HOME = "http://localhost"
SHARED_SCRIPT = re.compile(r'<script defer src="/design/app\.js\?v=[^"]*"></script>')


def own(page: str) -> str:
    """The page without the shared design script, the one script every page loads."""
    return SHARED_SCRIPT.sub("", page)


def when(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


class Dice(random.Random):
    """The TypeScript's ``Math.random`` values, handed out in the order it drew them."""

    def __init__(self, values):
        super().__init__()
        self.values, self.used = list(values), 0

    def shuffle(self, x):  # the Fisher-Yates of logic.ts
        xs = x
        for i in range(len(xs) - 1, 0, -1):
            j = math.floor(self.values[self.used] * (i + 1))
            self.used += 1
            xs[i], xs[j] = xs[j], xs[i]


class World:
    """An app over a copy of the fixture, with a clock, dice and session ids the test sets."""

    def __init__(self, path: Path, dice=(0.5,) * 60):
        shutil.copy(HERE / "fixture.sqlite", path)
        self.path, self.now, self.next_id = path, when("2026-11-02T09:00:00Z"), ["s-1"]
        self.dice = Dice(dice)
        with pytest.MonkeyPatch.context() as mp:
            for name in [k for k in os.environ if k.startswith("EXAMPREP_")]:
                mp.delenv(name)
            mp.setenv("EXAMPREP_DB", str(path))
            mp.setenv("EXAMPREP_TZ", "Europe/London")
            self.app = create_app(
                Settings.load(),
                clock=lambda: self.now,
                rng=self.dice,
                new_id=lambda: self.next_id[0],
            )
        self.db = self.app.state.db
        self.client = TestClient(self.app, base_url=HOME, headers={"origin": HOME})

    def post(self, path: str, **data):
        """A form post as a browser sends it, even with no fields. A player form carries the id of
        the session it was drawn for; unless the test says otherwise that is the open one.
        """
        if path.endswith("/start") and data.get("confirmed") and "expect" not in data:
            data["expect"] = self.open_session_id()
        if "/play/" in path and "sid" not in data:
            row = self.db.one(
                "SELECT data FROM sessions WHERE user_id = 1 AND exam = ?", CODE
            )
            if row and row["data"]:
                data["sid"] = json.loads(row["data"]).get("id", "")
        return self.client.post(
            path,
            content=urlencode(data),
            headers={"content-type": "application/x-www-form-urlencoded"},
            follow_redirects=False,
        )

    def open_session_id(self) -> str:
        row = self.db.one(
            "SELECT data FROM sessions WHERE user_id = 1 AND exam = ?", CODE
        )
        return json.loads(row["data"]).get("id", "") if row and row["data"] else ""

    def at(self, text: str):
        self.now = when(text)

    def snapshot(self):
        st = store.state(self.db, 1, CODE)
        srs = self.db.all(
            "SELECT question_id AS questionId, card, due, at FROM srs"
            " WHERE user_id = 1 AND exam = ? ORDER BY question_id",
            CODE,
        )

        def by_q(r):
            return r["questionId"]

        return {
            "session": st["session"],
            "answers": sorted(st["answers"], key=lambda r: r["id"]),
            "srs": [dict(r) for r in srs],
            "results": sorted(st["results"], key=lambda r: r["id"]),
            "flags": sorted(st["flags"], key=by_q),
            "notes": sorted(st["notes"], key=by_q),
            "overrides": sorted(st["overrides"], key=by_q),
        }

    def current(self):
        s = store.state(self.db, 1, CODE)["session"]["data"]
        return s["ids"][s["index"]]


def replay(w: World, step: dict):  # pylint: disable=too-many-return-statements
    """Do what the step did, through the routes. Returns the response."""
    w.at(step.get("lookedAt") or step["now"])
    op, p = step["op"], f"/x/{CODE}"
    if op == "start":
        w.next_id[0] = step["id"]
        return w.post(
            f"{p}/start",
            start=step["start"],
            count=step["count"],
            minutes=step["minutes"],
            topic=step["topic"],
            confirmed="1",  # the TypeScript asked first; the answer was yes
        )
    if op == "pick":
        extra = {"pick": step["letter"]} if "letter" in step else {}
        if "item" in step:
            extra = {"opt": f"{step['item']}.{step['option']}"}
        return w.post(f"{p}/play/pick", qid=step["qid"], **extra)
    if op in ("show", "mark"):
        return w.post(f"{p}/play/{op}", qid=step["qid"])
    if op == "go":
        return w.post(f"{p}/play/go", to=step["to"])
    if op == "finish":
        return w.post(f"{p}/play/finish", confirmed="1")
    if op == "done":
        return w.post(f"{p}/play/done")
    if op == "expire":
        if step["via"] == "get":
            return w.client.get(f"{p}/play", follow_redirects=False)
        # a late tap on an answer: the exam is over, so it is not taken
        return w.post(f"{p}/play/pick", qid=w.current(), pick="A", opt="0.0")
    if op in ("flag", "note", "override"):
        body = {"text": step["text"]} if op == "note" else {}
        if op == "override":
            body = {"answer": step["text"]}
        return w.post(f"{p}/q/{step['qid']}/{op}", **body)
    assert op == "reset", op
    gone = w.snapshot()
    deleted = sum(len(gone[k]) for k in ("answers", "srs", "flags", "results")) + 1
    asked = w.post(f"{p}/reset")
    mark = dict(re.findall(r'name="(mark)" value="([0-9a-f]+)"', asked.text))["mark"]
    done = w.post(f"{p}/reset", confirmed="1", mark=mark)
    assert done.status_code == 303 and deleted == step["deleted"]
    return None


@pytest.fixture(scope="module")
def played(tmp_path_factory):
    """The whole oracle played once; each step's snapshot is kept for the tests."""
    w = World(tmp_path_factory.mktemp("session") / "examprep.db", SESSIONS["dice"])
    out = []
    for step in SESSIONS["steps"]:
        r = replay(w, step)
        if r is not None:
            assert r.status_code in (200, 303), (
                step["op"],
                r.status_code,
                r.text[:300],
            )
            if step["op"] != "expire":
                assert r.status_code == 303, (step["op"], r.text[:300])
        out.append((w.snapshot(), w))
    return out


def test_every_step_stores_what_the_typescript_stored(played):
    for i, (step, (got, _)) in enumerate(zip(SESSIONS["steps"], played)):
        assert got == step["after"], (i, step["op"])


def test_the_dice_were_used_as_the_typescript_used_them(played):
    dice = played[-1][1].dice
    assert dice.used == len(SESSIONS["dice"]) > 0


def test_a_session_the_typescript_wrote_resumes_here(tmp_path):
    # the fixture holds a weak-spots session the TypeScript saved, on question 2 of 3
    w = World(tmp_path / "r.db")
    page = w.client.get(f"/x/{CODE}/play").text
    assert "Weak spots" in page and "2 / 3" in page and "Q4" in page
    assert w.client.get(f"/x/{CODE}").text.count("/x/xx-100/play") == 1


def _results_text(w: World) -> str:
    page = w.client.get(f"/x/{CODE}/play").text
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))


def test_results_figures_equal_the_typescript(tmp_path):
    w = World(tmp_path / "res.db", SESSIONS["dice"])
    seen = 0
    for step in SESSIONS["steps"]:
        replay(w, step)
        if "results" not in step:
            continue
        r, seen = step["results"], seen + 1
        text = _results_text(w)
        assert re.search(rf"{r['right']} / {r['total']} \(\s*{r['pct']}%\s*\)", text)
        if store.state(w.db, 1, CODE)["session"]["data"]["mode"] == "exam":
            assert (
                "Passed · pass mark 70%" if r["pass"] else "Failed · pass mark 70%"
            ) in text
        nums = {q["id"]: q["number"] for q in store.bank(w.db, CODE)["questions"]}
        rows = re.findall(
            r"<tr>\s*<td><a [^>]*>.*?Q(\d+).*?</td>\s*<td[^>]*>.*?(Right|Wrong).*?</td>",
            w.client.get(f"/x/{CODE}/play").text,
            re.DOTALL,
        )
        assert rows == [
            (str(nums[x["id"]]), "Right" if x["ok"] else "Wrong") for x in r["rows"]
        ]
    assert seen == 4  # the weak-spots session, one exam, and two that ran out of time


# --- idempotence ---


def study_world(tmp_path, name="s.db") -> World:
    """A study session over every playable question, in order, opened on question 1."""
    w = World(tmp_path / name)
    w.next_id[0] = "idem-1"
    assert (
        w.post(f"/x/{CODE}/start", start="study-number", confirmed="1").status_code
        == 303
    )
    return w


def answers(w: World, session: str) -> list[sqlite3.Row]:
    return w.db.all("SELECT * FROM answers WHERE id LIKE ?", f"{session}:%")


def test_a_double_post_of_the_same_pick_writes_one_answer_row(tmp_path):
    w = study_world(tmp_path)
    qid = w.current()
    first = w.post(f"/x/{CODE}/play/pick", qid=qid, pick="A")
    cards = w.db.all("SELECT card FROM srs WHERE question_id = ?", qid)
    second = w.post(f"/x/{CODE}/play/pick", qid=qid, pick="A")
    assert first.status_code == second.status_code == 303
    assert [r["id"] for r in answers(w, "idem-1")] == [f"idem-1:{qid}"]
    assert [
        r["card"] for r in w.db.all("SELECT card FROM srs WHERE question_id = ?", qid)
    ] == [r["card"] for r in cards]


def test_two_taps_at_once_are_both_kept(tmp_path, monkeypatch):
    w = exam_world(tmp_path, minutes=30)
    qid = w.current()
    # Hold each request after it has read its state until the other has too, so that without a
    # write lock around read-and-write both would start from the same session and the second save
    # would wipe out the first. With the lock the second cannot read until the first is done, the
    # wait times out, and it starts from the saved result.
    gate, real = threading.Barrier(2), store.state

    def read_then_wait(rd, user_id, exam):
        st = real(rd, user_id, exam)
        try:
            gate.wait(timeout=0.5)
        except threading.BrokenBarrierError:
            pass
        return st

    monkeypatch.setattr(store, "state", read_then_wait)
    out = []

    def tap(path, **data):
        c = TestClient(w.app, base_url=HOME, headers={"origin": HOME})
        out.append(
            c.post(
                f"/x/{CODE}/play/{path}",
                data={"qid": qid, "sid": "dl-1", **data},
                follow_redirects=False,
            ).status_code
        )

    taps = [
        threading.Thread(target=tap, args=("pick",), kwargs={"pick": "A"}),
        threading.Thread(target=tap, args=("mark",)),
    ]
    for t in taps:
        t.start()
    for t in taps:
        t.join()
    monkeypatch.undo()
    assert out == [303, 303]
    data = store.state(w.db, 1, CODE)["session"]["data"]
    assert data["given"] == {qid: "A"} and data["marked"] == [qid]


def test_a_second_grade_of_the_same_session_and_question_leaves_the_card_alone(
    tmp_path,
):
    w = study_world(tmp_path)
    qid = w.current()
    w.post(f"/x/{CODE}/play/pick", qid=qid, pick="A")
    before = w.db.one("SELECT card, at FROM srs WHERE question_id = ?", qid)
    with w.db.tx() as c:
        c.execute("BEGIN IMMEDIATE")
        rd = store.Conn(c)
        ctx = play.Ctx(
            c,
            1,
            CODE,
            store.bank(rd, CODE),
            store.state(rd, 1, CODE),
            when("2026-11-03T09:00:00Z"),
        )
        s = play.saved(ctx)
        play.grade(ctx, s, [qid], ctx.now)
    assert tuple(
        w.db.one("SELECT card, at FROM srs WHERE question_id = ?", qid)
    ) == tuple(before)


# --- the deadline is the server's ---


def exam_world(tmp_path, minutes=5):
    w = World(tmp_path / "e.db", [0.1] * 20)
    w.next_id[0] = "dl-1"
    w.at("2026-11-02T10:00:00Z")
    assert (
        w.post(
            f"/x/{CODE}/start", start="exam", count=3, minutes=minutes, confirmed="1"
        ).status_code
        == 303
    )
    return w


def test_an_exam_is_finished_at_its_deadline_and_not_a_moment_before(tmp_path):
    w = exam_world(tmp_path)
    qid = w.current()
    w.at("2026-11-02T10:01:00Z")
    w.post(f"/x/{CODE}/play/pick", qid=qid, pick="A")
    w.at("2026-11-02T10:04:59.999Z")
    page = w.client.get(f"/x/{CODE}/play").text
    assert "0:00 left" in page  # a millisecond to go: still playing
    assert not store.state(w.db, 1, CODE)["session"]["data"].get("finished")
    assert w.db.one("SELECT 1 FROM results WHERE id = 'dl-1'") is None
    w.at("2026-11-02T10:05:00Z")
    assert "finished" in w.client.get(f"/x/{CODE}/play").text
    result = next(r for r in store.state(w.db, 1, CODE)["results"] if r["id"] == "dl-1")
    assert (result["at"], result["seconds"]) == ("2026-11-02T10:05:00.000Z", 300)


def test_a_tap_after_the_deadline_is_not_taken(tmp_path):
    w = exam_world(tmp_path)
    qid = w.current()
    w.at("2026-11-02T10:30:00Z")
    w.post(f"/x/{CODE}/play/pick", qid=qid, pick="A")
    data = store.state(w.db, 1, CODE)["session"]["data"]
    assert data["finished"] is True and data["given"] == {}
    assert answers(w, "dl-1") == []  # nothing was answered, so nothing is logged
    assert (
        w.db.one("SELECT correct, total FROM results WHERE id = 'dl-1'")["total"] == 3
    )


def test_the_time_left_is_the_servers(tmp_path):
    w = exam_world(tmp_path, minutes=30)
    w.at("2026-11-02T10:10:30Z")
    assert "19:30 left" in w.client.get(f"/x/{CODE}/play").text


# --- the pages and the forms ---


def test_the_exam_page_offers_every_way_to_start_and_resumes(tmp_path):
    w = World(tmp_path / "p.db")
    page = w.client.get(f"/x/{CODE}").text
    for value in ("exam", "study", "study-number", "srs", "weak"):
        assert f'name="start" value="{value}"' in page
    assert (
        f'action="/x/{CODE}/start"' in page
        and 'name="count"' in page
        and 'name="minutes"' in page
    )
    assert "<script" not in own(page) and "htmx" not in page and "cdn" not in page


def test_starting_over_an_open_session_asks_first(tmp_path):
    w = World(tmp_path / "c.db")  # the fixture's weak-spots session is open
    r = w.client.post(f"/x/{CODE}/start", data={"start": "study"})
    assert (
        r.status_code == 200
        and "Abandon" in r.text
        and 'name="confirmed" value="1"' in r.text
    )
    assert (
        store.state(w.db, 1, CODE)["session"]["data"]["mode"] == "weak"
    )  # nothing changed
    w.next_id[0] = "n-1"
    assert w.post(f"/x/{CODE}/start", start="study", confirmed="1").status_code == 303
    assert store.state(w.db, 1, CODE)["session"]["data"]["id"] == "n-1"


def test_nothing_to_play_says_so(tmp_path):
    w = World(tmp_path / "n.db")
    with w.db.tx() as c:
        c.execute("UPDATE flags SET flagged = 0")
        c.execute("DELETE FROM answers")
        c.execute("DELETE FROM sessions")
    r = w.post(f"/x/{CODE}/start", start="weak")
    assert r.status_code == 422 and "No questions match" in r.text


def test_a_stored_session_that_is_not_one_is_not_resumed(tmp_path):
    w = World(tmp_path / "m.db")
    with w.db.tx() as c:
        c.execute("UPDATE sessions SET data = '{\"index\": 4}'")
    assert w.client.get(f"/x/{CODE}/play", follow_redirects=False).status_code == 303
    assert "in progress" not in w.client.get(f"/x/{CODE}").text
    assert w.post(f"/x/{CODE}/play/pick", qid="101", pick="A").status_code == 303


def test_taps_the_page_could_not_have_sent_change_nothing(tmp_path):
    w = study_world(tmp_path)
    qid = w.current()
    before = w.snapshot()
    w.post(f"/x/{CODE}/play/pick", qid="not-this-one", pick="A")  # a stale page
    w.post(f"/x/{CODE}/play/pick", qid=qid, pick="Z")  # not a choice
    w.post(f"/x/{CODE}/play/pick", qid=qid, opt="0.0")  # not an item
    w.post(f"/x/{CODE}/play/pick", qid=qid)  # nothing chosen
    w.post(f"/x/{CODE}/play/mark", qid=qid)  # exam only
    assert w.snapshot() == before


def test_flag_note_override_checks(tmp_path):
    w = World(tmp_path / "f.db")
    assert w.post(f"/x/{CODE}/q/nope/flag").status_code == 404
    assert (
        w.post(f"/x/{CODE}/q/106/override", answer="A").status_code == 400
    )  # a hotspot
    r = w.post(f"/x/{CODE}/q/101/note", text="a\r\nb", back="//evil.example/x")
    assert (
        r.headers["location"] == f"/x/{CODE}/q/101"
    )  # not an address a form can choose
    notes = {n["questionId"]: n["text"] for n in store.state(w.db, 1, CODE)["notes"]}
    assert notes["101"] == "a\nb"  # the browser's CRLF is one newline
    ok = w.post(f"/x/{CODE}/q/101/note", text="x", back=f"/x/{CODE}/play")
    assert ok.headers["location"] == f"/x/{CODE}/play"
    assert w.post(f"/x/{CODE}/q/101/note", text="x").status_code == 303


def test_a_form_post_is_required_and_bounded(tmp_path):
    w = World(tmp_path / "b.db")
    assert w.client.post(f"/x/{CODE}/play/go", json={"to": 1}).status_code == 415
    big = w.client.post(
        f"/x/{CODE}/q/101/note",
        content=b"text=" + b"x" * 70000,
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert big.status_code == 413


# --- who may post ---


def test_a_post_from_another_site_is_refused_and_changes_nothing(tmp_path):
    w = study_world(tmp_path)
    qid = w.current()
    before = w.snapshot()
    url = f"/x/{CODE}/play/pick"
    data = {"qid": qid, "pick": "A"}
    cross = w.client.post(url, data=data, headers={"origin": "https://evil.example"})
    site = w.client.post(url, data=data, headers={"sec-fetch-site": "cross-site"})
    same_site = w.client.post(
        url, data=data, headers={"origin": "", "sec-fetch-site": "same-site"}
    )
    null_origin = w.client.post(url, data=data, headers={"origin": "null"})
    assert [cross.status_code, site.status_code, null_origin.status_code] == [
        403,
        403,
        403,
    ]
    assert same_site.status_code in (200, 403)
    assert w.snapshot() == before
    # the same post from our own origin, and from a tool that sends neither header, goes through
    plain = TestClient(w.app, base_url=HOME)
    assert plain.post(url, data=data, follow_redirects=False).status_code == 303


def test_a_host_that_is_not_ours_is_refused_on_every_browser_route(tmp_path):
    w = World(tmp_path / "h.db")
    other = TestClient(w.app, base_url="http://rebind.example")
    for path in ("/", f"/x/{CODE}", f"/x/{CODE}/play", f"/img/{CODE}/stem-1.png"):
        assert other.get(path).status_code == 400, path
    assert other.post(f"/x/{CODE}/play/go", data={"to": 1}).status_code == 400
    assert (
        other.get("/health").status_code == 200
    )  # the probe comes by the pod's address


def test_the_public_url_and_listed_hosts_are_ours(tmp_path):
    shutil.copy(HERE / "fixture.sqlite", tmp_path / "x.db")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("EXAMPREP_DB", str(tmp_path / "x.db"))
        mp.setenv("EXAMPREP_PUBLIC_URL", "https://exams.example.test")
        mp.setenv("EXAMPREP_ALLOWED_HOSTS", "alt.example.test, other.test:8080")
        app = create_app(Settings.load())
    for host in ("exams.example.test", "alt.example.test", "other.test", "localhost"):
        assert (
            TestClient(app, base_url=f"http://{host}").get("/").status_code == 200
        ), host


def app_with(tmp_path: Path, **env: str):
    """An app over a copy of the fixture, with only the given EXAMPREP_* settings."""
    shutil.copy(HERE / "fixture.sqlite", tmp_path / "g.db")
    with pytest.MonkeyPatch.context() as mp:
        for name in [k for k in os.environ if k.startswith("EXAMPREP_")]:
            mp.delenv(name)
        mp.setenv("EXAMPREP_DB", str(tmp_path / "g.db"))
        for name, value in env.items():
            mp.setenv(name, value)
        return create_app(Settings.load())


def test_a_refused_host_gets_the_shared_guards_plain_400(tmp_path):
    c = TestClient(app_with(tmp_path), base_url="http://rebind.example")
    r = c.get("/")
    assert r.status_code == 400 and r.text == "Invalid host"
    assert r.headers["content-type"].startswith("text/plain")
    for path in ("/health", "/api/health", "/metrics"):
        assert c.get(path).status_code == 200, path


def test_with_no_host_configured_only_localhost_answers(tmp_path):
    app = app_with(tmp_path)
    assert TestClient(app, base_url="http://localhost").get("/").status_code == 200
    assert TestClient(app, base_url="http://exam.example").get("/").status_code == 400


def test_an_international_host_is_written_in_its_xn_form(tmp_path):
    with pytest.raises(ValueError, match="xn--"):
        app_with(tmp_path, EXAMPREP_ALLOWED_HOSTS="b\u00fccher.example")
    app = app_with(tmp_path, EXAMPREP_ALLOWED_HOSTS="xn--bcher-kva.example")
    c = TestClient(app, base_url="http://xn--bcher-kva.example")
    assert c.get("/").status_code == 200


def test_a_refused_websocket_is_closed_with_1008(tmp_path):
    app = app_with(tmp_path)
    with pytest.raises(Exception) as caught:
        with TestClient(app, base_url="http://rebind.example").websocket_connect("/ws"):
            pass
    assert getattr(caught.value, "code", None) == 1008


# --- text from a bank is escaped in the player ---


def test_only_an_unlabelled_image_answer_gets_a_fallback_on_both_pages(tmp_path):
    w = study_world(tmp_path)
    qid = w.current()
    with w.db.tx() as c:
        data = json.loads(
            c.execute("SELECT data FROM questions WHERE id = ?", (qid,)).fetchone()[0]
        )
        data["stemHtml"] = '<img src="stem.png" alt="">'
        data["choices"] = [
            {"letter": "A", "html": '<img src="shape.png" alt="">'},
            {"letter": "B", "html": 'Square <img src="icon.png" alt="">'},
            {"letter": "C", "html": '<img src="other.png" alt="A triangle">'},
        ]
        c.execute("UPDATE questions SET data = ? WHERE id = ?", (json.dumps(data), qid))
    for path in ("play", f"q/{qid}"):
        page = w.client.get(f"/x/{CODE}/{path}").text
        assert f'shape.png" alt="{words.UNDESCRIBED_IMAGE}"' in page
        assert 'icon.png" alt=""' in page
        assert 'other.png" alt="A triangle"' in page
        assert 'stem.png" alt=""' in page


def test_nothing_from_a_bank_reaches_the_player_as_markup(tmp_path):
    w = study_world(tmp_path)
    qid = w.current()
    hostile = (
        '<script>alert(1)</script><img src="x" onerror="alert(1)"><b onclick="x()">'
    )
    with w.db.tx() as c:
        data = json.loads(
            c.execute("SELECT data FROM questions WHERE id = ?", (qid,)).fetchone()[0]
        )
        data["stemHtml"] = hostile
        data["choices"] = [
            {"letter": "A", "html": hostile},
            {"letter": "B", "html": "<i>ok</i>"},
        ]
        data["enrichment"] = {
            **(
                data.get("enrichment")
                or {
                    "id": qid,
                    "docsAnswer": None,
                    "docsVerdict": "agrees",
                    "sources": [],
                    "review": "reviewed",
                }
            ),
            "explanation": "<script>alert(2)</script>",
        }
        c.execute("UPDATE questions SET data = ? WHERE id = ?", (json.dumps(data), qid))
    asked = w.client.get(f"/x/{CODE}/play").text
    w.post(f"/x/{CODE}/play/pick", qid=qid, pick="A")
    revealed = w.client.get(f"/x/{CODE}/play").text
    for page in (asked, revealed):
        assert "<script" not in own(page)
        assert not re.search(r"<(img|b)[^>]*\bon[a-z]+=", page)
    assert "&lt;script&gt;alert(2)" in revealed


def test_the_app_no_route_starts_where_the_old_worker_caches(tmp_path):
    w = World(tmp_path / "w.db")
    paths = [getattr(r, "path", "") for r in w.app.routes]
    assert len(paths) > 25 and not [
        p for p in paths if p.startswith(("/assets", "/icon"))
    ]
    for url in ("/assets/index.js", "/icon.svg", "/icon-180.png", "/icon-512.png"):
        assert w.client.get(url).status_code == 404, url  # not answered by anything
    assert "/sw.js" in paths  # the one old address the app does answer


def test_the_final_state_keeps_notes_and_overrides_after_a_reset(played):
    last = played[-1][0]
    assert last["answers"] == [] and last["results"] == [] and last["srs"] == []
    assert last["flags"] == [] and last["session"]["data"] is None
    assert {n["questionId"] for n in last["notes"]} >= {"102", "104"}
    assert {o["questionId"] for o in last["overrides"]} >= {"104", "101"}


# --- a form is for the session it was drawn for ---


def test_confirming_a_finish_from_an_old_tab_does_not_finish_the_new_session(tmp_path):
    w = exam_world(tmp_path, minutes=30)  # session dl-1, nothing answered
    old = w.post(f"/x/{CODE}/play/finish")  # tab one: "3 unanswered. Finish anyway?"
    assert old.status_code == 200 and 'name="sid" value="dl-1"' in old.text
    w.next_id[0] = "dl-2"
    assert (
        w.post(
            f"/x/{CODE}/start", start="exam", count=3, minutes=30, confirmed="1"
        ).status_code
        == 303
    )
    r = w.post(f"/x/{CODE}/play/finish", confirmed="1", sid="dl-1")  # tab one confirms
    assert r.status_code == 303 and r.headers["location"] == f"/x/{CODE}/play"
    data = store.state(w.db, 1, CODE)["session"]["data"]
    assert data["id"] == "dl-2" and not data.get("finished")
    assert w.db.all("SELECT id FROM results WHERE id LIKE 'dl-%'") == []


def test_a_stale_pick_does_not_grade_the_replacement_session(tmp_path):
    w = study_world(tmp_path)  # idem-1
    qid = w.current()
    w.next_id[0] = "idem-2"
    w.post(f"/x/{CODE}/start", start="study-number", confirmed="1")
    assert (
        w.current() == qid
    )  # the same first question, so only the id tells them apart
    r = w.post(f"/x/{CODE}/play/pick", qid=qid, pick="A", sid="idem-1")
    assert r.status_code == 303
    assert answers(w, "idem-2") == [] and answers(w, "idem-1") == []
    assert store.state(w.db, 1, CODE)["session"]["data"]["given"] == {}
    assert w.post(f"/x/{CODE}/play/pick", qid=qid, pick="A", sid="").status_code == 303
    assert answers(w, "idem-2") == []  # no id is no match


def test_back_from_a_session_with_no_questions_left_clears_it(tmp_path):
    w = study_world(tmp_path)
    ids = store.state(w.db, 1, CODE)["session"]["data"]["ids"]
    with w.db.tx() as c:  # a re-import that drops every question of the session
        c.executemany(
            "UPDATE questions SET archived = 1 WHERE id = ?", [(i,) for i in ids]
        )
    assert "No questions match" in w.client.get(f"/x/{CODE}/play").text
    assert "Resume" in w.client.get(f"/x/{CODE}").text
    w.post(f"/x/{CODE}/play/done")
    assert store.state(w.db, 1, CODE)["session"]["data"] is None
    assert "Resume" not in w.client.get(f"/x/{CODE}").text


def test_confirming_an_abandon_from_an_old_tab_does_not_replace_the_newer_session(
    tmp_path,
):
    w = study_world(tmp_path)  # idem-1
    old = w.client.post(f"/x/{CODE}/start", data={"start": "study"})  # tab one asks
    assert old.status_code == 200 and 'name="expect" value="idem-1"' in old.text
    w.next_id[0] = "idem-2"  # tab two abandons idem-1 and starts its own, and answers
    w.post(f"/x/{CODE}/start", start="study-number", confirmed="1", expect="idem-1")
    w.post(f"/x/{CODE}/play/pick", qid=w.current(), pick="A")
    before = w.snapshot()
    w.next_id[0] = "idem-3"
    again = w.post(f"/x/{CODE}/start", start="study", confirmed="1", expect="idem-1")
    assert again.status_code == 200 and 'name="expect" value="idem-2"' in again.text
    assert w.snapshot() == before  # nothing written, and idem-2 keeps its answer
    assert (
        w.post(f"/x/{CODE}/start", start="study", confirmed="1", expect="").status_code
        == 200
    )


def test_starting_after_an_expired_exam_sees_the_answers_it_just_graded(tmp_path):
    w = exam_world(tmp_path, minutes=5)
    qid = w.current()
    q = next(x for x in store.bank(w.db, CODE)["questions"] if x["id"] == qid)
    st = store.state(w.db, 1, CODE)
    wrong = next(
        c["letter"]
        for c in q["choices"]
        if c["letter"] not in rules.effective_answer(q, st)
    )
    w.at("2026-11-02T10:01:00Z")
    w.post(f"/x/{CODE}/play/pick", qid=qid, pick=wrong)
    w.at(
        "2026-11-02T10:30:00Z"
    )  # past the deadline: starting ends the exam, then picks
    w.next_id[0] = "wk-1"
    assert w.post(f"/x/{CODE}/start", start="weak").status_code == 303
    assert (
        qid in store.state(w.db, 1, CODE)["session"]["data"]["ids"]
    )  # the new miss counts


def test_a_flag_form_says_which_state_it_wants(tmp_path):
    w = World(tmp_path / "fl.db")

    def flagged():
        flags = store.state(w.db, 1, CODE)["flags"]
        return next(f["flagged"] for f in flags if f["questionId"] == "101")

    w.post(f"/x/{CODE}/q/101/flag", to="on")
    w.at("2026-11-02T09:00:05Z")
    w.post(f"/x/{CODE}/q/101/flag", to="on")  # a stale page sent again: still on
    assert flagged()
    w.at("2026-11-02T09:00:10Z")
    w.post(f"/x/{CODE}/q/101/flag", to="off")
    assert not flagged()


def test_no_matches_after_an_expiry_keeps_the_expiry(tmp_path):
    w = exam_world(tmp_path, minutes=5)
    qid = w.current()
    w.at("2026-11-02T10:01:00Z")
    w.post(f"/x/{CODE}/play/pick", qid=qid, pick="A")
    w.at(
        "2026-11-02T10:30:00Z"
    )  # overdue; a topic with no questions leaves nothing to start
    r = w.post(f"/x/{CODE}/start", start="study", topic="Topic 99, none")
    assert r.status_code == 422 and "No questions match" in r.text
    data = store.state(w.db, 1, CODE)["session"]["data"]
    assert (
        data["finished"] is True
    )  # the exam ended, though the new session did not start
    assert w.db.one("SELECT total FROM results WHERE id = 'dl-1'") is not None
    assert len(answers(w, "dl-1")) == 1


# --- the clock on the page ---


def test_a_timed_exam_page_carries_the_clock_the_script_and_the_refresh(tmp_path):
    w = exam_world(tmp_path, minutes=30)
    w.at("2026-11-02T10:10:30Z")  # 19 min 30 s left by the server's clock
    page = w.client.get(f"/x/{CODE}/play").text
    assert (
        'data-left-ms="1170000"' in page and f'data-play-url="/x/{CODE}/play"' in page
    )
    assert 'class="bar-top timed"' in page and 'aria-label="Go to question"' in page
    assert "19:30 left" in page
    assert re.search(
        r'<script src="/static/countdown\.js\?v=[^"]*" defer></script>', page
    )
    assert (
        f'<noscript><meta http-equiv="refresh" content="1172;url=/x/{CODE}/play"></noscript>'
        in page
    )
    assert "<script>" not in page  # no inline script


def test_an_untimed_session_has_no_clock_script_or_refresh(tmp_path):
    w = study_world(tmp_path)
    page = w.client.get(f"/x/{CODE}/play").text
    assert 'class="bar-top timed"' not in page
    assert "data-left-ms" not in page and "countdown.js" not in page
    assert "refresh" not in page and "<noscript" not in page


def test_the_countdown_script_is_served_and_is_plain(tmp_path):
    w = World(tmp_path / "js.db")
    r = w.client.get("/static/countdown.js")
    assert r.status_code == 200 and "performance.now()" in r.text
    assert "new Date" not in r.text  # no absolute device time, only time passed
    assert "Date.now() - startedWall" in r.text  # sleep does not stall the clock
    assert "http" not in r.text  # no library or CDN


def test_the_revealed_answer_is_named_in_words_not_by_colour_alone(tmp_path):
    w = study_world(tmp_path)
    qid = w.current()
    marked = r'<button class="choice[^"]*\bright\b[^>]*>(?:(?!</button>).)*Answer'
    assert not re.search(marked, w.client.get(f"/x/{CODE}/play").text, re.S)
    w.post(f"/x/{CODE}/play/show", qid=qid)
    assert re.search(marked, w.client.get(f"/x/{CODE}/play").text, re.S)
