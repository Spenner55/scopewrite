"""Blueprint generation — dispatches to claude-code, codex, ollama, or anthropic."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Iterator, Optional

import yaml

from scopewrite.state import STATE_DIR

if TYPE_CHECKING:
    from scopewrite.config import AgentConfig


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

VALID_GENERATORS = frozenset({"anthropic", "claude-code", "codex", "ollama"})
VALID_CODEX_REASONING_EFFORTS = frozenset({"minimal", "low", "medium", "high", "xhigh"})


def _validate_generator(generator: str) -> None:
    if generator not in VALID_GENERATORS:
        raise ValueError(
            f"Invalid generator {generator!r}. "
            f"Allowed values: {', '.join(sorted(VALID_GENERATORS))}"
        )


def validate_codex_reasoning_effort(reasoning_effort: Optional[str]) -> Optional[str]:
    if reasoning_effort is None:
        return None
    normalized = reasoning_effort.strip().lower()
    if not normalized:
        return None
    if normalized not in VALID_CODEX_REASONING_EFFORTS:
        raise ValueError(
            f"Invalid Codex reasoning effort {reasoning_effort!r}. "
            f"Allowed values: {', '.join(sorted(VALID_CODEX_REASONING_EFFORTS))}"
        )
    return normalized


def load_intake(project_root: Path) -> Optional[IntakeData]:
    """Load intake.yml from a project's state directory."""
    intake_path = project_root / STATE_DIR / "intake.yml"
    if not intake_path.exists():
        return None
    raw = yaml.safe_load(intake_path.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("intake.yml: expected a YAML mapping at the top level.")
    app = raw.get("app", {})
    if not isinstance(app, dict):
        raise ValueError("intake.yml: 'app' must be a YAML mapping.")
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


def _stream_claude_code(system_prompt: str, user_prompt: str, cmd: str) -> Iterator[str]:
    """Stream output from the Claude Code CLI (subscription-based, no API tokens)."""
    from rich.live import Live
    from rich.spinner import Spinner
    from rich.text import Text

    full_prompt = f"{system_prompt}\n\n{user_prompt}"

    command = [cmd, "-p", full_prompt]
    print(f"Running Claude Code CLI: {' '.join(command)}")

    try:
        proc = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
    except FileNotFoundError:
        raise RuntimeError(
            f"Claude Code CLI not found: '{cmd}'\n"
            "Install it: npm install -g @anthropic-ai/claude-code"
        )
    assert proc.stdout is not None
    assert proc.stderr is not None

    # Drain stderr on a background thread to prevent pipe-buffer deadlock when
    # the child emits >64 KB of stderr while we are still reading stdout.
    stderr_buf = io.StringIO()

    def _drain_stderr() -> None:
        for chunk in iter(lambda: proc.stderr.read(4096), ""):  # type: ignore[union-attr]
            stderr_buf.write(chunk)

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    stderr_thread.start()

    start = time.time()
    spinner = Spinner("dots", style="cyan")

    with Live(spinner, refresh_per_second=10, transient=True) as live:
        for line in proc.stdout:
            elapsed = time.time() - start
            spinner.text = Text(f" Generating… {elapsed:.1f}s", style="cyan")
            live.update(spinner)
            yield line

    proc.wait()
    stderr_thread.join()
    if proc.returncode != 0:
        stderr = stderr_buf.getvalue().strip()
        raise RuntimeError(f"claude exited {proc.returncode}: {stderr}")


def _stream_codex(
    system_prompt: str,
    user_prompt: str,
    cmd: str,
    model: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
) -> Iterator[str]:
    """Run Codex CLI in a temp dir and yield the generated output.md content."""
    codex_model = model.strip() if model and model.strip() else None
    codex_reasoning_effort = validate_codex_reasoning_effort(reasoning_effort)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir_path = Path(tmpdir)
        instructions = tmpdir_path / "instructions.md"
        output_file = tmpdir_path / "output.md"

        instructions.write_text(
            f"CONTEXT:\n{system_prompt}\n\nTASK:\n{user_prompt}\n\n"
            "Return your complete response as a well-formatted markdown document.",
            encoding="utf-8",
        )

        task = (
            "Read 'instructions.md' and return a complete markdown document response. "
            "Follow all instructions exactly."
        )

        command = [
            cmd,
            "exec",
            "--skip-git-repo-check",
            "--sandbox",
            "workspace-write",
        ]
        if codex_model:
            command += ["--model", codex_model]
        if codex_reasoning_effort:
            command += [
                "-c",
                f"model_reasoning_effort={json.dumps(codex_reasoning_effort)}",
            ]
        command += ["--output-last-message", str(output_file), task]
        print(f"Running Codex CLI: {' '.join(command)}")

        try:
            result = subprocess.run(
                command,
                cwd=tmpdir,
                capture_output=True,
                text=True,
                timeout=180,
            )
        except FileNotFoundError:
            raise RuntimeError(
                f"Codex CLI not found: '{cmd}'\n"
                "Install it: npm install -g @openai/codex"
            )

        if output_file.exists():
            yield output_file.read_text(encoding="utf-8")
        elif result.returncode != 0:
            raise RuntimeError(
                f"codex exited {result.returncode} without writing output.md.\n"
                f"stderr: {result.stderr[:400]}"
            )
        elif result.stdout.strip():
            yield result.stdout
        else:
            raise RuntimeError(
                f"codex produced no output (exit {result.returncode}).\n"
                f"stderr: {result.stderr[:400]}"
            )


_OLLAMA_NUM_CTX = 32768


def _stream_ollama(system_prompt: str, user_prompt: str, host: str, model: str) -> Iterator[str]:
    """Stream tokens from a local Ollama instance with a live status display."""
    from scopewrite.ollama_status import (
        OllamaStatusDisplay,
        PHASE_GENERATING,
        PHASE_LOADING,
    )

    url = f"{host.rstrip('/')}/api/generate"
    payload = json.dumps({
        "model": model,
        "system": system_prompt,
        "prompt": user_prompt,
        "stream": True,
        "think": False,
        "options": {"num_ctx": _OLLAMA_NUM_CTX},
    }).encode()

    req = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}
    )

    # Reasoning models (qwen3, deepseek-r1, …) emit their chain-of-thought
    # inline inside <think>…</think>; track that span so the panel can show a
    # distinct "Reasoning" phase while it streams.
    in_think = False

    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            with OllamaStatusDisplay(model, host, context_size=_OLLAMA_NUM_CTX) as status:
                status.set_phase(PHASE_LOADING)
                for raw_line in resp:
                    if not raw_line.strip():
                        continue
                    chunk = json.loads(raw_line.decode())
                    token = chunk.get("response", "")
                    if token:
                        if "<think>" in token:
                            in_think = True
                        status.record_chunk(raw_bytes=len(raw_line), reasoning=in_think)
                        if "</think>" in token:
                            in_think = False
                            status.set_phase(PHASE_GENERATING)
                        yield token
                    if chunk.get("done"):
                        status.finish(
                            eval_count=chunk.get("eval_count", 0),
                            eval_duration_ns=chunk.get("eval_duration", 0),
                            load_duration_ns=chunk.get("load_duration", 0),
                            total_duration_ns=chunk.get("total_duration", 0),
                        )
                        break
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Cannot reach Ollama at {host}.\n"
            "Make sure Ollama is running: ollama serve"
        ) from exc
    except Exception as exc:
        raise RuntimeError(f"Ollama error: {exc}") from exc


