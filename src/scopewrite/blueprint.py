"""Blueprint generation via Claude API."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

import yaml

from scopewrite.state import STATE_DIR


@dataclass
class IntakeData:
    name: str
    idea: str
    stack_preset: str
    auth_mode: str
    billing_mode: str
    app_size: str
    deployment_target: str = "local_only"
    target_user: str = ""
    problem: str = ""
    core_workflow: str = ""


@dataclass
class BlueprintSpec:
    filename: str
    label: str
    prompt: str


BLUEPRINT_SPECS: list[BlueprintSpec] = [
    BlueprintSpec(
        filename="product.md",
        label="Product Vision",
        prompt=(
            "Write a Product Vision document for this SaaS demo app. Include:\n"
            "- One-line product pitch\n"
            "- Target user profile (who they are, what they do)\n"
            "- Core problem being solved\n"
            "- Key value proposition (2-3 bullets)\n"
            "- Definition of demo success: what must a reviewer see to be impressed\n"
            "- Explicitly out of scope for this demo (2-3 items)\n\n"
            "Keep each section tight. No filler. Under 250 words total."
        ),
    ),
    BlueprintSpec(
        filename="demo-scope.md",
        label="Demo Scope",
        prompt=(
            "Write a Demo Scope document. Include:\n"
            "- Features IN scope (numbered, one line each)\n"
            "- Features explicitly OUT of scope (brief list — stubs are ok, just note them)\n"
            "- Primary happy path: step-by-step user journey through the demo\n"
            "- Secondary path (if any): alternate scenario worth showing\n"
            "- Seed/fixture data needed so the demo has realistic content on first run\n"
            "- Acceptance criteria: specific, checkable items that define 'done'\n\n"
            "Be concrete. Each item should be actionable for a developer."
        ),
    ),
    BlueprintSpec(
        filename="frontend.md",
        label="Frontend Design",
        prompt=(
            "Write a Frontend Design document. Include:\n"
            "- Route/page list: path, component name, purpose (one line each)\n"
            "- Auth-gated vs public routes\n"
            "- Key shared components (navbar, layout, forms, tables)\n"
            "- State management approach (local state vs store)\n"
            "- API client setup and error handling pattern\n"
            "- Any important UX decisions (loading states, empty states, error messages)\n\n"
            "Use the project's stack conventions. Keep it implementer-ready."
        ),
    ),
    BlueprintSpec(
        filename="backend.md",
        label="Backend Architecture",
        prompt=(
            "Write a Backend Architecture document. Include:\n"
            "- API route list: METHOD /path — purpose (one line each, grouped by resource)\n"
            "- Request/response shape notes for the 2-3 most important endpoints\n"
            "- Middleware needed (auth, CORS, validation, error handler)\n"
            "- Core service modules and their responsibilities\n"
            "- Key business logic rules\n"
            "- Environment variables required (name and purpose)\n\n"
            "Use the project's stack conventions. Be specific about the implementation path."
        ),
    ),
    BlueprintSpec(
        filename="database.md",
        label="Database Schema",
        prompt=(
            "Write a Database Schema document. Include:\n"
            "- Model/table list with fields, types, and constraints\n"
            "- Relationships between models (one-to-many, many-to-many, etc.)\n"
            "- Indexes needed for the demo's query patterns\n"
            "- Seed data: 2-3 realistic records per key table\n"
            "- Migration notes (any special ordering or considerations)\n\n"
            "If using Prisma, write the schema in Prisma SDL syntax. "
            "Otherwise use markdown tables with SQL types. Be complete enough to implement from."
        ),
    ),
    BlueprintSpec(
        filename="testing.md",
        label="Testing Strategy",
        prompt=(
            "Write a Testing Strategy document for this demo/MVP. Include:\n"
            "- Unit test targets: which functions/modules need isolated tests and why\n"
            "- Integration test scenarios: key API routes to test end-to-end\n"
            "- Happy path E2E test: concrete user flow to automate or manually verify\n"
            "- Edge cases worth covering (choose the 3 most important)\n"
            "- Test data setup approach\n"
            "- What is explicitly NOT worth testing for an MVP (to keep scope sane)\n\n"
            "Prioritize coverage that would catch regressions. No gold-plating."
        ),
    ),
    BlueprintSpec(
        filename="security.md",
        label="Security Plan",
        prompt=(
            "Write a Security Plan for this SaaS demo. Include:\n"
            "- Auth implementation: how tokens/sessions are issued, stored, and validated\n"
            "- Input validation: where to validate and what rules to enforce\n"
            "- Secrets management: which values go in .env, naming conventions\n"
            "- Data exposure risks: what data should never be in API responses\n"
            "- CORS configuration: allowed origins and methods\n"
            "- Security items explicitly deferred (OK for a demo, not for production)\n\n"
            "Be practical. This is a demo, not a bank — note what's deferred honestly."
        ),
    ),
]

_BLUEPRINT_INDEX = {spec.filename: spec for spec in BLUEPRINT_SPECS}


def load_intake(project_root: Path) -> Optional[IntakeData]:
    """Load intake.yml from a project's state directory."""
    intake_path = project_root / STATE_DIR / "intake.yml"
    if not intake_path.exists():
        return None
    data = yaml.safe_load(intake_path.read_text(encoding="utf-8")) or {}
    app = data.get("app", {})
    return IntakeData(
        name=app.get("name", ""),
        idea=app.get("idea", ""),
        stack_preset=app.get("stack_preset", ""),
        auth_mode=app.get("auth_mode", "none"),
        billing_mode=app.get("billing_mode", "none"),
        app_size=app.get("app_size", "tiny_demo"),
        deployment_target=app.get("deployment_target", "local_only"),
        target_user=app.get("target_user", ""),
        problem=app.get("problem", ""),
        core_workflow=app.get("core_workflow", ""),
    )


