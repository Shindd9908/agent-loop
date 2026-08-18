# Project context

## Verified facts

- Package metadata identifies this project as `agent-loop` version `0.1.0`: a local-first AI-agent orchestrator coordinating Codex as planner/reviewer and Claude as implementer.
- `docs/DESIGN.md` describes an MVP that runs locally for one user, uses external agent CLIs through subprocesses, and stores runtime state on disk under `.agent-loop/`.
- `pyproject.toml` uses a `src/` package layout and requires Python `>=3.11`.
- The executable entry point is `agent-loop = "agent_loop.cli:main"`.

## Known unknowns

- The live product requirements and the intended scope of the current dirty working tree require discovery from the owner and affected tests.
- `CLAUDE.md` says the repository is a fresh scaffold, but this conflicts with the populated `src/`, `tests/`, `pyproject.toml`, and Git history observed at bootstrap. Treat it as stale for project-state facts while still following its applicable environment guidance.

