# ScopeWrite Current Repo State

Last reviewed: 2026-06-10

This document describes the current working tree. It is an implementation snapshot, not a product roadmap.

## Summary

ScopeWrite is a Python CLI for creating and driving local-first SaaS demo projects. The CLI command is `sw`, backed by Typer and Rich. Project state is stored inside a `.scopewrite/` directory in each managed project, with YAML files for human-readable artifacts and a SQLite database for structured tracking.

The repo currently has a functional end-to-end skeleton for:

- Creating or initializing ScopeWrite projects.
- Scaffolding a React/Vite frontend, Express/TypeScript backend, PostgreSQL/Prisma app template.
- Generating blueprint documents with Ollama, Anthropic API, Claude Code, or Codex.
- Approving blueprints, including optional auto-approval through safety config.
- Generating an implementation plan from approved blueprints with Ollama, Anthropic API, Claude Code, or Codex.
- Approving the plan, including optional auto-approval through safety config.
- Generating per-task prompt files from the approved plan.
- Running tasks through a Claude Code adapter and recording redacted, size-bounded transcripts.
- Running validation commands with timeout, shell-mode, redaction, and output-size controls.
- Auditing task output through git diff and transcript display.
- Committing task changes through a gated `sw commit task` flow.

The automated test suite currently passes: `845 passed` from `hatch run test`.

## Package Shape

The project is packaged from `src/scopewrite` and exposes:

```toml
[project.scripts]
sw = "scopewrite.cli:app"
```

Primary dependencies:

- `typer` for the CLI.
- `rich` for terminal output.
- `pyyaml` for YAML state.
- `pydantic` and `pydantic-settings` for configuration models.
- `anthropic` for Anthropic API-backed blueprint and plan generation.

Development commands are configured through Hatch:

- `hatch run test`
- `hatch run lint`
- `hatch run typecheck`

Current local check status:

- `python -m pytest` passes: `318 passed in 11.53s`.
- `ruff check src tests` fails on 5 unused imports in tests.
- `mypy src` could not run in the active environment because `mypy` is not installed.

## CLI Surface

Top-level commands:

- `sw init` initializes `.scopewrite/` in an existing repo.
- `sw new` runs the guided SaaS app creation flow.
- `sw scaffold` creates a project directly from a stack preset.
- `sw scan` detects stack files, languages, and likely validation commands.
- `sw doctor` checks local tool availability (`--fix` repairs stale runs).
- `sw status` shows profile, blueprint, plan, task, validation, and commit status.
- `sw commit-msg <task-id>` generates a commit message artifact.
- `sw pr-desc <task-id>` generates a PR description artifact.
- `sw history` shows the task lifecycle event ledger.

Subcommands:

- `sw templates list|show`
- `sw blueprint generate|list|approve`
- `sw plan generate|list|approve`
- `sw task create|list|show|approve`
- `sw prompts generate|list|show` (alias: `sw prompt`)
- `sw run task|next|list`
- `sw validate run|list`
- `sw audit run|show`
- `sw commit task|list`

Project-root discovery is centralized in `scopewrite.commands._helpers.require_project_root`.

## State Model

Every managed project has a `.scopewrite/` directory. Initialization creates the core directory structure:

- `.scopewrite/project-profile.yml`
- `.scopewrite/state.db`
- `.scopewrite/blueprints/`
- `.scopewrite/phases/`
- `.scopewrite/tasks/`
- `.scopewrite/runs/`
- `.scopewrite/prompts/`

Projects created through `sw new` or `sw scaffold` also get `.scopewrite/intake.yml`, which is used by blueprint generation. Task transcripts are written lazily under `.scopewrite/transcripts/<task-id>/`.

The SQLite schema currently tracks:

- `schema_version`
- `projects`
- `phases`
- `tasks`
- `runs`
- `blueprints`
- `validations`
- `commits`

