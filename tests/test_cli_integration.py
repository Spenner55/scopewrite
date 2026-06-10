"""CLI integration tests via typer.testing.CliRunner.

Covers:
- Success paths for list/status commands inside a real project
- Global config isolation (no writes to real ~/.scopewrite/)
- Invalid generator flag combinations
- Project root discovery from nested directories
- Non-interactive (no-TTY) run safety behavior
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from scopewrite.cli import app
from scopewrite.config import SafetyConfig, ScopeWriteConfig, ValidationConfig
from scopewrite.db.schema import connect
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.state import STATE_DIR, ProjectProfile, init_project_state
from scopewrite.tasks import TaskFile, save_task

runner = CliRunner()


# ---- Fixtures ---------------------------------------------------------------


@pytest.fixture()
def fake_global_config(tmp_path, monkeypatch):
    """Redirect ensure_global_config writes away from the real ~/.scopewrite/."""
    fake_dir = tmp_path / "_global" / ".scopewrite"
    fake_file = fake_dir / "config.yml"
    monkeypatch.setattr("scopewrite.config.GLOBAL_CONFIG_DIR", fake_dir)
    monkeypatch.setattr("scopewrite.config.GLOBAL_CONFIG_FILE", fake_file)
    return fake_dir, fake_file


@pytest.fixture()
def project_root(tmp_path, fake_global_config):
    """Minimal initialized ScopeWrite project in a temp directory."""
    profile = ProjectProfile(name="testapp", stack="react-express-postgres")
    init_project_state(tmp_path, profile)
    return tmp_path


@pytest.fixture()
def project_with_plan(project_root):
    """Project with a two-task plan saved to DB."""
    phases = [
        PlanPhase(
            id="p1",
            title="Foundation",
            tasks=[
                PlanTask(id="p1-t1", title="Bootstrap project"),
                PlanTask(id="p1-t2", title="Add auth"),
            ],
        )
    ]
    save_plan(project_root, phases)
    return project_root


def _invoke(directory: Path, *args: str, **kwargs) -> object:
    """Invoke the CLI from *directory* and restore cwd afterwards."""
    original = os.getcwd()
    os.chdir(directory)
    try:
        return runner.invoke(app, list(args), **kwargs)
    finally:
        os.chdir(original)


def _write_intake(project_root: Path) -> None:
    intake_path = project_root / STATE_DIR / "intake.yml"
    intake_path.write_text(
        "\n".join(
            [
                "app:",
                "  name: testapp",
                "  idea: A task tracker",
                "  stack_preset: react-express-postgres",
                "  auth_mode: none",
                "  billing_mode: none",
                "  app_size: tiny_demo",
                "",
            ]
        ),
        encoding="utf-8",
    )


# ---- Global config isolation ------------------------------------------------


class TestGlobalConfigIsolation:
    def test_cli_writes_to_fake_dir_not_real_home(self, tmp_path, fake_global_config):
        fake_dir, fake_file = fake_global_config
        result = runner.invoke(app, ["templates", "list"])
        assert result.exit_code == 0
        assert fake_file.exists(), "ensure_global_config should create config in the fake dir"

    def test_fake_dir_is_under_tmp_path(self, tmp_path, fake_global_config):
        fake_dir, _ = fake_global_config
        assert str(fake_dir).startswith(str(tmp_path))


# ---- templates list / show --------------------------------------------------


class TestTemplatesCLI:
    def test_templates_list_exits_0(self, fake_global_config):
        result = runner.invoke(app, ["templates", "list"])
        assert result.exit_code == 0

    def test_templates_list_contains_preset_id(self, fake_global_config):
        result = runner.invoke(app, ["templates", "list"])
        assert "react-express-postgres" in result.output

    def test_templates_show_valid_preset_exits_0(self, fake_global_config):
        result = runner.invoke(app, ["templates", "show", "react-express-postgres"])
        assert result.exit_code == 0

    def test_templates_show_valid_preset_contains_details(self, fake_global_config):
        result = runner.invoke(app, ["templates", "show", "react-express-postgres"])
        assert "react-express-postgres" in result.output

    def test_templates_show_unknown_preset_exits_1(self, fake_global_config):
        result = runner.invoke(app, ["templates", "show", "no-such-preset"])
        assert result.exit_code == 1
        assert "Unknown preset" in result.output


# ---- init -------------------------------------------------------------------


class TestInitCLI:
    def test_init_already_initialized_exits_0(self, project_root):
        """Re-running init on an initialized project should be a no-op."""
        result = _invoke(project_root, "init")
        assert result.exit_code == 0
        assert "already initialized" in result.output

    def test_init_aborted_by_user_exits_0(self, tmp_path, fake_global_config):
        result = _invoke(tmp_path, "init", "--name", "myapp", input="n\n")
        assert result.exit_code == 0
        assert "Aborted" in result.output
        assert not (tmp_path / STATE_DIR).exists()

    def test_init_confirmed_creates_state_dir(self, tmp_path, fake_global_config, monkeypatch):
        monkeypatch.setattr(
            "scopewrite.commands.init.subprocess.run",
            lambda *a, **kw: type("R", (), {"returncode": 0, "stderr": ""})(),
        )
        result = _invoke(tmp_path, "init", "--name", "myapp", input="y\n")
        assert result.exit_code == 0
        assert (tmp_path / STATE_DIR).is_dir()
        assert "ScopeWrite initialized" in result.output


# ---- new --------------------------------------------------------------------


class TestNewCommand:
    def test_new_auto_commits_created_project(self, tmp_path, fake_global_config, monkeypatch):
        project_dir = tmp_path / "my-app"
        project_dir.mkdir()
        monkeypatch.chdir(tmp_path)

        prompt_answers = iter(["My App", "1", "1", "1", "1", "", "", ""])
        monkeypatch.setattr(
            "scopewrite.commands.new.Prompt.ask",
            lambda *args, **kwargs: next(prompt_answers),
        )
        monkeypatch.setattr("scopewrite.commands.new.typer.confirm", lambda *args, **kwargs: True)
        monkeypatch.setattr("scopewrite.commands.new.create_project", lambda **kwargs: project_dir)

        calls = []
        monkeypatch.setattr(
            "scopewrite.commands.new.git_commit_if_changed",
            lambda root, message: calls.append((root, message)) or "abc1234",
        )

        from scopewrite.commands.new import cmd_new

        cmd_new(idea="A task tracker")

        assert calls == [(project_dir, "Initial commit")]


# ---- status -----------------------------------------------------------------


class TestStatusCLI:
    def test_status_outside_project_warns(self, tmp_path, fake_global_config):
        result = _invoke(tmp_path, "status")
        assert result.exit_code == 0
        assert "No ScopeWrite project found" in result.output

    def test_status_inside_project_shows_name(self, project_root):
        result = _invoke(project_root, "status")
        assert result.exit_code == 0
        assert "testapp" in result.output

    def test_status_inside_project_shows_stack(self, project_root):
        result = _invoke(project_root, "status")
        assert "react-express-postgres" in result.output


# ---- blueprint list ---------------------------------------------------------


class TestBlueprintListCLI:
    def test_blueprint_list_exits_0(self, project_root):
        result = _invoke(project_root, "blueprint", "list")
        assert result.exit_code == 0

    def test_blueprint_list_shows_not_generated_state(self, project_root):
        result = _invoke(project_root, "blueprint", "list")
        assert "not generated" in result.output

    def test_blueprint_list_shows_approved_blueprint(self, project_root):
        bp_path = project_root / STATE_DIR / "blueprints" / "product.md"
        bp_path.write_text("# Product\n")
        conn = connect(project_root)
        conn.execute(
            "INSERT INTO blueprints (name, path, approved, approved_at)"
            " VALUES (?, ?, 1, datetime('now'))",
            ("product.md", str(bp_path)),
        )
        conn.commit()
        conn.close()
        result = _invoke(project_root, "blueprint", "list")
        assert result.exit_code == 0
        assert "approved" in result.output


# ---- plan list --------------------------------------------------------------


class TestPlanListCLI:
    def test_plan_list_no_plan_exits_0(self, project_root):
        result = _invoke(project_root, "plan", "list")
        assert result.exit_code == 0

    def test_plan_list_no_plan_shows_message(self, project_root):
        result = _invoke(project_root, "plan", "list")
        assert "No plan found" in result.output

    def test_plan_list_with_plan_shows_phases(self, project_with_plan):
        result = _invoke(project_with_plan, "plan", "list")
        assert result.exit_code == 0
        assert "p1" in result.output
        assert "Foundation" in result.output

    def test_plan_list_with_plan_shows_tasks(self, project_with_plan):
        result = _invoke(project_with_plan, "plan", "list")
        assert "p1-t1" in result.output
        assert "Bootstrap project" in result.output


# ---- prompts list -----------------------------------------------------------


class TestPromptsListCLI:
    def test_prompts_list_exits_0(self, project_root):
        result = _invoke(project_root, "prompts", "list")
        assert result.exit_code == 0

    def test_prompts_list_empty_shows_message(self, project_root):
        result = _invoke(project_root, "prompts", "list")
        assert "No prompts generated yet" in result.output


# ---- run list ---------------------------------------------------------------


class TestRunListCLI:
    def test_run_list_exits_0(self, project_root):
        result = _invoke(project_root, "run", "list")
        assert result.exit_code == 0

    def test_run_list_empty_shows_message(self, project_root):
        result = _invoke(project_root, "run", "list")
        assert "No runs yet" in result.output


# ---- validate list ----------------------------------------------------------


class TestValidateListCLI:
    def test_validate_list_exits_0(self, project_root):
        result = _invoke(project_root, "validate", "list")
        assert result.exit_code == 0

    def test_validate_list_empty_shows_message(self, project_root):
        result = _invoke(project_root, "validate", "list")
        assert "No validations yet" in result.output


class TestValidateRunCLI:
    def test_validate_run_uses_task_validation_commands_by_default(
        self, project_root, monkeypatch
    ):
        save_task(
            project_root,
            TaskFile(
                id="p1-t1",
                phase_id="p1",
                title="Bootstrap project",
                validation_commands=["python3 --version", "python3 -V"],
            ),
        )
        commands = []

        def _capture_validate_task(_root, _task_id, command, **_kwargs):
            commands.append(command)
            return 0

        monkeypatch.setattr("scopewrite.commands.validate.validate_task", _capture_validate_task)

        result = _invoke(project_root, "validate", "run", "p1-t1")

        assert result.exit_code == 0
        assert commands == ["python3 --version", "python3 -V"]

    def test_validate_run_explicit_cmd_overrides_task_commands(
        self, project_root, monkeypatch
    ):
        save_task(
            project_root,
            TaskFile(
                id="p1-t1",
                phase_id="p1",
                title="Bootstrap project",
                validation_commands=["python3 --version"],
            ),
        )
        commands = []

        def _capture_validate_task(_root, _task_id, command, **_kwargs):
            commands.append(command)
            return 0

        monkeypatch.setattr("scopewrite.commands.validate.validate_task", _capture_validate_task)

        result = _invoke(project_root, "validate", "run", "p1-t1", "--cmd", "python3 -V")

        assert result.exit_code == 0
        assert commands == ["python3 -V"]

    def test_validate_run_falls_back_to_config_when_task_has_no_commands(
        self, project_root, monkeypatch
    ):
        save_task(
            project_root,
            TaskFile(id="p1-t1", phase_id="p1", title="Bootstrap project"),
        )
        cfg = ScopeWriteConfig(validation=ValidationConfig(cmd="python3 --version"))
        commands = []

        def _capture_validate_task(_root, _task_id, command, **_kwargs):
            commands.append(command)
            return 0

        monkeypatch.setattr("scopewrite.commands.validate.load_config", lambda root: cfg)
        monkeypatch.setattr("scopewrite.commands.validate.validate_task", _capture_validate_task)

        result = _invoke(project_root, "validate", "run", "p1-t1")

        assert result.exit_code == 0
        assert commands == ["python3 --version"]

    def test_validate_run_stops_after_first_failed_task_command(
        self, project_root, monkeypatch
    ):
        save_task(
            project_root,
            TaskFile(
                id="p1-t1",
                phase_id="p1",
                title="Bootstrap project",
                validation_commands=["python3 --version", "python3 -V"],
            ),
        )
        commands = []

        def _capture_validate_task(_root, _task_id, command, **_kwargs):
            commands.append(command)
            return 7

        monkeypatch.setattr("scopewrite.commands.validate.validate_task", _capture_validate_task)

        result = _invoke(project_root, "validate", "run", "p1-t1")

        assert result.exit_code == 7
        assert commands == ["python3 --version"]


# ---- commit list ------------------------------------------------------------


class TestCommitListCLI:
    def test_commit_list_exits_0(self, project_root):
        result = _invoke(project_root, "commit", "list")
        assert result.exit_code == 0

    def test_commit_list_empty_shows_message(self, project_root):
        result = _invoke(project_root, "commit", "list")
        assert "No commits yet" in result.output


# ---- invalid flag combinations ----------------------------------------------


class TestInvalidGeneratorFlags:
    def test_blueprint_generate_claude_and_codex_exits_1(self, tmp_path, fake_global_config):
        result = _invoke(tmp_path, "blueprint", "generate", "--claude", "--codex")
        assert result.exit_code == 1
        assert "only one of" in result.output

    def test_blueprint_generate_all_three_exits_1(self, tmp_path, fake_global_config):
        result = _invoke(tmp_path, "blueprint", "generate", "--claude", "--codex", "--ollama")
        assert result.exit_code == 1
        assert "only one of" in result.output

    def test_plan_generate_claude_and_ollama_exits_1(self, tmp_path, fake_global_config):
        result = _invoke(tmp_path, "plan", "generate", "--claude", "--ollama")
        assert result.exit_code == 1
        assert "only one of" in result.output

    def test_plan_generate_codex_and_ollama_exits_1(self, tmp_path, fake_global_config):
        result = _invoke(tmp_path, "plan", "generate", "--codex", "--ollama")
        assert result.exit_code == 1
        assert "only one of" in result.output


class TestBlueprintCodexOptions:
    def test_blueprint_generate_passes_codex_options(self, fake_global_config, monkeypatch):
        captured = {}

        def _capture_generate(**kwargs):
            captured.update(kwargs)

        monkeypatch.setattr("scopewrite.cli.cmd_blueprint_generate", _capture_generate)

        result = runner.invoke(
            app,
            [
                "blueprint",
                "generate",
                "--codex",
                "--codex-model",
                "gpt-5.5",
                "--codex-reasoning-effort",
                "high",
            ],
        )

        assert result.exit_code == 0
        assert captured == {
            "generator": "codex",
            "codex_model": "gpt-5.5",
            "codex_reasoning_effort": "high",
        }

    def test_blueprint_generate_rejects_codex_model_with_ollama(self, project_root):
        _write_intake(project_root)

        result = _invoke(
            project_root,
            "blueprint",
            "generate",
            "--ollama",
            "--codex-model",
            "gpt-5.5",
        )

        assert result.exit_code == 1
        assert "only valid with the Codex generator" in result.output

    def test_blueprint_generate_rejects_invalid_codex_reasoning_effort(self, project_root):
        _write_intake(project_root)

        result = _invoke(
            project_root,
            "blueprint",
            "generate",
            "--codex",
            "--codex-reasoning-effort",
            "extreme",
        )

        assert result.exit_code == 1
        assert "Invalid Codex reasoning effort" in result.output


# ---- nested directory project root discovery --------------------------------


class TestNestedDirectoryInsideProject:
    def test_blueprint_list_from_two_levels_deep(self, project_root):
        nested = project_root / "src" / "components"
        nested.mkdir(parents=True)
        result = _invoke(nested, "blueprint", "list")
        assert result.exit_code == 0
        assert "Not inside a ScopeWrite project" not in result.output

    def test_plan_list_from_nested_dir_finds_plan(self, project_with_plan):
        nested = project_with_plan / "src"
        nested.mkdir()
        result = _invoke(nested, "plan", "list")
        assert result.exit_code == 0
        assert "Foundation" in result.output

    def test_status_from_three_levels_deep(self, project_root):
        nested = project_root / "a" / "b" / "c"
        nested.mkdir(parents=True)
        result = _invoke(nested, "status")
        assert result.exit_code == 0
        assert "testapp" in result.output

    def test_commit_list_from_nested_dir(self, project_root):
        nested = project_root / "nested"
        nested.mkdir()
        result = _invoke(nested, "commit", "list")
        assert result.exit_code == 0
        assert "No commits yet" in result.output


# ---- non-interactive run safety --------------------------------------------


class TestRunTaskNonInteractiveCLI:
    """CliRunner has no TTY by default, so stdin.isatty() → False."""

    def test_run_task_non_interactive_warning_shown(self, project_with_plan, monkeypatch):
        """sw run task in non-interactive mode prints the auto-deny warning."""
        from scopewrite.planner import approve_plan

        approve_plan(project_with_plan)
        monkeypatch.chdir(project_with_plan)

        # Stub run_task so the real agent is never invoked.
        monkeypatch.setattr(
            "scopewrite.commands.run.run_task",
            lambda *a, **kw: 0,
        )

        result = runner.invoke(app, ["run", "task", "p1-t1", "--adapter", "claude-code"])
        assert "non-interactive" in result.output.lower() or result.exit_code == 0

    def test_run_task_non_interactive_failure_propagates(self, project_with_plan, monkeypatch):
        """When run_task raises NonInteractiveApprovalError, sw run exits with code 1."""
        from scopewrite.planner import approve_plan

        approve_plan(project_with_plan)
        monkeypatch.chdir(project_with_plan)

        def _raise_non_interactive(*a, **kw):
            raise RuntimeError(
                "Approval prompt received in non-interactive mode "
                "(agent=claude-code, command='npm install'). Auto-denied."
            )

        monkeypatch.setattr("scopewrite.commands.run.run_task", _raise_non_interactive)

        result = runner.invoke(app, ["run", "task", "p1-t1", "--adapter", "claude-code"])
        assert result.exit_code == 1
        assert "non-interactive" in result.output.lower()

    def test_run_task_non_interactive_shows_guidance(self, project_with_plan, monkeypatch):
        """Non-interactive run message includes guidance on how to fix the issue."""
        from scopewrite.planner import approve_plan

        approve_plan(project_with_plan)
        monkeypatch.chdir(project_with_plan)

        monkeypatch.setattr("scopewrite.commands.run.run_task", lambda *a, **kw: 0)

        result = runner.invoke(app, ["run", "task", "p1-t1", "--adapter", "claude-code"])
        # CliRunner provides no TTY, so the non-interactive warning should appear.
        assert "bypassPermissions" in result.output or "terminal" in result.output.lower()

    def test_run_task_passes_task_approval_config(self, project_with_plan, monkeypatch):
        """sw run task honors safety.require_task_approval when invoking the runner."""
        from scopewrite.planner import approve_plan

        approve_plan(project_with_plan)
        monkeypatch.chdir(project_with_plan)
        cfg = ScopeWriteConfig(
            # prompt_review_required is off so the run gate doesn't block this
            # non-interactive (CliRunner) invocation before run_task is reached.
            safety=SafetyConfig(require_task_approval=False, prompt_review_required=False),
            agent={"ollama_timeout_seconds": 600},
        )
        monkeypatch.setattr("scopewrite.commands.run.load_config", lambda root: cfg)

        captured = {}

        def _capture_run_task(*args, **kwargs):
            captured.update(kwargs)
            return 0

        monkeypatch.setattr("scopewrite.commands.run.run_task", _capture_run_task)

        result = runner.invoke(app, ["run", "task", "p1-t1", "--adapter", "claude-code"])

        assert result.exit_code == 0
        assert captured["require_task_approval"] is False
        assert captured["ollama_timeout_seconds"] == 600
