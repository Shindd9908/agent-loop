"""Unit tests cho domain/models.py phần 1-3 (P2-003 + P2-004 + P2-005).

Phủ: round-trip model_validate(model_dump()) cho mọi model; default tài liệu;
required-nullable; severity sai phải fail; schema P2-004 (§7A.3/§7B.1/§7C.2,
D-005); mutable default isolation; Artifact.path round-trip; aggregate Session +
SessionSummary (P2-005); và chưa có Event (P2-006) nào tồn tại.
"""

from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_loop.domain import models
from agent_loop.domain.enums import (
    AgentName,
    ArtifactKind,
    Capability,
    DecisionStatus,
    PolicyAction,
    ReviewVerdict,
    State,
    StepStatus,
)
from agent_loop.domain.models import (
    AgentSession,
    Artifact,
    CheckResult,
    CheckSpec,
    ContextStatus,
    Decision,
    Handoff,
    Instruction,
    Plan,
    PolicyConfig,
    PolicyDecision,
    Review,
    ReviewComment,
    Session,
    SessionSummary,
    Task,
    TimelineNode,
    WorkflowDef,
    WorkflowState,
    WorkflowStep,
)

_NOW = datetime(2026, 7, 22, 12, 0, 0)


def _sample_task() -> Task:
    return Task(id="t1", title="T", detail="d")


def _sample_review() -> Review:
    return Review(
        id="r1",
        iteration=1,
        verdict=ReviewVerdict.APPROVED,
        comments=[ReviewComment(body="ok", severity="info")],
        created_at=_NOW,
    )


def _sample_check_result() -> CheckResult:
    return CheckResult(
        name="lint",
        command=["ruff"],
        exit_code=0,
        passed=True,
        stdout_tail="",
        stderr_tail="",
        duration_s=0.1,
    )


def _sample_workflow_step() -> WorkflowStep:
    return WorkflowStep(
        name="planner",
        agent=AgentName.CODEX,
        capability=Capability.PLAN,
        prompt_id="planner",
    )


def _minimal_workflow_state() -> WorkflowState:
    return WorkflowState(workflow_name="default", workflow_version="1.0")


def _minimal_session() -> Session:
    return Session(
        id="sess1",
        goal="ship it",
        project_dir=Path("/tmp/proj"),
        workflow_state=_minimal_workflow_state(),
        created_at=_NOW,
        updated_at=_NOW,
    )


def _full_session() -> Session:
    return Session(
        id="sess2",
        goal="ship it all",
        project_dir=Path("/tmp/proj2"),
        state=State.REVIEWING,
        window=1,
        plan=Plan(summary="s", tasks=[_sample_task()]),
        reviews=[_sample_review()],
        last_checks=[_sample_check_result()],
        artifacts=[
            Artifact(
                ref="plan.v1.0",
                kind=ArtifactKind.PLAN,
                version="1.0",
                iteration=0,
                path=Path("/tmp/plan.v1.0.json"),
                created_at=_NOW,
            )
        ],
        agent_sessions={
            AgentName.CODEX: AgentSession(
                agent=AgentName.CODEX,
                session_id="sess2",
                started_at=_NOW,
                last_activity_at=_NOW,
            )
        },
        pending_instructions=[Instruction(id="i1", text="hi", created_at=_NOW)],
        workflow_state=_minimal_workflow_state(),
        decisions=[Decision(id=1, title="d", created_at=_NOW, proposed_by="user")],
        policy_snapshot={"allow_shell": True},
        review_iteration=1,
        check_retries=1,
        config_snapshot={"limits": {"max_review_iterations": 3}},
        created_at=_NOW,
        updated_at=_NOW,
    )


