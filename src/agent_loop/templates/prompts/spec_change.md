---
id: spec_change
version: "1.0"
role: implement
vars: [decision, proposed_change, rationale]
---

# Spec Change Required

A locked decision appears to block correct progress. You may not change a locked
decision yourself. Surface the conflict to the user for a ruling and stop.

## Locked decision in question

{decision}

## Proposed change

{proposed_change}

## Rationale

{rationale}

## What to produce

Explain clearly why the locked decision conflicts with correct progress, what
change is proposed instead, and the rationale for it. Do not apply the change
and do not work around the decision. End your response with the token
`SPEC_CHANGE_REQUIRED` on its own, so the orchestrator routes this to the user
for an accept or reject ruling.
