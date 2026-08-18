# Evidence ledger

This ledger keeps the grant narrative honest. It separates facts that can be
verified from the local repository today from evidence that must be collected
through maintainer pilots.

## Verified repository evidence

| Evidence | Verification path |
|---|---|
| Public repository | [GitHub repository](https://github.com/Shindd9908/agent-loop) |
| Public source, license, and governance | Repository root: `README.md`, `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md` |
| Automated quality gates | `.github/workflows/ci.yml`, `make check` |
| Offline integration coverage | `tests/integration/`, fake-provider fixtures, and the Pytest suite |
| Package build path | `pyproject.toml`, `make build`, and `docs/RELEASING.md` |
| Resumable audit trail | `src/agent_loop/core/`, persistence adapters, and `docs/DESIGN.md` |
| Human approval boundary | `src/agent_loop/presentation/`, `docs/MAINTAINER_WORKFLOW.md`, and `docs/MAINTAINER_PILOT.md` |

These facts demonstrate engineering readiness and a plausible maintainer use
case. They do not demonstrate broad adoption, monthly downloads, production
users, or ecosystem criticality.

## Pilot evidence to collect

| Evidence | Collection method | Publication rule |
|---|---|---|
| Pull-request reviews completed | Record session IDs and redacted outcomes | Publish counts only after checking the underlying sessions |
| Issue-triage sessions | Record issue category, manual edits, and decision | Remove private issue content and identities |
| Release workflow usage | Record release-note and verification sessions | Do not claim release automation until a maintainer completes it |
| Review quality | Record accepted findings, false positives, and corrections | Report denominator and sample size |
| Maintainer time | Time active work, not wall-clock duration alone | Include the measurement method |
| Safety outcomes | Record policy denials, near misses, and secret-handling checks | Report failures as well as successes |

## Do not claim yet

Until the pilot data exists, do not claim stars, downloads, broad adoption,
production usage, time saved, review accuracy, security coverage, or ecosystem
criticality. In the application, describe the repository as an early-stage
maintainer pilot and explain why its local-first audit and approval model is
important to the growing class of AI-assisted OSS workflows.
