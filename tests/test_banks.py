# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""The question banks page: a bank and its images from a browser, and removing an exam."""

import copy
import json
import re
from datetime import UTC, datetime

import pytest
from examprep import banks_web, store, words
from examprep.config import Settings
from examprep.db import open_db
from examprep.web import create_app
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile

HOME = "http://localhost"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
TABLES = (
    "exams questions images answers srs overrides notes flags sessions resets results"
    " reviews kv"
).split()


def question(n, **over):
    return {
        "id": f"bnk-{n}",
        "number": n,
        "topic": "Topic 1, Invented",
        "kind": "single",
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
        **over,
    }


def bank(*questions, code="bnk-1"):
    return {
        "exam": {
            "code": code,
            "vendor": "Example",
            "title": "Example Bank",
            "totalOnSite": 9,
            "settings": {"examQuestions": 2, "minutes": 5, "passPct": 70},
        },
        "importedAt": "2026-01-01T00:00:00.000Z",
        "questions": list(questions),
    }


class World:
    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.setenv("EXAMPREP_DB", str(tmp_path / "b.db"))
        monkeypatch.delenv("EXAMPREP_UPLOAD_KEY", raising=False)
        s = Settings.load()
        self.db = open_db(s.db_path)
        app = create_app(s, self.db, clock=lambda: datetime(2026, 1, 5, tzinfo=UTC))
        self.client = TestClient(app, base_url=HOME, follow_redirects=False)

    def upload(self, payload, **more):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return self.client.post("/banks", files={"bank": ("b.json", raw)}, **more)

    def images(self, *files, code="bnk-1"):
        return self.client.post(
            "/banks/images",
            data={"exam": code},
            files=[("images", (name, data)) for name, data in files],
        )

    def rows(self):
        return {
            t: [tuple(r) for r in self.db.all(f"SELECT * FROM {t} ORDER BY 1, 2")]
            for t in TABLES
        }


@pytest.fixture
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def test_a_first_bank_is_added_without_the_importers_key(w):
    assert 'href="/banks"' in w.client.get("/").text
    r = w.upload(bank(question(1), question(2)))
    assert r.status_code == 200
    assert "BNK-1 saved: 2 questions (2 new)." in r.text
    assert "Example Bank" in w.client.get("/").text
    assert w.client.get("/x/bnk-1/q/bnk-2").status_code == 200


def test_a_replacement_keeps_progress_and_archives_what_is_gone(w):
    w.upload(bank(question(1), question(2)))
    w.client.post(
        "/x/bnk-1/q/bnk-1/note",
        data={"text": "Mine"},
    )
    r = w.upload(bank(question(1), question(3)))
    assert "BNK-1 saved: 2 questions (1 new, 1 archived)." in r.text
    assert [n[2] for n in w.rows()["notes"]] == ["Mine"]


@pytest.mark.parametrize(
    "raw, status, said",
    [
        (b"not json", 400, "not JSON"),
        (b"[]", 400, "not a question bank"),
        ({"exam": {"code": "bnk-1"}}, 400, "not a question bank"),
        (bank(question(1), code="../etc"), 400, "not a question bank"),
        (bank(question(1), question(1)), 400, "share an ID"),
        (bank(question(1), code=["x"]), 400, "not a question bank"),
        (bank(question(1, topic="\ud800")), 400, "not a question bank"),
        (bank(question(10**30)), 400, "not a question bank"),
        (b"[" * 100_000, 400, "not JSON"),
    ],
)
def test_a_file_that_is_not_a_bank_changes_nothing(w, raw, status, said):
    w.upload(bank(question(7)))
    before = w.rows()
    r = w.upload(raw)
    assert (r.status_code, said in r.text) == (status, True)
    assert w.rows() == before


