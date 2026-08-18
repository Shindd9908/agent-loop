# Contributing to Agent Loop

Thank you for helping improve Agent Loop. Contributions are welcome, especially
changes that make agent-assisted maintenance more inspectable, reproducible,
and safe for open-source maintainers.

## Development setup

Agent Loop targets Python 3.11 and newer. Create a virtual environment and
install the development dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Before opening a pull request, run:

```bash
make check
make build
```

The quality gate runs Ruff, strict Mypy, and the complete Pytest suite. Real
Codex and Claude provider calls are manual smoke tests; deterministic tests
must use the fake adapter or injected ports.

## Pull requests

Please keep pull requests focused and explain the user or maintainer problem
being solved. Include tests for behavior changes, update documentation when a
CLI or configuration contract changes, and call out security or persistence
implications explicitly. Do not include credentials, private project data,
agent transcripts containing secrets, generated build directories, or local
`.agent-loop` runtime state.

Changes to state transitions, event payloads, persistence formats, policy
behavior, or public CLI output require corresponding tests and a short note in
`CHANGELOG.md` when they affect users.

## Design expectations

Dependencies should point inward from infrastructure and presentation toward
`core` and `domain`. Use the existing ports for subprocess, agent, event-store,
and state-repository seams. Preserve atomic snapshots, append-only events,
human approval boundaries, and the distinction between agent-owned output and
runtime-owned metadata.

## Reporting problems

For security issues, follow [SECURITY.md](SECURITY.md) rather than opening a
public issue. For bugs and feature requests, use the repository issue templates.
By contributing, you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