Fresh databases initialize at schema version 2. The v2 schema adds status `CHECK` constraints and keeps `tasks.phase_id` as the stable phase slug rather than a foreign key to the `phases.id` row ID. Existing v1 databases are migrated through `scopewrite.db.schema.migrate_db`.

## Configuration

Configuration is merged from:

1. Global config: `~/.scopewrite/config.yml`
2. Project config: `.scopewrite/config.yml`

The CLI callback ensures the global config exists before commands run.

Important defaults:

- Preferred agent: `claude-code`
- Blueprint generator: `ollama`
- Plan generator: `ollama`
- Run adapter: `claude-code`
- Commit generator: `ollama`
- Claude Code command: `claude`
- Codex command: `codex`
- Ollama host/model: `http://localhost:11434` / `llama3`
- Anthropic blueprint and plan model: `claude-sonnet-4-6`
- Claude Code run model: `claude-sonnet-4-6`
- Claude permission mode: `acceptEdits`
- Anthropic max tokens: `4096`
- Run timeout: disabled by default
- Transcript max size: `5_000_000` bytes
- Validation timeout: `60` seconds
- Validation max stored output: `1_000_000` bytes
- Validation shell mode: disabled by default
- Safety gates enabled for blueprint approval, task approval, and commit approval

Supported blueprint/plan generators are validated against:

- `anthropic`
- `claude-code`
- `codex`
- `ollama`

Supported task run adapters:

- `claude-code`

The `codex` generator path exists for blueprint and plan generation only. There is no Codex task runner adapter yet.

## Templates And Presets

Two stack presets are declared:

- `react-express-postgres`
- `django-postgres`

Only `react-express-postgres` currently has template files on disk, so it is the only scaffoldable preset today.

The React/Express/Postgres scaffold creates:

- Root README, AGENTS, CLAUDE, `.gitignore`, and `.env.example` files.
- `frontend/` Vite React TypeScript app.
- `backend/` Express TypeScript app.
- `prisma/schema.prisma`.
- A git repository.
- ScopeWrite project state.

Scaffold creation now renders into a temporary sibling directory, initializes git and ScopeWrite state there, then renames it to the final project path. Failed scaffolds clean up the temporary directory.

Template rendering copies binary files without text decoding and fails if unresolved `{{PLACEHOLDER}}` values remain in rendered text.

The generated `.gitignore` excludes dependency folders, build outputs, `.env`, logs, `.scopewrite/state.db`, `.scopewrite/transcripts/`, and `.scopewrite/prompts/`. Planning artifacts such as `.scopewrite/blueprints/`, `.scopewrite/plan.yml`, and `.scopewrite/intake.yml` are intentionally left available for source control.

## Functional Workflow

### 1. Create Or Initialize A Project

`sw new` is the guided path. It asks for app name, idea, stack, app size, auth mode, billing mode, and optional richer product context.

`sw scaffold` is the direct path. It creates a project from a ready template with default demo settings.

`sw init` initializes ScopeWrite state inside the current directory and runs `git init` if needed.

### 2. Generate Blueprints

`sw blueprint generate` reads `.scopewrite/intake.yml` and streams seven Markdown blueprint documents:

- `product.md`
- `demo-scope.md`
- `frontend.md`
- `backend.md`
- `database.md`
- `testing.md`
- `security.md`

Generated files are written to `.scopewrite/blueprints/`.

The default generator is local Ollama. CLI flags can override the configured default:

- `--claude` uses the Anthropic API.
- `--codex` uses the Codex CLI in a temporary directory.
- `--ollama` uses local Ollama.

For Codex blueprint generation, `--codex-model <model>` passes `--model <model>` to `codex exec`, and `--codex-reasoning-effort <effort>` passes `-c model_reasoning_effort="<effort>"`. Valid reasoning effort values are `minimal`, `low`, `medium`, `high`, and `xhigh`.

Only one generator flag may be provided at a time. Invalid configured generator values fail with a clear error.

