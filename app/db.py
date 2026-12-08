"""SQLite persistence layer.

Plain sqlite3 (no ORM): the schema is small, and explicit SQL keeps the data
model easy to read. One short-lived connection per operation keeps it safe to
use from FastAPI's thread pool.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterable, Iterator

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    code TEXT DEFAULT '',
    description TEXT DEFAULT '',
    outcomes TEXT DEFAULT '[]',          -- JSON list of course outcomes (CO1..COn)
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'material', -- material | past_paper | syllabus
    unit_kind TEXT DEFAULT 'page',        -- slide | page | section
    status TEXT NOT NULL DEFAULT 'processing',
    error TEXT DEFAULT '',
    pages INTEGER DEFAULT 0,
    chunks INTEGER DEFAULT 0,
    words INTEGER DEFAULT 0,
    warnings TEXT DEFAULT '[]',
    sha256 TEXT DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ord INTEGER NOT NULL,
    page_start INTEGER,
    page_end INTEGER,
    heading TEXT DEFAULT '',
    text TEXT NOT NULL,
    words INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_chunks_course ON chunks(course_id);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(document_id);

CREATE TABLE IF NOT EXISTS topics (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    unit TEXT DEFAULT '',
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    weight REAL DEFAULT 1.0,
    keywords TEXT DEFAULT '[]',
    prerequisites TEXT DEFAULT '[]',
    ord INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS chat_sessions (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    title TEXT DEFAULT 'New chat',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    meta TEXT DEFAULT '{}',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,      -- exam | mcq_set | flashcard_deck | summary | plan | past_paper_analysis
    title TEXT NOT NULL,
    payload TEXT NOT NULL,   -- JSON
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS quiz_attempts (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    artifact_id TEXT,
    question_id TEXT,
    topic TEXT DEFAULT '',
    difficulty TEXT DEFAULT '',
    correct INTEGER NOT NULL,
    chosen TEXT DEFAULT '',
    time_ms INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS mastery (
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    topic TEXT NOT NULL,
    score REAL NOT NULL DEFAULT 0.5,
    attempts INTEGER NOT NULL DEFAULT 0,
    correct INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (course_id, topic)
);

CREATE TABLE IF NOT EXISTS flashcards (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    deck_id TEXT NOT NULL,
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    topic TEXT DEFAULT '',
    source TEXT DEFAULT '{}',
    ease REAL NOT NULL DEFAULT 2.5,
    interval_days REAL NOT NULL DEFAULT 0,
    repetitions INTEGER NOT NULL DEFAULT 0,
    due_at REAL NOT NULL,
    last_reviewed REAL
);
CREATE INDEX IF NOT EXISTS idx_cards_due ON flashcards(course_id, due_at);

CREATE TABLE IF NOT EXISTS evaluations (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    max_marks REAL NOT NULL,
    student_answer TEXT NOT NULL,
    result TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""

JSON_COLUMNS = {"outcomes", "warnings", "keywords", "prerequisites", "meta", "payload", "source", "result"}


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


def now() -> float:
    return time.time()


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


def _decode(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    for key in JSON_COLUMNS & out.keys():
        if isinstance(out[key], str):
            try:
                out[key] = json.loads(out[key])
            except json.JSONDecodeError:
                pass
    return out


def _encode(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def query(sql: str, params: Iterable[Any] = ()) -> list[dict]:
    with connect() as conn:
        return [_decode(r) for r in conn.execute(sql, tuple(params)).fetchall()]  # type: ignore[misc]


def query_one(sql: str, params: Iterable[Any] = ()) -> dict | None:
    with connect() as conn:
        return _decode(conn.execute(sql, tuple(params)).fetchone())


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    with connect() as conn:
        cur = conn.execute(sql, tuple(_encode(p) for p in params))
        return cur.rowcount


def insert(table: str, row: dict) -> dict:
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    with connect() as conn:
        conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", [_encode(v) for v in row.values()])
    return row


def insert_many(table: str, rows: list[dict]) -> None:
    if not rows:
        return
    cols = list(rows[0])
    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
    with connect() as conn:
        conn.executemany(sql, [[_encode(r[c]) for c in cols] for r in rows])


def update(table: str, row_id: str, fields: dict, id_col: str = "id") -> None:
    if not fields:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    with connect() as conn:
        conn.execute(
            f"UPDATE {table} SET {sets} WHERE {id_col} = ?",
            [_encode(v) for v in fields.values()] + [row_id],
        )
