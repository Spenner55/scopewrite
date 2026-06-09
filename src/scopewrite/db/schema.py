"""SQLite schema, migrations, and connection helpers for project state."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

_CURRENT_VERSION = 4

# Fresh-DB schema: all tables with CHECK constraints + schema_version tracking.
# tasks.phase_id stores the stable phase slug (phases.phase_id), not the phases row id.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (
    version  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    stack      TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    status     TEXT NOT NULL DEFAULT 'active'
               CHECK (status IN ('active', 'archived'))
);

CREATE TABLE IF NOT EXISTS phases (
    id         INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    phase_id   TEXT NOT NULL,
    title      TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'planned'
               CHECK (status IN ('planned', 'approved', 'in_progress', 'done')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    branch_name TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY,
    phase_id     TEXT NOT NULL,
    task_id      TEXT NOT NULL UNIQUE,
    title        TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'planned'
                 CHECK (status IN ('planned', 'in_progress', 'done', 'failed')),
    approved     INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    started_at   TEXT,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id              INTEGER PRIMARY KEY,
    task_id         TEXT NOT NULL,
    agent           TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'running', 'done', 'failed')),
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
    id            INTEGER PRIMARY KEY,
    task_id       TEXT NOT NULL,
    command       TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('passed', 'failed')),
    exit_code     INTEGER,
    output        TEXT,
    artifact_path TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS commits (
    id         INTEGER PRIMARY KEY,
    task_id    TEXT NOT NULL,
    message    TEXT NOT NULL,
    sha        TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def get_db_path(project_root: Path) -> Path:
    return project_root / ".scopewrite" / "state.db"


def connect(project_root: Path) -> sqlite3.Connection:
    db_path = get_db_path(project_root)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db_transaction(project_root: Path) -> Iterator[sqlite3.Connection]:
    """Open a connection, yield it inside a transaction, commit on success or rollback on error."""
    conn = connect(project_root)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _apply_v2_constraints(conn: sqlite3.Connection) -> None:
    """Migration v1→v2: add CHECK constraints to status columns via table recreation."""
    conn.execute("PRAGMA foreign_keys = OFF")

    conn.execute("""
        CREATE TABLE projects_new (
            id         INTEGER PRIMARY KEY,
            name       TEXT NOT NULL,
            stack      TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            status     TEXT NOT NULL DEFAULT 'active'
                       CHECK (status IN ('active', 'archived'))
        )
    """)
    conn.execute("INSERT INTO projects_new SELECT * FROM projects")
    conn.execute("DROP TABLE projects")
    conn.execute("ALTER TABLE projects_new RENAME TO projects")

    conn.execute("""
        CREATE TABLE phases_new (
            id         INTEGER PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            phase_id   TEXT NOT NULL,
            title      TEXT NOT NULL,
            status     TEXT NOT NULL DEFAULT 'planned'
                       CHECK (status IN ('planned', 'approved', 'in_progress', 'done')),
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    conn.execute("INSERT INTO phases_new SELECT * FROM phases")
    conn.execute("DROP TABLE phases")
    conn.execute("ALTER TABLE phases_new RENAME TO phases")

    conn.execute("""
        CREATE TABLE tasks_new (
            id           INTEGER PRIMARY KEY,
            phase_id     TEXT NOT NULL,
            task_id      TEXT NOT NULL UNIQUE,
            title        TEXT NOT NULL,
            status       TEXT NOT NULL DEFAULT 'planned'
                         CHECK (status IN ('planned', 'in_progress', 'done', 'failed')),
            approved     INTEGER NOT NULL DEFAULT 0,
            created_at   TEXT NOT NULL DEFAULT (datetime('now')),
            started_at   TEXT,
            completed_at TEXT
        )
    """)
    conn.execute("INSERT INTO tasks_new SELECT * FROM tasks")
    conn.execute("DROP TABLE tasks")
    conn.execute("ALTER TABLE tasks_new RENAME TO tasks")

    conn.execute("""
        CREATE TABLE runs_new (
            id              INTEGER PRIMARY KEY,
            task_id         TEXT NOT NULL,
            agent           TEXT NOT NULL,
            status          TEXT NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'running', 'done', 'failed')),
            transcript_path TEXT,
            started_at      TEXT NOT NULL DEFAULT (datetime('now')),
            finished_at     TEXT,
            exit_code       INTEGER
        )
    """)
    conn.execute("INSERT INTO runs_new SELECT * FROM runs")
    conn.execute("DROP TABLE runs")
    conn.execute("ALTER TABLE runs_new RENAME TO runs")

    conn.execute("""
        CREATE TABLE validations_new (
            id         INTEGER PRIMARY KEY,
            task_id    TEXT NOT NULL,
            command    TEXT NOT NULL,
            status     TEXT NOT NULL CHECK (status IN ('passed', 'failed')),
            exit_code  INTEGER,
            output     TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    conn.execute("INSERT INTO validations_new SELECT * FROM validations")
    conn.execute("DROP TABLE validations")
    conn.execute("ALTER TABLE validations_new RENAME TO validations")

    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()


def migrate_db(project_root: Path) -> None:
    """Apply any pending schema migrations to bring an existing DB up to the current version."""
    conn = connect(project_root)
    try:
        row = conn.execute("SELECT version FROM schema_version").fetchone()
        version = int(row["version"]) if row else 1

        if version < 2:
            _apply_v2_constraints(conn)
            conn.execute("UPDATE schema_version SET version = 2")
            conn.commit()
            version = 2

        if version < 3:
            conn.execute("ALTER TABLE phases ADD COLUMN branch_name TEXT")
            conn.execute("UPDATE schema_version SET version = 3")
            conn.commit()
            version = 3

        if version < 4:
            # Only alter if the table already exists; fresh DBs get the column from _SCHEMA.
            table_exists = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='validations'"
            ).fetchone()
            if table_exists:
                conn.execute("ALTER TABLE validations ADD COLUMN artifact_path TEXT")
            conn.execute("UPDATE schema_version SET version = 4")
            conn.commit()
    finally:
        conn.close()


def init_db(project_root: Path) -> None:
    conn = connect(project_root)
    conn.executescript(_SCHEMA)

    row = conn.execute("SELECT version FROM schema_version").fetchone()
    if row is None:
        # Fresh DB — tables were just created with CHECK constraints already.
        conn.execute(f"INSERT INTO schema_version (version) VALUES ({_CURRENT_VERSION})")
        conn.commit()
    conn.close()

    # Apply any pending migrations for existing DBs that have an older version.
    migrate_db(project_root)