`sw blueprint approve` records approved blueprints in SQLite. Planning only reads approved blueprints. When `safety.require_blueprint_approval=false`, generated blueprints are auto-approved.

### 3. Generate And Approve A Plan

`sw plan generate` loads approved blueprints, asks the selected generator for YAML, parses and validates the plan shape, writes `.scopewrite/plan.yml`, and persists phases/tasks to SQLite.

Plan parsing accepts common model-output wrappers such as markdown fences, preamble before `phases:`, bare phase lists, and `<think>...</think>` blocks, but validates the final structure. Phase/task IDs must be unique and use only letters, digits, hyphens, or underscores.

`sw plan approve` marks `plan.yml` as approved and updates phase status in the DB. When `safety.require_task_approval=false`, generated plans are auto-approved.

### 4. Generate Task Prompts

`sw prompts generate` requires an approved plan. It writes one prompt file per task under:

```text
.scopewrite/prompts/<phase-id>/<task-id>.md
```

Each prompt includes:

- Project and stack context.
- Current phase and task ID.
- Full implementation plan overview.
- The current task focus.
- Implementation guidelines.
- Approved blueprint content.

### 5. Run Tasks

`sw run task <task-id>` and `sw run next` require an approved plan and generated prompts.

The only implemented adapter is `claude-code`. It checks the configured Claude command with `--version` and runs:

```bash
claude -p --output-format stream-json --permission-mode <mode> --model <model> "<task prompt>"
```

The configured default permission mode is `acceptEdits`. Valid modes are `acceptEdits`, `auto`, and `bypassPermissions`.

Task execution records:

- A run row in SQLite.
- A transcript at `.scopewrite/transcripts/<task-id>/<timestamp>.txt`.
- Task status transitions: `in_progress`, then `done` or `failed`.

The runner parses Claude Code `stream-json` events. Assistant text is streamed to stdout, tool-use events are displayed as concise `[tool]` lines, and raw JSON result/tool-result events are suppressed from display. Stored transcript content is redacted and truncated to the configured byte limit.

The runner validates that the task exists in the DB before launching Claude. It can enforce `agent.run_timeout_seconds`; timed-out runs terminate the child process, write a timeout marker, and mark the task/run failed.

The `manual` preferred-agent config value exists, but no manual task adapter is implemented. Codex exists for blueprint/plan generation, not task execution.

### 6. Validate

`sw validate run` executes a validation command in the project root, streams output, redacts and truncates stored output, and records the result in SQLite.

The command can come from:

- `--cmd`
- `.scopewrite/config.yml` at `validation.cmd`

Without either, validation exits with an error.

By default, validation uses `shlex.split` and `shell=False`. Shell features require `validation.shell=true`. Timeout and stored-output limits come from `validation.timeout_seconds` and `validation.max_output_bytes`.

### 7. Audit

`sw audit run <task-id>` generates JSON and Markdown audit artifacts under
`.scopewrite/audits/<task-id>/` and prints a verdict (`pass`, `needs_manual_review`,
or `fail`) based on git changes, validation results, and the run transcript.

`sw audit show <task-id>` displays the most recent audit, including:

- `git status --short`
- `git diff --stat HEAD`
- The most recent transcript for the task

With `--full`, it also displays the full git diff and the full transcript.

Git read helpers now report non-zero git command failures instead of treating them as empty output.

### 8. Commit

`sw commit task <task-id>` verifies the task exists, builds or accepts a commit message, shows a categorized file summary, then stages and commits only the in-scope changes: files matching the task's `allowed_files` (when defined), excluding ScopeWrite local state unless `--include-state` is passed, and refusing outright if any staged change matches `forbidden_files`. The commit is recorded in SQLite. With `safety.audit_before_commit_required=true` (default), the task must have a non-failing audit first (`--force` overrides with a warning).

The default commit message is:

```text
feat(<task-id>): <task title>
```

If `agent.commit_generator=ollama`, ScopeWrite tries to generate a one-line conventional commit message from the current status and diff, then falls back to the default message if Ollama is unavailable.

