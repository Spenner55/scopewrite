"""sw guide — interactive workflow guide from project creation to commit.

Inspects the project state, explains the next step in the pipeline in
detail, and offers to run the recommended command ([Y/n]) on the user's
behalf. Repeats until the pipeline is complete, a step needs manual work,
or the user declines.
"""

from __future__ import annotations

import sys
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import typer

from scopewrite import console as c
from scopewrite.audit import load_latest_audit
from scopewrite.blueprint import load_intake
from scopewrite.config import ScopeWriteConfig, load_config
from scopewrite.console import console
from scopewrite.db.schema import connect
from scopewrite.planner import is_plan_approved, scoped_plan_for_task
from scopewrite.prompt_gen import load_task_prompt
from scopewrite.state import find_project_root, is_initialized
from scopewrite.tasks import task_file_path

STAGES = ["blueprint", "plan", "tasks", "prompt", "run", "validate", "audit", "commit"]


@dataclass
class GuideStep:
    """One recommended step: what to do, why, and how to run it."""

    key: str
    stage: str
    title: str
    command: str
    detail: list[str] = field(default_factory=list)
    # None means the step needs manual work and cannot be auto-run.
    action: Optional[Callable[[], None]] = None
    # Stop the guide loop after this step runs (e.g. sw new creates a
    # project in a subdirectory the guide can't follow into).
    terminal: bool = False
    # Human approval gate: semi-autonomous mode (sw guide --auto) still asks
    # before running these; everything else runs without confirmation.
    gate: bool = False
    # Task this step operates on, when it is a per-task step.
    task_id: Optional[str] = None


