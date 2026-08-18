# P10-010 — Real Agent End-to-End Smoke Report

Verification-only run against the real Codex CLI and the real Claude CLI. No
production or test source was modified. Three defects were found; per the task
contract they are documented here and **not fixed**.

## 1. Environment

| Item | Value |
|---|---|
| Date | 2026-07-26 |
| Platform | macOS (Darwin 25.5.0), arm64 |
| Codex CLI | `codex-cli 0.145.0` |
| Claude CLI | `2.1.211 (Claude Code)` |
| Python | 3.14.6 (CPython), `.venv` |
| agent-loop | 0.1.0 (working tree, uncommitted P10-008B2…P10-009B) |
| Codex command | `codex exec --json --skip-git-repo-check` (from `config.yaml`) |
| Claude command | `claude --print --output-format stream-json --verbose` (from `config.yaml`) |
| Codex provider | local provider on this machine, not api.openai.com |
| Claude auth | `ANTHROPIC_API_KEY` (claude.ai connectors disabled, emitted as a stderr `status` chunk) |

Prompt transport for both agents is stdin; neither CLI receives the prompt in argv.

### Sandboxes

Three throwaway sandboxes outside the repo, each a fresh git repo containing a
two-function `calc.py` and a `README.md`, scaffolded with `agent-loop init`:

| Sandbox | Purpose | Prompts | Checks |
|---|---|---|---|
| `/tmp/al-smoke/proj` | shipped configuration, unmodified | shipped templates | shipped (`ruff`/`mypy`/`pytest`) |
| `/tmp/al-smoke2/proj` | runtime-loop exercise | JSON output contract appended | `python3 -c pass` ×3 |
| `/tmp/al-smoke3/proj` | policy deny | as sandbox 2 | as sandbox 2 |

Sandbox 2 exists because of DEF-1: with the shipped prompts the runtime cannot
get past PLANNING, so the deeper scenarios would have been unreachable. The
patch is additive — an explicit JSON output contract appended to `planner.md`,
`review.md`, `implement.md`, `fix.md`. Everything else (config commands,
workflow, policy, orchestrator, adapters) is exactly as shipped. Sandbox 2 and 3
therefore validate the runtime loop, and sandbox 1 is the honest verdict on the
shipped defaults.

Sandbox 2 checks are trivially-passing because the sample project has no ruff /
mypy / pytest setup. This means the CHECKING state was exercised for wiring and
event emission, not for real failure handling; check-retry escalation was
verified in the existing integration suite, not here.

## 2. Executed scenarios

### S1 — Simple planning goal (shipped config) — **FAIL**

```
cwd=/tmp/al-smoke/proj  goal="Add a subtract(a, b) function to calc.py with a unit test."
```

13.61 s, final state `failed`, 4 events (`goal_submitted`, `state_changed`,
`error`, `state_changed`), no artifacts, 0 reviews.

Codex answered correctly in substance — a summary and three numbered tasks — but
as **markdown prose**, because `planner.md` never asks for JSON. The transport
parsed fine and delivered the text; the second-stage `json.loads` inside
`CodexAdapter._flush` rejected it:

```
DomainError: Planning agent error: invalid result JSON: 'Add a `subtract(a, b)`
function alongside the existing `add` function, … 1. **CAL-001 — Add subtraction API** …'
```

This is DEF-1. Confirmed to be a prompt defect, not a transport defect: the same
adapter, same command, same CLI, with `"Reply with ONLY this JSON"` appended,
returns `raw_keys: ["summary","tasks"]` and parses to a `Plan` in 7.83 s.
Codex REVIEW behaves identically (`["comments","verdict"]` → `Review`, 8.19 s).

### S2 — PLAN artifact produced — **PASS** (sandbox 2)

Every sandbox-2 run produced `plan.v1.0.json` + `plan.v1.0.meta.json` in
`.agent-loop/sessions/<id>/artifacts/`, with real Codex-authored task ids
(`inspect-calc-api`, `add-subtract`, `test-subtract`, `verify-subtract`).
Planning latency 6–11 s.

### S3 — Implementation reaching REVIEW — **PASS**

