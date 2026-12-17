# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order,line-too-long
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""The review queue, the reset of an exam's progress and the removal script for the old worker.

``tests/review-oracle.json`` was written by ``tests/py/gen-review-oracle.mjs`` (removed with the TypeScript app, last
present at 4a74fb1): the TypeScript
``importBank`` and ``sync`` (with its fingerprint check) run on a copy of ``tests/fixture.sqlite``
and the review rows are recorded after every step. Each step is replayed here through the routes,
the way a browser would post the forms, and the same rows must result. The fixture is synthetic.

Deviations from the TypeScript, each with its test below:

* a review of a question that is already reviewed is not written (the TypeScript's later write
  wins); the page goes back to the queue;
* the form carries a fingerprint that is not ``rev.ts``'s value (it is never stored);
* "reject" stores an ``unreviewed`` row: the TypeScript has no such button.
"""

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlencode

import pytest
from examprep import play, store
from test_session import World, own, when

HERE = Path(__file__).parent
ORACLE = json.loads((HERE / "review-oracle.json").read_text(encoding="utf-8"))
CODE = "xx-100"
HIDDEN = re.compile(r'<input type="hidden" name="([^"]+)" value="([^"]*)"')


class ReviewWorld(World):
    """The session tests' app over a copy of the fixture, with what the review tests read."""

    def __init__(self, path: Path):
        super().__init__(path)
        self.held: dict[str, str] = {}

    def get(self, path: str):
        return self.client.get(path, follow_redirects=False)

    def rev(self, qid: str) -> str:
        """The fingerprint the review form for ``qid`` carries."""
        return dict(HIDDEN.findall(self.get(f"/x/{CODE}/review/{qid}").text))["rev"]

    def reviews(self) -> list[dict]:
        rows = self.db.all(
            "SELECT question_id AS questionId, status, items, at FROM reviews"
            " ORDER BY question_id"
        )
        return [dict(r) for r in rows]

    def tables(self) -> dict[str, list]:
        names = ("answers", "srs", "flags", "results", "sessions", "notes", "overrides")
        out = {n: [tuple(r) for r in self.db.all(f"SELECT * FROM {n}")] for n in names}
        out["reviews"] = [tuple(r) for r in self.db.all("SELECT * FROM reviews")]
        out["resets"] = [tuple(r) for r in self.db.all("SELECT * FROM resets")]
        return out

    def review(self, qid: str, picks: list[str], rev: str | None = None, **more):
        inter = (store.bank(self.db, CODE) or {"questions": []})["questions"]
        inter = next(x for x in inter if x["id"] == qid)
        opts = [i["options"] for i in inter["enrichment"]["interactive"]["items"]]
        data = {  # the form posts the option's number, not its text
            f"item-{i}": str(opts[i].index(v) if v in opts[i] else 99)
            for i, v in enumerate(picks)
        }
        data |= {"rev": self.rev(qid) if rev is None else rev, "action": "accept"}
        return self.post(f"/x/{CODE}/review/{qid}", **data, **more)


def replay(w: ReviewWorld, step: dict):
    w.now = when(step["now"])
    op, qid = step["op"], step.get("qid", "")
    if op == "import":
        b = store.bank(w.db, CODE)
        assert b is not None
        by_id = {q["id"]: q for q in b["questions"]} | {
            q["id"]: q for q in step["upserts"]
        }
        payload = {
            "exam": b["exam"],
            "importedAt": b["importedAt"],
            "questions": sorted(by_id.values(), key=lambda q: q["number"]),
        }
        with w.db.tx() as c:
            store.import_bank(c, payload, play.stamp(w.now))
        return None
    if op == "hold":
        w.held[qid] = w.rev(qid)
        return None
    rev = w.held[qid] if step.get("stale") else w.rev(qid)
    if op == "reject":
        return w.post(f"/x/{CODE}/review/{qid}", rev=rev, action="reject")
    return w.review(qid, step["picks"], rev)


@pytest.fixture()
def world(tmp_path):
    return ReviewWorld(tmp_path / "examprep.db")


def test_every_review_step_stores_what_the_typescript_stored(tmp_path):
    w = ReviewWorld(tmp_path / "o.db")
    seen = []
    for i, step in enumerate(ORACLE["steps"]):
        r = replay(w, step)
        if r is not None:
            assert r.status_code == (409 if step.get("stale") else 303), (
                i,
                r.text[:200],
            )
            seen.append(i)
        assert w.reviews() == step["after"], (i, step["op"])
    assert len(seen) == 5


