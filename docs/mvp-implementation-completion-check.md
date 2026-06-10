# ScopeWrite MVP Implementation Completion Check

Last reviewed: 2026-06-09

## Verdict

The MVP implementation is mostly complete, but not fully complete.

The safe offline demo loop exists and is covered by an integration test:

```text
sw init -> sw scan -> sw task create -> sw task approve -> sw prompt generate ->
sw run task --adapter fake -> sw validate run -> sw audit run -> sw commit-msg -> sw pr-desc
```

The remaining issues are not broad missing modules anymore. They are integration and gate-enforcement gaps around task approval, audit coverage of untracked files, and audit-before-commit semantics.

## Implemented MVP Requirements

| Requirement | Status | Evidence |
| --- | --- | --- |
| Typer CLI with MVP command surface | Complete | `src/scopewrite/cli.py` wires `scan`, `task`, `prompt`, `run`, `validate`, `audit run/show`, `commit-msg`, `pr-desc`, and `history`. |
| Project init writes visible safe defaults | Complete | `src/scopewrite/config.py` defines `auto_commit: false`, `auto_push: false`, `prompt_review_required: true`, and `audit_before_commit_required: true`; `src/scopewrite/commands/init.py` calls `write_project_config`. |
| Repo scanner | Complete | `src/scopewrite/scanner.py` detects stack files, languages, frameworks, package manager, git root, and validation commands; `sw scan` writes `.scopewrite/scan-result.yml`. |
| First-class task files | Complete | `src/scopewrite/tasks.py` reads/writes `.scopewrite/tasks/<task-id>.yml` with goal, allowed/forbidden files, validation commands, suggested agent, risk level, non-goals, audit checklist, status, and approval. |
| Prompt generation from task files | Complete | `src/scopewrite/prompt_gen.py` builds prompts from `TaskFile` data when present and falls back to plan tasks. |
| Fake and manual adapters | Complete | `src/scopewrite/runner.py` includes `fake` and `manual` adapters, records transcripts, and falls back to manual export when a real agent is missing. |
| Reusable command permission policy | Complete | `src/scopewrite/permission_policy.py` classifies commands as allow/ask/block; validation enforces it in `src/scopewrite/validator.py`. |
| Validation result artifacts | Complete | Validation writes JSON artifacts under `.scopewrite/validations/<task-id>/`, records them in SQLite/history, and `sw validate run <task-id>` uses task YAML validation commands by default. |
| Audit artifacts and verdicts | Mostly complete | `src/scopewrite/audit.py` writes JSON and Markdown audit artifacts with deterministic verdicts. |
| Forbidden/sensitive change detection | Mostly complete | `src/scopewrite/change_detector.py` checks forbidden and sensitive tracked/staged diffs. |
| Non-mutating commit message generation | Complete | `src/scopewrite/commit_msg.py` writes `.scopewrite/commit-messages/<task-id>.txt` and does not stage or commit. |
| Non-mutating PR description generation | Complete | `src/scopewrite/pr_desc.py` writes `.scopewrite/pr-descriptions/<task-id>.md` and does not call GitHub. |
| Append-only lifecycle ledger | Complete | `src/scopewrite/ledger.py` writes `.scopewrite/history.jsonl`; prompt, run, validation, audit, commit-msg, and pr-desc paths record events. |
| Safe demo path | Complete for nominal path | `tests/test_mvp_demo_flow.py` exercises the full offline loop with the fake adapter. |

## Remaining MVP Gaps

### 1. Task approval is not enforced before execution

`sw task approve <task-id>` exists and task files have an `approved` field, but `sw run task` only requires the plan to be approved. The run path then checks that the task exists in the database and that a prompt exists, but it does not load the task file or reject `approved: false`.

Evidence:

- `src/scopewrite/commands/run.py:59` to `src/scopewrite/commands/run.py:61` requires only an approved plan.
- `src/scopewrite/runner.py:414` to `src/scopewrite/runner.py:430` checks DB task existence and prompt existence, but not task-file approval.

Impact: the first-class task approval command is informational rather than a real MVP safety gate.

Recommended fix: before execution, load `.scopewrite/tasks/<task-id>.yml` and reject unless `approved: true`, except when `safety.require_task_approval` is explicitly disabled.

