"""sw doctor — check environment for required tools."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.db.schema import find_stale_runs, recover_stale_runs
from scopewrite.state import find_project_root


@dataclass
class Check:
    name: str
    required: bool
    found: bool
    version: Optional[str] = None
    hint: Optional[str] = None


def _run(cmd: list[str]) -> Optional[str]:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            return result.stdout.strip().splitlines()[0] if result.stdout.strip() else "ok"
    except Exception:
        pass
    return None


def _check_binary(name: str, version_cmd: list[str], required: bool, hint: str) -> Check:
    if shutil.which(name) is None:
        return Check(name=name, required=required, found=False, hint=hint)
    version = _run(version_cmd)
    return Check(name=name, required=required, found=True, version=version)


def cmd_doctor(fix: bool = False) -> None:
    """Check that required tools are available, and report (or fix) DB health."""
    c.heading("ScopeWrite — Environment Check")

    checks = [
        _check_binary(
            "git",
            ["git", "--version"],
            required=True,
            hint="Install git: https://git-scm.com/",
        ),
        _check_binary(
            "python3",
            ["python3", "--version"],
            required=True,
            hint="Python 3.11+ required.",
        ),
        _check_binary(
            "node",
            ["node", "--version"],
            required=False,
            hint="Node.js needed for React+Express preset.",
        ),
        _check_binary(
            "npm",
            ["npm", "--version"],
            required=False,
            hint="npm needed for React+Express preset.",
        ),
        _check_binary(
            "docker",
            ["docker", "--version"],
            required=False,
            hint="Docker optional — used for DB in Docker Compose preset.",
        ),
        _check_binary(
            "claude",
            ["claude", "--version"],
            required=False,
            hint="Claude Code CLI — install via: npm install -g @anthropic-ai/claude-code",
        ),
        _check_binary(
            "codex",
            ["codex", "--version"],
            required=False,
            hint="OpenAI Codex CLI — optional agent adapter.",
        ),
        _check_ollama(),
    ]

    all_required_ok = True
    for check in checks:
        _print_check(check)
        if check.required and not check.found:
            all_required_ok = False

    console.print()
    if all_required_ok:
        c.success("All required tools found.")
    else:
        c.error("One or more required tools are missing. Fix above before continuing.")

    _check_db_health(fix)


def _check_db_health(fix: bool) -> None:
    """Report stale 'running' runs left by interrupted executions; --fix repairs them."""
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        return

    console.print()
    c.heading("ScopeWrite — Database Health")

    if fix:
        recovered = recover_stale_runs(project_root)
        if recovered:
            for run in recovered:
                console.print(
                    f"  [success]✓[/success] reset task [bold]{run['task_id']}[/bold] "
                    f"(run #{run['id']}, started {run['started_at']}) → planned"
                )
            c.success(f"Recovered {len(recovered)} stale run(s).")
        else:
            c.success("No stale runs to fix.")
        return

    stale = find_stale_runs(project_root)
    if not stale:
        c.success("No stale runs — DB is healthy.")
        return

    for run in stale:
        console.print(
            f"  [warning]–[/warning] task [bold]{run['task_id']}[/bold] has a run still "
            f"marked 'running' (run #{run['id']}, started {run['started_at']})"
        )
    c.warn(
        f"{len(stale)} stale run(s) found — likely an interrupted execution.\n"
        "  Run 'sw doctor --fix' to mark them failed and reset their tasks to planned."
    )


def _check_ollama() -> Check:
    """Check if Ollama is running and reachable."""
    version = _run(["ollama", "list"])
    if version is not None:
        return Check(name="ollama", required=False, found=True, version="running")
    return Check(
        name="ollama",
        required=False,
        found=False,
        hint="Ollama optional — used for local planning. https://ollama.com/",
    )


def _print_check(check: Check) -> None:
    tag = "[bold]required[/bold]" if check.required else "[muted]optional[/muted]"
    if check.found:
        ver = f" ({check.version})" if check.version else ""
        console.print(f"  [success]✓[/success] {check.name}{ver}  {tag}")
    else:
        icon = "[error]✗[/error]" if check.required else "[warning]–[/warning]"
        hint = f"  [muted]{check.hint}[/muted]" if check.hint else ""
        console.print(f"  {icon} {check.name}  {tag}{hint}")
