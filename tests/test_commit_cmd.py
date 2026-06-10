"""Tests for commit command behavior: task ID validation, git failures, state-file warnings."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import typer

from scopewrite.commands.commit import cmd_commit_task
from scopewrite.config import AgentConfig, SafetyConfig, ScopeWriteConfig
from scopewrite.db.schema import init_db
from scopewrite.git_utils import GitStatusSummary
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.state import STATE_DIR

# A config that uses the default (non-ollama) commit generator so tests never
# attempt a real network call, with the audit gate off (covered separately in
# test_safety_flags.py).
_DEFAULT_CFG = ScopeWriteConfig(
    agent=AgentConfig(commit_generator="default"),
    safety=SafetyConfig(audit_before_commit_required=False),
)


def _setup_project(tmp_path: Path) -> Path:
    (tmp_path / STATE_DIR).mkdir()
    init_db(tmp_path)
    phases = [PlanPhase(id="p1", title="Foundation", tasks=[
        PlanTask(id="p1-t1", title="Set up project structure"),
    ])]
    save_plan(tmp_path, phases)
    return tmp_path


def _mock_summary(**kwargs) -> GitStatusSummary:
    defaults = dict(staged=["src/app.py"], unstaged=[], untracked=[])
    defaults.update(kwargs)
    return GitStatusSummary(**defaults)


class TestTaskIdRequiredBeforeCommit:
    def test_rejects_nonexistent_task_with_default_message(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit.load_config", return_value=_DEFAULT_CFG),
            pytest.raises(typer.Exit),
        ):
            cmd_commit_task("p99-t99", None, yes=True)

    def test_rejects_nonexistent_task_even_with_custom_message(self, tmp_path):
        """A custom --message must not bypass task-ID validation."""
        _setup_project(tmp_path)
        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit.load_config", return_value=_DEFAULT_CFG),
            pytest.raises(typer.Exit),
        ):
            cmd_commit_task("p99-t99", "custom message", yes=True)

    def test_accepts_existing_task_with_custom_message(self, tmp_path):
        _setup_project(tmp_path)
        summary = _mock_summary()
        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit.load_config", return_value=_DEFAULT_CFG),
            patch("scopewrite.commands.commit.git_status_detailed", return_value=summary),
            patch("scopewrite.git_utils.git_stage_all"),
            patch("scopewrite.git_utils.subprocess.run", return_value=MagicMock(
                returncode=0, stdout="[main abc1234] custom message\n", stderr=""
            )),
        ):
            cmd_commit_task("p1-t1", "custom message", yes=True)


class TestGitStatusFailure:
    def test_exits_when_git_status_raises(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit.load_config", return_value=_DEFAULT_CFG),
            patch(
                "scopewrite.commands.commit.git_status_detailed",
                side_effect=RuntimeError("git status failed: not a git repo"),
            ),
            pytest.raises(typer.Exit),
        ):
            cmd_commit_task("p1-t1", None, yes=True)

    def test_exits_when_working_tree_clean(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit.load_config", return_value=_DEFAULT_CFG),
            patch("scopewrite.commands.commit.git_status_detailed", return_value=GitStatusSummary()),
            pytest.raises(typer.Exit),
        ):
            cmd_commit_task("p1-t1", None, yes=True)


class TestStateFileWarning:
    def test_warns_about_state_db(self, tmp_path, capsys):
        _setup_project(tmp_path)
        summary = _mock_summary(untracked=[".scopewrite/state.db"])
        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit.load_config", return_value=_DEFAULT_CFG),
            patch("scopewrite.commands.commit.git_status_detailed", return_value=summary),
            patch("scopewrite.git_utils.git_stage_all"),
            patch("scopewrite.git_utils.subprocess.run", return_value=MagicMock(
                returncode=0, stdout="[main abc1234] feat(p1-t1): msg\n", stderr=""
            )),
        ):
            cmd_commit_task("p1-t1", "feat(p1-t1): msg", yes=True)
        # The warning is printed via rich console; just verify no crash occurs
        # and state.db is detected by local_state_files()
        assert ".scopewrite/state.db" in summary.local_state_files()

    def test_no_warning_for_normal_files(self, tmp_path):
        _setup_project(tmp_path)
        summary = _mock_summary(staged=["src/app.py"])
        assert summary.local_state_files() == []


class TestPathScopedCommit:
    """sw commit task stages only in-scope files (improvement plan 2.1)."""

    def _commit_with(self, tmp_path, summary, task_file=None, **cmd_kwargs):
        """Run cmd_commit_task with mocks; return the paths passed to commit_task."""
        captured = {}

        def _capture(project_root, task_id, message, paths=None):
            captured["paths"] = paths
            return "abc1234"

        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit.load_config", return_value=_DEFAULT_CFG),
            patch("scopewrite.commands.commit.git_status_detailed", return_value=summary),
            patch("scopewrite.commands.commit.load_task", return_value=task_file),
            patch("scopewrite.commands.commit.commit_task", side_effect=_capture),
        ):
            cmd_commit_task("p1-t1", "feat(p1-t1): msg", yes=True, **cmd_kwargs)
        return captured["paths"]

    def test_allowed_files_scope_commit(self, tmp_path):
        from scopewrite.tasks import TaskFile

        _setup_project(tmp_path)
        task = TaskFile(
            id="p1-t1", phase_id="p1", title="t", allowed_files=["src/*.py"]
        )
        summary = _mock_summary(
            staged=["src/app.py"], unstaged=["README.md"], untracked=["src/new.py"]
        )
        paths = self._commit_with(tmp_path, summary, task_file=task)
        assert paths == ["src/app.py", "src/new.py"]

    def test_state_files_excluded_by_default(self, tmp_path):
        _setup_project(tmp_path)
        summary = _mock_summary(
            staged=["src/app.py"],
            untracked=[".scopewrite/state.db", ".scopewrite/transcripts/p1-t1/x.txt"],
        )
        paths = self._commit_with(tmp_path, summary)
        assert paths == ["src/app.py"]

    def test_include_state_overrides_exclusion(self, tmp_path):
        _setup_project(tmp_path)
        summary = _mock_summary(staged=["src/app.py"], untracked=[".scopewrite/state.db"])
        paths = self._commit_with(tmp_path, summary, include_state=True)
        assert paths == ["src/app.py", ".scopewrite/state.db"]

    def test_forbidden_overlap_aborts(self, tmp_path):
        from scopewrite.tasks import TaskFile

        _setup_project(tmp_path)
        task = TaskFile(
            id="p1-t1", phase_id="p1", title="t", forbidden_files=["*.env", "secrets/*"]
        )
        summary = _mock_summary(staged=["src/app.py"], unstaged=["prod.env"])
        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit.load_config", return_value=_DEFAULT_CFG),
            patch("scopewrite.commands.commit.git_status_detailed", return_value=summary),
            patch("scopewrite.commands.commit.load_task", return_value=task),
            patch("scopewrite.commands.commit.commit_task") as mock_commit,
            pytest.raises(typer.Exit) as excinfo,
        ):
            cmd_commit_task("p1-t1", "feat(p1-t1): msg", yes=True)
        assert excinfo.value.exit_code == 1
        mock_commit.assert_not_called()

    def test_only_state_files_changed_exits_cleanly(self, tmp_path):
        _setup_project(tmp_path)
        summary = _mock_summary(staged=[], untracked=[".scopewrite/state.db"])
        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit.load_config", return_value=_DEFAULT_CFG),
            patch("scopewrite.commands.commit.git_status_detailed", return_value=summary),
            patch("scopewrite.commands.commit.load_task", return_value=None),
            patch("scopewrite.commands.commit.commit_task") as mock_commit,
            pytest.raises(typer.Exit) as excinfo,
        ):
            cmd_commit_task("p1-t1", "feat(p1-t1): msg", yes=True)
        assert excinfo.value.exit_code == 0
        mock_commit.assert_not_called()
