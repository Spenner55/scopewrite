"""Agent adapter execution for task implementation."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Optional, Protocol, runtime_checkable

from scopewrite.agent_process import (
    ApprovalPromptDetector,
    ApprovalRequest,
    ApprovalTimeoutError,
    ClaudeApprovalDetector,
    CodexApprovalDetector,
    NonInteractiveApprovalError,
    RunTimeoutError,
    UnknownPromptError,
    run_agent_process,
)
from scopewrite.config import RouterConfig
from scopewrite.db.schema import connect, db_transaction, recover_stale_runs
from scopewrite.git_utils import (
    ensure_phase_branch,
    get_task_title,
    get_working_tree_changes,
    is_working_tree_clean,
)
from scopewrite.ledger import record as _ledger_record
from scopewrite.prompt_gen import list_generated_prompts, load_task_prompt
from scopewrite.redaction import redact, truncate_transcript
from scopewrite.router import ROUTABLE_ADAPTERS, classify_and_route
from scopewrite.state import STATE_DIR
from scopewrite.tasks import load_task


@runtime_checkable
class AgentAdapter(Protocol):
    name: str

    def check_available(self) -> bool: ...
    def build_command(self, prompt: str, cwd: Path, permission_mode: str = "acceptEdits") -> list[str]: ...


# Claude Code permission modes accepted by the current CLI, plus the legacy
# "auto" alias (kept for backward compatibility — it maps to "default").
VALID_PERMISSION_MODES = frozenset(
    {"default", "plan", "acceptEdits", "bypassPermissions", "auto"}
)
_PERMISSION_MODE_ALIASES = {"auto": "default"}


def _normalize_permission_mode(permission_mode: str) -> str:
    """Resolve legacy permission-mode aliases to the canonical CLI value."""
    return _PERMISSION_MODE_ALIASES.get(permission_mode, permission_mode)


class ClaudeCodeAdapter:
    name = "claude-code"

    def __init__(self, cmd: str = "claude", model: Optional[str] = None) -> None:
        self.cmd = cmd
        self.model = model

    def check_available(self) -> bool:
        try:
            result = subprocess.run(
                [self.cmd, "--version"],
                capture_output=True,
                timeout=10,
            )
            return result.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return False

    def build_command(self, prompt: str, cwd: Path, permission_mode: str = "acceptEdits") -> list[str]:
        mode = _normalize_permission_mode(permission_mode)
        cmd = [self.cmd, "-p", "--output-format", "stream-json", "--permission-mode", mode]
        if self.model:
            cmd += ["--model", self.model]
        cmd.append(prompt)
        return cmd


class CodexAdapter:
    name = "codex"

    def __init__(
        self,
        cmd: str = "codex",
        model: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
    ) -> None:
        self.cmd = cmd
        self.model = model
        self.reasoning_effort = reasoning_effort

    def check_available(self) -> bool:
        try:
            result = subprocess.run(
                [self.cmd, "--version"],
                capture_output=True,
                timeout=10,
            )
            return result.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return False

    def build_command(self, prompt: str, cwd: Path, permission_mode: str = "acceptEdits") -> list[str]:
        # Align with the `codex exec` invocation used for blueprint/plan generation.
        # Map ScopeWrite permission modes onto Codex sandbox/approval settings:
        #   bypassPermissions -> skip all sandboxing and approvals
        #   acceptEdits       -> workspace-write sandbox, no per-command approval
        #   default/plan      -> workspace-write sandbox, model asks on risky commands
        mode = _normalize_permission_mode(permission_mode)
        cmd = [self.cmd, "exec", "--skip-git-repo-check"]
        if mode == "bypassPermissions":
            cmd.append("--dangerously-bypass-approvals-and-sandbox")
        else:
            cmd += ["--sandbox", "workspace-write"]
            if mode != "acceptEdits":
                cmd += ["-c", "approval_policy=on-request"]
        if self.model:
            cmd += ["--model", self.model]
        if self.reasoning_effort:
            # Same config override the `codex exec` blueprint/plan path uses.
            cmd += ["-c", f"model_reasoning_effort={json.dumps(self.reasoning_effort)}"]
        cmd.append(prompt)
        return cmd


def _summarize_tool_input(input_dict: dict[str, Any]) -> str:
    if not input_dict:
        return ""
    parts = []
    for k, v in list(input_dict.items())[:2]:
        v_str = str(v)
        if len(v_str) > 60:
            v_str = v_str[:57] + "..."
        parts.append(f"{k}={v_str!r}")
    suffix = ", …" if len(input_dict) > 2 else ""
    return ", ".join(parts) + suffix


def _make_console_approval_prompt(
    timeout_seconds: int,
) -> Callable[[ApprovalRequest], bool]:
    """Return a console approval callback that exits cleanly on timeout.

    Uses select.select instead of blocking input() so the callback thread does
    not linger on stdin after the timeout fires, preventing stdin theft by a
    stale thread when a later interactive prompt (e.g. commit confirmation) runs.
    """
    import select as _select

    def _prompt(req: ApprovalRequest) -> bool:
        sys.stdout.write("\nAgent requests permission to run a command.\n\n")
        sys.stdout.write(f"Agent: {req.agent}\n")
        if req.policy_reason:
            sys.stdout.write(f"Policy: {req.policy_reason}\n")
        else:
            sys.stdout.write(f"Risk: {req.risk}\n")
        if req.cwd:
            sys.stdout.write(f"Working directory: {req.cwd}\n")
        if req.command:
            sys.stdout.write(f"\nCommand:\n  {req.command}\n")
        sys.stdout.write("\n")
        sys.stdout.flush()
        sys.stdout.write("Approve? [y/N] ")
        sys.stdout.flush()
        ready, _, _ = _select.select([sys.stdin], [], [], float(timeout_seconds))
        if not ready:
            sys.stdout.write("\n")
            sys.stdout.flush()
            raise ApprovalTimeoutError(
                f"No response within {timeout_seconds}s."
            )
        answer = sys.stdin.readline().strip().lower()
        return answer in ("y", "yes")

    return _prompt


def _process_chunks(
    chunks: list[str],
    transcript_lines: list[str],
) -> None:
    """Process output chunks from run_agent_process: display Claude events and record transcripts."""
    buf = ""
    for chunk in chunks:
        buf += chunk
    # Process all accumulated text line by line
    lines = buf.splitlines(keepends=True)

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("[approval ") or stripped.startswith("[TIMEOUT"):
            out = stripped + ("\n" if not stripped.endswith("\n") else "")
            sys.stdout.write(out)
            sys.stdout.flush()
            transcript_lines.append(redact(out))
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            out = line if line.endswith("\n") else line + "\n"
            sys.stdout.write(out)
            sys.stdout.flush()
            transcript_lines.append(redact(out))
            continue
        event_type = event.get("type", "")
        if event_type == "assistant":
            for item in event.get("message", {}).get("content", []):
                if item.get("type") == "text":
                    text = item["text"]
                    sys.stdout.write(text)
                    sys.stdout.flush()
                    transcript_lines.append(redact(text))
                elif item.get("type") == "tool_use":
                    name = item.get("name", "unknown")
                    summary = _summarize_tool_input(item.get("input", {}))
                    display = f"\033[36m[tool]\033[0m {name}({summary})\n"
                    sys.stdout.write(display)
                    sys.stdout.flush()
                    transcript_lines.append(redact(f"[tool] {name}({summary})\n"))


class FakeAdapter:
    """Deterministic no-op adapter for demos and tests. Always available, always exits 0."""

    name = "fake"

    def check_available(self) -> bool:
        return True

    def build_command(self, prompt: str, cwd: Path, permission_mode: str = "acceptEdits") -> list[str]:
        return []


class ManualAdapter:
    """Prompt-export adapter. Writes the prompt to a local file instead of running an agent."""

    name = "manual"

    def check_available(self) -> bool:
        return True

    def build_command(self, prompt: str, cwd: Path, permission_mode: str = "acceptEdits") -> list[str]:
        return []


VALID_ADAPTERS = frozenset({"claude-code", "codex", "fake", "manual"})
SYNTHETIC_ADAPTERS = frozenset({"fake", "manual"})


def _get_adapter(
    adapter_name: str,
    cmd: str = "claude",
    model: Optional[str] = None,
    codex_cmd: str = "codex",
    codex_model: Optional[str] = None,
    codex_reasoning_effort: Optional[str] = None,
) -> AgentAdapter:
    if adapter_name not in VALID_ADAPTERS:
        raise RuntimeError(
            f"Unknown agent adapter '{adapter_name}'. Available: {', '.join(sorted(VALID_ADAPTERS))}"
        )
    if adapter_name == "codex":
        return CodexAdapter(
            cmd=codex_cmd, model=codex_model, reasoning_effort=codex_reasoning_effort
        )
    if adapter_name == "fake":
        return FakeAdapter()
    if adapter_name == "manual":
        return ManualAdapter()
    return ClaudeCodeAdapter(cmd=cmd, model=model)


def _run_fake_adapter(
    project_root: Path,
    task_id: str,
    prompt: str,
    transcript_path: Path,
    run_id: int,
) -> int:
    """Produce a deterministic fake transcript and record success."""
    lines = [
        "[fake] Starting task execution (fake adapter — no real agent invoked)\n",
        f"[fake] Task: {task_id}\n",
        "[fake-tool] read_file(path='src/')\n",
        "[fake-tool] edit_file(path='src/example.py')\n",
        "[fake] Task completed successfully (fake execution — no files were changed).\n",
    ]
    for line in lines:
        sys.stdout.write(line)
    sys.stdout.flush()
    content = "".join(lines)
    transcript_path.write_text(content, encoding="utf-8")
    _finish_task_run(project_root, run_id, task_id, 0)
    return 0


def _run_manual_adapter(
    project_root: Path,
    task_id: str,
    prompt: str,
    transcript_path: Path,
    run_id: int,
) -> int:
    """Export the prompt to a local file and record a placeholder transcript."""
    from scopewrite.state import STATE_DIR as _STATE_DIR

    exports_dir = project_root / _STATE_DIR / "manual-exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    ts = transcript_path.stem
    export_path = exports_dir / f"{task_id}-{ts}.txt"
    export_path.write_text(redact(prompt), encoding="utf-8")

    placeholder = (
        f"[manual] Prompt exported to: {export_path}\n"
        "[manual] Run the agent manually using the exported prompt file, "
        "then record results.\n"
    )
    sys.stdout.write(placeholder)
    sys.stdout.flush()
    transcript_path.write_text(placeholder, encoding="utf-8")
    _finish_task_run(project_root, run_id, task_id, 0)
    return 0


def _task_exists(project_root: Path, task_id: str) -> bool:
    conn = connect(project_root)
    row = conn.execute("SELECT 1 FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    conn.close()
    return row is not None


def _require_approved_task_file(project_root: Path, task_id: str) -> None:
    task = load_task(project_root, task_id)
    if task is None:
        raise RuntimeError(
            f"Task file for '{task_id}' not found. "
            "Run 'sw task create' and 'sw task approve' first."
        )
    if not task.approved:
        raise RuntimeError(
            f"Task '{task_id}' is not approved. "
            f"Run 'sw task approve {task_id}' before execution."
        )


def transcripts_dir(project_root: Path) -> Path:
    return project_root / STATE_DIR / "transcripts"


def _record_run_start(project_root: Path, task_id: str, agent: str, transcript_path: str) -> int:
    conn = connect(project_root)
    cur = conn.execute(
        "INSERT INTO runs (task_id, agent, status, transcript_path) VALUES (?, ?, 'running', ?)",
        (task_id, agent, transcript_path),
    )
    conn.commit()
    run_id = cur.lastrowid
    conn.close()
    assert run_id is not None
    return run_id


def _record_run_finish(project_root: Path, run_id: int, exit_code: int) -> None:
    status = "done" if exit_code == 0 else "failed"
    conn = connect(project_root)
    conn.execute(
        "UPDATE runs SET status = ?, exit_code = ?, finished_at = datetime('now') WHERE id = ?",
        (status, exit_code, run_id),
    )
    conn.commit()
    conn.close()


def _update_task_status(project_root: Path, task_id: str, status: str) -> None:
    conn = connect(project_root)
    if status == "in_progress":
        conn.execute(
            "UPDATE tasks SET status = ?, started_at = datetime('now') WHERE task_id = ?",
            (status, task_id),
        )
    elif status == "done":
        conn.execute(
            "UPDATE tasks SET status = ?, completed_at = datetime('now') WHERE task_id = ?",
            (status, task_id),
        )
    else:
        conn.execute("UPDATE tasks SET status = ? WHERE task_id = ?", (status, task_id))
    conn.commit()
    conn.close()


def _begin_task_run(project_root: Path, task_id: str, agent: str, transcript_path: str) -> int:
    """Atomically insert a run record and mark the task in_progress. Returns run_id."""
    with db_transaction(project_root) as conn:
        cur = conn.execute(
            "INSERT INTO runs (task_id, agent, status, transcript_path) VALUES (?, ?, 'running', ?)",
            (task_id, agent, transcript_path),
        )
        run_id = cur.lastrowid
        assert run_id is not None
        conn.execute(
            "UPDATE tasks SET status = 'in_progress', started_at = datetime('now') WHERE task_id = ?",
            (task_id,),
        )
    try:
        rel = str(Path(transcript_path).relative_to(project_root))
    except ValueError:
        rel = transcript_path
    _ledger_record(project_root, "run_started", task_id=task_id, agent=agent, artifact_path=rel)
    return run_id


def _finish_task_run(project_root: Path, run_id: int, task_id: str, exit_code: int) -> None:
    """Atomically update run status and task status at the end of a run."""
    run_status = "done" if exit_code == 0 else "failed"
    task_status = "done" if exit_code == 0 else "failed"
    with db_transaction(project_root) as conn:
        conn.execute(
            "UPDATE runs SET status = ?, exit_code = ?, finished_at = datetime('now') WHERE id = ?",
            (run_status, exit_code, run_id),
        )
        if task_status == "done":
            conn.execute(
                "UPDATE tasks SET status = 'done', completed_at = datetime('now') WHERE task_id = ?",
                (task_id,),
            )
        else:
            conn.execute(
                "UPDATE tasks SET status = 'failed' WHERE task_id = ?",
                (task_id,),
            )
    _ledger_record(
        project_root,
        "run_finished",
        task_id=task_id,
        exit_code=exit_code,
        status=run_status,
    )


def _run_is_running(project_root: Path, run_id: int) -> bool:
    """Return True if the run row is still marked 'running' (never finalized)."""
    conn = connect(project_root)
    row = conn.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
    conn.close()
    return row is not None and row["status"] == "running"


def run_task(
    project_root: Path,
    task_id: str,
    adapter_name: str = "claude-code",
    permission_mode: str = "acceptEdits",
    claude_code_cmd: str = "claude",
    codex_cmd: str = "codex",
    model: Optional[str] = None,
    codex_model: Optional[str] = None,
    timeout_seconds: Optional[int] = None,
    transcript_max_bytes: int = 5_000_000,
    bridge_enabled: bool = True,
    approval_prompt_timeout_seconds: int = 300,
    approval_unknown_prompt_policy: Literal["fail", "wait"] = "fail",
    approval_default_response: Literal["deny", "approve"] = "deny",
    approval_callback: Optional[Callable[[ApprovalRequest], bool]] = None,
    non_interactive: bool = False,
    allow_dirty: bool = False,
    require_task_approval: bool = True,
    branch_generator: str = "deterministic",
    ollama_host: str = "http://localhost:11434",
    ollama_model: str = "llama3",
    ollama_timeout_seconds: int = 300,
    router_cfg: Optional[RouterConfig] = None,
) -> int:
    """Execute a task using the specified agent adapter. Returns exit code."""
    if permission_mode not in VALID_PERMISSION_MODES:
        raise RuntimeError(
            f"Invalid permission mode '{permission_mode}'. "
            f"Supported values: {', '.join(sorted(VALID_PERMISSION_MODES))}"
        )

    if not is_working_tree_clean(project_root):
        if allow_dirty:
            sys.stdout.write(
                "\nWARNING:\nRepository contains uncommitted changes.\n"
                "Execution proceeding because --allow-dirty was specified.\n\n"
            )
            sys.stdout.flush()
        else:
            changed = get_working_tree_changes(project_root)
            file_list = "\n".join(f"- {f}" for f in changed)
            raise RuntimeError(
                f"Repository contains uncommitted changes.\n\n"
                f"Changed files:\n{file_list}\n\n"
                "ScopeWrite requires a clean working tree before task execution."
            )

    if not _task_exists(project_root, task_id):
        raise RuntimeError(
            f"Task '{task_id}' not found in the database. "
            "Ensure a plan has been saved and approved "
            "(scoped plans: sw plan approve --plan .scopewrite/plans/<name>.yml)."
        )

    # A previous run killed mid-flight (Ctrl-C, OOM) leaves a 'running' row and a
    # task stuck 'in_progress'. Repair those before starting so the new run isn't
    # blocked and the stale task is reset to 'planned'.
    recovered = recover_stale_runs(project_root)
    if recovered:
        ids = ", ".join(str(r["task_id"]) for r in recovered)
        sys.stdout.write(
            f"WARNING: Recovered {len(recovered)} stale run(s) from a previous "
            f"interrupted execution (tasks: {ids}).\n\n"
        )
        sys.stdout.flush()

    if require_task_approval:
        _require_approved_task_file(project_root, task_id)

    entries = list_generated_prompts(project_root)
    match = next(((pid, tid, path) for pid, tid, path in entries if tid == task_id), None)
    if match is None:
        raise RuntimeError(
            f"No prompt found for task '{task_id}'. Run 'sw prompts generate' first."
        )
    phase_id, _tid, prompt_path = match

    prompt = load_task_prompt(project_root, phase_id, task_id)
    if prompt is None:
        raise RuntimeError(f"Prompt file missing: {prompt_path}")

    codex_reasoning_effort: Optional[str] = None
    if router_cfg is not None and router_cfg.enabled and adapter_name in ROUTABLE_ADAPTERS:
        task_title = get_task_title(project_root, task_id) or task_id
        decision = classify_and_route(
            adapter_name,
            task_title,
            prompt,
            router_cfg,
            ollama_host,
            router_cfg.classifier_model or ollama_model,
            timeout_seconds=ollama_timeout_seconds,
        )
        if decision.source == "fallback":
            sys.stdout.write(
                f"WARNING: Difficulty routing skipped ({decision.error}).\n"
                "Falling back to the configured model.\n\n"
            )
        else:
            if adapter_name == "claude-code":
                model = decision.claude_model
                target = f"model {model}"
            else:
                codex_model = decision.codex_model or codex_model
                codex_reasoning_effort = decision.codex_reasoning_effort
                target = (
                    f"model {codex_model or '(codex default)'}, "
                    f"reasoning effort {codex_reasoning_effort}"
                )
            sys.stdout.write(f"Task difficulty: {decision.difficulty} -> {target}\n\n")
        sys.stdout.flush()

    adapter = _get_adapter(
        adapter_name,
        cmd=claude_code_cmd,
        model=model,
        codex_cmd=codex_cmd,
        codex_model=codex_model,
        codex_reasoning_effort=codex_reasoning_effort,
    )
    if adapter_name not in SYNTHETIC_ADAPTERS and not adapter.check_available():
        sys.stdout.write(
            f"\nWARNING: Agent '{adapter_name}' not found. Falling back to manual prompt export.\n"
            "Install the agent or use --adapter fake for offline demos.\n\n"
        )
        sys.stdout.flush()
        adapter_name = "manual"
        adapter = ManualAdapter()

    branch = ensure_phase_branch(
        project_root,
        phase_id,
        branch_generator=branch_generator,
        ollama_host=ollama_host,
        ollama_model=ollama_model,
        ollama_timeout_seconds=ollama_timeout_seconds,
    )
    if branch.success and branch.error:
        sys.stdout.write(f"WARNING: {branch.error}\n\n")
        sys.stdout.flush()
    if not branch.success:
        raise RuntimeError(
            f"Could not prepare a branch for phase '{phase_id}'.\n"
            f"Branch: {branch.branch_name}\n"
            f"Reason: {branch.error}\n"
            "Resolve the git issue and re-run the task."
        )
    verb = "Created" if branch.created else "Reusing"
    sys.stdout.write(f"{verb} phase branch: {branch.branch_name}\n\n")
    sys.stdout.flush()

    t_dir = transcripts_dir(project_root) / task_id
    t_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    transcript_path = t_dir / f"{ts}.txt"

    run_id = _begin_task_run(project_root, task_id, adapter.name, str(transcript_path))

    if adapter_name == "fake":
        return _run_fake_adapter(project_root, task_id, prompt, transcript_path, run_id)
    if adapter_name == "manual":
        return _run_manual_adapter(project_root, task_id, prompt, transcript_path, run_id)

    cmd = adapter.build_command(prompt, project_root, permission_mode)
    transcript_lines: list[str] = []

    try:
        if bridge_enabled:
            detectors: list[ApprovalPromptDetector]
            if adapter_name == "claude-code":
                detectors = [ClaudeApprovalDetector()]
            elif adapter_name == "codex":
                detectors = [CodexApprovalDetector()]
            else:
                detectors = []
            cb = approval_callback or _make_console_approval_prompt(
                approval_prompt_timeout_seconds
            )

            try:
                exit_code, chunks = run_agent_process(
                    cmd,
                    project_root,
                    detectors,
                    cb,
                    bridge_enabled=True,
                    approval_prompt_timeout_seconds=approval_prompt_timeout_seconds,
                    approval_unknown_prompt_policy=approval_unknown_prompt_policy,
                    approval_default_response=approval_default_response,
                    run_timeout_seconds=timeout_seconds,
                    non_interactive=non_interactive,
                )
                _process_chunks(chunks, transcript_lines)
            except NonInteractiveApprovalError as exc:
                transcript_lines.append(f"\n[NON-INTERACTIVE DENIAL: {exc}]\n")
                content = truncate_transcript("".join(transcript_lines), transcript_max_bytes)
                transcript_path.write_text(content, encoding="utf-8")
                _finish_task_run(project_root, run_id, task_id, 1)
                raise RuntimeError(str(exc)) from exc
            except RunTimeoutError as exc:
                transcript_lines.append(f"\n[TIMEOUT after {timeout_seconds}s]\n")
                content = truncate_transcript("".join(transcript_lines), transcript_max_bytes)
                transcript_path.write_text(content, encoding="utf-8")
                _finish_task_run(project_root, run_id, task_id, 1)
                raise RuntimeError(f"Agent timed out after {timeout_seconds}s") from exc
            except ApprovalTimeoutError as exc:
                transcript_lines.append(f"\n[APPROVAL TIMEOUT: {exc}]\n")
                content = truncate_transcript("".join(transcript_lines), transcript_max_bytes)
                transcript_path.write_text(content, encoding="utf-8")
                _finish_task_run(project_root, run_id, task_id, 1)
                raise RuntimeError(str(exc)) from exc
            except UnknownPromptError as exc:
                transcript_lines.append(f"\n[UNKNOWN PROMPT: {exc}]\n")
                content = truncate_transcript("".join(transcript_lines), transcript_max_bytes)
                transcript_path.write_text(content, encoding="utf-8")
                _finish_task_run(project_root, run_id, task_id, 1)
                raise RuntimeError(str(exc)) from exc
            except RuntimeError:
                raise
            except Exception as exc:
                transcript_path.write_text(f"ERROR: {exc}\n", encoding="utf-8")
                _finish_task_run(project_root, run_id, task_id, 1)
                raise RuntimeError(f"Agent execution failed: {exc}") from exc
        else:
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(project_root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                assert proc.stdout is not None
                for raw in proc.stdout:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        event = json.loads(raw)
                    except json.JSONDecodeError:
                        sys.stdout.write(raw + "\n")
                        sys.stdout.flush()
                        transcript_lines.append(redact(raw + "\n"))
                        continue

                    event_type = event.get("type", "")

                    if event_type == "assistant":
                        for item in event.get("message", {}).get("content", []):
                            if item.get("type") == "text":
                                text = item["text"]
                                sys.stdout.write(text)
                                sys.stdout.flush()
                                transcript_lines.append(redact(text))
                            elif item.get("type") == "tool_use":
                                name = item.get("name", "unknown")
                                summary = _summarize_tool_input(item.get("input", {}))
                                line = f"\033[36m[tool]\033[0m {name}({summary})\n"
                                sys.stdout.write(line)
                                sys.stdout.flush()
                                transcript_lines.append(redact(f"[tool] {name}({summary})\n"))
                    # tool_result and result events are suppressed from display

                try:
                    proc.wait(timeout=timeout_seconds)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    transcript_lines.append(f"\n[TIMEOUT after {timeout_seconds}s]\n")
                    content = truncate_transcript(
                        "".join(transcript_lines), transcript_max_bytes
                    )
                    transcript_path.write_text(content, encoding="utf-8")
                    _finish_task_run(project_root, run_id, task_id, 1)
                    raise RuntimeError(f"Agent timed out after {timeout_seconds}s")

                exit_code = proc.returncode
            except RuntimeError:
                raise
            except Exception as exc:
                transcript_path.write_text(f"ERROR: {exc}\n", encoding="utf-8")
                _finish_task_run(project_root, run_id, task_id, 1)
                raise RuntimeError(f"Agent execution failed: {exc}") from exc

        content = truncate_transcript("".join(transcript_lines), transcript_max_bytes)
        transcript_path.write_text(content, encoding="utf-8")
        _finish_task_run(project_root, run_id, task_id, exit_code)
        return exit_code
    finally:
        # Safety net for anything that bypassed the finalizers above — most
        # importantly KeyboardInterrupt/SystemExit, which are not `Exception`.
        # If the run row is still 'running', the process is exiting without
        # having recorded an outcome; mark it interrupted (130) so the DB never
        # claims a task is in progress after we're gone.
        if _run_is_running(project_root, run_id):
            _finish_task_run(project_root, run_id, task_id, 130)


def find_next_task(project_root: Path) -> Optional[str]:
    """Return the task_id of the first task with status 'planned', or None."""
    conn = connect(project_root)
    row = conn.execute(
        "SELECT task_id FROM tasks WHERE status = 'planned' ORDER BY id LIMIT 1"
    ).fetchone()
    conn.close()
    return row["task_id"] if row else None


def list_runs(project_root: Path) -> list[dict[str, Any]]:
    """Return all runs ordered by started_at descending."""
    conn = connect(project_root)
    rows = conn.execute(
        "SELECT id, task_id, agent, status, exit_code, started_at, finished_at "
        "FROM runs ORDER BY id DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]
