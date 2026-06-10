"""Tests for phase-based branch management."""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from scopewrite.db.schema import connect, init_db, migrate_db
from scopewrite.git_utils import (
    BranchResult,
    _parse_branch_name_response,
    branch_exists,
    checkout_branch,
    create_branch,
    ensure_phase_branch,
    generate_branch_name_ollama,
    generate_phase_branch_name,
    get_current_branch,
    get_phase_branch,
    get_phase_title,
    is_valid_branch_name,
    set_phase_branch,
)
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.prompt_gen import save_task_prompt
from scopewrite.runner import list_runs, run_task
from scopewrite.state import STATE_DIR
from scopewrite.tasks import TaskFile, save_task


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, text=True, check=True
    )


def _init_repo(tmp_path: Path) -> Path:
    """Create a git repo with one commit on branch 'main'."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "README.md").write_text("hello\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "initial")
    return tmp_path


def _setup_project(tmp_path: Path) -> Path:
    """Create a minimal ScopeWrite project with DB and plan."""
    (tmp_path / STATE_DIR).mkdir(exist_ok=True)
    init_db(tmp_path)
    phases = [
        PlanPhase(id="p1", title="Auth Foundation", tasks=[
            PlanTask(id="p1-t1", title="Set up auth"),
            PlanTask(id="p1-t2", title="Add sessions"),
        ]),
        PlanPhase(id="p2", title="User Management", tasks=[
            PlanTask(id="p2-t1", title="Create user model"),
        ]),
    ]
    save_plan(tmp_path, phases)
    return tmp_path


# ---------------------------------------------------------------------------
# Branch name generation
# ---------------------------------------------------------------------------

class TestGeneratePhaseBranchName:
    def test_basic_format(self):
        name = generate_phase_branch_name("PHASE-001", "Auth Foundation")
        assert name == "feature/phase-001-auth-foundation"

    def test_lowercases(self):
        assert generate_phase_branch_name("P1", "USER Management") == "feature/p1-user-management"

    def test_spaces_become_hyphens(self):
        name = generate_phase_branch_name("p1", "set   up    auth")
        assert name == "feature/p1-set-up-auth"

    def test_removes_special_characters(self):
        name = generate_phase_branch_name("p1", "Auth & Login (OAuth2)!")
        assert name == "feature/p1-auth-login-oauth2"

    def test_custom_prefix(self):
        name = generate_phase_branch_name("PHASE-004", "Login Bug", prefix="fix")
        assert name == "fix/phase-004-login-bug"

    def test_deterministic(self):
        a = generate_phase_branch_name("p2", "User Management")
        b = generate_phase_branch_name("p2", "User Management")
        assert a == b

    def test_truncates_long_names(self):
        name = generate_phase_branch_name("p1", "a very " + "long " * 30 + "title")
        assert len(name) <= 60
        assert not name.endswith("-")

    def test_handles_empty_title(self):
        assert generate_phase_branch_name("p1", "") == "feature/p1"

    def test_underscores_become_hyphens(self):
        assert generate_phase_branch_name("p1", "user_management") == "feature/p1-user-management"


# ---------------------------------------------------------------------------
# Ollama-generated branch names
# ---------------------------------------------------------------------------

class TestBranchNameValidation:
    def test_valid_names(self):
        assert is_valid_branch_name("feature/p1-auth-foundation")
        assert is_valid_branch_name("fix/p2-login-redirect")
        assert is_valid_branch_name("docs/p3-api-reference")
        assert is_valid_branch_name("chore/p1")

    def test_rejects_bad_type(self):
        assert not is_valid_branch_name("wip/p1-auth")
        assert not is_valid_branch_name("p1-auth")

    def test_rejects_bad_slug(self):
        assert not is_valid_branch_name("fix/Login-Redirect")
        assert not is_valid_branch_name("fix/login--redirect")
        assert not is_valid_branch_name("fix/-login")
        assert not is_valid_branch_name("fix/")

    def test_rejects_too_long(self):
        assert not is_valid_branch_name("feature/" + "a" * 60)


class TestParseBranchNameResponse:
    def test_clean_response(self):
        assert _parse_branch_name_response("fix/login-redirect", "p1") == "fix/p1-login-redirect"

    def test_keeps_phase_prefix_if_present(self):
        assert _parse_branch_name_response("fix/p1-login", "p1") == "fix/p1-login"

    def test_strips_backticks_and_quotes(self):
        assert _parse_branch_name_response('`"docs/api-notes"`', "p2") == "docs/p2-api-notes"

    def test_picks_name_out_of_chatty_response(self):
        response = "Sure! Here is the branch name:\nchore/cleanup-configs\n"
        assert _parse_branch_name_response(response, "p1") == "chore/p1-cleanup-configs"

    def test_normalises_type_aliases(self):
        assert _parse_branch_name_response("feat/auth", "p1") == "feature/p1-auth"
        assert _parse_branch_name_response("bugfix/auth", "p1") == "fix/p1-auth"

    def test_slugifies_messy_description(self):
        assert _parse_branch_name_response("fix/Login Redirect!", "p1") == "fix/p1-login-redirect"

    def test_truncates_long_names(self):
        name = _parse_branch_name_response("feature/" + "word-" * 30 + "end", "p1")
        assert len(name) <= 60
        assert is_valid_branch_name(name)

    def test_rejects_unknown_type(self):
        with pytest.raises(RuntimeError, match="unknown branch type"):
            _parse_branch_name_response("banana/auth", "p1")

    def test_rejects_response_without_name(self):
        with pytest.raises(RuntimeError, match="no branch name"):
            _parse_branch_name_response("I cannot help with that.", "p1")


class TestGenerateBranchNameOllama:
    def test_uses_phase_context_in_prompt(self, tmp_path):
        _setup_project(tmp_path)
        with patch(
            "scopewrite.git_utils._call_ollama", return_value="feature/auth-foundation"
        ) as mock_ollama:
            name = generate_branch_name_ollama(
                tmp_path, "p1", "Auth Foundation", "http://localhost:11434", "llama3"
            )
        assert name == "feature/p1-auth-foundation"
        prompt = mock_ollama.call_args[0][0]
        assert "Auth Foundation" in prompt
        assert "Set up auth" in prompt
        assert "Add sessions" in prompt

    def test_includes_approved_blueprint_excerpt(self, tmp_path):
        _setup_project(tmp_path)
        bp = tmp_path / STATE_DIR / "blueprints" / "overview.md"
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text("# Overview\nThis project fixes the login flow.\n")
        conn = connect(tmp_path)
        conn.execute(
            "INSERT INTO blueprints (name, path, approved) VALUES (?, ?, 1)",
            ("overview.md", str(bp)),
        )
        conn.commit()
        conn.close()

        with patch(
            "scopewrite.git_utils._call_ollama", return_value="fix/login-flow"
        ) as mock_ollama:
            name = generate_branch_name_ollama(
                tmp_path, "p1", "Login Fixes", "http://localhost:11434", "llama3"
            )
        assert name == "fix/p1-login-flow"
        assert "fixes the login flow" in mock_ollama.call_args[0][0]

    def test_raises_when_ollama_unreachable(self, tmp_path):
        _setup_project(tmp_path)
        with patch(
            "scopewrite.git_utils._call_ollama",
            side_effect=RuntimeError("Cannot reach Ollama"),
        ):
            with pytest.raises(RuntimeError):
                generate_branch_name_ollama(
                    tmp_path, "p1", "Auth Foundation", "http://localhost:11434", "llama3"
                )


class TestEnsurePhaseBranchOllama:
    def test_uses_ollama_name(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        with patch("scopewrite.git_utils._call_ollama", return_value="fix/session-bugs"):
            result = ensure_phase_branch(tmp_path, "p1", branch_generator="ollama")
        assert result.success is True
        assert result.branch_name == "fix/p1-session-bugs"
        assert get_phase_branch(tmp_path, "p1") == "fix/p1-session-bugs"

    def test_falls_back_when_ollama_unreachable(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        with patch(
            "scopewrite.git_utils._call_ollama",
            side_effect=RuntimeError("Cannot reach Ollama"),
        ):
            result = ensure_phase_branch(tmp_path, "p1", branch_generator="ollama")
        assert result.success is True
        assert result.branch_name == "feature/p1-auth-foundation"
        assert "Ollama branch naming failed" in result.error

    def test_falls_back_when_ollama_times_out(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        with patch(
            "scopewrite.git_utils._call_ollama",
            side_effect=RuntimeError("Ollama timed out after 300s"),
        ):
            result = ensure_phase_branch(tmp_path, "p1", branch_generator="ollama")
        assert result.success is True
        assert result.branch_name == "feature/p1-auth-foundation"
        assert "timed out" in result.error

    def test_falls_back_on_invalid_output(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        with patch("scopewrite.git_utils._call_ollama", return_value="not a branch name"):
            result = ensure_phase_branch(tmp_path, "p1", branch_generator="ollama")
        assert result.success is True
        assert result.branch_name == "feature/p1-auth-foundation"

    def test_falls_back_when_ollama_name_collides(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        _git(tmp_path, "branch", "fix/p1-session-bugs")
        with patch("scopewrite.git_utils._call_ollama", return_value="fix/session-bugs"):
            result = ensure_phase_branch(tmp_path, "p1", branch_generator="ollama")
        assert result.success is True
        assert result.branch_name == "feature/p1-auth-foundation"

    def test_deterministic_generator_never_calls_ollama(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        with patch("scopewrite.git_utils._call_ollama") as mock_ollama:
            result = ensure_phase_branch(tmp_path, "p1")
        assert result.branch_name == "feature/p1-auth-foundation"
        mock_ollama.assert_not_called()

    def test_recorded_branch_reused_without_ollama(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        with patch("scopewrite.git_utils._call_ollama", return_value="fix/session-bugs"):
            ensure_phase_branch(tmp_path, "p1", branch_generator="ollama")
        with patch("scopewrite.git_utils._call_ollama") as mock_ollama:
            result = ensure_phase_branch(tmp_path, "p1", branch_generator="ollama")
        assert result.reused is True
        assert result.branch_name == "fix/p1-session-bugs"
        mock_ollama.assert_not_called()


# ---------------------------------------------------------------------------
# Branch creation (real git repos)
# ---------------------------------------------------------------------------

class TestCreateBranch:
    def test_creates_and_checks_out_branch(self, tmp_path):
        _init_repo(tmp_path)
        result = create_branch(tmp_path, "feature/p1-auth")
        assert result.success is True
        assert result.created is True
        assert result.error == ""
        assert get_current_branch(tmp_path) == "feature/p1-auth"

    def test_fails_when_branch_already_exists(self, tmp_path):
        _init_repo(tmp_path)
        _git(tmp_path, "branch", "feature/p1-auth")
        result = create_branch(tmp_path, "feature/p1-auth")
        assert result.success is False
        assert "already exists" in result.error

    def test_fails_with_invalid_branch_name(self, tmp_path):
        _init_repo(tmp_path)
        result = create_branch(tmp_path, "bad..name")
        assert result.success is False
        assert result.error != ""

    def test_fails_outside_git_repo(self, tmp_path):
        result = create_branch(tmp_path, "feature/p1-auth")
        assert result.success is False

    def test_handles_os_error(self, tmp_path):
        with patch("scopewrite.git_utils.subprocess.run", side_effect=OSError("git not found")):
            result = create_branch(tmp_path, "feature/p1-auth")
        assert result.success is False
        assert "git not found" in result.error


class TestBranchHelpers:
    def test_branch_exists_true(self, tmp_path):
        _init_repo(tmp_path)
        assert branch_exists(tmp_path, "main") is True

    def test_branch_exists_false(self, tmp_path):
        _init_repo(tmp_path)
        assert branch_exists(tmp_path, "no-such-branch") is False

    def test_get_current_branch(self, tmp_path):
        _init_repo(tmp_path)
        assert get_current_branch(tmp_path) == "main"

    def test_checkout_branch_switches(self, tmp_path):
        _init_repo(tmp_path)
        _git(tmp_path, "branch", "other")
        result = checkout_branch(tmp_path, "other")
        assert result.success is True
        assert get_current_branch(tmp_path) == "other"

    def test_checkout_missing_branch_fails(self, tmp_path):
        _init_repo(tmp_path)
        result = checkout_branch(tmp_path, "missing")
        assert result.success is False
        assert result.error != ""


# ---------------------------------------------------------------------------
# Phase branch persistence
# ---------------------------------------------------------------------------

class TestPhaseBranchPersistence:
    def test_branch_is_none_by_default(self, tmp_path):
        _setup_project(tmp_path)
        assert get_phase_branch(tmp_path, "p1") is None

    def test_set_and_get_branch(self, tmp_path):
        _setup_project(tmp_path)
        set_phase_branch(tmp_path, "p1", "feature/p1-auth-foundation")
        assert get_phase_branch(tmp_path, "p1") == "feature/p1-auth-foundation"
        assert get_phase_branch(tmp_path, "p2") is None

    def test_get_branch_unknown_phase(self, tmp_path):
        _setup_project(tmp_path)
        assert get_phase_branch(tmp_path, "p99") is None

    def test_get_phase_title(self, tmp_path):
        _setup_project(tmp_path)
        assert get_phase_title(tmp_path, "p1") == "Auth Foundation"
        assert get_phase_title(tmp_path, "p99") is None

    def test_branch_survives_plan_resave(self, tmp_path):
        _setup_project(tmp_path)
        set_phase_branch(tmp_path, "p1", "feature/p1-auth-foundation")
        phases = [
            PlanPhase(id="p1", title="Auth Foundation", tasks=[
                PlanTask(id="p1-t1", title="Set up auth"),
            ]),
        ]
        save_plan(tmp_path, phases)
        assert get_phase_branch(tmp_path, "p1") == "feature/p1-auth-foundation"

    def test_migration_adds_branch_column_to_existing_db(self, tmp_path):
        """A v2 database (no branch_name column) must keep working after migration."""
        state = tmp_path / STATE_DIR
        state.mkdir()
        db_path = state / "state.db"
        conn = sqlite3.connect(str(db_path))
        conn.executescript("""
            CREATE TABLE schema_version (version INTEGER NOT NULL);
            INSERT INTO schema_version (version) VALUES (2);
            CREATE TABLE projects (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, stack TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                status TEXT NOT NULL DEFAULT 'active'
            );
            CREATE TABLE phases (
                id INTEGER PRIMARY KEY,
                project_id INTEGER NOT NULL REFERENCES projects(id),
                phase_id TEXT NOT NULL, title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'planned',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            INSERT INTO projects (name, stack) VALUES ('legacy', 'react');
            INSERT INTO phases (project_id, phase_id, title) VALUES (1, 'p1', 'Old Phase');
        """)
        conn.commit()
        conn.close()

        migrate_db(tmp_path)

        # Existing rows preserved, new column readable and writable.
        assert get_phase_branch(tmp_path, "p1") is None
        set_phase_branch(tmp_path, "p1", "feature/p1-old-phase")
        assert get_phase_branch(tmp_path, "p1") == "feature/p1-old-phase"

        conn = connect(tmp_path)
        version = conn.execute("SELECT version FROM schema_version").fetchone()["version"]
        conn.close()
        assert version >= 3


# ---------------------------------------------------------------------------
# ensure_phase_branch: first task creates, later tasks reuse
# ---------------------------------------------------------------------------

class TestEnsurePhaseBranch:
    def test_first_task_creates_and_persists_branch(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)

        result = ensure_phase_branch(tmp_path, "p1")

        assert result.success is True
        assert result.created is True
        assert result.branch_name == "feature/p1-auth-foundation"
        assert get_current_branch(tmp_path) == "feature/p1-auth-foundation"
        assert get_phase_branch(tmp_path, "p1") == "feature/p1-auth-foundation"

    def test_subsequent_task_reuses_branch(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        ensure_phase_branch(tmp_path, "p1")

        result = ensure_phase_branch(tmp_path, "p1")

        assert result.success is True
        assert result.created is False
        assert result.reused is True
        assert result.branch_name == "feature/p1-auth-foundation"

    def test_reuse_checks_out_branch_when_elsewhere(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        ensure_phase_branch(tmp_path, "p1")
        _git(tmp_path, "checkout", "main")

        result = ensure_phase_branch(tmp_path, "p1")

        assert result.success is True
        assert result.reused is True
        assert get_current_branch(tmp_path) == "feature/p1-auth-foundation"

    def test_each_phase_gets_its_own_branch(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        r1 = ensure_phase_branch(tmp_path, "p1")
        r2 = ensure_phase_branch(tmp_path, "p2")
        assert r1.branch_name == "feature/p1-auth-foundation"
        assert r2.branch_name == "feature/p2-user-management"
        assert get_phase_branch(tmp_path, "p1") == "feature/p1-auth-foundation"
        assert get_phase_branch(tmp_path, "p2") == "feature/p2-user-management"

    def test_recreates_branch_deleted_out_of_band(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        ensure_phase_branch(tmp_path, "p1")
        _git(tmp_path, "checkout", "main")
        _git(tmp_path, "branch", "-D", "feature/p1-auth-foundation")

        result = ensure_phase_branch(tmp_path, "p1")

        assert result.success is True
        assert result.created is True
        assert get_current_branch(tmp_path) == "feature/p1-auth-foundation"

    def test_fails_when_generated_branch_already_exists(self, tmp_path):
        _init_repo(tmp_path)
        _setup_project(tmp_path)
        _git(tmp_path, "branch", "feature/p1-auth-foundation")

        result = ensure_phase_branch(tmp_path, "p1")

        assert result.success is False
        assert "already exists" in result.error
        assert get_phase_branch(tmp_path, "p1") is None


# ---------------------------------------------------------------------------
# run_task integration
# ---------------------------------------------------------------------------

class TestRunTaskBranching:
    def _setup_run_project(self, tmp_path: Path) -> Path:
        _setup_project(tmp_path)
        save_task_prompt(tmp_path, "p1", "p1-t1", "# Task\nDo the thing.")
        save_task_prompt(tmp_path, "p1", "p1-t2", "# Task\nDo the thing.")
        save_task(
            tmp_path,
            TaskFile(id="p1-t1", phase_id="p1", title="Set up auth", approved=True),
        )
        save_task(
            tmp_path,
            TaskFile(id="p1-t2", phase_id="p1", title="Add sessions", approved=True),
        )
        return tmp_path

    def test_first_task_creates_phase_branch(self, tmp_path, capsys):
        self._setup_run_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=True),
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])),
            patch(
                "scopewrite.runner.ensure_phase_branch",
                return_value=BranchResult(
                    success=True, branch_name="feature/p1-auth-foundation", created=True
                ),
            ) as mock_ensure,
        ):
            exit_code = run_task(tmp_path, "p1-t1")
        assert exit_code == 0
        mock_ensure.assert_called_once_with(
            tmp_path,
            "p1",
            branch_generator="deterministic",
            ollama_host="http://localhost:11434",
            ollama_model="llama3",
            ollama_timeout_seconds=300,
        )
        out = capsys.readouterr().out
        assert "Created phase branch: feature/p1-auth-foundation" in out

    def test_subsequent_task_displays_reuse(self, tmp_path, capsys):
        self._setup_run_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=True),
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])),
            patch(
                "scopewrite.runner.ensure_phase_branch",
                return_value=BranchResult(
                    success=True, branch_name="feature/p1-auth-foundation", reused=True
                ),
            ),
        ):
            run_task(tmp_path, "p1-t2")
        out = capsys.readouterr().out
        assert "Reusing phase branch: feature/p1-auth-foundation" in out

    def test_branch_failure_aborts_before_run(self, tmp_path):
        self._setup_run_project(tmp_path)
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=True),
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch(
                "scopewrite.runner.ensure_phase_branch",
                return_value=BranchResult(
                    success=False,
                    branch_name="feature/p1-auth-foundation",
                    error="Branch 'feature/p1-auth-foundation' already exists.",
                ),
            ),
        ):
            with pytest.raises(RuntimeError, match="Could not prepare a branch"):
                run_task(tmp_path, "p1-t1")
        # No run recorded and task untouched.
        assert list_runs(tmp_path) == []
        conn = connect(tmp_path)
        row = conn.execute("SELECT status FROM tasks WHERE task_id = 'p1-t1'").fetchone()
        conn.close()
        assert row["status"] == "planned"

    def test_run_task_end_to_end_in_real_repo(self, tmp_path):
        """Full path: real git repo, first task creates branch, second reuses it."""
        _init_repo(tmp_path)
        self._setup_run_project(tmp_path)
        # Commit the project state so the tree is clean for the run.
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-m", "scopewrite state")

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])),
        ):
            assert run_task(tmp_path, "p1-t1", allow_dirty=True) == 0
            assert get_current_branch(tmp_path) == "feature/p1-auth-foundation"
            assert run_task(tmp_path, "p1-t2", allow_dirty=True) == 0

        assert get_current_branch(tmp_path) == "feature/p1-auth-foundation"
        assert get_phase_branch(tmp_path, "p1") == "feature/p1-auth-foundation"
        # Exactly one phase branch was created.
        branches = _git(tmp_path, "branch", "--list").stdout
        assert branches.count("feature/") == 1
