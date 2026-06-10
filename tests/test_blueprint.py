"""Blueprint module tests."""

import os
import stat
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest
import yaml

from scopewrite.blueprint import (
    BLUEPRINT_SPECS,
    VALID_CODEX_REASONING_EFFORTS,
    VALID_GENERATORS,
    BlueprintSpec,
    IntakeData,
    _stream_claude_code,
    _validate_generator,
    _stream_codex,
    blueprint_exists,
    load_intake,
    save_blueprint,
    stream_blueprint,
    validate_codex_reasoning_effort,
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


# --- Generator validation ---

def test_valid_generators_set():
    assert VALID_GENERATORS == {"anthropic", "claude-code", "codex", "ollama"}


def test_validate_generator_accepts_valid():
    for gen in VALID_GENERATORS:
        _validate_generator(gen)  # must not raise


def test_validate_generator_rejects_invalid():
    with pytest.raises(ValueError, match="Invalid generator"):
        _validate_generator("openai")


def test_validate_generator_rejects_empty():
    with pytest.raises(ValueError, match="Invalid generator"):
        _validate_generator("")


def test_validate_generator_error_lists_allowed():
    with pytest.raises(ValueError, match="anthropic"):
        _validate_generator("unknown")


def test_codex_reasoning_effort_values_match_codex_docs():
    assert VALID_CODEX_REASONING_EFFORTS == {"minimal", "low", "medium", "high", "xhigh"}


def test_validate_codex_reasoning_effort_accepts_valid_values():
    assert validate_codex_reasoning_effort("high") == "high"
    assert validate_codex_reasoning_effort(" XHIGH ") == "xhigh"


def test_validate_codex_reasoning_effort_rejects_invalid_value():
    with pytest.raises(ValueError, match="Invalid Codex reasoning effort"):
        validate_codex_reasoning_effort("extreme")


# --- stream_blueprint uses explicit generator ---

def _make_intake(tmp_path: Path) -> IntakeData:
    _make_intake_yml(tmp_path)
    intake = load_intake(tmp_path)
    assert intake is not None
    return intake


def _make_spec() -> BlueprintSpec:
    return BLUEPRINT_SPECS[0]


def test_stream_blueprint_ollama_dispatches(tmp_path):
    intake = _make_intake(tmp_path)
    spec = _make_spec()
    with patch("scopewrite.blueprint._stream_ollama", return_value=iter(["ok"])) as mock:
        result = list(stream_blueprint(spec, intake, generator="ollama"))
    mock.assert_called_once()
    assert result == ["ok"]


def test_stream_blueprint_claude_code_dispatches(tmp_path):
    intake = _make_intake(tmp_path)
    spec = _make_spec()
    with patch("scopewrite.blueprint._stream_claude_code", return_value=iter(["ok"])) as mock:
        result = list(stream_blueprint(spec, intake, generator="claude-code"))
    mock.assert_called_once()
    assert result == ["ok"]


def test_stream_blueprint_codex_dispatches(tmp_path):
    intake = _make_intake(tmp_path)
    spec = _make_spec()
    with patch("scopewrite.blueprint._stream_codex", return_value=iter(["ok"])) as mock:
        result = list(stream_blueprint(spec, intake, generator="codex"))
    mock.assert_called_once()
    assert result == ["ok"]


def test_stream_blueprint_codex_threads_model_and_reasoning(tmp_path):
    intake = _make_intake(tmp_path)
    spec = _make_spec()
    with patch("scopewrite.blueprint._stream_codex", return_value=iter(["ok"])) as mock:
        result = list(
            stream_blueprint(
                spec,
                intake,
                generator="codex",
                codex_model="gpt-5.5",
                codex_reasoning_effort="high",
            )
        )
    assert result == ["ok"]
    assert mock.call_args.kwargs["model"] == "gpt-5.5"
    assert mock.call_args.kwargs["reasoning_effort"] == "high"


def test_stream_blueprint_anthropic_dispatches(tmp_path):
    intake = _make_intake(tmp_path)
    spec = _make_spec()
    with patch("scopewrite.blueprint._stream_anthropic", return_value=iter(["ok"])) as mock:
        result = list(stream_blueprint(spec, intake, generator="anthropic", model="claude-3-5-haiku-20241022"))
    mock.assert_called_once()
    assert result == ["ok"]


def test_stream_blueprint_invalid_generator_raises(tmp_path):
    intake = _make_intake(tmp_path)
    spec = _make_spec()
    with pytest.raises(ValueError, match="Invalid generator"):
        list(stream_blueprint(spec, intake, generator="gpt4"))


def test_stream_blueprint_anthropic_no_model_raises(tmp_path):
    intake = _make_intake(tmp_path)
    spec = _make_spec()
    with pytest.raises(RuntimeError, match="No model set"):
        list(stream_blueprint(spec, intake, generator="anthropic"))


def test_stream_codex_uses_exec_and_output_last_message(monkeypatch):
    calls = []

    def fake_run(command, cwd, capture_output, text, timeout):
        calls.append(
            {
                "command": command,
                "cwd": cwd,
                "capture_output": capture_output,
                "text": text,
                "timeout": timeout,
            }
        )
        Path(cwd, "output.md").write_text("# Product\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("scopewrite.blueprint.subprocess.run", fake_run)

    result = list(_stream_codex("system prompt", "user prompt", "codex"))

    assert result == ["# Product\n"]
    assert calls[0]["command"][:5] == [
        "codex",
        "exec",
        "--skip-git-repo-check",
        "--sandbox",
        "workspace-write",
    ]
    assert "--output-last-message" in calls[0]["command"]
    assert "-q" not in calls[0]["command"]
    assert calls[0]["capture_output"] is True
    assert calls[0]["text"] is True
    assert calls[0]["timeout"] == 180


def test_stream_codex_passes_model_and_reasoning_overrides(monkeypatch):
    calls = []

    def fake_run(command, cwd, capture_output, text, timeout):
        calls.append(command)
        Path(cwd, "output.md").write_text("# Product\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("scopewrite.blueprint.subprocess.run", fake_run)

    result = list(
        _stream_codex(
            "system prompt",
            "user prompt",
            "codex",
            model="gpt-5.5",
            reasoning_effort="high",
        )
    )

    assert result == ["# Product\n"]
    assert "--model" in calls[0]
    assert calls[0][calls[0].index("--model") + 1] == "gpt-5.5"
    assert "-c" in calls[0]
    assert calls[0][calls[0].index("-c") + 1] == 'model_reasoning_effort="high"'


def test_stream_codex_rejects_invalid_reasoning_effort():
    with pytest.raises(ValueError, match="Invalid Codex reasoning effort"):
        list(
            _stream_codex(
                "system prompt",
                "user prompt",
                "codex",
                reasoning_effort="extreme",
            )
        )


def test_stream_codex_nonzero_without_output_raises(monkeypatch):
    def fake_run(command, cwd, capture_output, text, timeout):
        return subprocess.CompletedProcess(command, 2, stdout="help text", stderr="bad flag")

    monkeypatch.setattr("scopewrite.blueprint.subprocess.run", fake_run)

    with pytest.raises(RuntimeError, match="codex exited 2"):
        list(_stream_codex("system prompt", "user prompt", "codex"))


# --- Task 6: intake.yml shape validation ---


def test_load_intake_non_dict_top_level_raises(tmp_path):
    state_dir = tmp_path / ".scopewrite"
    state_dir.mkdir()
    (state_dir / "intake.yml").write_text("- just a list\n")
    with pytest.raises(ValueError, match="expected a YAML mapping"):
        load_intake(tmp_path)


def test_load_intake_non_dict_app_raises(tmp_path):
    state_dir = tmp_path / ".scopewrite"
    state_dir.mkdir()
    (state_dir / "intake.yml").write_text("app: not-a-mapping\n")
    with pytest.raises(ValueError, match="'app' must be a YAML mapping"):
        load_intake(tmp_path)


def test_load_intake_empty_file_returns_intake(tmp_path):
    state_dir = tmp_path / ".scopewrite"
    state_dir.mkdir()
    (state_dir / "intake.yml").write_text("")
    intake = load_intake(tmp_path)
    assert intake is not None
    assert intake.name == ""


# ---------------------------------------------------------------------------
# 1.6 stderr deadlock regression test
# ---------------------------------------------------------------------------

def _write_fake_claude(tmp_path: Path, stdout_lines: list[str], stderr_payload: str) -> str:
    """Write a shell script that emits stdout lines then a large stderr blob."""
    script = tmp_path / "claude"
    lines = "\n".join(f'echo "{line}"' for line in stdout_lines)
    script.write_text(
        "#!/bin/sh\n"
        f"{lines}\n"
        f'printf "%s" "{stderr_payload}" >&2\n'
        "exit 1\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def test_stream_claude_code_large_stderr_no_deadlock(tmp_path):
    """_stream_claude_code must not deadlock when stderr exceeds the pipe buffer (~64 KB)."""
    # Build >64 KB of stderr output to trigger the deadlock if stderr isn't drained.
    large_stderr = "E" * 80_000
    fake_cmd = _write_fake_claude(tmp_path, ["hello"], large_stderr)

    env = os.environ.copy()
    env["PATH"] = str(tmp_path) + os.pathsep + env.get("PATH", "")

    with patch.dict("os.environ", {"PATH": env["PATH"]}):
        with pytest.raises(RuntimeError, match="claude exited 1"):
            # Consume the generator fully — this would hang forever before the fix.
            list(_stream_claude_code("sys", "user", fake_cmd))


def test_stream_claude_code_stderr_captured_on_failure(tmp_path):
    """Stderr content is included in the RuntimeError on nonzero exit."""
    fake_cmd = _write_fake_claude(tmp_path, [], "something went wrong")

    with pytest.raises(RuntimeError, match="something went wrong"):
        list(_stream_claude_code("sys", "user", fake_cmd))


def test_stream_claude_code_yields_stdout_lines(tmp_path):
    """Stdout lines are yielded even when stderr is also written."""
    script = tmp_path / "claude"
    script.write_text(
        "#!/bin/sh\n"
        'echo "line one"\n'
        'echo "line two"\n'
        'printf "warn" >&2\n'
        "exit 0\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)

    lines = list(_stream_claude_code("sys", "user", str(script)))
    assert lines == ["line one\n", "line two\n"]
