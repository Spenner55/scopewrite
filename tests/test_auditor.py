"""Tests for Phase 9: audit (git diff + transcript retrieval)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scopewrite.auditor import get_git_diff, get_git_diff_stat, get_git_status, get_last_transcript
from scopewrite.db.schema import init_db
from scopewrite.state import STATE_DIR


def _setup_project(tmp_path: Path) -> Path:
    (tmp_path / STATE_DIR).mkdir()
    init_db(tmp_path)
    return tmp_path


def _mock_run(stdout: str, returncode: int = 0):
    mock = MagicMock()
    mock.stdout = stdout
    mock.returncode = returncode
    return mock


def _mock_run_fail(stderr: str = "fatal: not a git repository") -> MagicMock:
    mock = MagicMock()
    mock.stdout = ""
    mock.stderr = stderr
    mock.returncode = 128
    return mock


class TestGetGitDiffStat:
    def test_returns_stat_output(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("file.py | 10 ++++\n")):
            result = get_git_diff_stat(tmp_path)
        assert "file.py" in result

    def test_returns_fallback_when_empty(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("")):
            result = get_git_diff_stat(tmp_path)
        assert result == "(no uncommitted changes)"

    def test_raises_on_git_failure(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run_fail()):
            with pytest.raises(RuntimeError, match="git diff --stat failed"):
                get_git_diff_stat(tmp_path)


class TestGetGitDiff:
    def test_returns_diff_output(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("diff --git a/f b/f\n")):
            result = get_git_diff(tmp_path)
        assert "diff" in result

    def test_returns_fallback_when_empty(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("")):
            result = get_git_diff(tmp_path)
        assert result == "(no uncommitted changes)"

    def test_raises_on_git_failure(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run_fail()):
            with pytest.raises(RuntimeError, match="git diff failed"):
                get_git_diff(tmp_path)


class TestGetGitStatus:
    def test_returns_status_output(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("M  src/foo.py\n")):
            result = get_git_status(tmp_path)
        assert "foo.py" in result

    def test_returns_fallback_when_clean(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run("")):
            result = get_git_status(tmp_path)
        assert result == "(working tree clean)"

    def test_raises_on_git_failure(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.run", return_value=_mock_run_fail()):
            with pytest.raises(RuntimeError, match="git status failed"):
                get_git_status(tmp_path)


class TestGetLastTranscript:
    def test_returns_none_when_no_transcript_dir(self, tmp_path):
        _setup_project(tmp_path)
        assert get_last_transcript(tmp_path, "p1-t1") is None

    def test_returns_none_when_dir_empty(self, tmp_path):
        _setup_project(tmp_path)
        t_dir = tmp_path / STATE_DIR / "transcripts" / "p1-t1"
        t_dir.mkdir(parents=True)
        assert get_last_transcript(tmp_path, "p1-t1") is None

    def test_returns_most_recent_transcript(self, tmp_path):
        _setup_project(tmp_path)
        t_dir = tmp_path / STATE_DIR / "transcripts" / "p1-t1"
        t_dir.mkdir(parents=True)
        (t_dir / "20240101T000000.txt").write_text("old content")
        (t_dir / "20240102T000000.txt").write_text("new content")
        result = get_last_transcript(tmp_path, "p1-t1")
        assert result == "new content"

    def test_reads_single_transcript(self, tmp_path):
        _setup_project(tmp_path)
        t_dir = tmp_path / STATE_DIR / "transcripts" / "p1-t1"
        t_dir.mkdir(parents=True)
        (t_dir / "20240101T120000.txt").write_text("agent output here")
        assert get_last_transcript(tmp_path, "p1-t1") == "agent output here"
