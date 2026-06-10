"""Tests for secret redaction and transcript truncation."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scopewrite.db.schema import init_db
from scopewrite.planner import PlanPhase, PlanTask, save_plan
from scopewrite.prompt_gen import save_task_prompt
from scopewrite.redaction import (
    REDACTION_MARKER,
    redact,
    redact_mapping,
    truncate_transcript,
)
from scopewrite.runner import run_task, transcripts_dir
from scopewrite.state import STATE_DIR
from scopewrite.tasks import TaskFile, save_task
from scopewrite.validator import validate_task, get_last_validation


_SECRET = "sk-ant-api03-abcdefghijklmnopqrstuvwxyz123456"


class TestRedactMapping:
    def test_redacts_string_values(self):
        result = redact_mapping({"error": f"failed: {_SECRET}"})
        assert _SECRET not in result["error"]
        assert REDACTION_MARKER in result["error"]

    def test_leaves_non_string_values_unchanged(self):
        result = redact_mapping({"exit_code": 0, "ok": True, "ratio": 1.5})
        assert result == {"exit_code": 0, "ok": True, "ratio": 1.5}

    def test_redacts_nested_dict(self):
        result = redact_mapping({"meta": {"token": _SECRET}})
        assert _SECRET not in result["meta"]["token"]

    def test_redacts_list_elements(self):
        result = redact_mapping({"cmd": ["run", _SECRET]})
        assert _SECRET not in result["cmd"][1]

    def test_does_not_mutate_input(self):
        original = {"error": _SECRET}
        redact_mapping(original)
        assert original["error"] == _SECRET


# ---------------------------------------------------------------------------
# redact() unit tests
# ---------------------------------------------------------------------------


class TestRedactApiKeys:
    def test_anthropic_key(self):
        text = "key: sk-ant-api03-abcdefghijklmnopqrstuvwxyz123456"
        assert REDACTION_MARKER in redact(text)
        assert "sk-ant-api03" not in redact(text)

    def test_openai_key(self):
        text = "Authorization: sk-proj-ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmno"
        result = redact(text)
        assert REDACTION_MARKER in result
        assert "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmno" not in result

    def test_aws_access_key_id(self):
        text = "aws_access_key_id = AKIAIOSFODNN7EXAMPLE"
        result = redact(text)
        assert REDACTION_MARKER in result
        assert "AKIAIOSFODNN7EXAMPLE" not in result

    def test_github_token(self):
        text = "token: ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef1234567"
        result = redact(text)
        assert REDACTION_MARKER in result
        assert "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ" not in result


class TestRedactBearerToken:
    def test_bearer_in_header(self):
        text = "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload.sig"
        result = redact(text)
        assert f"Bearer {REDACTION_MARKER}" in result
        assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in result

    def test_bearer_case_insensitive(self):
        text = "authorization: bearer mytoken12345678"
        result = redact(text)
        assert REDACTION_MARKER in result
        assert "mytoken12345678" not in result


class TestRedactDatabaseUrl:
    def test_postgres_url_with_credentials(self):
        text = "DATABASE_URL=postgresql://myuser:s3cr3tpass@localhost:5432/mydb"
        result = redact(text)
        assert REDACTION_MARKER in result
        assert "s3cr3tpass" not in result
        assert "myuser" not in result

    def test_mysql_url(self):
        text = "db: mysql://admin:hunter2@db.example.com/app"
        result = redact(text)
        assert REDACTION_MARKER in result
        assert "hunter2" not in result

    def test_redis_url_without_credentials_unchanged(self):
        text = "redis://localhost:6379"
        assert redact(text) == text


class TestRedactPrivateKey:
    def test_rsa_private_key_block(self):
        pem = (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEA0Z3VS5JJcds3xHn/ygWep4MkHFnGWjBOLv+lCGZSiU9UqGMh\n"
            "-----END RSA PRIVATE KEY-----"
        )
        result = redact(pem)
        assert "[REDACTED PRIVATE KEY]" in result
        assert "MIIEowIBAAKCAQEA0Z3VS5JJcds3xHn" not in result

    def test_openssh_private_key_block(self):
        pem = (
            "-----BEGIN OPENSSH PRIVATE KEY-----\n"
            "b3BlbnNzaC1rZXktdjEAAAAA\n"
            "-----END OPENSSH PRIVATE KEY-----"
        )
        result = redact(pem)
        assert "[REDACTED PRIVATE KEY]" in result


class TestRedactEnvVarAssignments:
    def test_api_key_assignment(self):
        text = "ANTHROPIC_API_KEY=sk-ant-secretvalue1234567890abc"
        result = redact(text)
        assert REDACTION_MARKER in result
        assert "secretvalue" not in result

    def test_password_colon_assignment(self):
        text = "password: supersecret123"
        result = redact(text)
        assert REDACTION_MARKER in result
        assert "supersecret123" not in result

    def test_database_url_env(self):
        text = "DATABASE_URL=postgres://user:pass@host/db"
        result = redact(text)
        assert REDACTION_MARKER in result

    def test_short_value_not_redacted(self):
        # Values under 4 chars should not trigger redaction (e.g., "true", "no")
        text = "api_key=abc"
        result = redact(text)
        # "abc" is 3 chars — should not be redacted
        assert "abc" in result

    def test_innocent_text_unchanged(self):
        text = "The quick brown fox jumps over the lazy dog."
        assert redact(text) == text

    def test_normal_config_value_unchanged(self):
        text = "log_level=debug"
        assert redact(text) == text


# ---------------------------------------------------------------------------
# truncate_transcript() unit tests
# ---------------------------------------------------------------------------


class TestTruncateTranscript:
    def test_short_text_unchanged(self):
        text = "hello world"
        assert truncate_transcript(text, 1000) == text

    def test_long_text_truncated(self):
        text = "x" * 200
        result = truncate_transcript(text, 100)
        assert len(result.encode("utf-8")) > 100  # includes marker
        assert "TRANSCRIPT TRUNCATED" in result
        assert "100 bytes" in result

    def test_truncated_at_byte_boundary(self):
        text = "a" * 50
        result = truncate_transcript(text, 10)
        assert result.startswith("a" * 10)
        assert "TRANSCRIPT TRUNCATED" in result

    def test_exact_limit_not_truncated(self):
        text = "a" * 100
        assert truncate_transcript(text, 100) == text


# ---------------------------------------------------------------------------
# Integration: transcripts get redaction applied
# ---------------------------------------------------------------------------


def _setup_project(tmp_path: Path) -> Path:
    state = tmp_path / STATE_DIR
    state.mkdir()
    init_db(tmp_path)
    phases = [
        PlanPhase(id="p1", title="Foundation", tasks=[
            PlanTask(id="p1-t1", title="Setup"),
        ])
    ]
    save_plan(tmp_path, phases)
    save_task_prompt(tmp_path, "p1", "p1-t1", "# Task: Setup\nDo the thing.")
    save_task(
        tmp_path,
        TaskFile(id="p1-t1", phase_id="p1", title="Setup", approved=True),
    )
    return tmp_path


class TestTranscriptRedaction:
    @pytest.fixture(autouse=True)
    def clean_tree(self):
        from scopewrite.git_utils import BranchResult
        with (
            patch("scopewrite.runner.is_working_tree_clean", return_value=True),
            patch(
                "scopewrite.runner.ensure_phase_branch",
                return_value=BranchResult(success=True, branch_name="feature/p1-foundation", reused=True),
            ),
        ):
            yield

    def test_api_key_in_output_is_redacted_in_transcript(self, tmp_path):
        _setup_project(tmp_path)
        secret_line = "sk-ant-api03-abcdefghijklmnopqrstuvwxyz123456"

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [f"{secret_line}\n"])),
        ):
            run_task(tmp_path, "p1-t1")

        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcript = list(t_dir.glob("*.txt"))[0].read_text()
        assert secret_line not in transcript
        assert REDACTION_MARKER in transcript

    def test_bearer_token_in_output_is_redacted(self, tmp_path):
        _setup_project(tmp_path)
        line = "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload.sig\n"

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [line])),
        ):
            run_task(tmp_path, "p1-t1")

        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcript = list(t_dir.glob("*.txt"))[0].read_text()
        assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in transcript
        assert REDACTION_MARKER in transcript

    def test_transcript_truncated_when_over_limit(self, tmp_path):
        _setup_project(tmp_path)
        long_line = ("normal output " * 100) + "\n"

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, [long_line])),
        ):
            run_task(tmp_path, "p1-t1", transcript_max_bytes=50)

        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcript = list(t_dir.glob("*.txt"))[0].read_text()
        assert "TRANSCRIPT TRUNCATED" in transcript

    def test_clean_output_stored_verbatim(self, tmp_path):
        _setup_project(tmp_path)

        with (
            patch("scopewrite.runner.ClaudeCodeAdapter.check_available", return_value=True),
            patch("scopewrite.runner.run_agent_process", return_value=(0, ["clean output line\n"])),
        ):
            run_task(tmp_path, "p1-t1")

        t_dir = transcripts_dir(tmp_path) / "p1-t1"
        transcript = list(t_dir.glob("*.txt"))[0].read_text()
        assert "clean output line" in transcript
        assert REDACTION_MARKER not in transcript


# ---------------------------------------------------------------------------
# Integration: validation output gets redaction applied
# ---------------------------------------------------------------------------


class TestValidationRedaction:
    def test_api_key_in_validation_output_is_redacted(self, tmp_path):
        _setup_project(tmp_path)
        secret = "sk-ant-api03-abcdefghijklmnopqrstuvwxyz123456"
        output = f"Some output\n{secret}\nDone\n"

        mock_proc = MagicMock()
        mock_proc.communicate.return_value = (output, "")
        mock_proc.returncode = 0

        with patch("subprocess.Popen", return_value=mock_proc):
            validate_task(tmp_path, "p1-t1", "pytest", timeout_seconds=5)

        record = get_last_validation(tmp_path, "p1-t1")
        assert record is not None
        assert secret not in record["output"]
        assert REDACTION_MARKER in record["output"]

    def test_clean_validation_output_stored_verbatim(self, tmp_path):
        _setup_project(tmp_path)
        output = "5 passed in 0.1s\n"

        mock_proc = MagicMock()
        mock_proc.communicate.return_value = (output, "")
        mock_proc.returncode = 0

        with patch("subprocess.Popen", return_value=mock_proc):
            validate_task(tmp_path, "p1-t1", "pytest", timeout_seconds=5)

        record = get_last_validation(tmp_path, "p1-t1")
        assert record is not None
        assert "5 passed" in record["output"]
        assert REDACTION_MARKER not in record["output"]

    def test_validation_output_truncation_marker_preserved(self, tmp_path):
        _setup_project(tmp_path)
        output = "x" * 200

        mock_proc = MagicMock()
        mock_proc.communicate.return_value = (output, "")
        mock_proc.returncode = 0

        with patch("subprocess.Popen", return_value=mock_proc):
            validate_task(tmp_path, "p1-t1", "pytest", timeout_seconds=5, max_output_bytes=50)

        record = get_last_validation(tmp_path, "p1-t1")
        assert record is not None
        assert "OUTPUT TRUNCATED" in record["output"]
