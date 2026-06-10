"""Tests for scoped planning from a single blueprint (sw plan generate --blueprint)."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from typer.testing import CliRunner

from scopewrite.cli import app
from scopewrite.db.schema import connect
from scopewrite.planner import (
    PlanPhase,
    PlanTask,
    approve_plan,
    approve_scoped_plan,
    blueprint_slug,
    has_approved_scoped_plan,
    list_scoped_plans,
    load_scoped_plan,
    load_single_blueprint,
    prefix_plan_ids,
    resolve_scoped_plan_path,
    save_plan,
    save_scoped_plan,
    scoped_plan_path,
)
from scopewrite.state import STATE_DIR, ProjectProfile, init_project_state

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
    profile = ProjectProfile(name="testapp", stack="react-express-postgres")
    init_project_state(tmp_path, profile)
    return tmp_path


def _add_approved_blueprint(project_root: Path, filename: str, content: str) -> None:
    bp_dir = project_root / STATE_DIR / "blueprints"
    bp_dir.mkdir(exist_ok=True)
    (bp_dir / filename).write_text(content, encoding="utf-8")
    conn = connect(project_root)
    conn.execute(
        "INSERT OR REPLACE INTO blueprints (name, path, approved, approved_at) VALUES (?, ?, 1, datetime('now'))",
        (filename, str(bp_dir / filename)),
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def project_with_blueprints_and_plan(project_root):
    """Project with two approved blueprints and an approved main plan."""
    _add_approved_blueprint(project_root, "product.md", "# Product Vision\nProduct page work.")
    _add_approved_blueprint(project_root, "backend.md", "# Backend Spec\nUnrelated API details.")
    phases = [
        PlanPhase(
            id="p1",
            title="Foundation",
            tasks=[PlanTask(id="p1-t1", title="Bootstrap project")],
        )
    ]
    save_plan(project_root, phases)
    approve_plan(project_root)
    return project_root


def _invoke(directory: Path, *args: str, **kwargs):
    original = os.getcwd()
    os.chdir(directory)
    try:
        return runner.invoke(app, list(args), **kwargs)
    finally:
        os.chdir(original)


_SCOPED_PLAN_YAML = """\
phases:
  - id: p1
    title: Product Page
    tasks:
      - id: p1-t1
        title: Build product page
      - id: p1-t2
        title: Add product tests
