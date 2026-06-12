"""Project completion judgment for sw auto.

Once the pipeline has no steps left, sw auto asks whether the *project* is
actually done. Two judges are available: a set of acceptance-criteria shell
commands (all must exit 0), or an AI model that reads the approved blueprints
and the task ledger and returns a verdict with the gaps it found. Incomplete
verdicts can be turned into a follow-up blueprint that seeds the next
iteration of the loop.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from scopewrite.blueprint import save_blueprint, stream_generation
from scopewrite.db.schema import connect
from scopewrite.ledger import record as _ledger_record
from scopewrite.permission_policy import check_command
from scopewrite.planner import load_approved_blueprints
from scopewrite.redaction import redact
from scopewrite.state import STATE_DIR

if TYPE_CHECKING:
    from scopewrite.config import ScopeWriteConfig

AUTO_SUBDIR = "auto"

_CRITERION_OUTPUT_TAIL_CHARS = 2000
_BLUEPRINT_CONTEXT_MAX_CHARS = 6000


@dataclass
class CriterionResult:
    """Outcome of one acceptance-criteria command.

    A command that the permission policy blocks is never executed: it is
    recorded as a failed criterion with blocked=True and policy_reason set.
    """

    cmd: str
    exit_code: int
    passed: bool
    output_tail: str = ""
    blocked: bool = False
    policy_reason: str = ""


# Exit code used when the permission policy blocks a command before it runs.
# 126 is the conventional shell code for "command found but not executable".
_POLICY_BLOCKED_EXIT = 126


@dataclass
class CompletionVerdict:
    """Whether the project is judged complete, and why.

    source is 'ai', 'criteria', or 'pipeline' (no judge — every task
    committed counts as complete).
    """

    complete: bool
    source: str
    summary: str = ""
    gaps: list[str] = field(default_factory=list)
    criteria: list[CriterionResult] = field(default_factory=list)


def run_acceptance_criteria(
    project_root: Path,
    cmds: list[str],
    timeout_seconds: int = 300,
) -> list[CriterionResult]:
    """Run each acceptance command with the shell from the project root.

    Each command is first checked against the shared permission policy. A
    block-class command (e.g. ``curl … | sh``, ``git push --force``) is failed
    without ever reaching ``subprocess.run`` — these commands come from project
    config and run with every approval bypassed under ``sw auto``, so they get
    the same rule table the agent bridge and validator use.
    """
    results: list[CriterionResult] = []
    for cmd in cmds:
        decision = check_command(cmd)
        if decision.verdict == "block":
            results.append(
                CriterionResult(
                    cmd=cmd,
                    exit_code=_POLICY_BLOCKED_EXIT,
                    passed=False,
                    output_tail=f"[BLOCKED by permission policy: {decision.reason}]",
                    blocked=True,
                    policy_reason=decision.reason,
                )
            )
            continue
        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=str(project_root),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            exit_code = proc.returncode
            output = (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired:
            exit_code = 1
            output = f"[TIMEOUT after {timeout_seconds}s]"
        except OSError as exc:
            exit_code = 1
            output = f"[ERROR: {exc}]"
        results.append(
            CriterionResult(
                cmd=cmd,
                exit_code=exit_code,
                passed=exit_code == 0,
                output_tail=redact(output)[-_CRITERION_OUTPUT_TAIL_CHARS:],
            )
        )
    return results


# ---------------------------------------------------------------------------
# AI judge
# ---------------------------------------------------------------------------

_JUDGE_SYSTEM_PROMPT = (
    "You are a strict release reviewer for a SaaS demo app. You are given the "
    "project's approved blueprint documents and the current state of its task "
    "pipeline. Decide whether the project, as built so far, fulfils the demo "
    "scope and acceptance criteria described in the blueprints."
)

_JUDGE_PROMPT = """\
Review the project state below and decide whether the demo is COMPLETE.

A project is COMPLETE when every feature listed as in-scope in the blueprints
has a corresponding finished (committed) task, and nothing in the task list
contradicts the blueprints' acceptance criteria. It is INCOMPLETE when
in-scope features or acceptance criteria have no finished task covering them.