def _stream_anthropic(system_prompt: str, user_prompt: str, model: str, max_tokens: int) -> Iterator[str]:
    """Stream tokens from the Anthropic API (requires ANTHROPIC_API_KEY)."""
    try:
        import anthropic
    except ImportError as exc:
        raise RuntimeError(
            "The 'anthropic' package is required for the 'anthropic' generator.\n"
            "Install it: pip install anthropic"
        ) from exc

    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set.\n"
            "Set it or switch generator to 'claude-code', 'codex', or 'ollama' in config."
        )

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
        raise RuntimeError("Anthropic API rate limit hit. Wait a moment and retry.") from exc
    except anthropic.APIConnectionError as exc:
        raise RuntimeError("Cannot reach Anthropic API. Check your internet connection.") from exc
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"Anthropic API error: {exc}") from exc


def stream_generation(
    system_prompt: str,
    user_prompt: str,
    generator: str,
    agent_cfg: "Optional[AgentConfig]" = None,
    model: "Optional[str]" = None,
    max_tokens: int = 4096,
    codex_model: Optional[str] = None,
    codex_reasoning_effort: Optional[str] = None,
) -> Iterator[str]:
    """Dispatch a one-shot generation to the configured backend."""
    _validate_generator(generator)

    if agent_cfg is None:
        claude_cmd, codex_cmd, ollama_host, ollama_model = (
            "claude", "codex", "http://localhost:11434", "llama3"
        )
    else:
        claude_cmd = agent_cfg.claude_code_cmd
        codex_cmd = agent_cfg.codex_cmd
        ollama_host = agent_cfg.ollama_host
        ollama_model = agent_cfg.ollama_model

    if generator == "claude-code":
        yield from _stream_claude_code(system_prompt, user_prompt, claude_cmd)
    elif generator == "codex":
        yield from _stream_codex(
            system_prompt,
            user_prompt,
            codex_cmd,
            model=codex_model,
            reasoning_effort=codex_reasoning_effort,
        )
    elif generator == "ollama":
        yield from _stream_ollama(system_prompt, user_prompt, ollama_host, ollama_model)
    else:
        if not model:
            raise RuntimeError(
                "No model set for the 'anthropic' generator.\n"
                "Set the matching *_anthropic_model in ~/.scopewrite/config.yml or use --claude."
            )
        yield from _stream_anthropic(system_prompt, user_prompt, model, max_tokens)


def stream_blueprint(
    spec: BlueprintSpec,
    intake: IntakeData,
    generator: str,
    agent_cfg: "Optional[AgentConfig]" = None,
    model: "Optional[str]" = None,
    max_tokens: int = 4096,
    codex_model: Optional[str] = None,
    codex_reasoning_effort: Optional[str] = None,
) -> Iterator[str]:
    """Dispatch blueprint generation to the configured backend."""
    yield from stream_generation(
        _build_system_prompt(intake),
        spec.prompt,
        generator,
        agent_cfg=agent_cfg,
        model=model,
        max_tokens=max_tokens,
        codex_model=codex_model,
        codex_reasoning_effort=codex_reasoning_effort,
    )


def save_blueprint(project_root: Path, filename: str, content: str) -> Path:
    """Write blueprint content to .scopewrite/blueprints/<filename>."""
    bp_dir = project_root / STATE_DIR / "blueprints"
    bp_dir.mkdir(parents=True, exist_ok=True)
    bp_file = bp_dir / filename
    bp_file.write_text(content, encoding="utf-8")
    return bp_file


def blueprint_exists(project_root: Path, filename: str) -> bool:
    return (project_root / STATE_DIR / "blueprints" / filename).exists()