@pytest.mark.parametrize(
    "spoil, where",
    [
        (lambda b: b["exam"].pop("settings"), "the exam&#39;s details"),
        (lambda b: b["exam"]["settings"].pop("minutes"), "the exam&#39;s details"),
        (lambda b: b["questions"][1].pop("topic"), "the exam&#39;s details"),
        (lambda b: b["questions"][1].pop("stemHtml"), "question 2"),
        (lambda b: b["questions"][1].pop("pick"), "question 2"),
        (lambda b: b["questions"][1].update(votes=[{"answer": "A"}]), "question 2"),
        (
            lambda b: b["questions"][1].update(
                votes=[{"answer": "A", "votes": 1, "percent": None}]
            ),
            "question 2",
        ),
        (
            lambda b: b["exam"]["settings"].update(minutes="5"),
            "the exam&#39;s details",
        ),
        (lambda b: b["questions"][1].update(images=5), "question 2"),
        (lambda b: b["questions"][1].update(images=[1, "a.png"]), "question 2"),
        (lambda b: b["questions"][1].update(suggestedImage=[1]), "question 2"),
        (lambda b: b["questions"][1]["choices"][0].update(html=None), "question 2"),
        (
            lambda b: b["questions"][1].update(
                kind="hotspot",
                enrichment={
                    "review": "unreviewed",
                    "sources": [],
                    "interactive": {"items": [{"label": "x"}]},
                },
            ),
            "question 2",
        ),
    ],
)
def test_a_bank_the_pages_could_not_show_is_rolled_back(w, spoil, where):
    w.upload(bank(question(1), question(2)))
    before = w.rows()
    bad = copy.deepcopy(bank(question(1), question(2)))
    spoil(bad)
    r = w.upload(bad)
    assert r.status_code == 400
    assert f"The pages cannot show {where}" in r.text
    assert w.rows() == before


def hotspot(options, items):
    """A question answered per item, ready to play."""
    return question(
        2,
        kind="hotspot",
        choices=[],
        enrichment={
            "review": "reviewed",
            "sources": [],
            "interactive": {
                "items": [
                    {"label": "Protocol", "options": ["OSPF", "RIP"]},
                    {"label": "Area", "options": options},
                ]
            },
        },
        resolved={"answer": None, "items": items, "basis": "docs", "disputed": False},
    )


@pytest.mark.parametrize(
    "bad",
    [
        hotspot(["0", "1"], ["OSPF"]),  # an item with no answer
        hotspot([0, 1], ["OSPF", "0"]),
    ],
)
def test_a_question_that_could_not_be_played_is_rolled_back(w, bad):
    assert w.upload(bank(question(1), hotspot(["0", "1"], ["OSPF", "0"]))).is_success
    before = w.rows()
    r = w.upload(bank(question(1), bad))
    assert r.status_code == 400
    assert "The pages cannot show question 2" in r.text
    assert w.rows() == before


def test_an_own_answer_that_would_move_is_a_409_and_changes_nothing(w):
    w.upload(bank(question(1)))
    page = w.client.get("/x/bnk-1/q/bnk-1").text
    rev = re.search(r'name="question_revision" value="([^"]+)"', page)
    assert rev
    r = w.client.post(
        "/x/bnk-1/q/bnk-1/override",
        data={"answer": "B", "question_revision": rev[1]},
    )
    assert r.status_code == 303
    before = w.rows()
    r = w.upload(bank(question(1, stemHtml="<p>Another question?</p>")))
    assert r.status_code == 409 and "Review the answer override" in r.text
    assert w.rows() == before


def test_images_are_stored_and_the_missing_ones_named(w):
    r = w.upload(bank(question(1, images=["a.png", "b.png"], suggestedImage="c.png")))
    assert "3 images are still to upload: a.png, b.png, c.png." in r.text
    r = w.images(("a.png", PNG), ("folder/b.png", PNG), ("bad.png", b"<svg/>"))
    assert r.status_code == 200
    assert "2 images saved for BNK-1." in r.text
    assert "Not stored, as not an image or not a plain name: bad.png." in r.text
    assert "1 image is still to upload: c.png." in r.text
    assert w.client.get("/img/bnk-1/a.png").headers["content-type"] == "image/png"
    assert w.client.get("/img/bnk-1/bad.png").status_code == 404


