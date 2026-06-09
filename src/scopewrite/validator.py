"""Task validation: run a check command and record the result."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from scopewrite.db.schema import connect


def validate_task(project_root: Path, task_id: str, cmd: str) -> int:
    """Run cmd in project_root, stream output, record result. Returns exit code."""
    lines: list[str] = []
    try:
        proc = subprocess.Popen(
            cmd,
            shell=True,
            cwd=str(project_root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            lines.append(line)
        proc.wait()
        exit_code = proc.returncode
    except Exception as exc:
        _record_validation(project_root, task_id, cmd, 1, f"ERROR: {exc}")
        raise RuntimeError(f"Validation command failed to launch: {exc}") from exc

    _record_validation(project_root, task_id, cmd, exit_code, "".join(lines))
    return exit_code


def _record_validation(
    project_root: Path,
    task_id: str,
    command: str,
    exit_code: int,
    output: str,
) -> None:
    status = "passed" if exit_code == 0 else "failed"
    conn = connect(project_root)
    conn.execute(
        "INSERT INTO validations (task_id, command, status, exit_code, output) VALUES (?, ?, ?, ?, ?)",
        (task_id, command, status, exit_code, output),
    )
    conn.commit()
    conn.close()


def list_validations(project_root: Path) -> list[dict[str, Any]]:
    """Return all validations ordered newest first."""
    conn = connect(project_root)
    rows = conn.execute(
        "SELECT id, task_id, command, status, exit_code, created_at "
        "FROM validations ORDER BY id DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_last_validation(project_root: Path, task_id: str) -> Optional[dict[str, Any]]:
    """Return the most recent validation for a task, or None."""
    conn = connect(project_root)
    row = conn.execute(
        "SELECT id, task_id, command, status, exit_code, output, created_at "
        "FROM validations WHERE task_id = ? ORDER BY id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None
