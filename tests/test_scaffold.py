"""Scaffold creation tests."""

import yaml

from scopewrite.scaffold import _slugify, _title_case, create_project
from scopewrite.state import is_initialized, load_profile


def test_slugify():
    assert _slugify("Credit Guard Demo") == "credit-guard-demo"
    assert _slugify("My SaaS App!") == "my-saas-app"
    assert _slugify("  hello  world  ") == "hello-world"


def test_title_case():
    assert _title_case("credit-guard-demo") == "Credit Guard Demo"
    assert _title_case("my-app") == "My App"


def test_create_project_structure(tmp_path):
    project = create_project(
        name="test-app",
        idea="A test SaaS idea",
        stack_id="react-express-postgres",
        auth_mode="none",
        billing_mode="none",
        app_size="tiny_demo",
        parent_dir=tmp_path,
    )

    assert project == tmp_path / "test-app"
    assert project.is_dir()
    assert (project / "README.md").exists()
    assert (project / "AGENTS.md").exists()
    assert (project / "CLAUDE.md").exists()
    assert (project / ".gitignore").exists()
    assert (project / ".env.example").exists()
    assert (project / "frontend").is_dir()
    assert (project / "backend").is_dir()
    assert (project / "prisma").is_dir()


def test_create_project_no_env_file(tmp_path):
    project = create_project(
        name="secure-app",
        idea="Security test",
        stack_id="react-express-postgres",
        auth_mode="none",
        billing_mode="none",
        app_size="tiny_demo",
        parent_dir=tmp_path,
    )
    assert not (project / ".env").exists()
    assert (project / ".env.example").exists()


def test_create_project_initializes_state(tmp_path):
    project = create_project(
        name="state-test",
        idea="State test",
        stack_id="react-express-postgres",
        auth_mode="mock",
        billing_mode="none",
        app_size="mvp_demo",
        parent_dir=tmp_path,
    )
    assert is_initialized(project)
    profile = load_profile(project)
    assert profile is not None
    assert profile.name == "state-test"
    assert profile.auth_mode == "mock"
    assert profile.app_size == "mvp_demo"


def test_create_project_saves_intake(tmp_path):
    project = create_project(
        name="intake-test",
        idea="Intake persistence test",
        stack_id="react-express-postgres",
        auth_mode="basic",
        billing_mode="stripe_stub",
        app_size="mvp_demo",
        parent_dir=tmp_path,
    )
    intake_file = project / ".scopewrite" / "intake.yml"
    assert intake_file.exists()
    data = yaml.safe_load(intake_file.read_text())
    assert data["app"]["name"] == "intake-test"
    assert data["app"]["auth_mode"] == "basic"
    assert data["app"]["billing_mode"] == "stripe_stub"


def test_create_project_variable_substitution(tmp_path):
    project = create_project(
        name="My Cool App",
        idea="A great SaaS tool",
        stack_id="react-express-postgres",
        auth_mode="none",
        billing_mode="none",
        app_size="tiny_demo",
        parent_dir=tmp_path,
    )
    readme = (project / "README.md").read_text()
    assert "my-cool-app" in readme
    assert "My Cool App" in readme
    assert "A great SaaS tool" in readme
    assert "{{APP_NAME}}" not in readme
    assert "{{APP_IDEA}}" not in readme


def test_create_project_git_initialized(tmp_path):
    project = create_project(
        name="git-test",
        idea="Git test",
        stack_id="react-express-postgres",
        auth_mode="none",
        billing_mode="none",
        app_size="tiny_demo",
        parent_dir=tmp_path,
    )
    assert (project / ".git").is_dir()


def test_create_project_rejects_existing_nonempty_dir(tmp_path):
    existing = tmp_path / "my-app"
    existing.mkdir()
    (existing / "somefile.txt").write_text("content")

    import pytest
    with pytest.raises(FileExistsError):
        create_project(
            name="my-app",
            idea="Test",
            stack_id="react-express-postgres",
            auth_mode="none",
            billing_mode="none",
            app_size="tiny_demo",
            parent_dir=tmp_path,
        )


