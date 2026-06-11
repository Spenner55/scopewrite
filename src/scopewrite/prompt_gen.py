"""Per-task prompt file generation for agent execution."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Optional

from scopewrite.blueprint import load_intake
from scopewrite.ledger import record as _ledger_record
from scopewrite.planner import PlanPhase, PlanTask, load_approved_blueprints, load_plan
from scopewrite.state import STATE_DIR, load_profile

if TYPE_CHECKING:
    from scopewrite.tasks import TaskFile

PROMPTS_DIR = "prompts"


def prompts_dir(project_root: Path) -> Path:
    return project_root / STATE_DIR / PROMPTS_DIR


def _format_blueprints(blueprints: dict[str, str]) -> str:
    parts: list[str] = []
    for fname, content in sorted(blueprints.items()):
        parts.append(f"### {fname}\n\n{content.strip()}")
    return "\n\n---\n\n".join(parts)


def _format_plan_overview(phases: list[PlanPhase], current_task_id: str) -> str:
    lines: list[str] = []
    for phase in phases:
        lines.append(f"**{phase.id}: {phase.title}**")
        for task in phase.tasks:
            if task.id == current_task_id:
                lines.append(f"  - [{task.id}] **{task.title}**  ← YOU ARE HERE")
            else:
                lines.append(f"  - [{task.id}] {task.title}")
    return "\n".join(lines)


def _get_project_context(project_root: Path) -> tuple[str, str, str]:
    """Return (name, stack, auth_mode) from intake/profile."""
    intake = load_intake(project_root)
    profile = load_profile(project_root)
    name = (intake.name if intake else None) or (profile.name if profile else project_root.name)
    stack = (intake.stack_preset if intake else None) or (profile.stack if profile else "unknown")
    auth_mode = intake.auth_mode if intake else "none"
    return name, stack, auth_mode


def build_task_prompt_from_task_file(
    project_root: Path,
    task_file: "TaskFile",
    phases: list[PlanPhase],
    blueprints: dict[str, str],
) -> str:
    """Build a rich prompt from a first-class TaskFile, including scoped constraints."""
    name, stack, auth_mode = _get_project_context(project_root)

    phase_title = next(
        (p.title for p in phases if p.id == task_file.phase_id),
        task_file.phase_id,
    )
    plan_overview = _format_plan_overview(phases, task_file.id)
    blueprint_section = _format_blueprints(blueprints) if blueprints else "_No blueprints available._"

    goal = task_file.goal or task_file.title

    lines = [
        f"# Task: {task_file.title}",
        "",
        f"**Project:** {name}",
        f"**Stack:** {stack}",
        f"**Auth mode:** {auth_mode}",
        f"**Phase:** {task_file.phase_id} — {phase_title}",
        f"**Task ID:** {task_file.id}",
        f"**Risk Level:** {task_file.risk_level}",
        f"**Suggested Agent:** {task_file.suggested_agent}",
        "",
        "## Goal",
        "",
        goal,
        "",
        "## Implementation Plan Overview",
        "",
        plan_overview,
    ]

    if task_file.allowed_files:
        lines += [
            "",
            "## Allowed Files",
            "",
            "Only modify files in this list (or create new files within these paths):",
            "",
        ]
        for f in task_file.allowed_files:
            lines.append(f"- `{f}`")

    if task_file.forbidden_files:
        lines += [
            "",
            "## Forbidden Files",
            "",
            "Do NOT modify these files under any circumstances:",
            "",
        ]
        for f in task_file.forbidden_files:
            lines.append(f"- `{f}`")

    if task_file.non_goals:
        lines += ["", "## Non-Goals", "", "Do NOT implement any of the following:", ""]
        for ng in task_file.non_goals:
            lines.append(f"- {ng}")

    if task_file.validation_commands:
        lines += [
            "",
            "## Validation Commands",
            "",
            "Run these commands after completing the task to verify correctness:",
            "",
        ]
        for cmd in task_file.validation_commands:
            lines.append(f"- `{cmd}`")

    if task_file.audit_checklist:
        lines += ["", "## Audit Checklist", "", "Before finishing, confirm each item:", ""]
        for item in task_file.audit_checklist:
            lines.append(f"- [ ] {item}")

    lines += [
        "",
        "## Implementation Guidelines",
        "",
        f"- Use the project's tech stack: **{stack}**",
        "- Follow the conventions established in the blueprints below",
        "- If the task involves database changes, update the schema and run migrations",
        "- Write or update tests if the task involves new logic",
        "- Focus only on this task — do not implement work from other tasks or phases",
        "- Keep changes minimal and targeted to what this task describes",
        f"- Suggested commit message: `{task_file.id}: {task_file.title}`",
        "",
        "## Project Blueprints",
        "",
        blueprint_section,
    ]
    return "\n".join(lines)


def build_task_prompt(
    project_root: Path,
    phase: PlanPhase,
    task: PlanTask,
    phases: list[PlanPhase],
    blueprints: dict[str, str],
) -> str:
    """Build a basic prompt from a PlanTask (fallback when no TaskFile exists)."""
    name, stack, auth_mode = _get_project_context(project_root)

    plan_overview = _format_plan_overview(phases, task.id)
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
    _ledger_record(
        project_root,
        "prompt_generated",
        task_id=task_id,
        artifact_path=str(prompt_file.relative_to(project_root)),
    )
    return prompt_file


def load_task_prompt(project_root: Path, phase_id: str, task_id: str) -> Optional[str]:
    prompt_file = prompts_dir(project_root) / phase_id / f"{task_id}.md"
    if not prompt_file.exists():
        return None
    return prompt_file.read_text(encoding="utf-8")


def generate_prompt_for_task_id(
    project_root: Path,
    task_id: str,
    phases: Optional[list[PlanPhase]] = None,
    blueprints: Optional[dict[str, str]] = None,
) -> Path:
    """Generate and save the prompt for a single task by ID. Returns the written path.

    Pass phases/blueprints explicitly to scope prompt context (e.g. to a scoped
    plan and its source blueprint); otherwise the main plan and all approved
    blueprints are used.
    """
    from scopewrite.tasks import load_task

    if phases is None:
        phases = load_plan(project_root)
    if not phases:
        raise RuntimeError("No plan found. Run 'sw plan generate' first.")

    if blueprints is None:
        blueprints = load_approved_blueprints(project_root)
    task_file = load_task(project_root, task_id)

    if task_file is not None:
        content = build_task_prompt_from_task_file(project_root, task_file, phases, blueprints)
        return save_task_prompt(project_root, task_file.phase_id, task_id, content)

    for phase in phases:
        for plan_task in phase.tasks:
            if plan_task.id == task_id:
                content = build_task_prompt(project_root, phase, plan_task, phases, blueprints)
                return save_task_prompt(project_root, phase.id, task_id, content)

    raise ValueError(
        f"Task '{task_id}' not found in plan. "
        "For a scoped-plan task, pass its plan: "
        f"sw prompts generate {task_id} --plan .scopewrite/plans/<name>.yml"
    )


def generate_all_prompts(
    project_root: Path,
    phases: Optional[list[PlanPhase]] = None,
    blueprints: Optional[dict[str, str]] = None,
) -> list[Path]:
    """Generate prompt files for every task in the approved plan.

    Uses first-class TaskFile data when available; falls back to PlanTask title otherwise.
    Returns list of written paths. Pass phases/blueprints explicitly to scope
    generation to a scoped plan and its source blueprint.
    """
    from scopewrite.tasks import load_task

    if phases is None:
        phases = load_plan(project_root)
    if not phases:
        raise RuntimeError("No plan found. Run 'sw plan generate' first.")

    if blueprints is None:
        blueprints = load_approved_blueprints(project_root)

    written: list[Path] = []
    for phase in phases:
        for plan_task in phase.tasks:
            task_file = load_task(project_root, plan_task.id)
            if task_file is not None:
                content = build_task_prompt_from_task_file(project_root, task_file, phases, blueprints)
                path = save_task_prompt(project_root, task_file.phase_id, plan_task.id, content)
            else:
                content = build_task_prompt(project_root, phase, plan_task, phases, blueprints)
                path = save_task_prompt(project_root, phase.id, plan_task.id, content)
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
