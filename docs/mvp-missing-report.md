# Scopewrite MVP Missing Report

## Current Repo Summary

Scopewrite is currently a Python/Typer CLI prototype with local `.scopewrite/` state, SQLite state tracking, blueprint generation/approval, generated implementation plans, prompt files, real Claude Code/Codex runner adapters, validation recording, simple diff/transcript audit display, branch protections, dirty working tree protections, and an approval bridge for agent permission prompts.

It is not yet the requested MVP loop. The current flow is closer to:

`init/new -> blueprint generate/approve -> plan generate/approve -> prompts generate -> run real agent -> validate -> audit display -> commit task`

The requested MVP loop still needs first-class task files, scan, fake/manual execution, command permission policy, audit artifacts/verdicts, non-mutating commit message generation, PR description generation, and a reliable demo path.

## Implemented MVP Pieces

- CLI shell exists via Typer in `src/scopewrite/cli.py:38`, with `init`, `doctor`, `blueprint`, `plan`, `prompts`, `run`, `validate`, `audit`, and `commit` command groups or commands in `src/scopewrite/cli.py:82`.
- `init` creates Scopewrite project state and initializes git if needed in `src/scopewrite/commands/init.py:27` and `src/scopewrite/commands/init.py:55`.
- Local project state directory exists as `.scopewrite/`; state subdirectories are created in `src/scopewrite/state.py:49`, and SQLite is initialized in `src/scopewrite/state.py:73`.
- Project profile loading/writing exists as `.scopewrite/project-profile.yml` in `src/scopewrite/state.py:52` and `src/scopewrite/state.py:77`.
- Config loading exists with global/project merge in `src/scopewrite/config.py:104`; safety defaults require blueprint, task-plan, and commit approval in `src/scopewrite/config.py:69`.
- Blueprint documents can be generated, listed, and approved. Approval state is stored in SQLite in `src/scopewrite/commands/blueprint.py:82` and `src/scopewrite/commands/blueprint.py:161`.
- Plan generation blocks when no approved blueprint exists in `src/scopewrite/commands/plan.py:26`; approved blueprints are loaded from DB in `src/scopewrite/planner.py:73`.
- A simple plan/task model exists with `PlanTask(id, title)` in `src/scopewrite/planner.py:30`, persisted to `.scopewrite/plan.yml` and SQLite in `src/scopewrite/planner.py:264`.
- Prompt files are generated from the approved plan into `.scopewrite/prompts/` in `src/scopewrite/prompt_gen.py:38` and `src/scopewrite/commands/prompts.py:18`.
- Agent adapter protocol and real Claude Code/Codex adapters exist in `src/scopewrite/runner.py:31`, `src/scopewrite/runner.py:43`, and `src/scopewrite/runner.py:69`.
- Agent runs record transcripts and exit codes through the `runs` table in `src/scopewrite/db/schema.py:52` and runner logic in `src/scopewrite/runner.py:240`.
- Dirty working tree protection exists before task execution in `src/scopewrite/runner.py:307`.
- Validation commands can be run and recorded with output, exit code, and timestamp in `src/scopewrite/validator.py:17`, `src/scopewrite/validator.py:74`, and `src/scopewrite/db/schema.py:72`.
- Git diff and diff stat helpers exist in `src/scopewrite/auditor.py:12` and `src/scopewrite/auditor.py:26`.
- Git status parsing and local state file warnings exist in `src/scopewrite/git_utils.py:44`.
- Commit message generation logic exists as an internal helper using Ollama with deterministic fallback in `src/scopewrite/git_utils.py:503` and `src/scopewrite/git_utils.py:523`.
- Branch naming, branch creation, branch reuse, and branch persistence are implemented in `src/scopewrite/git_utils.py:187` and `src/scopewrite/git_utils.py:382`.

## Partially Implemented Pieces

### CLI Foundation

- Current state: Core Typer app exists with `init`, `doctor`, `run`, `validate`, `audit`, and related planning commands in `src/scopewrite/cli.py:38`.
- Missing behavior: The MVP command surface is not present. There is no `scan`, no `task` command group, no singular `prompt` command, no `commit-msg`, and no `pr-desc`. Existing `commit task` stages and commits, which is explicitly not the MVP `commit-msg` behavior.
- Relevant files: `src/scopewrite/cli.py`, `src/scopewrite/commands/`.
- Recommended next step: Add explicit MVP command groups: `scan`, `task`, `prompt`, `commit-msg`, and `pr-desc`. Keep `commit task` as non-MVP or hide it from the happy path.

