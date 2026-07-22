"""Unit tests cho domain/enums.py (P2-001).

Khẳng định membership ĐẦY ĐỦ + giá trị string CHÍNH XÁC của cả 11 StrEnum
(gồm hai giải quyết hợp đồng: PolicyAction superset §7C.2, EventType +3).
Mọi enum round-trip `Enum(value).value == value`.
"""

from enum import StrEnum

import pytest

from agent_loop.domain.enums import (
    AgentName,
    ArtifactKind,
    Capability,
    DecisionStatus,
    EventType,
    HealthStatus,
    PolicyAction,
    PolicyEffect,
    ReviewVerdict,
    State,
    StepStatus,
)

# name -> value, khớp DESIGN §5 (+ A1/A2 đã duyệt)
EXPECTED: dict[type[StrEnum], dict[str, str]] = {
    State: {
        "IDLE": "idle",
        "PLANNING": "planning",
        "IMPLEMENTING": "implementing",
        "CHECKING": "checking",
        "REVIEWING": "reviewing",
        "WAITING_FOR_USER": "waiting_for_user",
        "DONE": "done",
        "FAILED": "failed",
    },
    AgentName: {
        "CODEX": "codex",
        "CLAUDE": "claude",
    },
    Capability: {
        "PLAN": "plan",
        "SPLIT": "split",
        "REVIEW": "review",
        "IMPLEMENT": "implement",
        "TEST": "test",
    },
    ReviewVerdict: {
        "APPROVED": "approved",
        "CHANGES_REQUESTED": "changes_requested",
    },
    HealthStatus: {
        "OK": "ok",
        "DEGRADED": "degraded",
        "DEAD": "dead",
    },
    ArtifactKind: {
        "GOAL": "goal",
        "SPEC": "spec",
        "PLAN": "plan",
        "REVIEW": "review",
        "IMPL_REPORT": "impl_report",
        "HANDOFF": "handoff",
        "TEST_REPORT": "test_report",
        "DIFF": "diff",
        "DECISION_LOG": "decision_log",
    },
    StepStatus: {
        "PENDING": "pending",
        "RUNNING": "running",
        "DONE": "done",
        "FAILED": "failed",
        "SKIPPED": "skipped",
        "PAUSED": "paused",
    },
    DecisionStatus: {
        "PROPOSED": "proposed",
        "ACCEPTED": "accepted",
        "SUPERSEDED": "superseded",
        "REJECTED": "rejected",
    },
    PolicyAction: {
        "AGENT_INVOKE": "agent_invoke",
        "SHELL": "shell",
        "GIT_COMMIT": "git_commit",
        "GIT_PUSH": "git_push",
        "DELETE": "delete",
        "NETWORK": "network",
        "WRITE_FILE": "write_file",
    },
    PolicyEffect: {
        "ALLOW": "allow",
        "DENY": "deny",
    },
    EventType: {
        "GOAL_SUBMITTED": "goal_submitted",
        "STATE_CHANGED": "state_changed",
        "PLAN_PRODUCED": "plan_produced",
        "TASK_STARTED": "task_started",
        "IMPLEMENTATION_DONE": "implementation_done",
        "CHECKS_RAN": "checks_ran",
        "REVIEW_PRODUCED": "review_produced",
        "AGENT_OUTPUT": "agent_output",
        "USER_INPUT_REQUESTED": "user_input_requested",
        "USER_RESPONDED": "user_responded",
        "ERROR": "error",
        "CHECKPOINT": "checkpoint",
        "SESSION_ROTATED": "session_rotated",
        "ARTIFACT_SAVED": "artifact_saved",
        "INSTRUCTION_ENQUEUED": "instruction_enqueued",
        "INSTRUCTION_MERGED": "instruction_merged",
        "AGENT_SESSION_UPDATED": "agent_session_updated",
        "STEP_STARTED": "step_started",
        "STEP_FINISHED": "step_finished",
        "STEP_SKIPPED": "step_skipped",
        "STEP_RETRIED": "step_retried",
        "WORKFLOW_PAUSED": "workflow_paused",
        "DECISION_PROPOSED": "decision_proposed",
        "DECISION_ACCEPTED": "decision_accepted",
        "SPEC_CHANGE_REQUIRED": "spec_change_required",
        "POLICY_DENIED": "policy_denied",
        "DECISION_REJECTED": "decision_rejected",
        "SPEC_CHANGE_REQUESTED": "spec_change_requested",
        "POLICY_OVERRIDDEN": "policy_overridden",
    },
}


@pytest.mark.parametrize("enum_cls", list(EXPECTED))
def test_is_str_enum(enum_cls: type[StrEnum]) -> None:
    """Mọi enum là StrEnum (value là str, so sánh string được)."""
    assert issubclass(enum_cls, StrEnum)


@pytest.mark.parametrize("enum_cls", list(EXPECTED))
def test_exact_membership(enum_cls: type[StrEnum]) -> None:
    """Membership ĐẦY ĐỦ — không thừa, không thiếu member."""
    actual = {m.name: m.value for m in enum_cls}
    assert actual == EXPECTED[enum_cls]


@pytest.mark.parametrize("enum_cls", list(EXPECTED))
def test_value_roundtrip(enum_cls: type[StrEnum]) -> None:
    """AC3: round-trip Enum(value).value == value; và member == value (StrEnum)."""
    for member in enum_cls:
        assert enum_cls(member.value).value == member.value
        assert member == member.value


def test_member_counts() -> None:
    """Chốt số lượng member (bao gồm A1: PolicyAction=7, A2: EventType=29)."""
    assert len(State) == 8
    assert len(AgentName) == 2
    assert len(Capability) == 5
    assert len(ReviewVerdict) == 2
    assert len(HealthStatus) == 3
    assert len(ArtifactKind) == 9
    assert len(StepStatus) == 6
    assert len(DecisionStatus) == 4
    assert len(PolicyAction) == 7
    assert len(PolicyEffect) == 2
    assert len(EventType) == 29
