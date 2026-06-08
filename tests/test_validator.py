"""Tests for Phase 9: task validation."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scopewrite.db.schema import connect, init_db
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.state import STATE_DIR
from scopewrite.validator import (
    _record_validation,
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


def _mock_popen(lines: list[str], returncode: int = 0):
    mock_proc = MagicMock()
    mock_proc.stdout = iter(lines)
    mock_proc.returncode = returncode
    mock_proc.wait = MagicMock()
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
        mock_proc = _mock_popen(["ok\n"], returncode=0)
        with patch("subprocess.Popen", return_value=mock_proc):
            exit_code = validate_task(tmp_path, "p1-t1", "true")
        assert exit_code == 0
        rows = list_validations(tmp_path)
        assert rows[0]["status"] == "passed"
        last = get_last_validation(tmp_path, "p1-t1")
        assert last["output"] == "ok\n"

    def test_failure_records_failed(self, tmp_path):
        _setup_project(tmp_path)
        mock_proc = _mock_popen(["error\n"], returncode=1)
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
        mock_proc = _mock_popen([], returncode=0)
        with patch("subprocess.Popen", return_value=mock_proc):
            validate_task(tmp_path, "p1-t1", "my-cmd --flag")
        rows = list_validations(tmp_path)
        assert rows[0]["task_id"] == "p1-t1"
        assert rows[0]["command"] == "my-cmd --flag"
