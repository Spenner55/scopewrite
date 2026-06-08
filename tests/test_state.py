"""Project state tests."""

from pathlib import Path

from scopewrite.state import (
    ProjectProfile,
    find_project_root,
    init_project_state,
    is_initialized,
    load_profile,
)


def test_init_creates_state_dir(tmp_path):
    profile = ProjectProfile(name="test-app", stack="react-express-postgres")
    init_project_state(tmp_path, profile)
    assert (tmp_path / ".scopewrite").is_dir()
    assert (tmp_path / ".scopewrite" / "project-profile.yml").exists()
    assert (tmp_path / ".scopewrite" / "state.db").exists()


def test_is_initialized(tmp_path):
    assert not is_initialized(tmp_path)
    profile = ProjectProfile(name="test-app", stack="react-express-postgres")
    init_project_state(tmp_path, profile)
    assert is_initialized(tmp_path)


def test_load_profile_roundtrip(tmp_path):
    profile = ProjectProfile(
        name="my-saas",
        stack="react-express-postgres",
        idea="A credit manager",
        auth_mode="mock",
    )
    init_project_state(tmp_path, profile)
    loaded = load_profile(tmp_path)
    assert loaded is not None
    assert loaded.name == "my-saas"
    assert loaded.idea == "A credit manager"
    assert loaded.auth_mode == "mock"


def test_find_project_root(tmp_path):
    profile = ProjectProfile(name="p", stack="react-express-postgres")
    init_project_state(tmp_path, profile)
    nested = tmp_path / "a" / "b" / "c"
    nested.mkdir(parents=True)
    found = find_project_root(nested)
    assert found == tmp_path
