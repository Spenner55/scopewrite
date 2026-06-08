"""SQLite schema and connection for project state."""

from __future__ import annotations

import sqlite3
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    stack       TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    status      TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS phases (
    id          INTEGER PRIMARY KEY,
    project_id  INTEGER NOT NULL REFERENCES projects(id),
    phase_id    TEXT NOT NULL,
    title       TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'planned',
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS tasks (
    id              INTEGER PRIMARY KEY,
    phase_id        TEXT NOT NULL,
    task_id         TEXT NOT NULL UNIQUE,
    title           TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'planned',
    approved        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    started_at      TEXT,
    completed_at    TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id              INTEGER PRIMARY KEY,
    task_id         TEXT NOT NULL,
    agent           TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    transcript_path TEXT,
    started_at      TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at     TEXT,
    exit_code       INTEGER
);

CREATE TABLE IF NOT EXISTS blueprints (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    path        TEXT NOT NULL,
    approved    INTEGER NOT NULL DEFAULT 0,
    approved_at TEXT
);

CREATE TABLE IF NOT EXISTS validations (
    id          INTEGER PRIMARY KEY,
    task_id     TEXT NOT NULL,
    command     TEXT NOT NULL,
    status      TEXT NOT NULL,
    exit_code   INTEGER,
    output      TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS commits (
    id          INTEGER PRIMARY KEY,
    task_id     TEXT NOT NULL,
    message     TEXT NOT NULL,
    sha         TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def get_db_path(project_root: Path) -> Path:
    return project_root / ".scopewrite" / "state.db"


def connect(project_root: Path) -> sqlite3.Connection:
    db_path = get_db_path(project_root)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(project_root: Path) -> None:
    conn = connect(project_root)
    conn.executescript(_SCHEMA)
    conn.commit()
    conn.close()
