# CLAUDE.md

This file provides repository guidance for Claude Code and other contributors.

## Status

`agent-loop` is a Python 3.11+ local-first AI-agent orchestrator. The source
package is under `src/agent_loop/`; unit and fake-agent integration tests are
under `tests/`. Real Codex/Claude smoke runs are manual because they require
external CLIs, credentials, and provider availability.

Preserve unrelated working-tree changes. Do not commit, push, merge, stash, or
revert them unless the repository owner explicitly asks for that exact action.

## Environment and commands

Use the local virtualenv:

```bash
source .venv/bin/activate
make install-dev
make check
make build
```

The application workflow is:

```bash
agent-loop init .
agent-loop              # launch the TUI in the current project
agent-loop run .        # explicit equivalent
agent-loop resume <id> .
```

Focused tests use the 300-second capped command documented in `.ai/BOOTSTRAP.md`.
Do not run repository-wide formatting without announcing it first.

## Architecture

Dependencies point inward from `infra`/`presentation` toward `core` and
`domain`. `container.py` is the composition root; `ports.py` contains the
replaceable I/O seams. Consult `docs/DESIGN.md` before proposing architectural
changes.

