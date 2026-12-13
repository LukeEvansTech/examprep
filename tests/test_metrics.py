# pylint: disable=missing-function-docstring,wrong-import-order
# (test names are the docs; isort puts the app package with third-party imports)
"""``/metrics`` answers to any scraper, shows three figures and nothing about a person."""

import logging
import os
import sqlite3
from pathlib import Path

import pytest
from examprep import store
from examprep.config import Settings
from examprep.web import create_app
from fastapi.testclient import TestClient
from fieldkit import clients  # type: ignore[import-untyped,import-not-found]

POD = "http://10.1.2.3:8080"  # the cluster scrapes by pod IP, not a name the pages answer to
NAME = "Zed Unmistakable"


def make(path: Path):
    with pytest.MonkeyPatch.context() as mp:
        for name in [k for k in os.environ if k.startswith("EXAMPREP_")]:
            mp.delenv(name)
        mp.setenv("EXAMPREP_DB", str(path))
        return create_app(Settings.load())


def seed(path: Path) -> None:
    c = sqlite3.connect(path)
    c.execute("UPDATE users SET name = ? WHERE id = 1", (NAME,))
    c.execute("INSERT INTO exams (code, meta, imported_at) VALUES ('t-1', '{}', 'x')")
    for i, archived in enumerate((0, 0, 1)):
        c.execute(
            "INSERT INTO questions (id, exam, number, data, archived)"
            " VALUES (?, 't-1', ?, '{}', ?)",
            (f"q{i}", i, archived),
        )
    c.execute(
        "INSERT INTO sessions (user_id, exam, data, at) VALUES (1, 't-1', '{}', 'x')"
    )
    c.execute(
        "INSERT INTO sessions (user_id, exam, data, at) VALUES (1, 't-2', NULL, 'x')"
    )
    c.execute(  # finished, results page not yet dismissed: not in progress
        "INSERT INTO sessions (user_id, exam, data, at)"
        " VALUES (1, 't-3', '{\"finished\": true}', 'x')"
    )
    c.execute(
        "INSERT INTO answers (id, user_id, question_id, exam, mode, given, correct, at)"
        " VALUES ('a1', 1, 'q0', 't-1', 'study', '[]', 1, '2026-11-02T09:00:00Z')"
    )
    c.execute(
        "INSERT INTO results (id, user_id, exam, at, total, correct, seconds)"
        " VALUES ('r1', 1, 't-1', '2026-11-03T09:00:00Z', 1, 1, 5)"
    )
    c.commit()
    c.close()


def test_empty_database_answers_with_zeros(tmp_path):
    r = TestClient(make(tmp_path / "e.db"), base_url=POD).get("/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert "examprep_questions_loaded 0\n" in r.text
    assert "examprep_sessions_in_progress 0\n" in r.text
    assert "examprep_last_activity_timestamp_seconds 0\n" in r.text
    assert "examprep_info{" in r.text


def test_open_under_an_unknown_host_while_pages_are_not(tmp_path):
    c = TestClient(make(tmp_path / "h.db"), base_url="http://evil.example")
    assert c.get("/metrics").status_code == 200
    assert c.get("/").status_code == 400


def test_gauges_read_seeded_rows_and_name_nobody(tmp_path):
    path = tmp_path / "s.db"
    app = make(path)
    seed(path)
    text = TestClient(app, base_url=POD).get("/metrics").text
    assert "examprep_questions_loaded 2\n" in text
    assert "examprep_sessions_in_progress 1\n" in text
    assert (
        "examprep_last_activity_timestamp_seconds 1793696400\n" in text
    )  # 2026-11-03T09:00Z
    assert "Zed" not in text and "t-1" not in text and "q0" not in text


def test_a_failing_read_still_answers_and_warns_once(tmp_path, monkeypatch, caplog):
    def broken(_db):
        raise sqlite3.OperationalError("secret row contents")

    monkeypatch.setattr(store, "gauges", broken)
    c = TestClient(make(tmp_path / "f.db"), base_url=POD)
    with caplog.at_level(logging.WARNING, logger="examprep"):
        first, second = c.get("/metrics"), c.get("/metrics")
    assert first.status_code == second.status_code == 200
    assert (
        "examprep_info{" in first.text and "examprep_questions_loaded" not in first.text
    )
    assert len(caplog.records) == 1 and "secret" not in caplog.text


def test_a_quote_in_the_version_does_not_void_the_scrape(tmp_path):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APP_VERSION", 'dev"local\\x')
        app = make(tmp_path / "v.db")
    text = TestClient(app, base_url=POD).get("/metrics").text
    assert 'examprep_info{version="dev\\"local\\\\x"} 1\n' in text


def test_phone_versions_are_counted_and_a_browser_is_not(tmp_path):
    clients.reset()  # in memory and per process: other tests' calls must not show
    c = TestClient(make(tmp_path / "p.db"), base_url="http://localhost")
    browser = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15"
    assert c.get("/api/v1/status", headers={"user-agent": browser}).status_code == 200
    assert "examprep_phone_" not in c.get("/metrics").text
    phone = "Examprep/0.2.3 (10; iOS 26.1)"
    assert c.get("/api/v1/status", headers={"user-agent": phone}).status_code == 200
    text = c.get("/metrics").text
    labels = 'version="0.2.3",build="10",os="26.1"'
    assert f"examprep_phone_requests_total{{{labels}}} 1\n" in text
    assert f"examprep_phone_last_seen_timestamp_seconds{{{labels}}} " in text
    clients.reset()


def test_the_series_every_app_shares_are_there(tmp_path):
    c = TestClient(make(tmp_path / "s.db"), base_url="http://localhost")
    assert 'fieldkit_build_info{app="examprep",' in c.get("/metrics").text
    token = "ab" * 32
    put = c.put(f"/api/v1/devices/{token}", json={"environment": "production"})
    assert put.status_code < 300
    text = c.get("/metrics").text
    assert "fieldkit_phones_registered 1\n" in text
    # no ledger here, so nothing claims a run or a last success
    assert "fieldkit_last_success" not in text and "fieldkit_run_" not in text
