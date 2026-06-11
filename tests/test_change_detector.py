"""Tests for the change_detector module."""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

import pytest

from scopewrite.change_detector import (
    ChangeDetectorResult,
    _check_forbidden,
    _check_sensitive,
    detect_changes,
)
from scopewrite.tasks import TaskFile


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_task(forbidden_files: list[str] | None = None) -> TaskFile:
    return TaskFile(
        id="p1-t1",
        phase_id="p1",
        title="Test task",
        forbidden_files=forbidden_files or [],
    )


def _mock_git_run(
    changed_files: list[str],
    diff_stat: str = "1 file changed",
    diff: str = "diff content",
    untracked_files: list[str] | None = None,
    untracked_diff: str = "untracked diff content",
):
    """Return a side_effect callable for subprocess.run covering all git calls."""

    def _side_effect(args, **kwargs):
        mock = MagicMock()
        mock.returncode = 0
        cmd = " ".join(args)
        if "ls-files --others --exclude-standard" in cmd:
            paths = untracked_files or []
            mock.stdout = "\n".join(paths) + ("\n" if paths else "")
        elif "--no-index" in cmd:
            mock.returncode = 1
            mock.stdout = untracked_diff
        elif "--name-only" in cmd and "--cached" in cmd:
            mock.stdout = ""
        elif "--name-only" in cmd:
            mock.stdout = "\n".join(changed_files) + ("\n" if changed_files else "")
        elif "--stat" in cmd:
            mock.stdout = diff_stat
        elif "--cached" in cmd:
            mock.stdout = ""
        else:
            mock.stdout = diff
        return mock

    return _side_effect


# ---------------------------------------------------------------------------
# ChangeDetectorResult properties
# ---------------------------------------------------------------------------

class TestChangeDetectorResult:
    def test_has_forbidden_violations_false_when_empty(self):
        r = ChangeDetectorResult()
        assert not r.has_forbidden_violations

    def test_has_forbidden_violations_true(self):
        r = ChangeDetectorResult(forbidden_violations=["src/secret.py"])
        assert r.has_forbidden_violations

    def test_has_sensitive_warnings_false_when_empty(self):
        r = ChangeDetectorResult()
        assert not r.has_sensitive_warnings

    def test_has_sensitive_warnings_true(self):
        r = ChangeDetectorResult(sensitive_warnings=["package-lock.json: npm lockfile"])
        assert r.has_sensitive_warnings


# ---------------------------------------------------------------------------
# _check_sensitive
# ---------------------------------------------------------------------------

class TestCheckSensitive:
    def test_env_file(self):
        warnings = _check_sensitive([".env"])
        assert any(".env" in w for w in warnings)

    def test_env_file_with_extension(self):
        warnings = _check_sensitive([".env.local"])
        assert any(".env.local" in w for w in warnings)

    def test_dotenv_suffix(self):
        warnings = _check_sensitive(["config.env"])
        assert any("config.env" in w for w in warnings)

    def test_pem_cert(self):
        warnings = _check_sensitive(["server.pem"])
        assert any("server.pem" in w for w in warnings)

    def test_key_file(self):
        warnings = _check_sensitive(["private.key"])
        assert any("private.key" in w for w in warnings)

    def test_crt_file(self):
        warnings = _check_sensitive(["ca.crt"])
        assert any("ca.crt" in w for w in warnings)

    def test_ssh_private_key(self):
        warnings = _check_sensitive(["id_rsa"])
        assert any("id_rsa" in w for w in warnings)

    def test_ssh_private_key_pub_not_flagged(self):
        # id_rsa.pub does not match id_rsa or id_rsa.* — verify behaviour
        # (it does match id_rsa.* so it IS flagged as a warning; that's intentional)
        warnings = _check_sensitive(["id_rsa.pub"])
        assert any("id_rsa" in w for w in warnings)

    def test_package_lock(self):
        warnings = _check_sensitive(["package-lock.json"])
        assert any("package-lock.json" in w for w in warnings)

    def test_yarn_lock(self):
        warnings = _check_sensitive(["yarn.lock"])
        assert any("yarn.lock" in w for w in warnings)

    def test_uv_lock(self):
        warnings = _check_sensitive(["uv.lock"])
        assert any("uv.lock" in w for w in warnings)

    def test_cargo_lock(self):
        warnings = _check_sensitive(["Cargo.lock"])
        assert any("Cargo.lock" in w for w in warnings)

    def test_requirements_txt(self):
        warnings = _check_sensitive(["requirements.txt"])
        assert any("requirements.txt" in w for w in warnings)

    def test_requirements_dev_txt(self):
        warnings = _check_sensitive(["requirements-dev.txt"])
        assert any("requirements-dev.txt" in w for w in warnings)

    def test_pyproject_toml(self):
        warnings = _check_sensitive(["pyproject.toml"])
        assert any("pyproject.toml" in w for w in warnings)

    def test_package_json(self):
        warnings = _check_sensitive(["package.json"])
        assert any("package.json" in w for w in warnings)

    def test_migration_file(self):
        warnings = _check_sensitive(["db/migrations/0001_init.sql"])
        assert any("migration" in w for w in warnings)

    def test_migrate_in_name(self):
        warnings = _check_sensitive(["run_migrate.py"])
        assert any("run_migrate.py" in w for w in warnings)

    def test_dockerfile(self):
        warnings = _check_sensitive(["Dockerfile"])
        assert any("Dockerfile" in w for w in warnings)

    def test_dockerfile_variant(self):
        warnings = _check_sensitive(["Dockerfile.prod"])
        assert any("Dockerfile.prod" in w for w in warnings)

    def test_github_workflow(self):
        warnings = _check_sensitive([".github/workflows/ci.yml"])
        assert any(".github" in w for w in warnings)

    def test_terraform_tf(self):
        warnings = _check_sensitive(["infra/main.tf"])
        assert any("main.tf" in w for w in warnings)

    def test_normal_source_file_not_flagged(self):
        warnings = _check_sensitive(["src/app.py"])
        assert warnings == []

    def test_normal_test_file_not_flagged(self):
        warnings = _check_sensitive(["tests/test_app.py"])
        assert warnings == []

    def test_multiple_sensitive_files(self):
        warnings = _check_sensitive([".env", "src/app.py", "yarn.lock"])
        flagged = [w.split(":")[0] for w in warnings]
        assert ".env" in flagged
        assert "yarn.lock" in flagged
        assert "src/app.py" not in flagged

    def test_each_file_flagged_at_most_once(self):
        warnings = _check_sensitive([".env"])
        assert len(warnings) == 1


