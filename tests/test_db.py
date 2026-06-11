"""Tests for Task 7: transactional DB writes and schema integrity constraints."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from scopewrite.db.schema import (
    _CURRENT_VERSION,
    connect,
    db_transaction,
    find_stale_runs,
    init_db,
    migrate_db,
    recover_stale_runs,
)
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.state import STATE_DIR


def _setup_project(tmp_path: Path) -> Path:
    state_dir = tmp_path / STATE_DIR
    state_dir.mkdir()
    init_db(tmp_path)
    profile = {
        "name": "test-app",
        "stack": "react-express-postgres",
        "status": "active",
        "auth_mode": "none",
        "billing_mode": "none",
        "app_size": "tiny_demo",
        "idea": "",
        "target_user": "",
        "problem": "",
        "core_workflow": "",
        "phases": [],
    }
    (state_dir / "project-profile.yml").write_text(yaml.dump(profile))
    return tmp_path


# ── schema_version ────────────────────────────────────────────────────────────

class TestSchemaVersion:
    def test_schema_version_table_exists_after_init(self, tmp_path):
        (tmp_path / STATE_DIR).mkdir()
        init_db(tmp_path)
        conn = connect(tmp_path)
        row = conn.execute("SELECT version FROM schema_version").fetchone()
        conn.close()
        assert row is not None
        assert int(row["version"]) == _CURRENT_VERSION

    def test_schema_version_not_incremented_on_re_init(self, tmp_path):
        (tmp_path / STATE_DIR).mkdir()
        init_db(tmp_path)
        init_db(tmp_path)  # second call should be idempotent
        conn = connect(tmp_path)
        rows = conn.execute("SELECT version FROM schema_version").fetchall()
        conn.close()
        assert len(rows) == 1
        assert int(rows[0]["version"]) == _CURRENT_VERSION


# ── migrate_db ────────────────────────────────────────────────────────────────

class TestMigrateDb:
    def _create_v1_db(self, project_root: Path) -> None:
        """Simulate a pre-v2 DB: tables without CHECK constraints, no schema_version row."""
        (project_root / STATE_DIR).mkdir(parents=True, exist_ok=True)
        conn = connect(project_root)
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, stack TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now')), status TEXT NOT NULL DEFAULT 'active'
            );
            CREATE TABLE IF NOT EXISTS phases (
                id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL,
                phase_id TEXT NOT NULL, title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'planned',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY, phase_id TEXT NOT NULL,
                task_id TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'planned', approved INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                started_at TEXT, completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, agent TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending', transcript_path TEXT,
                started_at TEXT NOT NULL DEFAULT (datetime('now')),
                finished_at TEXT, exit_code INTEGER
            );
            CREATE TABLE IF NOT EXISTS blueprints (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                path TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0, approved_at TEXT
            );
            CREATE TABLE IF NOT EXISTS validations (
                id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, command TEXT NOT NULL,
                status TEXT NOT NULL, exit_code INTEGER, output TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS commits (
                id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, message TEXT NOT NULL,
                sha TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            INSERT INTO schema_version (version) VALUES (1);
        """)
        conn.close()

    def test_migrate_upgrades_version(self, tmp_path):
        self._create_v1_db(tmp_path)
        migrate_db(tmp_path)
        conn = connect(tmp_path)
        row = conn.execute("SELECT version FROM schema_version").fetchone()
        conn.close()
        assert int(row["version"]) == _CURRENT_VERSION

    def test_migrate_preserves_existing_data(self, tmp_path):
        self._create_v1_db(tmp_path)
        conn = connect(tmp_path)
        conn.execute("INSERT INTO projects (name, stack) VALUES ('myapp', 'react')")
        conn.commit()
        conn.close()

        migrate_db(tmp_path)

        conn = connect(tmp_path)
        row = conn.execute("SELECT name FROM projects WHERE name = 'myapp'").fetchone()
        conn.close()
        assert row is not None

    def test_migrate_idempotent(self, tmp_path):
        self._create_v1_db(tmp_path)
        migrate_db(tmp_path)
        migrate_db(tmp_path)  # second call should be safe
        conn = connect(tmp_path)
        row = conn.execute("SELECT version FROM schema_version").fetchone()
        conn.close()
        assert int(row["version"]) == _CURRENT_VERSION


# ── CHECK constraints ──────────────────────────────────────────────────────────

