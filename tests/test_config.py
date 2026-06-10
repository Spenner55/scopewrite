"""Basic config loading tests."""

from pathlib import Path
import tempfile

import pytest
from pydantic import ValidationError

from scopewrite.config import load_config, write_project_config, AgentConfig, ScopeWriteConfig


def test_default_config():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = load_config(Path(tmp))
    assert isinstance(cfg, ScopeWriteConfig)
    assert cfg.safety.require_commit_approval is True
    assert cfg.safety.require_blueprint_approval is True
    assert cfg.safety.require_task_approval is True


def test_safety_mvp_defaults():
    cfg = ScopeWriteConfig()
    assert cfg.safety.prompt_review_required is True
    assert cfg.safety.audit_before_commit_required is True
    # auto_commit/auto_push were never enforced and have been removed.
    assert "auto_commit" not in type(cfg.safety).model_fields
    assert "auto_push" not in type(cfg.safety).model_fields


def test_write_project_config_creates_file(tmp_path):
    (tmp_path / ".scopewrite").mkdir()
    write_project_config(tmp_path)
    config_file = tmp_path / ".scopewrite" / "config.yml"
    assert config_file.exists()
    content = config_file.read_text()
    assert "auto_commit" not in content
    assert "auto_push" not in content
    assert "prompt_review_required: true" in content
    assert "audit_before_commit_required: true" in content


def test_write_project_config_does_not_overwrite(tmp_path):
    (tmp_path / ".scopewrite").mkdir()
    config_file = tmp_path / ".scopewrite" / "config.yml"
    config_file.write_text("# custom\n")
    write_project_config(tmp_path)
    assert config_file.read_text() == "# custom\n"


def test_written_project_config_is_loadable(tmp_path):
    (tmp_path / ".scopewrite").mkdir()
    write_project_config(tmp_path)
    cfg = load_config(tmp_path)
    assert cfg.safety.prompt_review_required is True
    assert cfg.safety.audit_before_commit_required is True
    assert cfg.safety.require_blueprint_approval is True
    assert cfg.safety.require_task_approval is True
    assert cfg.safety.require_commit_approval is True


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


def test_approval_bridge_defaults():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = load_config(Path(tmp))
    assert cfg.agent.approval_bridge_enabled is True
    assert cfg.agent.approval_prompt_timeout_seconds == 300
    assert cfg.agent.approval_unknown_prompt_policy == "fail"
    assert cfg.agent.approval_default_response == "deny"
    assert cfg.agent.ollama_timeout_seconds == 300


def test_approval_bridge_project_override(tmp_path):
    (tmp_path / ".scopewrite").mkdir()
    (tmp_path / ".scopewrite" / "config.yml").write_text(
        "agent:\n  approval_bridge_enabled: false\n  approval_prompt_timeout_seconds: 60\n"
    )
    cfg = load_config(tmp_path)
    assert cfg.agent.approval_bridge_enabled is False
    assert cfg.agent.approval_prompt_timeout_seconds == 60
    assert cfg.agent.approval_default_response == "deny"  # not overridden


def test_approval_bridge_timeout_zero_invalid():
    with pytest.raises(ValidationError):
        AgentConfig(approval_prompt_timeout_seconds=0)


def test_approval_bridge_timeout_negative_invalid():
    with pytest.raises(ValidationError):
        AgentConfig(approval_prompt_timeout_seconds=-10)


def test_ollama_timeout_project_override(tmp_path):
    (tmp_path / ".scopewrite").mkdir()
    (tmp_path / ".scopewrite" / "config.yml").write_text(
        "agent:\n  ollama_timeout_seconds: 600\n"
    )
    cfg = load_config(tmp_path)
    assert cfg.agent.ollama_timeout_seconds == 600


def test_ollama_timeout_zero_invalid():
    with pytest.raises(ValidationError):
        AgentConfig(ollama_timeout_seconds=0)
