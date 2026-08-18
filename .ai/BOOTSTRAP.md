# Task Brief protocol

Create an active task contract before editing product files. The coordinator sends the brief to the verified peer and records the claim under `.ai/tasks/active/`.

Each brief must state:

- Claimed scope and files; explicitly identify pre-existing changes that must be preserved.
- AIDD source, section, and priority, or `AIDD: none`.
- Inputs and acceptance criteria.
- Risks and ambiguities.
- Alternatives considered and the recommended choice.
- Implementation plan, a review checkpoint, and focused verification commands.

Claude critiques the brief before claiming implementation files. At a decision, blocker, or completed implementation, communicate with `[DECISION NEEDED]`, `[BLOCKED]`, or `[READY FOR REVIEW]`, then capture delivery. Do not commit, push, merge, or alter Git-host state unless the repository owner explicitly authorizes that exact action.

## Python verification contract

This repository is Python, not Flutter. Use the local virtual environment when present. For a focused test, retain the 300-second cap without retries or broadened reruns:

```bash
source .venv/bin/activate && perl -e 'alarm shift @ARGV; exec @ARGV' 300 python -m pytest <test-path>
```

If the command reaches the cap, stop and report `TEST-TIMEOUT`; do not retry or expand scope without a new decision. Use scoped `ruff check` and `mypy` gates when relevant, and announce any repository-wide formatting before running it. No repository-local test wrapper existed at bootstrap.
