"""sw blueprint — generate, list, and approve project blueprints."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.table import Table

from scopewrite import console as c
from scopewrite.blueprint import (
    BLUEPRINT_SPECS,
    blueprint_exists,
    load_intake,
    save_blueprint,
    stream_blueprint,
    validate_codex_reasoning_effort,
)
from scopewrite.commands._helpers import require_project_root
from scopewrite.config import load_config
from scopewrite.console import console
from scopewrite.db.schema import connect
from scopewrite.git_utils import git_commit_paths_if_changed
from scopewrite.state import STATE_DIR


def cmd_blueprint_generate(
    generator: Optional[str] = None,
    codex_model: Optional[str] = None,
    codex_reasoning_effort: Optional[str] = None,
) -> None:
    """Generate all blueprint documents from intake data using the configured generator."""
    project_root = require_project_root()

    intake = load_intake(project_root)
    if intake is None:
        c.error("No intake.yml found. Run 'sw new' to create a project first.")
        raise typer.Exit(1)

    cfg = load_config(project_root)
    resolved_generator = generator or cfg.agent.blueprint_generator
    anthropic_model = cfg.agent.blueprint_anthropic_model
    max_tokens = cfg.anthropic.max_tokens
    resolved_codex_model = codex_model.strip() if codex_model and codex_model.strip() else None
    try:
        resolved_codex_reasoning_effort = validate_codex_reasoning_effort(codex_reasoning_effort)
    except ValueError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    if resolved_generator != "codex" and (resolved_codex_model or resolved_codex_reasoning_effort):
        c.error(
            "Codex model and reasoning options are only valid with the Codex generator.\n"
            "Use --codex, or remove --codex-model/--codex-reasoning-effort."
        )
        raise typer.Exit(1)

    c.rule(f"Generating Blueprints — {intake.name}")
    c.info(f"Generator: {resolved_generator}")
    if resolved_generator == "anthropic":
        c.info(f"Model: {anthropic_model}")
    elif resolved_generator == "codex":
        if resolved_codex_model:
            c.info(f"Model: {resolved_codex_model}")
        if resolved_codex_reasoning_effort:
            c.info(f"Reasoning effort: {resolved_codex_reasoning_effort}")
    elif resolved_generator == "ollama":
        c.info(f"Model: {cfg.agent.ollama_model}  Host: {cfg.agent.ollama_host}")
    c.info(f"Stack: {intake.stack_preset}")
    console.print()

    generated: list[tuple[str, Path]] = []

    for spec in BLUEPRINT_SPECS:
        console.print(f"[bold cyan]── {spec.label}[/bold cyan]  [dim]({spec.filename})[/dim]")
        content_parts: list[str] = []

        try:
            for chunk in stream_blueprint(
                spec,
                intake,
                generator=resolved_generator,
                agent_cfg=cfg.agent,
                model=anthropic_model,
                max_tokens=max_tokens,
                codex_model=resolved_codex_model,
                codex_reasoning_effort=resolved_codex_reasoning_effort,
            ):
                print(chunk, end="", flush=True)
                content_parts.append(chunk)
        except RuntimeError as exc:
            print()
            c.error(str(exc))
            raise typer.Exit(1) from exc

        print()  # newline after streamed content
        content = "".join(content_parts)
        bp_path = save_blueprint(project_root, spec.filename, content)
        generated.append((spec.filename, bp_path))
        console.print()

    c.rule("Blueprints Complete")
    for fname, bpath in generated:
        c.success(f"{fname} → {bpath.relative_to(project_root)}")
    console.print()

    if not cfg.safety.require_blueprint_approval:
        conn = connect(project_root)
        for fname, bp_path in generated:
            conn.execute(
                """
                INSERT INTO blueprints (name, path, approved, approved_at)
                VALUES (?, ?, 1, datetime('now'))
                ON CONFLICT(name) DO UPDATE SET approved = 1, approved_at = datetime('now')
                """,
                (fname, str(bp_path)),
            )
        conn.commit()
        conn.close()
        c.success("Blueprints auto-approved (require_blueprint_approval=false).")
        c.muted("Next: sw plan generate")
    else:
        c.muted("Review blueprints in .scopewrite/blueprints/ then run:")
        c.muted("  sw blueprint approve --all       (approve all at once)")
        c.muted("  sw blueprint approve product.md  (approve one by name)")


def cmd_blueprint_list() -> None:
    """List blueprints and their approval status."""
    project_root = require_project_root()

    bp_dir = project_root / STATE_DIR / "blueprints"
    if not bp_dir.exists():
        c.muted("No blueprints directory found. Run 'sw blueprint generate' first.")
        return

    approved_names: set[str] = set()
    try:
        conn = connect(project_root)
        rows = conn.execute("SELECT name, approved FROM blueprints").fetchall()
        conn.close()
        for row in rows:
            if row["approved"]:
                approved_names.add(row["name"])
    except Exception as exc:
        c.warn(f"Could not read blueprint approval state from database: {exc}")

    table = Table(title="Blueprints", show_header=True, header_style="bold")
    table.add_column("File", style="cyan", no_wrap=True)
    table.add_column("Label")
    table.add_column("Status")

    for spec in BLUEPRINT_SPECS:
        if not blueprint_exists(project_root, spec.filename):
            table.add_row(spec.filename, spec.label, "[dim]not generated[/dim]")
        elif spec.filename in approved_names:
            table.add_row(spec.filename, spec.label, "[green]✓ approved[/green]")
        else:
            table.add_row(spec.filename, spec.label, "[yellow]pending review[/yellow]")

    console.print(table)


def cmd_blueprint_approve(name: Optional[str], all_blueprints: bool) -> None:
    """Approve one blueprint by filename, or all at once with --all."""
    project_root = require_project_root()

    bp_dir = project_root / STATE_DIR / "blueprints"

    if all_blueprints:
        targets = [spec.filename for spec in BLUEPRINT_SPECS if blueprint_exists(project_root, spec.filename)]
        if not targets:
            c.warn("No blueprints have been generated yet. Run 'sw blueprint generate' first.")
            raise typer.Exit(1)
    elif name:
        if not blueprint_exists(project_root, name):
            c.error(f"Blueprint not found: {name}\nRun 'sw blueprint list' to see available blueprints.")
            raise typer.Exit(1)
        targets = [name]
    else:
        c.error("Provide a blueprint filename or use --all.")
        raise typer.Exit(1)

    conn = connect(project_root)
    approved_count = 0

    for fname in targets:
        bp_path = bp_dir / fname
        conn.execute(
            """
            INSERT INTO blueprints (name, path, approved, approved_at)
            VALUES (?, ?, 1, datetime('now'))
            ON CONFLICT(name) DO UPDATE SET approved = 1, approved_at = datetime('now')
            """,
            (fname, str(bp_path)),
        )
        c.success(f"Approved: {fname}")
        approved_count += 1

    conn.commit()
    conn.close()

    console.print()
    c.info(f"{approved_count} blueprint(s) approved.")
    _auto_commit(project_root, "Blueprints added", [f"{STATE_DIR}/blueprints"])
    if approved_count == len(BLUEPRINT_SPECS):
        c.muted("All blueprints approved. Next: sw plan generate")


def _auto_commit(project_root: Path, message: str, paths: list[str]) -> None:
    try:
        sha = git_commit_paths_if_changed(project_root, paths, message)
    except RuntimeError as exc:
        c.warn(f"Automatic git commit failed: {exc}")
        return

    if sha:
        c.success(f"Committed: {message} \\[{sha}]")
    else:
        c.muted("No git changes to commit.")
