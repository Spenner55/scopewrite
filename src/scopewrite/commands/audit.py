"""sw audit — run audit artifact generation or display a prior audit."""

from __future__ import annotations

import typer

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.audit import AuditVerdict, load_latest_audit, run_audit
from scopewrite.auditor import get_git_diff, get_git_diff_stat, get_last_transcript
from scopewrite.commands._helpers import require_project_root

_VERDICT_STYLE: dict[AuditVerdict, str] = {
    "pass": "green",
    "pass_with_warnings": "yellow",
    "fail": "red",
    "needs_manual_review": "blue",
}

_VERDICT_LABEL: dict[AuditVerdict, str] = {
    "pass": "PASS",
    "pass_with_warnings": "PASS WITH WARNINGS",
    "fail": "FAIL",
    "needs_manual_review": "NEEDS MANUAL REVIEW",
}


def cmd_audit_run(task_id: str) -> None:
    """Generate JSON + Markdown audit artifacts and print the verdict."""
    project_root = require_project_root()

    c.rule(f"Audit: {task_id}")
    console.print()

    with console.status("Running change detection…"):
        result = run_audit(project_root, task_id)

    verdict = result.verdict
    style = _VERDICT_STYLE[verdict]
    label = _VERDICT_LABEL[verdict]
    console.print(f"[bold {style}]Verdict: {label}[/bold {style}]")
    console.print()

    # Git changes
    console.print("[heading]Git Changes[/heading]")
    console.print(result.diff_stat or "(no uncommitted changes)")
    console.print()

    if result.changed_files:
        console.print("[heading]Changed Files[/heading]")
        for f in result.changed_files:
            console.print(f"  {f}")
        console.print()

    if result.forbidden_violations:
        console.print("[bold red]Forbidden File Violations[/bold red]")
        for v in result.forbidden_violations:
            console.print(f"  [red]• {v}[/red]")
        console.print()

    if result.sensitive_warnings:
        console.print("[bold yellow]Sensitive File Warnings[/bold yellow]")
        for w in result.sensitive_warnings:
            console.print(f"  [yellow]• {w}[/yellow]")
        console.print()

    # Validation
    console.print("[heading]Validation[/heading]")
    if result.validation_status is None:
        c.muted("No validation recorded.")
    else:
        status_style = "green" if result.validation_status == "passed" else "red"
        console.print(
            f"  [{status_style}]{result.validation_status}[/{status_style}]"
            f"  exit={result.validation_exit_code}"
            f"  cmd={result.validation_command}"
        )
    console.print()

    # Transcript preview
    console.print("[heading]Transcript[/heading]")
    if not result.has_transcript:
        c.muted("No transcript recorded.")
    else:
        console.print(result.transcript_preview)
    console.print()

    # Artifacts
    console.print("[heading]Artifacts[/heading]")
    if result.json_artifact_path:
        c.muted(f"  JSON: {result.json_artifact_path}")
    if result.md_artifact_path:
        c.muted(f"  Markdown: {result.md_artifact_path}")
    if result.diff_artifact_path:
        c.muted(f"  Diff: {result.diff_artifact_path}")
    console.print()

    if verdict == "fail":
        console.print("[red]Audit failed. Fix issues before committing.[/red]")
    elif verdict == "needs_manual_review":
        c.muted("No execution evidence found. Run the task or validate first.")
    else:
        c.muted("Next: sw commit-msg " + task_id)

    if verdict in ("fail", "needs_manual_review"):
        raise typer.Exit(1)


def cmd_audit_show(task_id: str, full: bool) -> None:
    """Display the most recent audit artifact, or fall back to live diff + transcript."""
    project_root = require_project_root()

    c.rule(f"Audit: {task_id}")
    console.print()

    result = load_latest_audit(project_root, task_id)
    if result is not None:
        verdict = result.verdict
        style = _VERDICT_STYLE[verdict]
        label = _VERDICT_LABEL[verdict]
        console.print(f"[bold {style}]Verdict: {label}[/bold {style}]")
        console.print(f"Generated: {result.created_at}")
        console.print()

        console.print("[heading]Git Changes[/heading]")
        console.print(result.diff_stat or "(no uncommitted changes)")
        console.print()

        if result.forbidden_violations:
            console.print("[bold red]Forbidden File Violations[/bold red]")
            for v in result.forbidden_violations:
                console.print(f"  [red]• {v}[/red]")
            console.print()

        if result.sensitive_warnings:
            console.print("[bold yellow]Sensitive File Warnings[/bold yellow]")
            for w in result.sensitive_warnings:
                console.print(f"  [yellow]• {w}[/yellow]")
            console.print()

        console.print("[heading]Validation[/heading]")
        if result.validation_status is None:
            c.muted("No validation recorded.")
        else:
            status_style = "green" if result.validation_status == "passed" else "red"
            console.print(
                f"  [{status_style}]{result.validation_status}[/{status_style}]"
                f"  exit={result.validation_exit_code}"
            )
        console.print()

        if full:
            console.print("[heading]Full Diff[/heading]")
            if result.diff_artifact_path:
                diff_path = project_root / result.diff_artifact_path
                if diff_path.exists():
                    console.print(diff_path.read_text(encoding="utf-8"))
                else:
                    c.muted("Diff artifact not found on disk.")
            else:
                c.muted("No diff artifact recorded.")
            console.print()

            console.print("[heading]Transcript[/heading]")
            transcript = get_last_transcript(project_root, task_id)
            if transcript is None:
                c.muted("No transcript found.")
            else:
                console.print(transcript)
            console.print()

        console.print("[heading]Artifacts[/heading]")
        if result.json_artifact_path:
            c.muted(f"  JSON: {result.json_artifact_path}")
        if result.md_artifact_path:
            c.muted(f"  Markdown: {result.md_artifact_path}")
        console.print()
        c.muted("Run 'sw audit run " + task_id + "' to regenerate.")
        return

    # No stored audit — fall back to live display
    c.muted("No audit artifact found. Showing live diff and transcript.")
    console.print()

    console.print("[heading]Git Changes[/heading]")
    stat = get_git_diff_stat(project_root)
    console.print(stat)

    if full:
        console.print()
        console.print("[heading]Full Diff[/heading]")
        diff = get_git_diff(project_root)
        console.print(diff)

    console.print()
    console.print("[heading]Last Transcript[/heading]")
    transcript = get_last_transcript(project_root, task_id)
    if transcript is None:
        c.muted(f"No transcript found for task '{task_id}'.")
    else:
        lines = transcript.splitlines()
        if len(lines) > 80 and not full:
            console.print("\n".join(lines[:80]))
            console.print()
            c.muted(f"... ({len(lines) - 80} more lines) — pass --full to see everything")
        else:
            console.print(transcript)

    console.print()
    c.muted("Run 'sw audit run " + task_id + "' to generate artifacts and a verdict.")
