"""Per-task prompt file generation for agent execution."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from scopewrite.blueprint import load_intake
from scopewrite.planner import PlanPhase, PlanTask, load_approved_blueprints, load_plan
from scopewrite.state import STATE_DIR, load_profile

PROMPTS_DIR = "prompts"


def prompts_dir(project_root: Path) -> Path:
    return project_root / STATE_DIR / PROMPTS_DIR


def _format_blueprints(blueprints: dict[str, str]) -> str:
    parts: list[str] = []
    for fname, content in sorted(blueprints.items()):
        parts.append(f"### {fname}\n\n{content.strip()}")
    return "\n\n---\n\n".join(parts)


def _format_plan_overview(phases: list[PlanPhase], current_phase_id: str, current_task_id: str) -> str:
    lines: list[str] = []
    for phase in phases:
        lines.append(f"**{phase.id}: {phase.title}**")
        for task in phase.tasks:
            if task.id == current_task_id:
                lines.append(f"  - [{task.id}] **{task.title}**  ← YOU ARE HERE")
            else:
                lines.append(f"  - [{task.id}] {task.title}")
    return "\n".join(lines)


def build_task_prompt(
    project_root: Path,
    phase: PlanPhase,
    task: PlanTask,
    phases: list[PlanPhase],
    blueprints: dict[str, str],
) -> str:
    intake = load_intake(project_root)
    profile = load_profile(project_root)

    name = (intake.name if intake else None) or (profile.name if profile else project_root.name)
    stack = (intake.stack_preset if intake else None) or (profile.stack if profile else "unknown")
    auth_mode = intake.auth_mode if intake else "none"

    plan_overview = _format_plan_overview(phases, phase.id, task.id)
    blueprint_section = _format_blueprints(blueprints) if blueprints else "_No blueprints available._"

    lines = [
        f"# Task: {task.title}",
        "",
        f"**Project:** {name}",
        f"**Stack:** {stack}",
        f"**Auth mode:** {auth_mode}",
        f"**Phase:** {phase.id} — {phase.title}",
        f"**Task ID:** {task.id}",
        "",
        "## Implementation Plan Overview",
        "",
        plan_overview,
        "",
        "## Your Task",
        "",
        f"Implement: **{task.title}**",
        "",
        "Focus only on this task. Do not implement work from other tasks or phases.",
        "Keep changes minimal and targeted to what this task describes.",
        "",
        "## Implementation Guidelines",
        "",
        f"- Use the project's tech stack: **{stack}**",
        "- Follow the conventions established in the blueprints below",
        "- If the task involves database changes, update the schema and run migrations",
        "- Write or update tests if the task involves new logic",
        f"- Suggested commit message: `{task.id}: {task.title}`",
        "",
        "## Project Blueprints",
        "",
        blueprint_section,
    ]
    return "\n".join(lines)


def save_task_prompt(project_root: Path, phase_id: str, task_id: str, content: str) -> Path:
    out_dir = prompts_dir(project_root) / phase_id
    out_dir.mkdir(parents=True, exist_ok=True)
    prompt_file = out_dir / f"{task_id}.md"
    prompt_file.write_text(content, encoding="utf-8")
    return prompt_file


def load_task_prompt(project_root: Path, phase_id: str, task_id: str) -> Optional[str]:
    prompt_file = prompts_dir(project_root) / phase_id / f"{task_id}.md"
    if not prompt_file.exists():
        return None
    return prompt_file.read_text(encoding="utf-8")


def generate_all_prompts(project_root: Path) -> list[Path]:
    """Generate prompt files for every task in the approved plan. Returns list of written paths."""
    phases = load_plan(project_root)
    if not phases:
        raise RuntimeError("No plan found. Run 'sw plan generate' first.")

    blueprints = load_approved_blueprints(project_root)

    written: list[Path] = []
    for phase in phases:
        for task in phase.tasks:
            content = build_task_prompt(project_root, phase, task, phases, blueprints)
            path = save_task_prompt(project_root, phase.id, task.id, content)
            written.append(path)
    return written


def list_generated_prompts(project_root: Path) -> list[tuple[str, str, Path]]:
    """Return [(phase_id, task_id, path)] for all existing prompt files, sorted."""
    base = prompts_dir(project_root)
    if not base.exists():
        return []
    results: list[tuple[str, str, Path]] = []
    for phase_dir in sorted(base.iterdir()):
        if not phase_dir.is_dir():
            continue
        for prompt_file in sorted(phase_dir.glob("*.md")):
            results.append((phase_dir.name, prompt_file.stem, prompt_file))
    return results