# ---------------------------------------------------------------------------
# _check_forbidden
# ---------------------------------------------------------------------------

class TestCheckForbidden:
    def test_no_task_returns_empty(self):
        assert _check_forbidden(["src/main.py"], None) == []

    def test_no_forbidden_files_returns_empty(self):
        task = _make_task(forbidden_files=[])
        assert _check_forbidden(["src/main.py"], task) == []

    def test_exact_path_match(self):
        task = _make_task(forbidden_files=["src/secret.py"])
        result = _check_forbidden(["src/secret.py", "src/app.py"], task)
        assert result == ["src/secret.py"]

    def test_glob_pattern_match(self):
        task = _make_task(forbidden_files=["*.lock"])
        result = _check_forbidden(["yarn.lock", "src/app.py"], task)
        assert result == ["yarn.lock"]

    def test_basename_glob_match(self):
        task = _make_task(forbidden_files=["config.yml"])
        result = _check_forbidden(["some/nested/config.yml"], task)
        assert result == ["some/nested/config.yml"]

    def test_directory_glob(self):
        task = _make_task(forbidden_files=["migrations/*"])
        result = _check_forbidden(["migrations/0001_init.sql", "src/app.py"], task)
        assert result == ["migrations/0001_init.sql"]

    def test_file_not_in_forbidden_not_returned(self):
        task = _make_task(forbidden_files=["src/secret.py"])
        result = _check_forbidden(["src/app.py", "src/utils.py"], task)
        assert result == []

    def test_multiple_forbidden_patterns(self):
        task = _make_task(forbidden_files=["*.env", "*.key"])
        result = _check_forbidden([".env", "private.key", "src/app.py"], task)
        assert set(result) == {".env", "private.key"}

    def test_file_matched_once_even_with_multiple_patterns(self):
        task = _make_task(forbidden_files=["*.lock", "yarn.*"])
        result = _check_forbidden(["yarn.lock"], task)
        assert result == ["yarn.lock"]  # not duplicated


# ---------------------------------------------------------------------------
# detect_changes integration (subprocess mocked)
# ---------------------------------------------------------------------------

