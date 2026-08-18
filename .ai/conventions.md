# Conventions

Verified from `pyproject.toml`:

- Use Python 3.11-compatible code or newer.
- Source and tests live under `src/` and `tests/`.
- Use `pytest`; async tests run with `asyncio_mode = "auto"`.
- Ruff targets Python 3.11, has a 100-character line limit, and enables `E`, `F`, `I`, `UP`, and `B` rules.
- Mypy runs in strict mode against `src`.

No repository wrapper for test, lint, or type-check commands was present at bootstrap. Before adding or changing tooling, document the canonical commands in the authoritative project instructions.

