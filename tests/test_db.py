# pylint: disable=redefined-outer-name,missing-function-docstring,duplicate-code,line-too-long
# (pytest fixtures; test names are the docs; the original DDL is copied on purpose)
"""The Python code opens the file the TypeScript app wrote and changes only what is listed here.

Listed change: the ``kv`` table (and its automatic primary-key index) that fieldkit's DB adds.
Nothing else: no table, column, index or journal setting differs. ``TS_SCHEMA`` is copied from
``openDb`` in ``server/db.ts`` (its own PRAGMAs included) and ``TS_ALTER`` is its ``email`` step.
"""

import os
import sqlite3
from pathlib import Path

import pytest
from examprep import config, db

TS_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  issuer TEXT NOT NULL,
  subject TEXT NOT NULL,
  name TEXT,
  UNIQUE (issuer, subject)
);
INSERT OR IGNORE INTO users (id, issuer, subject, name) VALUES (1, 'local', 'local', 'Local');
CREATE TABLE IF NOT EXISTS auth_sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exams (
  code TEXT PRIMARY KEY,
  meta TEXT NOT NULL,
  imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS questions (
  id TEXT PRIMARY KEY,
  exam TEXT NOT NULL REFERENCES exams(code),
  number INTEGER NOT NULL,
  data TEXT NOT NULL,
  archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS images (
  exam TEXT NOT NULL,
  name TEXT NOT NULL,
  mime TEXT NOT NULL,
  bytes BLOB NOT NULL,
  PRIMARY KEY (exam, name)
);
CREATE TABLE IF NOT EXISTS answers (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  question_id TEXT NOT NULL,
  exam TEXT NOT NULL,
  mode TEXT NOT NULL,
  given TEXT NOT NULL,
  correct INTEGER NOT NULL,
  at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS answers_user ON answers (user_id, exam);
CREATE TABLE IF NOT EXISTS srs (
  user_id INTEGER NOT NULL REFERENCES users(id),
  question_id TEXT NOT NULL,
  exam TEXT NOT NULL,
  card TEXT NOT NULL,
  due TEXT NOT NULL,
  at TEXT NOT NULL,
  PRIMARY KEY (user_id, question_id)
);
CREATE TABLE IF NOT EXISTS overrides (
  user_id INTEGER NOT NULL REFERENCES users(id),
  question_id TEXT NOT NULL,
  answer TEXT,
  at TEXT NOT NULL,
  PRIMARY KEY (user_id, question_id)
);
CREATE TABLE IF NOT EXISTS notes (
  user_id INTEGER NOT NULL REFERENCES users(id),
  question_id TEXT NOT NULL,
  text TEXT NOT NULL,
  at TEXT NOT NULL,
  PRIMARY KEY (user_id, question_id)
);
CREATE TABLE IF NOT EXISTS flags (
  user_id INTEGER NOT NULL REFERENCES users(id),
  question_id TEXT NOT NULL,
  flagged INTEGER NOT NULL,
  at TEXT NOT NULL,
  PRIMARY KEY (user_id, question_id)
);
CREATE TABLE IF NOT EXISTS sessions (
  user_id INTEGER NOT NULL REFERENCES users(id),
  exam TEXT NOT NULL,
  data TEXT,
  at TEXT NOT NULL,
  PRIMARY KEY (user_id, exam)
);
CREATE TABLE IF NOT EXISTS resets (
  user_id INTEGER NOT NULL REFERENCES users(id),
  exam TEXT NOT NULL,
  at TEXT NOT NULL,
  PRIMARY KEY (user_id, exam)
);
CREATE TABLE IF NOT EXISTS results (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  exam TEXT NOT NULL,
  at TEXT NOT NULL,
  total INTEGER NOT NULL,
  correct INTEGER NOT NULL,
  seconds INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
  question_id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  status TEXT NOT NULL,
  items TEXT,
  at TEXT NOT NULL
);
"""
TS_ALTER = "ALTER TABLE users ADD COLUMN email TEXT"
ADDED = {"kv", "sqlite_autoindex_kv_1"}


def ts_open(path: Path) -> None:
    """What ``openDb`` does to a file: the schema, then the email column."""
    c = sqlite3.connect(path)
    c.executescript(TS_SCHEMA)
    c.execute(TS_ALTER)
    c.commit()
    c.close()


def snapshot(path: Path) -> dict:
    """Everything a reader of the file could tell apart: DDL text, columns, indexes, FKs, journal."""
    c = sqlite3.connect(path)
    master = {
        r[1]: r
        for r in c.execute("SELECT type, name, tbl_name, sql FROM sqlite_master")
    }
    tables = [n for n, r in master.items() if r[0] == "table"]
    out = {
        "master": master,
        "columns": {t: c.execute(f"PRAGMA table_info({t})").fetchall() for t in tables},
        "indexes": {t: c.execute(f"PRAGMA index_list({t})").fetchall() for t in tables},
        "fks": {
            t: c.execute(f"PRAGMA foreign_key_list({t})").fetchall() for t in tables
        },
        "journal_mode": c.execute("PRAGMA journal_mode").fetchone()[0],
    }
    c.close()
    return out


def without_added(s: dict) -> dict:
    return {
        k: (
            {n: v for n, v in x.items() if n not in ADDED} if isinstance(x, dict) else x
        )
        for k, x in s.items()
    }


@pytest.fixture
def ts_file(tmp_path: Path) -> Path:
    p = tmp_path / "examprep.db"
    ts_open(p)
    c = sqlite3.connect(p)
    c.execute("INSERT INTO exams VALUES ('AZ-104', '{}', '2026-01-01')")
    c.execute("INSERT INTO questions VALUES ('q1', 'AZ-104', 1, '{}', 0)")
    c.execute(
        "INSERT INTO answers VALUES ('s:q1', 1, 'q1', 'AZ-104', 'study', '[]', 1, 't')"
    )
    c.execute("UPDATE users SET email = 'me@example.com' WHERE id = 1")
    c.commit()
    c.close()
    return p


def test_opening_changes_nothing_but_kv(ts_file: Path):
    before = snapshot(ts_file)
    assert (
        before["journal_mode"] == "wal"
    )  # the TypeScript app already runs the file in WAL
    db.open_db(ts_file)
    after = snapshot(ts_file)
    assert set(after["master"]) - set(before["master"]) == ADDED
    assert [r[1] for r in after["columns"]["kv"]] == ["key", "value"]
    assert without_added(after) == before


def test_second_open_changes_nothing(ts_file: Path):
    db.open_db(ts_file)
    once = snapshot(ts_file)
    db.open_db(ts_file)
    assert snapshot(ts_file) == once


def test_rows_survive(ts_file: Path):
    d = db.open_db(ts_file)
    assert d.one("SELECT email FROM users WHERE id = 1")["email"] == "me@example.com"
    assert d.one("SELECT count(*) AS n FROM answers")["n"] == 1
    assert (
        d.one("SELECT count(*) AS n FROM users")["n"] == 1
    )  # the seed row is not doubled


def test_fresh_python_file_matches_fresh_typescript_file(tmp_path: Path):
    ts_open(tmp_path / "ts.db")
    db.open_db(tmp_path / "py.db")
    assert without_added(snapshot(tmp_path / "py.db")) == snapshot(tmp_path / "ts.db")


def test_old_image_can_still_open_the_file(ts_file: Path):
    """Rollback: the TypeScript schema script runs clean on the touched file and changes nothing."""
    db.open_db(ts_file)
    before = snapshot(ts_file)
    c = sqlite3.connect(ts_file)
    c.executescript(TS_SCHEMA)
    cols = [r[1] for r in c.execute("PRAGMA table_info(users)")]
    c.close()
    assert "email" in cols  # so openDb skips its ALTER
    assert snapshot(ts_file) == before


def ts_db_path(env: dict) -> Path:
    """server/main.ts: process.env.EXAMPREP_DB ?? "./data/examprep.db"."""
    return Path(env.get("EXAMPREP_DB", "./data/examprep.db"))


def test_db_path_prefers_examprep_db(tmp_path: Path, monkeypatch):
    # The image sets EXAMPREP_DB=/data/examprep.db; the cluster manifest does not override it.
    target = tmp_path / "vol" / "examprep.db"
    monkeypatch.setenv("EXAMPREP_DB", str(target))
    monkeypatch.setenv("EXAMPREP_DATA", str(tmp_path / "other"))
    monkeypatch.setenv("EXAMPREP_UPLOAD_KEY", "k")
    s = config.Settings.load()
    assert s.db_path == ts_db_path({"EXAMPREP_DB": str(target)}) == target
    assert s.upload_key == "k"


def test_db_path_with_neither_is_the_typescript_default(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EXAMPREP_DB", raising=False)
    monkeypatch.delenv("EXAMPREP_DATA", raising=False)
    assert config.Settings.load().db_path == ts_db_path({}) == Path("data/examprep.db")


def test_db_path_with_only_data_dir(tmp_path: Path, monkeypatch):
    # The TypeScript ignores EXAMPREP_DATA (it would use ./data/examprep.db); Python honours it.
    # No deployment sets it without EXAMPREP_DB, so this is the one listed difference.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EXAMPREP_DB", raising=False)
    monkeypatch.setenv("EXAMPREP_DATA", str(tmp_path / "d"))
    s = config.Settings.load()
    assert s.db_path == tmp_path / "d" / "examprep.db"
    assert s.db_path != ts_db_path({})


def test_load_with_db_set_makes_no_data_dir(tmp_path: Path, monkeypatch):
    cwd = tmp_path / "app"
    cwd.mkdir()
    vol = tmp_path / "vol"
    vol.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("EXAMPREP_DB", str(vol / "examprep.db"))
    monkeypatch.delenv("EXAMPREP_DATA", raising=False)
    cwd.chmod(0o500)  # the image's /app: not writable
    try:
        s = config.Settings.load()
    finally:
        cwd.chmod(0o700)
    assert s.db_path == vol / "examprep.db"
    assert not (cwd / "data").exists()
    assert "EXAMPREP_DATA" not in os.environ


def test_open_db_makes_the_parent_directory(tmp_path: Path, monkeypatch):
    target = tmp_path / "new" / "dir" / "examprep.db"
    monkeypatch.setenv("EXAMPREP_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("EXAMPREP_DB", str(target))
    db.open_db(config.Settings.load().db_path)
    assert target.is_file()