class TestDetectChanges:
    def test_returns_changed_files(self, tmp_path):
        with patch("subprocess.run", side_effect=_mock_git_run(["src/app.py"])):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=False)
        assert "src/app.py" in result.changed_files

    def test_returns_untracked_files(self, tmp_path):
        with patch(
            "subprocess.run",
            side_effect=_mock_git_run([], untracked_files=["src/new.py"]),
        ):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=False)
        assert result.changed_files == ["src/new.py"]

    def test_deduplicates_tracked_and_untracked_files(self, tmp_path):
        with patch(
            "subprocess.run",
            side_effect=_mock_git_run(["src/app.py"], untracked_files=["src/app.py"]),
        ):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=False)
        assert result.changed_files == ["src/app.py"]

    def test_no_forbidden_violations_without_task(self, tmp_path):
        with patch("subprocess.run", side_effect=_mock_git_run([".env"])):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=False)
        assert result.forbidden_violations == []

    def test_sensitive_warning_detected(self, tmp_path):
        with patch("subprocess.run", side_effect=_mock_git_run([".env"])):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=False)
        assert result.has_sensitive_warnings
        assert any(".env" in w for w in result.sensitive_warnings)

    def test_forbidden_violation_detected_with_task(self, tmp_path):
        task = _make_task(forbidden_files=["migrations/*"])
        with patch("subprocess.run", side_effect=_mock_git_run(["migrations/0001.sql"])):
            result = detect_changes(tmp_path, "p1-t1", task_file=task, save_artifact=False)
        assert result.has_forbidden_violations
        assert "migrations/0001.sql" in result.forbidden_violations

    def test_diff_stat_returned(self, tmp_path):
        with patch("subprocess.run", side_effect=_mock_git_run(["src/app.py"], diff_stat="2 files changed")):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=False)
        assert "2 files changed" in result.diff_stat

    def test_diff_stat_includes_untracked_files(self, tmp_path):
        with patch(
            "subprocess.run",
            side_effect=_mock_git_run([], diff_stat="", untracked_files=["src/new.py"]),
        ):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=False)
        assert "Untracked files:" in result.diff_stat
        assert "src/new.py" in result.diff_stat

    def test_save_artifact_writes_patch_file(self, tmp_path):
        with patch("subprocess.run", side_effect=_mock_git_run(["src/app.py"])):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=True)
        assert result.diff_artifact_path is not None
        assert result.diff_artifact_path.exists()
        assert result.diff_artifact_path.suffix == ".patch"

    def test_save_artifact_includes_untracked_diff(self, tmp_path):
        with patch(
            "subprocess.run",
            side_effect=_mock_git_run(
                [],
                untracked_files=["src/new.py"],
                untracked_diff="diff --git a/src/new.py b/src/new.py\n+hello\n",
            ),
        ):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=True)
        assert result.diff_artifact_path is not None
        assert "src/new.py" in result.diff_artifact_path.read_text(encoding="utf-8")

    def test_save_artifact_redacts_secrets_in_untracked_env(self, tmp_path):
        secret = "sk-ant-api03-AAAABBBBCCCCDDDDEEEEFFFFGGGGHHHH"
        with patch(
            "subprocess.run",
            side_effect=_mock_git_run(
                [],
                untracked_files=[".env"],
                untracked_diff=f"diff --git a/.env b/.env\n+API_KEY={secret}\n",
            ),
        ):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=True)
        assert result.diff_artifact_path is not None
        content = result.diff_artifact_path.read_text(encoding="utf-8")
        assert secret not in content
        assert "[REDACTED]" in content

    def test_save_artifact_false_returns_none_path(self, tmp_path):
        with patch("subprocess.run", side_effect=_mock_git_run(["src/app.py"])):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=False)
        assert result.diff_artifact_path is None

    def test_artifact_stored_under_task_subdir(self, tmp_path):
        with patch("subprocess.run", side_effect=_mock_git_run(["src/app.py"])):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=True)
        assert "p1-t1" in str(result.diff_artifact_path)

    def test_no_changes_returns_empty_list(self, tmp_path):
        with patch("subprocess.run", side_effect=_mock_git_run([])):
            result = detect_changes(tmp_path, "p1-t1", save_artifact=False)
        assert result.changed_files == []
        assert result.forbidden_violations == []
        assert result.sensitive_warnings == []

    def test_git_diff_failure_raises(self, tmp_path):
        def _fail(args, **kwargs):
            m = MagicMock()
            m.returncode = 128
            m.stderr = "not a git repo"
            m.stdout = ""
            return m

        with patch("subprocess.run", side_effect=_fail):
            with pytest.raises(RuntimeError, match="git diff"):
                detect_changes(tmp_path, "p1-t1", save_artifact=False)

    def test_real_git_repo_detects_untracked_sensitive_forbidden_file(self, tmp_path):
        subprocess.run(["git", "init"], cwd=str(tmp_path), check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=str(tmp_path),
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Test"],
            cwd=str(tmp_path),
            check=True,
            capture_output=True,
        )
        (tmp_path / "README.md").write_text("hello", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), check=True, capture_output=True)

        (tmp_path / ".env").write_text("SECRET=value\n", encoding="utf-8")
        task = _make_task(forbidden_files=[".env"])

        result = detect_changes(tmp_path, "p1-t1", task_file=task, save_artifact=True)

        assert result.changed_files == [".env"]
        assert result.forbidden_violations == [".env"]
        assert any(".env" in warning for warning in result.sensitive_warnings)
        assert result.diff_artifact_path is not None
        diff_text = result.diff_artifact_path.read_text(encoding="utf-8")
        assert ".env" in diff_text
        assert "+SECRET=value" in diff_text
