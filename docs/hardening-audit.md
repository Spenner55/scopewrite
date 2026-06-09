# ScopeWrite Hardening Audit

Last reviewed: 2026-06-08

This is a structured backlog for hardening and cleanup work found during a full repo audit. Each top-level task is intended to be independent and can be handed to Claude one at a time. If work has internal dependencies, those steps are grouped as subtasks inside one top-level task.

## Current Verification Snapshot

- `pytest` passes: `120 passed in 4.74s`.
- `ruff check src tests` fails on 13 unused imports.
- `mypy src` could not run because `mypy` is not installed in the active environment.

## Task 1: Make Development Checks Reproducible

**Why:** `pyproject.toml` defines `lint` and `typecheck` scripts, but the default Hatch environment only installs pytest-related tools. A clean contributor environment may not have `ruff` or `mypy`, and the current lint command fails on unused imports.

**Scope:**
- `pyproject.toml`
- Unused imports in `src/` and `tests/`
- Optional: a minimal CI workflow if this repo is meant to run checks on pushes

**Subtasks:**
- Add `ruff` and `mypy` to the Hatch default development dependencies.
- Remove current unused imports reported by `ruff`.
- Run `hatch run lint`, `hatch run test`, and `hatch run typecheck`.
- If strict mypy exposes many failures, fix only type issues directly related to current code shape. Do not refactor behavior in this task.

**Acceptance criteria:**
- `hatch run lint` passes.
- `hatch run test` passes.
- `hatch run typecheck` runs from the project tooling without requiring globally installed packages.

## Task 2: Replace Dynamic Generator Injection With Explicit Generator Selection

**Why:** `cmd_blueprint_generate` and `cmd_plan_generate` inject a non-model `generator` attribute with `cfg.agent.model_copy(update={"generator": ...})`. `stream_blueprint` then reads `agent_cfg.generator`, while `AgentConfig` actually defines `blueprint_generator` and `plan_generator`. This works by accident and weakens type checking.

**Scope:**
- `src/scopewrite/blueprint.py`
- `src/scopewrite/planner.py`
- `src/scopewrite/commands/blueprint.py`
- `src/scopewrite/commands/plan.py`
- Relevant tests

**Subtasks:**
- Change `stream_blueprint` to accept an explicit `generator: str` argument.
- Change `stream_plan` to accept an explicit `generator: str` argument.
- Remove all `model_copy(update={"generator": ...})` usage.
- Validate generator values against a small allowed set: `anthropic`, `claude-code`, `codex`, `ollama`.
- Add unit tests covering configured defaults and CLI override paths without relying on dynamic attributes.

**Acceptance criteria:**
- No code references `agent_cfg.generator`.
- Invalid generator values fail with a clear error.
- Existing blueprint and plan generation tests still pass.

## Task 3: Align Safety Config With Real Command Behavior

**Why:** Several safety settings are present but either unused or misleading. For example, `require_blueprint_approval=false` only changes a message, while plan generation still requires approved blueprints. `require_task_approval=false` also only changes a message, while run/prompt flows still require an approved plan. `block_env_creation` and `git.auto_commit` are currently unused.

**Scope:**
- `src/scopewrite/config.py`
- `src/scopewrite/commands/blueprint.py`
- `src/scopewrite/commands/plan.py`
- `src/scopewrite/commands/prompts.py`
- `src/scopewrite/commands/run.py`
- `src/scopewrite/commands/commit.py`
- Tests for config-driven behavior

**Subtasks:**
- Decide and document exact semantics for each safety flag in code comments or help text.
- If blueprint approval is disabled, either auto-mark generated blueprints approved or let plan generation consume generated blueprints without DB approval.
- If task approval is disabled, either auto-approve the generated plan or allow prompt/run commands to proceed without the plan approval gate.
- Either implement `git.auto_commit` and `block_env_creation` or remove them from config until they are supported.
- Add CLI tests for each safety flag that changes command behavior.

**Acceptance criteria:**
- Every config field in `SafetyConfig` and `GitConfig` affects behavior or is removed.
- User-facing messages match actual behavior.
- There are no approval bypasses except those explicitly configured.

## Task 4: Harden Validation Command Execution

**Why:** `validate_task` runs user/config-provided commands with `shell=True`, no timeout, and unbounded output capture into SQLite. This is risky for automated flows and can hang or bloat `.scopewrite/state.db`.

**Scope:**
- `src/scopewrite/validator.py`
- `src/scopewrite/commands/validate.py`
- `src/scopewrite/config.py`
- Tests for command execution behavior

**Subtasks:**
- Add validation config fields for timeout seconds and max stored output bytes.
- Prefer `shlex.split` plus `shell=False` for validation commands.
- If shell features are intentionally needed, add an explicit `validation.shell: true` config option and make the default `false`.
- Kill timed-out validation processes and record a failed validation with timeout details.
- Truncate stored output with a clear marker while still streaming full output to the terminal if practical.

