"""Project state tests."""

import pytest
import yaml

from scopewrite.state import (
    PROFILE_FILE,
    STATE_DIR,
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


# --- Task 6: project-profile.yml shape validation ---


def _write_profile(tmp_path, data):
    state_dir = tmp_path / STATE_DIR
    state_dir.mkdir(exist_ok=True)
    (state_dir / PROFILE_FILE).write_text(yaml.dump(data))


def test_load_profile_missing_name_raises(tmp_path):
    _write_profile(tmp_path, {"stack": "react-express-postgres"})
    with pytest.raises(ValueError, match="missing required field 'name'"):
        load_profile(tmp_path)


def test_load_profile_missing_stack_raises(tmp_path):
    _write_profile(tmp_path, {"name": "my-app"})
    with pytest.raises(ValueError, match="missing required field 'stack'"):
        load_profile(tmp_path)


def test_load_profile_non_string_name_raises(tmp_path):
    _write_profile(tmp_path, {"name": 42, "stack": "react-express-postgres"})
    with pytest.raises(ValueError, match="'name' must be a string"):
        load_profile(tmp_path)


def test_load_profile_non_dict_raises(tmp_path):
    state_dir = tmp_path / STATE_DIR
    state_dir.mkdir(exist_ok=True)
    (state_dir / PROFILE_FILE).write_text("- just a list\n")
    with pytest.raises(ValueError, match="expected a YAML mapping"):
        load_profile(tmp_path)


def test_load_profile_unknown_keys_ignored(tmp_path):
    _write_profile(tmp_path, {"name": "x", "stack": "s", "unknown_future_key": True})
    profile = load_profile(tmp_path)
    assert profile is not None
    assert profile.name == "x"
