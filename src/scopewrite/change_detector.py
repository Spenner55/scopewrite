"""Audit-grade change detection: changed files, diff artifacts, forbidden/sensitive checks."""

from __future__ import annotations

import fnmatch
import os
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from scopewrite.redaction import redact

if TYPE_CHECKING:
    from scopewrite.tasks import TaskFile

# ---------------------------------------------------------------------------
# Sensitive file patterns — changes to these warrant a warning regardless of
# the task's explicit forbidden_files list.
# ---------------------------------------------------------------------------

# fmt: off
_SENSITIVE_PATTERNS: list[tuple[str, str]] = [
    # Secrets / environment
    (".env",              "environment file (possible secrets)"),
    (".env.*",            "environment file (possible secrets)"),
    ("*.env",             "environment file (possible secrets)"),
    ("*.pem",             "certificate/key file"),
    ("*.key",             "key file"),
    ("*.crt",             "certificate file"),
    ("*.pfx",             "certificate file"),
    ("*.p12",             "certificate file"),
    ("id_rsa",            "SSH private key"),
    ("id_rsa.*",          "SSH private key"),
    ("id_ed25519",        "SSH private key"),
    ("id_ed25519.*",      "SSH private key"),
    ("*.secret",          "secret file"),
    ("secrets.*",         "secret file"),
    # Lockfiles — unexpected changes can indicate supply-chain tampering
    ("package-lock.json", "npm lockfile"),
    ("yarn.lock",         "yarn lockfile"),
    ("pnpm-lock.yaml",    "pnpm lockfile"),
    ("uv.lock",           "uv lockfile"),
    ("poetry.lock",       "poetry lockfile"),
    ("Gemfile.lock",      "Gemfile lockfile"),
    ("Cargo.lock",        "Cargo lockfile"),
    ("composer.lock",     "composer lockfile"),
    # Dependency manifests
    ("requirements*.txt", "Python dependency manifest"),
    ("pyproject.toml",    "Python project manifest"),
    ("setup.py",          "Python setup script"),
    ("setup.cfg",         "Python setup config"),
    ("package.json",      "npm package manifest"),
    ("Cargo.toml",        "Cargo manifest"),
    ("go.mod",            "Go module manifest"),
    ("go.sum",            "Go module checksum"),
    # Database migrations
    ("*migration*",       "database migration file"),
    ("*migrate*",         "database migration file"),
    # CI/CD and infrastructure
    ("Dockerfile",        "Dockerfile"),
    ("Dockerfile.*",      "Dockerfile"),
    ("docker-compose.yml",  "Docker Compose file"),
    ("docker-compose.yaml", "Docker Compose file"),
    (".github/*",         "GitHub Actions / workflow file"),
    (".gitlab-ci.yml",    "GitLab CI file"),
    (".travis.yml",       "Travis CI file"),
    ("Makefile",          "Makefile"),
    ("*.tf",              "Terraform config"),
    ("*.tfvars",          "Terraform variable file"),
]
# fmt: on


@dataclass
class ChangeDetectorResult:
    changed_files: list[str] = field(default_factory=list)
    diff_stat: str = ""
    diff_artifact_path: Optional[Path] = None
    forbidden_violations: list[str] = field(default_factory=list)
    sensitive_warnings: list[str] = field(default_factory=list)

    @property
    def has_forbidden_violations(self) -> bool:
        return bool(self.forbidden_violations)

    @property
    def has_sensitive_warnings(self) -> bool:
        return bool(self.sensitive_warnings)


