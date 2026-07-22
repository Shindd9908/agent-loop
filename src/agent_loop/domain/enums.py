"""Domain enums — toàn bộ `StrEnum` theo DESIGN §5 (lớp trong cùng, thuần).

Module thuần: chỉ phụ thuộc stdlib `enum`. Không I/O, không async, không import
lớp ngoài `domain` → giữ bất biến chiều phụ thuộc (§1.2).

Giá trị string của mỗi member là snake_case ổn định — được persist vào
`events.jsonl` và là từ vựng cho state machine (P2-007) + governance (P6).
Đây là tên/giá trị FREEZE-SENSITIVE: đổi = phá resume/replay của session cũ.
"""

from enum import StrEnum


class State(StrEnum):
    IDLE = "idle"
    PLANNING = "planning"
    IMPLEMENTING = "implementing"
    CHECKING = "checking"
    REVIEWING = "reviewing"
    WAITING_FOR_USER = "waiting_for_user"
    DONE = "done"
    FAILED = "failed"


class AgentName(StrEnum):
    CODEX = "codex"
    CLAUDE = "claude"


class Capability(StrEnum):
    PLAN = "plan"
    SPLIT = "split"
    REVIEW = "review"
    IMPLEMENT = "implement"
    TEST = "test"


class ReviewVerdict(StrEnum):
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"


class HealthStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    DEAD = "dead"


class ArtifactKind(StrEnum):
    GOAL = "goal"
    SPEC = "spec"
    PLAN = "plan"
    REVIEW = "review"
    IMPL_REPORT = "impl_report"
    HANDOFF = "handoff"
    TEST_REPORT = "test_report"
    DIFF = "diff"
    DECISION_LOG = "decision_log"


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    PAUSED = "paused"


class DecisionStatus(StrEnum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"


class PolicyAction(StrEnum):
    # §7C.2 superset (A1): gồm agent_invoke ngoài 6 action của §5.
    AGENT_INVOKE = "agent_invoke"
    SHELL = "shell"
    GIT_COMMIT = "git_commit"
    GIT_PUSH = "git_push"
    DELETE = "delete"
    NETWORK = "network"
    WRITE_FILE = "write_file"


class PolicyEffect(StrEnum):
    ALLOW = "allow"
    DENY = "deny"


class EventType(StrEnum):
    GOAL_SUBMITTED = "goal_submitted"
    STATE_CHANGED = "state_changed"
    PLAN_PRODUCED = "plan_produced"
    TASK_STARTED = "task_started"
    IMPLEMENTATION_DONE = "implementation_done"
    CHECKS_RAN = "checks_ran"
    REVIEW_PRODUCED = "review_produced"
    AGENT_OUTPUT = "agent_output"
    USER_INPUT_REQUESTED = "user_input_requested"
    USER_RESPONDED = "user_responded"
    ERROR = "error"
    CHECKPOINT = "checkpoint"
    SESSION_ROTATED = "session_rotated"
    ARTIFACT_SAVED = "artifact_saved"
    INSTRUCTION_ENQUEUED = "instruction_enqueued"
    INSTRUCTION_MERGED = "instruction_merged"
    AGENT_SESSION_UPDATED = "agent_session_updated"
    # ── Revision #2 ──
    STEP_STARTED = "step_started"
    STEP_FINISHED = "step_finished"
    STEP_SKIPPED = "step_skipped"
    STEP_RETRIED = "step_retried"
    WORKFLOW_PAUSED = "workflow_paused"
    DECISION_PROPOSED = "decision_proposed"
    DECISION_ACCEPTED = "decision_accepted"
    SPEC_CHANGE_REQUIRED = "spec_change_required"
    POLICY_DENIED = "policy_denied"
    # ── A2: event types required by documented governance flows (§7B.3/§7B.4/§7C.4) ──
    DECISION_REJECTED = "decision_rejected"
    SPEC_CHANGE_REQUESTED = "spec_change_requested"
    POLICY_OVERRIDDEN = "policy_overridden"
