"""Phase + task plan generation."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator, Optional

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


@dataclass
class ScopedPlan:
    path: Path
    phases: list[PlanPhase]
    source_blueprint: Optional[str] = None
    approved: bool = False


PLANS_SUBDIR = "plans"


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


def load_single_blueprint(project_root: Path, filename: str) -> dict[str, str]:
    """Return {filename: content} for one blueprint in .scopewrite/blueprints/.

    Raises FileNotFoundError if the blueprint file does not exist.
    """
    bp_dir = project_root / STATE_DIR / "blueprints"
    bp_file = bp_dir / filename
    if not bp_file.is_file():
        available = sorted(p.name for p in bp_dir.glob("*.md")) if bp_dir.exists() else []
        hint = f" Available: {', '.join(available)}" if available else ""
        raise FileNotFoundError(f"Blueprint '{filename}' not found in {bp_dir}.{hint}")
    return {filename: bp_file.read_text(encoding="utf-8")}


def blueprint_slug(filename: str) -> str:
    """Derive a filesystem/id-safe slug from a blueprint filename (product.md → product)."""
    stem = Path(filename).stem.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", stem).strip("-")
    if not slug:
        raise ValueError(f"Cannot derive a slug from blueprint filename {filename!r}.")
    return slug


def plans_dir(project_root: Path) -> Path:
    return project_root / STATE_DIR / PLANS_SUBDIR


def scoped_plan_path(project_root: Path, slug: str) -> Path:
    return plans_dir(project_root) / f"{slug}.yml"


def prefix_plan_ids(phases: list[PlanPhase], slug: str) -> list[PlanPhase]:
    """Return a copy of phases with phase/task ids prefixed by the scope slug.

    Keeps scoped task ids (e.g. product-p1-t1) from colliding with the main
    plan's ids in .scopewrite/tasks/ and .scopewrite/prompts/.
    """
    prefixed: list[PlanPhase] = []
    for ph in phases:
        prefixed.append(
            PlanPhase(
                id=f"{slug}-{ph.id}",
                title=ph.title,
                tasks=[PlanTask(id=f"{slug}-{t.id}", title=t.title) for t in ph.tasks],
            )
        )
    return prefixed


def save_scoped_plan(
    project_root: Path,
    phases: list[PlanPhase],
    source_blueprint: str,
    approved: bool = False,
) -> Path:
    """Write a scoped plan to .scopewrite/plans/<slug>.yml. Does not touch plan.yml or the DB."""
    slug = blueprint_slug(source_blueprint)
    path = scoped_plan_path(project_root, slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "approved": approved,
        "source_blueprint": source_blueprint,
        "phases": [
            {
                "id": ph.id,
                "title": ph.title,
                "tasks": [{"id": t.id, "title": t.title} for t in ph.tasks],
            }
            for ph in phases
        ],
    }
    path.write_text(yaml.dump(data, default_flow_style=False, sort_keys=False), encoding="utf-8")
    return path


def resolve_scoped_plan_path(project_root: Path, plan_arg: str) -> Path:
    """Resolve a --plan argument to a scoped plan file.

    Accepts an absolute path, a path relative to the project root, or a bare
    name resolved in .scopewrite/plans/ (with or without the .yml suffix).
    """
    p = Path(plan_arg)
    candidates: list[Path] = []
    if p.is_absolute():
        candidates.append(p)
    else:
        candidates.append(project_root / p)
        name = p.name if p.suffix in (".yml", ".yaml") else f"{p.name}.yml"
        candidates.append(plans_dir(project_root) / name)
    for cand in candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError(
        f"Scoped plan '{plan_arg}' not found. "
        f"Generate one with: sw plan generate --blueprint <name>.md"
    )


def load_scoped_plan(plan_path: Path) -> ScopedPlan:
    """Load a scoped plan file written by save_scoped_plan."""
    raw = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{plan_path.name}: expected a YAML mapping at the top level.")
    phases = _build_phases(raw.get("phases", []), source=plan_path.name)
    source = raw.get("source_blueprint")
    return ScopedPlan(
        path=plan_path,
        phases=phases,
        source_blueprint=source if isinstance(source, str) and source else None,
        approved=bool(raw.get("approved", False)),
    )


def list_scoped_plans(project_root: Path) -> list[ScopedPlan]:
    """Return all scoped plans in .scopewrite/plans/, sorted by filename."""
    pdir = plans_dir(project_root)
    if not pdir.exists():
        return []
    plans: list[ScopedPlan] = []
    for yml_file in sorted(pdir.glob("*.yml")):
        plans.append(load_scoped_plan(yml_file))
    return plans


def has_approved_scoped_plan(project_root: Path) -> bool:
    return any(p.approved for p in list_scoped_plans(project_root))


def scoped_plan_for_task(project_root: Path, task_id: str) -> Optional[Path]:
    """Relative path of the scoped plan containing task_id, or None for main-plan tasks."""
    phases = load_plan(project_root) or []
    if any(t.id == task_id for ph in phases for t in ph.tasks):
        return None
    for scoped in list_scoped_plans(project_root):
        if any(t.id == task_id for ph in scoped.phases for t in ph.tasks):
            return scoped.path.relative_to(project_root)
    return None


def _scoped_phase_ids(project_root: Path) -> set[str]:
    """Phase ids belonging to any scoped plan (excluded from main-plan DB resets)."""
    ids: set[str] = set()
    for plan in list_scoped_plans(project_root):
        for ph in plan.phases:
            ids.add(ph.id)
    return ids


def sync_scoped_plan_to_db(project_root: Path, plan: ScopedPlan) -> None:
    """Insert a scoped plan's phases/tasks into the DB so run/branch tooling can see them.

    Replaces only rows whose phase_id starts with this plan's slug; the main
    plan and other scoped plans are untouched.
    """
    slug = plan.path.stem
    prefix = f"{slug}-%"
    with db_transaction(project_root) as conn:
        project_id = _get_or_create_project_id_in_conn(conn, project_root)
        existing_branches = {
            row["phase_id"]: row["branch_name"]
            for row in conn.execute(
                "SELECT phase_id, branch_name FROM phases WHERE project_id = ? AND phase_id LIKE ?",
                (project_id, prefix),
            )
            if row["branch_name"]
        }
        conn.execute(
            "DELETE FROM tasks WHERE phase_id IN"
            " (SELECT phase_id FROM phases WHERE project_id = ? AND phase_id LIKE ?)",
            (project_id, prefix),
        )
        conn.execute(
            "DELETE FROM phases WHERE project_id = ? AND phase_id LIKE ?",
            (project_id, prefix),
        )
        for ph in plan.phases:
            conn.execute(
                "INSERT INTO phases (project_id, phase_id, title, status, branch_name)"
                " VALUES (?, ?, ?, 'approved', ?)",
                (project_id, ph.id, ph.title, existing_branches.get(ph.id)),
            )
            for task in ph.tasks:
                conn.execute(
                    "INSERT OR REPLACE INTO tasks (phase_id, task_id, title, status, approved)"
                    " VALUES (?, ?, ?, 'planned', 0)",
                    (ph.id, task.id, task.title),
                )


def approve_scoped_plan(project_root: Path, plan_path: Path) -> ScopedPlan:
    """Mark a scoped plan as approved in its YAML file and sync it to the DB."""
    plan = load_scoped_plan(plan_path)
    raw = yaml.safe_load(plan_path.read_text(encoding="utf-8")) or {}
    raw["approved"] = True
    plan_path.write_text(yaml.dump(raw, default_flow_style=False, sort_keys=False), encoding="utf-8")
    plan.approved = True
    sync_scoped_plan_to_db(project_root, plan)
    return plan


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


def _require_str(mapping: dict[str, Any], key: str, context: str) -> str:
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
    # Scoped plan rows (synced on 'sw plan approve --plan') must survive main-plan resets.
    scoped_ids = _scoped_phase_ids(project_root)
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
        scoped_clause = ""
        scoped_params: tuple[Any, ...] = ()
        if scoped_ids:
            placeholders = ", ".join("?" for _ in scoped_ids)
            scoped_clause = f" AND phase_id NOT IN ({placeholders})"
            scoped_params = tuple(scoped_ids)
        conn.execute(
            "DELETE FROM tasks WHERE phase_id IN"
            f" (SELECT phase_id FROM phases WHERE project_id = ?{scoped_clause})",
            (project_id, *scoped_params),
        )
        conn.execute(
            f"DELETE FROM phases WHERE project_id = ?{scoped_clause}",
            (project_id, *scoped_params),
        )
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
