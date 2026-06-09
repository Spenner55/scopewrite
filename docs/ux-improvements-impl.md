# UX Improvements — Implementation Guide

Each section is a self-contained implementation unit. Work on one at a time.

---

## Improvement 1: Ollama Spinner + Token Count

**Scope:** `blueprint.py` — `_stream_ollama` method only.

**What to do:**
- Wrap the token-yielding loop in a `rich.live.Live` context.
- Display a spinner, elapsed time, and a running token count while tokens stream.
- After the final `done` chunk, print tokens/sec using `eval_count` and `eval_duration` from the response.

**Key facts:**
- `rich` is already a dependency — no new packages needed.
- The final chunk from Ollama (`done: true`) contains `eval_count` (tokens generated) and `eval_duration` (nanoseconds).
- `_stream_ollama` is called from `commands/blueprint.py` and `commands/plan.py` — do not change callers; contain all changes inside `_stream_ollama`.

**Acceptance criteria:**
- A spinner with elapsed time is visible while Ollama streams.
- Token count updates live during streaming.
- Tokens/sec is printed when generation completes.
- Yielded text output is unchanged — callers receive the same strings as before.

---

## Improvement 2: Claude Code CLI Spinner (Blueprint/Plan Generation)

**Scope:** `blueprint.py` — `_stream_claude_code` method and its callers in `commands/blueprint.py` and `commands/plan.py`.

**What to do:**
- Wrap the stdout line-yielding loop in `_stream_claude_code` with a `rich.live.Live` spinner showing elapsed time.
- Streamed text lines can print normally while the status line updates above them, or scroll inside a `rich.panel.Panel`.

**Key facts:**
- `_stream_claude_code` (`blueprint.py:198`) already yields lines from subprocess stdout.
- This is blueprint/plan generation only — not task execution (`runner.py`). Do not touch `runner.py` here.

**Acceptance criteria:**
- A spinner with elapsed time is visible while Claude Code generates a blueprint or plan.
- Output lines are still printed as they arrive.
- Behavior in `commands/blueprint.py` and `commands/plan.py` is unchanged beyond the visual indicator.

---

## Improvement 3: `--output-format stream-json` Live Events (Task Execution)

**Scope:** `runner.py` — `ClaudeCodeAdapter.build_command` and `run_task`.

**What to do:**
1. In `build_command`, add `--output-format stream-json` to the command.
2. In `run_task`, parse the newline-delimited JSON event stream instead of writing raw stdout.
3. For each event, print a human-readable status line:
   - `tool_use` → `Running tool: <name>  →  <input summary>`
   - `assistant` text → print as before (streaming output)
   - `tool_result` → optionally suppress or show a brief result indicator
4. Reconstruct the transcript from parsed events (since raw stdout is now JSON, not plain text). Save the reconstructed transcript where the current code saves raw stdout.

**Key facts:**
- Current: `run_task` (`runner.py:100`) writes raw stdout directly to `sys.stdout.write` and saves it as the transcript.
- `--output-format stream-json` with `--print` emits newline-delimited JSON with types: `assistant`, `tool_use`, `tool_result`, `result`.
- `result` block contains the exit code.
- The transcript reconstruction must capture the same logical content as the current raw stdout save.

**Acceptance criteria:**
- During task execution, status lines show what tool Claude is running and with what input.
- The saved transcript is human-readable (reconstructed from events), not raw JSON.
- Exit code handling is unchanged.

---

## Improvement 4: Auto-Accept Edits (`--permission-mode acceptEdits`)

**Scope:** `runner.py` — `ClaudeCodeAdapter.build_command` only. One-line change.

**What to do:**
- Add `--permission-mode acceptEdits` to the command returned by `build_command`.

**Before:**
```python
return ["claude", "-p", prompt]
```

**After:**
```python
return ["claude", "-p", "--permission-mode", "acceptEdits", prompt]
```

**Key facts:**
- `acceptEdits` auto-accepts file writes but still prompts for shell commands — this is the safe default.
- Do not use `bypassPermissions` here; that is reserved for a config option (Improvement 5).
- This is the highest-priority fix: without it, headless task runs hang waiting for permission prompts.

**Acceptance criteria:**
- `sw run` no longer hangs waiting for file-edit permission prompts.
- Shell command prompts are still shown (not auto-bypassed).

---

## Improvement 5: Permission Mode as Config Option

**Scope:** `config.py` (`AgentConfig` dataclass), `runner.py` (`build_command`, `run_task`), and the `sw run` CLI entry point.

**What to do:**
1. Add `claude_permission_mode: str = "acceptEdits"` to `AgentConfig` in `config.py`.
2. Update `build_command` to accept and use the permission mode:
   ```python
   def build_command(self, prompt: str, permission_mode: str = "acceptEdits") -> list[str]:
       return ["claude", "-p", "--permission-mode", permission_mode, prompt]
   ```
3. In `run_task`, read `permission_mode` from the adapter/config and pass it to `build_command`.
4. Expose `--permission-mode` as a CLI flag on `sw run`, defaulting to the value in `AgentConfig`.

**Key facts:**
- Valid values: `acceptEdits`, `auto`, `bypassPermissions`.
- Default must be `acceptEdits` — do not default to `bypassPermissions`.
- This builds on Improvement 4; implement 4 first (or merge them if doing in one pass).

**Acceptance criteria:**
- `sw run --permission-mode bypassPermissions` runs fully autonomously.
- `sw run` with no flag uses `acceptEdits` from config default.
- The mode can be set persistently in the project config file.
