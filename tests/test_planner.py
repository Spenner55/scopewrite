"""Tests for the planner module."""

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from scopewrite.db.schema import connect, init_db
from scopewrite.planner import (
    PlanPhase,
    PlanTask,
    _build_phases,
    approve_plan,
    is_plan_approved,
    load_approved_blueprints,
    load_plan,
    parse_plan,
    save_plan,
    stream_plan,
)
from scopewrite.state import STATE_DIR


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


_SAMPLE_YAML = """
phases:
  - id: p1
    title: Foundation
    tasks:
      - id: p1-t1
        title: Set up database connection
      - id: p1-t2
        title: Run initial migration
  - id: p2
    title: Auth Layer
    tasks:
      - id: p2-t1
        title: Add JWT middleware
"""

_FENCED_YAML = f"```yaml\n{_SAMPLE_YAML}\n```"


def test_parse_plan_basic():
    phases = parse_plan(_SAMPLE_YAML)
    assert len(phases) == 2
    assert phases[0].id == "p1"
    assert phases[0].title == "Foundation"
    assert len(phases[0].tasks) == 2
    assert phases[0].tasks[0].id == "p1-t1"
    assert phases[0].tasks[0].title == "Set up database connection"


def test_parse_plan_strips_fences():
    phases = parse_plan(_FENCED_YAML)
    assert len(phases) == 2


def test_parse_plan_missing_phases_key():
    with pytest.raises((ValueError, Exception)):
        parse_plan("foo: bar")


def test_save_and_load_plan(tmp_path):
    _setup_project(tmp_path)
    phases = [
        PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init DB")]),
        PlanPhase(id="p2", title="Auth", tasks=[PlanTask(id="p2-t1", title="Add JWT")]),
    ]
    plan_path = save_plan(tmp_path, phases)
    assert plan_path.exists()

    loaded = load_plan(tmp_path)
    assert loaded is not None
    assert len(loaded) == 2
    assert loaded[0].id == "p1"
    assert loaded[1].tasks[0].title == "Add JWT"


def test_load_plan_missing(tmp_path):
    assert load_plan(tmp_path) is None


def test_plan_not_approved_initially(tmp_path):
    _setup_project(tmp_path)
    phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init DB")])]
    save_plan(tmp_path, phases)
    assert is_plan_approved(tmp_path) is False


def test_approve_plan(tmp_path):
    _setup_project(tmp_path)
    phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init DB")])]
    save_plan(tmp_path, phases)
    approve_plan(tmp_path)
    assert is_plan_approved(tmp_path) is True


