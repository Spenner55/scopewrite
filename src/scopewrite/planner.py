"""Phase + task plan generation via Claude API."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Optional

import yaml

from scopewrite.blueprint import load_intake
from scopewrite.db.schema import connect
from scopewrite.state import STATE_DIR, load_profile


@dataclass
class PlanTask:
    id: str
    title: str


@dataclass
class PlanPhase:
    id: str
    title: str
    tasks: list[PlanTask] = field(default_factory=list)


_PLAN_PROMPT = """\
Using the project blueprints below, produce an implementation plan as YAML.

Output ONLY valid YAML — no prose, no markdown fences, no explanation.

Required structure:
phases:
  - id: p1
    title: "Phase title"
    tasks:
      - id: p1-t1
        title: "Concise task description"
      - id: p1-t2
        title: "..."
  - id: p2
    ...

Rules:
- 3-6 phases that build on each other logically (foundation → features → polish)
- 2-6 tasks per phase; each task is a single developer work unit (~1-3 hours)
- Task titles are imperative verb phrases ("Add auth middleware", "Create User model")
- Tasks should be ordered so each builds on the previous
- IDs must be stable and unique (p1-t1, p1-t2, p2-t1, etc.)
- No duplicate work across phases
- Output ONLY the YAML block starting with "phases:"