def detect_changes(
    project_root: Path,
    task_id: str,
    task_file: "Optional[TaskFile]" = None,
    *,
    save_artifact: bool = True,
    base_ref: str = "HEAD",
) -> ChangeDetectorResult:
    """Return a ChangeDetectorResult for uncommitted working-tree changes.

    If task_file is provided its forbidden_files list is checked against the
    changed set. Sensitive file patterns are always checked.

    When save_artifact=True (default) the full diff is written to
    .scopewrite/diffs/<task-id>/<timestamp>.patch and the path is recorded in
    the result.
    """
    changed = _get_changed_files(project_root, base_ref)
    stat = _get_diff_stat(project_root, base_ref)

    artifact_path: Optional[Path] = None
    if save_artifact:
        artifact_path = _save_diff_artifact(project_root, task_id, base_ref)

    forbidden_violations = _check_forbidden(changed, task_file)
    sensitive_warnings = _check_sensitive(changed)

    return ChangeDetectorResult(
        changed_files=changed,
        diff_stat=stat,
        diff_artifact_path=artifact_path,
        forbidden_violations=forbidden_violations,
        sensitive_warnings=sensitive_warnings,
    )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _get_changed_files(project_root: Path, base_ref: str) -> list[str]:
    """Return file paths that differ between base_ref and the working tree."""
    result = subprocess.run(
        ["git", "diff", "--name-only", base_ref],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git diff --name-only failed:\n{result.stderr.strip()}"
        )
    staged = subprocess.run(
        ["git", "diff", "--name-only", "--cached", base_ref],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    unstaged_files = [p for p in result.stdout.splitlines() if p]
    staged_files = [p for p in staged.stdout.splitlines() if p] if staged.returncode == 0 else []
    untracked_files = _get_untracked_files(project_root)
    # Deduplicate while preserving order
    seen: set[str] = set()
    merged: list[str] = []
    for f in staged_files + unstaged_files + untracked_files:
        if f not in seen:
            seen.add(f)
            merged.append(f)
    return merged


def _get_untracked_files(project_root: Path) -> list[str]:
    """Return untracked, non-ignored file paths."""
    result = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git ls-files --others --exclude-standard failed:\n{result.stderr.strip()}"
        )
    return [p for p in result.stdout.splitlines() if p]


def _get_diff_stat(project_root: Path, base_ref: str) -> str:
    result = subprocess.run(
        ["git", "diff", "--stat", base_ref],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git diff --stat failed:\n{result.stderr.strip()}"
        )
    stat_parts: list[str] = []
    if result.stdout.strip():
        stat_parts.append(result.stdout.strip())

    untracked_files = _get_untracked_files(project_root)
    if untracked_files:
        stat_parts.append(
            "Untracked files:\n" + "\n".join(f"  {path}" for path in untracked_files)
        )

    return "\n\n".join(stat_parts) or "(no uncommitted changes)"


def _get_untracked_diff(project_root: Path, untracked_files: list[str]) -> str:
    """Return patch content for untracked files."""
    chunks: list[str] = []
    for path in untracked_files:
        result = subprocess.run(
            ["git", "diff", "--no-index", "--", os.devnull, path],
            cwd=str(project_root),
            capture_output=True,
            text=True,
        )
        if result.returncode not in (0, 1):
            raise RuntimeError(
                f"git diff --no-index failed for {path}:\n{result.stderr.strip()}"
            )
        if result.stdout:
            chunks.append(result.stdout)
        else:
            chunks.append(f"Untracked empty file: {path}\n")

    return "\n".join(chunks)


def _save_diff_artifact(project_root: Path, task_id: str, base_ref: str) -> Path:
    result = subprocess.run(
        ["git", "diff", base_ref],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git diff failed:\n{result.stderr.strip()}"
        )
    diff_content = result.stdout

    # Also include staged changes
    staged = subprocess.run(
        ["git", "diff", "--cached", base_ref],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if staged.returncode == 0 and staged.stdout:
        diff_content = staged.stdout + diff_content

    untracked_files = _get_untracked_files(project_root)
    if untracked_files:
        untracked_diff = _get_untracked_diff(project_root, untracked_files)
        diff_content = diff_content + ("\n" if diff_content else "") + untracked_diff

    artifacts_dir = project_root / ".scopewrite" / "diffs" / task_id
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
    artifact_path = artifacts_dir / f"{ts}.patch"
    artifact_path.write_text(redact(diff_content) or "(no changes)", encoding="utf-8")
    return artifact_path


def _check_forbidden(
    changed_files: list[str],
    task_file: "Optional[TaskFile]",
) -> list[str]:
    """Return changed files that match any forbidden_files pattern in the task."""
    if not task_file or not task_file.forbidden_files:
        return []
    violations: list[str] = []
    for path in changed_files:
        basename = Path(path).name
        for pattern in task_file.forbidden_files:
            if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(basename, pattern):
                violations.append(path)
                break
    return violations


def _check_sensitive(changed_files: list[str]) -> list[str]:
    """Return 'file: reason' strings for changed files matching sensitive patterns."""
    warnings: list[str] = []
    for path in changed_files:
        basename = Path(path).name
        for pattern, reason in _SENSITIVE_PATTERNS:
            if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(basename, pattern):
                warnings.append(f"{path}: {reason}")
                break
    return warnings
