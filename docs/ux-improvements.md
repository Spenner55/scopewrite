# UX Improvement Analysis

Last reviewed: 2026-06-09

This document tracks UX improvements around generation and task-run visibility. Several originally proposed improvements have now landed; remaining work is focused on approval prompts and richer status display.

## Current Implemented State

### Ollama Blueprint/Plan Generation

`blueprint.py:_stream_ollama` streams tokens from the Ollama `/api/generate` endpoint and now displays:

- A Rich spinner.
- Elapsed time.
- Running token count.
- Final tokens/sec when Ollama returns `eval_count` and `eval_duration`.

The streamed text yielded to callers is still the generated content.

### Claude Code Blueprint/Plan Generation

`blueprint.py:_stream_claude_code` streams stdout line-by-line and displays a Rich spinner with elapsed time while generation runs.

This applies to blueprint and plan generation when the selected generator is `claude-code`.

### Claude Code Task Execution

`runner.py:ClaudeCodeAdapter.build_command` now runs Claude Code task execution with:

```bash
claude -p --output-format stream-json --permission-mode <mode> --model <model> "<task prompt>"
```

`runner.py:run_task` parses newline-delimited stream-json events:

- Assistant text is printed live.
- Tool-use events are rendered as concise `[tool] <name>(<summary>)` lines.
- Raw JSON `tool_result` and `result` events are suppressed from display.
- The saved transcript is reconstructed as human-readable text, redacted, and truncated to `agent.transcript_max_bytes`.

### Permission Mode

Claude Code permission mode is configurable:

- Config key: `agent.claude_permission_mode`
- CLI flag: `sw run task <task-id> --permission-mode <mode>`
- Valid values: `acceptEdits`, `auto`, `bypassPermissions`
- Default: `acceptEdits`

The run command warns about unknown/interactive modes and offers to upgrade to `acceptEdits`, while the runner itself rejects modes outside the supported set.

## Remaining UX Gaps

### Manual Approval Bridge

`acceptEdits` auto-accepts file edits, but shell commands can still require Claude Code approval. ScopeWrite currently does not attach an approval-aware stdin bridge, so a shell approval prompt can still hang unless:

- The run is interactive and the child CLI can read from the terminal.
- The user configures `agent.run_timeout_seconds`.
- The user selects `auto` or `bypassPermissions`.

The detailed design for fixing this is in `docs/manual-approval-bridge-blueprint.md`.

### Richer Stream-Json Event Display

The current stream-json display is intentionally compact. Possible improvements:

- Show tool results as success/failure summaries without dumping large output.
- Display file read/write actions with clearer labels.
- Add elapsed time and active tool status during long tool calls.
- Preserve a more structured transcript format while keeping the stored file readable.

### Non-Interactive Run Safety

Timeouts prevent indefinite hangs when configured, but there is not yet a first-class non-interactive policy for approval prompts. Once the manual approval bridge exists, CI/non-TTY runs should deny recognized prompts by default and fail with a clear message.

## Recommendations

Highest-value next steps:

1. Implement the manual approval bridge for Claude Code shell-command prompts.
2. Add manual smoke-test notes for real Claude Code prompt behavior in `acceptEdits`, `auto`, and `bypassPermissions`.
3. Improve stream-json rendering for long-running tool calls after approval handling is reliable.