### 2. Task-level validation commands are used by `sw validate run`

Status: complete as of 2026-06-09.

Task files can contain `validation_commands`, and `sw task create` populates them from scan results. `sw validate run <task-id>` now resolves commands in this order:

1. Explicit `--cmd`.
2. Task YAML `validation_commands`.
3. `validation.cmd` from `.scopewrite/config.yml`.

When a task provides multiple validation commands, they run in order and stop on the first failing command.

Evidence:

- `src/scopewrite/commands/validate.py` loads task YAML through `load_task` and resolves validation commands before falling back to config.
- `tests/test_cli_integration.py::TestValidateRunCLI` covers task-command defaulting, explicit `--cmd` precedence, config fallback, and stopping on failure.

### 3. Audit change detection includes untracked files

Status: complete as of 2026-06-09.

The audit detector now includes `git ls-files --others --exclude-standard` in changed-file detection. Untracked paths participate in forbidden-file violations and sensitive-file warnings, appear in `diff_stat`, and are represented in the saved diff artifact through `git diff --no-index` patch content.

Evidence:

- `src/scopewrite/change_detector.py` merges staged, unstaged, and untracked paths.
- `src/scopewrite/change_detector.py` appends untracked-file listings to diff stats and untracked patch content to saved diff artifacts.
- `tests/test_change_detector.py` covers mocked untracked detection, untracked diff stats/artifacts, and a real git repo with an untracked forbidden/sensitive `.env` file.

### 4. `audit_before_commit_required` is defined but not enforced for `commit-msg` or `pr-desc`

The config exposes `audit_before_commit_required: true`, but `sw commit-msg` and `sw pr-desc` do not reject missing or failing audits. `pr-desc` reads the latest audit if present, but still generates a description without one.

Evidence:

- `src/scopewrite/config.py:69` to `src/scopewrite/config.py:76` defines the safety setting.
- `src/scopewrite/commands/commit_msg.py:16` to `src/scopewrite/commands/commit_msg.py:32` generates the message without checking audit state.
- `src/scopewrite/pr_desc.py:37` to `src/scopewrite/pr_desc.py:41` treats audit as optional input.

Impact: the audit gate is visible in config but not a real gate for downstream artifacts.

Recommended fix: when the setting is true, require latest audit verdict to be `pass` or `pass_with_warnings` before generating commit messages or PR descriptions.

### 5. PR description has only end-to-end test coverage

PR description generation is covered by `tests/test_mvp_demo_flow.py`, but there is no dedicated unit test file for missing audit, failed audit, missing commit message, saved artifact content, or non-mutating behavior.

Impact: regressions in PR description rendering can be missed outside the broad demo path.

Recommended fix: add `tests/test_pr_desc.py` with direct coverage for artifact output and edge cases.

## Verification Results

Commands run from `/home/dylan/code/scopewrite`:

```text
python -m pytest
```

Result:

```text
711 passed, 1 failed in 25.12s
```

Failure:

```text
tests/test_scanner.py::test_git_root_none
AssertionError: assert PosixPath('/tmp') is None
```

This appears to be an environment-sensitive test assumption: the test expects no parent git repo above pytest's temp directory, but the scanner found `/tmp/.git`.

```text
ruff check src tests
```

Result: failed with 22 lint errors. Most are unused imports; notable source-code issue:

```text
src/scopewrite/scanner.py:149:5 F841 Local variable framework_map is assigned to but never used
```

```text
mypy src
```

Result:

```text
zsh:1: command not found: mypy
```

Type checking could not be verified in the active shell because `mypy` is not installed.

## Completion Assessment

The MVP should be considered functionally demoable but not complete.

All major MVP modules and commands now exist, and the nominal safe local flow works in test coverage. To call the MVP complete, finish the unresolved gate/integration gaps above and get verification green:

1. Enforce task-file approval before `sw run task`.
2. Make `sw validate run <task-id>` use task validation commands by default. Complete.
3. Include untracked files in audit change detection. Complete.
4. Enforce `audit_before_commit_required` before `commit-msg` and `pr-desc`.
5. Fix the failing scanner test and lint errors; make `mypy` runnable through project tooling or the active environment.