def _build_system_prompt(intake: IntakeData) -> str:
    lines = [
        "You are a technical product architect writing concise, actionable planning documents"
        " for a SaaS demo app.",
        "",
        "Project context:",
        f"  App name: {intake.name}",
        f"  Idea: {intake.idea}",
        f"  Stack: {intake.stack_preset}",
        f"  Auth mode: {intake.auth_mode}",
        f"  Billing mode: {intake.billing_mode}",
        f"  App size: {intake.app_size}",
    ]
    if intake.target_user:
        lines.append(f"  Target user: {intake.target_user}")
    if intake.problem:
        lines.append(f"  Problem: {intake.problem}")
    if intake.core_workflow:
        lines.append(f"  Core workflow: {intake.core_workflow}")
    lines += [
        "",
        "Rules:",
        "- Write Markdown with clear headings.",
        "- Be specific to this app and stack — no generic placeholders.",
        "- Be concise: every sentence should be load-bearing.",
        "- Write as if briefing a developer who will implement this tomorrow.",
    ]
    return "\n".join(lines)


def stream_blueprint(
    spec: BlueprintSpec,
    intake: IntakeData,
    model: str = "claude-opus-4-8",
    max_tokens: int = 4096,
) -> Iterator[str]:
    """Stream blueprint text chunks from Claude. Raises RuntimeError on config issues."""
    try:
        import anthropic
    except ImportError as exc:
        raise RuntimeError(
            "The 'anthropic' package is required for blueprint generation.\n"
            "Install it: pip install anthropic"
        ) from exc

    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY environment variable is not set.\n"
            "Get an API key at https://console.anthropic.com/ and export it:\n"
            "  export ANTHROPIC_API_KEY=sk-ant-..."
        )

    client = anthropic.Anthropic(api_key=api_key)

    try:
        with client.messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=_build_system_prompt(intake),
            messages=[{"role": "user", "content": spec.prompt}],
        ) as stream:
            for text in stream.text_stream:
                yield text
    except anthropic.AuthenticationError as exc:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is invalid. Check the key at https://console.anthropic.com/"
        ) from exc
    except anthropic.RateLimitError as exc:
        raise RuntimeError("Claude API rate limit hit. Wait a moment and retry.") from exc
    except anthropic.APIConnectionError as exc:
        raise RuntimeError(
            "Cannot reach Anthropic API. Check your internet connection."
        ) from exc
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"Claude API error: {exc}") from exc


def save_blueprint(project_root: Path, filename: str, content: str) -> Path:
    """Write blueprint content to .scopewrite/blueprints/<filename>."""
    bp_dir = project_root / STATE_DIR / "blueprints"
    bp_dir.mkdir(parents=True, exist_ok=True)
    bp_file = bp_dir / filename
    bp_file.write_text(content, encoding="utf-8")
    return bp_file


def blueprint_exists(project_root: Path, filename: str) -> bool:
    return (project_root / STATE_DIR / "blueprints" / filename).exists()