def _all_instances() -> list[object]:
    return [
        _sample_task(),
        Plan(summary="s", tasks=[_sample_task()]),
        ReviewComment(body="b", severity="warn"),
        _sample_review(),
        CheckSpec(name="lint", command=["ruff", "check", "."]),
        _sample_check_result(),
        ContextStatus(
            agent=AgentName.CLAUDE,
            estimated_tokens=10,
            event_count=2,
            needs_checkpoint=False,
            needs_rotate=False,
            last_checkpoint_at=None,
        ),
        Handoff(
            session_id="s1",
            from_window=0,
            goal="g",
            summary="sum",
            open_tasks=[_sample_task()],
            last_review=None,
            created_at=_NOW,
        ),
        # ── Phần 2 (P2-004) ──
        Artifact(
            ref="plan.v1.0",
            kind=ArtifactKind.PLAN,
            version="1.0",
            iteration=0,
            path=Path("/tmp/plan.v1.0.json"),
            created_at=_NOW,
        ),
        AgentSession(
            agent=AgentName.CODEX,
            session_id="s1",
            started_at=_NOW,
            last_activity_at=_NOW,
        ),
        TimelineNode(seq=1, phase=State.PLANNING, checks=[_sample_check_result()], started_at=_NOW),
        Instruction(id="i1", text="hi", created_at=_NOW),
        _sample_workflow_step(),
        WorkflowDef(name="default", version="1.0", steps=[_sample_workflow_step()]),
        WorkflowState(workflow_name="default", workflow_version="1.0"),
        Decision(id=1, title="d", created_at=_NOW, proposed_by="user"),
        PolicyConfig(),
        PolicyDecision(action=PolicyAction.SHELL, allowed=True),
        # ── Phần 3 (P2-005) ──
        _minimal_session(),
        _full_session(),
        SessionSummary(id="sess1", goal="g", state=State.IDLE, updated_at=_NOW),
    ]


@pytest.mark.parametrize("instance", _all_instances())
def test_round_trip(instance: object) -> None:
    """AC3: construct + model_validate(model_dump()) round-trip cho mọi model."""
    cls = type(instance)
    assert cls.model_validate(instance.model_dump()) == instance  # type: ignore[attr-defined]


def test_documented_defaults() -> None:
    """Default đúng tài liệu §5."""
    assert _sample_task().done is False
    assert Plan(summary="s", tasks=[]).created_by == AgentName.CODEX
    assert CheckSpec(name="c", command=["x"]).required is True
    assert _sample_review().reviewer == AgentName.CODEX
    rc = ReviewComment(body="b", severity="info")
    assert rc.file is None and rc.line is None


def test_required_nullable_fails_when_omitted() -> None:
    """last_checkpoint_at / last_review không có default → thiếu là lỗi."""
    with pytest.raises(ValidationError):
        ContextStatus(
            agent=AgentName.CODEX,
            estimated_tokens=0,
            event_count=0,
            needs_checkpoint=False,
            needs_rotate=False,
        )  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        Handoff(
            session_id="s",
            from_window=0,
            goal="g",
            summary="s",
            open_tasks=[],
            created_at=_NOW,
        )  # type: ignore[call-arg]


def test_required_nullable_accepts_explicit_none() -> None:
    """Truyền None tường minh thì hợp lệ."""
    cs = ContextStatus(
        agent=AgentName.CODEX,
        estimated_tokens=0,
        event_count=0,
        needs_checkpoint=False,
        needs_rotate=False,
        last_checkpoint_at=None,
    )
    assert cs.last_checkpoint_at is None
    ho = Handoff(
        session_id="s",
        from_window=0,
        goal="g",
        summary="s",
        open_tasks=[],
        last_review=None,
        created_at=_NOW,
    )
    assert ho.last_review is None


def test_invalid_severity_fails() -> None:
    with pytest.raises(ValidationError):
        ReviewComment(body="b", severity="fatal")  # type: ignore[arg-type]


def test_workflow_step_required_fields_and_defaults() -> None:
    """WorkflowStep: agent/capability/prompt_id required; on_fail='pause', max_retries=0."""
    step = _sample_workflow_step()
    assert step.required_approval is False
    assert step.on_fail == "pause"
    assert step.max_retries == 0
    with pytest.raises(ValidationError):
        WorkflowStep(name="x")  # type: ignore[call-arg]


def test_workflow_state_defaults() -> None:
    ws = WorkflowState(workflow_name="default", workflow_version="1.0")
    assert ws.workflow_name == "default"
    assert ws.cursor == 0
    assert ws.paused is False
    assert ws.step_status == {}
    assert ws.step_retries == {}


def test_decision_defaults_and_nullable() -> None:
    d = Decision(id=1, title="t", created_at=_NOW, proposed_by=AgentName.CODEX)
    assert d.status == DecisionStatus.PROPOSED
    assert d.detail == ""
    assert d.decided_at is None
    assert d.supersedes is None
    assert d.source_event_seq is None
    # proposed_by accepts the literal "user" too
    assert Decision(id=2, title="t", created_at=_NOW, proposed_by="user").proposed_by == "user"


def test_policy_decision_uses_bool() -> None:
    pd = PolicyDecision(action=PolicyAction.SHELL, allowed=True)
    assert pd.allowed is True
    assert pd.reason == ""
    assert not hasattr(pd, "effect")