Before committing, the command displays staged, unstaged, and untracked files and warns if known local ScopeWrite state files would be committed. The command has an approval prompt unless `--yes` is passed or commit approval is disabled in config.

The commit flow still stages the whole working tree; it does not yet support task-aware or path-selected staging.

## What Is Currently Tested

The test suite covers the main non-network behavior:

- Config loading and global/project merge behavior.
- Safety flag behavior for blueprint, plan, and commit approval gates.
- Project state initialization and profile loading.
- Preset definitions.
- Template rendering, binary handling, unresolved placeholder failure, and scaffold creation.
- Blueprint specs, intake loading, generator validation, and blueprint file writes.
- Plan parsing, validation, saving, loading, approval, and DB persistence.
- Prompt generation and prompt lookup.
- Claude Code adapter command construction, configured command/model, permission mode validation, availability checks, stream-json parsing, timeout handling, transcript writes, task status changes, and run history.
- Validation command execution, timeout handling, shell mode, redaction, output truncation, and result storage.
- Git helper behavior, status summarization, git failure reporting, commit recording, and commit command gating.
- Audit helpers for git diff/status and transcript retrieval.
- Schema versioning, migrations, status constraints, and transaction rollback.
- CLI integration coverage for core list/status/generate/approval flows and not-in-project behavior.

Networked Anthropic, Ollama, Claude Code, and Codex calls are not exercised as real external calls in normal tests.

## Current Limitations

- Only the React/Express/Postgres template is scaffoldable. The Django preset is declared but has no template files.
- The default blueprint and plan generator is Ollama, so out-of-the-box generation requires a local Ollama server and model unless config or CLI flags select another generator.
- Anthropic generation requires the `anthropic` Python package, `ANTHROPIC_API_KEY`, and network access.
- Claude Code and Codex generator paths require those CLIs to be installed.
- Task execution supports the `claude-code`, `codex`, `manual` (prompt export), and `fake` (offline demo) adapters.
- The approval bridge relays interactive agent approval prompts and checks requested commands against the permission policy (block-class commands are auto-denied). In `bypassPermissions` mode no prompts are emitted, so the bridge cannot intercept anything.
- Validation is generic command execution; there is no preset-aware validation orchestration yet.
- `sw commit task` is path-scoped: it honors `allowed_files`/`forbidden_files` and excludes local state unless `--include-state` is passed.
- Run execution is gated on per-task approval: `sw run` requires an approved task YAML (`sw task approve <task-id>`) in addition to an approved plan and a generated prompt.

## Manual Approval Bridge — CLI Verification Notes

Verified against Claude Code 2.1.169 and Codex CLI 0.135.0 on 2026-06-09.

### Claude Code

**Non-interactive (`-p`) mode — current ScopeWrite architecture:**

When Claude Code runs with `-p --output-format stream-json --permission-mode acceptEdits`, commands requiring approval are auto-denied without any stdin prompt. The event sequence observed:

1. `assistant` event: `content[].type="tool_use"` with `name="Bash"` and `input.command` set to the attempted command.
2. `user` event: `content[].type="tool_result"`, `is_error=True`, `content="This command requires approval"`.
3. `result` event: `permission_denials=[{tool_name, tool_use_id, tool_input}]`.

With `--permission-mode dontAsk`, the denial message is `"Permission to use Bash has been denied because Claude Code is running in don't ask mode."` The `permission_denials` array is still populated.

Using `--input-format stream-json` alongside `--output-format stream-json` does not change approval behavior — commands are still auto-denied. There is no `permission_request` event type in the stream-json protocol for programmatic approval via stdin pipe.

Verification command:
```bash
echo "Use Bash to run: npm install express" | \
  claude -p --output-format stream-json --verbose \
  --permission-mode acceptEdits
```

**Interactive mode — PTY required:**