class TestCheckConstraints:
    def test_invalid_project_status_rejected(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(sqlite3.IntegrityError):
            with db_transaction(tmp_path) as conn:
                conn.execute("INSERT INTO projects (name, stack, status) VALUES ('x', 'y', 'badstatus')")

    def test_invalid_phase_status_rejected(self, tmp_path):
        _setup_project(tmp_path)
        phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init")])]
        save_plan(tmp_path, phases)
        with pytest.raises(sqlite3.IntegrityError):
            with db_transaction(tmp_path) as conn:
                conn.execute("UPDATE phases SET status = 'badstatus' WHERE phase_id = 'p1'")

    def test_invalid_task_status_rejected(self, tmp_path):
        _setup_project(tmp_path)
        phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init")])]
        save_plan(tmp_path, phases)
        with pytest.raises(sqlite3.IntegrityError):
            with db_transaction(tmp_path) as conn:
                conn.execute("UPDATE tasks SET status = 'badstatus' WHERE task_id = 'p1-t1'")

    def test_invalid_run_status_rejected(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(sqlite3.IntegrityError):
            with db_transaction(tmp_path) as conn:
                conn.execute(
                    "INSERT INTO runs (task_id, agent, status) VALUES ('p1-t1', 'claude-code', 'badstatus')"
                )

    def test_invalid_validation_status_rejected(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(sqlite3.IntegrityError):
            with db_transaction(tmp_path) as conn:
                conn.execute(
                    "INSERT INTO validations (task_id, command, status, exit_code) VALUES ('p1-t1', 'pytest', 'badstatus', 0)"
                )

    def test_valid_statuses_accepted(self, tmp_path):
        _setup_project(tmp_path)
        phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init")])]
        save_plan(tmp_path, phases)
        with db_transaction(tmp_path) as conn:
            conn.execute("UPDATE tasks SET status = 'in_progress' WHERE task_id = 'p1-t1'")
        with db_transaction(tmp_path) as conn:
            conn.execute("UPDATE tasks SET status = 'done' WHERE task_id = 'p1-t1'")
        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "done"


# ── db_transaction rollback ────────────────────────────────────────────────────

class TestDbTransaction:
    def test_rollback_on_exception(self, tmp_path):
        _setup_project(tmp_path)
        phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init")])]
        save_plan(tmp_path, phases)

        with pytest.raises(RuntimeError):
            with db_transaction(tmp_path) as conn:
                conn.execute("UPDATE tasks SET status = 'in_progress' WHERE task_id = 'p1-t1'")
                raise RuntimeError("simulated failure mid-transaction")

        # Status must still be 'planned' — the update was rolled back.
        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "planned"

    def test_commit_on_success(self, tmp_path):
        _setup_project(tmp_path)
        phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init")])]
        save_plan(tmp_path, phases)

        with db_transaction(tmp_path) as conn:
            conn.execute("UPDATE tasks SET status = 'in_progress' WHERE task_id = 'p1-t1'")

        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "in_progress"

    def test_constraint_violation_rolls_back_entire_transaction(self, tmp_path):
        _setup_project(tmp_path)
        phases = [
            PlanPhase(id="p1", title="Foundation", tasks=[
                PlanTask(id="p1-t1", title="Init"),
                PlanTask(id="p1-t2", title="Routes"),
            ])
        ]
        save_plan(tmp_path, phases)

        # Try to update both tasks; second update has an invalid status.
        with pytest.raises(sqlite3.IntegrityError):
            with db_transaction(tmp_path) as conn:
                conn.execute("UPDATE tasks SET status = 'in_progress' WHERE task_id = 'p1-t1'")
                conn.execute("UPDATE tasks SET status = 'badstatus' WHERE task_id = 'p1-t2'")

        # Neither update should have persisted.
        conn = connect(tmp_path)
        rows = conn.execute("SELECT task_id, status FROM tasks ORDER BY task_id").fetchall()
        conn.close()
        statuses = {r["task_id"]: r["status"] for r in rows}
        assert statuses["p1-t1"] == "planned"
        assert statuses["p1-t2"] == "planned"


# ── connection pragmas ──────────────────────────────────────────────────────────

class TestConnectionPragmas:
    def test_wal_journal_mode(self, tmp_path):
        (tmp_path / STATE_DIR).mkdir()
        init_db(tmp_path)
        conn = connect(tmp_path)
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        conn.close()
        assert mode.lower() == "wal"

    def test_busy_timeout_set(self, tmp_path):
        (tmp_path / STATE_DIR).mkdir()
        init_db(tmp_path)
        conn = connect(tmp_path)
        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        conn.close()
        assert timeout == 5000

    def test_concurrent_connections_do_not_lock(self, tmp_path):
        _setup_project(tmp_path)
        phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init")])]
        save_plan(tmp_path, phases)
        # A held read connection must not block a separate writer (WAL behavior).
        reader = connect(tmp_path)
        reader.execute("SELECT * FROM tasks").fetchall()
        with db_transaction(tmp_path) as conn:
            conn.execute("UPDATE tasks SET status = 'in_progress' WHERE task_id = 'p1-t1'")
        reader.close()


# ── indexes ─────────────────────────────────────────────────────────────────────

class TestIndexes:
    _EXPECTED = {
        "idx_tasks_phase_id",
        "idx_runs_task_id",
        "idx_validations_task_id",
        "idx_commits_task_id",
    }

    def test_indexes_created_on_fresh_db(self, tmp_path):
        (tmp_path / STATE_DIR).mkdir()
        init_db(tmp_path)
        conn = connect(tmp_path)
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()}
        conn.close()
        assert self._EXPECTED <= names

    def test_indexes_created_by_migration(self, tmp_path):
        TestMigrateDb()._create_v1_db(tmp_path)
        migrate_db(tmp_path)
        conn = connect(tmp_path)
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()}
        conn.close()
        assert self._EXPECTED <= names


# ── stale-run recovery ──────────────────────────────────────────────────────────

class TestStaleRunRecovery:
    def _seed_running(self, tmp_path: Path) -> None:
        _setup_project(tmp_path)
        phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init")])]
        save_plan(tmp_path, phases)
        # Simulate a crash: run left 'running', task left 'in_progress'.
        with db_transaction(tmp_path) as conn:
            conn.execute(
                "INSERT INTO runs (task_id, agent, status) VALUES ('p1-t1', 'claude-code', 'running')"
            )
            conn.execute("UPDATE tasks SET status = 'in_progress' WHERE task_id = 'p1-t1'")

    def test_find_stale_runs_detects_running(self, tmp_path):
        self._seed_running(tmp_path)
        stale = find_stale_runs(tmp_path)
        assert len(stale) == 1
        assert stale[0]["task_id"] == "p1-t1"

    def test_recover_marks_run_failed_and_resets_task(self, tmp_path):
        self._seed_running(tmp_path)
        recovered = recover_stale_runs(tmp_path)
        assert len(recovered) == 1

        conn = connect(tmp_path)
        run = conn.execute("SELECT status, exit_code FROM runs").fetchone()
        task = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert run["status"] == "failed"
        assert run["exit_code"] == 130
        assert task["status"] == "planned"
        # Nothing left to recover the second time.
        assert recover_stale_runs(tmp_path) == []

    def test_recover_noop_when_clean(self, tmp_path):
        _setup_project(tmp_path)
        assert recover_stale_runs(tmp_path) == []
        assert find_stale_runs(tmp_path) == []

    def test_recover_preserves_done_task(self, tmp_path):
        """A later successful run must not be clobbered by recovering an older stale row."""
        self._seed_running(tmp_path)
        # The task actually completed via a subsequent run.
        with db_transaction(tmp_path) as conn:
            conn.execute("UPDATE tasks SET status = 'done' WHERE task_id = 'p1-t1'")
        recover_stale_runs(tmp_path)
        conn = connect(tmp_path)
        task = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert task["status"] == "done"


# ── plan save atomicity ────────────────────────────────────────────────────────

class TestPlanSaveAtomicity:
    def test_save_plan_is_all_or_nothing(self, tmp_path):
        _setup_project(tmp_path)
        phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init")])]
        save_plan(tmp_path, phases)

        # Simulate a failure mid-save by making the task insert fail.
        with patch("scopewrite.planner._save_to_db", side_effect=RuntimeError("disk full")):
            with pytest.raises(RuntimeError, match="disk full"):
                save_plan(tmp_path, [PlanPhase(id="p2", title="Auth", tasks=[])])

        # Original plan should still be intact.
        conn = connect(tmp_path)
        rows = conn.execute("SELECT phase_id FROM phases").fetchall()
        conn.close()
        phase_ids = [r["phase_id"] for r in rows]
        assert "p1" in phase_ids
        assert "p2" not in phase_ids
