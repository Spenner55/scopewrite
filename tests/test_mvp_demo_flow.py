"""Integration test: full safe MVP demo path.

Walks every step of the recommended loop without a real agent, without
Ollama, and without touching git branching:

  sw init → sw scan → sw task create → sw task approve →
  sw prompt generate → sw run (fake) → sw validate →
  sw audit run → sw commit-msg → sw pr-desc

Git-heavy operations inside run_task (branch management and dirty-tree
check) are patched so the test doesn't need a committed working tree.
Everything else – scan, task YAML files, prompts, transcripts, audit
artifacts, commit-message and PR-description artifacts, and the history
ledger – exercises the real code paths.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from scopewrite.cli import app
from scopewrite.git_utils import BranchResult
from scopewrite.planner import PlanPhase, PlanTask, approve_plan, save_plan
from scopewrite.state import STATE_DIR, ProjectProfile, init_project_state

runner = CliRunner()

_TASK_ID = "p1-t1"
_PHASE_ID = "p1"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def fake_global_config(tmp_path, monkeypatch):
    fake_dir = tmp_path / "_global" / ".scopewrite"
    fake_file = fake_dir / "config.yml"
    monkeypatch.setattr("scopewrite.config.GLOBAL_CONFIG_DIR", fake_dir)
    monkeypatch.setattr("scopewrite.config.GLOBAL_CONFIG_FILE", fake_file)
    return fake_dir, fake_file


@pytest.fixture()
def demo_project(tmp_path, fake_global_config):
    """Minimal ScopeWrite project with a real git repo and an approved plan."""
    # Real git repo so that audit's git diff / stat calls succeed.
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    (tmp_path / "README.md").write_text("# demoapp\n")
    subprocess.run(["git", "add", "README.md"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial commit"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )

    profile = ProjectProfile(name="demoapp", stack="react-express-postgres")
    init_project_state(tmp_path, profile)

    phases = [
        PlanPhase(
            id=_PHASE_ID,
            title="Foundation",
            tasks=[PlanTask(id=_TASK_ID, title="Bootstrap the project")],
        )
    ]
    save_plan(tmp_path, phases)
    approve_plan(tmp_path)

    return tmp_path


def _invoke(directory: Path, *args: str):
    """Run a CLI command from *directory*, restoring cwd afterwards."""
    original = os.getcwd()
    os.chdir(directory)
    try:
        return runner.invoke(app, list(args))
    finally:
        os.chdir(original)


# ---------------------------------------------------------------------------
# Full demo path
# ---------------------------------------------------------------------------


class TestSafeDemoPath:
    """Walk every step of the safe MVP loop in a single sequence."""

    def test_full_mvp_loop(self, demo_project):
        root = demo_project

        # -- 1. scan --------------------------------------------------------
        result = _invoke(root, "scan")
        assert result.exit_code == 0, f"sw scan failed:\n{result.output}"
        assert (root / STATE_DIR / "scan-result.yml").exists()

        # -- 2. task create -------------------------------------------------
        result = _invoke(root, "task", "create")
        assert result.exit_code == 0, f"sw task create failed:\n{result.output}"
        task_file = root / STATE_DIR / "tasks" / f"{_TASK_ID}.yml"
        assert task_file.exists(), "task YAML not created"

        # -- 3. task approve ------------------------------------------------
        result = _invoke(root, "task", "approve", _TASK_ID)
        assert result.exit_code == 0, f"sw task approve failed:\n{result.output}"

        # -- 4. prompt generate ---------------------------------------------
        result = _invoke(root, "prompt", "generate", _TASK_ID)
        assert result.exit_code == 0, f"sw prompt generate failed:\n{result.output}"
        prompt_dir = root / STATE_DIR / "prompts" / _PHASE_ID
        assert prompt_dir.exists() and any(prompt_dir.glob(f"*{_TASK_ID}*")), \
            "prompt file not written"

        # -- 5. run task (fake adapter) -------------------------------------
        with (
            patch(
                "scopewrite.runner.ensure_phase_branch",
                return_value=BranchResult(
                    success=True,
                    branch_name=f"feature/{_PHASE_ID}-foundation",
                    reused=True,
                ),
            ),
            patch("scopewrite.runner.is_working_tree_clean", return_value=True),
        ):
            result = _invoke(root, "run", "task", _TASK_ID, "--adapter", "fake")
        assert result.exit_code == 0, f"sw run task fake failed:\n{result.output}"
        transcript_dir = root / STATE_DIR / "transcripts" / _TASK_ID
        assert transcript_dir.exists() and any(transcript_dir.glob("*.txt")), \
            "transcript file not written"

        # -- 6. validate ----------------------------------------------------
        result = _invoke(root, "validate", "run", _TASK_ID, "--cmd", "python3 --version")
        assert result.exit_code == 0, f"sw validate run failed:\n{result.output}"

        # -- 7. audit run ---------------------------------------------------
        result = _invoke(root, "audit", "run", _TASK_ID)
        assert result.exit_code == 0, f"sw audit run failed:\n{result.output}"
        audit_dir = root / STATE_DIR / "audits" / _TASK_ID
        assert audit_dir.exists() and any(audit_dir.glob("*.json")), \
            "audit JSON artifact not written"
        assert any(audit_dir.glob("*.md")), "audit Markdown artifact not written"

        # -- 8. commit-msg --------------------------------------------------
        result = _invoke(root, "commit-msg", _TASK_ID)
        assert result.exit_code == 0, f"sw commit-msg failed:\n{result.output}"
        commit_msg_file = root / STATE_DIR / "commit-messages" / f"{_TASK_ID}.txt"
        assert commit_msg_file.exists(), "commit-message artifact not written"
        assert commit_msg_file.read_text().strip(), "commit-message file is empty"

        # -- 9. pr-desc -----------------------------------------------------
        result = _invoke(root, "pr-desc", _TASK_ID)
        assert result.exit_code == 0, f"sw pr-desc failed:\n{result.output}"
        pr_desc_file = root / STATE_DIR / "pr-descriptions" / f"{_TASK_ID}.md"
        assert pr_desc_file.exists(), "PR description artifact not written"
        assert pr_desc_file.read_text().strip(), "PR description file is empty"

        # -- 10. history ledger ---------------------------------------------
        history = root / STATE_DIR / "history.jsonl"
        assert history.exists(), "history.jsonl not created"
        events = history.read_text().splitlines()
        assert len(events) >= 1, "history.jsonl is empty"