Running Claude Code without `-p` in a PTY triggers a trust-folder prompt before any command approval prompt appears. Full interactive approval flow requires PTY; stdin pipe is insufficient because Claude Code's TUI relies on raw-mode terminal control sequences.

**`--permission-mode` options confirmed available:**
`acceptEdits`, `auto`, `bypassPermissions`, `default`, `dontAsk`, `plan`.

`auto` and `bypassPermissions` skip approval entirely and are appropriate only for sandboxed or trusted automation.

**Approval bridge implementation path for Claude Code:**

Because the `-p` stream-json mode does not provide a stdin approval channel, the practical options are:

1. **Post-hoc re-run with allowedTools**: Detect `permission_denials` in the result event, ask the user which commands to permit, then re-run the task with `--allowedTools "Bash(<pattern>)"` flags pre-approving those specific commands.
2. **PTY-backed interactive session**: Spawn Claude Code without `-p` under a PTY, intercept the trust and approval prompts via terminal output, respond via PTY stdin. This is the only path to real-time interactive approval during a single run.

Option 1 is simpler to implement and avoids PTY complexity. Option 2 is closer to the blueprint's intended UX. If PTY is chosen, the Python `pty` module is available in the runtime environment.

### Codex

**Non-interactive exec mode:**

`codex exec --json` emits JSONL events without any approval prompts. Commands run based on the `--sandbox` setting:

- `read-only`: only read operations allowed.
- `workspace-write`: read and write within the working directory.
- `danger-full-access`: unrestricted.

Event types observed:
- `thread.started`: `{thread_id}`
- `turn.started`: `{}`
- `item.started` / `item.completed`: `{id, type, command, aggregated_output, exit_code, status}` for `command_execution` items; `{id, type, text}` for `agent_message` items.
- `turn.completed`: `{usage: {input_tokens, cached_input_tokens, output_tokens, reasoning_output_tokens}}`

Verification command:
```bash
codex exec --json --skip-git-repo-check --sandbox workspace-write \
  "Echo 'hello world' using shell"
```

There is no stdin-based approval mechanism in `codex exec`. The sandbox setting replaces approval: choose the most restrictive sandbox that allows the required task operations.

**Interactive Codex mode — PTY required:**

Interactive Codex (without `exec`) shows approval prompts for shell commands via a TUI that requires PTY. The approval prompt format has not been directly captured; this should be verified when building the Codex task adapter.

**Codex task adapter implementation notes:**

- Use `codex exec --json --sandbox workspace-write` as the default task execution mode.
- `--dangerously-bypass-approvals-and-sandbox` is available for externally sandboxed environments.
- `--skip-git-repo-check` is required unless running inside a git repository.
- Stdin notes: `codex exec` reads additional input from stdin when stdin is piped. Passing the task prompt as a CLI argument avoids stdin consumption; piping the prompt via stdin is also supported (it is appended as a `<stdin>` block).

### PTY Requirement Summary

| Mode | PTY needed |
|---|---|
| Claude Code `-p --output-format stream-json` | No — stdin pipe works |
| Claude Code interactive (no `-p`) | Yes — TUI uses raw terminal |
| Codex `exec --json` | No — stdin pipe works |
| Codex interactive (no `exec`) | Yes — TUI uses raw terminal |

The current ScopeWrite runner uses `-p` (non-interactive) mode for both adapters. If the approval bridge targets non-interactive mode, PTY is not required. If the bridge is extended to drive interactive sessions for real-time approval, PTY support should be isolated behind the `agent_process` layer so runner and adapter APIs remain unchanged.

## Practical Status

The repo is usable as a local CLI prototype. The core state machine and file generation pipeline are in place and covered by tests. A user can scaffold a supported demo app, generate planning artifacts, approve them or configure auto-approval, create task prompts, run Claude Code against those prompts, validate the result, audit the transcript and diff, and commit the task.

The most important remaining work is broadening adapter support, adding a manual approval bridge for agent prompts, adding scaffold templates for declared presets, and making validation/commit behavior more task-aware.
