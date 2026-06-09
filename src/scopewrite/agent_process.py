"""Agent process layer: stdin bridge for agent command-approval prompts."""

from __future__ import annotations

import json
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal, Protocol, runtime_checkable


@dataclass
class ApprovalRequest:
    agent: Literal["claude-code", "codex"]
    prompt_text: str
    command: str | None
    cwd: str | None
    risk: Literal["normal", "elevated", "unknown"]
    approve_response: str
    deny_response: str


@runtime_checkable
class ApprovalPromptDetector(Protocol):
    agent: str

    def inspect_output(self, chunk: str) -> ApprovalRequest | None: ...
    def inspect_event(self, event: dict[str, Any]) -> ApprovalRequest | None: ...


class ApprovalTimeoutError(RuntimeError):
    """Raised when the user does not respond to an approval prompt within the timeout."""


class UnknownPromptError(RuntimeError):
    """Raised when the process appears to request input that cannot be classified."""


class RunTimeoutError(RuntimeError):
    """Raised when the agent process exceeds its total run-time limit."""


class NonInteractiveApprovalError(RuntimeError):
    """Raised when an approval prompt appears during a non-interactive (CI/piped) run."""


# ---------------------------------------------------------------------------
# ClaudeApprovalDetector
# ---------------------------------------------------------------------------

_ELEVATED_TERMS: frozenset[str] = frozenset([
    "sudo",
    "rm -rf",
    "chmod",
    "chown",
    "pip install",
    "pip3 install",
    "npm install",
    "npm ci",
    "apt-get",
    "apt install",
    "brew install",
    "curl",
    "wget",
    "pkill",
    "killall",
    "dd ",
    "mkfs",
    "export ",
    "> /",
    ">> /",
])

# Conservative: requires both approval language AND visible choice markers.
_APPROVAL_TEXT_RE = re.compile(
    r"\b(?:allow|approve|permit)\b.*\b(?:command|script|bash|shell|tool)\b"
    r"|\bDo you want to (?:run|allow|execute)\b"
    r"|\bwants to run\b"
    r"|\bClaude wants to\b",
    re.IGNORECASE | re.DOTALL,
)
_CHOICE_RE = re.compile(
    r"\[y/N\]|\[Y/n\]|\[yes/no\]"
    r"|\[1\].*[Aa]llow"
    r"|\bEnter \d\b",
    re.IGNORECASE,
)
_BORDER_RE = re.compile(r"^[─═╔╗╚╝║│\s]*$")
_CHOICE_LINE_RE = re.compile(r"^\s*[\[\(]|\[y/N\]|\[Y/n\]", re.IGNORECASE)


def _classify_risk(command: str | None) -> Literal["normal", "elevated", "unknown"]:
    if command is None:
        return "unknown"
    lower = command.lower()
    for term in _ELEVATED_TERMS:
        if term in lower:
            return "elevated"
    return "normal"


def _extract_command_from_chunk(chunk: str) -> str | None:
    """Extract the most likely command line from an approval prompt chunk.

    Prefers indented lines (typical command display), then falls back to any
    non-meta, non-approval-language line.
    """
    lines = chunk.splitlines()

    # First pass: prefer indented lines (Claude Code typically indents the command)
    for line in lines:
        if line and line[0] in (" ", "\t"):
            stripped = line.strip()
            if stripped and not _choice_line_looks_like_meta(stripped):
                return stripped

    # Second pass: first non-meta, non-approval-language line
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if _choice_line_looks_like_meta(stripped):
            continue
        if _BORDER_RE.match(stripped):
            continue
        if stripped.endswith("?") or stripped.endswith(":"):
            continue
        if _APPROVAL_TEXT_RE.search(stripped):
            continue
        if len(stripped) >= 2:
            return stripped
    return None


def _choice_line_looks_like_meta(line: str) -> bool:
    if _CHOICE_LINE_RE.match(line):
        return True
    if re.search(r"\[y/N\]|\[Y/n\]|\[1\]|\[2\]|\[3\]", line, re.IGNORECASE):
        return True
    return False


