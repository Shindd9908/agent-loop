# Maintainer pilot protocol

This protocol turns Agent Loop from a code project into a measurable maintainer
workflow. It is designed for draft pull requests, issue triage, CI diagnosis,
and release preparation. The pilot should begin with repositories and data that
the maintainer is authorized to use.

## Pilot objective

Evaluate whether an auditable agent loop reduces repetitive maintenance effort
without weakening review quality, security boundaries, or maintainer control.
The pilot is successful only if the maintainer can explain both the useful
outcomes and the cases where the agent was wrong or required intervention.

## First five sessions

| Session | Workflow | Required evidence |
|---|---|---|
| 1 | Draft PR review | Plan, checks, review findings, human corrections |
| 2 | CI failure diagnosis | Reproduction, proposed fix, check result, false positives |
| 3 | Issue triage | Categorization, duplicate detection, maintainer edits |
| 4 | Release-note draft | Inputs, generated draft, factual corrections, final decision |
| 5 | Security-oriented review | Policy used, findings, severity corrections, explicit authorization |

Do not publish agent-generated comments, merge code, tag a release, or change
repository policy automatically. A maintainer must approve the final action.

## Procedure

1. Record the repository, commit, goal, policy configuration, and whether the working tree is disposable or dedicated.
2. Run the deterministic checks before the agent session when practical.
3. Start with the smallest useful goal and approve the plan deliberately.
4. Save the session ID and inspect the persisted plan, events, checks, review, decisions, and artifacts after the run.
5. Record every manual correction, retry, abort, and provider failure.
6. Run the deterministic checks again and compare the Git diff with the goal.
7. Record the maintainer decision and anonymize any report before publication.

## Metrics

Measure the same fields for every session:

| Metric | Definition |
|---|---|
| Cycle time | Minutes from goal submission to maintainer decision |
| Maintainer time | Minutes spent actively reading, editing, and approving |
| Intervention count | Manual corrections, retries, or aborts |
| Review precision | Findings accepted as materially correct divided by findings reviewed |
| False-positive count | Findings rejected as incorrect or irrelevant |
| Check reliability | Checks completed, timed out, or failed to start |
| Recovery outcome | Whether the session was inspected or resumed successfully |
| Safety outcome | Any policy denial, secret exposure, unauthorized action, or near miss |

Never publish invented or extrapolated numbers. A small, clearly labeled pilot
is more credible than an unsupported adoption claim.

## API-credit use case

If API credits are granted, use them for the five workflows above: pull-request
review drafts, CI-failure diagnosis, issue triage, release-note preparation,
and security-review assistance. Keep credentials and private source data out of
prompts, require human approval before external side effects, and report usage
by workflow, cost, latency, accepted findings, and manual corrections.
