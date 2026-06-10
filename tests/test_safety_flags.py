"""Tests verifying safety config flags change actual command behavior."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import typer
import yaml

from scopewrite.audit import AuditResult
from scopewrite.config import AgentConfig, SafetyConfig, ScopeWriteConfig
from scopewrite.db.schema import connect, init_db
from scopewrite.git_utils import GitStatusSummary
from scopewrite.planner import PlanPhase, PlanTask, is_plan_approved, save_plan
from scopewrite.state import STATE_DIR


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

def _setup_project(tmp_path: Path) -> Path:
    state_dir = tmp_path / STATE_DIR
    state_dir.mkdir()
    init_db(tmp_path)
    profile = {
        "name": "test-app",
        "stack": "react-express-postgres",
        "status": "active",
        "auth_mode": "none",
        "billing_mode": "none",
        "app_size": "tiny_demo",
        "idea": "",
        "target_user": "",
        "problem": "",
        "core_workflow": "",
        "phases": [],
    }
    (state_dir / "project-profile.yml").write_text(yaml.dump(profile))
    intake = {
        "app": {
            "name": "test-app",
            "idea": "A task tracker",
            "stack_preset": "react-express-postgres",
            "auth_mode": "none",
            "billing_mode": "none",
            "app_size": "tiny_demo",
            "deployment_target": "local_only",
        }
    }
    (state_dir / "intake.yml").write_text(yaml.dump(intake))
    return tmp_path


def _blueprint_approved(project_root: Path, filename: str) -> bool:
    conn = connect(project_root)
    row = conn.execute(
        "SELECT approved FROM blueprints WHERE name = ?", (filename,)
    ).fetchone()
    conn.close()
    return bool(row and row["approved"])


_SAMPLE_PLAN_YAML = """
phases:
  - id: p1
    title: Foundation
    tasks:
      - id: p1-t1
        title: Init DB