Respond in EXACTLY this format (no markdown fences, no extra prose):
VERDICT: COMPLETE or INCOMPLETE
SUMMARY: <one sentence explaining the verdict>
GAPS:
- <missing or unfinished item, as an actionable work item> (omit the GAPS
  section entirely when the verdict is COMPLETE)

BLUEPRINTS:
{blueprints}

TASK PIPELINE STATE:
{tasks}
"""


def _format_blueprints_for_judge(blueprints: dict[str, str]) -> str:
    parts: list[str] = []
    for fname, content in sorted(blueprints.items()):
        body = content.strip()
        if len(body) > _BLUEPRINT_CONTEXT_MAX_CHARS:
            body = body[:_BLUEPRINT_CONTEXT_MAX_CHARS] + "\n[truncated]"
        parts.append(f"--- {fname} ---\n{body}")
    return "\n\n".join(parts)


def _format_task_state(project_root: Path) -> str:
    """One line per task: id, title, status, latest validation result."""
    try:
        conn = connect(project_root)
        tasks = conn.execute(
            "SELECT task_id, title, status, approved FROM tasks ORDER BY id"
        ).fetchall()
        validations = {
            row["task_id"]: row["status"]
            for row in conn.execute(
                "SELECT task_id, status FROM validations ORDER BY id"
            )
        }
        committed = {
            row["task_id"]
            for row in conn.execute("SELECT DISTINCT task_id FROM commits")
        }
        conn.close()
    except Exception:
        return "(task state unavailable)"

    if not tasks:
        return "(no tasks)"

    lines: list[str] = []
    for task in tasks:
        task_id = str(task["task_id"])
        parts = [f"{task_id}: {task['title']} — status={task['status']}"]
        if task_id in validations:
            parts.append(f"validation={validations[task_id]}")
        parts.append("committed=yes" if task_id in committed else "committed=no")
        lines.append("  ".join(parts))
    return "\n".join(lines)


def parse_judge_response(text: str) -> tuple[bool, str, list[str]]:
    """Parse a judge response into (complete, summary, gaps).

    Lenient about think-blocks, casing, and stray formatting, but raises
    RuntimeError when no VERDICT line can be found.
    """
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)

    verdict: Optional[bool] = None
    summary = ""
    gaps: list[str] = []
    in_gaps = False
    for raw_line in cleaned.splitlines():
        line = raw_line.strip().strip("`*")
        upper = line.upper()
        if verdict is None and upper.startswith("VERDICT:"):
            value = upper.split(":", 1)[1]
            if "INCOMPLETE" in value:
                verdict = False
            elif "COMPLETE" in value:
                verdict = True
            continue
        if upper.startswith("SUMMARY:"):
            summary = line.split(":", 1)[1].strip()
            in_gaps = False
            continue
        if upper.startswith("GAPS"):
            in_gaps = True
            continue
        if in_gaps and line.startswith(("-", "*")):
            gap = line.lstrip("-* ").strip()
            if gap:
                gaps.append(gap)

    if verdict is None:
        raise RuntimeError(f"Judge returned no VERDICT line: {text[:300]!r}")
    return verdict, summary, gaps


def judge_completion_ai(project_root: Path, cfg: "ScopeWriteConfig") -> CompletionVerdict:
    """Ask the configured model whether the project fulfils its blueprints.

    Raises RuntimeError when the generator fails or returns no usable verdict.
    """
    blueprints = load_approved_blueprints(project_root)
    if not blueprints:
        raise RuntimeError(
            "AI judge needs approved blueprints to judge against, but none were found."
        )

    generator = cfg.auto.judge_generator or cfg.agent.blueprint_generator
    model = cfg.auto.judge_anthropic_model or cfg.agent.blueprint_anthropic_model
    user_prompt = _JUDGE_PROMPT.format(
        blueprints=_format_blueprints_for_judge(blueprints),
        tasks=_format_task_state(project_root),
    )

    response = "".join(
        stream_generation(
            _JUDGE_SYSTEM_PROMPT,
            user_prompt,
            generator,
            agent_cfg=cfg.agent,
            model=model,
            max_tokens=cfg.anthropic.max_tokens,
        )
    )
    complete, summary, gaps = parse_judge_response(response)
    return CompletionVerdict(complete=complete, source="ai", summary=summary, gaps=gaps)


# ---------------------------------------------------------------------------
# Reports and iteration blueprints
# ---------------------------------------------------------------------------


def _auto_dir(project_root: Path) -> Path:
    return project_root / STATE_DIR / AUTO_SUBDIR


def save_judge_report(
    project_root: Path, verdict: CompletionVerdict, iteration: int
) -> Path:
    """Write a Markdown judge report to .scopewrite/auto/ and record it in the ledger."""
    auto_dir = _auto_dir(project_root)
    auto_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
    path = auto_dir / f"judge-iter{iteration}-{ts}.md"

    lines = [
        f"# Completion judgment — iteration {iteration}",
        "",
        f"- Verdict: **{'COMPLETE' if verdict.complete else 'INCOMPLETE'}**",
        f"- Judge: {verdict.source}",
    ]
    if verdict.summary:
        lines.append(f"- Summary: {verdict.summary}")
    if verdict.criteria:
        lines += ["", "## Acceptance criteria", ""]
        for result in verdict.criteria:
            mark = "BLOCKED" if result.blocked else ("PASS" if result.passed else "FAIL")
            detail = (
                f"policy: {result.policy_reason}"
                if result.blocked
                else f"exit {result.exit_code}"
            )
            lines.append(f"- `{result.cmd}` — {mark} ({detail})")
            if not result.passed and result.output_tail:
                lines += ["", "  ```", *(
                    f"  {out_line}" for out_line in result.output_tail.splitlines()[-20:]
                ), "  ```", ""]
    if verdict.gaps:
        lines += ["", "## Gaps", ""]
        lines += [f"- {gap}" for gap in verdict.gaps]
    lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")
    _ledger_record(
        project_root,
        "auto_judge",
        artifact_path=str(path.relative_to(project_root)),
        verdict="complete" if verdict.complete else "incomplete",
        judge=verdict.source,
        iteration=iteration,
    )
    return path


def next_iteration_blueprint_name(project_root: Path) -> str:
    """First unused auto-iteration-N.md filename in .scopewrite/blueprints/."""
    bp_dir = project_root / STATE_DIR / "blueprints"
    taken: set[int] = set()
    if bp_dir.exists():
        for p in bp_dir.glob("auto-iteration-*.md"):
            match = re.fullmatch(r"auto-iteration-(\d+)\.md", p.name)
            if match:
                taken.add(int(match.group(1)))
    n = 1
    while n in taken:
        n += 1
    return f"auto-iteration-{n}.md"


def build_iteration_blueprint(
    project_root: Path, verdict: CompletionVerdict
) -> str:
    """Write the judge's gaps as a follow-up blueprint; returns its filename.

    The blueprint feeds 'sw plan generate --blueprint <name>' so the next
    auto iteration plans exactly the missing work.
    """
    if not verdict.gaps:
        raise RuntimeError("Cannot build an iteration blueprint without gaps.")

    filename = next_iteration_blueprint_name(project_root)
    lines = [
        "# Follow-up work (autonomous iteration)",
        "",
        "The completion judge reviewed the project against its blueprints and",
        "found the items below missing or unfinished. Plan and implement them.",
        "",
    ]
    if verdict.summary:
        lines += [f"Judge summary: {verdict.summary}", ""]
    lines += ["## Required work", ""]
    lines += [f"- {gap}" for gap in verdict.gaps]
    lines.append("")

    save_blueprint(project_root, filename, "\n".join(lines))
    _ledger_record(
        project_root,
        "auto_iteration_blueprint",
        artifact_path=f"{STATE_DIR}/blueprints/{filename}",
        gaps=len(verdict.gaps),
    )
    return filename