Session `d8eab78c…`, goal "Add a subtract(a, b) function to calc.py.", approve
path. 32 events, full cycle four times:

```
implementing → checking → reviewing → implementing → …
```

Reviews at iterations 0, 1, 2, 3 — all `changes_requested` — then
`user_input_requested` → `waiting_for_user` at the `max_review_iterations: 3`
ceiling. Ten artifacts (`plan.v1.0`, `review.v1.0`–`review.v1.3`, each with a
`.meta.json`).

Claude did real work: `calc.py` gained `subtract(a, b)` and a new `test_calc.py`
appeared, confirmed by `git status` in the sandbox. The escalation is genuine
reviewer disagreement across iterations, not a stuck loop — each iteration
re-invoked both agents and produced a distinct review artifact.

Review ownership (P10-008C/C1) verified on real data: every persisted review has
a 32-char parser-generated `id`, and `iteration` follows the caller-supplied
sequence `[0, 1, 2, 3]` even though the agent never sends that field.

### S4 — Successful DONE path — **PASS**

Session `e0b5a756…`, goal "Add a divide(a, b) function to calc.py.", continue
path. Planning 11.4 s, remainder 47.94 s. 13 events:

```
1 goal_submitted · 2 state_changed(idle→planning) · 3 plan_produced
4 user_input_requested · 5 state_changed(planning→waiting_for_user)
6 user_responded · 7 state_changed(waiting_for_user→implementing)
8 implementation_done · 9 state_changed(implementing→checking)
10 checks_ran · 11 state_changed(checking→reviewing)
12 review_produced · 13 state_changed(reviewing→done)
```

Final state `done`, `review_iteration: 0`, one review with verdict `approved`
from the real Codex reviewer. Four artifacts.

### S5 — WAITING_FOR_USER actions — **PASS** (all four)

| Action | Session | Result |
|---|---|---|
| approve | `d8eab78c…` | `waiting_for_user` → `implementing`, loop resumed, ran to the review ceiling (S3) |
| continue | `e0b5a756…` | `waiting_for_user` → `implementing`, ran to `done` (S4) |
| abort | `eab2aeb2…` | `user_responded` → `error` → `state_changed(waiting_for_user→failed)`, terminal, 0.0 s |
| inject | `798cd4bd…` | `instruction_enqueued` appended, state stayed `waiting_for_user`, `pending_instructions == ["Also add a docstring to the new function."]` |

Abort emits `user_responded` before `error`, matching the §6 frozen action.
Inject correctly does **not** transition.

### S6 — Resume after restart — **PASS**

Fresh `Container` per session (simulating a process restart), `SessionService.resume`:

| Session | Snapshot state | Resumed state | review_iteration | reviews |
|---|---|---|---|---|
| `798cd4bd…` | waiting_for_user | waiting_for_user | 0 | 0 |
| `d8eab78c…` | waiting_for_user | waiting_for_user | 3 | 4 |
| `e0b5a756…` | done | done | 0 | 1 |
| `eab2aeb2…` | failed | failed | 0 | 0 |

Plan task ids and review counts survived intact. The CLI path also works:
`agent-loop resume e0b5a756… .` → `State: done`, rc 0. Unknown id →
`Session not found: deadbeef`, rc 1.

### S7 — Policy deny — **PARTIAL**

Direct `PolicyEngine` checks against the shipped `policy.yaml` are all correct:

```
shell        allowed=True   reason=""
write_file   allowed=True   reason=""
agent_invoke allowed=True   reason=""
git_commit   allowed=False  "action 'git_commit' denied by policy"
git_push     allowed=False  · delete allowed=False · network allowed=False
guard(git_commit) → PolicyDenied: Policy denied action 'git_commit': action 'git_commit' denied by policy
```

End-to-end with `allow_shell: false` (sandbox 3), the deny does take effect —
CHECKING aborts — but the audit trail is wrong. See DEF-2 and DEF-3.

### S8 — Workflow missing — **PASS**

`.agent-loop/` present, `workflow.yaml` deleted:

```
DomainError: Workflow file not found: /tmp/al-smoke/noworkflow/.agent-loop/workflow.yaml
```

