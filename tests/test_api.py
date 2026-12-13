# pylint: disable=redefined-outer-name,missing-function-docstring,wrong-import-order,line-too-long
# (pytest fixtures; test names are the docs; isort puts the app package with third-party imports)
"""The importer's two PUT routes answer, and store, what the TypeScript ones do.

``tests/session-oracle.json`` also holds the importer cases: ``tests/py/gen-session-oracle.mjs`` (removed
with the TypeScript app, last present at 4a74fb1) sent
each to the real TypeScript app (``server/app.ts`` through Hono) on an empty database and records the
status, the JSON body and the rows left behind (``exams``, ``questions`` with their JSON text,
``reviews``, ``images``). They are replayed here against a real file-backed database. The upload key
is made at run time.

Deviations from the TypeScript, listed in ``DEVIATIONS``: input it answers 500 to (or, for a
question with no id, stores a question with a NULL id) is a 400 here and changes nothing.
"""

import json
import secrets
import sqlite3
from pathlib import Path

import pytest
from examprep.api import sniff_image
from examprep.config import Settings
from examprep.web import create_app
from fastapi.testclient import TestClient

HERE = Path(__file__).parent
ORACLE = json.loads((HERE / "session-oracle.json").read_text(encoding="utf-8"))
CASES = ORACLE["cases"]
DEVIATIONS = {
    "body is not JSON": 400,
    "body is null": 400,
    "no importedAt": 400,
    "a question has no id": 400,
}


@pytest.fixture(scope="module")
def upload_key():
    return secrets.token_hex(16)


def headers(kind: str, upload_key: str) -> dict:
    return {
        "none": {},
        "ok": {"authorization": f"Bearer {upload_key}"},
        "raw": {"authorization": upload_key},
        "same": {"authorization": f"Bearer {upload_key[::-1]}"},
        "short": {"authorization": "Bearer x"},
    }[kind]


def make(tmp_path: Path, upload_key: str, base_url="http://localhost"):
    path = tmp_path / "api.db"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("EXAMPREP_DB", str(path))
        mp.setenv("EXAMPREP_UPLOAD_KEY", upload_key)
        app = create_app(Settings.load())
    return path, TestClient(app, base_url=base_url)


def stored(path: Path) -> dict:
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row

    def rows(sql):
        return [dict(r) for r in c.execute(sql)]

    try:
        return {
            "exams": rows(
                "SELECT code, meta, imported_at AS importedAt FROM exams ORDER BY code"
            ),
            "questions": rows(
                "SELECT id, exam, number, data, archived FROM questions ORDER BY id"
            ),
            "reviews": rows(
                "SELECT question_id AS questionId, status, items FROM reviews ORDER BY question_id"
            ),
            "images": rows(
                "SELECT exam, name, mime, hex(bytes) AS hex FROM images ORDER BY exam, name"
            ),
        }
    finally:
        c.close()


EMPTY: dict[str, list] = {"exams": [], "questions": [], "reviews": [], "images": []}


@pytest.fixture(scope="module")
def replayed(tmp_path_factory, upload_key):
    """Every importer case sent in order to one app; the response and stored rows after each."""
    path, client = make(tmp_path_factory.mktemp("api"), upload_key)
    out, before = [], EMPTY
    for case in CASES:
        if case.get("sql") == "review":
            c = sqlite3.connect(path)
            c.execute(
                "INSERT OR REPLACE INTO reviews (question_id, user_id, status, items, at)"
                " VALUES ('h1', 1, ?, NULL, ?)",
                (case["status"], case["at"]),
            )
            c.commit()
            c.close()
            out.append((None, stored(path), before))
        else:
            body = None
            if "bytes" in case:
                body = bytes(case["bytes"])
            elif "raw" in case:
                body = case["raw"].encode()
            elif "body" in case:
                body = json.dumps(case["body"]).encode()
            hdrs = headers(case["auth"], upload_key) | (
                {"content-type": case["type"]} if "type" in case else {}
            )
            r = client.put(case["path"], content=body, headers=hdrs)
            out.append((r, stored(path), before))
        before = out[-1][1]
    return out, client, path


def test_every_importer_case_answers_as_the_typescript_does(replayed):
    out, _, _ = replayed
    for case, (r, _, _) in zip(CASES, out):
        if r is None:
            continue
        want = DEVIATIONS.get(case["name"], case["status"])
        assert r.status_code == want, case["name"]
        if case["name"] in DEVIATIONS:
            assert r.json() == {"error": "bad payload"}
        elif case["json"] is not None:
            assert r.json() == case["json"], case["name"]


