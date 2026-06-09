# UX Improvement Analysis

## 1. Progress Indicators for Ollama and Claude Code CLI

### Ollama

Ollama already streams tokens one at a time via the `/api/generate` endpoint (`blueprint.py:_stream_ollama`). The API doesn't expose percent-complete mid-run, so a true progress bar isn't possible. What *is* easy:

- **Spinner + elapsed time** — wrap the token loop in a `rich.live.Live` context (rich is already a dependency)
- **Token counter** — accumulate yielded tokens and display the running count
- **Tokens/sec** — the final `done` chunk includes `eval_count` and `eval_duration`, so you can print throughput at completion

Effort: **~1 hour**. About 20–30 lines added to `_stream_ollama` or in the callers in `commands/blueprint.py` and `commands/plan.py`.

### Claude Code CLI — Blueprint/Plan Generation

`_stream_claude_code` (`blueprint.py:198`) already yields lines as they stream from stdout. Adding a `rich` spinner with elapsed time around that loop is trivial. The text output can scroll inside a `rich.panel.Panel` or print normally while a status line updates above it.

Effort: **~1 hour**.

### Claude Code CLI — Task Execution

`run_task` (`runner.py:100`) streams stdout directly to `sys.stdout.write`. The challenge here is that `rich`'s `Live` display conflicts with raw writes to stdout — you'd need to route output through `console.print` instead. Still straightforward, just requires threading the `Console` object through.

Effort: **~2 hours**.

### Streaming What Claude Code Is Actually Doing

This is the highest-value option. Claude Code supports `--output-format stream-json` with `--print`, which emits newline-delimited JSON events for each step in real time:

- `assistant` messages (text being generated)
- `tool_use` blocks (`{"type": "tool_use", "name": "Bash", "input": {"command": "..."}}`)
- `tool_result` blocks
- Final `result` block with exit code

You'd change `build_command` in `ClaudeCodeAdapter` (`runner.py:38`) to add `--output-format stream-json`, then parse the event stream in `run_task` to display status lines like:

```
  Running tool: Bash  →  git status
  Reading file: src/app.py
  Writing file: src/routes/auth.py
```

The main wrinkle: the current code saves raw stdout as the transcript. With `stream-json`, you'd reconstruct the transcript from the parsed events.

Effort: **~3–4 hours**.

---

## 2. Auto-Accepting Edits in Claude Code CLI

### The Problem

When `run_task` calls `claude -p <prompt>` (`runner.py:39`), Claude Code runs in non-interactive print mode. By default it still prompts for permission on file writes and shell commands — which blocks a headless run indefinitely.

### The Fix

Claude Code exposes `--permission-mode` with these relevant values:

| Mode | Behavior |
|------|----------|
| `acceptEdits` | Auto-accepts file edits; still prompts for shell commands |
| `auto` | Auto-approves most operations |
| `bypassPermissions` | Skips all permission checks (equivalent to `--dangerously-skip-permissions`) |

The change is a single line in `ClaudeCodeAdapter.build_command` (`runner.py:38`):

```python
# Before
return ["claude", "-p", prompt]

# After — accept edits, still gate on shell commands
return ["claude", "-p", "--permission-mode", "acceptEdits", prompt]
```

Or, to go fully autonomous:

```python
return ["claude", "-p", "--permission-mode", "bypassPermissions", prompt]
```

### Making It Configurable

The permission mode should be a config option rather than hardcoded. The `AgentConfig` dataclass (`config.py`) would get a new field:

```python
claude_permission_mode: str = "acceptEdits"  # or "auto" / "bypassPermissions"
```

And `build_command` reads it:

```python
def build_command(self, prompt: str, permission_mode: str = "acceptEdits") -> list[str]:
    return ["claude", "-p", "--permission-mode", permission_mode, prompt]
```

`run_task` passes it through from the adapter config.

Effort: **~30 minutes** for a hardcoded `acceptEdits`. **~1–2 hours** to wire it through config properly with a CLI flag (`--permission-mode`) on `sw run`.

### Recommendation

Use `acceptEdits` as the default — it lets Claude write files freely (which is the whole point of the task runner) while still requiring explicit approval for shell commands. Users who want fully autonomous runs can set `bypassPermissions` in config. Avoid hardcoding `bypassPermissions` as the default since it silently executes arbitrary shell commands.

---

## Summary

| Improvement | Effort | Value |
|-------------|--------|-------|
| Ollama spinner + token count | ~1 hr | Medium |
| Claude Code spinner (blueprint/plan) | ~1 hr | Low–Medium |
| `--output-format stream-json` live events | ~3–4 hr | High |
| Auto-accept edits (`--permission-mode acceptEdits`) | ~30 min | High — required for headless task runs |
| Permission mode in config | ~1–2 hr | Medium |

The highest-ROI next steps are: **(1)** add `--permission-mode acceptEdits` to `build_command` so tasks can actually run without hanging, and **(2)** add `--output-format stream-json` parsing so the user can see what Claude is doing in real time.
