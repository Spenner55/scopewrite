# CLAUDE.md — {{APP_TITLE}}

This project is managed by ScopeWrite (`sw` CLI).

## Read First
- `.scopewrite/blueprints/` — approved architecture decisions
- `.scopewrite/tasks/` — the current approved task (only implement this)

## Constraints
- No `.env` files — `.env.example` only
- No production deployment config without approval
- No Stripe live keys or real credentials
- Validate after changes: `npm run lint && npm run typecheck && npm test`
- Diffs must be small and reviewable

## Stack
{{STACK_NAME}}
