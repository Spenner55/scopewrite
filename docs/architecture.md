# Architecture

ScopeWrite is a local-first CLI (`sw`) for creating and driving small AI-assisted SaaS demo
projects. It is built on [Typer](https://typer.tiangolo.com/) for the command surface and
[Rich](https://rich.readthedocs.io/) for terminal output. Each managed project keeps its own
state inside a `.scopewrite/` directory, combining human-readable YAML artifacts with a SQLite
database for structured tracking.

This document describes how the pieces fit together. For the safety and approval model, see
[security.md](security.md); for the agent approval-bridge design, see
[manual-approval-bridge-blueprint.md](manual-approval-bridge-blueprint.md).

## Tech stack

The package is built from `src/scopewrite` and exposes a single entry point:

```toml
[project.scripts]
sw = "scopewrite.cli:app"
```

| Concern | Library |
| --- | --- |
| CLI framework | `typer` |
| Terminal output | `rich` |
| State serialization | `pyyaml` |
| Configuration models | `pydantic`, `pydantic-settings` |
| Anthropic API generation | `anthropic` |

Development tasks run through Hatch: `hatch run test`, `hatch run lint`, `hatch run typecheck`.
CI runs all three on Python 3.11 and 3.12.

## CLI surface

Top-level commands:

- `sw init` — initialize `.scopewrite/` state in an existing repo.
- `sw new` — guided SaaS app creation flow.
- `sw scaffold` — create a project directly from a stack preset.
- `sw scan` — detect stack files, languages, and likely validation commands.
- `sw doctor` — check local tool availability (`--fix` repairs stale runs).
- `sw status` — show profile, blueprint, plan, task, validation, and commit status.
- `sw commit-msg <task-id>` — generate a commit message artifact.
- `sw pr-desc <task-id>` — generate a PR description artifact.
- `sw history` — show the task lifecycle event ledger.

Command groups:

- `sw templates list|show`
- `sw blueprint generate|list|approve`
- `sw plan generate|list|approve`
- `sw task create|list|show|approve`
- `sw prompts generate|list|show` (alias: `sw prompt`)
- `sw run task|next|list`
- `sw validate run|list`
- `sw audit run|show`
- `sw commit task|list`

Project-root discovery is centralized in `scopewrite.commands._helpers.require_project_root`, so
every command resolves the active project the same way.

## The pipeline

ScopeWrite drives a project through a sequence of stages, each producing artifacts the next stage
consumes. Generation steps can run against local Ollama, the Anthropic API, the Claude Code CLI,
or the Codex CLI; approval gates sit between the steps that produce planning artifacts and the
steps that change code.

### 1. Create or initialize

- `sw new` is the guided path: it asks for app name, idea, stack, size, auth mode, billing mode,
  and optional product context, then scaffolds the project.
- `sw scaffold` is the direct path: it creates a project from a ready template with default demo
  settings.
- `sw init` initializes ScopeWrite state inside the current directory and runs `git init` if
  needed.

### 2. Generate blueprints

`sw blueprint generate` reads `.scopewrite/intake.yml` and streams seven Markdown documents into
`.scopewrite/blueprints/`: `product.md`, `demo-scope.md`, `frontend.md`, `backend.md`,
`database.md`, `testing.md`, and `security.md`.

The generator defaults to local Ollama and can be overridden per invocation with `--ollama`,
`--claude` (Anthropic API), or `--codex`. Only one generator flag is accepted at a time, and
invalid configured generator values fail with a clear error.

`sw blueprint approve` records approved blueprints in SQLite. Planning only reads approved
blueprints.

### 3. Generate and approve a plan

`sw plan generate` loads approved blueprints, asks the selected generator for YAML, parses and
validates the plan shape, writes `.scopewrite/plan.yml`, and persists phases and tasks to SQLite.
Parsing tolerates common model-output wrappers (markdown fences, preamble before `phases:`, bare
phase lists, `<think>...</think>` blocks) but validates the final structure: phase and task IDs
must be unique and use only letters, digits, hyphens, or underscores.

`sw plan approve` marks the plan approved and updates phase status in the database.

### 4. Generate task prompts

`sw prompts generate` requires an approved plan and writes one prompt file per task to
`.scopewrite/prompts/<phase-id>/<task-id>.md`. Each prompt bundles project and stack context, the
current phase and task focus, the full plan overview, implementation guidelines, and the approved
blueprint content.

### 5. Run tasks

`sw run task <task-id>` and `sw run next` require an approved plan, an approved task, and a
generated prompt. The Claude Code adapter verifies the configured command with `--version` and
launches:

```bash
claude -p --output-format stream-json --permission-mode <mode> --model <model> "<task prompt>"
```

The runner parses Claude Code `stream-json` events: assistant text is streamed to stdout,
tool-use events render as concise `[tool]` lines, and raw result/tool-result JSON is suppressed
from display. Each run records a row in SQLite, writes a redacted and size-bounded transcript to
`.scopewrite/transcripts/<task-id>/<timestamp>.txt`, and transitions task status through
`in_progress` to `done` or `failed`. An optional `agent.run_timeout_seconds` terminates the child
process, writes a timeout marker, and marks the run failed.

Available run adapters are `claude-code`, `codex`, `manual` (prompt export), and `fake` (an
offline adapter used for deterministic demos and tests).

### 6. Validate

`sw validate run` executes a validation command in the project root, streams output, and records
the result in SQLite. The command comes from `--cmd` or `validation.cmd` in config. By default it
uses `shlex.split` with `shell=False`; shell features require `validation.shell=true`. Stored
output is redacted, bounded by `validation.max_output_bytes`, and subject to
`validation.timeout_seconds`.

### 7. Audit

`sw audit run <task-id>` generates JSON and Markdown audit artifacts under
`.scopewrite/audits/<task-id>/` and prints a verdict — `pass`, `needs_manual_review`, or `fail` —
based on git changes, validation results, and the run transcript. `sw audit show <task-id>`
displays the most recent audit (`git status --short`, `git diff --stat HEAD`, and the latest
transcript), with `--full` adding the complete diff and transcript.

### 8. Commit

`sw commit task <task-id>` verifies the task exists, builds or accepts a commit message, shows a
categorized file summary, then stages and commits only the in-scope changes: files matching the
task's `allowed_files` (when defined), excluding local ScopeWrite state unless `--include-state`
is passed, and refusing outright if any staged change matches `forbidden_files`. With
`safety.audit_before_commit_required=true` (the default), the task must have a non-failing audit
first; `--force` overrides with a warning. The default message is `feat(<task-id>): <task title>`,
optionally replaced by an Ollama-generated conventional commit message when configured.

## State model

Every managed project has a `.scopewrite/` directory. Initialization creates:

- `project-profile.yml` — project identity and stack.
- `state.db` — SQLite database (see below).
- `blueprints/`, `phases/`, `tasks/`, `runs/`, `prompts/` — artifact directories.

Projects created through `sw new` or `sw scaffold` also get `intake.yml`, consumed by blueprint
generation. Task transcripts are written lazily under `transcripts/<task-id>/`.

The SQLite schema tracks `schema_version`, `projects`, `phases`, `tasks`, `runs`, `blueprints`,
`validations`, and `commits`. Fresh databases initialize at schema version 2, which adds status
`CHECK` constraints and keeps `tasks.phase_id` as the stable phase slug. Existing v1 databases are
migrated by `scopewrite.db.schema.migrate_db`, and writes go through a shared `db_transaction()`
helper.

## Configuration

Configuration merges a global file (`~/.scopewrite/config.yml`) with a project file
(`.scopewrite/config.yml`); the CLI callback ensures the global config exists before commands run.
Notable defaults:

- Preferred agent: `claude-code`
- Blueprint / plan / commit generator: `ollama`
- Run adapter: `claude-code`
- Ollama host / model: `http://localhost:11434` / `llama3`
- Anthropic model (blueprint, plan, and run): `claude-sonnet-4-6`
- Claude permission mode: `acceptEdits`
- Transcript max size: 5,000,000 bytes
- Validation timeout: 60 seconds; max stored output: 1,000,000 bytes; shell mode off
- Approval gates enabled for blueprint, task, and commit approval

Blueprint and plan generators are validated against `anthropic`, `claude-code`, `codex`, and
`ollama`.

## Templates and presets

Two stack presets are declared: `react-express-postgres` (the primary V1 preset, with template
files on disk) and `django-postgres`. The React/Express/Postgres scaffold produces a Vite React
TypeScript `frontend/`, an Express TypeScript `backend/`, a `prisma/schema.prisma`, root project
files (`README`, `AGENTS`, `CLAUDE`, `.gitignore`, `.env.example`), an initialized git repository,
and ScopeWrite project state.

Scaffolding is atomic: it renders into a temporary sibling directory, initializes git and state
there, then renames it to the final path; a failed scaffold cleans up the temporary directory.
Template rendering reads files as bytes, copies binary files without text decoding, and fails if
unresolved `{{PLACEHOLDER}}` values remain. The generated `.gitignore` excludes dependency
folders, build outputs, `.env`, logs, `.scopewrite/state.db`, transcripts, and prompts, while
intentionally source-controlling planning artifacts (`blueprints/`, `plan.yml`, `intake.yml`).

## Testing

The suite covers the non-network behavior of every stage: config loading and merge, approval-gate
behavior, state initialization and profile loading, presets, template rendering and scaffold
creation, blueprint specs and generator validation, plan parsing/validation/persistence, prompt
generation, the Claude Code adapter (command construction, permission-mode validation,
stream-json parsing, timeout handling, transcript writes, status transitions), validation
execution, git helpers and commit gating, audit helpers, schema versioning and migrations, and
CLI integration flows. Networked calls to Anthropic, Ollama, Claude Code, and Codex are mocked
rather than exercised as real external calls.
