"""SQLite schema + helpers for the Erowid adapter."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ... import paths

DB_PATH = paths.DATA / "erowid.sqlite"


SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    id              TEXT PRIMARY KEY,
    url             TEXT NOT NULL,
    fetched_at      INTEGER NOT NULL,
    title           TEXT,
    substances      TEXT,           -- JSON array
    dose_text       TEXT,
    weight_text     TEXT,
    gender          TEXT,
    age             INTEGER,
    year            INTEGER,
    rating          INTEGER,        -- Erowid star rating, 0 if absent
    word_count      INTEGER,
    body_text       TEXT,
    raw_html_path   TEXT,
    -- curation fields
    hard_filter_pass    INTEGER DEFAULT 0,
    hard_filter_reason  TEXT,
    calmness            INTEGER,    -- 1-10 from LLM classifier; NULL until classified
    safe_for_sleep      INTEGER,    -- 0/1
    classifier_note     TEXT,
    -- pipeline state
    transcript_written  INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_hard_filter ON reports(hard_filter_pass);
CREATE INDEX IF NOT EXISTS idx_calmness ON reports(calmness);
"""


@contextmanager
def connect(db_path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


__all__ = ["connect", "DB_PATH"]