"""


# ---- Unit: planner helpers --------------------------------------------------


def test_load_single_blueprint(project_root):
    _add_approved_blueprint(project_root, "product.md", "# Product")
    result = load_single_blueprint(project_root, "product.md")
    assert result == {"product.md": "# Product"}


def test_load_single_blueprint_missing_raises(project_root):
    _add_approved_blueprint(project_root, "product.md", "# Product")
    with pytest.raises(FileNotFoundError, match="backend.md"):
        load_single_blueprint(project_root, "backend.md")


def test_blueprint_slug():
    assert blueprint_slug("product.md") == "product"
    assert blueprint_slug("Data Model.md") == "data-model"
    with pytest.raises(ValueError):
        blueprint_slug("---.md")


def test_prefix_plan_ids():
    phases = [PlanPhase(id="p1", title="T", tasks=[PlanTask(id="p1-t1", title="X")])]
    prefixed = prefix_plan_ids(phases, "product")
    assert prefixed[0].id == "product-p1"
    assert prefixed[0].tasks[0].id == "product-p1-t1"
    # original untouched
    assert phases[0].id == "p1"


def test_save_and_load_scoped_plan_roundtrip(project_root):
    phases = prefix_plan_ids(
        [PlanPhase(id="p1", title="Product Page", tasks=[PlanTask(id="p1-t1", title="Build it")])],
        "product",
    )
    path = save_scoped_plan(project_root, phases, source_blueprint="product.md")
    assert path == scoped_plan_path(project_root, "product")
    assert path.exists()

    scoped = load_scoped_plan(path)
    assert scoped.approved is False
    assert scoped.source_blueprint == "product.md"
    assert scoped.phases[0].id == "product-p1"
    assert scoped.phases[0].tasks[0].id == "product-p1-t1"


def test_save_scoped_plan_does_not_touch_main_plan(project_root):
    main_phases = [PlanPhase(id="p1", title="Main", tasks=[PlanTask(id="p1-t1", title="Main task")])]
    save_plan(project_root, main_phases)
    main_plan_text = (project_root / STATE_DIR / "plan.yml").read_text()

    save_scoped_plan(
        project_root,
        [PlanPhase(id="product-p1", title="Scoped", tasks=[])],
        source_blueprint="product.md",
    )
    assert (project_root / STATE_DIR / "plan.yml").read_text() == main_plan_text


def test_approve_scoped_plan(project_root):
    path = save_scoped_plan(
        project_root,
        [PlanPhase(id="product-p1", title="Scoped", tasks=[])],
        source_blueprint="product.md",
    )
    assert load_scoped_plan(path).approved is False
    approve_scoped_plan(project_root, path)
    scoped = load_scoped_plan(path)
    assert scoped.approved is True
    assert scoped.source_blueprint == "product.md"


def test_resolve_scoped_plan_path_variants(project_root):
    path = save_scoped_plan(
        project_root,
        [PlanPhase(id="product-p1", title="Scoped", tasks=[])],
        source_blueprint="product.md",
    )
    assert resolve_scoped_plan_path(project_root, ".scopewrite/plans/product.yml") == path
    assert resolve_scoped_plan_path(project_root, "product.yml") == path
    assert resolve_scoped_plan_path(project_root, "product") == path
    with pytest.raises(FileNotFoundError):
        resolve_scoped_plan_path(project_root, "missing.yml")


# ---- CLI: scoped generate → approve → task create → prompts generate --------


def test_plan_generate_blueprint_missing_errors(project_with_blueprints_and_plan):
    result = _invoke(
        project_with_blueprints_and_plan, "plan", "generate", "--blueprint", "nope.md"
    )
    assert result.exit_code == 1
    assert "not found" in result.output


def test_scoped_plan_full_flow(project_with_blueprints_and_plan):
    root = project_with_blueprints_and_plan
    main_plan_text = (root / STATE_DIR / "plan.yml").read_text()

    # 1. Generate a scoped plan from one blueprint while others remain approved.
    with patch(
        "scopewrite.commands.plan.stream_plan", return_value=iter([_SCOPED_PLAN_YAML])
    ) as mock_stream:
        result = _invoke(root, "plan", "generate", "--blueprint", "product.md")
    assert result.exit_code == 0, result.output

    # Only the selected blueprint was sent to the generator.
    sent_blueprints = mock_stream.call_args[0][0]
    assert set(sent_blueprints) == {"product.md"}

    scoped_path = root / STATE_DIR / "plans" / "product.yml"
    assert scoped_path.exists()
    # Main plan.yml is untouched.
    assert (root / STATE_DIR / "plan.yml").read_text() == main_plan_text

    scoped = load_scoped_plan(scoped_path)
    assert scoped.approved is False
    assert scoped.source_blueprint == "product.md"
    assert [t.id for ph in scoped.phases for t in ph.tasks] == [
        "product-p1-t1",
        "product-p1-t2",
    ]

    # 2. Task create is blocked until the scoped plan is approved.
    result = _invoke(root, "task", "create", "--plan", ".scopewrite/plans/product.yml")
    assert result.exit_code == 1
    assert "not approved" in result.output

    result = _invoke(root, "plan", "approve", "--plan", ".scopewrite/plans/product.yml")
    assert result.exit_code == 0, result.output

    # 3. Create task files from the scoped plan.
    result = _invoke(root, "task", "create", "--plan", ".scopewrite/plans/product.yml")
    assert result.exit_code == 0, result.output
    tasks_dir = root / STATE_DIR / "tasks"
    assert (tasks_dir / "product-p1-t1.yml").exists()
    assert (tasks_dir / "product-p1-t2.yml").exists()
    # No task files for the main plan were created as a side effect.
    assert not (tasks_dir / "p1-t1.yml").exists()

    # 4. Generate prompts from the scoped plan with only its blueprint as context.
    result = _invoke(root, "prompts", "generate", "--plan", ".scopewrite/plans/product.yml")
    assert result.exit_code == 0, result.output
    prompt_file = root / STATE_DIR / "prompts" / "product-p1" / "product-p1-t1.md"
    assert prompt_file.exists()
    content = prompt_file.read_text()
    assert "Product page work." in content
    assert "Unrelated API details." not in content
    # Prompt covers only scoped tasks, not the main plan's.
    assert "Bootstrap project" not in content


def test_default_plan_flow_unaffected_by_scoped_plans(project_with_blueprints_and_plan):
    root = project_with_blueprints_and_plan
    path = save_scoped_plan(
        root,
        [PlanPhase(id="product-p1", title="Scoped", tasks=[PlanTask(id="product-p1-t1", title="X")])],
        source_blueprint="product.md",
        approved=True,
    )
    assert path.exists()

    # Default task create still uses the main plan.
    result = _invoke(root, "task", "create")
    assert result.exit_code == 0, result.output
    tasks_dir = root / STATE_DIR / "tasks"
    assert (tasks_dir / "p1-t1.yml").exists()
    assert not (tasks_dir / "product-p1-t1.yml").exists()

    # Default prompts generate still uses the main plan + all approved blueprints.
    result = _invoke(root, "prompts", "generate")
    assert result.exit_code == 0, result.output
    prompt_file = root / STATE_DIR / "prompts" / "p1" / "p1-t1.md"
    assert prompt_file.exists()
    content = prompt_file.read_text()
    assert "Product page work." in content
    assert "Unrelated API details." in content


def test_scoped_prompts_for_single_task(project_with_blueprints_and_plan):
    root = project_with_blueprints_and_plan
    save_scoped_plan(
        root,
        [PlanPhase(id="product-p1", title="Scoped", tasks=[PlanTask(id="product-p1-t1", title="X")])],
        source_blueprint="product.md",
        approved=True,
    )
    result = _invoke(
        root,
        "prompts",
        "generate",
        "product-p1-t1",
        "--plan",
        ".scopewrite/plans/product.yml",
    )
    assert result.exit_code == 0, result.output
    prompt_file = root / STATE_DIR / "prompts" / "product-p1" / "product-p1-t1.md"
    assert prompt_file.exists()
    assert "Unrelated API details." not in prompt_file.read_text()


# ---- DB sync: run / plan list integration -----------------------------------


def _scoped_phases() -> list[PlanPhase]:
    return [
        PlanPhase(
            id="product-p1",
            title="Product Page",
            tasks=[PlanTask(id="product-p1-t1", title="Build product page")],
        )
    ]


def test_approve_scoped_plan_syncs_db(project_root):
    path = save_scoped_plan(project_root, _scoped_phases(), source_blueprint="product.md")
    approve_scoped_plan(project_root, path)

    conn = connect(project_root)
    phase = conn.execute(
        "SELECT status FROM phases WHERE phase_id = 'product-p1'"
    ).fetchone()
    task = conn.execute(
        "SELECT status, approved FROM tasks WHERE task_id = 'product-p1-t1'"
    ).fetchone()
    conn.close()
    assert phase["status"] == "approved"
    assert task["status"] == "planned"
    assert task["approved"] == 0


def test_main_plan_save_preserves_scoped_db_rows(project_root):
    path = save_scoped_plan(project_root, _scoped_phases(), source_blueprint="product.md")
    approve_scoped_plan(project_root, path)

    # Re-saving the main plan must not wipe scoped phase/task rows.
    save_plan(
        project_root,
        [PlanPhase(id="p1", title="Main", tasks=[PlanTask(id="p1-t1", title="Main task")])],
    )

    conn = connect(project_root)
    scoped_task = conn.execute(
        "SELECT 1 FROM tasks WHERE task_id = 'product-p1-t1'"
    ).fetchone()
    main_task = conn.execute("SELECT 1 FROM tasks WHERE task_id = 'p1-t1'").fetchone()
    conn.close()
    assert scoped_task is not None
    assert main_task is not None


def test_find_next_task_sees_scoped_tasks(project_root):
    from scopewrite.runner import find_next_task

    path = save_scoped_plan(project_root, _scoped_phases(), source_blueprint="product.md")
    approve_scoped_plan(project_root, path)
    assert find_next_task(project_root) == "product-p1-t1"


def test_run_gate_accepts_approved_scoped_plan(project_root):
    from scopewrite.commands.run import _require_approved_plan
    import typer

    with pytest.raises(typer.Exit):
        _require_approved_plan(project_root)

    path = save_scoped_plan(project_root, _scoped_phases(), source_blueprint="product.md")
    assert has_approved_scoped_plan(project_root) is False
    with pytest.raises(typer.Exit):
        _require_approved_plan(project_root)

    approve_scoped_plan(project_root, path)
    assert has_approved_scoped_plan(project_root) is True
    _require_approved_plan(project_root)  # no exit


def test_list_scoped_plans(project_root):
    assert list_scoped_plans(project_root) == []
    save_scoped_plan(project_root, _scoped_phases(), source_blueprint="product.md")
    plans = list_scoped_plans(project_root)
    assert len(plans) == 1
    assert plans[0].source_blueprint == "product.md"


def test_plan_list_shows_scoped_plans(project_with_blueprints_and_plan):
    root = project_with_blueprints_and_plan
    save_scoped_plan(root, _scoped_phases(), source_blueprint="product.md", approved=True)

    result = _invoke(root, "plan", "list")
    assert result.exit_code == 0, result.output
    assert "product.yml" in result.output
    assert "product-p1-t1" in result.output
    # Main plan still listed too.
    assert "p1-t1" in result.output


def test_plan_list_scoped_only(project_root):
    save_scoped_plan(project_root, _scoped_phases(), source_blueprint="product.md")
    result = _invoke(project_root, "plan", "list")
    assert result.exit_code == 0, result.output
    assert "product.yml" in result.output
    assert "pending approval" in result.output


def test_scoped_plan_yaml_shape(project_root):
    path = save_scoped_plan(
        project_root,
        [PlanPhase(id="product-p1", title="Scoped", tasks=[PlanTask(id="product-p1-t1", title="X")])],
        source_blueprint="product.md",
    )
    raw = yaml.safe_load(path.read_text())
    assert raw["approved"] is False
    assert raw["source_blueprint"] == "product.md"
    assert raw["phases"][0]["id"] == "product-p1"