"""


# ---------------------------------------------------------------------------
# require_blueprint_approval
# ---------------------------------------------------------------------------

def test_blueprint_approval_disabled_auto_approves(tmp_path):
    """require_blueprint_approval=False causes generated blueprints to be auto-approved in DB."""
    _setup_project(tmp_path)
    cfg = ScopeWriteConfig(safety=SafetyConfig(require_blueprint_approval=False))

    with (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands.blueprint.load_config", return_value=cfg),
        patch("scopewrite.commands.blueprint.load_intake") as mock_intake,
        patch("scopewrite.commands.blueprint.stream_blueprint", return_value=iter(["# Content"])),
    ):
        mock_intake.return_value = MagicMock(
            name="test-app",
            stack_preset="react-express-postgres",
        )
        from scopewrite.commands.blueprint import cmd_blueprint_generate
        cmd_blueprint_generate()

    conn = connect(tmp_path)
    rows = conn.execute("SELECT name, approved FROM blueprints").fetchall()
    conn.close()
    assert rows, "Expected blueprint rows in DB"
    for row in rows:
        assert row["approved"] == 1, f"{row['name']} not auto-approved"


def test_blueprint_approval_enabled_does_not_auto_approve(tmp_path):
    """require_blueprint_approval=True leaves blueprints unapproved after generation."""
    _setup_project(tmp_path)
    cfg = ScopeWriteConfig(safety=SafetyConfig(require_blueprint_approval=True))

    with (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands.blueprint.load_config", return_value=cfg),
        patch("scopewrite.commands.blueprint.load_intake") as mock_intake,
        patch("scopewrite.commands.blueprint.stream_blueprint", return_value=iter(["# Content"])),
    ):
        mock_intake.return_value = MagicMock(
            name="test-app",
            stack_preset="react-express-postgres",
        )
        from scopewrite.commands.blueprint import cmd_blueprint_generate
        cmd_blueprint_generate()

    conn = connect(tmp_path)
    rows = conn.execute("SELECT name, approved FROM blueprints").fetchall()
    conn.close()
    # Either no rows at all, or all unapproved
    for row in rows:
        assert row["approved"] == 0, f"{row['name']} was unexpectedly auto-approved"


def test_blueprint_approve_auto_commits_generated_blueprints(tmp_path):
    _setup_project(tmp_path)
    bp_dir = tmp_path / STATE_DIR / "blueprints"
    bp_dir.mkdir(exist_ok=True)
    (bp_dir / "product.md").write_text("# Product\n", encoding="utf-8")

    with (
        patch("scopewrite.commands.blueprint.require_project_root", return_value=tmp_path),
        patch("scopewrite.commands.blueprint.git_commit_paths_if_changed", return_value="abc1234") as mock_commit,
    ):
        from scopewrite.commands.blueprint import cmd_blueprint_approve
        cmd_blueprint_approve("product.md", all_blueprints=False)

    mock_commit.assert_called_once_with(tmp_path, [f"{STATE_DIR}/blueprints"], "Blueprints added")


# ---------------------------------------------------------------------------
# require_task_approval
# ---------------------------------------------------------------------------

def _make_approved_blueprint(project_root: Path) -> None:
    bp_dir = project_root / STATE_DIR / "blueprints"
    bp_dir.mkdir(exist_ok=True)
    (bp_dir / "product.md").write_text("# Product Vision", encoding="utf-8")
    conn = connect(project_root)
    conn.execute(
        "INSERT OR REPLACE INTO blueprints (name, path, approved, approved_at) VALUES (?, ?, 1, datetime('now'))",
        ("product.md", str(bp_dir / "product.md")),
    )
    conn.commit()
    conn.close()


def test_task_approval_disabled_auto_approves_plan(tmp_path):
    """require_task_approval=False causes the generated plan to be auto-approved."""
    _setup_project(tmp_path)
    _make_approved_blueprint(tmp_path)
    cfg = ScopeWriteConfig(safety=SafetyConfig(require_task_approval=False))

    with (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands.plan.load_config", return_value=cfg),
        patch("scopewrite.commands.plan.load_approved_blueprints", return_value={"product.md": "# Product Vision"}),
        patch("scopewrite.commands.plan.stream_plan", return_value=iter([_SAMPLE_PLAN_YAML])),
    ):
        from scopewrite.commands.plan import cmd_plan_generate
        cmd_plan_generate()

    assert is_plan_approved(tmp_path), "Plan should be auto-approved when require_task_approval=False"


def test_task_approval_enabled_leaves_plan_unapproved(tmp_path):
    """require_task_approval=True leaves the plan unapproved after generation."""
    _setup_project(tmp_path)
    _make_approved_blueprint(tmp_path)
    cfg = ScopeWriteConfig(safety=SafetyConfig(require_task_approval=True))

    with (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands.plan.load_config", return_value=cfg),
        patch("scopewrite.commands.plan.load_approved_blueprints", return_value={"product.md": "# Product Vision"}),
        patch("scopewrite.commands.plan.stream_plan", return_value=iter([_SAMPLE_PLAN_YAML])),
    ):
        from scopewrite.commands.plan import cmd_plan_generate
        cmd_plan_generate()

    assert not is_plan_approved(tmp_path), "Plan should remain unapproved when require_task_approval=True"


def test_plan_approve_auto_commits_plan(tmp_path):
    _setup_project(tmp_path)
    phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init DB")])]
    save_plan(tmp_path, phases)

    with (
        patch("scopewrite.commands.plan.require_project_root", return_value=tmp_path),
        patch("scopewrite.commands.plan.git_commit_paths_if_changed", return_value="def5678") as mock_commit,
    ):
        from scopewrite.commands.plan import cmd_plan_approve
        cmd_plan_approve()

    mock_commit.assert_called_once_with(tmp_path, [f"{STATE_DIR}/plan.yml"], "Plan added")


# ---------------------------------------------------------------------------
# require_commit_approval
# ---------------------------------------------------------------------------

def test_commit_approval_disabled_skips_confirmation(tmp_path):
    """require_commit_approval=False bypasses the confirmation prompt."""
    _setup_project(tmp_path)
    phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init DB")])]
    save_plan(tmp_path, phases)

    cfg = ScopeWriteConfig(
        safety=SafetyConfig(require_commit_approval=False, audit_before_commit_required=False)
    )

    _staged_summary = GitStatusSummary(staged=["src/main.py"])

    with (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands.commit.load_config", return_value=cfg),
        patch("scopewrite.commands.commit.get_task_title", return_value="Init DB"),
        patch("scopewrite.commands.commit.git_status_detailed", return_value=_staged_summary),
        patch("scopewrite.commands.commit.commit_task", return_value="abc1234") as mock_commit,
        patch("typer.confirm") as mock_confirm,
    ):
        from scopewrite.commands.commit import cmd_commit_task
        cmd_commit_task("p1-t1", message=None, yes=False)

    mock_commit.assert_called_once()
    mock_confirm.assert_not_called()


def test_commit_approval_enabled_prompts_confirmation(tmp_path):
    """require_commit_approval=True triggers a confirmation prompt."""
    _setup_project(tmp_path)
    phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init DB")])]
    save_plan(tmp_path, phases)

    cfg = ScopeWriteConfig(
        safety=SafetyConfig(require_commit_approval=True, audit_before_commit_required=False)
    )
    _staged_summary = GitStatusSummary(staged=["src/main.py"])

    with (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands.commit.load_config", return_value=cfg),
        patch("scopewrite.commands.commit.get_task_title", return_value="Init DB"),
        patch("scopewrite.commands.commit.git_status_detailed", return_value=_staged_summary),
        patch("scopewrite.commands.commit.commit_task", return_value="abc1234"),
        patch("typer.confirm", return_value=True) as mock_confirm,
    ):
        from scopewrite.commands.commit import cmd_commit_task
        cmd_commit_task("p1-t1", message=None, yes=False)

    mock_confirm.assert_called_once()


# ---------------------------------------------------------------------------
# audit_before_commit_required
# ---------------------------------------------------------------------------

def _audit(verdict: str) -> AuditResult:
    return AuditResult(task_id="p1-t1", verdict=verdict, created_at="2026-06-10T00:00:00")


_AUDIT_GATE_CFG = ScopeWriteConfig(
    agent=AgentConfig(commit_generator="default"),
    safety=SafetyConfig(audit_before_commit_required=True),
)


def _commit_patches(tmp_path, latest_audit):
    return (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands._helpers.load_latest_audit", return_value=latest_audit),
        patch("scopewrite.commands.commit.load_config", return_value=_AUDIT_GATE_CFG),
        patch("scopewrite.commands.commit.get_task_title", return_value="Init DB"),
        patch(
            "scopewrite.commands.commit.git_status_detailed",
            return_value=GitStatusSummary(staged=["src/main.py"]),
        ),
        patch("scopewrite.commands.commit.commit_task", return_value="abc1234"),
    )


def test_audit_gate_blocks_commit_without_audit(tmp_path):
    """audit_before_commit_required blocks sw commit task when no audit exists."""
    _setup_project(tmp_path)
    patches = _commit_patches(tmp_path, latest_audit=None)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5] as mock_commit:
        from scopewrite.commands.commit import cmd_commit_task
        with pytest.raises(typer.Exit) as excinfo:
            cmd_commit_task("p1-t1", message=None, yes=True)
    assert excinfo.value.exit_code == 1
    mock_commit.assert_not_called()


def test_audit_gate_blocks_commit_on_fail_verdict(tmp_path):
    _setup_project(tmp_path)
    patches = _commit_patches(tmp_path, latest_audit=_audit("fail"))
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5] as mock_commit:
        from scopewrite.commands.commit import cmd_commit_task
        with pytest.raises(typer.Exit) as excinfo:
            cmd_commit_task("p1-t1", message=None, yes=True)
    assert excinfo.value.exit_code == 1
    mock_commit.assert_not_called()


def test_audit_gate_allows_commit_on_pass_verdict(tmp_path):
    _setup_project(tmp_path)
    patches = _commit_patches(tmp_path, latest_audit=_audit("pass"))
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5] as mock_commit:
        from scopewrite.commands.commit import cmd_commit_task
        cmd_commit_task("p1-t1", message=None, yes=True)
    mock_commit.assert_called_once()


def test_audit_gate_force_overrides_missing_audit(tmp_path):
    _setup_project(tmp_path)
    patches = _commit_patches(tmp_path, latest_audit=None)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5] as mock_commit:
        from scopewrite.commands.commit import cmd_commit_task
        cmd_commit_task("p1-t1", message=None, yes=True, force=True)
    mock_commit.assert_called_once()


def test_audit_gate_disabled_skips_check(tmp_path):
    """audit_before_commit_required=False commits without consulting audits."""
    _setup_project(tmp_path)
    cfg = ScopeWriteConfig(
        agent=AgentConfig(commit_generator="default"),
        safety=SafetyConfig(audit_before_commit_required=False),
    )
    with (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands._helpers.load_latest_audit") as mock_load,
        patch("scopewrite.commands.commit.load_config", return_value=cfg),
        patch("scopewrite.commands.commit.get_task_title", return_value="Init DB"),
        patch(
            "scopewrite.commands.commit.git_status_detailed",
            return_value=GitStatusSummary(staged=["src/main.py"]),
        ),
        patch("scopewrite.commands.commit.commit_task", return_value="abc1234") as mock_commit,
    ):
        from scopewrite.commands.commit import cmd_commit_task
        cmd_commit_task("p1-t1", message=None, yes=True)
    mock_commit.assert_called_once()
    mock_load.assert_not_called()


def test_audit_gate_blocks_commit_msg(tmp_path):
    """sw commit-msg is blocked by the audit gate too."""
    _setup_project(tmp_path)
    with (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands._helpers.load_latest_audit", return_value=None),
        patch("scopewrite.commands.commit_msg.load_config", return_value=_AUDIT_GATE_CFG),
        patch("scopewrite.commands.commit_msg.generate_and_save_commit_msg") as mock_gen,
    ):
        from scopewrite.commands.commit_msg import cmd_commit_msg
        with pytest.raises(typer.Exit):
            cmd_commit_msg("p1-t1", use_ollama=False)
    mock_gen.assert_not_called()


def test_audit_gate_blocks_pr_desc(tmp_path):
    """sw pr-desc is blocked by the audit gate too."""
    _setup_project(tmp_path)
    with (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands._helpers.load_latest_audit", return_value=_audit("fail")),
        patch("scopewrite.commands.pr_desc.load_config", return_value=_AUDIT_GATE_CFG),
        patch("scopewrite.commands.pr_desc.generate_and_save_pr_desc") as mock_gen,
    ):
        from scopewrite.commands.pr_desc import cmd_pr_desc
        with pytest.raises(typer.Exit):
            cmd_pr_desc("p1-t1")
    mock_gen.assert_not_called()


# ---------------------------------------------------------------------------
# prompt_review_required
# ---------------------------------------------------------------------------

def _run_gate_patches(tmp_path, cfg, interactive=True):
    return (
        patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
        patch("scopewrite.commands.run.is_plan_approved", return_value=True),
        patch("scopewrite.commands.run.load_config", return_value=cfg),
        patch(
            "scopewrite.commands.run.list_generated_prompts",
            return_value=[("p1", "p1-t1", Path(".scopewrite/prompts/p1/p1-t1.md"))],
        ),
        patch("scopewrite.commands.run.sys.stdin.isatty", return_value=interactive),
        patch("scopewrite.commands.run.run_task", return_value=0),
    )


def test_prompt_review_declined_does_not_run(tmp_path):
    """prompt_review_required=True + declined confirmation never invokes run_task."""
    _setup_project(tmp_path)
    cfg = ScopeWriteConfig(safety=SafetyConfig(prompt_review_required=True))
    p = _run_gate_patches(tmp_path, cfg)
    with (
        p[0], p[1], p[2], p[3], p[4],
        p[5] as mock_run,
        patch("typer.confirm", return_value=False),
    ):
        from scopewrite.commands.run import cmd_run_task
        with pytest.raises(typer.Exit) as excinfo:
            cmd_run_task("p1-t1", "claude-code")
    assert excinfo.value.exit_code == 0
    mock_run.assert_not_called()


def test_prompt_review_approved_runs(tmp_path):
    _setup_project(tmp_path)
    cfg = ScopeWriteConfig(safety=SafetyConfig(prompt_review_required=True))
    p = _run_gate_patches(tmp_path, cfg)
    with (
        p[0], p[1], p[2], p[3], p[4],
        p[5] as mock_run,
        patch("typer.confirm", return_value=True) as mock_confirm,
    ):
        from scopewrite.commands.run import cmd_run_task
        cmd_run_task("p1-t1", "claude-code")
    mock_confirm.assert_called_once()
    mock_run.assert_called_once()


def test_prompt_review_skipped_for_fake_adapter(tmp_path):
    """The review gate does not apply to the fake adapter (no real agent runs)."""
    _setup_project(tmp_path)
    cfg = ScopeWriteConfig(safety=SafetyConfig(prompt_review_required=True))
    p = _run_gate_patches(tmp_path, cfg)
    with (
        p[0], p[1], p[2], p[3], p[4],
        p[5] as mock_run,
        patch("typer.confirm") as mock_confirm,
    ):
        from scopewrite.commands.run import cmd_run_task
        cmd_run_task("p1-t1", "fake")
    mock_confirm.assert_not_called()
    mock_run.assert_called_once()


def test_prompt_review_non_interactive_auto_denies(tmp_path):
    """prompt_review_required in a non-interactive session exits 1 before running."""
    _setup_project(tmp_path)
    cfg = ScopeWriteConfig(safety=SafetyConfig(prompt_review_required=True))
    p = _run_gate_patches(tmp_path, cfg, interactive=False)
    with p[0], p[1], p[2], p[3], p[4], p[5] as mock_run:
        from scopewrite.commands.run import cmd_run_task
        with pytest.raises(typer.Exit) as excinfo:
            cmd_run_task("p1-t1", "claude-code")
    assert excinfo.value.exit_code == 1
    mock_run.assert_not_called()


def test_prompt_review_disabled_skips_confirmation(tmp_path):
    _setup_project(tmp_path)
    cfg = ScopeWriteConfig(safety=SafetyConfig(prompt_review_required=False))
    p = _run_gate_patches(tmp_path, cfg)
    with (
        p[0], p[1], p[2], p[3], p[4],
        p[5] as mock_run,
        patch("typer.confirm") as mock_confirm,
    ):
        from scopewrite.commands.run import cmd_run_task
        cmd_run_task("p1-t1", "claude-code")
    mock_confirm.assert_not_called()
    mock_run.assert_called_once()