# --- the queue and what one item shows ---


def test_the_queue_lists_what_waits_and_an_item_shows_its_choices(world):
    page = world.get(f"/x/{CODE}/review").text
    assert re.findall(r"/x/xx-100/review/([0-9]+)\"", page) == ["111"]
    one = world.get(f"/x/{CODE}/review/111").text
    assert "docs differ from ExamTopics" in one and "ExamTopics</span>" in one
    assert re.findall(r'name="(item-[0-9])" value="([^"]+)" checked', one) == [
        ("item-0", "0"),
        ("item-1", "1"),
    ]
    assert "Not right" in one and "formnovalidate" in one
    assert 'class="field radios boxed"' in one
    assert f'href="/x/{CODE}/review"' in world.get(f"/x/{CODE}").text


def test_a_question_that_does_not_wait_goes_back_to_the_queue_and_is_not_written(world):
    before = world.tables()
    done = world.get(f"/x/{CODE}/review/107")  # reviewed in the fixture
    assert done.status_code == 303 and done.headers["location"] == f"/x/{CODE}/review"
    plain = world.get(f"/x/{CODE}/review/101")  # not transcribed
    assert plain.status_code == 404
    form = {"rev": "x", "action": "accept", "item-0": "Yes", "item-1": "Off"}
    again = world.post(f"/x/{CODE}/review/107", **form)
    assert again.status_code == 303 and world.tables() == before
    assert world.post(f"/x/{CODE}/review/101", **form).status_code == 404
    assert world.get("/x/nope-00/review").status_code == 404
    assert world.tables() == before


def test_a_missing_transcription_leads_back_to_the_review_list(world):
    r = world.client.get(f"/x/{CODE}/review/101", headers={"accept": "text/html"})
    assert r.status_code == 404 and "<title>Page not found" in r.text
    assert f'href="/x/{CODE}/review">Review transcriptions</a>' in r.text


# --- a review is of the transcription it was shown ---


def test_a_review_of_a_transcription_that_changed_is_refused_and_shows_the_new_one(
    world,
):
    held = world.rev("111")
    with world.db.tx() as c:
        data = json.loads(
            c.execute("SELECT data FROM questions WHERE id = '111'").fetchone()[0]
        )
        items = data["enrichment"]["interactive"]["items"]
        items[0]["options"].append("Maybe")
        c.execute("UPDATE questions SET data = ? WHERE id = '111'", (json.dumps(data),))
    before = world.tables()
    r = world.review("111", ["Yes", "Off"], rev=held)
    assert r.status_code == 409 and "nothing was saved" in r.text
    assert "> Maybe" in r.text  # the page is the current version
    assert world.tables() == before
    assert world.rev("111") != held
    ok = world.review(
        "111", ["Maybe", "Off"]
    )  # a form drawn from the new version works
    assert ok.status_code == 303
    assert json.loads(world.reviews()[-1]["items"]) == ["Maybe", "Off"]


def test_an_existing_form_cannot_apply_its_option_numbers_after_a_reorder(world):
    with world.db.tx() as c:
        data = json.loads(
            c.execute("SELECT data FROM questions WHERE id = '111'").fetchone()[0]
        )
        inter = data["enrichment"]["interactive"]
        raw = json.dumps(inter, separators=(",", ":"), ensure_ascii=False)
        previous = hashlib.sha256(raw.encode()).hexdigest()[:16]
        assert world.rev("111") == previous
        inter["items"][0]["options"].reverse()
        c.execute("UPDATE questions SET data = ? WHERE id = '111'", (json.dumps(data),))

    before = world.tables()
    path = f"/x/{CODE}/review/111"
    answers = {"item-0": "0", "item-1": "0", "action": "accept"}
    assert world.post(path, **answers, rev=previous).status_code == 409
    assert world.tables() == before
    assert world.post(path, **answers, rev=world.rev("111")).status_code == 303


def test_short_tokens_still_use_the_original_compact_json_encoding():
    session = {"id": "sample", "answers": {"one": "Café"}}
    raw = '{"id":"sample","answers":{"one":"Café"}}'
    assert play.version(session) == hashlib.sha256(raw.encode()).hexdigest()[:16]
    state = {
        "answers": [{"id": "a", "at": "today"}],
        "srs": [],
        "flags": [],
        "results": [{"id": "r"}],
        "session": None,
    }
    raw = '[[["a","today"]],[],[],["r"],null]'
    assert store.progress_mark(state) == hashlib.sha256(raw.encode()).hexdigest()[:16]


