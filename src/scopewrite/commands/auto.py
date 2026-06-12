"""sw auto — fully autonomous pipeline loop with completion judgment.

Drives the same step pipeline as sw guide, but with every approval gate
auto-accepted. When the pipeline has no steps left, a completion judge (AI
model, acceptance-criteria commands, or plain pipeline completion) decides
whether the project is done; if not, the gaps are turned into a follow-up
blueprint and scoped plan, and the loop runs another iteration.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, Optional

import typer

from scopewrite import console as c
from scopewrite.commands._helpers import require_project_root
from scopewrite.commands.guide import GuideStep, next_step
from scopewrite.config import AutoConfig, ScopeWriteConfig, load_config
from scopewrite.console import console
from scopewrite.judge import (
    CompletionVerdict,
    build_iteration_blueprint,
    judge_completion_ai,
    run_acceptance_criteria,
    save_judge_report,
)
from scopewrite.planner import blueprint_slug, scoped_plan_path

JUDGE_MODES = ("ai", "criteria", "none")


def cmd_auto(
    adapter: Optional[str] = None,
    judge: Optional[str] = None,
    acceptance_cmds: Optional[list[str]] = None,
    max_iterations: Optional[int] = None,
    yes: bool = False,
    allow_dirty: bool = False,
) -> None:
    """Run the whole workflow autonomously until the project is judged complete."""
    project_root = require_project_root()
    cfg = load_config(project_root)

    # CLI overrides on top of the auto config section.
    overrides: dict[str, object] = {}
    if judge is not None:
        if judge not in JUDGE_MODES:
            c.error(f"Unknown judge '{judge}'. Available: {', '.join(JUDGE_MODES)}")
            raise typer.Exit(1)
        overrides["completion_judge"] = judge
    if acceptance_cmds:
        overrides["acceptance_cmds"] = list(acceptance_cmds)
        # Passing criteria on the command line implies judging by them.
        if judge is None:
            overrides["completion_judge"] = "criteria"
    if max_iterations is not None:
        overrides["max_iterations"] = max_iterations
    auto_cfg = cfg.auto.model_copy(update=overrides) if overrides else cfg.auto

    if auto_cfg.completion_judge == "criteria" and not auto_cfg.acceptance_cmds:
        c.error(
            "Completion judge is 'criteria' but no acceptance commands are configured.\n"
            "Set auto.acceptance_cmds in .scopewrite/config.yml or pass --acceptance-cmd."
        )
        raise typer.Exit(1)

    run_adapter = adapter or cfg.agent.run_adapter

    _print_banner(cfg, auto_cfg, run_adapter)
    if not yes:
        if not sys.stdin.isatty():
            c.error(
                "Non-interactive session — pass --yes to acknowledge that sw auto "
                "bypasses every approval gate."
            )
            raise typer.Exit(1)
        if not typer.confirm("Run the full pipeline autonomously?", default=False):
            c.muted("Aborted — nothing was run.")
            raise typer.Exit(0)

    for iteration in range(1, auto_cfg.max_iterations + 1):
        c.rule(f"Autonomous iteration {iteration}/{auto_cfg.max_iterations}")
        console.print()

        _drive_pipeline(
            project_root,
            cfg,
            run_adapter,
            max_step_attempts=auto_cfg.max_step_attempts,
            allow_dirty=allow_dirty,
        )

        verdict = _judge_completion(project_root, cfg, auto_cfg)
        report = save_judge_report(project_root, verdict, iteration)
        c.muted(f"Judge report: {report.relative_to(project_root)}")
        console.print()

        if verdict.complete:
            c.success(f"Project judged COMPLETE by the {verdict.source} judge.")
            if verdict.summary:
                c.muted(f"  {verdict.summary}")
            return

        c.warn(f"Project judged INCOMPLETE by the {verdict.source} judge.")
        if verdict.summary:
            c.muted(f"  {verdict.summary}")
        for gap in verdict.gaps:
            c.muted(f"  - {gap}")
        console.print()

        if iteration == auto_cfg.max_iterations:
            c.error(
                f"Reached auto.max_iterations ({auto_cfg.max_iterations}) without a "
                "COMPLETE verdict. Review the judge report and continue manually "
                "(sw guide) or re-run sw auto."
            )
            raise typer.Exit(1)

        _plan_next_iteration(project_root, verdict)


def _print_banner(cfg: ScopeWriteConfig, auto_cfg: AutoConfig, run_adapter: str) -> None:
    c.rule("sw auto — fully autonomous mode")
    console.print()
    c.warn(
        "This bypasses every approval gate: blueprints, plans, and tasks are\n"
        "  approved automatically, agent prompts run without review, and commits\n"
        "  are made without confirmation."
    )
    console.print()
    console.print(f"  [dim]Run adapter:[/dim] {run_adapter}")
    console.print(f"  [dim]Completion judge:[/dim] {auto_cfg.completion_judge}")
    if auto_cfg.completion_judge == "ai":
        generator = auto_cfg.judge_generator or cfg.agent.blueprint_generator
        console.print(f"  [dim]Judge generator:[/dim] {generator}")
    elif auto_cfg.completion_judge == "criteria":
        for cmd in auto_cfg.acceptance_cmds:
            console.print(f"  [dim]Acceptance:[/dim] {cmd}")
    console.print(f"  [dim]Max iterations:[/dim] {auto_cfg.max_iterations}")
    console.print()


def _drive_pipeline(
    project_root: Path,
    cfg: ScopeWriteConfig,
    adapter: str,
    *,
    max_step_attempts: int,
    allow_dirty: bool,
) -> None:
    """Run pipeline steps until none remain. Aborts when a step stops advancing."""
    attempts: dict[str, int] = {}

    while True:
        step = next_step(project_root, cfg)
        if step is None:
            c.success("Pipeline complete — every task is run, validated, audited, and committed.")
            console.print()
            return

        attempts[step.key] = attempts.get(step.key, 0) + 1
        if attempts[step.key] > max_step_attempts:
            c.error(
                f"Step '{step.command}' did not advance after {max_step_attempts} "
                "attempt(s). Fix the issue (see output above), then re-run sw auto "
                "or continue with sw guide."
            )
            raise typer.Exit(1)

        action = _auto_action(cfg, step, adapter, allow_dirty) or step.action
        if action is None:
            c.error(
                f"Step '{step.title}' needs manual work and cannot run autonomously.\n"
                f"  Recommended: {step.command}"
            )
            raise typer.Exit(1)

        c.rule(step.command)
        try:
            action()
        except typer.Exit as exc:
            if exc.exit_code not in (0, None):
                c.warn(
                    f"'{step.command}' exited with code {exc.exit_code} "
                    f"(attempt {attempts[step.key]}/{max_step_attempts})."
                )
        console.print()


def _auto_action(
    cfg: ScopeWriteConfig, step: GuideStep, adapter: str, allow_dirty: bool
) -> Optional[Callable[[], None]]:
    """Full-auto override for steps whose guide action would stop for input."""
    if step.stage == "run" and step.task_id:
        from scopewrite.commands.run import cmd_run_task

        task_id = step.task_id
        return lambda: cmd_run_task(
            task_id,
            adapter,
            cfg.agent.claude_permission_mode,
            allow_dirty=allow_dirty,
            assume_yes=True,
        )
    if step.stage == "commit" and step.task_id:
        from scopewrite.commands.commit import cmd_commit_task

        task_id = step.task_id
        return lambda: cmd_commit_task(task_id, None, True)
    return None


def _judge_completion(
    project_root: Path, cfg: ScopeWriteConfig, auto_cfg: AutoConfig
) -> CompletionVerdict:
    mode = auto_cfg.completion_judge
    if mode == "none":
        return CompletionVerdict(
            complete=True,
            source="pipeline",
            summary="Every planned task is committed; no completion judge configured.",
        )

    if mode == "criteria":
        c.info("Judging completion against acceptance criteria…")
        results = run_acceptance_criteria(
            project_root,
            auto_cfg.acceptance_cmds,
            timeout_seconds=auto_cfg.acceptance_timeout_seconds,
        )
        failed = [r for r in results if not r.passed]
        for result in results:
            if result.blocked:
                mark = "[red]BLOCKED[/red]"
                console.print(f"  {mark}  {result.cmd}  [dim]({result.policy_reason})[/dim]")
            else:
                mark = "[green]PASS[/green]" if result.passed else "[red]FAIL[/red]"
                console.print(f"  {mark}  {result.cmd}")
        console.print()
        return CompletionVerdict(
            complete=not failed,
            source="criteria",
            summary=f"{len(results) - len(failed)}/{len(results)} acceptance criteria passed.",
            gaps=[
                (
                    f"Acceptance command blocked by permission policy "
                    f"({r.policy_reason}); remove or fix it in auto.acceptance_cmds: {r.cmd}"
                    if r.blocked
                    else f"Make acceptance criterion pass: {r.cmd}"
                )
                for r in failed
            ],
            criteria=results,
        )

    c.info("Asking the AI judge whether the project is complete…")
    try:
        return judge_completion_ai(project_root, cfg)
    except RuntimeError as exc:
        c.error(
            f"AI completion judge failed: {exc}\n"
            "Fix the generator, or re-run with --judge criteria/none."
        )
        raise typer.Exit(1) from exc


def _plan_next_iteration(project_root: Path, verdict: CompletionVerdict) -> None:
    """Turn the judge's gaps into an approved scoped plan with task files."""
    from scopewrite.commands.blueprint import cmd_blueprint_approve
    from scopewrite.commands.plan import cmd_plan_approve, cmd_plan_generate
    from scopewrite.commands.task import cmd_task_create

    if not verdict.gaps:
        c.error(
            "The judge returned INCOMPLETE but listed no gaps — nothing to plan.\n"
            "Review the judge report and continue manually."
        )
        raise typer.Exit(1)

    c.rule("Planning follow-up iteration")
    console.print()

    filename = build_iteration_blueprint(project_root, verdict)
    c.success(f"Gap blueprint written: .scopewrite/blueprints/{filename}")
    cmd_blueprint_approve(name=filename, all_blueprints=False)

    cmd_plan_generate(blueprint=filename)
    plan_rel = scoped_plan_path(project_root, blueprint_slug(filename)).relative_to(project_root)
    cmd_plan_approve(plan=str(plan_rel))
    cmd_task_create(plan=str(plan_rel))
    console.print()
