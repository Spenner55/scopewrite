"""CLI tests for not-in-project error handling.

These tests verify that commands requiring a ScopeWrite project root exit
cleanly with a helpful message when run outside a project directory.
"""

from __future__ import annotations

import os
from typer.testing import CliRunner

from scopewrite.cli import app

runner = CliRunner()


def _invoke_outside_project(tmp_path, *args):
    """Invoke the CLI from a directory with no ScopeWrite project."""
    original = os.getcwd()
    os.chdir(tmp_path)
    try:
        return runner.invoke(app, list(args))
    finally:
        os.chdir(original)


class TestNotInProject:
    def test_blueprint_list_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "blueprint", "list")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_blueprint_generate_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "blueprint", "generate")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_blueprint_approve_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "blueprint", "approve", "--all")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_plan_list_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "plan", "list")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_plan_generate_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "plan", "generate")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_plan_approve_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "plan", "approve")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_prompts_list_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "prompts", "list")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_prompts_generate_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "prompts", "generate")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_run_list_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "run", "list")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_validate_list_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "validate", "list")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_commit_list_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "commit", "list")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_audit_exits(self, tmp_path):
        result = _invoke_outside_project(tmp_path, "audit", "run", "p1-t1")
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output

    def test_nested_directory_outside_project(self, tmp_path):
        """Running from a nested dir that has no scopewrite ancestor should also fail."""
        nested = tmp_path / "a" / "b" / "c"
        nested.mkdir(parents=True)
        original = os.getcwd()
        os.chdir(nested)
        try:
            result = runner.invoke(app, ["blueprint", "list"])
        finally:
            os.chdir(original)
        assert result.exit_code == 1
        assert "Not inside a ScopeWrite project" in result.output