### Project Config And State

- Current state: `.scopewrite/` state exists; project profile and SQLite DB are created by `init_project_state` in `src/scopewrite/state.py:44`. Config models exist in `src/scopewrite/config.py:69`.
- Missing behavior: `sw init` does not write `.scopewrite/config.yml`. The config model does not expose explicit `auto_commit: false`, `auto_push: false`, `prompt_review_required: true`, or `audit_before_commit_required: true` defaults. `require_commit_approval` is not the same as "audit before commit required."
- Relevant files: `src/scopewrite/config.py`, `src/scopewrite/state.py`, `src/scopewrite/commands/init.py`.
- Recommended next step: Add a project config writer in `init` with blunt safe defaults and add config keys that map directly to the MVP safety rules.

### Repo Scanner

- Current state: Project root detection is based on finding `.scopewrite/` in `src/scopewrite/state.py:32`. Presets contain validation commands in `src/scopewrite/presets.py:54` and `src/scopewrite/presets.py:88`.
- Missing behavior: There is no scanner command or scanner module. It does not detect git root independently, inspect package files, infer validation commands from `package.json`/`pyproject.toml`, or write a scanned project profile.
- Relevant files: `src/scopewrite/state.py`, `src/scopewrite/presets.py`.
- Recommended next step: Add `src/scopewrite/scanner.py` plus `src/scopewrite/commands/scan.py`; persist `.scopewrite/project-profile.yml` updates and `.scopewrite/validation.yml` or equivalent.

### Blueprint And Task System

- Current state: Approved blueprint docs are tracked in SQLite. Plan generation blocks without approved blueprints. Tasks are stored only as DB rows and simple `plan.yml` entries with id/title/status in `src/scopewrite/planner.py:264`.
- Missing behavior: There are no first-class task files. Tasks do not store goal, allowed files, forbidden files, validation commands, suggested agent, risk level, non-goals, or audit checklist. The `approved` task column exists in `src/scopewrite/db/schema.py:46`, but plan approval approves phases, not individual scoped task files.
- Relevant files: `src/scopewrite/planner.py`, `src/scopewrite/db/schema.py`, `src/scopewrite/commands/plan.py`.
- Recommended next step: Add `src/scopewrite/tasks.py` and `src/scopewrite/commands/task.py`; write `.scopewrite/tasks/<task-id>.yml` as the source of truth for MVP execution.

### Prompt Generation

- Current state: Prompt files are generated and saved locally from plan tasks in `src/scopewrite/prompt_gen.py:38`.
- Missing behavior: Prompts do not include allowed files, forbidden files, validation commands, non-goals, stop conditions, expected output, or architecture docs to read as structured sections. They include full approved blueprints, but not a scoped task contract.
- Relevant files: `src/scopewrite/prompt_gen.py`, `src/scopewrite/commands/prompts.py`.
- Recommended next step: Generate prompts from task files, not from plan title alone. Rename or alias the CLI to `sw prompt generate/show`.

### Agent Execution

- Current state: Adapter interface exists with Claude Code and Codex adapters. The runner captures output into transcripts and records run status/exit code in SQLite.
- Missing behavior: There is no fake adapter and no manual adapter. Valid adapters are only `claude-code` and `codex` in `src/scopewrite/runner.py:169`. If an agent binary is missing, `run_task` errors instead of exporting the prompt and continuing manual flow in `src/scopewrite/runner.py:341`.
- Relevant files: `src/scopewrite/runner.py`, `src/scopewrite/agent_process.py`, `src/scopewrite/commands/run.py`.
- Recommended next step: Add `manual` and `fake` adapters. `manual` should save/export prompt and record a manual transcript placeholder. `fake` should produce deterministic transcript output and exit 0 for demos/tests.

### Permission Policy

- Current state: Agent approval prompt detection exists and labels prompt risk as normal/elevated/unknown in `src/scopewrite/agent_process.py:96`.
- Missing behavior: There is no general command permission policy that classifies proposed commands as allow/ask/block before validation or agent execution. It does not block destructive commands, force push, secret-printing, remote script piping, or deploy commands as a reusable policy.
- Relevant files: `src/scopewrite/agent_process.py`, `src/scopewrite/runner.py`, `src/scopewrite/validator.py`.
- Recommended next step: Add `src/scopewrite/permission_policy.py` with deterministic classification and enforce it in validation and any Scopewrite-owned command execution path.

