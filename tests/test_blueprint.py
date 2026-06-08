"""Blueprint module tests."""

from pathlib import Path

import pytest
import yaml

from scopewrite.blueprint import (
    BLUEPRINT_SPECS,
    IntakeData,
    blueprint_exists,
    load_intake,
    save_blueprint,
)


def _make_intake_yml(tmp_path: Path, **extra) -> Path:
    state_dir = tmp_path / ".scopewrite"
    state_dir.mkdir()
    data = {
        "app": {
            "name": "test-app",
            "idea": "A task tracker",
            "stack_preset": "react-express-postgres",
            "auth_mode": "none",
            "billing_mode": "none",
            "app_size": "tiny_demo",
            "deployment_target": "local_only",
            **extra,
        }
    }
    intake_path = state_dir / "intake.yml"
    intake_path.write_text(yaml.dump(data))
    return intake_path


def test_blueprint_specs_count():
    assert len(BLUEPRINT_SPECS) == 7


def test_blueprint_spec_filenames():
    expected = {
        "product.md",
        "demo-scope.md",
        "frontend.md",
        "backend.md",
        "database.md",
        "testing.md",
        "security.md",
    }
    assert {s.filename for s in BLUEPRINT_SPECS} == expected


def test_load_intake_basic(tmp_path):
    _make_intake_yml(tmp_path)
    intake = load_intake(tmp_path)
    assert intake is not None
    assert intake.name == "test-app"
    assert intake.idea == "A task tracker"
    assert intake.stack_preset == "react-express-postgres"
    assert intake.target_user == ""
    assert intake.problem == ""
    assert intake.core_workflow == ""


def test_load_intake_with_optional_fields(tmp_path):
    _make_intake_yml(
        tmp_path,
        target_user="Freelance developers",
        problem="Hard to track billable hours",
        core_workflow="Log time against a client project",
    )
    intake = load_intake(tmp_path)
    assert intake is not None
    assert intake.target_user == "Freelance developers"
    assert intake.problem == "Hard to track billable hours"
    assert intake.core_workflow == "Log time against a client project"


def test_load_intake_missing(tmp_path):
    (tmp_path / ".scopewrite").mkdir()
    intake = load_intake(tmp_path)
    assert intake is None


def test_save_blueprint_creates_file(tmp_path):
    content = "# Product Vision\n\nThis app does X."
    path = save_blueprint(tmp_path, "product.md", content)
    assert path.exists()
    assert path.read_text() == content
    assert path.parent.name == "blueprints"


def test_save_blueprint_creates_dir(tmp_path):
    save_blueprint(tmp_path, "backend.md", "# Backend")
    bp_dir = tmp_path / ".scopewrite" / "blueprints"
    assert bp_dir.is_dir()


def test_blueprint_exists_false(tmp_path):
    assert blueprint_exists(tmp_path, "product.md") is False


def test_blueprint_exists_true(tmp_path):
    save_blueprint(tmp_path, "product.md", "# Product")
    assert blueprint_exists(tmp_path, "product.md") is True