class ClaudeApprovalDetector:
    """Detects Claude Code command-approval prompts from text output and structured events."""

    agent = "claude-code"

    _PERMISSION_EVENT_TYPES: frozenset[str] = frozenset({"permission_request", "approve_or_deny"})

    def inspect_output(self, chunk: str) -> ApprovalRequest | None:
        """Conservative text-pattern detection: requires both approval language and choices."""
        if not _APPROVAL_TEXT_RE.search(chunk):
            return None
        if not _CHOICE_RE.search(chunk):
            return None

        command = _extract_command_from_chunk(chunk)
        risk = _classify_risk(command)
        approve_resp, deny_resp = self._detect_response_pair(chunk)

        return ApprovalRequest(
            agent="claude-code",
            prompt_text=chunk.strip(),
            command=command,
            cwd=None,
            risk=risk,
            approve_response=approve_resp,
            deny_response=deny_resp,
        )

    def inspect_event(self, event: dict[str, Any]) -> ApprovalRequest | None:
        """Detect structured Claude Code permission events from stream-json output."""
        if event.get("type") not in self._PERMISSION_EVENT_TYPES:
            return None

        command = event.get("command") or (event.get("tool_input") or {}).get("command")
        cwd = event.get("cwd")
        risk = _classify_risk(command)

        return ApprovalRequest(
            agent="claude-code",
            prompt_text=str(event),
            command=command,
            cwd=cwd,
            risk=risk,
            approve_response="1\n",
            deny_response="3\n",
        )

    @staticmethod
    def _detect_response_pair(chunk: str) -> tuple[str, str]:
        if re.search(r"\[1\].*[Aa]llow", chunk) and re.search(r"\[3\].*[Dd]eny", chunk):
            return "1\n", "3\n"
        return "y\n", "n\n"


# ---------------------------------------------------------------------------
# CodexApprovalDetector
# ---------------------------------------------------------------------------

_CODEX_APPROVAL_TEXT_RE = re.compile(
    r"\bcodex\s+(?:wants|is\s+going)\s+to\b"
    r"|\bApprove\s+(?:command|running)\b"
    r"|\bRun\s+command\?",
    re.IGNORECASE | re.DOTALL,
)
_CODEX_CHOICE_RE = re.compile(
    r"\[y/N\]|\[Y/n\]|\[yes/no\]"
    r"|\bApprove\b.*\bDeny\b"
    r"|\(y/n\)",
    re.IGNORECASE,
)


class CodexApprovalDetector:
    """Detects Codex command-approval prompts from text output and structured events."""

    agent = "codex"

    _PERMISSION_EVENT_TYPES: frozenset[str] = frozenset({"exec_approval", "command_approval"})

    def inspect_output(self, chunk: str) -> ApprovalRequest | None:
        if not _CODEX_APPROVAL_TEXT_RE.search(chunk):
            return None
        if not _CODEX_CHOICE_RE.search(chunk):
            return None

        command = _extract_command_from_chunk(chunk)
        risk = _classify_risk(command)

        return ApprovalRequest(
            agent="codex",
            prompt_text=chunk.strip(),
            command=command,
            cwd=None,
            risk=risk,
            approve_response="y\n",
            deny_response="n\n",
        )

    def inspect_event(self, event: dict[str, Any]) -> ApprovalRequest | None:
        if event.get("type") not in self._PERMISSION_EVENT_TYPES:
            return None

        command = event.get("command") or (event.get("exec") or {}).get("command")
        cwd = event.get("cwd")
        risk = _classify_risk(command)

        return ApprovalRequest(
            agent="codex",
            prompt_text=str(event),
            command=command,
            cwd=cwd,
            risk=risk,
            approve_response="y\n",
            deny_response="n\n",
        )


def _stdout_reader(proc: subprocess.Popen[bytes], chunk_queue: queue.Queue[bytes | None]) -> None:
    """Background thread: read stdout in available chunks, push to queue."""
    assert proc.stdout is not None
    try:
        while True:
            chunk = proc.stdout.read1(4096)  # type: ignore[attr-defined]
            if not chunk:
                break
            chunk_queue.put(chunk)
    finally:
        chunk_queue.put(None)


def _terminate_process(proc: subprocess.Popen) -> None:
    """Gracefully terminate then kill a subprocess."""
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def _run_approval_callback(
    req: ApprovalRequest,
    callback: Callable[[ApprovalRequest], bool],
    timeout_seconds: int,
    default_response: Literal["deny", "approve"],
) -> bool:
    """
    Invoke the approval callback in a thread with a timeout.

    If the callback does not return within timeout_seconds, the default_response
    policy is applied. Raises ApprovalTimeoutError so callers can record it.
    """
    result: list[bool] = []
    exc_holder: list[BaseException] = []

    def _run() -> None:
        try:
            result.append(callback(req))
        except Exception as e:  # noqa: BLE001
            exc_holder.append(e)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    thread.join(timeout=timeout_seconds)

    if thread.is_alive():
        raise ApprovalTimeoutError(
            f"Approval prompt timed out after {timeout_seconds}s "
            f"(agent={req.agent}, command={req.command!r}). "
            f"Applying default response: {default_response}."
        )

    if exc_holder:
        raise exc_holder[0]  # type: ignore[misc]

    return result[0] if result else (default_response == "approve")


