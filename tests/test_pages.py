# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order,line-too-long
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""The read pages show what the TypeScript server serves for the same file.

``tests/fixture.sqlite`` is written by the TypeScript ``openDb``, ``importBank`` and ``sync``, and
``tests/pages-oracle.json`` holds what the TypeScript then returns for it (``db.exams()``,
``db.bank()``, ``db.state()``) and the figures its screens derive. Both were written by
``tests/py/gen-pages-oracle.mjs``, removed with the TypeScript app (last present at 4a74fb1). The fixture is synthetic: no real exam content.
"""

import html
import json
import re
import shutil
import sqlite3
from pathlib import Path

import pytest
from examprep import md, store, views
from examprep.config import Settings
from examprep.web import create_app
from fastapi.testclient import TestClient
from fieldkit import pages  # type: ignore[import-untyped,import-not-found]
from test_session import own

HERE = Path(__file__).parent
ORACLE = json.loads((HERE / "pages-oracle.json").read_text(encoding="utf-8"))
CODE = "xx-100"
PAGES = ORACLE["pages"]
HOME = "http://localhost"  # a host the pages answer to


def make_app(path: Path):
    """The app over a copy of the fixture file at ``path``."""
    shutil.copy(HERE / "fixture.sqlite", path)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("EXAMPREP_DB", str(path))
        mp.setenv("EXAMPREP_TZ", "Europe/London")
        return create_app(Settings.load())


@pytest.fixture(scope="module")
def dbfile(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("pages") / "examprep.db"


@pytest.fixture(scope="module")
def app(dbfile):
    return make_app(dbfile)


@pytest.fixture(scope="module")
def client(app):
    return TestClient(app, base_url=HOME)


def dump(path: Path) -> list[str]:
    c = sqlite3.connect(path)
    try:
        return list(c.iterdump())
    finally:
        c.close()


def text(fragment: str) -> str:
    """Visible text: inline tags vanish, block tags make a space."""
    inline = re.sub(r"</?(span|b|a|i|strong|em|code)\b[^>]*>", "", fragment)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", inline))).strip()


def table_rows(page: str) -> list[list[str]]:
    """The visible text of each body row of each table, cell by cell."""
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.DOTALL):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.DOTALL)
        if cells:
            out.append([text(c) for c in cells])
    return out


# --- the data layer is the TypeScript's, value for value ---


def test_exams_equal_the_typescript(app):
    assert store.exams(app.state.db) == ORACLE["exams"]


@pytest.mark.parametrize("code", ["xx-100", "yy-200"])
def test_bank_and_state_equal_the_typescript(app, code):
    assert store.bank(app.state.db, code) == ORACLE["banks"][code]
    assert store.state(app.state.db, 1, code) == ORACLE["states"][code]


def test_archived_questions_are_not_in_the_bank(app):
    ids = [q["id"] for q in store.bank(app.state.db, CODE)["questions"]]
    assert "199" not in ids and len(ids) == 11


def test_unknown_exam_has_no_bank(app):
    assert store.bank(app.state.db, "nope") is None


# --- what each page works out ---


def exam_view(app):
    return views.exam_page(
        store.bank(app.state.db, CODE),
        store.state(app.state.db, 1, CODE),
        "Europe/London",
    )


def test_exam_page_figures_equal_the_typescript(app):
    got = exam_view(app)
    # the attempt's own time, which the web page shows in full; the TypeScript had none
    assert all(h.pop("at") for h in got["history"])
    assert all(h.pop("seconds") is not None for h in got["history"])
    assert got == PAGES["exam"]


def test_history_dates_are_read_in_the_configured_zone(app):
    # 23:30 UTC on 8 October is already the 9th in London; September is "Sept" as ICU spells it
    assert [r["date"] for r in exam_view(app)["history"]] == [
        "9 Oct",
        "15 Sept",
        "29 Mar",
        "2 Jan",
    ]
    assert views.short_date("2026-10-08T23:30:00Z", "UTC") == "8 Oct"


@pytest.mark.parametrize(
    "case", PAGES["browse"], ids=lambda c: f"{c['filter']}|{c['query']!r}"
)
def test_browse_rows_equal_the_typescript(app, case):
    b, st = store.bank(app.state.db, CODE), store.state(app.state.db, 1, CODE)
    got = views.browse(b, st, case["filter"], case["query"])
    # TypeScript dropped "&lt;" and read no note or "code <here>", so it found no "<" at all
    if case["query"] == "a < b":
        shows = {
            x["id"]
            for x in b["questions"]
            if "&lt;" in str(x) or "code <here>" in str(x)
        }
        every = views.browse(b, st, case["filter"], "")
        assert got == [r for r in every if r["id"] in shows] and not case["rows"]
        return
    assert got == case["rows"]


def test_question_panels_equal_the_typescript(app):
    b, st = store.bank(app.state.db, CODE), store.state(app.state.db, 1, CODE)
    assert len(b["questions"]) == len(PAGES["questions"]) == 11
    for q in b["questions"]:
        want = PAGES["questions"][q["id"]]
        got = views.question(q, st)
        assert got.pop("communitySummary") is None  # newer than the TypeScript app
        explanation = (q.get("enrichment") or {}).get("explanation")
        assert got == {k: v for k, v in want.items() if k != "explanation"}, q["id"]
        assert (md.md(explanation) if explanation else None) == want["explanation"]


# --- the pages show those figures ---


def test_exam_list_page(client):
    page = client.get("/").text
    assert table_rows(page) == [
        [
            f"{e['code'].upper()}",
            e["title"],
            f"{e['count']} of {e['totalOnSite']} questions imported",
        ]
        for e in ORACLE["exams"]
    ]
    assert "<title>Exams · Examprep</title>" in page


def test_exam_page_shows_the_figures(client):
    page = client.get(f"/x/{CODE}").text
    ex = PAGES["exam"]
    tiles = re.findall(
        r'<span class="label">(.*?)</span><span class="value num">(.*?)</span>', page
    )
    assert " ".join(f"{k} {v}" for k, v in tiles) == (
        f"Seen {ex['stats']['seen']}/{ex['stats']['total']} Last-try accuracy {ex['stats']['pct']}%"
        f" Due {ex['stats']['due']} Weak {ex['stats']['weak']}"
    )
    topics = table_rows(page.split("Exam history")[0])
    assert topics == [
        [t["name"], f"{t['seen']}/{t['total']}"]
        + [
            (
                "—"
                if t["pct"] is None
                else f"{t['pct']}% {'Pass' if t['cls'] == 'ok' else 'Below pass mark'}"
            )
        ]
        for t in ex["topics"]
    ]
    assert table_rows(page.split("Exam history")[1]) == [
        [
            pages.local(h["at"], "Europe/London"),
            f"{h['correct']}/{h['total']} {h['pct']}%",
            "Pass" if h["cls"] == "ok" else "Fail",
            pages.duration(h["seconds"]),
        ]
        for h in views.exam_page(
            store.bank(client.app.state.db, CODE),
            store.state(client.app.state.db, 1, CODE),
            "Europe/London",
        )["history"]
    ]
    assert "A weak spots session is in progress (1/3 answered)" in text(page)
    assert "<title>XX-100 · Examprep</title>" in page
    assert "Fictional exam XX-100" in page and "imported Fri 9 Oct 2026" in text(page)


def test_browse_page_lists_the_rows(client):
    for case in PAGES["browse"]:
        if case["query"] not in ("", "option") or case["filter"] not in (
            "all",
            "wrong",
            "notes",
        ):
            continue
        page = client.get(
            f"/x/{CODE}/browse", params={"filter": case["filter"], "q": case["query"]}
        ).text
        got = [(r[0], r[2]) for r in table_rows(page)]
        assert got == [(f"Q{r['number']}", r["text"]) for r in case["rows"]], case
        assert "<title>Questions in XX-100 · Examprep</title>" in page
        assert f"{len(case['rows'])} of " in page and " questions</span>" in page


def test_question_page_shows_the_panel(client):
    for qid, want in PAGES["questions"].items():
        page = client.get(f"/x/{CODE}/q/{qid}").text
        shown = text(page)
        assert want["badge"] in shown, qid
        if want["want"] and "\x1f" not in want["want"]:
            assert f"Answer: {want['want']} ·" in shown, qid
        assert (
            f"Community ({want['etTotal']} vote{'' if want['etTotal'] == 1 else 's'})"
            in shown
        )
        assert f"Our votes ({want['oursTotal']})" in shown
        for letter, pct in want["community"] + want["ours"]:
            assert re.search(rf"\b{letter}\s*{pct}%", shown), (qid, letter, pct)
        if want["explanation"]:
            assert want["explanation"] in page
        if want["note"].strip():
            assert html.escape(want["note"], quote=False) in page.replace("&#34;", '"')
        assert ("Flagged" in shown) == want["flagged"]


def test_reviewed_correction_is_the_answer_shown(client):
    # Question 107's reviewed items override the transcription: the options marked are the user's
    page = client.get(f"/x/{CODE}/q/107").text
    assert re.findall(r'<li class="right">(\w+)', page) == ["No", "Off"]


def test_unreviewed_warning_follows_the_review_queue_not_the_bank(client):
    # 107 arrives unreviewed but was confirmed (and corrected) in the queue; 106 arrives
    # reviewed; 111 was never reviewed. Only 111 carries the warning, as needs_review says.
    warned = {
        qid: "has not been reviewed yet" in client.get(f"/x/{CODE}/q/{qid}").text
        for qid in ("106", "107", "111", "101")
    }
    assert warned == {"106": False, "107": False, "111": True, "101": False}
    assert warned["111"] == PAGES["questions"]["111"]["needsReview"]
    assert not PAGES["questions"]["107"]["needsReview"]


def test_hotspot_with_docs_disagreeing_marks_the_docs_answer(client):
    page = client.get(f"/x/{CODE}/q/106").text
    assert re.findall(r'<li class="right">(\w+)', page) == ["Yes", "Off"]
    assert "/img/xx-100/ans-106.png" in page  # the ExamTopics answer image


def test_question_navigation_and_unknowns(client):
    page = client.get(f"/x/{CODE}/q/103").text
    assert "/x/xx-100/q/102" in page and "/x/xx-100/q/104" in page
    assert (
        client.get(f"/x/{CODE}/q/199").status_code == 404
    )  # archived by the later import
    assert client.get(f"/x/{CODE}/q/nope").status_code == 404
    assert client.get("/x/nope").status_code == 404
    assert client.get("/x/NOPE/browse").status_code == 404
    assert client.get("/x/../browse").status_code == 404


def test_a_missing_page_is_the_shared_layout_and_the_api_keeps_json(client):
    r = client.get("/no-such-page", headers={"accept": "text/html"})
    assert r.status_code == 404 and r.headers["content-type"].startswith("text/html")
    # the shared base
    assert 'data-app="examprep"' in r.text and '<p class="foot">' in r.text
    assert ">All exams<" in r.text and "/design/" in r.text
    api = client.get("/api/v1/no-such-thing", headers={"accept": "text/html"})
    assert api.status_code == 404 and set(api.json()) == {"error"}


def test_a_missing_exam_or_question_names_its_own_way_back(client):
    html = {"accept": "text/html"}
    for url, label, path in (
        ("/x/nope", "All exams", "/"),
        (f"/x/{CODE}/q/nope", "Questions", f"/x/{CODE}/browse"),
    ):
        r = client.get(url, headers=html)
        assert r.status_code == 404, url
        assert "<title>Page not found" in r.text, url
        assert re.search(
            rf'<a class="btn[^"]*" href="{re.escape(path)}">{label}</a>', r.text
        ), url


def test_every_page_has_the_shared_shell(client):
    for url in ("/", f"/x/{CODE}", f"/x/{CODE}/browse", f"/x/{CODE}/q/101", "/x/nope"):
        page = client.get(url).text
        assert '<html lang="en" data-app="examprep">' in page, url
        assert 'href="/design/app.css' in page and "/design/icons/examprep" in page
        assert re.search(r"<title>[^<·]+ · Examprep</title>", page), url
    for url in (
        "/design/app.css",
        "/design/icons/examprep.svg",
        "/design/icons/examprep-favicon.svg",
        "/static/examprep.css",
    ):
        assert client.get(url).status_code == 200, url


def test_the_page_background_comes_from_the_shared_sheet(client):
    shared = re.sub(r"\s+", " ", client.get("/design/app.css").text)
    assert (
        "html { min-height: 100%;" in shared
        and "background: var(--color-paper);" in shared
    )
    assert "min-height: 100dvh;" in shared
    r = client.get("/static/examprep.css")
    assert r.headers["cache-control"].startswith("private")  # the shared static rule
    own = r.text
    assert not re.search(r"^(html|body)\b", own, re.MULTILINE)


def test_empty_exam_list_and_empty_exam_draw_their_states(tmp_path):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("EXAMPREP_DB", str(tmp_path / "e.db"))
        c = TestClient(create_app(Settings.load()), base_url=HOME)
    assert "No exams uploaded yet" in c.get("/").text
    page = c.get("/x/anything").text
    assert 'class="state error"' in page and "No exam has that code" in page


def test_empty_results_say_what_belongs_there(client, dbfile):
    page = client.get(f"/x/{CODE}/browse", params={"q": "nothing matches this"}).text
    assert 'class="state"' in page and "No question matches" in page
    assert dump(dbfile)  # still readable


def test_a_failure_draws_the_error_state_not_a_trace(tmp_path):
    broken = make_app(tmp_path / "b.db")

    def boom(*_):
        raise RuntimeError("secret detail")

    broken.state.db.all = boom
    c = TestClient(broken, base_url=HOME, raise_server_exceptions=False)
    r = c.get("/")
    assert r.status_code == 500 and 'class="state error"' in r.text
    assert "secret detail" not in r.text and "Traceback" not in r.text
    assert '<a class="btn" href="/">All exams</a>' in r.text


# --- images, health ---


def test_image_is_served_as_stored(client, dbfile):
    stored = (
        sqlite3.connect(dbfile).execute("SELECT mime, bytes FROM images").fetchone()
    )
    r = client.get("/img/xx-100/stem-1.png")
    assert r.status_code == 200 and r.content == stored[1]
    assert r.headers["content-type"] == stored[0] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "private, max-age=86400, must-revalidate"
    again = client.get(
        "/img/xx-100/stem-1.png", headers={"if-none-match": r.headers["etag"]}
    )
    assert again.status_code == 304 and again.content == b""
    assert client.get("/img/xx-100/missing.png").status_code == 404


def test_sign_out_link_only_when_configured(client, tmp_path, monkeypatch):
    assert "Sign out" not in client.get("/").text
    monkeypatch.setenv("EXAMPREP_SIGN_OUT_URL", "/oauth2/logout")
    there = TestClient(make_app(tmp_path / "out.db"), base_url=HOME).get("/").text
    assert '<a href="/oauth2/logout">Sign out</a>' in there


def test_health_has_a_version(client):
    assert client.get("/health").json() == {"ok": True, "version": "0.0.0-dev"}
    assert client.get("/api/health").json() == client.get("/health").json()


# --- pages write nothing, and every route that does is a guarded POST or an importer PUT ---


def test_pages_write_nothing_and_every_writing_route_is_guarded(app, client, dbfile):
    methods = {m for r in app.routes for m in getattr(r, "methods", None) or ()}
    # DELETE is the shared route a phone forgets itself by
    assert methods <= {"GET", "HEAD", "POST", "PUT", "DELETE"}
    posts = [
        r.path for r in app.routes if "POST" in (getattr(r, "methods", None) or ())
    ]
    assert len(posts) >= 10
    for path in posts:  # a post from another site is refused by every one of them
        url = path.format(code=CODE, qid="101")
        r = client.post(url, data={}, headers={"origin": "https://other.example"})
        assert r.status_code == 403, path
    before = dump(dbfile)
    for url in (
        "/",
        f"/x/{CODE}",
        f"/x/{CODE}/browse?filter=wrong",
        f"/x/{CODE}/q/101",
        "/img/xx-100/stem-1.png",
        "/health",
    ):
        assert client.get(url).status_code == 200
    for method in (client.post, client.put, client.delete, client.patch):
        assert method(f"/x/{CODE}").status_code == 405
    assert dump(dbfile) == before


def test_no_route_lives_where_the_old_worker_caches(app):
    paths = [getattr(r, "path", "") for r in app.routes]
    assert paths and not [p for p in paths if p.startswith(("/assets", "/icon"))]


# --- text from a bank is escaped ---

HOSTILE = '<script>alert(1)</script><img src="x" onerror="alert(1)"><b onclick="x()">'


@pytest.fixture
def hostile(tmp_path):
    path = tmp_path / "h.db"
    shutil.copy(HERE / "fixture.sqlite", path)
    c = sqlite3.connect(path)
    for qid in ("101", "106"):
        data = json.loads(
            c.execute("SELECT data FROM questions WHERE id = ?", (qid,)).fetchone()[0]
        )
        data["stemHtml"] = HOSTILE + '<a href="javascript:alert(2)">link</a>'
        data["topic"] = "Topic 1, <script>alert(3)</script>"
        data["choices"] = [
            {"letter": "A", "html": HOSTILE},
            {"letter": "B", "html": "<i>ok</i>"},
        ]
        data["suggested"] = "<script>alert(4)</script>"
        data["votes"] = [
            {"answer": "<script>alert(5)</script>", "percent": 90, "votes": 9}
        ]
        e = data["enrichment"]
        e["explanation"] = (
            "<script>alert(6)</script> [x](javascript:alert(7)) [y](https://e.com/?a=1&b=2)"
        )
        e["sources"] = [
            {"title": "<script>alert(8)</script>", "url": "javascript:alert(9)"}
        ]
        e["docsAnswer"] = "<script>alert(10)</script>"
        if e.get("interactive"):
            it = e["interactive"]
            it["context"] = "<script>alert(11)</script>"
            it["items"][0]["label"] = "<script>alert(12)</script>"
            it["items"][0]["options"] = ["<script>alert(13)</script>", "No"]
        c.execute("UPDATE questions SET data = ? WHERE id = ?", (json.dumps(data), qid))
    meta = json.loads(
        c.execute("SELECT meta FROM exams WHERE code = 'xx-100'").fetchone()[0]
    )
    meta["title"] = "<script>alert(14)</script>"
    c.execute("UPDATE exams SET meta = ? WHERE code = 'xx-100'", (json.dumps(meta),))
    c.execute(
        "UPDATE notes SET text = '<script>alert(15)</script>' WHERE question_id = '102'"
    )
    c.commit()
    c.close()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("EXAMPREP_DB", str(path))
        return TestClient(create_app(Settings.load()), base_url=HOME)


def test_nothing_from_a_bank_reaches_a_page_as_markup(hostile):
    for url in (
        "/",
        f"/x/{CODE}",
        f"/x/{CODE}/browse",
        f"/x/{CODE}/q/101",
        f"/x/{CODE}/q/106",
        f"/x/{CODE}/q/102",
    ):
        page = hostile.get(url).text
        assert "<script" not in own(page), url
        assert "onerror" not in page and "onclick" not in page, url
        assert not re.search(r'(href|src)="\s*javascript', page, re.IGNORECASE), url
    shown = hostile.get(f"/x/{CODE}/q/101").text
    assert (
        "&lt;script&gt;alert(4)&lt;/script&gt;" in shown
    )  # shown as text, not dropped
    assert "&lt;script&gt;alert(14)" in hostile.get("/").text
    assert "&lt;script&gt;alert(14)" in hostile.get(f"/x/{CODE}").text
    assert "&lt;script&gt;alert(15)" in hostile.get(f"/x/{CODE}/q/102").text
    assert 'href="https://e.com/?a=1&amp;b=2"' in shown


def test_main_module_builds_the_app_and_rejects_other_commands(
    dbfile, monkeypatch, capsys
):
    from examprep import __main__ as entry  # pylint: disable=import-outside-toplevel

    monkeypatch.setenv("EXAMPREP_DB", str(dbfile))
    served = {}
    monkeypatch.setattr("uvicorn.run", lambda a, **kw: served.update(app=a, **kw))
    assert entry.main(["serve"]) == 0
    assert TestClient(served["app"]).get("/health").status_code == 200
    assert served["host"] == "127.0.0.1" and served["port"] == 8080
    assert entry.main(["nope"]) == 2 and "usage" in capsys.readouterr().err


def test_bank_tables_and_code_sit_inside_the_bank_wrapper(tmp_path):
    path = tmp_path / "t.db"
    shutil.copy(HERE / "fixture.sqlite", path)
    c = sqlite3.connect(path)
    data = json.loads(
        c.execute("SELECT data FROM questions WHERE id = '101'").fetchone()[0]
    )
    long = "x" * 300
    data["stemHtml"] = (
        f"<table><thead><tr><th>H</th></tr></thead><tr><td>c</td></tr></table><pre>{long}</pre>"
    )
    c.execute("UPDATE questions SET data = ? WHERE id = '101'", (json.dumps(data),))
    c.commit()
    c.close()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("EXAMPREP_DB", str(path))
        page = (
            TestClient(create_app(Settings.load()), base_url=HOME)
            .get(f"/x/{CODE}/q/101")
            .text
        )
    wrapped = re.search(
        r'<div class="stem bank" data-sort="off">(.*?)</div>\s*\n', page, re.DOTALL
    ).group(1)
    assert (
        "<table><thead><tr><th>H</th></tr></thead><tr><td>c</td></tr></table>"
        in wrapped
    )
    assert f"<pre>{long}</pre>" in wrapped
    assert page.count('class="text bank" data-sort="off"') == 4
    assert 'class="bank" data-sort="off">' in page
