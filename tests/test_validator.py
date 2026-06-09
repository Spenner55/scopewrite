"""Tests for Phase 9: task validation."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import json

import pytest

from scopewrite.db.schema import init_db
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.state import STATE_DIR
from scopewrite.validator import (
    _record_validation,
    _truncate,
    _write_artifact,
    get_last_validation,
    list_validations,
    validate_task,
)


def _setup_project(tmp_path: Path) -> Path:
    state = tmp_path / STATE_DIR
    state.mkdir()
    init_db(tmp_path)
    phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Setup")])]
    save_plan(tmp_path, phases)
    return tmp_path


def _mock_popen(stdout_text: str, returncode: int = 0) -> MagicMock:
    mock_proc = MagicMock()
    mock_proc.communicate.return_value = (stdout_text, None)
    mock_proc.returncode = returncode
    return mock_proc


class TestRecordValidation:
    def test_records_passed(self, tmp_path):
        _setup_project(tmp_path)
        _record_validation(tmp_path, "p1-t1", "npm test", 0, "all good")
        rows = list_validations(tmp_path)
        assert len(rows) == 1
        assert rows[0]["status"] == "passed"
        assert rows[0]["exit_code"] == 0

    def test_records_failed(self, tmp_path):
        _setup_project(tmp_path)
        _record_validation(tmp_path, "p1-t1", "npm test", 1, "error output")
        rows = list_validations(tmp_path)
        assert rows[0]["status"] == "failed"
        assert rows[0]["exit_code"] == 1


class TestListValidations:
    def test_empty_when_no_validations(self, tmp_path):
        _setup_project(tmp_path)
        assert list_validations(tmp_path) == []

    def test_ordered_newest_first(self, tmp_path):
        _setup_project(tmp_path)
        _record_validation(tmp_path, "p1-t1", "cmd1", 0, "")
        _record_validation(tmp_path, "p1-t1", "cmd2", 1, "")
        rows = list_validations(tmp_path)
        assert rows[0]["command"] == "cmd2"
        assert rows[1]["command"] == "cmd1"


class TestGetLastValidation:
    def test_returns_none_when_no_validations(self, tmp_path):
        _setup_project(tmp_path)
        assert get_last_validation(tmp_path, "p1-t1") is None

    def test_returns_most_recent(self, tmp_path):
        _setup_project(tmp_path)
        _record_validation(tmp_path, "p1-t1", "old-cmd", 0, "")
        _record_validation(tmp_path, "p1-t1", "new-cmd", 1, "oops")
        result = get_last_validation(tmp_path, "p1-t1")
        assert result is not None
        assert result["command"] == "new-cmd"
        assert result["status"] == "failed"

    def test_filters_by_task_id(self, tmp_path):
        _setup_project(tmp_path)
        _record_validation(tmp_path, "p1-t1", "cmd-a", 0, "")
        _record_validation(tmp_path, "p2-t1", "cmd-b", 0, "")
        result = get_last_validation(tmp_path, "p1-t1")
        assert result["command"] == "cmd-a"


class TestValidateTask:
    def test_success_records_passed(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = _mock_popen("ok\n", returncode=0)
        with patch("subprocess.Popen", return_value=mock_proc):
            exit_code = validate_task(tmp_path, "p1-t1", "true")
        assert exit_code == 0
        rows = list_validations(tmp_path)
        assert rows[0]["status"] == "passed"
        last = get_last_validation(tmp_path, "p1-t1")
        assert last["output"] == "ok\n"

    def test_failure_records_failed(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = _mock_popen("error\n", returncode=1)
        with patch("subprocess.Popen", return_value=mock_proc):
            exit_code = validate_task(tmp_path, "p1-t1", "false")
        assert exit_code == 1
        rows = list_validations(tmp_path)
        assert rows[0]["status"] == "failed"

    def test_popen_exception_raises_and_records(self, tmp_path):
        _setup_project(tmp_path)
        with patch("subprocess.Popen", side_effect=OSError("no such file")):
            with pytest.raises(RuntimeError, match="Validation command failed to launch"):
                validate_task(tmp_path, "p1-t1", "badcmd")
        rows = list_validations(tmp_path)
        assert rows[0]["status"] == "failed"

    def test_stores_task_id_and_command(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = _mock_popen("", returncode=0)
        with patch("subprocess.Popen", return_value=mock_proc):
            validate_task(tmp_path, "p1-t1", "my-cmd --flag")
        rows = list_validations(tmp_path)
        assert rows[0]["task_id"] == "p1-t1"
        assert rows[0]["command"] == "my-cmd --flag"

    def test_no_shell_uses_shlex_split(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = _mock_popen("", returncode=0)
        with patch("subprocess.Popen", return_value=mock_proc) as mock_popen_cls:
            validate_task(tmp_path, "p1-t1", "npm test --watch", shell=False)
        call_args = mock_popen_cls.call_args
        # First positional arg should be a list, not a string
        assert call_args[0][0] == ["npm", "test", "--watch"]
        assert call_args[1]["shell"] is False

    def test_shell_true_passes_string(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = _mock_popen("", returncode=0)
        with patch("subprocess.Popen", return_value=mock_proc) as mock_popen_cls:
            validate_task(tmp_path, "p1-t1", "npm test && echo done", shell=True)
        call_args = mock_popen_cls.call_args
        assert call_args[0][0] == "npm test && echo done"
        assert call_args[1]["shell"] is True

    def test_timeout_kills_process_and_records_failed(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = MagicMock()
        mock_proc.communicate.side_effect = [
            subprocess.TimeoutExpired(cmd="sleep 99", timeout=1),
            ("partial output\n", None),
        ]
        with patch("subprocess.Popen", return_value=mock_proc):
            exit_code = validate_task(tmp_path, "p1-t1", "sleep 99", timeout_seconds=1)
        assert exit_code == 1
        mock_proc.kill.assert_called_once()
        rows = list_validations(tmp_path)
        assert rows[0]["status"] == "failed"
        last = get_last_validation(tmp_path, "p1-t1")
        assert "[TIMEOUT after 1s]" in last["output"]
        assert "partial output" in last["output"]

    def test_output_truncation_stored_with_marker(self, tmp_path):
        _setup_project(tmp_path)
        big_output = "x" * 200
        mock_proc = _mock_popen(big_output, returncode=0)
        with patch("subprocess.Popen", return_value=mock_proc):
            validate_task(tmp_path, "p1-t1", "cmd", max_output_bytes=100)
        last = get_last_validation(tmp_path, "p1-t1")
        assert "[OUTPUT TRUNCATED" in last["output"]
        assert len(last["output"].encode()) <= 100 + 100  # truncated text + marker

    def test_output_within_limit_not_truncated(self, tmp_path):
        _setup_project(tmp_path)
        small_output = "hello\n"
        mock_proc = _mock_popen(small_output, returncode=0)
        with patch("subprocess.Popen", return_value=mock_proc):
            validate_task(tmp_path, "p1-t1", "cmd", max_output_bytes=1000)
        last = get_last_validation(tmp_path, "p1-t1")
        assert last["output"] == small_output
        assert "[OUTPUT TRUNCATED" not in last["output"]


class TestTruncate:
    def test_short_text_unchanged(self):
        assert _truncate("hello", 100) == "hello"

    def test_truncates_at_byte_limit(self):
        text = "a" * 200
        result = _truncate(text, 100)
        assert result.startswith("a" * 100)
        assert "[OUTPUT TRUNCATED: exceeded 100 bytes]" in result

    def test_multibyte_chars_truncated_safely(self):
        text = "é" * 100  # each é is 2 bytes in UTF-8
        result = _truncate(text, 50)
        assert "[OUTPUT TRUNCATED: exceeded 50 bytes]" in result
        # Should not raise on decode
        result.encode("utf-8")


class TestWriteArtifact:
    def test_creates_json_file(self, tmp_path):
        _setup_project(tmp_path)
        path = _write_artifact(tmp_path, "p1-t1", "npm test", 0, "ok\n", "passed", "2026-06-09T12:00:00")
        assert path.exists()
        assert path.suffix == ".json"

    def test_artifact_in_task_subdir(self, tmp_path):
        _setup_project(tmp_path)
        path = _write_artifact(tmp_path, "p1-t1", "npm test", 0, "ok\n", "passed", "2026-06-09T12:00:00")
        assert ".scopewrite/validations/p1-t1" in str(path)

    def test_artifact_json_content(self, tmp_path):
        _setup_project(tmp_path)
        path = _write_artifact(tmp_path, "p1-t1", "npm test", 0, "all good\n", "passed", "2026-06-09T12:00:00")
        data = json.loads(path.read_text())
        assert data["task_id"] == "p1-t1"
        assert data["command"] == "npm test"
        assert data["status"] == "passed"
        assert data["exit_code"] == 0
        assert data["output"] == "all good\n"
        assert data["created_at"] == "2026-06-09T12:00:00"

    def test_artifact_filename_uses_timestamp(self, tmp_path):
        _setup_project(tmp_path)
        path = _write_artifact(tmp_path, "p1-t1", "npm test", 0, "", "passed", "2026-06-09T12:34:56")
        assert "2026-06-09T12-34-56" in path.name

    def test_separate_artifacts_per_task(self, tmp_path):
        _setup_project(tmp_path)
        p1 = _write_artifact(tmp_path, "t1", "cmd", 0, "", "passed", "2026-06-09T12:00:00")
        p2 = _write_artifact(tmp_path, "t2", "cmd", 0, "", "passed", "2026-06-09T12:00:01")
        assert p1.parent != p2.parent


class TestArtifactIntegration:
    def test_record_validation_writes_artifact(self, tmp_path):
        _setup_project(tmp_path)
        _record_validation(tmp_path, "p1-t1", "pytest", 0, "passed output")
        rows = list_validations(tmp_path)
        artifact_path = rows[0]["artifact_path"]
        assert artifact_path is not None
        assert (tmp_path / artifact_path).exists()

    def test_artifact_path_stored_in_db(self, tmp_path):
        _setup_project(tmp_path)
        _record_validation(tmp_path, "p1-t1", "pytest", 1, "fail output")
        last = get_last_validation(tmp_path, "p1-t1")
        assert last["artifact_path"] is not None
        assert last["artifact_path"].startswith(".scopewrite/validations/")

    def test_artifact_matches_db_status(self, tmp_path):
        _setup_project(tmp_path)
        _record_validation(tmp_path, "p1-t1", "pytest", 1, "oops")
        last = get_last_validation(tmp_path, "p1-t1")
        data = json.loads((tmp_path / last["artifact_path"]).read_text())
        assert data["status"] == "failed"
        assert data["status"] == last["status"]

    def test_validate_task_artifact_written(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = _mock_popen("test output\n", returncode=0)
        with patch("subprocess.Popen", return_value=mock_proc):
            validate_task(tmp_path, "p1-t1", "pytest", enforce_policy=False)
        last = get_last_validation(tmp_path, "p1-t1")
        artifact = tmp_path / last["artifact_path"]
        assert artifact.exists()
        data = json.loads(artifact.read_text())
        assert data["output"] == "test output\n"
