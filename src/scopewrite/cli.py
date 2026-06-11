"""ScopeWrite CLI entry point."""

from __future__ import annotations

import typer

from scopewrite.commands.audit import cmd_audit_run, cmd_audit_show
from scopewrite.commands.auto import cmd_auto
from scopewrite.commands.blueprint import (
    cmd_blueprint_approve,
    cmd_blueprint_generate,
    cmd_blueprint_list,
)
from scopewrite.commands.commit import cmd_commit_list, cmd_commit_task
from scopewrite.commands.commit_msg import cmd_commit_msg
from scopewrite.commands.history import cmd_history
from scopewrite.commands.pr_desc import cmd_pr_desc
from scopewrite.commands.doctor import cmd_doctor
from scopewrite.commands.guide import cmd_guide
from scopewrite.commands.init import cmd_init
from scopewrite.commands.scan import cmd_scan
from scopewrite.commands.new import cmd_new
from scopewrite.commands.plan import cmd_plan_approve, cmd_plan_generate, cmd_plan_list
from scopewrite.commands.prompts import cmd_prompts_generate, cmd_prompts_list, cmd_prompts_show
from scopewrite.commands.run import cmd_run_list, cmd_run_next, cmd_run_task
from scopewrite.commands.scaffold import cmd_scaffold
from scopewrite.commands.status import cmd_status
from scopewrite.commands.task import cmd_task_approve, cmd_task_create, cmd_task_list, cmd_task_show
from scopewrite.commands.templates import cmd_templates_list, cmd_templates_show
from scopewrite.commands.validate import cmd_validate_list, cmd_validate_run
from scopewrite.config import ensure_global_config, load_config
from scopewrite.defaults import RUN_ADAPTER

app = typer.Typer(
    name="sw",
    help="ScopeWrite — local-first AI development foreman for SaaS demo apps.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

templates_app = typer.Typer(
    help="Browse and inspect available stack presets.",
    no_args_is_help=True,
)
app.add_typer(templates_app, name="templates")

blueprint_app = typer.Typer(
    help="Generate, list, and approve project blueprints.",
    no_args_is_help=True,
)
app.add_typer(blueprint_app, name="blueprint")

plan_app = typer.Typer(
    help="Generate and approve the implementation plan.",
    no_args_is_help=True,
)
app.add_typer(plan_app, name="plan")

prompts_app = typer.Typer(
    help="Generate and inspect per-task prompt files.",
    no_args_is_help=True,
)
app.add_typer(prompts_app, name="prompts")

prompt_app = typer.Typer(
    help="Generate and inspect per-task prompt files.",
    no_args_is_help=True,
)
app.add_typer(prompt_app, name="prompt")

run_app = typer.Typer(
    help="Execute tasks using agent adapters (Claude Code, etc.).",
    no_args_is_help=True,
)
app.add_typer(run_app, name="run")

validate_app = typer.Typer(
    help="Run validation commands and view results.",
    no_args_is_help=True,
)
app.add_typer(validate_app, name="validate")

task_app = typer.Typer(
    help="Create, inspect, and approve first-class task YAML files.",
    no_args_is_help=True,
)
app.add_typer(task_app, name="task")

audit_app = typer.Typer(
    help="Generate and view audit artifacts with verdicts.",
    no_args_is_help=True,
)
app.add_typer(audit_app, name="audit")

commit_app = typer.Typer(
    help="Commit task changes to git with an approval gate.",
    no_args_is_help=True,
)
app.add_typer(commit_app, name="commit")


@app.callback()
def _setup() -> None:
    ensure_global_config()


@app.command("init")
def init(
    name: str = typer.Option(None, "--name", "-n", help="Project name"),
    stack: str = typer.Option("react-express-postgres", "--stack", "-s", help="Stack preset ID"),
) -> None:
    """Initialize ScopeWrite in an existing repo."""
    cmd_init(name=name, stack=stack)


@app.command("new")
def new(
    idea: str = typer.Option(None, "--idea", help="One-line SaaS app idea"),
    from_blueprint: str = typer.Option(None, "--from-blueprint", help="Path to master blueprint"),
) -> None:
    """Start a guided new SaaS app creation flow."""
    from pathlib import Path

    bp = Path(from_blueprint) if from_blueprint else None
    cmd_new(idea=idea, from_blueprint=bp)


@app.command("scaffold")
def scaffold(
    name: str = typer.Option(None, "--name", "-n", help="App name"),
    stack: str = typer.Option(None, "--stack", "-s", help="Stack preset ID"),
) -> None:
    """Create a new project from a stack preset (quick, no guided flow)."""
    cmd_scaffold(name=name, stack_id=stack)


@app.command("scan")
def scan() -> None:
    """Scan the repo to detect stack, languages, and infer validation commands."""
    cmd_scan()


@app.command("doctor")
def doctor(
    fix: bool = typer.Option(
        False, "--fix", help="Repair stale 'running' runs (mark failed, reset tasks to planned)."
    ),
) -> None:
    """Check environment for required tools and report DB health."""
    cmd_doctor(fix=fix)


@app.command("status")
def status() -> None:
    """Show current project state."""
    cmd_status()


@app.command("guide")
def guide(
    auto: bool = typer.Option(
        False,
        "--auto",
        help="Semi-autonomous: run steps without asking, pausing only at "
        "approval gates (blueprint/plan/task approval, prompt review, commit).",
    ),
) -> None:
    """Walk the workflow step by step: explain the next step and offer to run it."""
    cmd_guide(auto=auto)


@app.command("auto")
def auto(
    adapter: str = typer.Option(
        None, "--adapter", "-a", help="Agent adapter for task runs (default: agent.run_adapter)"
    ),
    judge: str = typer.Option(
        None,
        "--judge",
        help="Completion judge: ai (model reads blueprints + task state), "
        "criteria (acceptance commands must pass), or none "
        "(default: auto.completion_judge)",
    ),
    acceptance_cmd: list[str] = typer.Option(
        None,
        "--acceptance-cmd",
        "-c",
        help="Acceptance criteria command (repeatable); implies --judge criteria",
    ),
    max_iterations: int = typer.Option(
        None,
        "--max-iterations",
        "-n",
        help="Max plan → run → judge cycles (default: auto.max_iterations)",
    ),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Skip the confirmation that approval gates are bypassed"
    ),
    allow_dirty: bool = typer.Option(
        False, "--allow-dirty", help="Skip the clean working tree check on task runs."
    ),
) -> None:
    """Run the whole workflow autonomously until the project is judged complete."""
    cmd_auto(
        adapter=adapter,
        judge=judge,
        acceptance_cmds=acceptance_cmd,
        max_iterations=max_iterations,
        yes=yes,
        allow_dirty=allow_dirty,
    )


