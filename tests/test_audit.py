"""Tests for src/scopewrite/audit.py — artifact generation and verdict logic."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest

from scopewrite.audit import (
    AuditResult,
    _compute_verdict,
    audits_dir,
    load_latest_audit,
    run_audit,
)
from scopewrite.change_detector import ChangeDetectorResult


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_changes(
    forbidden_violations: list[str] | None = None,
    sensitive_warnings: list[str] | None = None,
) -> ChangeDetectorResult:
    return ChangeDetectorResult(
        changed_files=["src/foo.py"],
        diff_stat="1 file changed",
        diff_artifact_path=None,
        forbidden_violations=forbidden_violations or [],
        sensitive_warnings=sensitive_warnings or [],
    )


def _make_validation(exit_code: int = 0) -> dict:
    return {
        "status": "passed" if exit_code == 0 else "failed",
        "command": "pytest",
        "exit_code": exit_code,
        "artifact_path": ".scopewrite/validations/t1/ts.json",
    }


# ---------------------------------------------------------------------------
# _compute_verdict
# ---------------------------------------------------------------------------

class TestComputeVerdict:
    def test_fail_on_forbidden_violation(self):
        changes = _make_changes(forbidden_violations=["src/secrets.py"])
        assert _compute_verdict(changes, None, True) == "fail"

    def test_fail_on_failed_validation(self):
        changes = _make_changes()
        assert _compute_verdict(changes, _make_validation(exit_code=1), True) == "fail"

    def test_needs_manual_review_when_no_evidence(self):
        changes = _make_changes()
        assert _compute_verdict(changes, None, False) == "needs_manual_review"

    def test_pass_with_warnings_on_sensitive_files(self):
        changes = _make_changes(sensitive_warnings=["package.json: npm package manifest"])
        assert _compute_verdict(changes, _make_validation(0), True) == "pass_with_warnings"

    def test_pass_clean(self):
        changes = _make_changes()
        assert _compute_verdict(changes, _make_validation(0), True) == "pass"

    def test_pass_no_validation_but_has_transcript(self):
        changes = _make_changes()
        assert _compute_verdict(changes, None, True) == "pass"

    def test_forbidden_beats_sensitive(self):
        changes = _make_changes(
            forbidden_violations=["secret.py"],
            sensitive_warnings=["package.json: npm package manifest"],
        )
        assert _compute_verdict(changes, _make_validation(0), True) == "fail"


# ---------------------------------------------------------------------------
# run_audit + load_latest_audit (integration with a git repo temp dir)
# ---------------------------------------------------------------------------

@pytest.fixture()
def git_project(tmp_path: Path) -> Path:
    """Create a minimal git repo with a .scopewrite state dir."""
    (tmp_path / ".scopewrite").mkdir()
    subprocess.run(["git", "init"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=str(tmp_path), check=True, capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=str(tmp_path), check=True, capture_output=True,
    )
    # Initial commit so HEAD exists
    (tmp_path / "README.md").write_text("hello")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "init"],
        cwd=str(tmp_path), check=True, capture_output=True,
    )
    return tmp_path


def test_run_audit_creates_artifacts(git_project: Path):
    project_root = git_project
    task_id = "p1-t1"

    with (
        patch("scopewrite.audit.load_task", return_value=None),
        patch("scopewrite.audit.get_last_validation", return_value=_make_validation(0)),
        patch("scopewrite.audit.get_last_transcript", return_value="agent output line 1\nline 2"),
    ):
        result = run_audit(project_root, task_id)

    assert result.task_id == task_id
    assert result.verdict in ("pass", "pass_with_warnings")
    assert result.has_transcript is True

    json_path = project_root / result.json_artifact_path
    md_path = project_root / result.md_artifact_path
    assert json_path.exists()
    assert md_path.exists()

    data = json.loads(json_path.read_text())
    assert data["task_id"] == task_id
    assert data["verdict"] == result.verdict

    md_text = md_path.read_text()
    assert f"# Audit: {task_id}" in md_text


def test_run_audit_fail_verdict(git_project: Path):
    with (
        patch("scopewrite.audit.load_task", return_value=None),
        patch("scopewrite.audit.get_last_validation", return_value=_make_validation(1)),
        patch("scopewrite.audit.get_last_transcript", return_value="output"),
    ):
        result = run_audit(git_project, "p1-t1")

    assert result.verdict == "fail"


def test_run_audit_needs_manual_review(git_project: Path):
    with (
        patch("scopewrite.audit.load_task", return_value=None),
        patch("scopewrite.audit.get_last_validation", return_value=None),
        patch("scopewrite.audit.get_last_transcript", return_value=None),
    ):
        result = run_audit(git_project, "p1-t1")

    assert result.verdict == "needs_manual_review"


def test_load_latest_audit_returns_none_when_missing(tmp_path: Path):
    (tmp_path / ".scopewrite").mkdir()
    assert load_latest_audit(tmp_path, "p1-t1") is None


def test_load_latest_audit_roundtrip(git_project: Path):
    task_id = "p1-t1"
    with (
        patch("scopewrite.audit.load_task", return_value=None),
        patch("scopewrite.audit.get_last_validation", return_value=_make_validation(0)),
        patch("scopewrite.audit.get_last_transcript", return_value="transcript text"),
    ):
        written = run_audit(git_project, task_id)

    loaded = load_latest_audit(git_project, task_id)
    assert loaded is not None
    assert loaded.verdict == written.verdict
    assert loaded.task_id == task_id
    assert loaded.has_transcript is True
