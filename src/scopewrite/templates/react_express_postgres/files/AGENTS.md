# AGENTS.md — {{APP_TITLE}}

## Project
{{APP_IDEA}}

## Stack
{{STACK_NAME}}

## Before You Code
- Read `.scopewrite/blueprints/` for approved architecture.
- Read the current task YAML in `.scopewrite/tasks/` before starting work.
- Only implement what the current task specifies — nothing more.

## Rules
- Only modify files listed in the task's `allowed_files`.
- Never create `.env` — use `.env.example` only.
- Never add production deployment config without explicit approval.
- Never add Stripe live keys, real credentials, or secrets.
- Run validation after each change: `npm run lint && npm run typecheck && npm test`
- Keep diffs small and reviewable. Prefer one change per commit.

## Validation Commands
```
cd frontend && npm run lint
cd frontend && npm run typecheck
cd backend && npm run lint
cd backend && npm run typecheck
cd backend && npm test
```

## Forbidden Without Approval
- Creating `.env` files
- Adding production deployment config
- Docker Compose changes
- Database migrations in automated runs
- Stripe live mode
- External API integrations not specified in the task
