# Safety and Security Model

ScopeWrite runs AI agents that can change code and create commits, so its design treats every
code-mutating or outward-facing step as something that needs an explicit gate, a bounded blast
radius, and an auditable record. This document describes the protections that are in place. For
how the pieces fit together, see [architecture.md](architecture.md).

## Approval gates

The workflow separates *generating* planning artifacts from *acting* on them. Three gates,
enabled by default, sit at the boundaries:

- `safety.require_blueprint_approval` — blueprints must be approved before planning reads them.
- `safety.require_task_approval` — plans/tasks must be approved before prompts and runs use them.
- `safety.require_commit_approval` — commits prompt for confirmation before writing history.

Each gate can be disabled in config for trusted automation, in which case the corresponding
artifact is auto-approved. A separate `safety.audit_before_commit_required` gate (default on)
requires a task to have a non-failing audit before `sw commit task` will commit it; `--force`
overrides it with a visible warning.

## Scoped commits

`sw commit task` does not blindly stage the working tree. It commits only the in-scope changes for
a task:

- Files are restricted to the task's `allowed_files` when that list is defined.
- Any staged change matching `forbidden_files` causes the commit to refuse outright.
- Local ScopeWrite execution state is excluded unless `--include-state` is passed.

Before committing, the command verifies the task exists (even when a custom message is supplied)
and displays staged, unstaged, and untracked files so the operator sees exactly what will land.

## Validation command execution

Validation commands are external input, so they are run with conservative defaults:

- `shell=False` with `shlex.split`, so shell metacharacters are not interpreted unless
  `validation.shell=true` is set explicitly.
- A `validation.timeout_seconds` bound, with timeouts recorded as failures.
- Stored output is redacted and bounded by `validation.max_output_bytes`.

## Secret redaction and bounded artifacts

A shared redaction helper scrubs stored artifacts before they are written to disk. It covers
common API keys, bearer tokens, GitHub tokens, database URLs containing credentials, private keys,
and secret-like environment variable assignments. Both agent transcripts and validation output are
redacted, and both are size-bounded — transcripts by the configured transcript limit, validation
output by `validation.max_output_bytes` — with truncation and timeout markers written when a limit
is hit.

## Agent process handling

The Claude Code adapter runs with a configured command and model and a validated
`--permission-mode` (`acceptEdits`, `auto`, or `bypassPermissions`). Runs use
`--output-format stream-json` so output is parsed structurally rather than scraped, and an optional
`agent.run_timeout_seconds` terminates a hung child process and marks the run failed.

The manual approval bridge relays interactive agent approval prompts and checks requested commands
against the permission policy, auto-denying block-class commands. (In `bypassPermissions` mode the
agent emits no prompts, so the bridge has nothing to intercept — that mode is appropriate only for
externally sandboxed or trusted environments.) The detailed design lives in
[manual-approval-bridge-blueprint.md](manual-approval-bridge-blueprint.md).

The same permission policy is the single rule table for every command ScopeWrite runs on the user's
behalf: the validator, the agent approval bridge, and the `auto.acceptance_cmds` that the autonomous
`sw auto` loop runs between iterations. Acceptance commands come from project config and execute with
every approval bypassed, so each is checked first — a block-class command is recorded as a failed
criterion and never reaches the shell.

## Data integrity

Database writes go through a shared `db_transaction()` helper, and the schema carries a
`schema_version` with migrations from v1 to v2. Status `CHECK` constraints guard the `projects`,
`phases`, `tasks`, `runs`, and `validations` tables so invalid lifecycle states cannot be
persisted.

## Generated project hygiene

Scaffolded projects ship a `.gitignore` that excludes dependency folders, build outputs, `.env`,
logs, and local ScopeWrite execution state (`state.db`, transcripts, prompts), while
source-controlling the planning artifacts (`blueprints/`, `plan.yml`, `intake.yml`) that document
intent. The commit command additionally warns when known local-state files would be committed.