def test_a_review_with_no_fingerprint_or_a_wrong_choice_writes_nothing(world):
    before = world.tables()
    base = {"item-0": "Yes", "item-1": "Off", "action": "accept"}
    assert world.post(f"/x/{CODE}/review/111", **base).status_code == 409
    assert world.review("111", ["Yes", "Elsewhere"]).status_code == 400
    assert world.review("111", ["Yes"]).status_code == 400
    assert world.tables() == before


def test_reject_keeps_the_question_in_the_queue_with_a_timestamped_row(world):
    r = world.post(f"/x/{CODE}/review/111", rev=world.rev("111"), action="reject")
    assert r.status_code == 303
    assert [(x["questionId"], x["status"], x["items"]) for x in world.reviews()][
        -1
    ] == (
        "111",
        "unreviewed",
        None,
    )
    assert "/review/111" in world.get(f"/x/{CODE}/review").text


def test_the_review_page_puts_bank_text_through_the_sanitiser(world):
    hostile = '<script>alert(1)</script><img src="x" onerror="alert(1)">ok'
    with world.db.tx() as c:
        data = json.loads(
            c.execute("SELECT data FROM questions WHERE id = '111'").fetchone()[0]
        )
        data["stemHtml"] = hostile
        data["enrichment"]["explanation"] = "<script>alert(2)</script>"
        c.execute("UPDATE questions SET data = ? WHERE id = '111'", (json.dumps(data),))
    page = world.get(f"/x/{CODE}/review/111").text
    assert "<script" not in own(page) and not re.search(r"<img[^>]*\bon[a-z]+=", page)
    assert "&lt;script&gt;alert(2)" in page


# --- reset ---


def reset_mark(w: ReviewWorld) -> str:
    asked = w.post(f"/x/{CODE}/reset")
    assert asked.status_code == 200 and "Reset all progress" in asked.text
    return dict(HIDDEN.findall(asked.text))["mark"]


def test_asking_to_reset_writes_nothing_and_confirming_keeps_notes(world):
    before = world.tables()
    mark = reset_mark(world)
    assert world.tables() == before
    done = world.post(f"/x/{CODE}/reset", confirmed="1", mark=mark)
    assert done.status_code == 303 and done.headers["location"] == f"/x/{CODE}"
    after = world.tables()
    for gone in ("answers", "srs", "flags", "results"):
        assert not after[gone], gone
    assert [r[2] for r in after["sessions"]] == [
        None
    ]  # an empty session, not a deleted row
    assert (
        after["notes"] == before["notes"] and after["overrides"] == before["overrides"]
    )
    assert after["reviews"] == before["reviews"]
    assert len(after["resets"]) == 1


def test_a_reset_asked_before_another_tab_answered_asks_again_and_deletes_nothing(
    world,
):
    mark = reset_mark(world)  # tab A is shown the confirmation
    world.now = when("2026-11-02T09:05:00Z")  # tab B: starts a session and answers
    sid = json.loads(world.tables()["sessions"][0][2])["id"]
    world.post(f"/x/{CODE}/start", start="study-number", confirmed="1", expect=sid)
    row = world.db.one("SELECT data FROM sessions WHERE exam = ?", CODE)
    s = json.loads(row["data"])
    world.post(f"/x/{CODE}/play/pick", sid=s["id"], qid=s["ids"][0], pick="A")
    before = world.tables()
    assert len(before["answers"]) == 8
    r = world.post(f"/x/{CODE}/reset", confirmed="1", mark=mark)  # tab A says yes
    assert r.status_code == 200 and "changed since you were asked" in r.text
    assert world.tables() == before  # nothing was deleted
    fresh = dict(HIDDEN.findall(r.text))["mark"]
    assert fresh != mark
    assert world.post(f"/x/{CODE}/reset", confirmed="1", mark=fresh).status_code == 303
    assert not world.tables()["answers"]


def test_a_reset_with_no_mark_is_only_a_question(world):
    before = world.tables()
    assert world.post(f"/x/{CODE}/reset", confirmed="1").status_code == 200
    assert world.post("/x/nope-00/reset").status_code == 404
    assert world.tables() == before


