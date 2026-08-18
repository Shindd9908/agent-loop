# Agent Loop

**Agent Loop** is a local-first, auditable maintainer control plane for
AI-assisted open-source work. It coordinates planning, implementation,
deterministic checks, structured review, human approval, policy gates, and
resumable sessions without treating agent output as an automatic merge
 decision.

> The goal is not to replace maintainers. The goal is to make agent-assisted
> maintenance inspectable, repeatable, and easier to recover.

[![CI](https://github.com/Shindd9908/agent-loop/actions/workflows/ci.yml/badge.svg)](https://github.com/Shindd9908/agent-loop/actions/workflows/ci.yml)

## Why it exists

Maintainers repeatedly perform the same high-context work: understand a goal,
plan a change, implement it, run checks, review the result, respond to
feedback, and preserve enough context to resume later. Agent Loop turns that
sequence into an explicit workflow with persisted evidence and human decision
points.

The current MVP is intentionally local-first and provider-agnostic. Codex is
used for planning and review, Claude is used for implementation, and fake
adapters provide deterministic offline integration tests. The provider commands
are configurable; the orchestration contracts are tested independently from
real credentials and network availability.

## What is implemented

| Capability | Behavior |
|---|---|
| Planning | A structured plan is produced and can require human approval |
| Implementation | A separate implementer capability receives an explicit prompt |
| Deterministic checks | Configured checks run through the policy gate and have a bounded timeout |
| Structured review | Review verdicts and comments are validated and persisted |
| Human control | Approve, continue, inject an instruction, or abort from the TUI |
| Audit trail | Append-only events, decisions, artifacts, and atomic session snapshots |
| Recovery | A session can be inspected and resumed after interruption |
| Safety boundaries | Capability checks, policy guards, dirty-tree warning, and no automatic commit/push |

## Quickstart

Agent Loop requires Python 3.11 or newer and a working Codex and Claude CLI
installation for real provider runs. First install the package:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Initialize the target project and open the TUI:

```bash
agent-loop init /path/to/project
cd /path/to/project
agent-loop
```

The initializer creates `.agent-loop/` configuration, workflow and policy
files, versioned prompts, session directories, and log directories. It is
idempotent; use `--force` only when intentionally replacing templates.

## Maintainer workflow

A typical run follows this sequence:

```text
Goal → Plan → Human approval → Implement → Checks → Review
                                      ↑             │
                                      └── fix/retry ┘
```

When the workflow pauses, the TUI displays the available action keys. Use
`ctrl+p` to approve, `ctrl+r` to continue, `ctrl+b` to abort, and a goal-input
line beginning with `!` to inject an instruction into the next step. `ctrl+q`
quits the application.

For a concrete maintainer-oriented workflow, see
[`docs/MAINTAINER_WORKFLOW.md`](docs/MAINTAINER_WORKFLOW.md).

## Inspect and resume without invoking agents

Session state, append-only events, decisions, and versioned artifacts are kept
under `.ageunder `.ageunder <session-id>/`. The inspection commands do not call
an agent or modify the session:

```bash
agent-loop show /path/to/project
agent-loop show /path/to/project --session <session-id> --events 20
agent-loop resume <session-id> /path/to/project
```

The CLI validates session identifiers before using them as filesystem paths.
Malformed runtime configuration is reported as an actionable CLI error rather
than a traceback. A dirty Git tree produces a warning; Agent Loop does not
commit, stash, reset, or push on the user's behalf.

## Configuration

Edit `/path/to/project/.agent-loop/config.yaml` to configure provider commands,
deterministic checks, retry limits, context thresholds, workflow filenames, and
check timeout. The default check timeout is 900 seconds and can be changed or
disabled with `check_timeout_s: null` when a trusted environment requires it.

`policy.yaml` is the guardrail boundary for shell, file, network, Git, and
agent actions. Keep credentials in the provider's normal credential store or
environment. Never place secrets in YAML, prompts, issue reports, or persisted
`.agent-loop` artifacts.

## Architecture

The source layout follows inward dependencies:

```text
domain       pure models, events, errors, and state transitions
   ↑
core         orchestration, policies, parsers, persistence use cases
   ↑
infra        subprocess, provider adapters, and filesystem persistence
   ↑
presentation TUI and CLI entry points
```

`container.py` is the composition root. `ports.py` defines replaceable seams
for processes, agents, event storage, and state repositories. The architectural
source document is [`docs/DESIGN.md`](docs/DESIGN.md).

## Development

Install development dependencies and run the complete quality gate:

```bash
make install-dev
make check
make build
```

`make check` runs Ruff, strict Mypy, and the complete Pytest suite. Real Codex
and Claude calls remain manual smoke tests because provider availability and
credentials are external. Tests use fake adapters and injected ports for
repeatability.

Before opening a pull request, read [`CONTRIBUTING.md`](CONTRIBUTING.md). For
security issues, follow [`SECURITY.md`](SECURITY.md) rather than opening a
public issue.

## Current status and limitations

Agent Loop is an early-stage, actively developed MVP. The repository has
strict quality gates, extensive unit and offline integration coverage, atomic
snapshots, append-only events, and explicit policy boundaries. It does not yet
provide automatic Git checkpoint/undo, a server or database, parallel task
execution, or a claim that agent output is safe without human review.

The project is suitable for experimentation and maintainer workflow pilots.
Treat real provider runs as privileged operations, inspect the Git diff before
accepting changes, and keep the working tree and credentials under your own
control.

## License

Agent Loop is distributed under the [MIT License](LICENSE).
