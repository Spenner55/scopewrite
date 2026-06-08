# ScopeWrite Current Repo State

Last reviewed: 2026-06-08

This document describes the current working tree, including local uncommitted files and modifications. It is an implementation snapshot, not a product roadmap.

## Summary

ScopeWrite is a Python CLI for creating and driving local-first SaaS demo projects. The CLI command is `sw`, backed by Typer and Rich. Project state is stored inside a `.scopewrite/` directory in each managed project, with YAML files for human-readable state and a SQLite database for structured tracking.

The repo currently has a functional end-to-end skeleton for:

- Creating or initializing ScopeWrite projects.
- Scaffolding a React/Vite frontend, Express/TypeScript backend, PostgreSQL/Prisma app template.
- Generating and approving blueprint documents through the Anthropic Claude API.
- Generating and approving a phase/task implementation plan from approved blueprints.
- Generating per-task prompt files from the approved plan.
- Running tasks through a Claude Code adapter and recording transcripts.
- Running validation commands and recording results.
- Auditing task output through git diff and transcript display.
- Committing task changes through a gated `sw commit task` flow.

The automated test suite currently passes: `120 passed in 4.76s` from `pytest`.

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
- `pydantic` and `pydantic-settings` for configuration and preset models.
- `anthropic` for Claude-backed blueprint and plan generation.

Development commands are configured through Hatch:

- `hatch run test`
- `hatch run lint`
- `hatch run typecheck`

## CLI Surface

Top-level commands:

- `sw init` initializes `.scopewrite/` in an existing repo.
- `sw new` runs the guided SaaS app creation flow.
- `sw scaffold` creates a project directly from a stack preset.
- `sw doctor` checks local tool availability.
- `sw status` shows profile, blueprint, and task status.
- `sw audit <task-id>` shows git changes and the last transcript for a task.

Subcommands:

- `sw templates list|show`
- `sw blueprint generate|list|approve`
- `sw plan generate|list|approve`
- `sw prompts generate|list|show`
- `sw run task|next|list`
- `sw validate run|list`
- `sw commit task|list`

## State Model

Every managed project has a `.scopewrite/` directory. Initialization creates the core directory structure:

- `.scopewrite/project-profile.yml`
- `.scopewrite/state.db`
- `.scopewrite/blueprints/`
- `.scopewrite/phases/`
- `.scopewrite/tasks/`
- `.scopewrite/runs/`
- `.scopewrite/prompts/`

Projects created through `sw new` or `sw scaffold` also get `.scopewrite/intake.yml`, which is used by blueprint generation.

The SQLite schema currently tracks:

- `projects`
- `phases`
- `tasks`
- `runs`
- `blueprints`
- `validations`
- `commits`

The DB is initialized lazily through `scopewrite.db.schema.init_db`.

## Configuration

Configuration is merged from:

1. Global config: `~/.scopewrite/config.yml`
2. Project config: `.scopewrite/config.yml`

The CLI callback ensures the global config exists before commands run.

Important defaults:

- Preferred agent: `claude-code`
- Claude Code command: `claude`
- Codex command: `codex`
- Anthropic model: `claude-opus-4-8`
- Anthropic max tokens: `4096`
- Validation command: empty until configured
- Safety gates enabled for blueprint approval, task approval, and commit approval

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

The generated README includes local setup steps for frontend, backend, PostgreSQL, Prisma migration, and health checks.

## Functional Workflow

### 1. Create Or Initialize A Project

`sw new` is the guided path. It asks for app name, idea, stack, app size, auth mode, billing mode, and optional richer product context.

`sw scaffold` is the direct path. It creates a project from a ready template with default demo settings.

`sw init` initializes ScopeWrite state inside the current directory and runs `git init` if needed.

### 2. Generate Blueprints

`sw blueprint generate` reads `.scopewrite/intake.yml` and streams seven Markdown blueprint documents from the Anthropic API:

- `product.md`
- `demo-scope.md`
- `frontend.md`
- `backend.md`
- `database.md`
- `testing.md`
- `security.md`

Generated files are written to `.scopewrite/blueprints/`.

This requires:

- The `anthropic` Python package.
- `ANTHROPIC_API_KEY` in the environment.
- Network access to the Anthropic API.

`sw blueprint approve` records approved blueprints in SQLite. Planning only reads approved blueprints.

### 3. Generate And Approve A Plan

`sw plan generate` loads approved blueprints, asks Claude for YAML, parses it into phases/tasks, writes `.scopewrite/plan.yml`, and persists phases/tasks to SQLite.

`sw plan approve` marks `plan.yml` as approved and updates phase status in the DB.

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

The only implemented adapter is `claude-code`. It checks `claude --version` and runs:

```bash
claude -p "<task prompt>"
```

Task execution records:

- A run row in SQLite.
- A transcript at `.scopewrite/transcripts/<task-id>/<timestamp>.txt`.
- Task status transitions: `in_progress`, then `done` or `failed`.

The `codex` and `manual` agent config options exist in configuration, but no runner adapters are implemented for them yet.

### 6. Validate

`sw validate run` executes a shell command in the project root, streams output, and records the result in SQLite.

The command can come from:

- `--cmd`
- `.scopewrite/config.yml` at `validation.cmd`

Without either, validation exits with an error.

### 7. Audit

`sw audit <task-id>` displays:

- `git diff --stat HEAD`
- The most recent transcript for the task

With `--full`, it also displays the full git diff and the full transcript.

### 8. Commit

`sw commit task <task-id>` stages all changes with `git add -A`, commits them, and records the commit in SQLite.

The default commit message is:

```text
feat(<task-id>): <task title>
```

The command has an approval prompt unless `--yes` is passed or commit approval is disabled in config.

## What Is Currently Tested

The test suite covers the main non-network behavior:

- Config loading and global/project merge behavior.
- Project state initialization and profile loading.
- Preset definitions.
- Template rendering and scaffold creation.
- Blueprint specs, intake loading, and blueprint file writes.
- Plan parsing, saving, loading, approval, and DB persistence.
- Prompt generation and prompt lookup.
- Claude Code adapter command construction and availability checks.
- Task run bookkeeping, transcript writes, task status changes, and run history.
- Validation command execution and result storage.
- Git helper behavior and commit recording.
- Audit helpers for git diff/status and transcript retrieval.

Networked Claude calls are not exercised as real API calls in tests.

## Current Limitations

- Only the React/Express/Postgres template is scaffoldable. The Django preset is declared but has no template files.
- Blueprint and plan generation depend on Anthropic API availability and `ANTHROPIC_API_KEY`.
- Task execution only supports the Claude Code adapter.
- Validation is generic shell execution; there is no preset-aware validation orchestration yet.
- `sw commit task` stages all working tree changes, not only files related to a task.
- Plan approval marks phases approved, but individual task approval remains stored as `approved = 0`; the current run gate checks plan approval rather than per-task approval.
- Some command completion messages still say "coming soon" for flows that now exist.
- The safety configuration includes options that are not all enforced across the full workflow yet.

## Practical Status

The repo is usable as a local CLI prototype. The core state machine and file generation pipeline are in place and covered by tests. A user can scaffold a supported demo app, generate planning artifacts through Claude, approve them, create task prompts, run Claude Code against those prompts, validate the result, audit the transcript and diff, and commit the task.

The most important remaining work is broadening adapter support, tightening task-level approval semantics, adding scaffold templates for declared presets, and making validation/commit behavior more task-aware.
