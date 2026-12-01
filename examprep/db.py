"""The live schema, opened through fieldkit.

The script is the TypeScript app's ``db.ts`` schema, statement for statement, so the existing file
opens as is. ``DB`` adds only the ``kv`` table; nothing is renamed or dropped, which keeps the old
image able to open the file. The two PRAGMAs of ``db.ts`` are set by ``DB.tx`` on every connection.
"""

# pylint: disable=duplicate-code  # the test file holds the original DDL on purpose
from __future__ import annotations

import sqlite3
from pathlib import Path

from fieldkit.db import DB, add_column  # type: ignore[import-untyped,import-not-found]

SCHEMA = """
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


def migrate(c: sqlite3.Connection) -> None:
    """Columns added after the first release."""
    add_column(c, "users", "email", "TEXT")  # db.ts adds it the same way


def open_db(path: Path | str) -> DB:
    """Open (or create) the file with the live schema, making its directory as main.ts does."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return DB(path, SCHEMA, migrate)