# --- who may post ---


def test_a_post_from_another_site_changes_nothing_on_the_review_and_reset_routes(world):
    before = world.tables()
    form = {
        "rev": world.rev("111"),
        "action": "accept",
        "item-0": "Yes",
        "item-1": "Off",
    }
    mark = reset_mark(world)
    for url, data in (
        (f"/x/{CODE}/review/111", form),
        (f"/x/{CODE}/reset", {"confirmed": "1", "mark": mark}),
    ):
        for hdr in (
            {"origin": "https://evil.example"},
            {"sec-fetch-site": "cross-site"},
        ):
            assert world.client.post(url, data=data, headers=hdr).status_code == 403
    assert world.tables() == before


# --- the removal script for the old service worker ---


def test_sw_js_removes_the_old_worker_and_is_not_cached_by_the_browser(world):
    r = world.get("/sw.js")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/javascript")
    cache = r.headers["cache-control"]
    assert "no-cache" in cache and "max-age" not in cache and "immutable" not in cache
    assert "etag" not in r.headers and "last-modified" not in r.headers
    text = r.text
    assert "unregister()" in text and "caches.delete" in text and "skipWaiting" in text
    assert not re.search(r"""addEventListener\(\s*["']fetch""", text)
    assert "examprep-v5" not in text  # the old worker's cache name is not reused
    assert text == (HERE.parent / "examprep" / "sw.js").read_text(encoding="utf-8")


# --- a browser changes the line breaks of the text it posts ---


def browser_post(w: ReviewWorld, path: str, **data):
    """A form post with every LF in a value sent as CRLF, as a browser does."""
    body = urlencode({k: v.replace("\n", "\r\n") for k, v in data.items()})
    return w.client.post(
        path,
        content=body,
        headers={"content-type": "application/x-www-form-urlencoded"},
        follow_redirects=False,
    )


def test_a_multi_line_option_can_be_confirmed_and_is_stored_as_the_bank_has_it(world):
    with world.db.tx() as c:
        data = json.loads(
            c.execute("SELECT data FROM questions WHERE id = '111'").fetchone()[0]
        )
        data["enrichment"]["interactive"]["items"][0]["options"] = ["Yes", "a\nb"]
        c.execute("UPDATE questions SET data = ? WHERE id = '111'", (json.dumps(data),))
    page = world.get(f"/x/{CODE}/review/111").text
    assert 'value="1"' in page  # options are posted by number
    form = {"rev": world.rev("111"), "action": "accept", "item-0": "1", "item-1": "1"}
    assert browser_post(world, f"/x/{CODE}/review/111", **form).status_code == 303
    assert json.loads(world.reviews()[-1]["items"]) == ["a\nb", "Off"]
    assert json.loads(world.reviews()[-1]["items"]) == ["a\nb", "Off"]


def test_an_out_of_range_option_number_is_refused_and_writes_nothing(world):
    before = world.tables()
    form = {"rev": world.rev("111"), "action": "accept", "item-0": "2", "item-1": "0"}
    assert world.post(f"/x/{CODE}/review/111", **form).status_code == 400
    assert (
        world.post(f"/x/{CODE}/review/111", **{**form, "item-0": "-1"}).status_code
        == 400
    )
    assert world.tables() == before


def test_text_a_browser_posts_with_crlf_matches_the_banks_lf(world):
    world.post(f"/x/{CODE}/start", start="study-number", confirmed="1", topic="x")
    with world.db.tx() as c:
        data = json.loads(
            c.execute("SELECT data FROM questions WHERE id = '101'").fetchone()[0]
        )
        data["topic"] = "Alpha\nBeta"
        c.execute("UPDATE questions SET data = ? WHERE id = '101'", (json.dumps(data),))
    start = {"start": "study-number", "topic": "Alpha\nBeta", "confirmed": "1"}
    start["expect"] = world.open_session_id()
    assert browser_post(world, f"/x/{CODE}/start", **start).status_code == 303
    assert json.loads(world.tables()["sessions"][0][2])["ids"] == ["101"]
    note = browser_post(world, f"/x/{CODE}/q/101/note", text="one\ntwo")
    assert note.status_code == 303
    assert (
        world.db.one("SELECT text FROM notes WHERE question_id = '101'")["text"]
        == "one\ntwo"
    )
