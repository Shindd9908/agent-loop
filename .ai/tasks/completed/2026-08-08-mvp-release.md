# MVP release readiness — completed

Started 2026-08-08 and completed 2026-08-09 after independent Claude review.

## Delivered

- Interactive bare `agent-loop` launch with a safe non-TTY help fallback and explicit `agent-loop run`.
- Friendly CLI failures for uninitialized projects, malformed configuration, empty agent commands, and missing binaries; dirty Git state warns without blocking or mutation.
- README onboarding, changelog, updated contributor instructions, Makefile gates, package README metadata, and a compatibility root launcher.
- GitHub Actions quality matrix for Python 3.11–3.14, no-agent CLI smoke, 15-minute job timeouts, sdist/wheel build, and wheel entry-point verification.

## Verification

- Focused CLI suite: 54 passed.
- Combined local gates: Ruff clean; strict mypy clean on 48 source files; 1205 tests passed in 52.97 seconds.
- Built `agent_loop-0.1.0` sdist and wheel; installed the wheel in an isolated venv; verified console entry point and bundled templates.
- Executed CI smoke locally, including bare non-TTY invocation, uninitialized run/resume, and forced missing-agent paths.
- Claude independently walked onboarding, compared all documented messages, installed the wheel, ran negative controls, and approved the candidate.

## Remaining owner-controlled gates

No commit, tag, push, package publication, Git-host state change, or real-agent release smoke was performed. Those actions require separate explicit authorization. Machine-local `docs/smoke/` evidence remains outside the release package.
