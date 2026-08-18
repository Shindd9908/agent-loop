# Coordination memory

This directory is the shared, repository-local coordination memory for the Codex–Claude workflow. It records operational context and task contracts; it is not a product specification or a substitute for the source tree, tests, Git history, or CI.

## Authority and reading order

When they exist, read in this order:

1. `AGENTS.md` (repository instructions; absent at the 2026-08-08 bootstrap)
2. `CLAUDE.md`
3. `.ai/README.md`
4. `.ai/BOOTSTRAP.md`
5. `.ai/INDEX.md`
6. `.ai/project-context.md`, `.ai/architecture.md`, `.ai/conventions.md`
7. `.ai/current-state.md`
8. `.ai/tasks/active/`, `.ai/handoff.md`, and `.ai/decisions/`

Treat the approved product documents first, then code, tests, Git, and CI as the sources of truth. This directory only coordinates work against those sources.

## Ownership

Codex maintains scope, decisions, current state, and review. Claude owns only a task explicitly claimed in an active task contract and writes an append-only implementation handoff. Preserve unrelated working-tree changes.