@blueprint_app.command("generate")
def blueprint_generate(
    use_claude: bool = typer.Option(False, "--claude", help="Use Anthropic API generator"),
    use_codex: bool = typer.Option(False, "--codex", help="Use OpenAI Codex generator"),
    use_ollama: bool = typer.Option(False, "--ollama", help="Use local Ollama generator"),
    codex_model: str | None = typer.Option(
        None,
        "--codex-model",
        help="Override the Codex model for blueprint generation",
    ),
    codex_reasoning_effort: str | None = typer.Option(
        None,
        "--codex-reasoning-effort",
        help="Override Codex reasoning effort: minimal, low, medium, high, xhigh",
    ),
) -> None:
    """Generate all blueprint documents using the configured generator."""
    flags = [use_claude, use_codex, use_ollama]
    if sum(flags) > 1:
        typer.echo("Error: only one of --claude, --codex, --ollama may be specified at a time.", err=True)
        raise typer.Exit(1)

    generator: str | None = None
    if use_claude:
        generator = "anthropic"
    elif use_codex:
        generator = "codex"
    elif use_ollama:
        generator = "ollama"

    cmd_blueprint_generate(
        generator=generator,
        codex_model=codex_model,
        codex_reasoning_effort=codex_reasoning_effort,
    )


@blueprint_app.command("list")
def blueprint_list() -> None:
    """List blueprints and their approval status."""
    cmd_blueprint_list()


@blueprint_app.command("approve")
def blueprint_approve(
    name: str = typer.Argument(None, help="Blueprint filename to approve (e.g. product.md)"),
    all_blueprints: bool = typer.Option(False, "--all", "-a", help="Approve all generated blueprints"),
) -> None:
    """Approve one or all blueprints."""
    cmd_blueprint_approve(name=name, all_blueprints=all_blueprints)


@plan_app.command("generate")
def plan_generate(
    use_claude: bool = typer.Option(False, "--claude", help="Use Anthropic API generator"),
    use_codex: bool = typer.Option(False, "--codex", help="Use OpenAI Codex generator"),
    use_ollama: bool = typer.Option(False, "--ollama", help="Use local Ollama generator"),
    blueprint: str = typer.Option(
        None,
        "--blueprint",
        "-b",
        help="Generate a scoped plan from a single blueprint (e.g. product.md). "
        "Written to .scopewrite/plans/<slug>.yml; plan.yml is left untouched.",
    ),
) -> None:
    """Generate an implementation plan from approved blueprints."""
    flags = [use_claude, use_codex, use_ollama]
    if sum(flags) > 1:
        typer.echo("Error: only one of --claude, --codex, --ollama may be specified at a time.", err=True)
        raise typer.Exit(1)

    generator: str | None = None
    if use_claude:
        generator = "anthropic"
    elif use_codex:
        generator = "codex"
    elif use_ollama:
        generator = "ollama"

    cmd_plan_generate(generator=generator, blueprint=blueprint)