def run_agent_process(
    cmd: list[str],
    cwd: Path,
    detectors: list[ApprovalPromptDetector],
    approval_callback: Callable[[ApprovalRequest], bool],
    *,
    bridge_enabled: bool = True,
    approval_prompt_timeout_seconds: int = 300,
    approval_unknown_prompt_policy: Literal["fail", "wait"] = "fail",
    approval_default_response: Literal["deny", "approve"] = "deny",
    output_callback: Callable[[str], None] | None = None,
    run_timeout_seconds: int | None = None,
    non_interactive: bool = False,
) -> tuple[int, list[str]]:
    """
    Run an agent subprocess with an optional stdin bridge for approval prompts.

    Streams stdout, detects approval prompts via detectors, and calls
    approval_callback when one is found. Writes the approve or deny response
    to the child's stdin.

    Returns (exit_code, output_chunks) where output_chunks are the raw text
    lines/fragments emitted by the process plus audit lines injected by this layer.

    Raises ApprovalTimeoutError if the user does not respond within
    approval_prompt_timeout_seconds (after terminating the process).
    Raises UnknownPromptError if approval_unknown_prompt_policy="fail" and the
    process stalls on unclassified input.
    """
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    chunk_queue: queue.Queue[bytes | None] = queue.Queue()
    reader = threading.Thread(target=_stdout_reader, args=(proc, chunk_queue), daemon=True)
    reader.start()

    chunks: list[str] = []
    buf = ""  # partial-line accumulator
    early_exit = False
    run_timed_out = [False]

    if run_timeout_seconds is not None:
        def _run_timeout_watcher() -> None:
            time.sleep(run_timeout_seconds)
            if proc.poll() is None:
                _terminate_process(proc)
                run_timed_out[0] = True

        _timer = threading.Thread(target=_run_timeout_watcher, daemon=True)
        _timer.start()

    def _add_chunk(text: str) -> None:
        chunks.append(text)
        if output_callback is not None:
            output_callback(text)

    def _flush_stdin(text: str) -> None:
        if proc.stdin and not proc.stdin.closed:
            try:
                proc.stdin.write(text.encode())
                proc.stdin.flush()
            except (BrokenPipeError, OSError):
                pass

    def _close_stdin() -> None:
        if proc.stdin and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except OSError:
                pass

    timeout_error: ApprovalTimeoutError | None = None
    non_interactive_error: NonInteractiveApprovalError | None = None

    try:
        while True:
            try:
                raw = chunk_queue.get(timeout=0.05)
            except queue.Empty:
                if proc.poll() is not None and chunk_queue.empty():
                    break
                continue

            if raw is None:
                # stdout closed
                if buf:
                    _add_chunk(buf)
                break

            text = raw.decode("utf-8", errors="replace")
            buf += text

            if not bridge_enabled or not detectors:
                # Pass through without inspection
                _add_chunk(buf)
                buf = ""
                continue

            # Process complete lines and keep the partial tail in buf.
            # Also check the partial tail for prompt patterns (prompts often
            # omit the trailing newline).
            while True:
                newline_pos = buf.find("\n")
                if newline_pos == -1:
                    # No complete line yet; inspect partial buffer for prompts
                    approval_req = _inspect_chunk(buf, detectors)
                    if approval_req is not None:
                        _add_chunk(buf)
                        buf = ""
                        if non_interactive:
                            non_interactive_error = NonInteractiveApprovalError(
                                f"Approval prompt received in non-interactive mode "
                                f"(agent={approval_req.agent}, command={approval_req.command!r}). "
                                f"Auto-denied. To allow interactive approvals, run from an interactive terminal. "
                                f"To suppress approval prompts, use a non-interactive permission mode "
                                f"(e.g. bypassPermissions)."
                            )
                            _add_chunk(
                                f"[approval auto-denied: non-interactive] "
                                f"agent={approval_req.agent} risk={approval_req.risk} "
                                f"command={approval_req.command!r} reason=non-interactive\n"
                            )
                            _flush_stdin(approval_req.deny_response)
                            _close_stdin()
                            _terminate_process(proc)
                            early_exit = True
                        else:
                            approved, timeout_error = _handle_approval(
                                approval_req,
                                approval_callback,
                                approval_prompt_timeout_seconds,
                                approval_default_response,
                            )
                            response = (
                                approval_req.approve_response
                                if approved
                                else approval_req.deny_response
                            )
                            audit = (
                                f"[approval requested] agent={approval_req.agent} "
                                f"risk={approval_req.risk} command={approval_req.command!r}\n"
                            )
                            _add_chunk(audit)
                            if timeout_error is not None:
                                _add_chunk(
                                    f"[approval timed out] command={approval_req.command!r}\n"
                                )
                            elif approved:
                                _add_chunk(f"[approval approved] command={approval_req.command!r}\n")
                            else:
                                _add_chunk(f"[approval denied by user] command={approval_req.command!r}\n")
                            _flush_stdin(response)
                            if not approved or timeout_error is not None:
                                _close_stdin()
                                _terminate_process(proc)
                                early_exit = True
                    break

                line = buf[: newline_pos + 1]
                buf = buf[newline_pos + 1 :]
                _add_chunk(line)

                approval_req = _inspect_chunk(line, detectors)
                if approval_req is not None:
                    if non_interactive:
                        non_interactive_error = NonInteractiveApprovalError(
                            f"Approval prompt received in non-interactive mode "
                            f"(agent={approval_req.agent}, command={approval_req.command!r}). "
                            f"Auto-denied. To allow interactive approvals, run from an interactive terminal. "
                            f"To suppress approval prompts, use a non-interactive permission mode "
                            f"(e.g. bypassPermissions)."
                        )
                        _add_chunk(
                            f"[approval auto-denied: non-interactive] "
                            f"agent={approval_req.agent} risk={approval_req.risk} "
                            f"command={approval_req.command!r} reason=non-interactive\n"
                        )
                        _flush_stdin(approval_req.deny_response)
                        _close_stdin()
                        _terminate_process(proc)
                        early_exit = True
                        break
                    else:
                        approved, timeout_error = _handle_approval(
                            approval_req,
                            approval_callback,
                            approval_prompt_timeout_seconds,
                            approval_default_response,
                        )
                        response = (
                            approval_req.approve_response
                            if approved
                            else approval_req.deny_response
                        )
                        audit = (
                            f"[approval requested] agent={approval_req.agent} "
                            f"risk={approval_req.risk} command={approval_req.command!r}\n"
                        )
                        _add_chunk(audit)
                        if timeout_error is not None:
                            _add_chunk(
                                f"[approval timed out] command={approval_req.command!r}\n"
                            )
                        elif approved:
                            _add_chunk(f"[approval approved] command={approval_req.command!r}\n")
                        else:
                            _add_chunk(f"[approval denied by user] command={approval_req.command!r}\n")
                        _flush_stdin(response)
                        if not approved or timeout_error is not None:
                            _close_stdin()
                            _terminate_process(proc)
                            early_exit = True
                            break

            if early_exit:
                # Drain remaining queue output into chunks before returning
                while True:
                    try:
                        remainder = chunk_queue.get_nowait()
                    except queue.Empty:
                        break
                    if remainder is not None:
                        _add_chunk(remainder.decode("utf-8", errors="replace"))
                break

    finally:
        _close_stdin()
        reader.join(timeout=5)

    if not early_exit:
        proc.wait()

    if non_interactive_error is not None:
        raise non_interactive_error

    if timeout_error is not None:
        raise timeout_error

    if run_timed_out[0]:
        raise RunTimeoutError(f"Agent timed out after {run_timeout_seconds}s")

    return proc.returncode, chunks


def _inspect_chunk(
    text: str,
    detectors: list[ApprovalPromptDetector],
) -> ApprovalRequest | None:
    """Try JSON event detection then text detection. Return first match or None."""
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            event = json.loads(stripped)
            for detector in detectors:
                req = detector.inspect_event(event)
                if req is not None:
                    return req
        except json.JSONDecodeError:
            pass

    for detector in detectors:
        req = detector.inspect_output(text)
        if req is not None:
            return req

    return None


def _handle_approval(
    req: ApprovalRequest,
    callback: Callable[[ApprovalRequest], bool],
    timeout_seconds: int,
    default_response: Literal["deny", "approve"],
) -> tuple[bool, ApprovalTimeoutError | None]:
    """
    Call the approval callback. Returns (approved, timeout_error_or_None).
    On timeout, applies default_response and returns the error for the caller to raise later.
    """
    try:
        approved = _run_approval_callback(req, callback, timeout_seconds, default_response)
        return approved, None
    except ApprovalTimeoutError as e:
        return default_response == "approve", e
