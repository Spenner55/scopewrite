"""Tests for the Ollama-powered task difficulty classifier and model router."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from scopewrite.config import RouterConfig, RouterTierConfig, ScopeWriteConfig
from scopewrite.db.schema import init_db
from scopewrite.git_utils import BranchResult
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.prompt_gen import save_task_prompt
from scopewrite.router import (
    DIFFICULTY_LEVELS,
    _parse_difficulty_response,
    classify_and_route,
    classify_task_difficulty,
    resolve_tier,
)
from scopewrite.runner import CodexAdapter, _get_adapter, run_task
from scopewrite.state import STATE_DIR
from scopewrite.tasks import TaskFile, save_task


class TestParseDifficultyResponse:
    def test_bare_levels(self):
        for level in DIFFICULTY_LEVELS:
            assert _parse_difficulty_response(level) == level

    def test_case_insensitive(self):
        assert _parse_difficulty_response("Medium") == "medium"
        assert _parse_difficulty_response("HIGH") == "high"

    def test_strips_markdown_and_quotes(self):
        assert _parse_difficulty_response("`low`") == "low"
        assert _parse_difficulty_response('"high".') == "high"

    def test_level_inside_sentence(self):
        assert _parse_difficulty_response("Difficulty: high") == "high"
        assert _parse_difficulty_response("I would rate this task as medium.") == "medium"

    def test_aliases(self):
        assert _parse_difficulty_response("easy") == "low"
        assert _parse_difficulty_response("trivial") == "low"
        assert _parse_difficulty_response("hard") == "high"
        assert _parse_difficulty_response("complex") == "high"
        assert _parse_difficulty_response("moderate") == "medium"

    def test_skips_blank_lines(self):
        assert _parse_difficulty_response("\n\n  \nlow\n") == "low"

    def test_unparseable_raises(self):
        with pytest.raises(RuntimeError, match="no difficulty level"):
            _parse_difficulty_response("I cannot rate this task.")

    def test_empty_raises(self):
        with pytest.raises(RuntimeError, match="no difficulty level"):
            _parse_difficulty_response("")


class TestClassifyTaskDifficulty:
    def test_sends_title_and_prompt_and_parses(self):
        with patch("scopewrite.router._call_ollama", return_value="high") as call:
            result = classify_task_difficulty(
                "Build auth flow", "Implement OAuth login", "http://localhost:11434", "llama3"
            )
        assert result == "high"
        prompt = call.call_args.args[0]
        assert "Build auth flow" in prompt
        assert "Implement OAuth login" in prompt

    def test_truncates_long_prompts(self):
        with patch("scopewrite.router._call_ollama", return_value="low") as call:
            classify_task_difficulty(
                "t", "x" * 50_000, "http://localhost:11434", "llama3"
            )
        assert len(call.call_args.args[0]) < 10_000

    def test_propagates_ollama_errors(self):
        with patch(
            "scopewrite.router._call_ollama", side_effect=RuntimeError("Cannot reach Ollama")
        ):
            with pytest.raises(RuntimeError, match="Cannot reach Ollama"):
                classify_task_difficulty("t", "p", "http://localhost:11434", "llama3")


class TestRouterConfig:
    def test_defaults(self):
        cfg = ScopeWriteConfig()
        assert cfg.router.enabled is False
        assert cfg.router.classifier_model == ""
        assert cfg.router.low.claude_model == "claude-haiku-4-5-20251001"
        assert cfg.router.medium.claude_model == "claude-sonnet-4-6"
        assert cfg.router.high.claude_model == "claude-opus-4-8"
        assert cfg.router.low.codex_reasoning_effort == "low"
        assert cfg.router.medium.codex_reasoning_effort == "medium"
        assert cfg.router.high.codex_reasoning_effort == "xhigh"
        assert cfg.router.low.codex_model is None

    def test_invalid_codex_effort_rejected(self):
        with pytest.raises(ValueError):
            RouterTierConfig(claude_model="m", codex_reasoning_effort="ultra")

    def test_resolve_tier(self):
        cfg = RouterConfig()
        assert resolve_tier(cfg, "low") is cfg.low
        assert resolve_tier(cfg, "high") is cfg.high

    def test_resolve_tier_unknown_level_raises(self):
        with pytest.raises(RuntimeError, match="Unknown difficulty"):
            resolve_tier(RouterConfig(), "impossible")


class TestClassifyAndRoute:
    def test_claude_code_routing(self):
        cfg = RouterConfig(enabled=True)
        with patch("scopewrite.router._call_ollama", return_value="high"):
            decision = classify_and_route(
                "claude-code", "t", "p", cfg, "http://localhost:11434", "llama3"
            )
        assert decision.source == "ollama"
        assert decision.difficulty == "high"
        assert decision.claude_model == cfg.high.claude_model
        assert decision.codex_model is None
        assert decision.codex_reasoning_effort is None

    def test_codex_routing(self):
        cfg = RouterConfig(enabled=True)
        cfg.low.codex_model = "gpt-5.1-codex-mini"
        with patch("scopewrite.router._call_ollama", return_value="easy"):
            decision = classify_and_route(
                "codex", "t", "p", cfg, "http://localhost:11434", "llama3"
            )
        assert decision.difficulty == "low"
        assert decision.codex_model == "gpt-5.1-codex-mini"
        assert decision.codex_reasoning_effort == "low"
        assert decision.claude_model is None

    def test_fallback_on_ollama_failure(self):
        cfg = RouterConfig(enabled=True)
        with patch(
            "scopewrite.router._call_ollama", side_effect=RuntimeError("Cannot reach Ollama")
        ):
            decision = classify_and_route(
                "claude-code", "t", "p", cfg, "http://localhost:11434", "llama3"
            )
        assert decision.source == "fallback"
        assert "Cannot reach Ollama" in decision.error
        assert decision.claude_model is None
        assert decision.codex_model is None
        assert decision.codex_reasoning_effort is None

    def test_fallback_on_unparseable_response(self):
        cfg = RouterConfig(enabled=True)
        with patch("scopewrite.router._call_ollama", return_value="no idea"):
            decision = classify_and_route(
                "codex", "t", "p", cfg, "http://localhost:11434", "llama3"
            )
        assert decision.source == "fallback"


class TestCodexReasoningEffort:
    def test_build_command_includes_effort(self, tmp_path):
        adapter = CodexAdapter(model="gpt-5.2", reasoning_effort="xhigh")
        cmd = adapter.build_command("do it", tmp_path)
        assert "--model" in cmd and "gpt-5.2" in cmd
        assert "-c" in cmd
        assert 'model_reasoning_effort="xhigh"' in cmd

    def test_build_command_omits_effort_when_unset(self, tmp_path):
        cmd = CodexAdapter().build_command("do it", tmp_path)
        assert not any("model_reasoning_effort" in part for part in cmd)

    def test_get_adapter_passes_effort(self):
        adapter = _get_adapter("codex", codex_reasoning_effort="minimal")
        assert isinstance(adapter, CodexAdapter)
        assert adapter.reasoning_effort == "minimal"


def _setup_project(tmp_path: Path) -> Path:
    """Create a minimal project with DB, plan, prompt, and approved task file."""
    (tmp_path / STATE_DIR).mkdir()
    init_db(tmp_path)
    save_plan(
        tmp_path,
        [PlanPhase(id="p1", title="Foundation", tasks=[PlanTask(id="p1-t1", title="Build auth")])],
    )
    save_task_prompt(tmp_path, "p1", "p1-t1", "# Task: Build auth\nImplement OAuth login.")
    save_task(tmp_path, TaskFile(id="p1-t1", phase_id="p1", title="Build auth", approved=True))
    return tmp_path


class TestRunTaskRouting:
    """run_task end-to-end with a mocked agent process and mocked Ollama."""

    @pytest.fixture(autouse=True)
    def _stub_environment(self):
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=True),
            patch(
                "scopewrite.runner.ensure_phase_branch",
                return_value=BranchResult(success=True, branch_name="feature/p1", reused=True),
            ),
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
        ):
            yield

    def _run(self, tmp_path: Path, router_cfg: RouterConfig, ollama_response):
        with (
            patch("scopewrite.runner.run_agent_process", return_value=(0, [])) as run_proc,
            patch("scopewrite.router._call_ollama", side_effect=ollama_response) as ollama,
        ):
            exit_code = run_task(tmp_path, "p1-t1", router_cfg=router_cfg)
        assert exit_code == 0
        return run_proc.call_args.args[0], ollama

    def test_routed_model_reaches_agent_command(self, tmp_path):
        _setup_project(tmp_path)
        cmd, ollama = self._run(tmp_path, RouterConfig(enabled=True), ["high"])
        assert cmd[cmd.index("--model") + 1] == "claude-opus-4-8"
        # Classifier saw the task title and prompt.
        classifier_prompt = ollama.call_args.args[0]
        assert "Build auth" in classifier_prompt
        assert "Implement OAuth login." in classifier_prompt

    def test_router_disabled_keeps_configured_model(self, tmp_path):
        _setup_project(tmp_path)
        cmd, ollama = self._run(tmp_path, RouterConfig(enabled=False), ["high"])
        assert "--model" not in cmd
        ollama.assert_not_called()

    def test_ollama_failure_falls_back_to_configured_model(self, tmp_path, capsys):
        _setup_project(tmp_path)
        cmd, _ = self._run(
            tmp_path, RouterConfig(enabled=True), RuntimeError("Cannot reach Ollama")
        )
        assert "--model" not in cmd
        assert "Difficulty routing skipped" in capsys.readouterr().out
