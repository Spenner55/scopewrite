# Manual Approval Bridge Implementation Blueprint

Last reviewed: 2026-06-09

This blueprint describes the work needed for ScopeWrite to safely handle manual approval prompts from Claude Code or Codex when an agent needs permission to run elevated or otherwise sensitive commands.

## Problem

ScopeWrite currently launches agent CLIs as subprocesses and reads their output. It does not provide an interactive stdin bridge for agent approval prompts.

Current task execution is Claude-only:

- `src/scopewrite/runner.py` only accepts `claude-code` as a run adapter.
- `ClaudeCodeAdapter.build_command()` runs Claude with `-p`, `--output-format stream-json`, and a configurable `--permission-mode`.
- `run_task()` reads stdout, parses JSON events when possible, writes a transcript, and waits for process exit.
- `stdin` is not connected to ScopeWrite approval logic.
- If a CLI waits for a prompt that requires terminal input, ScopeWrite can hang unless `agent.run_timeout_seconds` is configured.

Codex currently exists as a blueprint/plan generator path in `src/scopewrite/blueprint.py`, not as a task execution adapter.

## Goal

When Claude Code or Codex asks for approval to run a command, ScopeWrite should:

1. Detect the approval request.
2. Show the user a clear approval prompt in the ScopeWrite CLI.
3. Feed the user's response back into the agent process.
4. Continue streaming the agent output and recording transcripts.
5. Avoid hanging indefinitely if the prompt format is unknown or the user does not answer.

## Non-Goals

- Do not auto-approve elevated commands by default.
- Do not default to Claude `bypassPermissions` or Codex full-auto behavior for task execution.
- Do not implement broad prompt scraping that can accidentally answer unrelated agent questions.
- Do not remove the existing `claude_permission_mode` config; the bridge should complement it.

## Proposed Architecture

Add a small subprocess interaction layer between `runner.py` and agent-specific adapters.

Suggested new module:

```text
src/scopewrite/agent_process.py
```

Core responsibilities:

- Start an agent subprocess with stdin attached.
- Stream stdout and stderr concurrently without blocking.
- Detect structured agent events when available.
- Detect known textual approval prompts as a fallback.
- Ask the user for approval through ScopeWrite.
- Write the correct response back to the child process.
- Enforce inactivity and total-run timeouts.

Keep `runner.py` responsible for task state, transcripts, and exit-code handling. Move process-level interaction details into the new module.

## Configuration

Add explicit approval-bridge config under `AgentConfig` in `src/scopewrite/config.py`:

```python
approval_bridge_enabled: bool = True
approval_prompt_timeout_seconds: int = 300
approval_unknown_prompt_policy: Literal["fail", "wait"] = "fail"
approval_default_response: Literal["deny", "approve"] = "deny"
```

Semantics:

- `approval_bridge_enabled=false`: current behavior, except keep timeout protection.
- `approval_prompt_timeout_seconds`: how long ScopeWrite waits for the user at an approval prompt.
- `approval_unknown_prompt_policy="fail"`: if the process appears to request input but ScopeWrite cannot classify it, terminate with a clear error.
- `approval_default_response="deny"`: timeout or non-interactive runs deny by default.

Do not use a config name that implies all prompts are safe to answer. This bridge is only for recognized command-approval prompts.

## Data Model

Add a typed approval request object:

```python
@dataclass
class ApprovalRequest:
    agent: Literal["claude-code", "codex"]
    prompt_text: str
    command: str | None
    cwd: str | None
    risk: Literal["normal", "elevated", "unknown"]
    approve_response: str
    deny_response: str
```

The `approve_response` and `deny_response` fields are agent-specific because CLIs may expect different input, such as `y\n`, `n\n`, `1\n`, `2\n`, or a word command.

## Agent-Specific Detection

Create a protocol for adapters that can detect and answer approval prompts:

```python
class ApprovalPromptDetector(Protocol):
    agent: str

    def inspect_output(self, chunk: str) -> ApprovalRequest | None: ...
    def inspect_event(self, event: dict[str, Any]) -> ApprovalRequest | None: ...
```

