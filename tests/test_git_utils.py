"""Tests for Phase 9: git utilities."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scopewrite.db.schema import init_db
from scopewrite.git_utils import (
    _extract_sha,
    _record_commit,
    commit_task,
    default_commit_message,
    get_task_title,
    git_stage_all,
    git_status_short,
    list_commits,
)
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.state import STATE_DIR


def _setup_project(tmp_path: Path) -> Path:
    (tmp_path / STATE_DIR).mkdir()
    init_db(tmp_path)
    phases = [PlanPhase(id="p1", title="Foundation", tasks=[
        PlanTask(id="p1-t1", title="Set up project structure"),
    ])]
    save_plan(tmp_path, phases)
    return tmp_path


def _mock_run(stdout: str = "", returncode: int = 0, stderr: str = ""):
    mock = MagicMock()
    mock.stdout = stdout
    mock.stderr = stderr
    mock.returncode = returncode
    return mock


class TestExtractSha:
    def test_parses_sha_from_commit_output(self):
        output = "[main abc1234] feat(p1-t1): do the thing\n 1 file changed"
        assert _extract_sha(output) == "abc1234"

    def test_returns_empty_string_on_no_match(self):
        assert _extract_sha("unexpected output") == ""

    def test_handles_empty_output(self):
        assert _extract_sha("") == ""


class TestDefaultCommitMessage:
    def test_formats_correctly(self):
        msg = default_commit_message("p1-t1", "Set up project structure")
        assert msg == "feat(p1-t1): Set up project structure"


class TestGitStatusShort:
    def test_returns_status_output(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("M  src/foo.py\n")):
            result = git_status_short(tmp_path)
        assert "foo.py" in result

    def test_returns_empty_when_clean(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("")):
            result = git_status_short(tmp_path)
        assert result == ""


class TestGitStageAll:
    def test_success(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run(returncode=0)):
            git_stage_all(tmp_path)

    def test_raises_on_failure(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run(returncode=1, stderr="error")):
            with pytest.raises(RuntimeError, match="git add failed"):
                git_stage_all(tmp_path)


class TestGetTaskTitle:
    def test_returns_title_for_known_task(self, tmp_path):
        _setup_project(tmp_path)
        title = get_task_title(tmp_path, "p1-t1")
        assert title == "Set up project structure"

    def test_returns_none_for_unknown_task(self, tmp_path):
        _setup_project(tmp_path)
        assert get_task_title(tmp_path, "p99-t99") is None


class TestRecordAndListCommits:
    def test_empty_when_no_commits(self, tmp_path):
        _setup_project(tmp_path)
        assert list_commits(tmp_path) == []

    def test_records_commit(self, tmp_path):
        _setup_project(tmp_path)
        _record_commit(tmp_path, "p1-t1", "feat(p1-t1): setup", "abc123")
        commits = list_commits(tmp_path)
        assert len(commits) == 1
        assert commits[0]["task_id"] == "p1-t1"
        assert commits[0]["sha"] == "abc123"
        assert commits[0]["message"] == "feat(p1-t1): setup"

    def test_ordered_newest_first(self, tmp_path):
        _setup_project(tmp_path)
        _record_commit(tmp_path, "p1-t1", "first", "aaa")
        _record_commit(tmp_path, "p1-t1", "second", "bbb")
        commits = list_commits(tmp_path)
        assert commits[0]["sha"] == "bbb"
        assert commits[1]["sha"] == "aaa"


class TestCommitTask:
    def test_success_records_in_db(self, tmp_path):
        _setup_project(tmp_path)
        commit_output = "[main abc1234] feat(p1-t1): setup\n 1 file changed\n"
        with patch("subprocess.run", return_value=_mock_run(stdout=commit_output, returncode=0)):
            sha = commit_task(tmp_path, "p1-t1", "feat(p1-t1): setup")
        assert sha == "abc1234"
        commits = list_commits(tmp_path)
        assert len(commits) == 1
        assert commits[0]["sha"] == "abc1234"

    def test_raises_when_git_commit_fails(self, tmp_path):
        _setup_project(tmp_path)
        with patch(
            "subprocess.run",
            side_effect=[
                _mock_run(returncode=0),  # git add
                _mock_run(returncode=1, stderr="nothing to commit"),  # git commit
            ],
        ):
            with pytest.raises(RuntimeError, match="git commit failed"):
                commit_task(tmp_path, "p1-t1", "feat(p1-t1): setup")
