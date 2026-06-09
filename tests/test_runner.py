"""Tests for Phase 8: agent adapter execution."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scopewrite.db.schema import init_db
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.prompt_gen import save_task_prompt
from scopewrite.runner import (
    ClaudeCodeAdapter,
    _get_adapter,
    _record_run_finish,
    _record_run_start,
    _update_task_status,
    find_next_task,
    list_runs,
    run_task,
    transcripts_dir,
)
from scopewrite.state import STATE_DIR


def _setup_project(tmp_path: Path) -> Path:
    """Create a minimal project with DB, plan, and prompts."""
    state = tmp_path / STATE_DIR
    state.mkdir()
    init_db(tmp_path)

    phases = [
        PlanPhase(id="p1", title="Foundation", tasks=[
            PlanTask(id="p1-t1", title="Set up project structure"),
            PlanTask(id="p1-t2", title="Add database schema"),
        ]),
        PlanPhase(id="p2", title="Features", tasks=[
            PlanTask(id="p2-t1", title="Build auth flow"),
        ]),
    ]
    save_plan(tmp_path, phases)

    # Write prompts manually (no Claude needed)
    save_task_prompt(tmp_path, "p1", "p1-t1", "# Task: Set up project structure\nDo the thing.")
    save_task_prompt(tmp_path, "p1", "p1-t2", "# Task: Add database schema\nDo the thing.")
    save_task_prompt(tmp_path, "p2", "p2-t1", "# Task: Build auth flow\nDo the thing.")

    return tmp_path


class TestClaudeCodeAdapter:
    def test_name(self):
        assert ClaudeCodeAdapter().name == "claude-code"

    def test_build_command_includes_prompt(self):
        adapter = ClaudeCodeAdapter()
        cmd = adapter.build_command("hello prompt", Path("/tmp/proj"))
        assert cmd[0] == "claude"
        assert "-p" in cmd
        assert "hello prompt" in cmd

    def test_check_available_true(self):
        adapter = ClaudeCodeAdapter()
        mock_result = MagicMock(returncode=0)
        with patch("subprocess.run", return_value=mock_result):
            assert adapter.check_available() is True

    def test_check_available_false_nonzero(self):
        adapter = ClaudeCodeAdapter()
        mock_result = MagicMock(returncode=1)
        with patch("subprocess.run", return_value=mock_result):
            assert adapter.check_available() is False

    def test_check_available_false_not_found(self):
        adapter = ClaudeCodeAdapter()
        with patch("subprocess.run", side_effect=FileNotFoundError):
            assert adapter.check_available() is False


class TestGetAdapter:
    def test_returns_known_adapter(self):
        adapter = _get_adapter("claude-code")
        assert adapter.name == "claude-code"

    def test_raises_for_unknown(self):
        with pytest.raises(RuntimeError, match="Unknown agent adapter"):
            _get_adapter("does-not-exist")


class TestTranscriptsDir:
    def test_path(self, tmp_path):
        assert transcripts_dir(tmp_path) == tmp_path / STATE_DIR / "transcripts"


class TestDbHelpers:
    def test_record_run_start_and_finish(self, tmp_path):
        _setup_project(tmp_path)
        run_id = _record_run_start(tmp_path, "p1-t1", "claude-code", "/some/path.txt")
        assert isinstance(run_id, int)

        _record_run_finish(tmp_path, run_id, 0)
        runs = list_runs(tmp_path)
        assert len(runs) == 1
        assert runs[0]["status"] == "done"
        assert runs[0]["exit_code"] == 0

    def test_record_run_finish_failed(self, tmp_path):
        _setup_project(tmp_path)
        run_id = _record_run_start(tmp_path, "p1-t1", "claude-code", "/path.txt")
        _record_run_finish(tmp_path, run_id, 1)
        runs = list_runs(tmp_path)
        assert runs[0]["status"] == "failed"
        assert runs[0]["exit_code"] == 1

    def test_update_task_status_in_progress(self, tmp_path):
        _setup_project(tmp_path)
        _update_task_status(tmp_path, "p1-t1", "in_progress")
        from scopewrite.db.schema import connect
        conn = connect(tmp_path)
        row = conn.execute("SELECT status, started_at FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "in_progress"
        assert row["started_at"] is not None

    def test_update_task_status_done(self, tmp_path):
        _setup_project(tmp_path)
        _update_task_status(tmp_path, "p1-t1", "done")
        from scopewrite.db.schema import connect
        conn = connect(tmp_path)
        row = conn.execute("SELECT status, completed_at FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "done"
        assert row["completed_at"] is not None

    def test_update_task_status_failed(self, tmp_path):
        _setup_project(tmp_path)
        _update_task_status(tmp_path, "p1-t1", "failed")
        from scopewrite.db.schema import connect
        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "failed"


class TestFindNextTask:
    def test_returns_first_planned_task(self, tmp_path):
        _setup_project(tmp_path)
        task_id = find_next_task(tmp_path)
        assert task_id == "p1-t1"

    def test_skips_in_progress(self, tmp_path):
        _setup_project(tmp_path)
        _update_task_status(tmp_path, "p1-t1", "in_progress")
        task_id = find_next_task(tmp_path)
        assert task_id == "p1-t2"

    def test_returns_none_when_all_done(self, tmp_path):
        _setup_project(tmp_path)
        for tid in ["p1-t1", "p1-t2", "p2-t1"]:
            _update_task_status(tmp_path, tid, "done")
        assert find_next_task(tmp_path) is None

    def test_returns_none_when_no_tasks(self, tmp_path):
        (tmp_path / STATE_DIR).mkdir()
        init_db(tmp_path)
        assert find_next_task(tmp_path) is None


class TestListRuns:
    def test_empty_when_no_runs(self, tmp_path):
        _setup_project(tmp_path)
        assert list_runs(tmp_path) == []

    def test_returns_runs_ordered_newest_first(self, tmp_path):
        _setup_project(tmp_path)
        id1 = _record_run_start(tmp_path, "p1-t1", "claude-code", "/t1.txt")
        id2 = _record_run_start(tmp_path, "p1-t2", "claude-code", "/t2.txt")
        _record_run_finish(tmp_path, id1, 0)
        _record_run_finish(tmp_path, id2, 1)
        runs = list_runs(tmp_path)
        assert len(runs) == 2
        assert runs[0]["task_id"] == "p1-t2"
        assert runs[1]["task_id"] == "p1-t1"


class TestRunTask:
    def _mock_popen(self, lines: list[str], returncode: int = 0):
        mock_proc = MagicMock()
        mock_proc.stdout = iter(lines)
        mock_proc.returncode = returncode
        mock_proc.wait = MagicMock()
        return mock_proc

    def test_run_task_success(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = self._mock_popen(["line1\n", "line2\n"], returncode=0)

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("subprocess.Popen", return_value=mock_proc),
        ):
            exit_code = run_task(tmp_path, "p1-t1")

        assert exit_code == 0

        # transcript saved
        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcripts = list(t_dir.glob("*.txt"))
        assert len(transcripts) == 1
        assert transcripts[0].read_text() == "line1\nline2\n"

        # task marked done
        from scopewrite.db.schema import connect
        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "done"

        # run recorded
        runs = list_runs(tmp_path)
        assert len(runs) == 1
        assert runs[0]["status"] == "done"
        assert runs[0]["exit_code"] == 0

    def test_run_task_failure(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = self._mock_popen(["error output\n"], returncode=1)

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("subprocess.Popen", return_value=mock_proc),
        ):
            exit_code = run_task(tmp_path, "p1-t1")

        assert exit_code == 1
        runs = list_runs(tmp_path)
        assert runs[0]["status"] == "failed"
        assert runs[0]["exit_code"] == 1

        from scopewrite.db.schema import connect
        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "failed"

    def test_run_task_missing_prompt(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(RuntimeError, match="No prompt found"):
            run_task(tmp_path, "p99-t99")

    def test_run_task_adapter_not_available(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=False),
        ):
            with pytest.raises(RuntimeError, match="not found"):
                run_task(tmp_path, "p1-t1")

    def test_run_task_unknown_adapter(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(RuntimeError, match="Unknown agent adapter"):
            run_task(tmp_path, "p1-t1", adapter_name="bad-adapter")

    def test_run_task_subprocess_exception(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("subprocess.Popen", side_effect=OSError("spawn failed")),
        ):
            with pytest.raises(RuntimeError, match="Agent execution failed"):
                run_task(tmp_path, "p1-t1")

        runs = list_runs(tmp_path)
        assert runs[0]["status"] == "failed"

    def test_run_task_marks_in_progress_then_done(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = self._mock_popen([], returncode=0)

        # Before the run, task is planned.
        from scopewrite.db.schema import connect
        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "planned"

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("subprocess.Popen", return_value=mock_proc),
        ):
            run_task(tmp_path, "p1-t1")

        # After the run, task is done.
        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "done"
