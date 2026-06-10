"""Audit artifact generation: JSON + Markdown files with a deterministic verdict."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from scopewrite.auditor import get_last_transcript
from scopewrite.change_detector import ChangeDetectorResult, detect_changes
from scopewrite.ledger import record as _ledger_record
from scopewrite.state import STATE_DIR
from scopewrite.tasks import TaskFile, load_task
from scopewrite.validator import get_last_validation

AuditVerdict = Literal["pass", "pass_with_warnings", "fail", "needs_manual_review"]

_AUDITS_SUBDIR = "audits"


@dataclass
class AuditResult:
    task_id: str
    verdict: AuditVerdict
    created_at: str
    # Change detection
    changed_files: list[str] = field(default_factory=list)
    diff_stat: str = ""
    diff_artifact_path: str = ""
    forbidden_violations: list[str] = field(default_factory=list)
    sensitive_warnings: list[str] = field(default_factory=list)
    # Validation
    validation_status: Optional[str] = None
    validation_command: Optional[str] = None
    validation_exit_code: Optional[int] = None
    validation_artifact_path: Optional[str] = None
    # Transcript
    has_transcript: bool = False
    transcript_preview: str = ""
    # Artifacts written
    json_artifact_path: str = ""
    md_artifact_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def audits_dir(project_root: Path) -> Path:
    return project_root / STATE_DIR / _AUDITS_SUBDIR


def run_audit(
    project_root: Path,
    task_id: str,
) -> AuditResult:
    """Generate audit artifacts for task_id and return the AuditResult."""
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")

    task_file: Optional[TaskFile] = load_task(project_root, task_id)

    changes: ChangeDetectorResult = detect_changes(
        project_root, task_id, task_file, save_artifact=True
    )

    validation = get_last_validation(project_root, task_id)

    transcript_text = get_last_transcript(project_root, task_id)
    has_transcript = transcript_text is not None
    transcript_preview = ""
    if transcript_text:
        lines = transcript_text.splitlines()
        preview_lines = lines[:40]
        transcript_preview = "\n".join(preview_lines)
        if len(lines) > 40:
            transcript_preview += f"\n... ({len(lines) - 40} more lines)"

    verdict = _compute_verdict(changes, validation, has_transcript)

    result = AuditResult(
        task_id=task_id,
        verdict=verdict,
        created_at=created_at,
        changed_files=changes.changed_files,
        diff_stat=changes.diff_stat,
        diff_artifact_path=str(changes.diff_artifact_path) if changes.diff_artifact_path else "",
        forbidden_violations=changes.forbidden_violations,
        sensitive_warnings=changes.sensitive_warnings,
        validation_status=validation["status"] if validation else None,
        validation_command=validation["command"] if validation else None,
        validation_exit_code=validation["exit_code"] if validation else None,
        validation_artifact_path=validation.get("artifact_path") if validation else None,
        has_transcript=has_transcript,
        transcript_preview=transcript_preview,
    )

    out_dir = audits_dir(project_root) / task_id
    out_dir.mkdir(parents=True, exist_ok=True)
    ts_slug = created_at.replace(":", "-")
    json_path = out_dir / f"{ts_slug}.json"
    md_path = out_dir / f"{ts_slug}.md"

    json_path.write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
    md_path.write_text(_render_markdown(result, project_root), encoding="utf-8")

    result.json_artifact_path = str(json_path.relative_to(project_root))
    result.md_artifact_path = str(md_path.relative_to(project_root))
    # Update JSON with artifact paths now that they're known
    json_path.write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")

    _ledger_record(
        project_root,
        "audit_generated",
        task_id=task_id,
        verdict=result.verdict,
        artifact_path=result.json_artifact_path,
    )

    return result


def load_latest_audit(project_root: Path, task_id: str) -> Optional[AuditResult]:
    """Load the most recent audit artifact for task_id, or None."""
    d = audits_dir(project_root) / task_id
    if not d.exists():
        return None
    candidates = sorted(d.glob("*.json"), reverse=True)
    if not candidates:
        return None
    raw = json.loads(candidates[0].read_text(encoding="utf-8"))
    return AuditResult(**raw)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _compute_verdict(
    changes: ChangeDetectorResult,
    validation: Optional[dict[str, Any]],
    has_transcript: bool,
) -> AuditVerdict:
    if changes.has_forbidden_violations:
        return "fail"
    if validation is not None and validation["exit_code"] != 0:
        return "fail"
    if validation is None and not has_transcript:
        return "needs_manual_review"
    if changes.has_sensitive_warnings:
        return "pass_with_warnings"
    return "pass"


def _verdict_label(verdict: AuditVerdict) -> str:
    return {
        "pass": "PASS",
        "pass_with_warnings": "PASS WITH WARNINGS",
        "fail": "FAIL",
        "needs_manual_review": "NEEDS MANUAL REVIEW",
    }[verdict]


def _render_markdown(result: AuditResult, project_root: Path) -> str:
    label = _verdict_label(result.verdict)
    lines: list[str] = [
        f"# Audit: {result.task_id}",
        "",
        f"**Verdict:** {label}  ",
        f"**Generated:** {result.created_at}",
        "",
        "## Git Changes",
        "",
        f"```\n{result.diff_stat}\n```",
        "",
    ]

    if result.changed_files:
        lines += ["**Changed files:**", ""]
        for f in result.changed_files:
            lines.append(f"- `{f}`")
        lines.append("")

    if result.diff_artifact_path:
        lines += [f"Full diff saved to: `{result.diff_artifact_path}`", ""]

    if result.forbidden_violations:
        lines += ["## Forbidden File Violations", ""]
        for v in result.forbidden_violations:
            lines.append(f"- `{v}`")
        lines.append("")

    if result.sensitive_warnings:
        lines += ["## Sensitive File Warnings", ""]
        for w in result.sensitive_warnings:
            lines.append(f"- {w}")
        lines.append("")

    lines += ["## Validation", ""]
    if result.validation_status is None:
        lines += ["No validation recorded.", ""]
    else:
        lines += [
            f"**Status:** {result.validation_status}  ",
            f"**Exit code:** {result.validation_exit_code}  ",
            f"**Command:** `{result.validation_command}`",
        ]
        if result.validation_artifact_path:
            lines.append(f"**Artifact:** `{result.validation_artifact_path}`")
        lines.append("")

    lines += ["## Transcript", ""]
    if not result.has_transcript:
        lines += ["No transcript recorded.", ""]
    else:
        lines += [f"```\n{result.transcript_preview}\n```", ""]

    return "\n".join(lines)
