"""Basic config loading tests."""

from pathlib import Path
import tempfile

from scopewrite.config import load_config, ScopeWriteConfig


def test_default_config():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = load_config(Path(tmp))
    assert isinstance(cfg, ScopeWriteConfig)
    assert cfg.safety.require_commit_approval is True
    assert cfg.safety.require_blueprint_approval is True
    assert cfg.safety.require_task_approval is True


def test_project_override(tmp_path):
    (tmp_path / ".scopewrite").mkdir()
    (tmp_path / ".scopewrite" / "config.yml").write_text(
        "safety:\n  require_commit_approval: false\n"
    )
    cfg = load_config(tmp_path)
    assert cfg.safety.require_commit_approval is False
    assert cfg.safety.require_blueprint_approval is True  # not overridden
    assert cfg.safety.require_task_approval is True  # not overridden


def test_unknown_config_keys_ignored(tmp_path):
    """Legacy git keys are silently ignored by pydantic."""
    (tmp_path / ".scopewrite").mkdir()
    (tmp_path / ".scopewrite" / "config.yml").write_text(
        "git:\n  auto_commit: true\n  branch_prefix: sw/\n"
    )
    cfg = load_config(tmp_path)
    assert isinstance(cfg, ScopeWriteConfig)
