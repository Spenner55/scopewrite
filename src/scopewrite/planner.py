"""Phase + task plan generation."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Iterator, Optional

import yaml

from scopewrite.blueprint import (
    _stream_anthropic,
    _stream_claude_code,
    _stream_codex,
    _stream_ollama,
    _validate_generator,
    load_intake,
)
from scopewrite.config import load_config
from scopewrite.db.schema import db_transaction
from scopewrite.state import STATE_DIR, load_profile

if TYPE_CHECKING:
    from scopewrite.config import AgentConfig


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
        with db_transaction(project_root) as conn:
            rows = conn.execute("SELECT name FROM blueprints WHERE approved = 1").fetchall()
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
    generator: str,
    agent_cfg: "Optional[AgentConfig]" = None,
    model: Optional[str] = None,
    max_tokens: int = 4096,
) -> Iterator[str]:
    """Stream plan YAML from the configured generator (ollama, claude-code, codex, or anthropic)."""
    _validate_generator(generator)

    if agent_cfg is None:
        cfg = load_config(project_root)
        agent_cfg = cfg.agent
        if max_tokens == 4096:
            max_tokens = load_config(project_root).anthropic.max_tokens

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

    if generator == "claude-code":
        yield from _stream_claude_code(system_prompt, user_prompt, agent_cfg.claude_code_cmd)
    elif generator == "codex":
        yield from _stream_codex(system_prompt, user_prompt, agent_cfg.codex_cmd)
    elif generator == "ollama":
        yield from _stream_ollama(system_prompt, user_prompt, agent_cfg.ollama_host, agent_cfg.ollama_model)
    else:
        if not model:
            raise RuntimeError(
                "No model set for the 'anthropic' generator.\n"
                "Set agent.plan_anthropic_model in ~/.scopewrite/config.yml or use --ollama."
            )
        yield from _stream_anthropic(system_prompt, user_prompt, model, max_tokens)


_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")


def _validate_id(value: object, context: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{context}: 'id' must be a non-empty string, got {value!r}.")
    if not _ID_RE.match(value):
        raise ValueError(
            f"{context}: id {value!r} is invalid. "
            "IDs must start with a letter or digit and contain only letters, digits, hyphens, or underscores."
        )
    return value


def _require_str(mapping: dict, key: str, context: str) -> str:
    if key not in mapping:
        raise ValueError(f"{context}: missing required field '{key}'.")
    val = mapping[key]
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"{context}: '{key}' must be a non-empty string, got {val!r}.")
    return val


def _build_phases(raw_phases: object, source: str = "plan") -> list[PlanPhase]:
    """Build and validate PlanPhase list from raw parsed YAML data."""
    if not isinstance(raw_phases, list):
        raise ValueError(f"{source}: 'phases' must be a list.")

    phases: list[PlanPhase] = []
    seen_phase_ids: set[str] = set()
    seen_task_ids: set[str] = set()

    for i, ph in enumerate(raw_phases):
        ctx = f"{source} phase[{i}]"
        if not isinstance(ph, dict):
            raise ValueError(f"{ctx}: each phase must be a YAML mapping.")

        phase_id = _validate_id(ph.get("id"), ctx)
        if phase_id in seen_phase_ids:
            raise ValueError(f"{source}: duplicate phase id {phase_id!r}.")
        seen_phase_ids.add(phase_id)

        phase_title = _require_str(ph, "title", ctx)

        raw_tasks = ph.get("tasks", [])
        if not isinstance(raw_tasks, list):
            raise ValueError(f"{ctx}: 'tasks' must be a list.")

        tasks: list[PlanTask] = []
        for j, t in enumerate(raw_tasks):
            tctx = f"{ctx} task[{j}]"
            if not isinstance(t, dict):
                raise ValueError(f"{tctx}: each task must be a YAML mapping.")

            task_id = _validate_id(t.get("id"), tctx)
            if task_id in seen_task_ids:
                raise ValueError(f"{source}: duplicate task id {task_id!r}.")
            seen_task_ids.add(task_id)

            task_title = _require_str(t, "title", tctx)
            tasks.append(PlanTask(id=task_id, title=task_title))

        phases.append(PlanPhase(id=phase_id, title=phase_title, tasks=tasks))

    return phases


def parse_plan(yaml_text: str) -> list[PlanPhase]:
    """Parse YAML plan text into PlanPhase list. Raises ValueError on bad structure."""
    text = yaml_text.strip()

    # Strip <think>...</think> blocks produced by reasoning models (e.g. qwen3, deepseek-r1)
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()

    # Strip markdown fences regardless of language tag (```yaml, ```yml, ```, etc.)
    if "```" in text:
        lines = text.splitlines()
        filtered: list[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("```"):
                continue
            filtered.append(line)
        text = "\n".join(filtered).strip()

    # If there's preamble before the YAML, find the first "phases:" line and trim to it
    if not text.startswith("phases:"):
        idx = text.find("\nphases:")
        if idx != -1:
            text = text[idx + 1:]
        else:
            # Last resort: find "phases:" anywhere
            idx = text.find("phases:")
            if idx != -1:
                text = text[idx:]

    data = yaml.safe_load(text)

    # Handle bare list (Claude omitted the "phases:" wrapper)
    if isinstance(data, list):
        data = {"phases": data}

    if not isinstance(data, dict) or "phases" not in data:
        raise ValueError("Plan YAML must contain a 'phases' key at the top level.")

    return _build_phases(data["phases"], source="plan")


def save_plan(project_root: Path, phases: list[PlanPhase]) -> Path:
    """Persist phases+tasks to DB and write plan.yml. Returns plan.yml path."""
    _save_to_db(project_root, phases)
    return _write_plan_yaml(project_root, phases, approved=False)


def _get_or_create_project_id_in_conn(conn: sqlite3.Connection, project_root: Path) -> int:
    """Look up or insert the project row within an existing connection. No commit."""
    profile = load_profile(project_root)
    name = profile.name if profile else project_root.name
    stack = profile.stack if profile else ""
    row = conn.execute("SELECT id FROM projects WHERE name = ?", (name,)).fetchone()
    if row:
        return int(row["id"])
    cur = conn.execute("INSERT INTO projects (name, stack) VALUES (?, ?)", (name, stack))
    assert cur.lastrowid is not None
    return cur.lastrowid


def _save_to_db(project_root: Path, phases: list[PlanPhase]) -> None:
    with db_transaction(project_root) as conn:
        project_id = _get_or_create_project_id_in_conn(conn, project_root)
        # Phases are deleted and reinserted on re-save; carry over any branch
        # already created for a phase so branch metadata survives plan updates.
        existing_branches = {
            row["phase_id"]: row["branch_name"]
            for row in conn.execute(
                "SELECT phase_id, branch_name FROM phases WHERE project_id = ?",
                (project_id,),
            )
            if row["branch_name"]
        }
        conn.execute(
            "DELETE FROM tasks WHERE phase_id IN (SELECT phase_id FROM phases WHERE project_id = ?)",
            (project_id,),
        )
        conn.execute("DELETE FROM phases WHERE project_id = ?", (project_id,))
        for ph in phases:
            conn.execute(
                "INSERT INTO phases (project_id, phase_id, title, status, branch_name)"
                " VALUES (?, ?, ?, 'planned', ?)",
                (project_id, ph.id, ph.title, existing_branches.get(ph.id)),
            )
            for task in ph.tasks:
                conn.execute(
                    "INSERT OR REPLACE INTO tasks (phase_id, task_id, title, status, approved)"
                    " VALUES (?, ?, ?, 'planned', 0)",
                    (ph.id, task.id, task.title),
                )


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
    raw = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("plan.yml: expected a YAML mapping at the top level.")
    return _build_phases(raw.get("phases", []), source="plan.yml")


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

    with db_transaction(project_root) as conn:
        project_id = _get_or_create_project_id_in_conn(conn, project_root)
        conn.execute(
            "UPDATE phases SET status = 'approved' WHERE project_id = ?", (project_id,)
        )
