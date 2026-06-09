# UX Improvements Implementation Guide

Last reviewed: 2026-06-09

This guide reflects the current implementation status. Completed items are retained for context; open items are the remaining implementation units.

## Completed: Ollama Spinner + Token Count

**Status:** Implemented in `blueprint.py:_stream_ollama`.

Current behavior:

- Uses `rich.live.Live` with a spinner.
- Shows elapsed time and generated token count while streaming.
- Prints final tokens/sec when Ollama provides `eval_count` and `eval_duration`.
- Keeps yielded token output unchanged for callers.

## Completed: Claude Code Spinner For Blueprint/Plan Generation

**Status:** Implemented in `blueprint.py:_stream_claude_code`.

Current behavior:

- Streams stdout line-by-line.
- Shows a Rich spinner with elapsed generation time.
- Leaves blueprint and plan command behavior unchanged aside from visual feedback.

## Completed: `--output-format stream-json` Live Events For Task Execution

**Status:** Implemented in `runner.py`.

Current behavior:

- `ClaudeCodeAdapter.build_command` includes `--output-format stream-json`.
- `run_task` parses newline-delimited JSON when possible.
- Assistant text is printed live.
- Tool-use events are displayed as concise `[tool]` lines.
- Non-JSON output is still printed and saved.
- Stored transcripts are reconstructed as readable text, redacted, and truncated.
- Exit-code handling remains based on the process return code.

## Completed: Auto-Accept Edits

**Status:** Implemented through configurable permission mode.

Current behavior:

- Default Claude permission mode is `acceptEdits`.
- `ClaudeCodeAdapter.build_command` includes `--permission-mode <mode>`.
- Valid modes are `acceptEdits`, `auto`, and `bypassPermissions`.

## Completed: Permission Mode As Config And CLI Option

**Status:** Implemented in `config.py`, `cli.py`, `commands/run.py`, and `runner.py`.

Current behavior:

- Persistent config key: `agent.claude_permission_mode`
- CLI flag: `sw run task <task-id> --permission-mode <mode>`
- CLI flag: `sw run next --permission-mode <mode>`
- Default: `acceptEdits`
- Runner rejects invalid values before launching Claude.
- Run command prints the selected permission mode and configured timeout.

## Open: Manual Approval Bridge

**Scope:**

- New process layer, likely `src/scopewrite/agent_process.py`.
- `runner.py`
- `commands/run.py`
- Tests with fake subprocesses.
- Manual verification notes for real Claude Code behavior.

**What to do:**

1. Start agent subprocesses with stdin attached.
2. Detect recognized command-approval prompts from structured events or conservative text matching.
3. Present the command and risk to the user through the ScopeWrite CLI.
4. Send the agent-specific approve or deny response to stdin.
5. Deny or fail clearly on timeout and non-interactive runs.
6. Write approval audit lines to transcripts after redaction.

**Key facts:**

- `acceptEdits` handles file edits but can still prompt for shell commands.
- ScopeWrite currently reads stdout but does not bridge approval responses into stdin.
- `agent.run_timeout_seconds` can prevent indefinite hangs, but it is not a substitute for prompt handling.
- The detailed design lives in `docs/manual-approval-bridge-blueprint.md`.

**Acceptance criteria:**

- A mocked Claude Code approval prompt causes ScopeWrite to ask for approval.
- Approval writes the configured approve response to the child process.
- Denial writes the configured deny response when possible and marks the run failed if the agent exits non-zero.
- Non-interactive or timed-out prompts fail clearly instead of hanging.
- Approval decisions appear in transcripts after redaction.
- Existing run success, failure, timeout, stream-json, and transcript tests still pass.

## Open: Richer Tool-Event Display

**Scope:** `runner.py` display logic only unless transcript structure changes.

**What to do:**

- Add elapsed-time status for long tool calls.
- Show tool-result success/failure summaries without dumping full output.
- Improve summaries for common tools such as Bash, Read, Write, Edit, and MultiEdit.
- Keep transcript output readable and bounded.

**Acceptance criteria:**

- Users can tell which long-running tool is active.
- Large tool outputs do not flood the terminal by default.
- Stored transcripts remain human-readable and redacted.

## Open: Manual Smoke-Test Notes

**Scope:** Documentation only.

**What to do:**

- Record tested Claude Code CLI version.
- Verify behavior for `acceptEdits`, `auto`, and `bypassPermissions`.
- Verify whether shell approval prompts are emitted through stdout/stderr and whether stdin piping is sufficient or PTY support is required.
- Record any command examples used for verification.

**Acceptance criteria:**

- Future approval-bridge work is based on observed CLI behavior, not assumptions.
- Manual notes are separate from normal CI-safe tests.
