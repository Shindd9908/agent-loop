# Maintainer workflow

Agent Loop is intended to help maintainers reduce repetitive review and release
work while keeping human approval and deterministic checks visible.

## Proposed pull-request workflow

A maintainer starts a session from a PR or a local checkout. The planner turns
the maintenance goal into a structured plan. The implementer operates only
with its configured capability, deterministic checks run through the policy
gate, and the reviewer produces structured findings. A maintainer approves the
plan and decides whether review findings should be fixed, escalated, or
aborted.

The workflow persists append-only events, decisions, versioned artifacts, and
an atomic session snapshot. This allows a maintainer to inspect the audit trail
and resume after interruption. Agent output is not treated as an automatic
merge decision.

## Safe API-credit use

If API credits are available, use them for PR review drafts, issue
summarization, CI failure diagnosis, changelog and release-note drafts, and
release verification. Keep a human in the loop before publishing comments,
merging code, tagging releases, or changing repository policy. Do not send
secrets or private project data to an external provider.

## Pilot checklist

1. Use a disposable or dedicated checkout.
2. Review `.agent-loop/policy.yaml` and configured commands.
3. Run deterministic checks before and after agent changes.
4. Inspect the Git diff and persisted review artifacts.
5. Record the outcome, including false positives and manual corrections.
6. Convert repeatable improvements into tests or documentation.
