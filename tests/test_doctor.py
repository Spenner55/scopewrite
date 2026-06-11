"""Tests for `sw doctor` DB-health reporting and --fix (item 2.4)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from scopewrite.commands.doctor import cmd_doctor
from scopewrite.db.schema import connect, db_transaction, init_db
from scopewrite.state import STATE_DIR


def _seed_stale(tmp_path: Path) -> None:
    (tmp_path / STATE_DIR).mkdir()
    init_db(tmp_path)
    with db_transaction(tmp_path) as conn:
        conn.execute("INSERT INTO tasks (phase_id, task_id, title) VALUES ('p1', 'p1-t1', 'Init')")
        conn.execute(
            "INSERT INTO runs (task_id, agent, status) VALUES ('p1-t1', 'claude-code', 'running')"
        )
        conn.execute("UPDATE tasks SET status = 'in_progress' WHERE task_id = 'p1-t1'")


def test_doctor_reports_stale_without_fixing(tmp_path, capsys):
    _seed_stale(tmp_path)
    with patch("scopewrite.commands.doctor.find_project_root", return_value=tmp_path):
        cmd_doctor(fix=False)

    out = capsys.readouterr().out
    assert "stale run" in out.lower()

    # Report-only must not change anything.
    conn = connect(tmp_path)
    run = conn.execute("SELECT status FROM runs").fetchone()
    conn.close()
    assert run["status"] == "running"


def test_doctor_fix_recovers_stale(tmp_path):
    _seed_stale(tmp_path)
    with patch("scopewrite.commands.doctor.find_project_root", return_value=tmp_path):
        cmd_doctor(fix=True)

    conn = connect(tmp_path)
    run = conn.execute("SELECT status, exit_code FROM runs").fetchone()
    task = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
    conn.close()
    assert run["status"] == "failed"
    assert run["exit_code"] == 130
    assert task["status"] == "planned"


def test_doctor_outside_project_skips_db_check(capsys):
    with patch("scopewrite.commands.doctor.find_project_root", return_value=None):
        cmd_doctor(fix=False)
    out = capsys.readouterr().out
    assert "Database Health" not in out
