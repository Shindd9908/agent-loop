"""Domain models — entity thuần (§5). Phần 1-2/3: entity thực thi + governance.

Không I/O, không async, không method. Chỉ phụ thuộc stdlib + pydantic +
`domain.enums` (giữ domain thuần theo §1.2). Phần 1 (P2-003) entity thực thi;
phần 2 (P2-004) entity Revision #1 + Governance (§5/§7A.3/§7B.1/§7C.2, D-005);
phần 3 (P2-005) sẽ nối aggregate Session vào file này.
"""

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from .enums import (
    AgentName,
    ArtifactKind,
    Capability,
    DecisionStatus,
    HealthStatus,
    PolicyAction,
    ReviewVerdict,
    State,
    StepStatus,
)


class Task(BaseModel):
    id: str
    title: str
    detail: str
    done: bool = False


class Plan(BaseModel):
    summary: str
    tasks: list[Task]
    created_by: AgentName = AgentName.CODEX


class ReviewComment(BaseModel):
    file: str | None = None
    line: int | None = None
    body: str
    severity: Literal["info", "warn", "block"]


class Review(BaseModel):
    id: str
    iteration: int
    reviewer: AgentName = AgentName.CODEX
    verdict: ReviewVerdict
    comments: list[ReviewComment]
    created_at: datetime


class CheckSpec(BaseModel):
    name: str
    command: list[str]
    required: bool = True


class CheckResult(BaseModel):
    name: str
    command: list[str]
    exit_code: int
    passed: bool
    stdout_tail: str
    stderr_tail: str
    duration_s: float


class ContextStatus(BaseModel):
    agent: AgentName
    estimated_tokens: int
    event_count: int
    needs_checkpoint: bool
    needs_rotate: bool
    last_checkpoint_at: datetime | None


class Handoff(BaseModel):
    session_id: str
    from_window: int
    goal: str
    summary: str
    open_tasks: list[Task]
    last_review: Review | None
    created_at: datetime


# ── Phần 2 (P2-004): entity Revision #1 + Governance ──
# §5 / §7A.3 / §7B.1 / §7C.2. Nơi §5 và §7 khác nhau, dùng §7 (D-005).


class Artifact(BaseModel):
    ref: str
    kind: ArtifactKind
    version: str
    iteration: int
    path: Path
    created_at: datetime
    produced_by: AgentName | None = None
    meta: dict[str, object] = {}


class AgentSession(BaseModel):
    agent: AgentName
    session_id: str
    started_at: datetime
    last_activity_at: datetime
    current_role: Capability | None = None
    current_phase: State | None = None
    estimated_tokens: int = 0
    compact_count: int = 0
    restart_count: int = 0
    health: HealthStatus = HealthStatus.OK


class TimelineNode(BaseModel):
    seq: int
    phase: State
    agent: AgentName | None = None
    prompt_ref: str | None = None
    output_ref: str | None = None
    diff_ref: str | None = None
    review_ref: str | None = None
    checks: list[CheckResult] = []
    context_tokens: int | None = None
    duration_s: float | None = None
    started_at: datetime
    ended_at: datetime | None = None


class Instruction(BaseModel):
    id: str
    text: str
    created_at: datetime
    consumed_at: datetime | None = None


class WorkflowStep(BaseModel):
    name: str
    agent: AgentName
    capability: Capability
    prompt_id: str
    required_approval: bool = False
    on_fail: Literal["retry", "skip", "pause", "fail"] = "pause"
    max_retries: int = 0


class WorkflowDef(BaseModel):
    name: str
    version: str
    steps: list[WorkflowStep]


class WorkflowState(BaseModel):
    workflow_name: str
    workflow_version: str
    cursor: int = 0
    step_status: dict[str, StepStatus] = {}
    step_retries: dict[str, int] = {}
    paused: bool = False


class Decision(BaseModel):
    id: int
    title: str
    detail: str = ""
    status: DecisionStatus = DecisionStatus.PROPOSED
    created_at: datetime
    decided_at: datetime | None = None
    proposed_by: AgentName | Literal["user"]
    supersedes: int | None = None
    source_event_seq: int | None = None


class PolicyConfig(BaseModel):
    allow_git_commit: bool = False
    allow_git_push: bool = False
    allow_delete: bool = False
    allow_network: bool = False
    allow_shell: bool = True
    allow_write_file: bool = True


class PolicyDecision(BaseModel):
    action: PolicyAction
    allowed: bool
    reason: str = ""


# ── Phần 3 (P2-005): aggregate Session + read-model SessionSummary (§5) ──


class Session(BaseModel):
    id: str
    goal: str
    project_dir: Path
    state: State = State.IDLE
    window: int = 0
    plan: Plan | None = None
    reviews: list[Review] = []
    last_checks: list[CheckResult] = []
    artifacts: list[Artifact] = []
    agent_sessions: dict[AgentName, AgentSession] = {}
    pending_instructions: list[Instruction] = []
    workflow_state: WorkflowState
    decisions: list[Decision] = []
    policy_snapshot: dict[str, object] = {}
    review_iteration: int = 0
    check_retries: int = 0
    max_review_iterations: int = 3
    max_check_retries: int = 2
    created_at: datetime
    updated_at: datetime
    config_snapshot: dict[str, object] = {}


class SessionSummary(BaseModel):
    id: str
    goal: str
    state: State
    updated_at: datetime
