# ScopeWrite

[![CI](https://github.com/Spenner55/scopewrite/actions/workflows/ci.yml/badge.svg)](https://github.com/Spenner55/scopewrite/actions/workflows/ci.yml)

ScopeWrite is a local-first CLI foreman for planning, scaffolding, running, validating, auditing, and committing AI-assisted SaaS demo work.

It stores project state in the repo it manages, keeps human-readable planning artifacts on disk, and puts approval gates around the parts of the workflow that can change code or create commits.

## The Workflow at a Glance

ScopeWrite walks an app idea through one reviewable pipeline. Every arrow that
can change code or history has a human approval gate.

```text
  scaffold / init      blueprint        plan          task          prompt
  ┌──────────────┐   ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────┐
  │ new project  │──▶│ generate │──▶│ generate │──▶│  create  │──▶│ generate │──┐
  │ or existing  │   │ approve  │   │ approve  │   │  approve │   │          │  │
  └──────────────┘   └──────────┘   └──────────┘   └──────────┘   └──────────┘  │
                                                                               ▼
        commit            pr-desc           audit          validate          run
   ┌──────────────┐   ┌────────────┐   ┌──────────┐   ┌────────────┐   ┌──────────┐
   │ guarded,     │◀──│ describe   │◀──│ review   │◀──│ run checks │◀──│ agent    │
   │ approval     │   │ the change │   │ the work │   │            │   │ executes │
   └──────────────┘   └────────────┘   └──────────┘   └────────────┘   └──────────┘
```

## Table of Contents

- [What It Does](#what-it-does)
- [Requirements](#requirements)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [End-to-End in One Block](#end-to-end-in-one-block)
- [Use ScopeWrite On An Existing Repo](#use-scopewrite-on-an-existing-repo)
- [Standard Workflow](#standard-workflow)
  - [1. Generate Blueprints](#1-generate-blueprints)
  - [2. Generate And Approve A Plan](#2-generate-and-approve-a-plan)
  - [3. Create And Approve Task Files](#3-create-and-approve-task-files)
  - [4. Generate Task Prompts](#4-generate-task-prompts)
  - [5. Run A Task](#5-run-a-task)
  - [6. Validate](#6-validate)
  - [7. Audit](#7-audit)
  - [8. Generate Commit And PR Artifacts](#8-generate-commit-and-pr-artifacts)
  - [9. Commit Changes](#9-commit-changes)
- [Safe Offline Demo Mode](#safe-offline-demo-mode)
- [Project State](#project-state)
- [Configuration](#configuration)
- [Command Reference](#command-reference)
- [Development](#development)

## What It Does

- Creates new demo applications from stack presets.
- Initializes ScopeWrite state in an existing repository.
- Generates product and technical blueprints from an app idea.
- Turns approved blueprints into an implementation plan, or a scoped plan from a single blueprint.
- Creates first-class task YAML files and task prompts.
- Runs tasks through agent adapters such as Claude Code, Codex, manual export, or a fake offline adapter.
- Records transcripts, validation results, audit reports, lifecycle history, commit messages, and PR descriptions.
- Provides guarded commit flow with explicit user approval.

## Requirements

- Python 3.11+
- Git
- Optional: Node.js and npm for the React/Express preset
- Optional: Ollama for local blueprint, plan, branch, and commit-message generation
- Optional: Claude Code CLI or Codex CLI for real agent execution
- Optional: `ANTHROPIC_API_KEY` when using `sw blueprint generate --claude` or `sw plan generate --claude`

Check your environment with:

```bash
sw doctor
```

## Installation

From this repository:

```bash
python3 -m pip install -e .
```

This installs the `sw` command:

```bash
sw --help
```

For development, this project also defines Hatch commands:

```bash
hatch run test
hatch run lint
hatch run typecheck
```

## Quick Start

Not sure what to run next? Let ScopeWrite drive:

```bash
sw guide
```

`sw guide` detects where you are in the workflow, explains the next step in
detail, and asks before running the recommended command for you — from project
creation all the way to the guarded commit. Run it any time; it picks up
wherever you left off.

Two hands-off modes are available once a project exists:

```bash
sw guide --auto    # semi-autonomous: runs steps for you, pauses at approval gates
sw auto            # fully autonomous: runs the whole loop until judged complete
```

`sw guide --auto` runs generate/validate/audit steps without asking, but still
stops for the human-review gates: blueprint approval, plan approval, task
approval — plus the prompt-review and commit confirmations inside run/commit.

`sw auto` bypasses every gate (it asks once up front, or pass `--yes`) and
keeps looping until a completion judge says the project is done:

- `--judge ai` (default) — a model reads the approved blueprints and the task
  pipeline state and returns COMPLETE/INCOMPLETE with the gaps it found
- `--judge criteria` — acceptance commands must all pass
  (`--acceptance-cmd "npm test"`, repeatable, or `auto.acceptance_cmds` in config)
- `--judge none` — pipeline completion (every task committed) is enough

When the judge says INCOMPLETE, the gaps are written as a follow-up blueprint,
planned as a scoped plan, and the loop runs another iteration — up to
`auto.max_iterations`. Judge reports land in `.scopewrite/auto/`.

Create a new app with the guided flow:

```bash
sw new
```

Or scaffold the ready full-stack preset directly:

```bash
sw scaffold --name demo-app --stack react-express-postgres
cd demo-app
sw status
```

The currently scaffoldable preset is:

```text
react-express-postgres
```

It creates a React/Vite frontend, Express/TypeScript backend, PostgreSQL/Prisma schema, starter docs, Git repository, and `.scopewrite/` project state.

Browse presets with:

```bash
sw templates list
sw templates show react-express-postgres
```

## End-to-End in One Block

New to ScopeWrite? This is the entire happy path, from idea to committed change,
in the order you'll run it. The [Standard Workflow](#standard-workflow) below
explains each step in depth — start here to see how the pieces connect.

```bash
# 0. Create the project (guided) and enter it
sw new
cd my-demo-app

# 1. Blueprints: generate, review on disk, approve
sw blueprint generate
sw blueprint approve --all        # or approve one: sw blueprint approve product.md

# 2. Plan: generate, then approve
sw plan generate
sw plan approve

# 3. Tasks: create files, review, approve the one you want to run
sw task create
sw task approve p1-t1             # or approve all: sw task approve --all

# 4. Prompt: turn the task into an agent prompt
sw prompt generate p1-t1

# 5. Run the task with an agent (use --adapter fake to try it offline)
sw run task p1-t1

# 6–7. Validate and audit the result
sw validate run p1-t1
sw audit run p1-t1

# 8–9. Generate commit/PR artifacts, then commit through the guarded flow
sw commit-msg p1-t1
sw pr-desc p1-t1
sw commit task p1-t1
```

> Want to try the whole pipeline without an API key or a real agent? See
> [Safe Offline Demo Mode](#safe-offline-demo-mode), which uses the `fake`
> adapter end to end.

## Use ScopeWrite On An Existing Repo

From the repository root:

```bash
sw init --name my-project --stack react-express-postgres
sw scan
sw status
```

`sw init` creates `.scopewrite/`, writes safe project defaults, and initializes Git if needed. `sw scan` detects stack files, languages, frameworks, package manager, Git root, and likely validation commands.

## Standard Workflow

### 1. Generate Blueprints

Blueprint generation reads `.scopewrite/intake.yml`, which is created by `sw new` and `sw scaffold`.

```bash
sw blueprint generate
sw blueprint list
```

By default, ScopeWrite uses local Ollama for blueprint generation. You can override the generator for a single run:

```bash
sw blueprint generate --ollama
sw blueprint generate --claude
sw blueprint generate --codex
sw blueprint generate --codex --codex-model gpt-5.5 --codex-reasoning-effort high
```

Review the generated files in `.scopewrite/blueprints/`, then approve them. You can
approve every blueprint at once, or approve them one at a time by filename:

```bash
sw blueprint approve --all          # approve all generated blueprints
sw blueprint approve product.md     # approve a single blueprint by filename
```

### 2. Generate And Approve A Plan

```bash
sw plan generate
sw plan list
sw plan approve
```

The plan is written to `.scopewrite/plan.yml` and persisted into the local SQLite state database.

#### Scoped Plans From A Single Blueprint

You can also plan a slice of work from one blueprint without touching the main plan. This is useful in an existing project where several blueprints are already approved and you only want to plan and execute the work described by one of them.

```bash
sw plan generate --blueprint product.md
sw plan approve --plan .scopewrite/plans/product.yml
sw task create --plan .scopewrite/plans/product.yml
sw prompts generate --plan .scopewrite/plans/product.yml
```

Scoped plans are written to `.scopewrite/plans/<slug>.yml` and leave `.scopewrite/plan.yml` untouched. Each scoped plan records the blueprint it came from, and its phase and task IDs are prefixed with the blueprint slug (for example `product-p1-t1`) so they never collide with the main plan's tasks or prompts.

Prompts generated with `--plan` include only the source blueprint as context, not every approved blueprint. Anywhere `--plan` is accepted, you can pass the full path, `product.yml`, or just `product`.

Approving a scoped plan syncs its phases and tasks into the state database, so scoped tasks work with `sw run task`, `sw run next`, branching, validation, audit, and commit flows exactly like main-plan tasks. `sw plan list` shows the main plan and all scoped plans, and regenerating the main plan does not remove scoped plan state.

### 3. Create And Approve Task Files

```bash
sw task create
sw task list
sw task show p1-t1
sw task approve p1-t1               # approve a single task by ID
sw task approve --all              # approve all pending tasks at once
```

Task files live in `.scopewrite/tasks/`. They are intended to be reviewed and edited before execution. A task can define its goal, allowed files, forbidden files, validation commands, risk level, non-goals, and audit checklist.

### 4. Generate Task Prompts

```bash
sw prompt generate p1-t1
sw prompt show p1-t1
```

`sw prompt` and `sw prompts` are aliases. Generated prompt files are written under `.scopewrite/prompts/`.

### 5. Run A Task

Run a specific task:

```bash
sw run task p1-t1
```

Or run the next pending task:

```bash
sw run next
```

The default task adapter is `claude-code`. Available adapters are:

- `claude-code`: runs the Claude Code CLI.
- `codex`: runs the Codex CLI.
- `manual`: exports the prompt for manual execution.
- `fake`: records a deterministic successful transcript without changing files.

Examples:

```bash
sw run task p1-t1 --adapter claude-code
sw run task p1-t1 --adapter codex
sw run task p1-t1 --adapter manual
sw run task p1-t1 --adapter fake
```

Before execution, ScopeWrite requires an approved plan, an approved task file, a generated prompt, and a clean working tree. If you intentionally want to run with local changes present:

```bash
sw run task p1-t1 --allow-dirty
```

With `safety.prompt_review_required: true` (the default), ScopeWrite prints the
prompt path and asks for confirmation before launching a real agent. The gate is
skipped for the `fake` and `manual` adapters; in a non-interactive session it
denies the run with an error instead of prompting.

For Claude Code permission behavior:

```bash
sw run task p1-t1 --permission-mode default          # agent asks on risky commands
sw run task p1-t1 --permission-mode plan             # planning-only, no edits
sw run task p1-t1 --permission-mode acceptEdits      # default; edits without prompts
sw run task p1-t1 --permission-mode bypassPermissions
```

The valid modes are `default`, `plan`, `acceptEdits`, and `bypassPermissions`
(`auto` is accepted as a backward-compatible alias for `default`). The default
comes from `agent.claude_permission_mode` in config, which ships as
`acceptEdits`.

When an agent asks permission to run a command, the approval bridge checks the
command against ScopeWrite's permission policy: block-class commands (e.g.
`curl … | sh`, `git push --force`) are auto-denied without prompting, and
ask-class commands (package installs, `sudo`, network fetches) show the policy
reason in the approval prompt.

The same policy table also guards config-supplied commands that ScopeWrite
runs itself: validator commands and the `auto.acceptance_cmds` that `sw auto`
executes between iterations. A block-class acceptance command is failed
without ever running, so a fat-fingered or malicious entry cannot slip through
the otherwise fully auto-approved loop.

**Known limitation:** in `bypassPermissions` mode the agent never emits
approval prompts, so the bridge — and this policy — cannot intercept anything.
The policy only governs prompts that are actually surfaced (and the
config-supplied commands ScopeWrite runs directly).

#### Difficulty Routing

ScopeWrite can ask a local Ollama model to rate each task's difficulty
(`low` / `medium` / `high`) and route the run to a matching model tier instead
of the static default: the Claude Code model for the `claude-code` adapter, or
the model/reasoning effort for the `codex` adapter.

```bash
sw run task p1-t1 --route        # classify and route this run
sw run task p1-t1 --no-route     # force routing off for this run
```

Routing is off by default; enable it permanently (and customize the tiers)
under `router:` in config (see [Configuration](#configuration)). If Ollama is
unreachable or returns an unusable rating, the run falls back to the
configured model with a warning — classification never blocks execution.

### 6. Validate

Run validation for a task:

```bash
sw validate run p1-t1
```

Validation command precedence is:

1. `--cmd`
2. `validation_commands` from `.scopewrite/tasks/<task-id>.yml`
3. `validation.cmd` from `.scopewrite/config.yml`

Example override:

```bash
sw validate run p1-t1 --cmd "npm test"
```

View validation history:

```bash
sw validate list
```

### 7. Audit

Generate audit artifacts:

```bash
sw audit run p1-t1
```

Show the latest audit:

```bash
sw audit show p1-t1
sw audit show p1-t1 --full
```

Audit artifacts are written under `.scopewrite/audits/<task-id>/`.

### 8. Generate Commit And PR Artifacts

Generate a commit message artifact without staging or committing:

```bash
sw commit-msg p1-t1
sw commit-msg p1-t1 --ollama
```

Generate a PR description artifact without creating a PR:

```bash
sw pr-desc p1-t1
```

Artifacts are written to:

```text
.scopewrite/commit-messages/
.scopewrite/pr-descriptions/
```

With `safety.audit_before_commit_required: true` (the default), both commands —
and `sw commit task` — refuse to run until the task has an audit whose verdict
is not `fail`. Run `sw audit run <task-id>` first, or pass `--force` to
override with a warning.

### 9. Commit Changes

Use ScopeWrite's guarded commit flow:

```bash
sw commit task p1-t1
```

Commits are scoped to the task's file contract:

- If the task file defines `allowed_files`, only matching changes are staged;
  everything else is left uncommitted.
- ScopeWrite local state (`state.db`, transcripts, prompts) is never staged
  unless you pass `--include-state`.
- If any staged change matches the task's `forbidden_files`, the commit is
  refused outright.

Override the message or skip the confirmation prompt:

```bash
sw commit task p1-t1 --message "Implement task p1-t1"
sw commit task p1-t1 --yes
sw commit task p1-t1 --include-state   # also commit ScopeWrite state files
sw commit task p1-t1 --force           # bypass the audit gate (warns)
```

View commit records:

```bash
sw commit list
```

## Safe Offline Demo Mode

After you have an approved plan, task file, and generated prompt, use the fake adapter to exercise the run, validation, audit, commit-message, PR-description, and history paths without invoking an external agent:

```bash
sw task approve p1-t1
sw prompt generate p1-t1
sw run task p1-t1 --adapter fake
sw validate run p1-t1 --cmd "python3 --version"
sw audit run p1-t1
sw commit-msg p1-t1
sw pr-desc p1-t1
sw history --task p1-t1
```

The fake adapter writes a transcript and marks the run successful, but it does not modify application files.

## Project State

ScopeWrite stores local state in `.scopewrite/`:

```text
.scopewrite/
  config.yml
  project-profile.yml
  intake.yml
  plan.yml
  state.db
  blueprints/
  plans/
  tasks/
  prompts/
  runs/
  transcripts/
  validations/
  audits/
  commit-messages/
  pr-descriptions/
  history.jsonl
```

Planning artifacts such as blueprints, tasks, and plans are intentionally readable, reviewable, and committed to git (blueprint, plan, and task commands auto-commit them). Execution records can become large or sensitive; the scaffolded `.gitignore` excludes local execution state — `state.db`, transcripts, prompts, `history.jsonl`, runs, validations, audits, commit-message and PR-description artifacts — and `sw commit task` excludes the same paths unless `--include-state` is passed.

## Configuration

Configuration is merged from:

1. `~/.scopewrite/config.yml`
2. `.scopewrite/config.yml`

Project-level values override global values.

Common settings:

```yaml
agent:
  blueprint_generator: ollama
  plan_generator: ollama
  run_adapter: claude-code
  commit_generator: ollama
  branch_generator: ollama
  claude_code_cmd: claude
  codex_cmd: codex
  ollama_host: http://localhost:11434
  ollama_model: llama3
  claude_permission_mode: acceptEdits

router:
  # Ollama-powered task difficulty classifier + model router for sw run.
  enabled: false
  classifier_model: ""        # empty = agent.ollama_model
  low:
    claude_model: claude-haiku-4-5-20251001
    codex_model: null         # null = Codex CLI default
    codex_reasoning_effort: low
  medium:
    claude_model: claude-sonnet-4-6
    codex_reasoning_effort: medium
  high:
    claude_model: claude-opus-4-8
    codex_reasoning_effort: xhigh

auto:
  # Fully autonomous loop (sw auto).
  completion_judge: ai        # ai | criteria | none
  acceptance_cmds: []         # shell commands; all must exit 0 (judge: criteria)
  acceptance_timeout_seconds: 300
  judge_generator: ""         # empty = agent.blueprint_generator
  judge_anthropic_model: ""   # empty = agent.blueprint_anthropic_model
  max_iterations: 3           # plan → run → judge cycles before giving up
  max_step_attempts: 2        # same-step retries before aborting

safety:
  require_blueprint_approval: true
  require_task_approval: true
  require_commit_approval: true
  prompt_review_required: true
  audit_before_commit_required: true

validation:
  cmd: ""
  timeout_seconds: 60
  max_output_bytes: 1000000
  shell: false
```

## Command Reference

Top-level commands:

```text
sw init
sw new
sw scaffold
sw scan
sw doctor
sw status
sw guide
sw auto
sw commit-msg
sw pr-desc
sw history
```

Command groups:

```text
sw templates list|show
sw blueprint generate|list|approve
sw plan generate|list|approve
sw task create|list|show|approve
sw prompt generate|list|show
sw prompts generate|list|show
sw run task|next|list
sw validate run|list
sw audit run|show
sw commit task|list
```

Use `--help` on any command for exact options:

```bash
sw run task --help
sw validate run --help
```

## Development

**Hatch is the canonical dev entry point.** It manages an isolated environment
with the pinned test, lint, and type-check tooling, so these commands behave the
same on every machine and in CI. All three must exit 0 before a change lands:

```bash
hatch run lint        # ruff check src/ tests/
hatch run typecheck   # mypy src/ (strict)
hatch run test        # pytest
```

If you prefer a manually managed environment, install in editable mode and run
the equivalents directly (you are responsible for installing `ruff` and `mypy`):

```bash
python3 -m pip install -e .
python3 -m pytest
```

The package entry point is defined in `pyproject.toml`:

```toml
[project.scripts]
sw = "scopewrite.cli:app"
```

Source lives under `src/scopewrite/`; tests live under `tests/`.