@plan_app.command("list")
def plan_list() -> None:
    """List phases and tasks with their status."""
    cmd_plan_list()


@plan_app.command("approve")
def plan_approve(
    plan: str = typer.Option(
        None,
        "--plan",
        help="Approve a scoped plan instead (e.g. .scopewrite/plans/product.yml)",
    ),
) -> None:
    """Approve the plan (or a scoped plan) to unlock agent execution."""
    cmd_plan_approve(plan=plan)


@task_app.command("create")
def task_create(
    task_id: str = typer.Argument(None, help="Single task ID to create (e.g. p1-t1). Omit to create all."),
    plan: str = typer.Option(
        None,
        "--plan",
        help="Create tasks from a scoped plan (e.g. .scopewrite/plans/product.yml)",
    ),
) -> None:
    """Create task YAML files from the approved plan (or a scoped plan)."""
    cmd_task_create(task_id, plan=plan)


@task_app.command("list")
def task_list() -> None:
    """List all task YAML files and their approval status."""
    cmd_task_list()


@task_app.command("show")
def task_show(
    task_id: str = typer.Argument(..., help="Task ID to display (e.g. p1-t1)"),
) -> None:
    """Print the full task YAML for a specific task."""
    cmd_task_show(task_id)


@task_app.command("approve")
def task_approve(
    task_id: str = typer.Argument(None, help="Task ID to approve (e.g. p1-t1)"),
    all_tasks: bool = typer.Option(
        False, "--all", help="Approve all pending tasks at once."
    ),
) -> None:
    """Approve a task (or all tasks with --all) to unlock it for agent execution."""
    cmd_task_approve(task_id, all_tasks)


@prompts_app.command("generate")
def prompts_generate(
    task_id: str = typer.Argument(None, help="Task ID to generate (omit for all)"),
    plan: str = typer.Option(
        None,
        "--plan",
        help="Generate prompts from a scoped plan, using only its source blueprint",
    ),
) -> None:
    """Generate per-task prompt files from task YAML (or plan fallback)."""
    cmd_prompts_generate(task_id, plan=plan)


@prompts_app.command("list")
def prompts_list() -> None:
    """List all generated task prompt files."""
    cmd_prompts_list()


@prompts_app.command("show")
def prompts_show(
    task_id: str = typer.Argument(..., help="Task ID to display (e.g. p1-t2)"),
) -> None:
    """Print the prompt for a specific task."""
    cmd_prompts_show(task_id)


@prompt_app.command("generate")
def prompt_generate(
    task_id: str = typer.Argument(None, help="Task ID to generate (omit for all)"),
    plan: str = typer.Option(
        None,
        "--plan",
        help="Generate prompts from a scoped plan, using only its source blueprint",
    ),
) -> None:
    """Generate per-task prompt files from task YAML (or plan fallback)."""
    cmd_prompts_generate(task_id, plan=plan)


@prompt_app.command("list")
def prompt_list() -> None:
    """List all generated task prompt files."""
    cmd_prompts_list()


@prompt_app.command("show")
def prompt_show(
    task_id: str = typer.Argument(..., help="Task ID to display (e.g. p1-t2)"),
) -> None:
    """Print the prompt for a specific task."""
    cmd_prompts_show(task_id)


@run_app.command("task")
def run_task_cmd(
    task_id: str = typer.Argument(..., help="Task ID to run (e.g. p1-t1)"),
    adapter: str = typer.Option(RUN_ADAPTER, "--adapter", "-a", help="Agent adapter to use"),
    permission_mode: str = typer.Option(
        None,
        "--permission-mode",
        help="Claude permission mode: default | plan | acceptEdits | bypassPermissions",
    ),
    allow_dirty: bool = typer.Option(
        False,
        "--allow-dirty",
        help="Skip the clean working tree check (shows a warning).",
    ),
    route: bool = typer.Option(
        None,
        "--route/--no-route",
        help="Classify task difficulty with Ollama and route to the matching "
        "model tier (overrides router.enabled from config).",
    ),
) -> None:
    """Execute a specific task using an agent adapter."""
    if permission_mode is None:
        permission_mode = load_config().agent.claude_permission_mode
    cmd_run_task(task_id, adapter, permission_mode, allow_dirty=allow_dirty, route=route)


