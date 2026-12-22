# pylint: disable=redefined-outer-name,missing-function-docstring,import-error,wrong-import-order
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""The search boxes above the questions, the review queue and the exams. Every question is
invented."""

import copy

import pytest
from examprep import store
from test_phone import BANK, CODE, World, ok


@pytest.fixture
def w(tmp_path, monkeypatch):
    """The invented exam with 120 more questions, so the last ones are past the first page."""
    world = World(tmp_path, monkeypatch)
    bank = copy.deepcopy(BANK)
    waiting = next(q for q in bank["questions"] if q["id"] == "enb-5")
    for n in range(100, 220):
        more = copy.deepcopy(waiting)
        more |= {"id": f"enb-{n}", "number": n, "stemHtml": f"<p>Filler {n}</p>"}
        bank["questions"].append(more)
    # a transcription with gaps must not stop the list
    bank["questions"][-2]["enrichment"]["interactive"] = {
        "context": None,
        "items": [None, {"label": None, "options": 1}, {"options": ["LAN\\Bridge"]}],
    }
    bank["questions"][-3]["enrichment"]["interactive"] = []
    bank["questions"][-1]["stemHtml"] = "<p>Pick the Z&uuml;rich <b>Gateway</b></p>"
    with world.db.tx() as c:
        store.import_bank(c, bank, "2026-01-03T08:00:00.000Z")
    world.put(f"/exams/{CODE}/questions/enb-150/note", {"seen": "", "text": "Résumé"})
    return world


@pytest.mark.parametrize("path", ["questions", "review"])
@pytest.mark.parametrize(
    "q,ids",
    [
        ("GATEWAY zurich", ["enb-219"]),
        ("lan\\bridge", ["enb-218"]),
        ("resume", ["enb-150"]),  # the note kept on it
        ("#219", ["enb-219"]),
        ("zurich filler", []),
    ],
)
def test_a_search_reads_every_page(w, path, q, ids):
    got = ok(w.get(f"/exams/{CODE}/{path}", q=q))
    assert [r["id"] for r in got["items"]] == ids
    assert got["empty"] == (None if ids else f"No question matches “{q}”.")


def test_the_options_of_a_question_in_parts_are_searched(w):
    got = ok(w.get(f"/exams/{CODE}/questions", q="ospf area"))
    assert len(got["items"]) == 1


def test_the_exams_are_found_by_code_and_title(w):
    title = ok(w.get("/exams"))["items"][0]["title"]
    assert len(ok(w.get("/exams", q=f"{CODE[:3].upper()} {title}"))["items"]) == 1
    none = ok(w.get("/exams", q=f"{CODE} nowhere"))
    assert none["items"] == []
    assert none["empty"]["title"] == f"No exam matches “{CODE} nowhere”."


def test_the_pages_have_their_boxes(w):
    page = w.client.get(f"/x/{CODE}/browse?filter=unseen&q=zurich").text
    assert 'data-live="head results"' in page and "enb-219" in page
    assert "filter=wrong&amp;q=zurich" in page or "q=zurich&amp;filter=wrong" in page
    empty = w.client.get(f"/x/{CODE}/browse?q=nowhere").text
    assert "No question matches “nowhere”." in empty and 'id="results"' in empty
    assert 'data-find="exams"' in w.client.get("/").text
    for q in (
        "zurich gateway",
        "%23219",
    ):  # words past the row's first 120 letters count too
        page = w.client.get(f"/x/{CODE}/review?q={q}").text
        assert 'data-live="results"' in page and page.count("/review/enb-") == 1, q
    empty = w.client.get(f"/x/{CODE}/review?q=nowhere").text
    assert "No question matches “nowhere”." in empty and 'id="results"' in empty


def test_a_number_too_long_to_be_one_finds_nothing(w):
    assert ok(w.get(f"/exams/{CODE}/review", q="9" * 5000))["items"] == []
