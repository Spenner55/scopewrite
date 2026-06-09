"""Project scaffold creation: directory, template copy, git init, state init."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml

from scopewrite.presets import PRESETS
from scopewrite.state import ProjectProfile, init_project_state
from scopewrite.templates import available_template_ids, render_template


def _slugify(text: str) -> str:
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_]+", "-", slug)
    slug = re.sub(r"-+", "-", slug).strip("-")
    return slug


def _title_case(slug: str) -> str:
    return " ".join(word.capitalize() for word in slug.replace("-", " ").split())


def create_project(
    name: str,
    idea: str,
    stack_id: str,
    auth_mode: str,
    billing_mode: str,
    app_size: str,
    parent_dir: Path,
    target_user: str = "",
    problem: str = "",
    core_workflow: str = "",
) -> Path:
    """
    Create a new ScopeWrite project folder.

    Returns the path to the created project directory.
    Raises ValueError on invalid inputs.
    Raises FileExistsError if the target directory already has content.
    """
    if stack_id not in PRESETS:
        raise ValueError(f"Unknown stack preset: {stack_id!r}. Available: {list(PRESETS)}")

    if stack_id not in available_template_ids():
        raise ValueError(
            f"Stack preset {stack_id!r} exists but has no template files yet. "
            "Only react-express-postgres is available in V1."
        )

    slug = _slugify(name)
    if not slug:
        raise ValueError("App name must contain at least one alphanumeric character.")

    target = parent_dir / slug

    if target.exists():
        contents = list(target.iterdir())
        if contents:
            raise FileExistsError(
                f"Directory already exists and is not empty: {target}\n"
                "Choose a different name or remove the existing directory."
            )

    preset = PRESETS[stack_id]
    context: dict[str, str] = {
        "APP_NAME": slug,
        "APP_TITLE": _title_case(slug),
        "APP_IDEA": idea,
        "STACK_NAME": preset.name,
    }

    parent_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".{slug}-", dir=parent_dir))
    try:
        render_template(stack_id, context, tmp_dir)
        _git_init(tmp_dir)

        profile = ProjectProfile(
            name=slug,
            stack=stack_id,
            auth_mode=auth_mode,
            billing_mode=billing_mode,
            app_size=app_size,
            idea=idea,
            target_user=target_user,
            problem=problem,
            core_workflow=core_workflow,
        )
        init_project_state(tmp_dir, profile)
        _save_intake(tmp_dir, slug, idea, stack_id, auth_mode, billing_mode, app_size,
                     target_user, problem, core_workflow)

        # Remove empty target if it was pre-created, then rename atomically.
        if target.exists():
            target.rmdir()
        tmp_dir.rename(target)
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise

    return target


def _git_init(project_dir: Path) -> None:
    git_dir = project_dir / ".git"
    if git_dir.exists():
        return
    result = subprocess.run(
        ["git", "init"],
        cwd=project_dir,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git init failed: {result.stderr.strip()}")


def _save_intake(
    project_dir: Path,
    name: str,
    idea: str,
    stack_id: str,
    auth_mode: str,
    billing_mode: str,
    app_size: str,
    target_user: str = "",
    problem: str = "",
    core_workflow: str = "",
) -> None:
    state_dir = project_dir / ".scopewrite"
    state_dir.mkdir(exist_ok=True)
    app_data: dict[str, str] = {
        "name": name,
        "idea": idea,
        "stack_preset": stack_id,
        "auth_mode": auth_mode,
        "billing_mode": billing_mode,
        "app_size": app_size,
        "deployment_target": "local_only",
    }
    if target_user:
        app_data["target_user"] = target_user
    if problem:
        app_data["problem"] = problem
    if core_workflow:
        app_data["core_workflow"] = core_workflow
    intake = {"app": app_data}
    with (state_dir / "intake.yml").open("w") as f:
        yaml.dump(intake, f, default_flow_style=False)