@run_app.command("next")
def run_next_cmd(
    adapter: str = typer.Option(RUN_ADAPTER, "--adapter", "-a", help="Agent adapter to use"),
    permission_mode: str = typer.Option(
        None,
        "--permission-mode",
        help="Claude permission mode: default | plan | acceptEdits | bypassPermissions",
    ),
    allow_dirty: bool = typer.Option(
        False,
        "--allow-dirty",
        help="Skip the clean working tree check (shows a warning).",
    ),
    route: bool = typer.Option(
        None,
        "--route/--no-route",
        help="Classify task difficulty with Ollama and route to the matching "
        "model tier (overrides router.enabled from config).",
    ),
) -> None:
    """Execute the next pending task."""
    if permission_mode is None:
        permission_mode = load_config().agent.claude_permission_mode
    cmd_run_next(adapter, permission_mode, allow_dirty=allow_dirty, route=route)


@run_app.command("list")
def run_list_cmd() -> None:
    """Show run history."""
    cmd_run_list()


@validate_app.command("run")
def validate_run(
    task_id: str = typer.Argument(None, help="Task ID to validate (e.g. p1-t1). Defaults to 'global'."),
    cmd: str = typer.Option(None, "--cmd", "-c", help="Command to run (e.g. 'npm test')"),
) -> None:
    """Run a validation command and record the result."""
    cmd_validate_run(task_id, cmd)


@validate_app.command("list")
def validate_list() -> None:
    """List all validation results."""
    cmd_validate_list()


@audit_app.command("run")
def audit_run(
    task_id: str = typer.Argument(..., help="Task ID to audit (e.g. p1-t1)"),
) -> None:
    """Generate JSON + Markdown audit artifacts and print a verdict."""
    cmd_audit_run(task_id)


@audit_app.command("show")
def audit_show(
    task_id: str = typer.Argument(..., help="Task ID to display (e.g. p1-t1)"),
    full: bool = typer.Option(False, "--full", "-f", help="Show full diff and transcript"),
) -> None:
    """Display the most recent audit artifact for a task."""
    cmd_audit_show(task_id, full)


@commit_app.command("task")
def commit_task_cmd(
    task_id: str = typer.Argument(..., help="Task ID to commit changes for (e.g. p1-t1)"),
    message: str = typer.Option(None, "--message", "-m", help="Override the commit message"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip approval prompt"),
    force: bool = typer.Option(
        False, "--force", help="Bypass the audit-before-commit gate (prints a warning)"
    ),
    include_state: bool = typer.Option(
        False,
        "--include-state",
        help="Also commit ScopeWrite local execution state (state.db, transcripts, prompts, history, audits, …)",
    ),
) -> None:
    """Stage and commit changes for a task."""
    cmd_commit_task(task_id, message, yes, force=force, include_state=include_state)


@commit_app.command("list")
def commit_list() -> None:
    """List commits recorded by ScopeWrite."""
    cmd_commit_list()


@app.command("pr-desc")
def pr_desc(
    task_id: str = typer.Argument(..., help="Task ID to generate a PR description for (e.g. p1-t1)"),
    force: bool = typer.Option(
        False, "--force", help="Bypass the audit-before-commit gate (prints a warning)"
    ),
) -> None:
    """Generate a PR description artifact for a task. Does not create a PR."""
    cmd_pr_desc(task_id, force=force)


@app.command("history")
def history(
    task_id: str = typer.Option(None, "--task", "-t", help="Filter by task ID"),
    limit: int = typer.Option(50, "--limit", "-n", help="Maximum number of events to show"),
) -> None:
    """Show the task lifecycle event ledger (.scopewrite/history.jsonl)."""
    cmd_history(task_id=task_id, limit=limit)


@app.command("commit-msg")
def commit_msg(
    task_id: str = typer.Argument(..., help="Task ID to generate a commit message for (e.g. p1-t1)"),
    ollama: bool = typer.Option(False, "--ollama", help="Use Ollama to generate the message"),
    force: bool = typer.Option(
        False, "--force", help="Bypass the audit-before-commit gate (prints a warning)"
    ),
) -> None:
    """Generate a commit message artifact for a task. Does not stage or commit."""
    cmd_commit_msg(task_id, use_ollama=ollama, force=force)


@templates_app.command("list")
def templates_list() -> None:
    """List available stack presets."""
    cmd_templates_list()


@templates_app.command("show")
def templates_show(
    template_id: str = typer.Argument(..., help="Stack preset ID"),
) -> None:
    """Show details for a stack preset."""
    cmd_templates_show(template_id)