def _rows(root: Path, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
    try:
        conn = connect(root)
        rows = conn.execute(sql, params).fetchall()
        conn.close()
        return rows
    except sqlite3.Error:
        return []


def next_step(root: Path, cfg: ScopeWriteConfig) -> Optional[GuideStep]:
    """Return the next recommended step for the project, or None when done."""
    step = _blueprint_step(root)
    if step is not None:
        return step

    step = _plan_step(root)
    if step is not None:
        return step

    tasks = _rows(
        root, "SELECT task_id, phase_id, title, status, approved FROM tasks ORDER BY id"
    )
    # Plan approval syncs task rows into the DB, but the reviewable YAML
    # files only exist after 'sw task create'.
    missing_files = not tasks or any(
        not task_file_path(root, str(task["task_id"])).exists() for task in tasks
    )
    if missing_files:
        return GuideStep(
            key="task-create",
            stage="tasks",
            title="Create task files from the plan",
            command="sw task create",
            detail=[
                "The approved plan is broken into first-class task YAML files in",
                "[bold].scopewrite/tasks/[/bold]. Each task defines its goal, allowed and",
                "forbidden files, validation commands, risk level, and audit checklist.",
                "Task files are meant to be reviewed — and edited — before execution.",
            ],
            action=lambda: _call_task_create(),
        )

    for task in tasks:
        step = _task_step(root, cfg, task)
        if step is not None:
            return step

    return None


def _blueprint_step(root: Path) -> Optional[GuideStep]:
    # Generated blueprints live on disk; the DB row only records approval.
    bp_dir = root / ".scopewrite" / "blueprints"
    generated = sorted(p.name for p in bp_dir.glob("*.md")) if bp_dir.exists() else []

    if not generated:
        try:
            intake = load_intake(root)
        except ValueError:
            intake = None
        if intake is None:
            return GuideStep(
                key="intake-missing",
                stage="blueprint",
                title="Create intake data for blueprint generation",
                command="(edit .scopewrite/intake.yml)",
                detail=[
                    "Blueprint generation reads [bold].scopewrite/intake.yml[/bold] (the app idea,",
                    "target user, auth/billing modes, and size), which this project doesn't",
                    "have yet — it's normally created by [bold]sw new[/bold] or [bold]sw scaffold[/bold].",
                    "Create it by hand, or start over with [bold]sw new[/bold] to be walked through it.",
                ],
                action=None,
            )
        return GuideStep(
            key="blueprint-generate",
            stage="blueprint",
            title="Generate the project blueprints",
            command="sw blueprint generate",
            detail=[
                "ScopeWrite turns your intake answers into product and technical",
                "blueprint documents in [bold].scopewrite/blueprints/[/bold]. These are the",
                "source of truth the plan is built from. The configured generator is",
                "used by default; override per run with --claude, --codex, or --ollama.",
            ],
            action=lambda: _call_blueprint_generate(),
        )

    approved = {
        str(row["name"])
        for row in _rows(root, "SELECT name FROM blueprints WHERE approved = 1")
    }
    pending = [name for name in generated if name not in approved]
    if pending:
        return GuideStep(
            key="blueprint-approve",
            stage="blueprint",
            title="Review and approve the blueprints",
            command="sw blueprint approve --all",
            detail=[
                "Read the generated blueprints in [bold].scopewrite/blueprints/[/bold] and edit",
                "anything that doesn't match your intent — the plan is generated from",
                "exactly what these files say.",
                f"Pending approval: [bold]{', '.join(pending)}[/bold]",
                "Approve one at a time with [bold]sw blueprint approve <name>[/bold], or all at once.",
            ],
            action=lambda: _call_blueprint_approve(),
            gate=True,
        )
    return None


def _plan_step(root: Path) -> Optional[GuideStep]:
    plan_file = root / ".scopewrite" / "plan.yml"
    if not plan_file.exists():
        return GuideStep(
            key="plan-generate",
            stage="plan",
            title="Generate the implementation plan",
            command="sw plan generate",
            detail=[
                "ScopeWrite reads the approved blueprints and produces a phased",
                "implementation plan in [bold].scopewrite/plan.yml[/bold] — phases, tasks, and",
                "their ordering. Review it on disk before approving.",
                "Tip: [bold]sw plan generate --blueprint <name>[/bold] plans a slice of work from",
                "a single blueprint without touching the main plan.",
            ],
            action=lambda: _call_plan_generate(),
        )

    if not is_plan_approved(root):
        return GuideStep(
            key="plan-approve",
            stage="plan",
            title="Review and approve the plan",
            command="sw plan approve",
            detail=[
                "Open [bold].scopewrite/plan.yml[/bold] and check the phases and tasks. Edit the",
                "file directly if the breakdown isn't right. Approving the plan syncs",
                "it into the state database and unlocks task creation and execution.",
                "Use [bold]sw plan list[/bold] to see the phases and tasks at a glance.",
            ],
            action=lambda: _call_plan_approve(),
            gate=True,
        )
    return None


def _task_step(root: Path, cfg: ScopeWriteConfig, task: sqlite3.Row) -> Optional[GuideStep]:
    task_id = str(task["task_id"])
    title = str(task["title"])
    label = f"[bold]{task_id}[/bold] — {title}"

    if not task["approved"]:
        return GuideStep(
            key=f"task-approve:{task_id}",
            stage="tasks",
            title=f"Review and approve task {task_id}",
            command=f"sw task approve {task_id}",
            detail=[
                f"Next task up: {label}",
                f"Review it with [bold]sw task show {task_id}[/bold] (or edit",
                f"[bold].scopewrite/tasks/{task_id}.yml[/bold] directly) — check the goal, allowed",
                "and forbidden files, and validation commands. Approval unlocks the",
                "task for agent execution.",
                "Tip: [bold]sw task approve --all[/bold] approves every pending task at once.",
            ],
            action=lambda: _call_task_approve(task_id),
            gate=True,
            task_id=task_id,
        )

    phase_id = str(task["phase_id"])
    if load_task_prompt(root, phase_id, task_id) is None:
        # Tasks from a scoped plan need their plan passed through so the
        # prompt is built from the right blueprint context.
        scoped_rel = scoped_plan_for_task(root, task_id)
        plan_arg = str(scoped_rel) if scoped_rel is not None else None
        command = f"sw prompt generate {task_id}"
        if plan_arg:
            command += f" --plan {plan_arg}"
        return GuideStep(
            key=f"prompt-generate:{task_id}",
            stage="prompt",
            title=f"Generate the agent prompt for {task_id}",
            command=command,
            detail=[
                f"Builds the full agent prompt for {label}",
                "from the task YAML plus blueprint and plan context, and writes it",
                "under [bold].scopewrite/prompts/[/bold]. You can read it before running with",
                f"[bold]sw prompt show {task_id}[/bold].",
            ],
            action=lambda: _call_prompt_generate(task_id, plan_arg),
            task_id=task_id,
        )

    if task["status"] != "done":
        adapter = cfg.agent.run_adapter
        detail = [
            f"Executes {label}",
            f"with the [bold]{adapter}[/bold] adapter (permission mode:",
            f"[bold]{cfg.agent.claude_permission_mode}[/bold]). ScopeWrite requires a clean working",
            "tree, shows the prompt for review before launching a real agent, and",
            "records a transcript of the run.",
            "Tip: [bold]--adapter fake[/bold] exercises the whole pipeline offline.",
        ]
        if task["status"] == "failed":
            detail.insert(0, "[warning]The previous run of this task failed — this re-runs it.[/warning]")
        return GuideStep(
            key=f"run:{task_id}",
            stage="run",
            title=f"Run task {task_id} with an agent",
            command=f"sw run task {task_id}",
            detail=detail,
            action=lambda: _call_run_task(cfg, task_id),
            task_id=task_id,
        )

    latest_validation = _rows(
        root,
        "SELECT status FROM validations WHERE task_id = ? ORDER BY id DESC LIMIT 1",
        (task_id,),
    )
    if not latest_validation or latest_validation[0]["status"] != "passed":
        detail = [
            f"Runs the validation command for {label}",
            "(from the task YAML, or validation.cmd in config) and records the",
            f"result. Override the command with [bold]sw validate run {task_id} --cmd \"...\"[/bold].",
        ]
        if latest_validation:
            detail.insert(0, "[warning]The last validation failed — fix the issue, then validate again.[/warning]")
        return GuideStep(
            key=f"validate:{task_id}",
            stage="validate",
            title=f"Validate task {task_id}",
            command=f"sw validate run {task_id}",
            detail=detail,
            action=lambda: _call_validate_run(task_id),
            task_id=task_id,
        )

    audit = load_latest_audit(root, task_id)
    if audit is None or audit.verdict == "fail":
        detail = [
            f"Reviews the work done for {label}:",
            "the diff, the transcript, and the validation result, producing JSON +",
            "Markdown audit artifacts with a verdict. An audit that isn't 'fail' is",
            "required before commit-message, PR-description, and commit steps.",
        ]
        if audit is not None:
            detail.insert(0, "[warning]The latest audit verdict was FAIL — address it, then re-audit.[/warning]")
        return GuideStep(
            key=f"audit:{task_id}",
            stage="audit",
            title=f"Audit task {task_id}",
            command=f"sw audit run {task_id}",
            detail=detail,
            action=lambda: _call_audit_run(task_id),
            task_id=task_id,
        )

    committed = _rows(root, "SELECT 1 FROM commits WHERE task_id = ? LIMIT 1", (task_id,))
    if not committed:
        return GuideStep(
            key=f"commit:{task_id}",
            stage="commit",
            title=f"Commit the changes for {task_id}",
            command=f"sw commit task {task_id}",
            detail=[
                f"Stages and commits the changes for {label}",
                "through the guarded flow: only files matching the task's contract are",
                "staged, forbidden files block the commit, and you confirm the message",
                "before anything is committed.",
                f"Optional first: [bold]sw commit-msg {task_id}[/bold] and [bold]sw pr-desc {task_id}[/bold]",
                "generate commit-message and PR-description artifacts to reuse.",
            ],
            action=lambda: _call_commit_task(task_id),
            task_id=task_id,
        )

    return None


# ---------------------------------------------------------------------------
# Step actions — thin wrappers so command modules are only imported when run.
# ---------------------------------------------------------------------------


def _call_blueprint_generate() -> None:
    from scopewrite.commands.blueprint import cmd_blueprint_generate

    cmd_blueprint_generate()


def _call_blueprint_approve() -> None:
    from scopewrite.commands.blueprint import cmd_blueprint_approve

    cmd_blueprint_approve(name=None, all_blueprints=True)


def _call_plan_generate() -> None:
    from scopewrite.commands.plan import cmd_plan_generate

    cmd_plan_generate()


def _call_plan_approve() -> None:
    from scopewrite.commands.plan import cmd_plan_approve

    cmd_plan_approve(plan=None)


def _call_task_create() -> None:
    from scopewrite.commands.task import cmd_task_create

    cmd_task_create()


def _call_task_approve(task_id: str) -> None:
    from scopewrite.commands.task import cmd_task_approve

    cmd_task_approve(task_id, False)


def _call_prompt_generate(task_id: str, plan: Optional[str] = None) -> None:
    from scopewrite.commands.prompts import cmd_prompts_generate

    cmd_prompts_generate(task_id, plan=plan)


def _call_run_task(cfg: ScopeWriteConfig, task_id: str) -> None:
    from scopewrite.commands.run import cmd_run_task

    cmd_run_task(task_id, cfg.agent.run_adapter, cfg.agent.claude_permission_mode)


def _call_validate_run(task_id: str) -> None:
    from scopewrite.commands.validate import cmd_validate_run

    cmd_validate_run(task_id, None)


def _call_audit_run(task_id: str) -> None:
    from scopewrite.commands.audit import cmd_audit_run

    cmd_audit_run(task_id)


def _call_commit_task(task_id: str) -> None:
    from scopewrite.commands.commit import cmd_commit_task

    cmd_commit_task(task_id, None, False)


# ---------------------------------------------------------------------------
# Display + main loop
# ---------------------------------------------------------------------------


def _print_pipeline(current_stage: str) -> None:
    parts = []
    for stage in STAGES:
        if stage == current_stage:
            parts.append(f"[bold cyan]{stage}[/bold cyan]")
        else:
            parts.append(f"[muted]{stage}[/muted]")
    console.print("  " + " [muted]▸[/muted] ".join(parts))


def _print_step(step: GuideStep) -> None:
    c.heading(f"Next step: {step.title}")
    _print_pipeline(step.stage)
    console.print()
    for line in step.detail:
        console.print(f"  {line}")
    console.print()
    console.print(f"  [prompt]Recommended command:[/prompt] [bold]{step.command}[/bold]")
    console.print()


def _no_project_step() -> Optional[GuideStep]:
    cwd = Path.cwd()
    has_files = any(p.name != ".git" for p in cwd.iterdir())
    if has_files:
        return GuideStep(
            key="init",
            stage="blueprint",
            title="Initialize ScopeWrite in this repo",
            command="sw init",
            detail=[
                "This directory has files but no ScopeWrite state. [bold]sw init[/bold] creates",
                "[bold].scopewrite/[/bold] with safe defaults and initializes git if needed.",
                "Follow up with [bold]sw scan[/bold] to detect the stack and validation commands.",
                "(To create a brand-new app instead, run [bold]sw new[/bold] in an empty directory.)",
            ],
            action=_call_init,
        )
    return GuideStep(
        key="new",
        stage="blueprint",
        title="Create a new ScopeWrite project",
        command="sw new",
        detail=[
            "[bold]sw new[/bold] walks you through naming the app, describing the idea, and",
            "picking a stack, size, auth, and billing mode, then scaffolds the",
            "project with git and ScopeWrite state ready to go.",
            "When it finishes, [bold]cd[/bold] into the new app directory and run [bold]sw guide[/bold] again.",
        ],
        action=_call_new,
        terminal=True,
    )


def _call_init() -> None:
    from scopewrite.commands.init import cmd_init

    cmd_init(name=Path.cwd().name, stack="react-express-postgres")


def _call_new() -> None:
    from scopewrite.commands.new import cmd_new

    cmd_new(idea=None, from_blueprint=None)


def cmd_guide(auto: bool = False) -> None:
    """Detect where the project is in the workflow and guide the next steps.

    With auto=True (sw guide --auto), non-gate steps run without asking;
    only human approval gates (blueprint/plan/task approval) still confirm.
    Steps with their own internal safety prompts (run, commit) keep them.
    """
    interactive = sys.stdin.isatty()
    prev_key: Optional[str] = None

    if auto and interactive:
        c.info("Semi-autonomous mode: steps run automatically; approval gates still ask.")
        console.print()

    while True:
        root = find_project_root(Path.cwd())
        in_project = root is not None and is_initialized(root)

        if not in_project:
            step = _no_project_step()
        else:
            assert root is not None
            cfg = load_config(root)
            step = next_step(root, cfg)

        if step is None:
            c.success("Every task is run, validated, audited, and committed. Pipeline complete!")
            c.muted("  sw history       — review the full task lifecycle ledger")
            c.muted("  sw plan generate — plan more work from your blueprints")
            return

        if step.key == prev_key:
            c.warn(
                f"The step didn't complete — '{step.command}' is still the next step.\n"
                "  Review the output above, fix anything needed, then re-run 'sw guide'."
            )
            return

        _print_step(step)

        if step.action is None:
            c.muted("This step needs manual work. Re-run 'sw guide' when it's done.")
            return

        if not interactive:
            c.muted("Non-interactive session — run the command above manually,")
            c.muted("or re-run 'sw guide' from a terminal to have it run for you.")
            return

        if auto and not step.gate:
            c.muted("Running automatically (semi-autonomous mode).")
        elif not typer.confirm("Run this command now?", default=True):
            c.muted(f"Okay — when you're ready, run: {step.command}")
            c.muted("Then re-run 'sw guide' to pick up where you left off.")
            return

        prev_key = step.key
        console.print()
        c.rule(step.command)
        try:
            step.action()
        except typer.Exit as exc:
            if exc.exit_code not in (0, None):
                console.print()
                c.warn(
                    f"'{step.command}' exited with code {exc.exit_code}.\n"
                    "  Fix the issue above, then re-run 'sw guide' to continue."
                )
                return
        console.print()

        if step.terminal:
            return
