# Changelog

## Unreleased

- The TUI now shows the plan, the check results, and the review comments.
  `PLAN_PRODUCED`, `CHECKS_RAN`, and `REVIEW_PRODUCED` carry their content in the
  event payload, the read-model folds it into a new `plan` field plus the
  previously neutral `checks`, `review_issues`, and `iteration` fields, and two
  widgets render it. A malformed payload is ignored instead of raising, so event
  logs written before this change still replay.
- Fixed the app having no way to quit. Abort had taken `ctrl+q`, which overrode
  the inherited quit binding, so `ctrl+c` reported nothing and the only exit was
  killing the process — and the reflexive quit key aborted the session to FAILED
  instead. Abort moved to `ctrl+b`; `ctrl+q` quits again.
- Fixed the review panel dropping severity labels: `Static.update` parses Rich
  markup, so `[block]` was consumed as a style tag. All panels now render through
  `Content`.
- Fixed the goal input being pushed off screen. A long plan plus a growing
  timeline placed it below the last terminal row; the display widgets now live in
  a scroll container and the timeline is height-capped.
- Added `agent-loop show`, a load-only command that prints the session plan,
  check results, review comments, pending instructions, and an optional event
  tail.

## 0.1.0 — MVP release candidate preparation

- Added a usable CLI launch path with initialization, run, and load-only resume.
- Added preflight diagnostics for missing project configuration and agent
  executables, plus a non-blocking dirty-tree warning.
- Added README onboarding, local `make` quality/build commands, and GitHub
  Actions CI for Python 3.11–3.14.
- Added package metadata and a compatibility launcher for `python main.py`.
- Real-agent smoke remains a manual gate; provider availability is external.
- Added a configurable 900-second default timeout for deterministic checks,
  with explicit propagation and validation in the process runner seam.
- Rejected path-like session identifiers at the WorkspaceManager boundary to
  prevent CLI-driven filesystem traversal.
- Added concise CLI errors for malformed policy/workflow runtime configuration.
- Added public OSS governance documents, issue and pull-request templates, and
  a maintainer workflow guide.
