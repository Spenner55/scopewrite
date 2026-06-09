# ScopeWrite Hardening Audit

Last reviewed: 2026-06-09

This is a structured hardening backlog for the current repo state. It keeps completed audit items visible so future work has context, but remaining work is called out explicitly.

## Current Verification Snapshot

- `python -m pytest` passes: `318 passed in 11.53s`.
- `ruff check src tests` fails on 5 unused imports in tests:
  - `tests/test_cli_integration.py`: unused `init_db`
  - `tests/test_git_utils.py`: unused `GitStatusSummary`
  - `tests/test_planner.py`: unused `_build_phases`
  - `tests/test_redaction.py`: unused `pytest`
  - `tests/test_redaction.py`: unused `TRANSCRIPT_TRUNCATION_MARKER`
- `mypy src` could not run because `mypy` is not installed in the active environment.

## Status Summary

Completed or mostly completed:

- Explicit blueprint/plan generator selection and validation.
- Safety flags now affect blueprint and plan auto-approval, and commit approval.
- Validation execution now has shell control, timeout, redaction, and bounded stored output.
- Git read helpers report failures, commit flow verifies task IDs, and commit UI shows staged/unstaged/untracked files.
- Plan/profile/intake YAML validation is stricter.
- DB schema has versioning, status constraints, migrations, and a transaction helper.
- Claude Code runner respects configured command/model, validates permission mode, supports timeouts, uses stream-json display, and writes redacted/truncated transcripts.
- Scaffold creation is atomic.
- Template rendering is binary-safe and fails unresolved placeholders.
- Project discovery is centralized in `scopewrite.commands._helpers.require_project_root`.
- CLI-level integration coverage has expanded.
- Generated project `.gitignore` documents local ScopeWrite state vs planning artifacts.

Still open:

- Clean up lint failures and make type checking reproducible in the active dev environment.
- Add path-aware commit staging; the current flow still stages all changes with `git add -A`.
- Add preset-aware validation orchestration.
- Implement a manual approval bridge for interactive agent prompts.
- Add Codex or other task runner adapters.
- Add the missing Django template or remove the declared preset until it is scaffoldable.
- Decide whether individual task approvals should become first-class gates instead of only plan approval.

## Task 1: Make Development Checks Reproducible

**Status:** Partially complete.

`pyproject.toml` now declares `pytest`, `pytest-rich`, `ruff`, `mypy`, and `types-PyYAML` in the Hatch default environment. The active shell still does not have `mypy` installed, and `ruff check src tests` currently fails on 5 unused imports in tests.

**Remaining work:**

- Remove the 5 unused imports reported by `ruff`.
- Run `hatch run lint`, `hatch run test`, and `hatch run typecheck` from a clean environment.
- Fix strict mypy issues if they appear once the Hatch environment is used.
- Optional: add CI if checks should run on pushes.

**Acceptance criteria:**

- `hatch run lint` passes.
- `hatch run test` passes.
- `hatch run typecheck` runs from project tooling without requiring globally installed packages.

## Task 2: Replace Dynamic Generator Injection With Explicit Generator Selection

**Status:** Complete.

`stream_blueprint` and `stream_plan` accept an explicit `generator` argument. Generator values are validated against `anthropic`, `claude-code`, `codex`, and `ollama`. The command layer resolves configured defaults or CLI overrides without injecting a non-model attribute.

**Residual risk:**

- Real external generator calls are mocked in normal tests; manual smoke tests are still useful for CLI/version compatibility.

## Task 3: Align Safety Config With Real Command Behavior

**Status:** Mostly complete.

Implemented behavior:

- `safety.require_blueprint_approval=false` auto-approves generated blueprints in SQLite.
- `safety.require_task_approval=false` auto-approves generated plans.
- `safety.require_commit_approval=false` skips the commit confirmation prompt.

The old unused `block_env_creation` and `git.auto_commit` settings are no longer present in `ScopeWriteConfig`.

