"""Tests for Phase 8: agent adapter execution."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scopewrite.db.schema import init_db
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.prompt_gen import save_task_prompt
from scopewrite.runner import (
    VALID_PERMISSION_MODES,
    ClaudeCodeAdapter,
    _get_adapter,
    _record_run_finish,
    _record_run_start,
    _task_exists,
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

    def test_build_command_custom_cmd(self):
        adapter = ClaudeCodeAdapter(cmd="/usr/local/bin/claude")
        cmd = adapter.build_command("prompt", Path("/tmp"))
        assert cmd[0] == "/usr/local/bin/claude"

    def test_build_command_includes_model(self):
        adapter = ClaudeCodeAdapter(model="claude-opus-4-8")
        cmd = adapter.build_command("prompt", Path("/tmp"))
        assert "--model" in cmd
        assert "claude-opus-4-8" in cmd

    def test_build_command_no_model_flag_when_none(self):
        adapter = ClaudeCodeAdapter(model=None)
        cmd = adapter.build_command("prompt", Path("/tmp"))
        assert "--model" not in cmd

    def test_check_available_uses_configured_cmd(self):
        adapter = ClaudeCodeAdapter(cmd="/custom/claude")
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            adapter.check_available()
            mock_run.assert_called_once()
            assert mock_run.call_args[0][0][0] == "/custom/claude"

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

    def test_threads_cmd_into_adapter(self):
        adapter = _get_adapter("claude-code", cmd="/opt/claude")
        assert isinstance(adapter, ClaudeCodeAdapter)
        assert adapter.cmd == "/opt/claude"

    def test_threads_model_into_adapter(self):
        adapter = _get_adapter("claude-code", model="claude-haiku-4-5")
        assert isinstance(adapter, ClaudeCodeAdapter)
        assert adapter.model == "claude-haiku-4-5"


class TestValidPermissionModes:
    def test_contains_expected_modes(self):
        assert "acceptEdits" in VALID_PERMISSION_MODES
        assert "auto" in VALID_PERMISSION_MODES
        assert "bypassPermissions" in VALID_PERMISSION_MODES

    def test_does_not_contain_invalid(self):
        assert "foobar" not in VALID_PERMISSION_MODES


class TestTaskExists:
    def test_returns_true_for_existing_task(self, tmp_path):
        _setup_project(tmp_path)
        assert _task_exists(tmp_path, "p1-t1") is True

    def test_returns_false_for_missing_task(self, tmp_path):
        _setup_project(tmp_path)
        assert _task_exists(tmp_path, "p99-t99") is False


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
        # Remove the prompt file to simulate a task with no generated prompt.
        from scopewrite.state import STATE_DIR as _STATE_DIR
        prompt_file = tmp_path / _STATE_DIR / "prompts" / "p1" / "p1-t1.md"
        prompt_file.unlink()
        with pytest.raises(RuntimeError, match="No prompt found"):
            run_task(tmp_path, "p1-t1")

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

    def test_run_task_invalid_permission_mode(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(RuntimeError, match="Invalid permission mode"):
            run_task(tmp_path, "p1-t1", permission_mode="badMode")

    def test_run_task_missing_task_in_db(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(RuntimeError, match="not found in the database"):
            run_task(tmp_path, "p99-t99", permission_mode="acceptEdits")

        # No run row or task state mutation should have occurred.
        assert list_runs(tmp_path) == []

    def test_run_task_uses_configured_cmd(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = self._mock_popen([], returncode=0)

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("subprocess.Popen", return_value=mock_proc) as mock_popen,
        ):
            run_task(tmp_path, "p1-t1", claude_code_cmd="/opt/claude")

        called_cmd = mock_popen.call_args[0][0]
        assert called_cmd[0] == "/opt/claude"

    def test_run_task_timeout(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = self._mock_popen(["line1\n"], returncode=0)
        # First wait raises TimeoutExpired; subsequent waits (after kill) succeed.
        mock_proc.wait = MagicMock(
            side_effect=[subprocess.TimeoutExpired(cmd="claude", timeout=1), None, None]
        )
        mock_proc.terminate = MagicMock()

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("subprocess.Popen", return_value=mock_proc),
        ):
            with pytest.raises(RuntimeError, match="timed out after 1s"):
                run_task(tmp_path, "p1-t1", timeout_seconds=1)

        runs = list_runs(tmp_path)
        assert runs[0]["status"] == "failed"
        mock_proc.terminate.assert_called_once()

        # Transcript should contain the timeout marker.
        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcripts = list(t_dir.glob("*.txt"))
        assert len(transcripts) == 1
        assert "[TIMEOUT" in transcripts[0].read_text()