def test_approve_plan_updates_db(tmp_path):
    _setup_project(tmp_path)
    phases = [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Init DB")])]
    save_plan(tmp_path, phases)
    approve_plan(tmp_path)
    conn = connect(tmp_path)
    row = conn.execute("SELECT status FROM phases WHERE phase_id = 'p1'").fetchone()
    conn.close()
    assert row["status"] == "approved"


def test_approve_plan_no_plan_raises(tmp_path):
    _setup_project(tmp_path)
    with pytest.raises(RuntimeError):
        approve_plan(tmp_path)


def test_save_plan_persists_tasks_to_db(tmp_path):
    _setup_project(tmp_path)
    phases = [
        PlanPhase(id="p1", title="Foundation", tasks=[
            PlanTask(id="p1-t1", title="Init DB"),
            PlanTask(id="p1-t2", title="Add routes"),
        ])
    ]
    save_plan(tmp_path, phases)
    conn = connect(tmp_path)
    rows = conn.execute("SELECT task_id, title FROM tasks WHERE phase_id = 'p1'").fetchall()
    conn.close()
    assert len(rows) == 2
    titles = {r["title"] for r in rows}
    assert "Init DB" in titles
    assert "Add routes" in titles


def test_save_plan_replaces_existing(tmp_path):
    _setup_project(tmp_path)
    phases_v1 = [PlanPhase(id="p1", title="Old", tasks=[PlanTask(id="p1-t1", title="Old task")])]
    save_plan(tmp_path, phases_v1)

    phases_v2 = [PlanPhase(id="p1", title="New", tasks=[PlanTask(id="p1-t1", title="New task")])]
    save_plan(tmp_path, phases_v2)

    loaded = load_plan(tmp_path)
    assert loaded[0].title == "New"
    assert loaded[0].tasks[0].title == "New task"


def test_load_approved_blueprints_empty(tmp_path):
    _setup_project(tmp_path)
    result = load_approved_blueprints(tmp_path)
    assert result == {}


def test_load_approved_blueprints_returns_approved(tmp_path):
    _setup_project(tmp_path)
    _add_approved_blueprint(tmp_path, "product.md", "# Product Vision\nGreat app.")
    result = load_approved_blueprints(tmp_path)
    assert "product.md" in result
    assert "# Product Vision" in result["product.md"]


def test_load_approved_blueprints_skips_unapproved(tmp_path):
    _setup_project(tmp_path)
    _add_approved_blueprint(tmp_path, "product.md", "# Product")
    bp_dir = tmp_path / STATE_DIR / "blueprints"
    (bp_dir / "backend.md").write_text("# Backend")
    result = load_approved_blueprints(tmp_path)
    assert "product.md" in result
    assert "backend.md" not in result


# --- stream_plan uses explicit generator ---

_BLUEPRINTS = {"product.md": "# Product Vision\nA great app."}


def test_stream_plan_invalid_generator_raises(tmp_path):
    _setup_project(tmp_path)
    with pytest.raises(ValueError, match="Invalid generator"):
        list(stream_plan(_BLUEPRINTS, tmp_path, generator="gpt4"))


def test_stream_plan_ollama_dispatches(tmp_path):
    _setup_project(tmp_path)
    with patch("scopewrite.planner._stream_ollama", return_value=iter(["phases:\n"])) as mock:
        result = list(stream_plan(_BLUEPRINTS, tmp_path, generator="ollama"))
    mock.assert_called_once()
    assert result == ["phases:\n"]


def test_stream_plan_claude_code_dispatches(tmp_path):
    _setup_project(tmp_path)
    with patch("scopewrite.planner._stream_claude_code", return_value=iter(["phases:\n"])) as mock:
        result = list(stream_plan(_BLUEPRINTS, tmp_path, generator="claude-code"))
    mock.assert_called_once()
    assert result == ["phases:\n"]


def test_stream_plan_codex_dispatches(tmp_path):
    _setup_project(tmp_path)
    with patch("scopewrite.planner._stream_codex", return_value=iter(["phases:\n"])) as mock:
        result = list(stream_plan(_BLUEPRINTS, tmp_path, generator="codex"))
    mock.assert_called_once()
    assert result == ["phases:\n"]


def test_stream_plan_anthropic_dispatches(tmp_path):
    _setup_project(tmp_path)
    with patch("scopewrite.planner._stream_anthropic", return_value=iter(["phases:\n"])) as mock:
        result = list(stream_plan(_BLUEPRINTS, tmp_path, generator="anthropic", model="claude-3-5-haiku-20241022"))
    mock.assert_called_once()
    assert result == ["phases:\n"]


def test_stream_plan_anthropic_no_model_raises(tmp_path):
    _setup_project(tmp_path)
    with pytest.raises(RuntimeError, match="No model set"):
        list(stream_plan(_BLUEPRINTS, tmp_path, generator="anthropic"))


def test_stream_plan_uses_configured_default(tmp_path):
    """Default generator from AgentConfig is passed through without dynamic attribute injection."""
    _setup_project(tmp_path)
    from scopewrite.config import AgentConfig
    cfg = AgentConfig(plan_generator="ollama")
    with patch("scopewrite.planner._stream_ollama", return_value=iter(["phases:\n"])) as mock:
        result = list(stream_plan(_BLUEPRINTS, tmp_path, generator=cfg.plan_generator, agent_cfg=cfg))
    mock.assert_called_once()
    assert result == ["phases:\n"]


def test_stream_plan_cli_override(tmp_path):
    """Explicit generator arg overrides the config default."""
    _setup_project(tmp_path)
    from scopewrite.config import AgentConfig
    cfg = AgentConfig(plan_generator="ollama")
    with patch("scopewrite.planner._stream_claude_code", return_value=iter(["phases:\n"])) as mock:
        result = list(stream_plan(_BLUEPRINTS, tmp_path, generator="claude-code", agent_cfg=cfg))
    mock.assert_called_once()
    assert result == ["phases:\n"]


# --- Task 6: strict plan shape validation ---


def test_parse_plan_missing_phase_id():
    bad = "phases:\n  - title: Foundation\n    tasks: []\n"
    with pytest.raises(ValueError, match="'id'"):
        parse_plan(bad)


def test_parse_plan_missing_phase_title():
    bad = "phases:\n  - id: p1\n    tasks: []\n"
    with pytest.raises(ValueError, match="'title'"):
        parse_plan(bad)


def test_parse_plan_missing_task_id():
    bad = "phases:\n  - id: p1\n    title: Foundation\n    tasks:\n      - title: Init DB\n"
    with pytest.raises(ValueError, match="'id'"):
        parse_plan(bad)


def test_parse_plan_missing_task_title():
    bad = "phases:\n  - id: p1\n    title: Foundation\n    tasks:\n      - id: p1-t1\n"
    with pytest.raises(ValueError, match="'title'"):
        parse_plan(bad)


def test_parse_plan_duplicate_phase_ids():
    bad = """
phases:
  - id: p1
    title: Foundation
    tasks: []
  - id: p1
    title: Auth
    tasks: []
"""
    with pytest.raises(ValueError, match="duplicate phase id"):
        parse_plan(bad)


def test_parse_plan_duplicate_task_ids():
    bad = """
phases:
  - id: p1
    title: Foundation
    tasks:
      - id: p1-t1
        title: Init DB
      - id: p1-t1
        title: Another task
"""
    with pytest.raises(ValueError, match="duplicate task id"):
        parse_plan(bad)


def test_parse_plan_invalid_phase_id_format():
    bad = "phases:\n  - id: 'bad id!'\n    title: Foundation\n    tasks: []\n"
    with pytest.raises(ValueError, match="invalid"):
        parse_plan(bad)


def test_parse_plan_invalid_task_id_format():
    bad = """
phases:
  - id: p1
    title: Foundation
    tasks:
      - id: "bad task id!"
        title: Init DB
"""
    with pytest.raises(ValueError, match="invalid"):
        parse_plan(bad)


def test_parse_plan_phase_not_a_mapping():
    bad = "phases:\n  - Foundation\n"
    with pytest.raises(ValueError, match="mapping"):
        parse_plan(bad)


def test_parse_plan_task_not_a_mapping():
    bad = "phases:\n  - id: p1\n    title: Foundation\n    tasks:\n      - Init DB\n"
    with pytest.raises(ValueError, match="mapping"):
        parse_plan(bad)


def test_load_plan_validates_missing_phase_id(tmp_path):
    _setup_project(tmp_path)
    plan_path = tmp_path / STATE_DIR / "plan.yml"
    plan_path.write_text(
        yaml.dump({"approved": False, "phases": [{"title": "Foundation", "tasks": []}]})
    )
    with pytest.raises(ValueError, match="'id'"):
        load_plan(tmp_path)


def test_load_plan_validates_duplicate_task_ids(tmp_path):
    _setup_project(tmp_path)
    plan_path = tmp_path / STATE_DIR / "plan.yml"
    plan_path.write_text(
        yaml.dump({
            "approved": False,
            "phases": [{
                "id": "p1",
                "title": "Foundation",
                "tasks": [
                    {"id": "p1-t1", "title": "Init DB"},
                    {"id": "p1-t1", "title": "Duplicate"},
                ],
            }],
        })
    )
    with pytest.raises(ValueError, match="duplicate task id"):
        load_plan(tmp_path)


def test_load_plan_non_dict_raises(tmp_path):
    _setup_project(tmp_path)
    plan_path = tmp_path / STATE_DIR / "plan.yml"
    plan_path.write_text("- just a list\n")
    with pytest.raises(ValueError, match="expected a YAML mapping"):
        load_plan(tmp_path)
