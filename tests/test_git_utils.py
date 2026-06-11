"""Tests for Phase 9: git utilities."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scopewrite.db.schema import init_db
from scopewrite.git_utils import (
    _call_ollama,
    _extract_sha,
    _record_commit,
    commit_task,
    default_commit_message,
    git_commit_if_changed,
    git_commit_paths_if_changed,
    get_task_title,
    get_working_tree_changes,
    git_stage_all,
    git_status_detailed,
    git_status_short,
    is_working_tree_clean,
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

    def test_parses_sha_from_root_commit_output(self):
        output = "[main (root-commit) abc1234] Initial commit\n 17 files changed"
        assert _extract_sha(output) == "abc1234"

    def test_returns_empty_string_on_no_match(self):
        assert _extract_sha("unexpected output") == ""

    def test_handles_empty_output(self):
        assert _extract_sha("") == ""


class TestGitCommitIfChanged:
    def test_returns_none_when_working_tree_clean(self, tmp_path):
        with (
            patch("scopewrite.git_utils.is_working_tree_clean", return_value=True),
            patch("scopewrite.git_utils.git_commit") as mock_commit,
        ):
            assert git_commit_if_changed(tmp_path, "Initial commit") is None

        mock_commit.assert_not_called()

    def test_commits_when_working_tree_dirty(self, tmp_path):
        with (
            patch("scopewrite.git_utils.is_working_tree_clean", return_value=False),
            patch("scopewrite.git_utils.git_commit", return_value="abc1234") as mock_commit,
        ):
            assert git_commit_if_changed(tmp_path, "Initial commit") == "abc1234"

        mock_commit.assert_called_once_with(tmp_path, "Initial commit")


class TestGitCommitPathsIfChanged:
    def test_returns_none_when_paths_have_no_staged_changes(self, tmp_path):
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            return _mock_run(returncode=0)

        with patch("subprocess.run", side_effect=fake_run):
            result = git_commit_paths_if_changed(
                tmp_path,
                [".scopewrite/plan.yml"],
                "Plan added",
            )

        assert result is None
        assert calls == [
            ["git", "add", "-A", "--", ".scopewrite/plan.yml"],
            ["git", "diff", "--cached", "--quiet", "--", ".scopewrite/plan.yml"],
        ]

    def test_commits_only_requested_paths(self, tmp_path):
        calls = []
        responses = [
            _mock_run(returncode=0),
            _mock_run(returncode=1),
            _mock_run(stdout="[main abc1234] Plan added\n", returncode=0),
        ]

        def fake_run(command, **kwargs):
            calls.append(command)
            return responses.pop(0)

        with patch("subprocess.run", side_effect=fake_run):
            result = git_commit_paths_if_changed(
                tmp_path,
                [".scopewrite/plan.yml"],
                "Plan added",
            )

        assert result == "abc1234"
        assert calls == [
            ["git", "add", "-A", "--", ".scopewrite/plan.yml"],
            ["git", "diff", "--cached", "--quiet", "--", ".scopewrite/plan.yml"],
            ["git", "commit", "-m", "Plan added", "--", ".scopewrite/plan.yml"],
        ]

    def test_raises_on_git_diff_error(self, tmp_path):
        responses = [
            _mock_run(returncode=0),
            _mock_run(returncode=2),
        ]

        def fake_run(command, **kwargs):
            return responses.pop(0)

        with patch("subprocess.run", side_effect=fake_run):
            with pytest.raises(RuntimeError, match="git diff failed"):
                git_commit_paths_if_changed(tmp_path, ["some/file.py"], "msg")


class TestDefaultCommitMessage:
    def test_formats_correctly(self):
        msg = default_commit_message("p1-t1", "Set up project structure")
        assert msg == "feat(p1-t1): Set up project structure"


class TestCallOllama:
    def test_timeout_error_includes_diagnostic_context(self):
        with patch("scopewrite.git_utils.urllib.request.urlopen", side_effect=TimeoutError("slow")):
            with pytest.raises(RuntimeError, match="timed out after 5s"):
                _call_ollama("hello", "http://localhost:11434", "llama3", timeout_seconds=5)

    def test_http_error_includes_response_body(self):
        import io
        from urllib.error import HTTPError

        err = HTTPError(
            "http://localhost:11434/api/generate",
            500,
            "server error",
            {},
            io.BytesIO(b"model failed"),
        )
        with patch("scopewrite.git_utils.urllib.request.urlopen", side_effect=err):
            with pytest.raises(RuntimeError, match="model failed"):
                _call_ollama("hello", "http://localhost:11434", "llama3")

    def test_disables_thinking_in_payload(self):
        import io
        import json

        captured: list[dict] = []

        def fake_urlopen(req, timeout):
            captured.append(json.loads(req.data.decode()))
            return io.BytesIO(b'{"response": "feat/auth"}')

        with patch("scopewrite.git_utils.urllib.request.urlopen", side_effect=fake_urlopen):
            result = _call_ollama("hello", "http://localhost:11434", "llama3")
        assert result == "feat/auth"
        assert captured[0]["think"] is False

    def test_retries_without_think_when_server_rejects_it(self):
        import io
        import json
        from urllib.error import HTTPError

        calls: list[dict] = []

        def fake_urlopen(req, timeout):
            payload = json.loads(req.data.decode())
            calls.append(payload)
            if "think" in payload:
                raise HTTPError(
                    "http://localhost:11434/api/generate",
                    400,
                    "bad request",
                    {},
                    io.BytesIO(b'{"error":"model does not support think"}'),
                )
            return io.BytesIO(b'{"response": "feat/auth"}')

        with patch("scopewrite.git_utils.urllib.request.urlopen", side_effect=fake_urlopen):
            result = _call_ollama("hello", "http://localhost:11434", "llama3")
        assert result == "feat/auth"
        assert len(calls) == 2
        assert "think" not in calls[1]


class TestGitStatusDetailed:
    def test_parses_staged_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("M  src/foo.py\n")):
            summary = git_status_detailed(tmp_path)
        assert "src/foo.py" in summary.staged
        assert not summary.unstaged
        assert not summary.untracked

    def test_parses_unstaged_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run(" M src/bar.py\n")):
            summary = git_status_detailed(tmp_path)
        assert not summary.staged
        assert "src/bar.py" in summary.unstaged

    def test_parses_untracked_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("?? notes.txt\n")):
            summary = git_status_detailed(tmp_path)
        assert "notes.txt" in summary.untracked
        assert not summary.staged

    def test_has_changes_false_when_clean(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("")):
            summary = git_status_detailed(tmp_path)
        assert not summary.has_changes

    def test_raises_on_git_failure(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("", returncode=128, stderr="fatal: not a git repo")):
            with pytest.raises(RuntimeError, match="git status failed"):
                git_status_detailed(tmp_path)

    def test_detects_state_db_as_local_state(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("?? .scopewrite/state.db\n")):
            summary = git_status_detailed(tmp_path)
        assert ".scopewrite/state.db" in summary.local_state_files()

    def test_detects_transcript_as_local_state(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("?? .scopewrite/transcripts/p1-t1/run.txt\n")):
            summary = git_status_detailed(tmp_path)
        assert ".scopewrite/transcripts/p1-t1/run.txt" in summary.local_state_files()

    def test_detects_prompt_file_as_local_state(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("?? .scopewrite/prompts/p1/p1-t1.md\n")):
            summary = git_status_detailed(tmp_path)
        assert ".scopewrite/prompts/p1/p1-t1.md" in summary.local_state_files()

    def test_normal_files_not_flagged_as_local_state(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("M  src/foo.py\n")):
            summary = git_status_detailed(tmp_path)
        assert summary.local_state_files() == []


class TestIsWorkingTreeClean:
    def test_returns_true_when_clean(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("")):
            assert is_working_tree_clean(tmp_path) is True

    def test_returns_false_when_staged_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("M  src/foo.py\n")):
            assert is_working_tree_clean(tmp_path) is False

    def test_returns_false_when_unstaged_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run(" M src/bar.py\n")):
            assert is_working_tree_clean(tmp_path) is False

    def test_returns_false_when_untracked_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("?? notes.txt\n")):
            assert is_working_tree_clean(tmp_path) is False

    def test_returns_false_on_git_failure(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("", returncode=128, stderr="fatal")):
            assert is_working_tree_clean(tmp_path) is False

    def test_returns_false_on_os_error(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", side_effect=OSError("git not found")):
            assert is_working_tree_clean(tmp_path) is False


class TestGetWorkingTreeChanges:
    def test_returns_empty_when_clean(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("")):
            assert get_working_tree_changes(tmp_path) == []

    def test_returns_staged_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("M  src/foo.py\n")):
            assert get_working_tree_changes(tmp_path) == ["src/foo.py"]

    def test_returns_unstaged_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run(" M src/bar.py\n")):
            assert get_working_tree_changes(tmp_path) == ["src/bar.py"]

    def test_returns_untracked_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("?? notes.txt\n")):
            assert get_working_tree_changes(tmp_path) == ["notes.txt"]

    def test_returns_deleted_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run(" D old.py\n")):
            assert get_working_tree_changes(tmp_path) == ["old.py"]

    def test_returns_destination_of_renamed_file(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("R  old.py -> new.py\n")):
            assert get_working_tree_changes(tmp_path) == ["new.py"]

    def test_returns_multiple_files(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("M  src/a.py\n?? b.txt\n D c.py\n")):
            result = get_working_tree_changes(tmp_path)
        assert result == ["src/a.py", "b.txt", "c.py"]

    def test_returns_empty_on_git_failure(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("", returncode=128, stderr="fatal")):
            assert get_working_tree_changes(tmp_path) == []

    def test_returns_empty_on_os_error(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", side_effect=OSError("git not found")):
            assert get_working_tree_changes(tmp_path) == []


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

    def test_raises_on_git_failure(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("", returncode=128, stderr="fatal: not a git repo")):
            with pytest.raises(RuntimeError, match="git status failed"):
                git_status_short(tmp_path)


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