BLUEPRINTS:
{blueprints}
"""


def load_approved_blueprints(project_root: Path) -> dict[str, str]:
    """Return {filename: content} for all approved blueprints that exist on disk."""
    bp_dir = project_root / STATE_DIR / "blueprints"
    if not bp_dir.exists():
        return {}

    approved_names: set[str] = set()
    try:
        conn = connect(project_root)
        rows = conn.execute("SELECT name FROM blueprints WHERE approved = 1").fetchall()
        conn.close()
        for row in rows:
            approved_names.add(row["name"])
    except Exception:
        pass

    result: dict[str, str] = {}
    for fname in approved_names:
        bp_file = bp_dir / fname
        if bp_file.exists():
            result[fname] = bp_file.read_text(encoding="utf-8")
    return result


def _format_blueprints(blueprints: dict[str, str]) -> str:
    parts: list[str] = []
    for fname, content in sorted(blueprints.items()):
        parts.append(f"--- {fname} ---\n{content.strip()}")
    return "\n\n".join(parts)


def stream_plan(
    blueprints: dict[str, str],
    project_root: Path,
    model: str = "claude-opus-4-8",
    max_tokens: int = 4096,
) -> Iterator[str]:
    """Stream plan YAML from Claude. Raises RuntimeError on config issues."""
    try:
        import anthropic
    except ImportError as exc:
        raise RuntimeError(
            "The 'anthropic' package is required.\nInstall it: pip install anthropic"
        ) from exc

    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY environment variable is not set.\n"
            "Export it: export ANTHROPIC_API_KEY=sk-ant-..."
        )

    intake = load_intake(project_root)
    system_parts = [
        "You are a technical architect producing a minimal, actionable implementation plan.",
        "",
        "Project context:",
    ]
    if intake:
        system_parts += [
            f"  App name: {intake.name}",
            f"  Stack: {intake.stack_preset}",
            f"  Auth mode: {intake.auth_mode}",
            f"  App size: {intake.app_size}",
        ]
        if intake.target_user:
            system_parts.append(f"  Target user: {intake.target_user}")
        if intake.core_workflow:
            system_parts.append(f"  Core workflow: {intake.core_workflow}")

    system_prompt = "\n".join(system_parts)
    user_prompt = _PLAN_PROMPT.format(blueprints=_format_blueprints(blueprints))

    client = anthropic.Anthropic(api_key=api_key)
    try:
        with client.messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        ) as stream:
            for text in stream.text_stream:
                yield text
    except anthropic.AuthenticationError as exc:
        raise RuntimeError("ANTHROPIC_API_KEY is invalid.") from exc
    except anthropic.RateLimitError as exc:
        raise RuntimeError("Claude API rate limit hit. Wait a moment and retry.") from exc
    except anthropic.APIConnectionError as exc:
        raise RuntimeError("Cannot reach Anthropic API. Check your internet connection.") from exc
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"Claude API error: {exc}") from exc


def parse_plan(yaml_text: str) -> list[PlanPhase]:
    """Parse YAML plan text into PlanPhase list. Raises ValueError on bad structure."""
    # Strip markdown fences if Claude wrapped the output anyway
    text = yaml_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(line for line in lines if not line.startswith("```"))

    data = yaml.safe_load(text)
    if not isinstance(data, dict) or "phases" not in data:
        raise ValueError("Plan YAML must contain a 'phases' key at the top level.")

    phases: list[PlanPhase] = []
    for ph in data["phases"]:
        tasks = [PlanTask(id=str(t["id"]), title=t["title"]) for t in ph.get("tasks", [])]
        phases.append(PlanPhase(id=str(ph["id"]), title=ph["title"], tasks=tasks))
    return phases


def save_plan(project_root: Path, phases: list[PlanPhase]) -> Path:
    """Persist phases+tasks to DB and write plan.yml. Returns plan.yml path."""
    _save_to_db(project_root, phases)
    return _write_plan_yaml(project_root, phases, approved=False)


def _get_or_create_project_id(project_root: Path) -> int:
    profile = load_profile(project_root)
    name = profile.name if profile else project_root.name
    stack = profile.stack if profile else ""
    conn = connect(project_root)
    row = conn.execute("SELECT id FROM projects WHERE name = ?", (name,)).fetchone()
    if row:
        pid = row["id"]
    else:
        cur = conn.execute(
            "INSERT INTO projects (name, stack) VALUES (?, ?)", (name, stack)
        )
        conn.commit()
        pid = cur.lastrowid
    conn.close()
    return pid


def _save_to_db(project_root: Path, phases: list[PlanPhase]) -> None:
    project_id = _get_or_create_project_id(project_root)
    conn = connect(project_root)
    conn.execute("DELETE FROM tasks WHERE phase_id IN (SELECT phase_id FROM phases WHERE project_id = ?)", (project_id,))
    conn.execute("DELETE FROM phases WHERE project_id = ?", (project_id,))
    for ph in phases:
        conn.execute(
            "INSERT INTO phases (project_id, phase_id, title, status) VALUES (?, ?, ?, 'planned')",
            (project_id, ph.id, ph.title),
        )
        for task in ph.tasks:
            conn.execute(
                "INSERT OR REPLACE INTO tasks (phase_id, task_id, title, status, approved) VALUES (?, ?, ?, 'planned', 0)",
                (ph.id, task.id, task.title),
            )
    conn.commit()
    conn.close()


def _write_plan_yaml(project_root: Path, phases: list[PlanPhase], approved: bool) -> Path:
    plan_path = project_root / STATE_DIR / "plan.yml"
    data = {
        "approved": approved,
        "phases": [
            {
                "id": ph.id,
                "title": ph.title,
                "tasks": [{"id": t.id, "title": t.title} for t in ph.tasks],
            }
            for ph in phases
        ],
    }
    plan_path.write_text(yaml.dump(data, default_flow_style=False, sort_keys=False), encoding="utf-8")
    return plan_path


def load_plan(project_root: Path) -> Optional[list[PlanPhase]]:
    """Load plan from plan.yml. Returns None if no plan exists."""
    plan_path = project_root / STATE_DIR / "plan.yml"
    if not plan_path.exists():
        return None
    data = yaml.safe_load(plan_path.read_text(encoding="utf-8")) or {}
    phases: list[PlanPhase] = []
    for ph in data.get("phases", []):
        tasks = [PlanTask(id=t["id"], title=t["title"]) for t in ph.get("tasks", [])]
        phases.append(PlanPhase(id=ph["id"], title=ph["title"], tasks=tasks))
    return phases


def is_plan_approved(project_root: Path) -> bool:
    plan_path = project_root / STATE_DIR / "plan.yml"
    if not plan_path.exists():
        return False
    data = yaml.safe_load(plan_path.read_text(encoding="utf-8")) or {}
    return bool(data.get("approved", False))


def approve_plan(project_root: Path) -> None:
    """Mark plan as approved in plan.yml and set all phases to 'approved' in DB."""
    phases = load_plan(project_root)
    if phases is None:
        raise RuntimeError("No plan found. Run 'sw plan generate' first.")
    _write_plan_yaml(project_root, phases, approved=True)

    project_id = _get_or_create_project_id(project_root)
    conn = connect(project_root)
    conn.execute(
        "UPDATE phases SET status = 'approved' WHERE project_id = ?", (project_id,)
    )
    conn.commit()
    conn.close()
