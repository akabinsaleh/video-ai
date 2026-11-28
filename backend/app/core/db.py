"""SQLite storage. One short-lived connection per operation; WAL mode so the API can read while the
worker thread writes."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id            TEXT PRIMARY KEY,
    url           TEXT NOT NULL,
    video_id      TEXT,
    title         TEXT,
    channel       TEXT,
    duration      REAL,
    width         INTEGER,
    height        INTEGER,
    fps           REAL,
    language      TEXT,
    thumbnail     TEXT,
    source_path   TEXT,
    status        TEXT NOT NULL DEFAULT 'queued',
    stage         TEXT,
    progress      REAL NOT NULL DEFAULT 0,
    message       TEXT,
    error         TEXT,
    options       TEXT NOT NULL DEFAULT '{}',
    analysis      TEXT NOT NULL DEFAULT '{}',
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS sentences (
    project_id TEXT NOT NULL,
    idx        INTEGER NOT NULL,
    start      REAL NOT NULL,
    "end"      REAL NOT NULL,
    text       TEXT NOT NULL,
    words      TEXT NOT NULL,
    PRIMARY KEY (project_id, idx)
);

CREATE TABLE IF NOT EXISTS chunks (
    project_id TEXT NOT NULL,
    idx        INTEGER NOT NULL,
    start      REAL NOT NULL,
    "end"      REAL NOT NULL,
    frames     TEXT NOT NULL DEFAULT '[]',
    signals    TEXT NOT NULL DEFAULT '{}',
    visual     TEXT,
    PRIMARY KEY (project_id, idx)
);

CREATE TABLE IF NOT EXISTS clips (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL,
    rank        INTEGER NOT NULL,
    status      TEXT NOT NULL,
    start       REAL NOT NULL,
    "end"       REAL NOT NULL,
    ai_start    REAL NOT NULL,
    ai_end      REAL NOT NULL,
    score       REAL NOT NULL,
    scores      TEXT NOT NULL DEFAULT '{}',
    category    TEXT,
    reason      TEXT,
    evidence    TEXT NOT NULL DEFAULT '{}',
    title       TEXT,
    description TEXT,
    hashtags    TEXT NOT NULL DEFAULT '[]',
    keywords    TEXT NOT NULL DEFAULT '[]',
    settings    TEXT NOT NULL DEFAULT '{}',
    renders     TEXT NOT NULL DEFAULT '{}',
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS clips_project ON clips(project_id, rank);

CREATE TABLE IF NOT EXISTS jobs (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    project_id  TEXT,
    clip_id     TEXT,
    status      TEXT NOT NULL DEFAULT 'queued',
    progress    REAL NOT NULL DEFAULT 0,
    message     TEXT,
    payload     TEXT NOT NULL DEFAULT '{}',
    error       TEXT,
    created_at  REAL NOT NULL,
    started_at  REAL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS jobs_project ON jobs(project_id, created_at);
"""

JSON_COLUMNS = {
    "options", "analysis", "words", "frames", "signals", "visual", "scores", "evidence",
    "hashtags", "keywords", "settings", "renders", "payload",
}


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(config.DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    return con


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    con = _connect()
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init() -> None:
    config.ensure_dirs()
    with connect() as con:
        con.executescript(SCHEMA)
        # Columns added after the first release.
        for table, column, ddl in (("projects", "folder", "TEXT NOT NULL DEFAULT 'General'"),
                                   ("clips", "favorite", "INTEGER NOT NULL DEFAULT 0")):
            if column not in {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _decode(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    for k in out:
        if k in JSON_COLUMNS and isinstance(out[k], str):
            try:
                out[k] = json.loads(out[k])
            except json.JSONDecodeError:
                pass
    return out


def _encode(values: dict[str, Any]) -> dict[str, Any]:
    return {k: (json.dumps(v, ensure_ascii=False) if k in JSON_COLUMNS and not isinstance(v, str) else v)
            for k, v in values.items()}


def one(sql: str, params: tuple = ()) -> dict | None:
    with connect() as con:
        return _decode(con.execute(sql, params).fetchone())


def all(sql: str, params: tuple = ()) -> list[dict]:  # noqa: A001 - mirrors the sqlite verb
    with connect() as con:
        return [_decode(r) for r in con.execute(sql, params).fetchall()]


def insert(table: str, values: dict[str, Any]) -> None:
    v = _encode(values)
    cols = ", ".join(f'"{k}"' for k in v)
    marks = ", ".join("?" for _ in v)
    with connect() as con:
        con.execute(f"INSERT OR REPLACE INTO {table} ({cols}) VALUES ({marks})", tuple(v.values()))


def insert_many(table: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    enc = [_encode(r) for r in rows]
    cols = ", ".join(f'"{k}"' for k in enc[0])
    marks = ", ".join("?" for _ in enc[0])
    with connect() as con:
        con.executemany(f"INSERT OR REPLACE INTO {table} ({cols}) VALUES ({marks})",
                        [tuple(r.values()) for r in enc])


def update(table: str, row_id: str, values: dict[str, Any]) -> None:
    if not values:
        return
    v = _encode(values)
    if table in ("projects", "clips"):
        v["updated_at"] = time.time()
    sets = ", ".join(f'"{k}" = ?' for k in v)
    with connect() as con:
        con.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*v.values(), row_id))


def execute(sql: str, params: tuple = ()) -> None:
    with connect() as con:
        con.execute(sql, params)


# ---- settings ---------------------------------------------------------------------------------

def get_settings() -> dict:
    merged = dict(config.DEFAULT_SETTINGS)
    with connect() as con:
        for row in con.execute("SELECT key, value FROM settings"):
            if row["key"] in merged:
                try:
                    merged[row["key"]] = json.loads(row["value"])
                except json.JSONDecodeError:
                    pass
    return merged


def save_settings(values: dict) -> dict:
    with connect() as con:
        for k, v in values.items():
            if k in config.DEFAULT_SETTINGS:
                con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, json.dumps(v)))
    return get_settings()