def test_images_need_a_known_exam_and_a_file(w):
    assert w.images(("a.png", PNG)).status_code == 404
    w.upload(bank(question(1)))
    assert w.images(("a.png", b"text")).status_code == 400
    assert w.images().status_code in (400, 415)
    assert w.rows()["images"] == []


def test_an_upload_is_bounded_before_it_is_read(w, monkeypatch):
    monkeypatch.setattr(banks_web, "MAX_UPLOAD", 100)
    assert w.upload(bank(question(1))).status_code == 413
    monkeypatch.undo()
    monkeypatch.setattr(banks_web, "MAX_BANK", 100)
    assert w.upload(bank(question(1))).status_code == 413
    chunks = iter([b"x"])
    assert w.client.post("/banks", content=chunks).status_code == 411
    assert w.client.post("/banks", data={"bank": "x"}).status_code == 415
    assert w.rows()["exams"] == []


def test_an_image_over_the_limit_is_refused_and_the_others_are_kept(w, monkeypatch):
    monkeypatch.setattr(banks_web, "MAX_IMAGE", len(PNG))
    reads = []
    read = UploadFile.read

    async def recorded(self, size=-1):
        data = await read(self, size)
        reads.append((size, len(data)))
        return data

    monkeypatch.setattr(UploadFile, "read", recorded)
    w.upload(bank(question(1, images=["a.png", "big.png", "c.png"])))
    reads.clear()
    r = w.images(
        ("a.png", PNG),
        ("big.png", PNG + b"0" * 500),
        ("bad.png", b"<svg/>"),
        ("c.png", PNG),
    )
    assert r.status_code == 200
    assert "2 images saved for BNK-1." in r.text
    assert "not a plain name: bad.png." in r.text
    assert "Not stored, as larger than 8 MB: big.png." in r.text
    assert "1 image is still to upload: big.png." in r.text
    assert [n for _, n, *_ in w.rows()["images"]] == ["a.png", "c.png"]
    limit = len(PNG) + 1  # one byte more than is allowed says the file is too large
    assert reads == [(limit, n) for n in (len(PNG), limit, 6, len(PNG))]


def test_an_image_one_byte_over_the_limit_leaves_the_stored_one(w, monkeypatch):
    monkeypatch.setattr(banks_web, "MAX_IMAGE", len(PNG))
    w.upload(bank(question(1)))
    assert w.images(("a.png", PNG)).status_code == 200
    before = w.rows()
    r = w.images(("a.png", PNG + b"0"))
    assert r.status_code == 400
    assert "Not stored, as larger than 8 MB: a.png." in r.text
    assert "not a plain name" not in r.text
    assert w.rows() == before


def test_the_image_limit_is_the_one_the_page_names(w):
    w.upload(bank(question(1)))
    said = f"{banks_web.MAX_IMAGE // 1024**2} MB"
    assert f"up to {said} each" in w.client.get("/banks").text
    assert f"larger than {said}:" in words.images_too_large(["a.png"])


@pytest.mark.parametrize("path", ["/banks", "/banks/images", "/banks/bnk-1/remove"])
def test_another_site_cannot_write(w, path):
    w.upload(bank(question(1)))
    before = w.rows()
    r = w.client.post(
        path,
        files={"bank": ("b.json", b"{}")},
        headers={"origin": "https://evil.example", "sec-fetch-site": "cross-site"},
    )
    assert r.status_code == 403
    assert w.rows() == before


def confirm_mark(page):
    found = re.search(r'name="mark" value="([^"]+)"', page)
    assert found
    return found[1]


