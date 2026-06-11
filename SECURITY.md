# Security Policy

## Reporting a vulnerability

If you discover a security vulnerability in ScopeWrite, please report it privately
rather than opening a public issue.

- Use GitHub's [private vulnerability reporting](https://github.com/Spenner55/scopewrite/security/advisories/new), or
- Email the maintainer directly.

Please include enough detail to reproduce the issue. We'll acknowledge your report
and keep you updated as we work on a fix.

## Supported versions

ScopeWrite is pre-1.0 and under active development. Security fixes are applied to the
latest `main`.

## Security model

ScopeWrite runs AI agents that can change code and create commits, so it treats every
code-mutating or outward-facing step as something that needs an explicit approval gate,
a bounded blast radius, and an auditable record. For the full design — approval gates,
scoped commits, sandboxed validation, and secret redaction — see
[docs/security.md](docs/security.md).
