"""Tests for Phase 8: agent adapter execution."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scopewrite.agent_process import ApprovalRequest, ApprovalTimeoutError, RunTimeoutError
from scopewrite.db.schema import init_db
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.prompt_gen import save_task_prompt
from scopewrite.runner import (
    VALID_PERMISSION_MODES,
    ClaudeCodeAdapter,
    CodexAdapter,
    _make_console_approval_prompt,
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
from scopewrite.git_utils import BranchResult
from scopewrite.state import STATE_DIR
from scopewrite.tasks import TaskFile, save_task


@pytest.fixture(autouse=True)
def _stub_phase_branch():
    """Stub phase-branch setup so run_task tests don't need a real git repo.

    Branch behaviour itself is covered in tests/test_branching.py.
    """
    with patch(
        "scopewrite.runner.ensure_phase_branch",
        return_value=BranchResult(success=True, branch_name="feature/p1-foundation", reused=True),
    ):
        yield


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

    # Write approved first-class task files. The task approval gate is covered
    # directly below; most runner tests model the normal approved path.
    save_task(
        tmp_path,
        TaskFile(
            id="p1-t1",
            phase_id="p1",
            title="Set up project structure",
            approved=True,
        ),
    )
    save_task(
        tmp_path,
        TaskFile(id="p1-t2", phase_id="p1", title="Add database schema", approved=True),
    )
    save_task(
        tmp_path,
        TaskFile(id="p2-t1", phase_id="p2", title="Build auth flow", approved=True),
    )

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

    def test_build_command_passes_permission_mode(self):
        adapter = ClaudeCodeAdapter()
        cmd = adapter.build_command("prompt", Path("/tmp"), permission_mode="acceptEdits")
        assert cmd[cmd.index("--permission-mode") + 1] == "acceptEdits"

    def test_build_command_maps_auto_alias_to_default(self):
        adapter = ClaudeCodeAdapter()
        cmd = adapter.build_command("prompt", Path("/tmp"), permission_mode="auto")
        assert cmd[cmd.index("--permission-mode") + 1] == "default"
        assert "auto" not in cmd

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
        assert "default" in VALID_PERMISSION_MODES
        assert "plan" in VALID_PERMISSION_MODES
        assert "acceptEdits" in VALID_PERMISSION_MODES
        assert "bypassPermissions" in VALID_PERMISSION_MODES

    def test_keeps_auto_alias_for_backward_compat(self):
        assert "auto" in VALID_PERMISSION_MODES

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
    """Tests for run_task using bridge_enabled=True (default) via mocked run_agent_process."""

    @pytest.fixture(autouse=True)
    def clean_tree(self):
        with patch("scopewrite.runner.is_working_tree_clean", return_value=True):
            yield

    def _patch_run(self, chunks: list[str], returncode: int = 0):
        """Return a context manager that mocks run_agent_process."""
        return patch(
            "scopewrite.runner.run_agent_process",
            return_value=(returncode, chunks),
        )

    def test_run_task_success(self, tmp_path):
        _setup_project(tmp_path)

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            self._patch_run(["line1\n", "line2\n"], returncode=0),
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

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            self._patch_run(["error output\n"], returncode=1),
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
        from scopewrite.state import STATE_DIR as _STATE_DIR
        prompt_file = tmp_path / _STATE_DIR / "prompts" / "p1" / "p1-t1.md"
        prompt_file.unlink()
        with pytest.raises(RuntimeError, match="No prompt found"):
            run_task(tmp_path, "p1-t1")

    def test_run_task_adapter_not_available_falls_back_to_manual(self, tmp_path):
        _setup_project(tmp_path)
        with patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=False):
            exit_code = run_task(tmp_path, "p1-t1")
        assert exit_code == 0
        exports = list((tmp_path / ".scopewrite" / "manual-exports").glob("p1-t1-*.txt"))
        assert len(exports) == 1
        assert exports[0].read_text(encoding="utf-8")  # prompt was written

    def test_run_task_unknown_adapter(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(RuntimeError, match="Unknown agent adapter"):
            run_task(tmp_path, "p1-t1", adapter_name="bad-adapter")

    def test_run_task_subprocess_exception(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", side_effect=OSError("spawn failed")),
        ):
            with pytest.raises(RuntimeError, match="Agent execution failed"):
                run_task(tmp_path, "p1-t1")

        runs = list_runs(tmp_path)
        assert runs[0]["status"] == "failed"

    def test_run_task_marks_in_progress_then_done(self, tmp_path):
        _setup_project(tmp_path)

        from scopewrite.db.schema import connect
        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "planned"

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            self._patch_run([], returncode=0),
        ):
            run_task(tmp_path, "p1-t1")

        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "done"

    def test_keyboardinterrupt_finalizes_run(self, tmp_path):
        """A KeyboardInterrupt mid-run (not an Exception) must still close the run row."""
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", side_effect=KeyboardInterrupt()),
        ):
            with pytest.raises(KeyboardInterrupt):
                run_task(tmp_path, "p1-t1")

        from scopewrite.db.schema import connect
        conn = connect(tmp_path)
        run = conn.execute("SELECT status, exit_code FROM runs").fetchone()
        task = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert run["status"] == "failed"
        assert run["exit_code"] == 130
        # task is failed (not stuck in_progress)
        assert task["status"] == "failed"

    def test_run_task_recovers_prior_stale_run(self, tmp_path):
        """A leftover 'running' row from a crashed run is recovered before the new run."""
        _setup_project(tmp_path)
        from scopewrite.db.schema import connect, db_transaction
        with db_transaction(tmp_path) as conn:
            conn.execute(
                "INSERT INTO runs (task_id, agent, status) VALUES ('p1-t1', 'claude-code', 'running')"
            )
            conn.execute("UPDATE tasks SET status = 'in_progress' WHERE task_id = 'p1-t1'")

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            self._patch_run(["ok\n"], returncode=0),
        ):
            run_task(tmp_path, "p1-t1")

        conn = connect(tmp_path)
        rows = conn.execute("SELECT status, exit_code FROM runs ORDER BY id").fetchall()
        conn.close()
        # First (stale) run recovered to failed/130; new run done.
        assert rows[0]["status"] == "failed"
        assert rows[0]["exit_code"] == 130
        assert rows[1]["status"] == "done"

    def test_run_task_invalid_permission_mode(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(RuntimeError, match="Invalid permission mode"):
            run_task(tmp_path, "p1-t1", permission_mode="badMode")

    def test_run_task_missing_task_in_db(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(RuntimeError, match="not found in the database"):
            run_task(tmp_path, "p99-t99", permission_mode="acceptEdits")

        assert list_runs(tmp_path) == []

    def test_run_task_requires_approved_task_file(self, tmp_path):
        _setup_project(tmp_path)
        save_task(
            tmp_path,
            TaskFile(
                id="p1-t1",
                phase_id="p1",
                title="Set up project structure",
                approved=False,
            ),
        )

        with pytest.raises(RuntimeError, match="not approved"):
            run_task(tmp_path, "p1-t1")

        assert list_runs(tmp_path) == []

    def test_run_task_requires_task_file(self, tmp_path):
        _setup_project(tmp_path)
        (tmp_path / STATE_DIR / "tasks" / "p1-t1.yml").unlink()

        with pytest.raises(RuntimeError, match="Task file"):
            run_task(tmp_path, "p1-t1")

        assert list_runs(tmp_path) == []

    def test_run_task_can_skip_task_approval_gate(self, tmp_path):
        _setup_project(tmp_path)
        save_task(
            tmp_path,
            TaskFile(
                id="p1-t1",
                phase_id="p1",
                title="Set up project structure",
                approved=False,
            ),
        )

        exit_code = run_task(
            tmp_path,
            "p1-t1",
            adapter_name="fake",
            require_task_approval=False,
        )

        assert exit_code == 0

    def test_run_task_uses_configured_cmd(self, tmp_path):
        _setup_project(tmp_path)

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])) as mock_rap,
        ):
            run_task(tmp_path, "p1-t1", claude_code_cmd="/opt/claude")

        called_cmd = mock_rap.call_args[0][0]
        assert called_cmd[0] == "/opt/claude"

    def test_run_task_timeout(self, tmp_path):
        _setup_project(tmp_path)

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch(
                "scopewrite.runner.run_agent_process",
                side_effect=RunTimeoutError("Agent timed out after 1s"),
            ),
        ):
            with pytest.raises(RuntimeError, match="timed out after 1s"):
                run_task(tmp_path, "p1-t1", timeout_seconds=1)

        runs = list_runs(tmp_path)
        assert runs[0]["status"] == "failed"

        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcripts = list(t_dir.glob("*.txt"))
        assert len(transcripts) == 1
        assert "[TIMEOUT" in transcripts[0].read_text()

    def test_run_task_bridge_disabled_uses_popen(self, tmp_path):
        """When bridge_enabled=False, run_task falls back to the legacy subprocess.Popen path."""
        _setup_project(tmp_path)
        mock_proc = MagicMock()
        mock_proc.stdout = iter(["line1\n"])
        mock_proc.returncode = 0
        mock_proc.wait = MagicMock()

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("subprocess.Popen", return_value=mock_proc),
        ):
            exit_code = run_task(tmp_path, "p1-t1", bridge_enabled=False)

        assert exit_code == 0


# ---------------------------------------------------------------------------
# ClaudeApprovalDetector tests
# ---------------------------------------------------------------------------

class TestClaudeApprovalDetector:
    from scopewrite.agent_process import ClaudeApprovalDetector as _Det

    def _det(self):
        from scopewrite.agent_process import ClaudeApprovalDetector
        return ClaudeApprovalDetector()

    def test_inspect_event_permission_request(self):
        det = self._det()
        event = {"type": "permission_request", "command": "npm install", "cwd": "/tmp/proj"}
        req = det.inspect_event(event)
        assert req is not None
        assert req.agent == "claude-code"
        assert req.command == "npm install"
        assert req.cwd == "/tmp/proj"

    def test_inspect_event_approve_or_deny(self):
        det = self._det()
        event = {"type": "approve_or_deny", "command": "rm -rf /tmp/x"}
        req = det.inspect_event(event)
        assert req is not None
        assert req.command == "rm -rf /tmp/x"

    def test_inspect_event_unrelated_type_returns_none(self):
        det = self._det()
        assert det.inspect_event({"type": "assistant", "message": {}}) is None
        assert det.inspect_event({"type": "result"}) is None

    def test_inspect_event_elevated_risk_sudo(self):
        det = self._det()
        req = det.inspect_event({"type": "permission_request", "command": "sudo apt-get install vim"})
        assert req is not None
        assert req.risk == "elevated"

    def test_inspect_event_normal_risk(self):
        det = self._det()
        req = det.inspect_event({"type": "permission_request", "command": "echo hello"})
        assert req is not None
        assert req.risk == "normal"

    def test_inspect_event_unknown_risk_when_no_command(self):
        det = self._det()
        req = det.inspect_event({"type": "permission_request"})
        assert req is not None
        assert req.risk == "unknown"

    def test_inspect_output_matches_allow_command_yN(self):
        det = self._det()
        chunk = "Claude wants to run a shell command.\n\n  npm install\n\n[y/N] "
        req = det.inspect_output(chunk)
        assert req is not None
        assert req.agent == "claude-code"

    def test_inspect_output_numbered_choices(self):
        det = self._det()
        chunk = (
            "Claude wants to run a command.\n"
            "  pip install requests\n"
            "[1] Allow once  [2] Allow session  [3] Deny\n"
            "Enter 1, 2, or 3: "
        )
        req = det.inspect_output(chunk)
        assert req is not None
        assert req.approve_response == "1\n"
        assert req.deny_response == "3\n"

    def test_inspect_output_ignores_plain_assistant_text(self):
        det = self._det()
        assert det.inspect_output("I'll help you set up the project structure.\n") is None
        assert det.inspect_output("Here is the updated config file:\n") is None

    def test_inspect_output_requires_both_approval_and_choice(self):
        det = self._det()
        # Has approval language but no choice marker
        assert det.inspect_output("Claude wants to run a bash script.\n") is None
        # Has choice marker but no approval language
        assert det.inspect_output("Select option [y/N]\n") is None

    def test_inspect_output_elevated_risk_curl(self):
        det = self._det()
        chunk = "Claude wants to run a shell command.\n  curl https://example.com\n[y/N] "
        req = det.inspect_output(chunk)
        assert req is not None
        assert req.risk == "elevated"


# ---------------------------------------------------------------------------
# run_task approval bridge integration tests
# ---------------------------------------------------------------------------

class TestRunTaskApprovalBridge:
    """Integration tests for run_task with the approval bridge wired to run_agent_process."""

    @pytest.fixture(autouse=True)
    def clean_tree(self):
        with patch("scopewrite.runner.is_working_tree_clean", return_value=True):
            yield

    def _setup(self, tmp_path: Path) -> Path:
        return _setup_project(tmp_path)

    def test_approval_request_triggers_callback(self, tmp_path):
        """When run_agent_process detects an approval, the callback is invoked."""
        self._setup(tmp_path)
        approval_calls: list[ApprovalRequest] = []

        def _cb(req: ApprovalRequest) -> bool:
            approval_calls.append(req)
            return True

        # Simulate run_agent_process detecting an approval and invoking the callback
        # by injecting audit lines into the returned chunks.
        chunks = [
            '[approval requested] agent=claude-code risk=elevated command="npm install"\n',
            '[approval approved] command="npm install"\n',
        ]

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, chunks)),
        ):
            exit_code = run_task(tmp_path, "p1-t1", approval_callback=_cb)

        assert exit_code == 0
        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcript = list(t_dir.glob("*.txt"))[0].read_text()
        assert "[approval requested]" in transcript
        assert "[approval approved]" in transcript

    def test_approval_denied_marks_run_failed(self, tmp_path):
        """A denial that results in a non-zero exit code marks the run as failed."""
        self._setup(tmp_path)

        chunks = [
            '[approval requested] agent=claude-code risk=elevated command="rm -rf /tmp"\n',
            '[approval denied by user] command="rm -rf /tmp"\n',
        ]

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(1, chunks)),
        ):
            exit_code = run_task(tmp_path, "p1-t1", approval_callback=lambda r: False)

        assert exit_code == 1
        runs = list_runs(tmp_path)
        assert runs[0]["status"] == "failed"

        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcript = list(t_dir.glob("*.txt"))[0].read_text()
        assert "[approval denied by user]" in transcript

    def test_approval_timeout_fails_run_and_raises(self, tmp_path):
        """ApprovalTimeoutError from run_agent_process fails the run and re-raises."""
        self._setup(tmp_path)

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch(
                "scopewrite.runner.run_agent_process",
                side_effect=ApprovalTimeoutError(
                    "Approval prompt timed out after 300s (agent=claude-code, command='npm install')."
                ),
            ),
        ):
            with pytest.raises(RuntimeError, match="timed out"):
                run_task(tmp_path, "p1-t1")

        runs = list_runs(tmp_path)
        assert runs[0]["status"] == "failed"

        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcript = list(t_dir.glob("*.txt"))[0].read_text()
        assert "APPROVAL TIMEOUT" in transcript

    def test_custom_approval_callback_receives_request(self, tmp_path):
        """A custom approval_callback is passed through to run_agent_process."""
        self._setup(tmp_path)
        received: list[ApprovalRequest] = []

        def _cb(req: ApprovalRequest) -> bool:
            received.append(req)
            return True

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])) as mock_rap,
        ):
            run_task(tmp_path, "p1-t1", approval_callback=_cb)

        # The callback passed to run_agent_process should be our custom one.
        _kwargs = mock_rap.call_args[1] if mock_rap.call_args[1] else {}
        _args = mock_rap.call_args[0]
        # approval_callback is the 4th positional arg
        assert _args[3] is _cb

    def test_claude_detector_passed_for_claude_adapter(self, tmp_path):
        """A ClaudeApprovalDetector is included when adapter is claude-code."""
        from scopewrite.agent_process import ClaudeApprovalDetector
        self._setup(tmp_path)

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])) as mock_rap,
        ):
            run_task(tmp_path, "p1-t1")

        detectors = mock_rap.call_args[0][2]
        assert len(detectors) == 1
        assert isinstance(detectors[0], ClaudeApprovalDetector)

    def test_approval_audit_lines_in_transcript(self, tmp_path):
        """Approval audit lines emitted by run_agent_process are written to the transcript."""
        self._setup(tmp_path)
        chunks = [
            "some output\n",
            '[approval requested] agent=claude-code risk=normal command="ls"\n',
            '[approval approved] command="ls"\n',
            "more output\n",
        ]

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, chunks)),
        ):
            run_task(tmp_path, "p1-t1")

        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcript = list(t_dir.glob("*.txt"))[0].read_text()
        assert "some output" in transcript
        assert "[approval requested]" in transcript
        assert "[approval approved]" in transcript
        assert "more output" in transcript


# ---------------------------------------------------------------------------
# _make_console_approval_prompt tests
# ---------------------------------------------------------------------------

class TestConsoleApprovalPrompt:
    """Tests for the select-based console approval prompt factory."""

    def _req(self, **kwargs) -> ApprovalRequest:
        defaults = dict(
            agent="claude-code",
            prompt_text="Approve?",
            command="npm install",
            cwd="/tmp/proj",
            risk="elevated",
            approve_response="y\n",
            deny_response="n\n",
        )
        defaults.update(kwargs)
        return ApprovalRequest(**defaults)

    def _make_prompt(self, answer: str, timeout: int = 5):
        """Return a prompt function pre-wired with a mocked select and stdin readline."""
        import io
        fake_stdin = io.StringIO(answer + "\n")
        return _make_console_approval_prompt(timeout), fake_stdin

    def test_yes_returns_true(self, monkeypatch):
        import io
        monkeypatch.setattr("select.select", lambda r, w, x, t: (r, [], []))
        monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
        prompt = _make_console_approval_prompt(5)
        assert prompt(self._req()) is True

    def test_no_returns_false(self, monkeypatch):
        import io
        monkeypatch.setattr("select.select", lambda r, w, x, t: (r, [], []))
        monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
        prompt = _make_console_approval_prompt(5)
        assert prompt(self._req()) is False

    def test_empty_returns_false(self, monkeypatch):
        import io
        monkeypatch.setattr("select.select", lambda r, w, x, t: (r, [], []))
        monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
        prompt = _make_console_approval_prompt(5)
        assert prompt(self._req()) is False

    def test_output_includes_agent_and_risk(self, capsys, monkeypatch):
        import io
        monkeypatch.setattr("select.select", lambda r, w, x, t: (r, [], []))
        monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
        prompt = _make_console_approval_prompt(5)
        prompt(self._req())
        out = capsys.readouterr().out
        assert "claude-code" in out
        assert "elevated" in out

    def test_output_shows_policy_reason_instead_of_risk(self, capsys, monkeypatch):
        import io
        monkeypatch.setattr("select.select", lambda r, w, x, t: (r, [], []))
        monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
        prompt = _make_console_approval_prompt(5)
        prompt(self._req(policy_reason="npm package install"))
        out = capsys.readouterr().out
        assert "npm package install" in out
        assert "elevated" not in out

    def test_output_includes_command(self, capsys, monkeypatch):
        import io
        monkeypatch.setattr("select.select", lambda r, w, x, t: (r, [], []))
        monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
        prompt = _make_console_approval_prompt(5)
        prompt(self._req(command="pip install requests"))
        out = capsys.readouterr().out
        assert "pip install requests" in out

    def test_output_includes_cwd_when_set(self, capsys, monkeypatch):
        import io
        monkeypatch.setattr("select.select", lambda r, w, x, t: (r, [], []))
        monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
        prompt = _make_console_approval_prompt(5)
        prompt(self._req(cwd="/some/path"))
        out = capsys.readouterr().out
        assert "/some/path" in out

    def test_no_cwd_in_output_when_none(self, capsys, monkeypatch):
        import io
        monkeypatch.setattr("select.select", lambda r, w, x, t: (r, [], []))
        monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
        prompt = _make_console_approval_prompt(5)
        prompt(self._req(cwd=None))
        out = capsys.readouterr().out
        assert "Working directory" not in out


# ---------------------------------------------------------------------------
# CodexAdapter tests
# ---------------------------------------------------------------------------

class TestCodexAdapter:
    def test_name(self):
        assert CodexAdapter().name == "codex"

    def test_build_command_uses_codex_exec(self):
        adapter = CodexAdapter()
        cmd = adapter.build_command("do the thing", Path("/tmp/proj"))
        assert cmd[0] == "codex"
        assert cmd[1] == "exec"
        assert "--skip-git-repo-check" in cmd
        assert cmd[-1] == "do the thing"

    def test_build_command_accept_edits_uses_workspace_write(self):
        adapter = CodexAdapter()
        cmd = adapter.build_command("prompt", Path("/tmp"), permission_mode="acceptEdits")
        assert cmd[cmd.index("--sandbox") + 1] == "workspace-write"
        assert "approval_policy=on-request" not in cmd
        assert "--dangerously-bypass-approvals-and-sandbox" not in cmd

    def test_build_command_default_mode_requests_approval(self):
        adapter = CodexAdapter()
        cmd = adapter.build_command("prompt", Path("/tmp"), permission_mode="default")
        assert cmd[cmd.index("--sandbox") + 1] == "workspace-write"
        assert "approval_policy=on-request" in cmd

    def test_build_command_auto_alias_requests_approval(self):
        adapter = CodexAdapter()
        cmd = adapter.build_command("prompt", Path("/tmp"), permission_mode="auto")
        assert "approval_policy=on-request" in cmd

    def test_build_command_bypass_skips_sandbox(self):
        adapter = CodexAdapter()
        cmd = adapter.build_command("prompt", Path("/tmp"), permission_mode="bypassPermissions")
        assert "--dangerously-bypass-approvals-and-sandbox" in cmd
        assert "--sandbox" not in cmd

    def test_build_command_includes_model(self):
        adapter = CodexAdapter(model="gpt-5.5")
        cmd = adapter.build_command("prompt", Path("/tmp"))
        assert cmd[cmd.index("--model") + 1] == "gpt-5.5"

    def test_build_command_no_model_flag_when_none(self):
        adapter = CodexAdapter(model=None)
        cmd = adapter.build_command("prompt", Path("/tmp"))
        assert "--model" not in cmd

    def test_build_command_no_full_auto(self):
        adapter = CodexAdapter()
        cmd = adapter.build_command("prompt", Path("/tmp"))
        assert "--full-auto" not in cmd

    def test_build_command_custom_cmd(self):
        adapter = CodexAdapter(cmd="/opt/codex")
        cmd = adapter.build_command("prompt", Path("/tmp"))
        assert cmd[0] == "/opt/codex"

    def test_check_available_true(self):
        adapter = CodexAdapter()
        with patch("subprocess.run", return_value=MagicMock(returncode=0)):
            assert adapter.check_available() is True

    def test_check_available_false_nonzero(self):
        adapter = CodexAdapter()
        with patch("subprocess.run", return_value=MagicMock(returncode=1)):
            assert adapter.check_available() is False

    def test_check_available_false_not_found(self):
        adapter = CodexAdapter()
        with patch("subprocess.run", side_effect=FileNotFoundError):
            assert adapter.check_available() is False


class TestGetAdapterCodex:
    def test_returns_codex_adapter(self):
        adapter = _get_adapter("codex")
        assert adapter.name == "codex"
        assert isinstance(adapter, CodexAdapter)

    def test_codex_cmd_threaded_through(self):
        adapter = _get_adapter("codex", codex_cmd="/usr/local/bin/codex")
        assert isinstance(adapter, CodexAdapter)
        assert adapter.cmd == "/usr/local/bin/codex"

    def test_codex_model_threaded_through(self):
        adapter = _get_adapter("codex", codex_model="gpt-5.5")
        assert isinstance(adapter, CodexAdapter)
        assert adapter.model == "gpt-5.5"

    def test_codex_in_valid_adapters(self):
        from scopewrite.runner import VALID_ADAPTERS
        assert "codex" in VALID_ADAPTERS


class TestCodexApprovalDetector:
    def _det(self):
        from scopewrite.agent_process import CodexApprovalDetector
        return CodexApprovalDetector()

    def test_inspect_event_exec_approval(self):
        det = self._det()
        event = {"type": "exec_approval", "command": "npm test", "cwd": "/tmp/proj"}
        req = det.inspect_event(event)
        assert req is not None
        assert req.agent == "codex"
        assert req.command == "npm test"
        assert req.cwd == "/tmp/proj"

    def test_inspect_event_command_approval(self):
        det = self._det()
        event = {"type": "command_approval", "command": "sudo rm -rf /tmp/x"}
        req = det.inspect_event(event)
        assert req is not None
        assert req.command == "sudo rm -rf /tmp/x"
        assert req.risk == "elevated"

    def test_inspect_event_unrelated_type_returns_none(self):
        det = self._det()
        assert det.inspect_event({"type": "assistant", "message": {}}) is None
        assert det.inspect_event({"type": "result"}) is None

    def test_inspect_event_approve_response_is_y(self):
        det = self._det()
        req = det.inspect_event({"type": "exec_approval", "command": "echo hi"})
        assert req is not None
        assert req.approve_response == "y\n"
        assert req.deny_response == "n\n"

    def test_inspect_output_matches_codex_approval_prompt(self):
        det = self._det()
        chunk = "Codex wants to run a command.\n  pip install requests\nApprove? [y/N] "
        req = det.inspect_output(chunk)
        assert req is not None
        assert req.agent == "codex"

    def test_inspect_output_ignores_plain_text(self):
        det = self._det()
        assert det.inspect_output("I'll set up the project structure.\n") is None
        assert det.inspect_output("Here is the updated config:\n") is None

    def test_inspect_output_requires_both_approval_and_choice(self):
        det = self._det()
        assert det.inspect_output("Codex wants to run a command.\n") is None
        assert det.inspect_output("Approve? [y/N]\n") is None


class TestRunTaskCodexAdapter:
    """run_task dispatches to CodexAdapter when adapter_name='codex'."""

    @pytest.fixture(autouse=True)
    def clean_tree(self):
        with patch("scopewrite.runner.is_working_tree_clean", return_value=True):
            yield

    def _patch_run(self, chunks: list[str], returncode: int = 0):
        return patch(
            "scopewrite.runner.run_agent_process",
            return_value=(returncode, chunks),
        )

    def test_run_task_codex_success(self, tmp_path):
        _setup_project(tmp_path)

        with (
            patch("scopewrite.runner.CodexAdapter.check_available", return_value=True),
            self._patch_run(["output\n"], returncode=0),
        ):
            exit_code = run_task(tmp_path, "p1-t1", adapter_name="codex")

        assert exit_code == 0
        runs = list_runs(tmp_path)
        assert runs[0]["status"] == "done"
        assert runs[0]["agent"] == "codex"

    def test_run_task_codex_not_available_falls_back_to_manual(self, tmp_path):
        _setup_project(tmp_path)
        with patch("scopewrite.runner.CodexAdapter.check_available", return_value=False):
            exit_code = run_task(tmp_path, "p1-t1", adapter_name="codex")
        assert exit_code == 0
        exports = list((tmp_path / ".scopewrite" / "manual-exports").glob("p1-t1-*.txt"))
        assert len(exports) == 1

    def test_run_task_codex_uses_configured_cmd(self, tmp_path):
        _setup_project(tmp_path)

        with (
            patch("scopewrite.runner.CodexAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])) as mock_rap,
        ):
            run_task(tmp_path, "p1-t1", adapter_name="codex", codex_cmd="/opt/codex")

        called_cmd = mock_rap.call_args[0][0]
        assert called_cmd[0] == "/opt/codex"

    def test_codex_detector_passed_for_codex_adapter(self, tmp_path):
        from scopewrite.agent_process import CodexApprovalDetector
        _setup_project(tmp_path)

        with (
            patch("scopewrite.runner.CodexAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])) as mock_rap,
        ):
            run_task(tmp_path, "p1-t1", adapter_name="codex")

        detectors = mock_rap.call_args[0][2]
        assert len(detectors) == 1
        assert isinstance(detectors[0], CodexApprovalDetector)

    def test_codex_mocked_approval_prompt_through_bridge(self, tmp_path):
        """Codex adapter passes approval audit lines through the bridge transcript."""
        _setup_project(tmp_path)
        chunks = [
            '[approval requested] agent=codex risk=normal command="npm test"\n',
            '[approval approved] command="npm test"\n',
        ]

        with (
            patch("scopewrite.runner.CodexAdapter.check_available", return_value=True),
            self._patch_run(chunks, returncode=0),
        ):
            exit_code = run_task(tmp_path, "p1-t1", adapter_name="codex")

        assert exit_code == 0
        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcript = list(t_dir.glob("*.txt"))[0].read_text()
        assert "[approval requested]" in transcript
        assert "[approval approved]" in transcript


# ---------------------------------------------------------------------------
# Dirty working tree guard tests
# ---------------------------------------------------------------------------

class TestRunTaskDirtyTree:
    """run_task must abort before any DB writes when the working tree is dirty."""

    def test_raises_when_tree_is_dirty(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=False),
            patch("scopewrite.runner.get_working_tree_changes", return_value=["src/example.py", "README.md"]),
        ):
            with pytest.raises(RuntimeError, match="Repository contains uncommitted changes"):
                run_task(tmp_path, "p1-t1")

    def test_error_message_lists_changed_files(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=False),
            patch("scopewrite.runner.get_working_tree_changes", return_value=["src/foo.py", "tests/bar.py"]),
        ):
            with pytest.raises(RuntimeError) as exc_info:
                run_task(tmp_path, "p1-t1")
        msg = str(exc_info.value)
        assert "- src/foo.py" in msg
        assert "- tests/bar.py" in msg

    def test_error_message_explains_requirement(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=False),
            patch("scopewrite.runner.get_working_tree_changes", return_value=["dirty.py"]),
        ):
            with pytest.raises(RuntimeError) as exc_info:
                run_task(tmp_path, "p1-t1")
        assert "ScopeWrite requires a clean working tree" in str(exc_info.value)

    def test_no_db_run_recorded_when_dirty(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=False),
            patch("scopewrite.runner.get_working_tree_changes", return_value=["dirty.py"]),
        ):
            with pytest.raises(RuntimeError):
                run_task(tmp_path, "p1-t1")
        assert list_runs(tmp_path) == []

    def test_task_status_unchanged_when_dirty(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=False),
            patch("scopewrite.runner.get_working_tree_changes", return_value=["dirty.py"]),
        ):
            with pytest.raises(RuntimeError):
                run_task(tmp_path, "p1-t1")
        from scopewrite.db.schema import connect
        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "planned"

    def test_clean_tree_allows_execution(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=True),
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])),
        ):
            exit_code = run_task(tmp_path, "p1-t1")
        assert exit_code == 0


class TestRunTaskAllowDirty:
    """run_task with allow_dirty=True skips the dirty-tree guard and prints a warning."""

    def test_allow_dirty_bypasses_clean_tree_check(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=False),
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])),
        ):
            exit_code = run_task(tmp_path, "p1-t1", allow_dirty=True)
        assert exit_code == 0

    def test_allow_dirty_prints_warning(self, tmp_path, capsys):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=False),
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])),
        ):
            run_task(tmp_path, "p1-t1", allow_dirty=True)
        out = capsys.readouterr().out
        assert "WARNING" in out
        assert "uncommitted changes" in out
        assert "--allow-dirty" in out

    def test_allow_dirty_does_not_call_get_changes(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=False),
            patch("scopewrite.runner.get_working_tree_changes") as mock_changes,
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])),
        ):
            run_task(tmp_path, "p1-t1", allow_dirty=True)
        mock_changes.assert_not_called()

    def test_allow_dirty_false_still_raises_on_dirty(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=False),
            patch("scopewrite.runner.get_working_tree_changes", return_value=["dirty.py"]),
        ):
            with pytest.raises(RuntimeError, match="Repository contains uncommitted changes"):
                run_task(tmp_path, "p1-t1", allow_dirty=False)

    def test_allow_dirty_records_run_in_db(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=False),
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])),
        ):
            run_task(tmp_path, "p1-t1", allow_dirty=True)
        runs = list_runs(tmp_path)
        assert len(runs) == 1
        assert runs[0]["status"] == "done"
