"""Basic config loading tests."""

from pathlib import Path
import tempfile

from scopewrite.config import load_config, ScopeWriteConfig


def test_default_config():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = load_config(Path(tmp))
    assert isinstance(cfg, ScopeWriteConfig)
    assert cfg.safety.require_commit_approval is True
    assert cfg.git.auto_commit is False


def test_project_override(tmp_path):
    (tmp_path / ".scopewrite").mkdir()
    (tmp_path / ".scopewrite" / "config.yml").write_text(
        "git:\n  auto_commit: true\n"
    )
    cfg = load_config(tmp_path)
    assert cfg.git.auto_commit is True
    assert cfg.safety.require_commit_approval is True  # not overridden
