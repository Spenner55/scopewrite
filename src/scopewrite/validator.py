"""Task validation: run a check command and record the result."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from scopewrite.db.schema import connect
from scopewrite.ledger import record as _ledger_record
from scopewrite.permission_policy import CommandBlockedError, check_command
from scopewrite.redaction import redact

_TRUNCATION_MARKER = "\n[OUTPUT TRUNCATED: exceeded {limit} bytes]"


def validate_task(
    project_root: Path,
    task_id: str,
    cmd: str,
    *,
    timeout_seconds: int = 60,
    max_output_bytes: int = 1_000_000,
    shell: bool = False,
    enforce_policy: bool = True,
) -> int:
    """Run cmd in project_root, stream output, record result. Returns exit code.

    Raises CommandBlockedError before execution if cmd matches a BLOCK rule.
    Commands matching an ASK rule emit a warning but proceed.
    Pass enforce_policy=False to skip policy checks (tests, trusted internal callers).
    """
    if enforce_policy:
        decision = check_command(cmd)
        if decision.verdict == "block":
            _record_validation(project_root, task_id, cmd, 1, f"BLOCKED: {decision.reason}")
            raise CommandBlockedError(decision)
        if decision.verdict == "ask":
            sys.stdout.write(
                f"[permission-policy] WARNING: {decision.reason} — proceeding because "
                f"command was explicitly supplied by the user.\n"
            )
            sys.stdout.flush()

    args: str | list[str] = cmd if shell else shlex.split(cmd)
    try:
        proc = subprocess.Popen(
            args,
            shell=shell,
            cwd=str(project_root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
    except Exception as exc:
        _record_validation(project_root, task_id, cmd, 1, f"ERROR: {exc}")
        raise RuntimeError(f"Validation command failed to launch: {exc}") from exc

    try:
        stdout, _ = proc.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, _ = proc.communicate()
        stored = _truncate(redact(stdout or ""), max_output_bytes)
        _record_validation(
            project_root,
            task_id,
            cmd,
            1,
            f"[TIMEOUT after {timeout_seconds}s]\n{stored}",
        )
        sys.stdout.write(f"\n[Validation timed out after {timeout_seconds}s]\n")
        sys.stdout.flush()
        return 1

    sys.stdout.write(stdout)
    sys.stdout.flush()

    stored = _truncate(redact(stdout), max_output_bytes)
    _record_validation(project_root, task_id, cmd, proc.returncode, stored)
    return proc.returncode


def _write_artifact(
    project_root: Path,
    task_id: str,
    command: str,
    exit_code: int,
    output: str,
    status: str,
    created_at: str,
) -> Path:
    """Write a JSON validation artifact and return the path."""
    artifacts_dir = project_root / ".scopewrite" / "validations" / task_id
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    # Timestamp slug safe for filenames (colons replaced)
    ts_slug = created_at.replace(":", "-").replace(" ", "T")
    artifact_path = artifacts_dir / f"{ts_slug}.json"
    artifact_path.write_text(
        json.dumps(
            {
                "task_id": task_id,
                "command": command,
                "status": status,
                "exit_code": exit_code,
                "output": output,
                "created_at": created_at,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return artifact_path


def _truncate(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return text
    truncated = encoded[:max_bytes].decode("utf-8", errors="replace")
    return truncated + _TRUNCATION_MARKER.format(limit=max_bytes)


def _record_validation(
    project_root: Path,
    task_id: str,
    command: str,
    exit_code: int,
    output: str,
) -> None:
    status = "passed" if exit_code == 0 else "failed"
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    artifact_path = _write_artifact(
        project_root, task_id, command, exit_code, output, status, created_at
    )
    relative_path = str(artifact_path.relative_to(project_root))
    conn = connect(project_root)
    conn.execute(
        "INSERT INTO validations (task_id, command, status, exit_code, output, artifact_path)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (task_id, command, status, exit_code, output, relative_path),
    )
    conn.commit()
    conn.close()
    _ledger_record(
        project_root,
        "validation_recorded",
        task_id=task_id,
        command=command,
        status=status,
        exit_code=exit_code,
        artifact_path=relative_path,
    )


def list_validations(project_root: Path) -> list[dict[str, Any]]:
    """Return all validations ordered newest first."""
    conn = connect(project_root)
    rows = conn.execute(
        "SELECT id, task_id, command, status, exit_code, artifact_path, created_at "
        "FROM validations ORDER BY id DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_last_validation(project_root: Path, task_id: str) -> Optional[dict[str, Any]]:
    """Return the most recent validation for a task, or None."""
    conn = connect(project_root)
    row = conn.execute(
        "SELECT id, task_id, command, status, exit_code, output, artifact_path, created_at "
        "FROM validations WHERE task_id = ? ORDER BY id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None
