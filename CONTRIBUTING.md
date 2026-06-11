# Contributing to ScopeWrite

Thanks for your interest in contributing! This guide covers how to get set up and what we expect in a pull request.

## Development setup

ScopeWrite uses [Hatch](https://hatch.pypa.io/) for environment and task management.

```bash
pip install hatch
hatch run test        # run the test suite
hatch run lint        # ruff
hatch run typecheck   # mypy (strict)
```

To run the CLI from a checkout:

```bash
hatch run sw --help
```

## Before opening a pull request

Please make sure all three checks pass locally — they are the same ones CI runs:

```bash
hatch run lint
hatch run typecheck
hatch run test
```

- Keep changes focused; smaller PRs are easier to review.
- Add or update tests for behavior changes.
- Update the relevant docs in `docs/` and the `README.md` if you change commands or behavior.
- Don't commit secrets, credentials, or machine-specific paths.

## Reporting bugs and requesting features

Use the [issue templates](.github/ISSUE_TEMPLATE/). For anything security-related, please follow [SECURITY.md](SECURITY.md) instead of opening a public issue.

## Code of conduct

Be respectful and constructive. We want this to be a welcoming project for contributors of all backgrounds.
