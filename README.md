# Agent Loop

**Agent Loop** is a local-first, auditable control plane for AI-assisted open-source maintenance. It coordinates planning, implementation, deterministic checks, structured review, human approval, policy gates, and resumable sessions without treating agent output as an automatic merge decision.

[![CI](https://github.com/Shindd9908/agent-loop/actions/workflows/ci.yml/badge.svg)](https://github.com/Shindd9908/agent-loop/actions/workflows/ci.yml) [![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/) [![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

> The goal is not to replace maintainers. The goal is to make agent-assisted maintenance inspectable, repeatable, and easier to recover.

## The maintainer problem

Maintainers repeatedly perform the same high-context work: understand a goal, plan a change, implement it, run checks, review the result, respond to feedback, and preserve enough context to resume later. The cost is not only typing code. It is keeping decisions, evidence, and safety boundaries coherent across an interrupted or partially successful run.

Agent Loop turns that sequence into an explicit workflow with persisted evidence and human decision points. It is designed for maintainers who want to experiment with coding agents without giving up control of the working tree, policy boundary, or review decision.

## Why this project is different

| Design choice | Maintainer value |
|---|---|
| Local-first orchestration | Repository state, prompts, events, decisions, and artifacts stay in the project workspace by default |
| Provider-agnostic ports | Codex and Claude are adapters; orchestration and tests do not depend on one provider's transport |
| Human approval boundary | Plans, retries, review findings, and abort paths remain visible and actionable |
| Policy gate | Shell, file, network, Git, and agent actions are evaluated before execution |
| Durable audit trail | Append-only events, decisions, versioned artifacts, and atomic snapshots support inspection and recovery |
| Deterministic verification | Checks run through injected process ports, with bounded timeouts and offline fixtures |

## What is implemented

| Capability | Behavior |
|---|---|
| Planning | A structured plan is produced and can require human approval |
| Implementation | A separate implementer capability receives an explicit prompt |
| Determin| Determin| Determin| Determicks run through the policy gate and have a bounded timeout |
| Structured review | Review verdicts and comments are validated and persisted |
| Human control | Approve, continue, inject an instruction, or abort from the TUI |
| Audit trail | Append-only events, decisions, artifacts, and atomic session snapshots |
| Recovery | A session can be inspected and resumed after interruption |
| Safety boundaries | Capability checks, policy guards, dirty-tree warning, and no automatic commit/push |

## Current status and evidence

Agent Loop is an early-stage maintainer pilot, not a claim of broad adoption. The public repository is intentionally honest about that distinction: adoption metrics, external users, and production case studies are still being collected rather than implied.

The current release is nevertheless reproducible and reviewable. The repository provides a Python package, a CI matrix, strict lint and type gates, a full offline test suite, fake-provider fixtures, CLI smoke tests, structured persistence, and public maintainer governance documents. Verify the current evidence directly through [commit history](https://github.com/Shindd9908/agent-loop/commits/master), [CI runs](https://github.com/Shindd9908/agent-loop/actions), and the commands below.

The next evidence to collect is intentionally operational: maintainer pilots on real pull requests, issue-triage sessions, release-note workflows, time saved, false-positive rate, manual interventions, and security findings. These metrics will be reported only after they are observed.

## Maintainer workflow

A typical run follows this sequence:

```text
Goal → Plan → Human approval → Implement → Checks → Review
                                      ↑             │
                                      └── fix/retry ┘
```

When the workflow pauses, the TUI displays the available action keys. Use `ctrl+p` to approve, `ctrl+r` to continue, `ctrl+b` to abort, and a goal-input line beginning with `!` to inject an instruction into the next step. `ctrl+q` quits the application.

For a concrete pilot procedure, see [`docs/MAINTAINER_PILOT.md`](docs/MAINTAINER_PILOT.md) and [`docs/MAINTAINER_WORKFLOW.md`](docs/MAINTAINER_WORKFLOW.md).

## Quickstart

Agent Loop requires Python 3.11 or newer and a working Codex and Claude CLI installation for real provider runs. First install the package:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Initialize the target project and open the TUI:

```bash
agent-loop init /path/to/project
```

The initializer creates `.agent-loop/` configuration, workflow and policy files, versioned prompts, session directories, and log directories. It is idempotent; use `--force` only when intentionally replacing templates.

## Inspect and resume without invoking agents

Session state, append-only events, decisions, and versioned artifacts are kept under `.agent-loop/sessions/<session-id>/`. The inspection commands do not call an agent or modify the session:

```bash
agent-loop show /path/to/project
agent-loop show /path/to/project --session <session-id> --events 20
agent-loop resume <session-id> /path/to/project
```

The CLI validates session identifiers before using them as filesystem paths. Malformed runtime configuration is reported as an actionable CLI error rather than a traceback. A dirty Git tree produces a warning; Agent Loop does not commit, stash, reset, or push on the user's behalf.

## Configuration and security boundary

Edit `/path/to/project/.agent-loop/config.yaml` to configure provider commands, deterministic checks, retry limits, context thresholds, workflow filenames, and check timeout. The default check timeout is 900 seconds and can be changed or disabled with `check_timeout_s: null` when a trusted environment requires it.

`policy.yaml` is the guardrail boundary for shell, file, network, Git, and agent actions. Keep credentials in the provider's normal credential store or environment. Never place secrets in YAML, prompts, issue reports, or persisted `.agent-loop` artifacts.

Use a dedicated or disposable working tree when evaluating an agent, inspect the Git diff before accepting changes, and keep a human in the loop before publishing comments, merging code, tagging releases, or changing repository policy. Read [`SECURITY.md`](SECURITY.md) for the threat model and reporting path.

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

`container.py` is the composition root. `ports.py` defines replaceable seams for processes, agents, event storage, and state repositories. The architectural source document is [`docs/DESIGN.md`](docs/DESIGN.md).

## Development and reproducibility

Install development dependencies and run the complete quality gate:

```bash
make install-dev
make check
make build
```

`make check` runs Ruff, strict Mypy, and the complete Pytest suite. Real Codex and Claude calls remain manual smoke tests because provider availability and credentials are external. Tests use fake adapters and injected ports for repeatability.

Before opening a pull request, read [`CONTRIBUTING.md`](CONTRIBUTING.md). For release preparation, use [`docs/RELEASING.md`](docs/RELEASING.md). The curated documentation map is [`docs/README.md`](docs/README.md).

## Roadmap

The next milestones are deliberately evidence-oriented:

1. Run maintainer pilots against real draft pull requests and publish a redacted workflow report.
2. Add optional GitHub pull-request and issue integrations behind explicit permissions and human approval.
3. Measure review latency, intervention rate, false positives, and release-workflow reliability before claiming adoption.
4. Publish a stable release only after the pilot evidence and provider failure modes are documented.

## Current limitations

The MVP does not provide automatic Git checkpoint/undo, a server or database, parallel task execution, or a claim that agent output is safe without human review. Real provider runs are privileged operations and should be treated as experiments until a maintainer has reviewed the policy, prompts, Git diff, persisted artifacts, and final outcome.

## License

Agent Loop is distributed under the [MIT License](LICENSE).