def test_removing_an_exam_asks_first_and_leaves_the_others(w):
    other = bank(question(1, id="oth-1"), code="oth-1")
    w.upload(other)
    alone = w.rows()
    w.upload(bank(question(1, images=["a.png"]), question(2)))
    w.images(("a.png", PNG))
    w.client.post("/x/bnk-1/start", data={"start": "study-number"})
    page = w.client.get("/x/bnk-1/play").text
    sid = re.search(r'name="sid" value="([^"]+)"', page)[1]
    w.client.post("/x/bnk-1/play/pick", data={"sid": sid, "qid": "bnk-1", "pick": "A"})
    w.client.post("/x/bnk-1/q/bnk-1/note", data={"text": "Mine"})
    w.client.post("/x/bnk-1/q/bnk-1/flag", data={"to": "on"})
    w.upload(bank(question(1, number=5), question(2)))  # leaves a changed: mark in kv
    before = w.rows()
    assert before["answers"] and before["srs"] and before["sessions"]
    r = w.client.post("/banks/bnk-1/remove", data={"confirmed": "0"})
    assert "Remove BNK-1? That deletes its 2 questions" in r.text
    assert "your 1 answer," in r.text
    assert w.rows() == before
    r = w.client.post(
        "/banks/bnk-1/remove", data={"confirmed": "1", "mark": confirm_mark(r.text)}
    )
    assert (r.status_code, r.headers["location"]) == (303, "/banks")
    assert w.rows() == alone
    assert w.client.get("/x/bnk-1").status_code == 404


def test_replacing_an_image_with_one_the_same_size_needs_fresh_confirmation(w):
    # Two one-pixel GIFs with different first palette entries.
    black = bytes.fromhex(
        "47494638396101000100800000000000ffffff2c00000000010001000002024401003b"
    )
    red = black[:13] + b"\xff" + black[14:]
    path = "/banks/bnk-1/remove"
    w.upload(bank(question(1, images=["dot.gif"])))
    w.images(("dot.gif", black))
    assert store.image(w.db, "bnk-1", "dot.gif") == ("image/gif", black)
    old = confirm_mark(w.client.post(path, data={"confirmed": "0"}).text)

    w.images(("dot.gif", red))
    response = w.client.post(path, data={"confirmed": "1", "mark": old})
    assert "This exam changed since you were asked." in response.text
    assert store.image(w.db, "bnk-1", "dot.gif") == ("image/gif", red)

    fresh = confirm_mark(response.text)
    assert (
        w.client.post(path, data={"confirmed": "1", "mark": fresh}).status_code == 303
    )
    assert store.image(w.db, "bnk-1", "dot.gif") is None
    assert w.rows()["kv"] == []


def test_a_rolled_back_image_upload_keeps_the_original_confirmation(w):
    path = "/banks/bnk-1/remove"
    w.upload(bank(question(1)))
    w.images(("a.png", PNG))
    mark = confirm_mark(w.client.post(path, data={"confirmed": "0"}).text)
    with w.db.tx() as c:
        store.put_image(c, "bnk-1", "a.png", "image/png", PNG + b"x")
        c.rollback()
    assert store.image(w.db, "bnk-1", "a.png") == ("image/png", PNG)
    response = w.client.post(path, data={"confirmed": "1", "mark": mark})
    assert response.status_code == 303


@pytest.mark.parametrize("later", ["note", "bank", "image"])
def test_a_removal_confirmed_after_a_change_is_asked_again(w, later):
    w.upload(bank(question(1)))
    r = w.client.post("/banks/bnk-1/remove", data={"confirmed": "0"})
    mark = confirm_mark(r.text)
    if later == "note":
        w.client.post("/x/bnk-1/q/bnk-1/note", data={"text": "Mine"})
    elif later == "image":
        w.images(("a.png", PNG))
    else:
        w.upload(bank(question(1), question(2)))
    before = w.rows()
    r = w.client.post("/banks/bnk-1/remove", data={"confirmed": "1", "mark": mark})
    assert "This exam changed since you were asked." in r.text
    assert w.rows() == before
    with w.db.tx() as c:
        assert store.bank(store.Conn(c), "bnk-1") is not None