**Remaining work:**

- Decide whether task-level `tasks.approved` should be used as a real run gate or removed/renamed. Today the run gate checks approved plan state, while individual tasks remain `approved = 0`.

## Task 4: Harden Validation Command Execution

**Status:** Complete for the originally identified risks.

Validation now:

- Defaults to `shell=False` with `shlex.split`.
- Supports explicit `validation.shell=true`.
- Enforces `validation.timeout_seconds`.
- Redacts stored output.
- Bounds stored output with `validation.max_output_bytes`.
- Records timeout failures.

**Future improvement:**

- Add stack/preset-aware validation shortcuts, such as frontend tests, backend tests, migration checks, and health checks for the generated React/Express/Postgres template.

## Task 5: Make Git Operations Safer And More Explicit

**Status:** Partially complete.

Implemented behavior:

- Git status/diff helpers report non-zero git failures.
- `sw commit task` verifies the task exists even when a custom message is supplied.
- The commit command displays staged, unstaged, and untracked files before approval.
- The command warns when known local ScopeWrite state files would be committed.

**Remaining work:**

- Replace unconditional `git add -A` with explicit path selection or a staged-only mode.
- Enforce the generated local-state ignore policy during commit, rather than warning only.
- Consider excluding `.scopewrite/state.db`, transcripts, and prompts by default even if they are not ignored.

**Acceptance criteria for remaining work:**

- `sw commit task` cannot commit unrelated files without an explicit, visible decision.
- Users can commit only selected paths or only already-staged files.
- Local execution state is not committed by accident.

## Task 6: Add Strict YAML And Plan Shape Validation

**Status:** Mostly complete.

Implemented behavior:

- `intake.yml`, `project-profile.yml`, and `plan.yml` top-level shapes are checked.
- Plan parsing handles fenced output, preamble before `phases:`, bare phase lists, and `<think>...</think>` blocks.
- Phase/task IDs are validated for format and uniqueness.
- Required titles are checked before DB writes.

**Remaining work:**

- Consider replacing the current explicit validators with Pydantic models if the YAML shape grows.
- Add deeper profile field type validation beyond the required `name` and `stack` fields.

## Task 7: Make Database Writes Transactional And Add Integrity Constraints

**Status:** Partially complete.

Implemented behavior:

- `db_transaction()` centralizes transaction handling.
- Fresh DBs include `schema_version`.
- Existing v1 DBs migrate to v2.
- Status `CHECK` constraints exist for projects, phases, tasks, runs, and validations.
- Plan saves and run status transitions use transactions.

**Remaining work:**

- Wrap validation result and commit record writes in transactions for consistency.
- Decide whether `tasks.phase_id` should remain a stable phase slug or become a foreign key.
- Add foreign keys for `runs.task_id`, `validations.task_id`, and `commits.task_id` if task identity should be enforced at the DB layer.

## Task 8: Harden Agent Runner Configuration And Process Handling

**Status:** Mostly complete for Claude Code.

Implemented behavior:

- `ClaudeCodeAdapter` uses configured `claude_code_cmd`.
- `run_claude_model` is passed as `--model`.
- Permission mode is validated against `acceptEdits`, `auto`, and `bypassPermissions`.
- `--permission-mode` is exposed on `sw run task` and `sw run next`.
- The runner validates task existence before launching.
- Optional run timeout terminates the child process and marks the run failed.
- Claude Code task runs use `--output-format stream-json`.

**Remaining work:**

- Add a manual approval bridge for shell-command prompts in `acceptEdits` mode.
- Add Codex or other task adapters.
- Decide whether the run command should reject unknown configured adapters earlier in CLI validation.

## Task 9: Add Secret Redaction And Output Size Limits For Stored Artifacts

**Status:** Complete for transcripts and validation output.

Implemented behavior:

- Shared redaction helper covers common API keys, bearer tokens, GitHub tokens, database URLs with credentials, private keys, and secret-like environment variable assignments.
- Runner redacts transcript lines before storing them.
- Validation redacts output before storing it.
- Transcript and validation stored-output sizes are bounded.
- Timeout/truncation markers are written for bounded artifacts.

**Remaining work:**

- Audit display does not currently add extra visual emphasis for already-redacted content; it displays the stored transcript as-is.
- Add redaction to any future approval-bridge audit lines before writing transcripts.

## Task 10: Make Scaffold Creation Atomic

**Status:** Complete.

`create_project` now renders into a temporary sibling directory, initializes git and ScopeWrite state there, and renames it to the final slug only after all steps succeed. Failures remove the temporary directory.

## Task 11: Make Template Rendering Binary-Safe And Placeholder-Safe

**Status:** Complete.

Template rendering now:

- Reads template files as bytes.
- Copies binary files without UTF-8 decoding.
- Performs placeholder substitution for text files.
- Fails if unresolved `{{PLACEHOLDER}}` values remain.

## Task 12: Consolidate Project Discovery And CLI Error Handling

**Status:** Mostly complete.

Project-root lookup is centralized in `scopewrite.commands._helpers.require_project_root`, and command modules use it. Several previous silent DB-read failures now emit warnings.

**Remaining work:**

- Continue replacing broad exception handling with targeted exceptions where list/status commands can distinguish corrupt state from empty state.
- Add shared helpers for common Typer exits if repeated patterns grow again.

## Task 13: Expand CLI-Level Integration Tests

**Status:** Mostly complete.

The test suite now includes CLI integration coverage for core command wiring, list flows, approvals, invalid generator flag combinations, and not-in-project behavior.

**Remaining work:**

- Keep expanding CLI tests as new adapters, approval bridge behavior, and preset-aware validation are added.
- Add manual smoke-test notes for real external CLIs separately from CI-safe tests.

## Task 14: Document And Enforce Generated Project Ignore Rules

**Status:** Partially complete.

Implemented behavior:

- The generated React/Express/Postgres `.gitignore` excludes dependency folders, build outputs, `.env`, logs, `.scopewrite/state.db`, `.scopewrite/transcripts/`, and `.scopewrite/prompts/`.
- The file documents that `.scopewrite/blueprints/`, `.scopewrite/plan.yml`, and `.scopewrite/intake.yml` are source-controlled planning artifacts.
- The commit command warns when known local ScopeWrite state files would be committed.

**Remaining work:**

- Enforce the policy in commit staging instead of warning only.
- Add snapshot coverage if future templates are added.

## New Task 15: Add Manual Approval Bridge For Agent Prompts

**Status:** Open.

See `docs/manual-approval-bridge-blueprint.md` for the detailed design.

**Why:** Claude Code in `acceptEdits` mode can still prompt for shell-command approval. ScopeWrite currently reads stdout and does not attach an approval-aware stdin bridge. A prompt can hang unless `agent.run_timeout_seconds` is configured or a more permissive Claude permission mode is used.

**Scope:**

- New process interaction layer, likely `src/scopewrite/agent_process.py`.
- Claude Code approval prompt detection.
- Future Codex task adapter support.
- Runner transcript/audit integration.
- Unit tests with fake subprocesses.

**Acceptance criteria:**

- Recognized approval prompts are surfaced clearly to the user.
- User approval/denial is sent back to the agent process.
- Non-interactive or timed-out prompts deny/fail clearly.
- Approval decisions are redacted as needed and visible in transcripts.
- Existing run timeout, transcript, and stream-json behavior remains intact.

## New Task 16: Add Missing Scaffold Template Or Remove Preset

**Status:** Open.

`django-postgres` is declared as a preset but has no template files, so it is visible as a preset but not scaffoldable.

**Acceptance criteria:**

- Either add `src/scopewrite/templates/django_postgres/files/` with tested scaffold output, or remove/hide the preset until it is implemented.