**Acceptance criteria:**
- Default validation execution does not use a shell.
- Long-running commands time out and are recorded as failed.
- Stored validation output is bounded.
- Tests cover success, failure, timeout, shell-disabled parsing, and output truncation.

## Task 5: Make Git Operations Safer And More Explicit

**Why:** `sw commit task` stages the entire working tree with `git add -A`. That can commit unrelated user work, generated state, or accidental files. Several git read helpers also ignore non-zero git return codes.

**Scope:**
- `src/scopewrite/git_utils.py`
- `src/scopewrite/auditor.py`
- `src/scopewrite/commands/commit.py`
- Tests for git failure and staging behavior

**Subtasks:**
- Add a pre-commit summary that distinguishes staged, unstaged, and untracked files.
- Replace unconditional `git add -A` with an explicit staging strategy, such as `--all` only after confirmation or `--paths` support for selected files.
- Ensure `.scopewrite/state.db`, transcripts, and other local state are not committed unless intentionally included.
- Check return codes in git diff/status helpers and surface clear errors outside a git repo.
- Require the task ID to exist before committing, even when a custom message is supplied.

**Acceptance criteria:**
- `sw commit task` cannot silently commit unrelated files without a visible explicit confirmation.
- Git helper failures are reported instead of treated as empty output.
- Tests cover git command failures and non-existent task IDs.

## Task 6: Add Strict YAML And Plan Shape Validation

**Why:** YAML-loaded state is converted directly into dataclasses or indexed dictionaries. Malformed `intake.yml`, `project-profile.yml`, or model-generated plan YAML can raise unclear exceptions or persist bad state.

**Scope:**
- `src/scopewrite/blueprint.py`
- `src/scopewrite/state.py`
- `src/scopewrite/planner.py`
- Tests for malformed YAML and invalid generated plans

**Subtasks:**
- Introduce Pydantic models or explicit validators for intake, profile, and plan YAML.
- Validate required plan fields before constructing `PlanPhase` and `PlanTask`.
- Validate task ID format and uniqueness.
- Validate phase ID format and uniqueness.
- Return actionable `ValueError` messages for bad YAML or missing keys.

**Acceptance criteria:**
- Malformed YAML does not produce raw `KeyError` or `TypeError` traces in library functions.
- Duplicate task IDs and missing titles are rejected before DB writes.
- Tests cover missing keys, wrong types, duplicate IDs, and fenced/preamble model output.

## Task 7: Make Database Writes Transactional And Add Integrity Constraints

**Why:** State changes are split across multiple writes without shared transaction handling. The schema also stores `tasks.phase_id` as text rather than a foreign key to `phases.id`, and many status fields accept arbitrary strings.

**Scope:**
- `src/scopewrite/db/schema.py`
- `src/scopewrite/planner.py`
- `src/scopewrite/runner.py`
- `src/scopewrite/validator.py`
- `src/scopewrite/git_utils.py`
- Tests around partial failures

**Subtasks:**
- Add a small DB helper for context-managed connections and transactions.
- Wrap multi-step plan saves, run status transitions, validation records, and commit records in transactions where appropriate.
- Add status check constraints for phases, tasks, runs, validations, and projects.
- Decide whether to migrate `tasks.phase_id` to a real phase row ID or consistently document it as the stable phase slug.
- Add a schema version table or migration path before changing existing schemas.

**Acceptance criteria:**
- Partial failures do not leave half-written plan/run state.
- Invalid statuses cannot be inserted through normal DB helpers.
- Existing tests pass with a fresh DB, and new tests cover rollback behavior.

## Task 8: Harden Agent Runner Configuration And Process Handling

**Why:** The runner hardcodes `claude` in `ClaudeCodeAdapter`, while config exposes `claude_code_cmd`, `run_adapter`, and `run_claude_model`. Permission mode accepts any string. Long-running subprocesses have no timeout or cancellation handling.

**Scope:**
- `src/scopewrite/runner.py`
- `src/scopewrite/commands/run.py`
- `src/scopewrite/config.py`
- Runner tests

**Subtasks:**
- Thread `claude_code_cmd` from config into the runner adapter instead of hardcoding `claude`.
- Validate `permission_mode` against supported values: `acceptEdits`, `auto`, `bypassPermissions`.
- Either use `run_claude_model` in the command if Claude Code supports it, or remove/rename the setting so it is not misleading.
- Add optional run timeout configuration with graceful process termination.
- Validate that the task exists in the DB before marking it `in_progress`.

**Acceptance criteria:**
- Runner behavior respects configured command paths.
- Invalid permission modes fail before launching Claude.
- Missing task IDs do not create run rows or mutate task state.
- Tests cover configured command, bad permission mode, task missing from DB, and timeout.

## Task 9: Add Secret Redaction And Output Size Limits For Stored Artifacts

**Why:** Transcripts and validation output are saved verbatim. Agent output, tool summaries, diffs, and test logs can include API keys, tokens, `.env` contents, or large outputs that bloat state.

**Scope:**
- `src/scopewrite/runner.py`
- `src/scopewrite/validator.py`
- `src/scopewrite/auditor.py`
- Optional config additions
- Tests for redaction