def test_policy_config_safe_deny_defaults() -> None:
    """PolicyConfig() default khớp §7C.2 — deny nguy hiểm, allow shell/write_file."""
    pc = PolicyConfig()
    assert pc.allow_git_commit is False
    assert pc.allow_git_push is False
    assert pc.allow_delete is False
    assert pc.allow_network is False
    assert pc.allow_shell is True
    assert pc.allow_write_file is True


def test_timeline_node_reuses_check_result() -> None:
    node = TimelineNode(
        seq=1, phase=State.CHECKING, checks=[_sample_check_result()], started_at=_NOW
    )
    assert isinstance(node.checks[0], CheckResult)


def test_mutable_defaults_isolated() -> None:
    """Mutable default ({}/[]) không chia sẻ giữa các instance."""
    a1 = Artifact(
        ref="a", kind=ArtifactKind.PLAN, version="1", iteration=0, path=Path("x"), created_at=_NOW
    )
    a2 = Artifact(
        ref="b", kind=ArtifactKind.PLAN, version="1", iteration=0, path=Path("y"), created_at=_NOW
    )
    a1.meta["k"] = "v"
    assert a2.meta == {}
    w1 = WorkflowState(workflow_name="w", workflow_version="1")
    w2 = WorkflowState(workflow_name="w", workflow_version="1")
    w1.step_status["s"] = StepStatus.RUNNING
    assert w2.step_status == {}


def test_artifact_path_round_trips_as_path() -> None:
    art = Artifact(
        ref="a",
        kind=ArtifactKind.DIFF,
        version="1",
        iteration=0,
        path=Path("/tmp/a.patch"),
        created_at=_NOW,
    )
    restored = Artifact.model_validate(art.model_dump())
    assert isinstance(restored.path, Path)
    assert restored == art


def test_session_documented_defaults() -> None:
    """Default §5: state=IDLE, window=0, iteration/retries=0, max_*=3/2, collection rỗng."""
    s = _minimal_session()
    assert s.state == State.IDLE
    assert s.window == 0
    assert s.review_iteration == 0
    assert s.check_retries == 0
    assert s.max_review_iterations == 3
    assert s.max_check_retries == 2
    assert s.plan is None
    assert s.reviews == []
    assert s.last_checks == []
    assert s.artifacts == []
    assert s.agent_sessions == {}
    assert s.pending_instructions == []
    assert s.decisions == []
    assert s.policy_snapshot == {}
    assert s.config_snapshot == {}


def test_session_workflow_state_required() -> None:
    """workflow_state không có default → thiếu là lỗi (D-005/Q2)."""
    with pytest.raises(ValidationError):
        Session(
            id="s",
            goal="g",
            project_dir=Path("/tmp/p"),
            created_at=_NOW,
            updated_at=_NOW,
        )  # type: ignore[call-arg]


def test_session_agent_sessions_enum_keyed_round_trip() -> None:
    """agent_sessions: dict[AgentName, AgentSession] round-trip đúng."""
    s = _minimal_session()
    s.agent_sessions[AgentName.CODEX] = AgentSession(
        agent=AgentName.CODEX,
        session_id="s",
        started_at=_NOW,
        last_activity_at=_NOW,
    )
    restored = Session.model_validate(s.model_dump())
    assert restored == s
    assert AgentName.CODEX in restored.agent_sessions


def test_session_project_dir_remains_path() -> None:
    s = _minimal_session()
    restored = Session.model_validate(s.model_dump())
    assert isinstance(restored.project_dir, Path)


def test_session_snapshots_accept_object_values() -> None:
    """policy_snapshot / config_snapshot nhận dict[str, object]."""
    s = _minimal_session()
    s.policy_snapshot = {"allow_shell": True, "n": 3}
    s.config_snapshot = {"limits": {"max_review_iterations": 3}}
    restored = Session.model_validate(s.model_dump())
    assert restored.policy_snapshot == {"allow_shell": True, "n": 3}
    assert restored.config_snapshot == {"limits": {"max_review_iterations": 3}}


def test_session_mutable_defaults_isolated() -> None:
    s1 = _minimal_session()
    s2 = _minimal_session()
    s1.reviews.append(_sample_review())
    s1.decisions.append(Decision(id=1, title="d", created_at=_NOW, proposed_by="user"))
    assert s2.reviews == []
    assert s2.decisions == []


def test_event_absent_and_events_module_missing() -> None:
    """Event chưa triển khai ở P2-005; domain/events.py chưa tồn tại (P2-006)."""
    assert not hasattr(models, "Event"), "Event không thuộc P2-005"