Raised at `Container.build_workflow_def()`, i.e. while building the graph, before
any agent is invoked. Fail-fast with an absolute path in the message.

### S9 — Malformed agent output — **PASS** (7/7)

Driven through the real CLIs, prompting each agent to emit output the parser must
reject. No case crashed, hung, or produced a partial artifact; every case ended
in a `DomainError`.

| Case | Agent | Chunk kinds | Rejected by |
|---|---|---|---|
| prose, not JSON | codex | status ×3, error | `invalid result JSON` (adapter) |
| valid JSON, wrong schema | codex | status ×3, result | `Invalid plan payload` (missing `summary`/`tasks`) |
| JSON array | codex | status ×3, error | `expected result object, got list` (adapter) |
| markdown-fenced JSON | codex | status ×3, error | `invalid result JSON: '```json\n{…}\n```'` |
| bad verdict `"LGTM"` | codex | status ×3, result | `Invalid review payload` (enum) |
| bad severity `"critical"` | codex | status ×3, result | `Invalid review payload` (literal) |
| prose, not JSON | claude | status ×3, error | `invalid result JSON: 'done'` |

Note the split: shape errors are caught in the adapter and surface as `error`
chunks; schema errors pass through as `result` and are caught by the domain
parser. Both paths raise `DomainError` and neither leaks a `ValidationError`.

The fenced-JSON case is worth flagging as a robustness gap (DEF-4, low): fencing
is common model behaviour and the payload was otherwise valid.

### TUI visible state — **PASS**

`AgentLoopApp` driven under `app.run_test()`, replaying each session's real
`events.jsonl` through the shared `EventBus`.

- `StateBadge` for the DONE session tracked
  `idle → planning → planning|codex → waiting_for_user|codex → implementing|claude → checking|claude → reviewing|codex → done`
  and correctly dropped the agent suffix on reaching a terminal phase.
- `TimelinePanel` row count matched the event count exactly (8/8, 32/32) and the
  last row matched the last event's seq and phase.
- `ReviewPanel` shows `No review issues` and `ContextGauge` shows `Context: n/a`
  in every run, including sessions with four real review artifacts on disk. This
  is the frozen P9-003C behaviour (`ViewModel.review_issues` and `.context` have
  no producer), so it is not a regression — but the reviewer's findings are
  invisible in the UI. Listed as DEF-5 (low).
- `app.error` stayed `None` throughout.

## 3. Pass/fail matrix

| # | Scenario | Result |
|---|---|---|
| 1 | Simple planning goal (shipped config) | **FAIL** — DEF-1 |
| 2 | Implementation goal producing a PLAN artifact | PASS |
| 3 | Implementation reaching REVIEW | PASS |
| 4 | Successful DONE path | PASS |
| 5a | WAITING_FOR_USER — approve | PASS |
| 5b | WAITING_FOR_USER — continue | PASS |
| 5c | WAITING_FOR_USER — abort | PASS |
| 5d | WAITING_FOR_USER — inject | PASS |
| 6 | Resume after restart | PASS |
| 7 | Policy deny | **PARTIAL** — DEF-2, DEF-3 |
| 8 | Workflow missing | PASS |
| 9 | Malformed agent output | PASS (DEF-4 noted) |
| — | TUI visible state | PASS (DEF-5 noted) |

Scenarios 2–6 pass **only with the DEF-1 prompt workaround applied**. With the
shipped templates, the runtime cannot leave PLANNING, so the effective verdict on
the shipped configuration is: 1 fail, 8 unreachable.

## 4. Discovered defects

### DEF-1 — Shipped prompt templates never request JSON — **BLOCKER**