def test_create_project_rejects_unknown_preset(tmp_path):
    import pytest
    with pytest.raises(ValueError, match="Unknown stack preset"):
        create_project(
            name="test",
            idea="Test",
            stack_id="nonexistent-preset",
            auth_mode="none",
            billing_mode="none",
            app_size="tiny_demo",
            parent_dir=tmp_path,
        )


def test_create_project_failure_leaves_no_target(tmp_path):
    """A failure mid-scaffold must not leave the final target directory behind."""
    import pytest
    from unittest.mock import patch

    with patch("scopewrite.scaffold._git_init", side_effect=RuntimeError("git broke")):
        with pytest.raises(RuntimeError, match="git broke"):
            create_project(
                name="atomic-test",
                idea="Atomic test",
                stack_id="react-express-postgres",
                auth_mode="none",
                billing_mode="none",
                app_size="tiny_demo",
                parent_dir=tmp_path,
            )

    assert not (tmp_path / "atomic-test").exists()
    # No leftover temp dirs either.
    leftovers = [p for p in tmp_path.iterdir() if p.name.startswith(".atomic-test-")]
    assert leftovers == []


def test_create_project_failure_during_template_leaves_no_target(tmp_path):
    """A template rendering failure must not leave any directory at the final path."""
    import pytest
    from unittest.mock import patch

    with patch("scopewrite.scaffold.render_template", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            create_project(
                name="template-fail",
                idea="Template failure test",
                stack_id="react-express-postgres",
                auth_mode="none",
                billing_mode="none",
                app_size="tiny_demo",
                parent_dir=tmp_path,
            )

    assert not (tmp_path / "template-fail").exists()


def test_create_project_accepts_empty_existing_dir(tmp_path):
    """An existing empty target directory should be replaced successfully."""
    target = tmp_path / "empty-dir-app"
    target.mkdir()

    project = create_project(
        name="empty-dir-app",
        idea="Reuse empty dir",
        stack_id="react-express-postgres",
        auth_mode="none",
        billing_mode="none",
        app_size="tiny_demo",
        parent_dir=tmp_path,
    )

    assert project == target
    assert (project / "README.md").exists()


def test_scaffolded_gitignore_covers_local_state(tmp_path):
    """Generated .gitignore must ignore ScopeWrite execution state and common build outputs."""
    project = create_project(
        name="gitignore-check",
        idea="Gitignore coverage test",
        stack_id="react-express-postgres",
        auth_mode="none",
        billing_mode="none",
        app_size="tiny_demo",
        parent_dir=tmp_path,
    )
    gitignore = (project / ".gitignore").read_text()
    required_entries = [
        "node_modules/",
        "dist/",
        ".env",
        ".scopewrite/state.db",
        ".scopewrite/transcripts/",
        ".scopewrite/prompts/",
    ]
    for entry in required_entries:
        assert entry in gitignore, f".gitignore missing required entry: {entry!r}"


def test_scaffolded_gitignore_does_not_ignore_planning_artifacts(tmp_path):
    """Blueprints and plan.yml are source-controlled; they must not be gitignored."""
    project = create_project(
        name="gitignore-artifacts",
        idea="Planning artifact test",
        stack_id="react-express-postgres",
        auth_mode="none",
        billing_mode="none",
        app_size="tiny_demo",
        parent_dir=tmp_path,
    )
    gitignore_patterns = {
        line.strip()
        for line in (project / ".gitignore").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    }
    # These planning artifacts should NOT appear as gitignore patterns.
    should_not_be_ignored = [
        ".scopewrite/blueprints",
        ".scopewrite/blueprints/",
        ".scopewrite/plan.yml",
        ".scopewrite/intake.yml",
    ]
    for entry in should_not_be_ignored:
        assert entry not in gitignore_patterns, f".gitignore should not ignore planning artifact: {entry!r}"
