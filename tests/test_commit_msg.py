"""Tests for non-mutating commit-msg generation and artifact saving."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
import typer

from scopewrite.commit_msg import (
    commit_messages_dir,
    generate_and_save_commit_msg,
    load_commit_msg,
)
from scopewrite.commands.commit_msg import cmd_commit_msg
from scopewrite.config import AgentConfig, SafetyConfig, ScopeWriteConfig
from scopewrite.db.schema import init_db
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.state import STATE_DIR

# Audit gate off — gate behavior is covered in test_safety_flags.py.
_NO_AUDIT_GATE = SafetyConfig(audit_before_commit_required=False)
_DEFAULT_CFG = ScopeWriteConfig(
    agent=AgentConfig(commit_generator="default"), safety=_NO_AUDIT_GATE
)
_OLLAMA_CFG = ScopeWriteConfig(
    agent=AgentConfig(commit_generator="ollama"), safety=_NO_AUDIT_GATE
)


def _setup_project(tmp_path: Path) -> Path:
    (tmp_path / STATE_DIR).mkdir()
    init_db(tmp_path)
    phases = [PlanPhase(id="p1", title="Foundation", tasks=[
        PlanTask(id="p1-t1", title="Set up project structure"),
    ])]
    save_plan(tmp_path, phases)
    return tmp_path


class TestGenerateAndSaveCommitMsg:
    def test_saves_artifact_to_expected_path(self, tmp_path):
        _setup_project(tmp_path)
        result = generate_and_save_commit_msg(
            tmp_path, "p1-t1", use_ollama=False
        )
        artifact = tmp_path / result.artifact_path
        assert artifact.exists()
        assert artifact.read_text().strip() == result.message

    def test_default_message_format(self, tmp_path):
        _setup_project(tmp_path)
        result = generate_and_save_commit_msg(
            tmp_path, "p1-t1", use_ollama=False
        )
        assert result.message == "feat(p1-t1): Set up project structure"
        assert result.source == "default"

    def test_artifact_path_is_relative(self, tmp_path):
        _setup_project(tmp_path)
        result = generate_and_save_commit_msg(
            tmp_path, "p1-t1", use_ollama=False
        )
        assert not Path(result.artifact_path).is_absolute()
        assert result.artifact_path.startswith(".scopewrite/commit-messages/")

    def test_artifact_named_by_task_id(self, tmp_path):
        _setup_project(tmp_path)
        result = generate_and_save_commit_msg(
            tmp_path, "p1-t1", use_ollama=False
        )
        assert result.artifact_path.endswith("p1-t1.txt")

    def test_raises_for_unknown_task(self, tmp_path):
        _setup_project(tmp_path)
        with pytest.raises(ValueError, match="not found"):
            generate_and_save_commit_msg(tmp_path, "p99-t99", use_ollama=False)

    def test_ollama_fallback_to_default_on_error(self, tmp_path):
        _setup_project(tmp_path)
        with patch(
            "scopewrite.commit_msg.generate_commit_message",
            side_effect=RuntimeError("Ollama unavailable"),
        ):
            result = generate_and_save_commit_msg(
                tmp_path, "p1-t1",
                use_ollama=True,
                ollama_host="http://localhost:11434",
                ollama_model="mistral",
            )
        assert result.source == "default"
        assert result.message == "feat(p1-t1): Set up project structure"

    def test_ollama_used_when_available(self, tmp_path):
        _setup_project(tmp_path)
        with patch(
            "scopewrite.commit_msg.generate_commit_message",
            return_value="feat(p1-t1): add project scaffold",
        ):
            result = generate_and_save_commit_msg(
                tmp_path, "p1-t1",
                use_ollama=True,
                ollama_host="http://localhost:11434",
                ollama_model="mistral",
            )
        assert result.source == "ollama"
        assert result.message == "feat(p1-t1): add project scaffold"

    def test_overwrites_prior_artifact(self, tmp_path):
        _setup_project(tmp_path)
        # Create a prior artifact that the second call should overwrite.
        generate_and_save_commit_msg(tmp_path, "p1-t1", use_ollama=False)
        with patch(
            "scopewrite.commit_msg.generate_commit_message",
            return_value="feat(p1-t1): updated message",
        ):
            second = generate_and_save_commit_msg(
                tmp_path, "p1-t1", use_ollama=True,
                ollama_host="http://localhost:11434", ollama_model="mistral",
            )
        assert second.message == "feat(p1-t1): updated message"
        artifact = tmp_path / second.artifact_path
        assert artifact.read_text().strip() == "feat(p1-t1): updated message"


class TestLoadCommitMsg:
    def test_returns_none_when_no_artifact(self, tmp_path):
        _setup_project(tmp_path)
        assert load_commit_msg(tmp_path, "p1-t1") is None

    def test_returns_saved_message(self, tmp_path):
        _setup_project(tmp_path)
        generate_and_save_commit_msg(tmp_path, "p1-t1", use_ollama=False)
        msg = load_commit_msg(tmp_path, "p1-t1")
        assert msg == "feat(p1-t1): Set up project structure"


class TestCommitMsgDir:
    def test_path_under_state_dir(self, tmp_path):
        d = commit_messages_dir(tmp_path)
        assert str(d).endswith(".scopewrite/commit-messages")


class TestCmdCommitMsg:
    def test_exits_for_unknown_task(self, tmp_path):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit_msg.load_config", return_value=_DEFAULT_CFG),
            pytest.raises(typer.Exit),
        ):
            cmd_commit_msg("p99-t99", use_ollama=False)

    def test_prints_message_for_known_task(self, tmp_path, capsys):
        _setup_project(tmp_path)
        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit_msg.load_config", return_value=_DEFAULT_CFG),
        ):
            cmd_commit_msg("p1-t1", use_ollama=False)
        artifact = commit_messages_dir(tmp_path) / "p1-t1.txt"
        assert artifact.exists()

    def test_does_not_stage_or_commit(self, tmp_path):
        """Verify no git-mutating calls are made."""
        _setup_project(tmp_path)
        import subprocess
        original_run = subprocess.run
        git_calls: list[list[str]] = []

        def tracking_run(cmd, **kwargs):
            if isinstance(cmd, list) and cmd[:1] == ["git"] and cmd[1:2] in (["add"], ["commit"]):
                git_calls.append(cmd)
            return original_run(cmd, **kwargs)

        with (
            patch("scopewrite.commands._helpers.find_project_root", return_value=tmp_path),
            patch("scopewrite.commands.commit_msg.load_config", return_value=_DEFAULT_CFG),
            patch("subprocess.run", side_effect=tracking_run),
        ):
            cmd_commit_msg("p1-t1", use_ollama=False)

        assert git_calls == [], f"Unexpected git mutation calls: {git_calls}"