### Validation Runner

- Current state: `sw validate run` runs a supplied/configured command, captures output, exit code, and timestamp in SQLite.
- Missing behavior: It does not apply a permission policy before running commands. It does not use scanned/task validation commands by default. It stores results in SQLite only, not local result artifacts referenced by audit.
- Relevant files: `src/scopewrite/validator.py`, `src/scopewrite/commands/validate.py`, `src/scopewrite/db/schema.py`.
- Recommended next step: Load validation commands from task files first, then scanner profile/config, apply permission policy, and save `.scopewrite/validations/<task-id>/<timestamp>.json`.

### Git Diff And Change Detection

- Current state: Git status, diff, and diff stat helpers exist. Commit command warns about Scopewrite local state files.
- Missing behavior: No audit-grade change detector writes diff artifacts. It does not flag forbidden file modifications from a task file. It does not flag dependency, env, lockfile, migration, or security-sensitive changes except for a small local state warning used only during commit.
- Relevant files: `src/scopewrite/git_utils.py`, `src/scopewrite/auditor.py`, `src/scopewrite/commands/audit.py`.
- Recommended next step: Add `src/scopewrite/change_detector.py` that returns changed files, diff stat, full diff path, forbidden changes, and sensitive file warnings.

### Audit System

- Current state: `sw audit <task-id>` displays git diff/stat and the latest transcript.
- Missing behavior: It does not combine task, transcript, validation, and git diff into audit artifacts. It does not output JSON/Markdown audit files. It has no deterministic verdict: pass, pass with warnings, fail, or needs manual review. It cannot block auto-commit because auto-commit does not exist and audit-before-commit is not modeled.
- Relevant files: `src/scopewrite/auditor.py`, `src/scopewrite/commands/audit.py`.
- Recommended next step: Replace display-only audit with `src/scopewrite/audit.py` artifact generation. Keep `sw audit show` as a viewer if useful.

### Commit Message Generation

- Current state: Internal commit message helpers exist. `sw commit task` can generate a message, then stages and commits all changes after approval.
- Missing behavior: There is no non-mutating `commit-msg` command. Generated messages are not saved locally as artifacts. Existing commit command violates the MVP default because it runs `git add -A` and `git commit`.
- Relevant files: `src/scopewrite/git_utils.py`, `src/scopewrite/commands/commit.py`, `src/scopewrite/cli.py`.
- Recommended next step: Add `src/scopewrite/commands/commit_msg.py` and save `.scopewrite/commit-messages/<task-id>.txt`; do not stage or commit.

### Run Ledger And History

- Current state: SQLite tables record runs, validations, commits, blueprints, phases, and tasks.
- Missing behavior: There is no append-only task lifecycle ledger. Prompt generation, manual exports, audits, commit-message generation, and PR description generation are not recorded as lifecycle events. JSONL storage requested by the MVP does not exist.
- Relevant files: `src/scopewrite/db/schema.py`, `src/scopewrite/runner.py`, `src/scopewrite/validator.py`.
- Recommended next step: Add `src/scopewrite/ledger.py` writing `.scopewrite/history.jsonl`; record every command outcome and artifact path.

## Missing MVP Pieces

### `sw scan`

- Why it matters: The MVP needs to understand an existing repo before creating tasks or prompts. Without scan, validation commands and repo context are guessed or manually configured.
- Suggested files/modules to add: `src/scopewrite/scanner.py`, `src/scopewrite/commands/scan.py`, tests in `tests/test_scanner.py`.
- Suggested CLI command: `sw scan`.
- Priority: P0.

### First-Class `sw task` Commands

- Why it matters: The current plan tasks are too thin to safely scope agent work. The MVP depends on explicit allowed/forbidden files and validation commands.
- Suggested files/modules to add: `src/scopewrite/tasks.py`, `src/scopewrite/commands/task.py`, `.scopewrite/tasks/<task-id>.yml`.
- Suggested CLI command: `sw task create`, `sw task list`, `sw task show`, `sw task approve`.
- Priority: P0.

### Fake And Manual Agent Adapters

- Why it matters: The safe MVP demo must run without Claude Code or Codex installed. Current execution hard-fails when the real agent is unavailable.
- Suggested files/modules to add: extend `src/scopewrite/runner.py` or split adapters into `src/scopewrite/adapters/`.
- Suggested CLI command: `sw run task <task-id> --adapter fake` and `sw run task <task-id> --adapter manual`.
- Priority: P0.

