# Security policy

## Scope

Agent Loop orchestrates local coding agents and deterministic checks. It can
read and write files in a configured project, invoke configured subprocesses,
and persist prompts, events, decisions, and artifacts under `.agent-loop/`.
Treat the project directory and all generated artifacts as sensitive by
default.

The current MVP does not claim that agent output is safe without human review.
The policy configuration is a guardrail boundary, not a replacement for least
privilege, repository isolation, secret management, or review by a maintainer.

## Reporting a vulnerability

Please do not open a public issue for an undisclosed vulnerability. Report it
privately through the repository's GitHub Security Advisories feature when it
is enabled, or contact the maintainer through the public GitHub profile before
sharing reproduction details.

Include the affected version or commit, operating system and Python version,
impact, reproduction steps, and any proposed mitigation. Do not include real
credentials, private source code, or personal data in the report.

## Security considerations for users

Use a dedicated working tree or disposable clone when evaluating an agent.
Review `.agent-loop/policy.yaml`, keep shell and write capabilities as narrow as
practical, do not place credentials in YAML or prompts, and inspect the Git
diff before accepting changes. Keep the working tree clean or ensure you
understand the warning before running an agent. Never use Codex Security or
other review capabilities on repositories you do not own or have permission to
administer.