**Subtasks:**
- Add a shared redaction helper for common secret patterns: API keys, bearer tokens, database URLs, private keys, and values from known secret-like environment variable names.
- Apply redaction before writing transcripts and validation output.
- Add max-size limits for transcript files and validation DB output.
- Make audit display clear when content was redacted or truncated.

**Acceptance criteria:**
- Stored transcripts and validation rows redact common secret values.
- Very large outputs do not grow without bounds.
- Tests verify redaction markers and truncation markers.

## Task 10: Make Scaffold Creation Atomic

**Why:** `create_project` creates the target directory and then renders templates, initializes git, and writes state. If a later step fails, it can leave a partially created project directory that future runs reject as non-empty.

**Scope:**
- `src/scopewrite/scaffold.py`
- `src/scopewrite/templates.py`
- Scaffold tests

**Subtasks:**
- Build into a temporary sibling directory first.
- Render templates, initialize git, and initialize state in the temporary directory.
- Atomically rename the temporary directory to the final slug after all steps succeed.
- Clean up the temporary directory on failure.
- Preserve current behavior when the final target already exists and is non-empty.

**Acceptance criteria:**
- A simulated template or git failure does not leave the final target directory behind.
- Successful scaffold output is unchanged.
- Tests cover failure cleanup and existing directory behavior.

## Task 11: Make Template Rendering Binary-Safe And Placeholder-Safe

**Why:** `render_template` reads every template as UTF-8 text and silently leaves unknown placeholders unresolved. That will fail for future binary assets and can produce broken generated projects without warning.

**Scope:**
- `src/scopewrite/templates.py`
- `src/scopewrite/templates/**`
- Template tests

**Subtasks:**
- Detect text vs binary files, or define a template manifest of files that should receive placeholder substitution.
- Copy binary files without decoding.
- Fail if unresolved `{{PLACEHOLDER}}` values remain in rendered text files, unless explicitly allowed.
- Remove the unused `shutil` import if no longer needed.

**Acceptance criteria:**
- Binary template files can be copied successfully.
- Unknown placeholders fail fast with a helpful error.
- Existing template substitution tests still pass.

## Task 12: Consolidate Project Discovery And CLI Error Handling

**Why:** `_require_project` is duplicated across command modules. Some command modules catch broad exceptions and silently ignore DB errors, which can make state corruption look like an empty state.

**Scope:**
- `src/scopewrite/commands/*`
- New helper module if useful
- CLI tests

**Subtasks:**
- Add a shared `require_project_root()` helper for command modules.
- Add shared helpers for common Typer exits with consistent messages.
- Replace silent `except Exception: pass` blocks in list/status flows with targeted exceptions and warning output.
- Keep command behavior unchanged except for clearer error messages.

**Acceptance criteria:**
- Command modules no longer duplicate project-root lookup logic.
- DB read errors are visible to the user.
- CLI tests cover not-in-project behavior for representative commands.

## Task 13: Expand CLI-Level Integration Tests

**Why:** Most tests call library helpers directly and mock subprocesses. That leaves Typer command wiring, config callback behavior, prompts, and user-facing exits under-tested.

**Scope:**
- `tests/`
- `src/scopewrite/cli.py`
- Optional test fixtures for isolated home/config directories

**Subtasks:**
- Add `typer.testing.CliRunner` tests for core commands: `init`, `status`, `templates list/show`, `blueprint list`, `plan list`, `prompts list`, `validate list`, `run list`, and `commit list`.
- Isolate global config writes so tests do not read or mutate a developer's real `~/.scopewrite/config.yml`.
- Add tests for invalid CLI flag combinations, especially multiple generator flags.
- Add tests that run from nested directories to verify project root discovery.

**Acceptance criteria:**
- CLI wiring has coverage for success and common failure paths.
- Tests do not depend on or mutate the real home directory.
- Existing unit tests continue to pass.

## Task 14: Document And Enforce Generated Project Ignore Rules

**Why:** ScopeWrite creates `.scopewrite/state.db`, transcripts, prompts, and generated planning artifacts. The scaffold has a `.gitignore`, but the commit flow currently stages everything. The repo should clearly separate source artifacts from local execution state.

**Scope:**
- `src/scopewrite/templates/react_express_postgres/files/.gitignore`
- `src/scopewrite/scaffold.py`
- `src/scopewrite/git_utils.py`
- Tests or snapshot checks for scaffolded `.gitignore`

**Subtasks:**
- Audit generated `.gitignore` contents and ensure local state, transcripts, logs, `.env`, dependency folders, and build outputs are ignored.
- Decide whether generated blueprints/prompts are source-controlled planning artifacts or local state, then reflect that consistently in `.gitignore` and docs.
- Update commit logic to honor this policy.

**Acceptance criteria:**
- Generated projects do not accidentally commit secrets, dependency folders, build outputs, or local DB state.
- The chosen policy for blueprints/prompts is documented and enforced.