### Claude Code

For Claude Code task runs:

- Prefer structured detection from `--output-format stream-json` if Claude emits a permission-request event.
- Fall back to conservative text matching for known permission prompts.
- Only match prompts that include clear command-approval language and visible choices.
- Extract the command text when present and show it to the user.

The detector should not treat ordinary assistant questions as approval prompts.

### Codex

Codex needs two changes:

1. Keep blueprint/plan generation as-is unless it is known to require interactive command approval.
2. Add a real `codex` task run adapter before expecting `sw run --adapter codex` to work.

For the Codex task adapter:

- Avoid `--full-auto` as the default task execution mode.
- Choose the Codex CLI mode that requests approval for command execution.
- Attach the approval bridge to that adapter.
- Implement Codex-specific prompt detection and response mapping.

If Codex has a machine-readable event mode, use that first. Text fallback should be conservative, like Claude.

## Process Handling Design

Use one of these approaches, in order of preference after testing against real CLIs:

1. `subprocess.Popen(..., stdin=PIPE, stdout=PIPE, stderr=STDOUT, text=True)` if both CLIs emit prompts over stdout/stderr and accept stdin normally.
2. A PTY-backed process for CLIs that only prompt when attached to a terminal.

Acceptance testing must verify which path Claude Code and Codex actually require.

If PTY is needed, isolate it behind the new process layer so the runner and adapters do not depend on PTY details.

The process layer must:

- Preserve live output rendering.
- Preserve transcript recording.
- Avoid blocking forever on partial prompt text.
- Terminate the child process on approval timeout, unknown prompt failure, or user denial.
- Mark the run failed when an approval is denied or times out.

## User Experience

When a recognized approval prompt appears, show a ScopeWrite prompt like:

```text
Agent requests permission to run a command.

Agent: claude-code
Risk: elevated
Working directory: /path/to/project

Command:
  npm install

Approve? [y/N]
```

Behavior:

- Default answer is deny.
- Denial should send the agent-specific deny response if possible, then let the agent exit normally.
- If the agent does not exit after denial, terminate it after a short grace period.
- The transcript should include an audit line such as `[approval denied by user] npm install`.

## Transcript And Audit Trail

Record each approval decision in the task transcript:

```text
[approval requested] agent=claude-code risk=elevated command="npm install"
[approval approved] command="npm install"
```

Redact approval prompt text and command text through the existing redaction path before writing transcripts.

Optional follow-up:

- Add an `approvals` table to SQLite for structured audit history.
- Include `run_id`, `agent`, `command`, `decision`, `requested_at`, and `decided_at`.

For the first implementation, transcript audit lines are sufficient.

## Implementation Tasks

### Task 1: Add Approval Bridge Configuration

**Scope:**

- `src/scopewrite/config.py`
- `tests/test_config.py`

**Subtasks:**

- Add bridge config fields to `AgentConfig`.
- Validate timeout is positive.
- Document defaults in generated config behavior if applicable.

**Acceptance criteria:**

- Config loads with bridge enabled by default.
- Project config can disable the bridge.
- Invalid timeout values fail validation.

### Task 2: Add Agent Process Layer

**Scope:**

- `src/scopewrite/agent_process.py`
- `tests/test_agent_process.py`

**Subtasks:**

- Implement process execution with stdin support.
- Stream output chunks back to callers.
- Accept detector objects.
- Call a user approval callback when a detector returns an `ApprovalRequest`.
- Send approve or deny response to process stdin.
- Enforce approval prompt timeout.

**Acceptance criteria:**

- A fake child process prompt can be detected and answered.
- User denial is sent to the child process.
- Approval timeout fails the run and terminates the process.
- Unknown prompt behavior follows config.

### Task 3: Add Claude Approval Detector

**Scope:**

- `src/scopewrite/runner.py`
- `src/scopewrite/agent_process.py`
- `tests/test_runner.py`