def test_every_importer_case_leaves_the_rows_the_typescript_left(replayed):
    out, _, _ = replayed
    for case, (_, got, before) in zip(CASES, out):
        # a refused or failed call changes nothing; the TypeScript's own failures rolled back too,
        # except that it stored a question with a NULL id
        want = before if case["name"] in DEVIATIONS else case["after"]
        assert got == want, case["name"]


def test_the_cases_cover_the_ones_that_matter():
    names = {c["name"] for c in CASES}
    assert {
        "no key",
        "wrong key, same length",
        "wrong key, other length",
        "first import",
        "re-import merges by id and archives the missing",
        "changed transcription drops the review",
        "html sent as a png",
    } <= names
    statuses = {c.get("status") for c in CASES}
    assert {
        200,
        400,
        401,
        404,
        415,
        500,
    } <= statuses  # 500 is the TypeScript's, see DEVIATIONS


def test_a_bad_import_is_one_transaction_and_changes_nothing(replayed, upload_key):
    _, client, path = replayed
    before = stored(path)
    bad = {
        "exam": {"code": "xx-100", "settings": {}},
        "importedAt": "2026-10-09T00:00:00Z",
        "questions": [{"id": "n1", "number": 1}, {"id": "n2", "number": "two"}],
    }
    r = client.put(
        "/api/exams/xx-100",
        content=json.dumps(bad),
        headers=headers("ok", upload_key),
    )
    assert r.status_code == 400
    assert stored(path) == before


def test_served_images_are_what_the_typescript_serves(replayed):
    _, client, _ = replayed
    for want in ORACLE["served"]:
        r = client.get(f"/img/xx-100/{want['name']}")
        assert r.status_code == want["status"], want["name"]
        if want["status"] == 200:
            assert r.headers["content-type"] == want["type"]
            assert r.headers["x-content-type-options"] == want["nosniff"]
            # The same day as the earlier app, and the shared library's check after it.
            assert r.headers["cache-control"] == want["cache"] + ", must-revalidate"
            assert r.content.hex() == want["hex"]


def test_with_no_key_set_every_upload_is_refused(tmp_path):
    _, client = make(tmp_path, "")
    for auth in ({}, {"authorization": "Bearer "}, {"authorization": ""}):
        r = client.put(
            "/api/exams/xx-100",
            content=json.dumps({"exam": {"code": "xx-100"}, "questions": []}),
            headers=auth,
        )
        assert r.status_code == 401


def test_uploads_need_no_browser_headers_but_the_host_is_checked(tmp_path, upload_key):
    # the importer is a program with a key, not a browser: it sends no same-origin proof, but it
    # comes by the public name like everything else (the host check is the middleware's)
    png = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
    foreign = headers("ok", upload_key) | {"origin": "https://elsewhere.example"}
    _, client = make(tmp_path, upload_key)
    r = client.put("/api/exams/xx-100/images/a.png", content=png, headers=foreign)
    assert r.status_code == 200 and r.json() == {"ok": True}
    _, other = make(tmp_path, upload_key, base_url="http://10.1.2.3")
    r = other.put("/api/exams/xx-100/images/a.png", content=png, headers=foreign)
    assert r.status_code == 400 and r.text == "Invalid host"


def test_a_code_with_a_trailing_newline_is_not_an_exam_code(tmp_path, upload_key):
    _, client = make(tmp_path, upload_key)
    for path in ("/api/exams/xx-100%0A", "/api/exams/xx-100%0A/images/a.png"):
        r = client.put(path, content=b"{}", headers=headers("ok", upload_key))
        assert r.status_code == 400, path
    page = client.get("/x/xx-100%0A")
    assert page.status_code == 404


@pytest.mark.parametrize(
    "data, want",
    [
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"\xff\xd8\xff", "image/jpeg"),
        (b"GIF89a", "image/gif"),
        (b"RIFF\x01\x02\x03\x04WEBP", "image/webp"),
        (b"RIFF\x01\x02\x03\x04AVI ", None),
        (b"\x89PNG", None),
        (b"", None),
        (b"<svg xmlns=", None),
    ],
)
def test_the_type_comes_from_the_bytes(data, want):
    assert sniff_image(data) == want