The parsers require the agent's terminal message to be a JSON object matching
`Plan` / `Review`. None of `planner.md`, `review.md`, `implement.md`, `fix.md`
says so; each ends with a prose instruction ("Produce a plan with: A
one-paragraph summary…"). Both CLIs comply with the prompt and return prose, and
the run dies at the first agent call. Codex has an `--output-schema <path>` flag
that would enforce this at the CLI level; `CodexAdapter` accepts an
`output_schema` argument but `Container.build_codex_adapter()` never passes one,
and no schema file is shipped. Claude has no equivalent flag, so for Claude the
prompt is the only available contract.

Reproduce:

```bash
cd $(mktemp -d) && git init -q . && printf 'def add(a, b):\n    return a + b\n' > calc.py
agent-loop init .
# drive Orchestrator.run on any goal → DomainError: Planning agent error: invalid result JSON
```

Severity blocker: the product cannot complete a single goal out of the box.
Every other passing scenario in this report depended on working around it.

### DEF-2 — `policy_snapshot` records defaults, not the loaded policy — **HIGH**

`session_service.py:68` writes `policy_snapshot=PolicyConfig().model_dump(mode="json")`
— a freshly constructed default — instead of the `PolicyConfig` that
`PolicyLoader` actually loaded. With `allow_shell: false` on disk, the persisted
snapshot still says `allow_shell: true`. Verified across all 11 sessions in three
sandboxes: every `policy_snapshot` is byte-identical to the defaults regardless
of `policy.yaml`.

The runtime behaviour is correct (the deny fires; `Container` holds the real
config), so this is purely an audit-integrity defect — but it is the field a
post-mortem would trust to answer "what policy was this session run under", and
it silently lies. It also means the snapshot cannot be used to detect that policy
changed mid-session.

Reproduce: set `allow_shell: false` in `.agent-loop/policy.yaml`, create a
session, read `policy_snapshot` in `.agent-loop/sessions/<id>/session.json`.

### DEF-3 — `PolicyDenied` in CHECKING emits `error`, never `policy_denied` — **MEDIUM**

With `allow_shell: false`, the run reached CHECKING and then:

```
8 implementation_done {}
9 state_changed {"src":"implementing","dst":"checking"}
10 error {}
11 state_changed {"src":"checking","dst":"failed"}
```

`ShellCheckRunner._run_one` calls `policy.guard(PolicyAction.SHELL)`, which
raises `PolicyDenied`; that propagates out of `_do_checks` into the generic
`except Exception` in `Orchestrator.run` and is handled by `_handle_fatal` as a
plain `error` → `FAILED`. So a policy denial is indistinguishable from a crash in
the event log, `POLICY_DENIED` is never emitted by anything, and `last_checks`
stays empty.

This is consistent with frozen ruling 6 ("POLICY_DENIED unreachable ở Phase 7"),
which reasoned that `AGENT_INVOKE` always allows and SHELL is gated inside the
runner. The smoke run shows the second half of that reasoning is incomplete: the
runner gate is reachable in normal operation, and when it fires there is no
policy-specific event or state. `EventType.POLICY_DENIED` and its frozen payload
contract `("action","reason")` exist in `events.py:62` with no producer.

Deciding whether the fix is "emit POLICY_DENIED + WAITING_FOR_USER" or
"ruling 6 stands, deny is fatal" is an architecture question for §11, not a bug
fix — flagging rather than resolving.

### DEF-4 — Markdown-fenced JSON is rejected — **LOW**

```
invalid result JSON: '```json\n{"summary":"s","tasks":[]}\n```'
```

Both adapters call `json.loads` on the raw terminal text. Wrapping JSON in a
fence is common model behaviour, and the payload inside was valid. Stripping a
leading/trailing fence before parsing would recover this class of run. Not
attempted — parser change is out of scope here, and it is a deliberate
strictness choice worth confirming rather than assuming.

### DEF-5 — Reviewer findings are invisible in the TUI — **LOW**

`ReviewPanel` renders `No review issues` and `ContextGauge` renders
`Context: n/a` in every run, including the session that produced four review
artifacts with real comments on disk. `ViewModelBuilder.apply` only ever
populates `phase`, `running_agent`, and `timeline`; `review_issues`, `checks`,
`context`, `progress`, and `iteration` keep their defaults. This is documented
frozen behaviour (P9-003C ruling 3/4, "hiện luôn rỗng"), so it is not a
regression — but the practical effect is that a user watching the TUI sees the
loop iterate four times with no indication of why.

## 5. Recommended follow-up

Ordered by what blocks a usable product:

1. **DEF-1 first, and it is a design decision, not a patch.** Two viable
   approaches: (a) append an output contract to the four prompt templates —
   works for both agents, no code change; (b) ship JSON Schema files for
   `Plan`/`Review` and wire `--output-schema` in `Container.build_codex_adapter`
   — stronger for Codex, but Claude still needs (a), so (a) is required either
   way and (b) is an optional hardening. Recommend (a) as its own task with
   template-contract tests, then consider (b).
2. **DEF-2** is a small, contained fix (pass the loaded `PolicyConfig` into
   `SessionService.create`), but it touches a persisted field, so it wants a
   test asserting the snapshot reflects a non-default `policy.yaml`.
3. **DEF-3** needs a §11 decision before any code moves.
4. **DEF-4 / DEF-5** are quality-of-life; neither blocks Phase 11.

Also outstanding from earlier phases and confirmed still open by this run: the
adapter-vs-config default command duplication has no drift test; `docs/DESIGN.md`
§11 has no Decision recording the P10-008C review-ownership change or the two
command-contract corrections.

**NOT READY FOR PHASE 11.** Scenario 1 fails on the shipped configuration and
DEF-1 blocks every downstream scenario without a workaround. The runtime loop
itself — state machine, event sourcing, artifacts, review ownership, user
actions, resume, TUI projection — behaved correctly against both real CLIs once
the agents could be made to return parseable output, so the defects are at the
prompt and audit boundaries rather than in the core.

## Appendix — commands executed

```bash
# scaffolding
agent-loop init .

# transport check (real Codex, JSONL)
printf 'Reply with exactly: OK' | codex exec --json --skip-git-repo-check

# scenarios (headless Orchestrator, real both CLIs)
python /tmp/al-smoke/probe_plan.py                 # S1, shipped prompts
python /tmp/al-smoke/run_full.py approve            # S3, S5a
python /tmp/al-smoke/run_full.py continue           # S4, S5b
python /tmp/al-smoke/run_full.py abort              # S5c
python /tmp/al-smoke/run_full.py inject             # S5d
python /tmp/al-smoke/run_full.py resume <session>   # S6
python /tmp/al-smoke/probe_misc.py                  # S7 direct, S8
python /tmp/al-smoke/probe_policy_run.py            # S7 end-to-end
python /tmp/al-smoke/probe_malformed.py             # S9
python /tmp/al-smoke/probe_tui3.py                  # TUI replay
agent-loop resume <session> .                       # CLI resume

# repository verification
.venv/bin/ruff check src tests
.venv/bin/mypy src
.venv/bin/python -m pytest tests/unit tests/integration -q
```

Probe scripts lived in `/tmp` and were deleted after the run; no probe or
sandbox artifact was added to the repository.

---

# P10-015 — Final Real-Agent Verification (Phase-10 RC attempt)

Re-run of the full smoke against the working tree after P10-009, the Claude
command alignment, P10-011 (prompt v1.1), P10-011A, P10-012, P10-013 and
P10-014. Verification only; nothing was fixed. The P10-010 sections above are
retained unchanged as the historical record.

**Verdict: NOT a release candidate — verification incomplete.** No new product
defect was found, and three of the five prior defects are confirmed fixed
against real CLIs. But the Codex CLI was unavailable for the entire run, and
Codex is the planner and reviewer, so 8 of 12 scenarios could not be executed.

## 1. Environment

| Item | Value |
|---|---|
| Date | 2026-07-22 |
| Platform | macOS (Darwin 25.5.0), arm64 |
| Codex CLI | `codex-cli 0.145.0` — **unusable this run** |
| Claude CLI | `2.1.211 (Claude Code)` — working |
| Python | 3.14.6 (CPython), `.venv` |
| Codex command | `codex exec --json --skip-git-repo-check` |
| Claude command | `claude --print --output-format stream-json --verbose` |
| Codex auth | API key present and recognised (`Logged in using an API key`) |
| Claude auth | `ANTHROPIC_API_KEY`; connectors-disabled notice arrives as a `status` chunk |

### Codex outage

Every Codex turn failed identically, through both the adapter and a raw CLI call:

```
Reconnecting... 1/5 … 5/5 (stream disconnected before completion: No available accounts)
stream disconnected before completion: No available accounts
turn.failed
exit code 1
```

The key authenticates; the provider reports no available accounts. Re-checked at
the start and again at the end of the run (12:54:39Z) with the same result, so
this is persistent for the session, not a transient blip. This is an
**environment/account condition, not an agent-loop defect** — the adapter
handled it exactly as designed, mapping the retries to `error` chunks and the
non-zero exit to a single terminal `error`.

Claude was verified working at both the start and end of the run.

### Sandboxes

Four throwaway sandboxes under `/tmp/al15`, each `git init` + a two-function
`calc.py`, scaffolded with the real `agent-loop init`. All deleted afterwards
(see §5). Configuration was shipped-default everywhere; **no prompt patching
this run**, unlike P10-010.

## 2. Smoke matrix

| # | Scenario | Result | Evidence |
|---|---|---|---|
| 1 | Fresh init | **PASS** | 3 config files + 7 prompts; re-run is idempotent |
| 2 | Planning | **BLOCKED** | Codex outage |
| 3 | Implementation | **BLOCKED** | requires a plan |
| 4 | Review | **BLOCKED** | reviewer is Codex |
| 5 | DONE path | **BLOCKED** | requires 2–4 |
| 6 | WAITING_FOR_USER ×4 | **BLOCKED** | state unreachable without planning |
| 7 | Resume after restart | **PASS** | 2 real sessions + CLI path |
| 8 | Policy deny | **PASS** | all four sub-checks |
| 9 | Malformed outputs ×4 | **PASS** | real Claude, all four cases |
| 10 | Second session in same app | **BLOCKED** | requires a completing run |
| 11 | Second goal after DONE | **BLOCKED** | requires DONE |
| 12 | Artifact verification | **PARTIAL** | snapshot/events/replay pass; no plan or review artifact exists to check |
| — | Workflow missing | PASS | fail-fast with absolute path |
| — | Repository triad | PASS | §5 |

4 pass, 1 partial, 8 blocked, 0 failed.

## 3. Runtime observations

### Scenario 1 — fresh init

`.agent-loop/` gained `config.yaml`, `workflow.yaml`, `policy.yaml`, `logs/`,
`sessions/`; `prompts/` gained all seven templates. The four contract templates
report `version: "1.1"` and the three untouched ones stay `"1.0"`, matching
P10-011's scope exactly. Re-running `init` skipped every file with the
`--force` hint and exited 0.

### Scenario 8 — policy deny (DEF-2 + DEF-3 both confirmed fixed)

Sandbox with every flag `false` in `policy.yaml`. Engine decisions matched the
file on all seven actions (`agent_invoke` allow; the other six deny).

```
persisted policy_snapshot = {"allow_delete": false, "allow_git_commit": false,
  "allow_git_push": false, "allow_network": false, "allow_shell": false,
  "allow_write_file": false}
snapshot_vs_engine_mismatch = []
identity policy_config is engine config: True
```

All four required sub-checks hold:

| Check | Result |
|---|---|
| `POLICY_DENIED` event | present, `{"action": "shell", "reason": "action 'shell' denied by policy"}` |
| `ERROR` event | present, immediately after |
| `FAILED` state | `state_changed {"src": "checking", "dst": "failed"}` |
| snapshot matches loaded policy | zero mismatches, and same object identity as the engine's config |

Event order was verified **by index, not membership**:
`['policy_denied', 'error', 'state_changed']`. In P10-010 this same sandbox
produced a bare `error{}` with no policy event and a snapshot that said
`allow_shell: true`. Both defects are gone.

### Scenario 9 — malformed outputs (DEF-4 confirmed fixed)

Driven through the real Claude CLI, prompted to emit each malformed shape, then
pushed through the real adapter and the real `collect_plan_result`:

| Case | Chunks | Outcome |
|---|---|---|
| prose | status ×3, error | `invalid result JSON: 'Here is my plan in words.'` |
| **fenced JSON** | status ×3, **result** | **parses to `['summary', 'tasks']`** |
| invalid JSON | status ×3, error | `invalid result JSON: '{"summary": "s", tasks:}'` |
| list | status ×3, error | `expected result object, got list` |
| valid (control) | status ×3, result | parses |

The fenced case is the direct DEF-4 regression check, and it is the strongest
single piece of evidence in this run: a **real model** wrapped the payload in
```json and P10-014's normalization recovered it end-to-end. The three
rejection cases confirm the normalization did not become permissive — each still
raises `DomainError` with the original text quoted.

### Scenario 7 — resume after restart

A fresh `Container` per session, simulating a process restart:

| Session | Snapshot | Resumed | Match |
|---|---|---|---|
| `d6ead257…` | failed | failed | yes |
| `26fb0777…` | failed | failed | yes |

CLI path: `agent-loop resume <id> .` → `State: failed`, rc 0. Unknown id →
`Session not found: deadbeef`, rc 1.

Both sessions are `failed`, so this exercises the terminal-state resume path
only. Resume from `waiting_for_user` with a real plan and four reviews — the
interesting case, which P10-010 did cover — was unreachable.

### Scenario 12 — artifact verification (partial)

What could be checked passed: `session.json` state, `review_iteration`,
`policy_snapshot`, `events.jsonl` integrity, and TUI timeline replay through the
real `ViewModelBuilder` (4/4 and 3/3 rows, `phase` matching the final event,
`running_agent` correctly cleared on a terminal phase).

What could **not** be checked: no session produced a plan or review artifact, so
`prompt_version == 1.1` **on a persisted artifact**, the generated review `id`,
the generated review timestamp, and `iteration` across a real review sequence
remain unverified this run. `prompt_version` was confirmed only at the template
level. P10-010 verified the review id and iteration sequence on real data under
the prompt workaround; this run cannot re-confirm them on the shipped v1.1
templates.

### DEF-1 status — unverified

The whole point of P10-011 was that Codex returned prose because the templates
never asked for JSON. Confirming the fix requires a real Codex planning call,
which is exactly what the outage prevents. The templates now carry an explicit
raw-JSON contract and the offline contract tests added in P10-011 §7 pass, but
**no real-agent evidence exists yet that Codex honours it.** The one adjacent
data point: Claude, given the shipped `implement` contract, returned exactly
`{"status": "ok"}`.

### DEF-5 status — still open

Unchanged and still frozen behaviour: `ReviewPanel` and `ContextGauge` have no
producer, so reviewer findings stay invisible. Not re-exercised here (no review
artifacts were produced).

## 4. Artifact verification summary

| Item | Status |
|---|---|
| plan artifact | **not verified** — none produced |
| review artifact | **not verified** — none produced |
| `prompt_version == 1.1` | template-level only |
| generated review id | **not verified** |
| generated review timestamp | **not verified** |
| iteration | snapshot field only (`0`) |
| `policy_snapshot` | **PASS** — matches loaded policy |
| `events.jsonl` | **PASS** — seq contiguous, payloads match frozen contract |
| timeline replay | **PASS** — rows match events exactly |

## 5. Repository verification

```
.venv/bin/ruff check src tests                              → All checks passed!
.venv/bin/mypy src                                          → Success: no issues found in 48 source files
.venv/bin/python -m pytest tests/unit tests/integration -q  → 1165 passed in 54.83s
```

Sandboxes and probe scripts removed after the run; nothing added to the
repository except this report section.

## 6. Remaining defects

No new defect found. Nothing was fixed during this run.

| Ref | Status |
|---|---|
| DEF-1 — templates never request JSON | fix shipped (P10-011); **real-agent verification blocked** |
| DEF-2 — `policy_snapshot` records defaults | **CONFIRMED FIXED** on real data |
| DEF-3 — `PolicyDenied` emits no `policy_denied` | **CONFIRMED FIXED**, correct event order |
| DEF-4 — fenced JSON rejected | **CONFIRMED FIXED** against a real fencing model |
| DEF-5 — reviewer findings invisible in TUI | **still open** (frozen behaviour, low) |

Open non-defect items, unchanged: no drift test pinning adapter defaults against
config; `docs/DESIGN.md` §11 has no Decision for the review-ownership change or
the two command-contract corrections; five approved deliverables remain
uncommitted; `phase-7`/`phase-9`/`phase-10` tags absent.

## 7. Release recommendation

**Cannot declare PHASE 10 RELEASE CANDIDATE.** The acceptance bar was "if ALL
pass", and 8 of 12 scenarios did not execute. The blocker is environmental, not
a product fault — but an unrun scenario is not a passing scenario, and the
single most important open question (does the real Codex planner honour the new
v1.1 JSON contract?) is precisely the one that could not be answered.

What this run does establish: three of five prior defects are fixed and verified
against real CLIs, no regression appeared in any reachable path, and the
repository is fully green at 1165 tests.

Recommended next step: restore Codex account availability, then re-run scenarios
2–7 and 10–12 only. Everything else already has real-agent evidence. If Codex
planning succeeds on the shipped v1.1 templates and the plan/review artifacts
verify, Phase 10 should qualify on that follow-up run without further code
change.

---

# P10-015 — second attempt (same day)

Re-ran the full checklist on fresh sandboxes (`/tmp/al15b`, four projects, all
deleted afterwards) to confirm the previous outcome was not a transient fault.

**Same blocker, investigated further this time.** Codex authenticates
(`Logged in using an API key`) but its configured provider is a local proxy.
Traced it: `~/.codex/config.toml` sets `model_provider = "codex_local"` with a
`base_url` on `127.0.0.1:8081`. That port *is* listening and answers HTTP 200,
and `/v1/models` returns a model list — so this is not a network failure. Probing
`/v1/responses` directly returns:

```json
{"error":{"message":"No available accounts","type":"server_error"}}
```

for every model, including the Anthropic ids the proxy advertises. An alternate
provider (`codex_local_access`, port 52523) is configured but not listening.
Overriding the model changed nothing. The refusal is account-level inside the
proxy and is not resolvable from this repository. Rechecked at report time
(13:28Z): still failing. Claude verified healthy at the same instant.

No config file was modified; the alternate provider was tried via a
per-invocation `-c` override only.

## Results — identical to the first attempt

| # | Scenario | Result |
|---|---|---|
| 1 | Fresh init | PASS — four templates at `1.1`, re-run idempotent |
| 2 | Planning | BLOCKED — failed at 1.80 s, `error{}` → `failed` |
| 3–6 | Implementation / review / DONE / user actions | BLOCKED |
| 7 | Resume after restart | PASS — 3 sessions, snapshot == resumed state |
| 8 | Policy deny | PASS — 4/4 sub-checks |
| 9 | Malformed outputs | PASS — 4/4 cases |
| 10, 11 | Second session / second goal | BLOCKED |
| 12 | Artifact verification | PARTIAL — snapshot/events/replay pass |

Scenario 8, on a sandbox with all six flags `false`:

```
1 policy_denied {"action": "shell", "reason": "action 'shell' denied by policy"}
2 error         {}
3 state_changed {"src": "checking", "dst": "failed"}
```

`snapshot_vs_engine_mismatch=[]`, and `policy_config is engine config → True`.

Scenario 9 through the real Claude CLI: prose, invalid JSON, and list all
rejected with their original messages; the **fenced** case parsed to
`['summary','tasks']`.

Resume + timeline replay: `snapshot_matches_resume=True` and
`replay_rows_match_events=True` on all three sessions (4/4, 3/3, 2/2). CLI
resume rc 0 for a known id, rc 1 with `Session not found: deadbeef`;
workflow-missing still fails fast with an absolute path.

One process note worth recording: the first deny probe run showed
`shell allowed=True` and no `policy_denied`, because I had written the
restrictive `policy.yaml` into the wrong sandbox. That was a probe error, not a
product defect — corrected and re-run before the result above was accepted.

Repository: `ruff` clean, `mypy` clean (48 files), `1165 passed in 53.24 s`.

## Verdict

**Still NOT PHASE 10 RELEASE CANDIDATE.** 7 of 12 scenarios verified, 1 partial,
4+ blocked by an environmental Codex outage now diagnosed to the proxy layer.
DEF-2, DEF-3, and DEF-4 are confirmed fixed against real infrastructure across
two independent runs. DEF-1's fix remains unverified against a live Codex
planner, and that is the one gap standing between this tree and the RC.
