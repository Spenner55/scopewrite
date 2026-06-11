"""sw scan — detect repo stack and infer validation commands."""

from __future__ import annotations

from pathlib import Path

import typer
import yaml

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.planner import is_plan_approved
from scopewrite.scanner import scan_repo, save_scan_result
from scopewrite.state import STATE_DIR, PROFILE_FILE, find_project_root, load_profile


def cmd_scan() -> None:
    """Scan the repo, detect stack, and write .scopewrite/scan-result.yml."""
    cwd = Path.cwd()
    project_root = find_project_root(cwd)
    if project_root is None:
        c.error("Not inside a ScopeWrite project. Run [bold]sw init[/bold] first.")
        raise typer.Exit(1)

    c.heading("Scanning repository")
    c.info(f"Root: {project_root}")

    result = scan_repo(project_root)

    # Display results
    if result.detected_files:
        c.info(f"Detected files: {', '.join(result.detected_files)}")
    else:
        c.warn("No known stack files found.")

    if result.languages:
        c.info(f"Languages:      {', '.join(result.languages)}")

    if result.frameworks:
        c.info(f"Frameworks:     {', '.join(result.frameworks)}")

    if result.package_manager:
        c.info(f"Package mgr:    {result.package_manager}")

    if result.git_root:
        c.info(f"Git root:       {result.git_root}")
    else:
        c.warn("No git repository found above project root.")

    if result.stack_guess:
        c.info(f"Stack guess:    {result.stack_guess}")

    if result.validation_commands:
        c.info("Validation commands inferred:")
        for cmd in result.validation_commands:
            c.muted(f"  • {cmd}")
    else:
        c.warn("No validation commands detected.")

    out_path = save_scan_result(project_root, result)
    c.success(f"Scan result saved to {out_path.relative_to(project_root)}")

    # Offer to update project profile stack if we have a better guess
    profile = load_profile(project_root)
    if profile and result.stack_guess and profile.stack != result.stack_guess:
        c.muted(
            f"\nProfile stack is [bold]{profile.stack}[/bold] but scan suggests "
            f"[bold]{result.stack_guess}[/bold]."
        )
        if typer.confirm("Update profile stack to match scan result?", default=False):
            _update_profile_stack(project_root, result.stack_guess)
            c.success(f"Profile stack updated to {result.stack_guess}.")

    console.print()
    if is_plan_approved(project_root):
        c.muted("Next: [bold]sw task create[/bold]  (create task files from the approved plan)")
    elif (project_root / STATE_DIR / "intake.yml").exists():
        c.muted(
            "Next: [bold]sw blueprint generate[/bold], then "
            "[bold]sw blueprint approve --all[/bold] and [bold]sw plan generate[/bold]."
        )
    else:
        c.muted(
            "Next: [bold]sw blueprint generate[/bold] needs [bold].scopewrite/intake.yml[/bold] "
            "(created by sw new / sw scaffold). Add one, then generate blueprints and a plan."
        )


def _update_profile_stack(project_root: Path, stack: str) -> None:
    profile_path = project_root / STATE_DIR / PROFILE_FILE
    with profile_path.open() as f:
        raw = yaml.safe_load(f) or {}
    raw["stack"] = stack
    with profile_path.open("w") as f:
        yaml.dump(raw, f, default_flow_style=False)
