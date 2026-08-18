# Architecture

`docs/DESIGN.md` is the architectural source document and describes a frozen MVP architecture. The source tree reflects these top-level boundaries:

- `domain/` holds pure models, events, enums, errors, and the state machine.
- `core/` implements orchestration and application collaborators.
- `infra/` implements process, agent, and persistence concerns.
- `presentation/` contains the CLI/TUI view layer.
- `ports.py` contains protocol seams used to isolate agent, process, and persistence I/O.

The design document specifies inward dependencies (`domain` → `core` → `infra`, with presentation outside) and composition/wiring in `container.py`. Verify any proposed architectural change against `docs/DESIGN.md` and the relevant tests before treating it as accepted.