**Subtasks:**

- Implement Claude structured-event detection if available.
- Add conservative text fallback patterns.
- Preserve existing stream-json assistant/tool display behavior.
- Write approval audit lines into transcripts.

**Acceptance criteria:**

- Existing Claude run tests still pass.
- A mocked Claude approval prompt causes ScopeWrite to ask for approval.
- Approval writes the configured approve response to Claude stdin.
- Denial writes the configured deny response and marks the run failed if Claude exits non-zero.

### Task 4: Add Codex Task Adapter

**Scope:**

- `src/scopewrite/runner.py`
- `src/scopewrite/config.py`
- `src/scopewrite/cli.py`
- `tests/test_runner.py`

**Subtasks:**

- Add `CodexAdapter` with configurable `codex_cmd`.
- Add `codex` to `VALID_ADAPTERS`.
- Build the Codex command for task execution without default full-auto approval.
- Attach the same approval bridge process layer.
- Keep blueprint/plan Codex generation separate from task execution.

**Acceptance criteria:**

- `sw run task <task-id> --adapter codex` dispatches to Codex.
- Unknown adapters still fail clearly.
- Codex command construction is tested.
- The Codex adapter can pass a mocked approval prompt through the bridge.

### Task 5: Add Non-Interactive Safety Behavior

**Scope:**

- `src/scopewrite/commands/run.py`
- `src/scopewrite/agent_process.py`
- CLI integration tests

**Subtasks:**

- Detect when ScopeWrite is running without an interactive TTY.
- If a manual approval prompt appears in non-interactive mode, deny by default and fail clearly.
- Add CLI output explaining how to avoid the hang: use an interactive terminal, change permission mode, or configure a timeout.

**Acceptance criteria:**

- CI/non-TTY runs do not hang on approval prompts.
- The default response is deny.
- Error output includes the agent, command if known, and timeout/policy reason.

### Task 6: Real CLI Verification

**Scope:**

- Manual verification notes in `docs/current-state.md` or a new test notes section.

**Subtasks:**

- Verify Claude Code prompt format for shell command approval in `acceptEdits`.
- Verify whether Claude prompt input works through stdin pipe or requires PTY.
- Verify Codex task execution prompt format.
- Verify whether Codex prompt input works through stdin pipe or requires PTY.
- Record the command examples used for verification.

**Acceptance criteria:**

- The implementation path is proven against real Claude Code and Codex CLIs.
- Any CLI-version assumptions are documented.
- If PTY is required for either CLI, the process layer handles it without changing runner APIs.

## Test Strategy

Use fake subprocesses for unit tests. Do not require Claude Code or Codex to be installed in normal test runs.

Required tests:

- Claude detector recognizes a known approval prompt.
- Claude detector ignores ordinary assistant text.
- Codex detector recognizes a known approval prompt.
- Codex detector ignores ordinary assistant text.
- Approval callback approve path writes the approve response.
- Approval callback deny path writes the deny response.
- Approval timeout terminates the process.
- Unknown prompt policy `fail` terminates clearly.
- Existing transcript redaction still applies.
- Existing `run_task` success, failure, timeout, and adapter tests still pass.

Manual smoke tests should be documented separately and skipped in CI unless explicitly enabled.

## Security Constraints

- Default decision must be deny.
- Do not approve based only on partial prompt text.
- Show the exact command before asking the user.
- Redact secrets before persisting transcript lines.
- Treat shell commands involving `sudo`, package installation, filesystem deletion, environment mutation, network exfiltration, or credential access as elevated.
- Do not support persistent "approve all" in the first version.

## Completion Criteria

The work is complete when:

- Claude Code can request command approval during `sw run`, ScopeWrite prompts the user, and the user's decision is sent back to Claude.
- Codex task execution exists and uses the same approval bridge.
- Non-interactive runs deny or time out instead of hanging.
- Approval decisions are visible in transcripts.
- Unit tests cover approval, denial, timeout, unknown prompt, and existing run behavior.