### Reusable Permission Policy

- Why it matters: Validation and orchestration should never run destructive or sensitive commands just because they came from config, task YAML, or an agent prompt.
- Suggested files/modules to add: `src/scopewrite/permission_policy.py`, `tests/test_permission_policy.py`.
- Suggested CLI command: no separate command required; enforce inside `run` and `validate`.
- Priority: P0.

### Audit Artifacts And Verdicts

- Why it matters: The MVP needs an audit gate, not a terminal diff viewer. Commit message and PR description generation need structured audit input.
- Suggested files/modules to add: `src/scopewrite/audit.py`, `.scopewrite/audits/<task-id>/<timestamp>.json`, `.scopewrite/audits/<task-id>/<timestamp>.md`.
- Suggested CLI command: `sw audit run <task-id>` and `sw audit show <task-id>`.
- Priority: P0.

### Non-Mutating `sw commit-msg`

- Why it matters: The MVP asks for commit message generation, not committing. The existing command can mutate git state.
- Suggested files/modules to add: `src/scopewrite/commands/commit_msg.py`, possibly `src/scopewrite/commit_msg.py`.
- Suggested CLI command: `sw commit-msg <task-id>`.
- Priority: P0.

### `sw pr-desc`

- Why it matters: PR body generation is part of the MVP loop and should summarize task, diff, validation, audit, and commit message without calling GitHub.
- Suggested files/modules to add: `src/scopewrite/pr_desc.py`, `src/scopewrite/commands/pr_desc.py`, `.scopewrite/pr-descriptions/<task-id>.md`.
- Suggested CLI command: `sw pr-desc <task-id>`.
- Priority: P0.

### End-To-End Safe Demo Path

- Why it matters: The MVP must prove the loop works locally without real agents and without mutating git beyond ordinary working tree changes.
- Suggested files/modules to add: integration test in `tests/test_mvp_demo_flow.py`; optionally `docs/demo.md`.
- Suggested CLI command: `sw init -> sw scan -> sw task create/approve -> sw prompt generate -> sw run --adapter fake/manual -> sw validate -> sw audit run -> sw commit-msg -> sw pr-desc`.
- Priority: P0.

### Project Config Safe Defaults Written On Init

- Why it matters: Safe defaults should be visible and local to the project. Relying on implicit Pydantic defaults and global config is too easy to misunderstand.
- Suggested files/modules to add: update `src/scopewrite/config.py` and `src/scopewrite/commands/init.py`.
- Suggested CLI command: `sw init`.
- Priority: P1.

### PR/Commit/Audit Artifact History In Ledger

- Why it matters: SQLite has partial history, but the MVP asks for simple local run history with artifact paths across the full lifecycle.
- Suggested files/modules to add: `src/scopewrite/ledger.py`, `.scopewrite/history.jsonl`.
- Suggested CLI command: implicit across all MVP commands; optional `sw history`.
- Priority: P1.

### Validation Command Detection From Stack Files

- Why it matters: Preset validation commands are not enough for arbitrary existing repos. Scan should infer commands from actual files.
- Suggested files/modules to add: `src/scopewrite/scanner.py` detectors for `package.json`, `pyproject.toml`, `uv.lock`, `requirements.txt`, `Cargo.toml`, etc.
- Suggested CLI command: `sw scan`.
- Priority: P1.

## Recommended Build Order

1. Add explicit config defaults and write `.scopewrite/config.yml` during `sw init`.
2. Add `sw scan` and project profile enrichment from actual repo files.
3. Add first-class task YAML files and `sw task` commands.
4. Rework prompt generation to use task YAML and expose `sw prompt`.
5. Add fake/manual adapters and make missing real agents fall back to manual prompt export.
6. Add reusable permission policy and enforce it in validation.
7. Add validation result artifacts linked from task/run history.
8. Add change detector with forbidden/sensitive file checks.
9. Replace display-only audit with JSON/Markdown audit artifacts and verdicts.
10. Add non-mutating `sw commit-msg`.
11. Add non-mutating `sw pr-desc`.
12. Add append-only `.scopewrite/history.jsonl` events across the full loop.
13. Add an integration test for the safe demo path.

## Do Not Build Yet

- TUI
- Desktop app
- Cloud sync
- Team support
- Exact token accounting
- Autonomous mode
- GitHub PR creation
- Production deployment automation
- Complex local model fine-tuning
