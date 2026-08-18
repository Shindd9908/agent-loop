"""Unit tests cho Orchestrator (P7-005C) — luồng offline deterministic.

Dùng FakeAdapter cho agent, fake ProcessRunner cho checks, và collaborator thật
(WorkflowEngine/ReviewLoop/PolicyEngine/EventBus/DecisionLog/PromptManager/
ArtifactManager/WorkspaceManager/HumanInstructionQueue) + JsonlEventStore/
FileStateRepository trên tmp_path. Phủ: happy path→DONE; checks retry; review
retry; retry exhausted→WAITING_FOR_USER; SPEC_CHANGE_REQUIRED→WAITING_FOR_USER;
instruction enqueue+merge; persist-before-act ordering; fatal error→FAILED;
CancelledError propagate. POLICY_DENIED: P10-013 làm nó reachable (SHELL bị deny
trong CheckRunner) nên đã có test — xem mục 'policy denied'.
"""

from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import pytest

from agent_loop.core.artifact_manager import ArtifactManager
from agent_loop.core.check_runner import ShellCheckRunner
from agent_loop.core.config import CheckConfig
from agent_loop.core.decision_log import DecisionLog
from agent_loop.core.event_bus import EventBus
from agent_loop.core.instruction_queue import HumanInstructionQueue
from agent_loop.core.orchestrator import Orchestrator
from agent_loop.core.planning_service import PlanningService
from agent_loop.core.policy_engine import PolicyEngine
from agent_loop.core.prompt_manager import PromptManager
from agent_loop.core.review_loop import ReviewLoop
from agent_loop.core.workflow_engine import WorkflowEngine
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import (
    AgentName,
    Capability,
    EventType,
    PolicyAction,
    State,
)
from agent_loop.domain.errors import DomainError
from agent_loop.domain.events import Event
from agent_loop.domain.models import PolicyConfig, Session, WorkflowState
from agent_loop.infra.agents.fake_adapter import FakeAdapter
from agent_loop.infra.persistence.file_state_repo import FileStateRepository
from agent_loop.infra.persistence.jsonl_event_store import JsonlEventStore
from agent_loop.ports import AgentChunk, AgentRequest, ProcessEvent

_SHIPPED = Path(__file__).parents[3] / "src" / "agent_loop" / "templates"
_PROMPTS = _SHIPPED / "prompts"
_WORKFLOW = _SHIPPED / "workflow.yaml"

_AGENTS: dict[AgentName, set[Capability]] = {
    AgentName.CODEX: {Capability.PLAN, Capability.SPLIT, Capability.REVIEW},
    AgentName.CLAUDE: {Capability.IMPLEMENT, Capability.TEST},
}

_PLAN_RESULT: dict[str, object] = {
    "summary": "do it",
    "tasks": [{"id": "t1", "title": "T1", "detail": "d1"}],
}


def _review_result(verdict: str) -> dict[str, object]:
    """Payload agent CHỈ mang phần agent sở hữu (P10-008C): verdict + comments.

    `id`/`iteration`/`created_at` là metadata điều phối — parser tự lắp, agent
    không được bịa (xem review_parser).
    """
    return {"verdict": verdict, "comments": []}


def _codex(turns: Sequence[Sequence[AgentChunk]]) -> FakeAdapter:
    return FakeAdapter(
        turns,
        name=AgentName.CODEX,
        capabilities=frozenset({Capability.PLAN, Capability.SPLIT, Capability.REVIEW}),
    )


def _claude(turns: Sequence[Sequence[AgentChunk]]) -> FakeAdapter:
    return FakeAdapter(
        turns,
        name=AgentName.CLAUDE,
        capabilities=frozenset({Capability.IMPLEMENT, Capability.TEST}),
    )


class _FakeRunner:
    """ProcessRunner giả: mỗi spawn phát 1 stdout + 1 exit theo exit code kịch bản."""

    def __init__(self, exit_codes: Sequence[int]) -> None:
        self._codes = list(exit_codes)

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        code = self._codes.pop(0) if self._codes else 0
        return self._stream(code)

    async def _stream(self, code: int) -> AsyncIterator[ProcessEvent]:
        yield ProcessEvent(kind="stdout", line="out")
        yield ProcessEvent(kind="exit", exit_code=code)


class _CancelAdapter:
    """Adapter raise CancelledError khi invoke (để test propagation)."""

    name = AgentName.CODEX
    capabilities = frozenset({Capability.PLAN, Capability.SPLIT, Capability.REVIEW})

    async def invoke(self, request: AgentRequest) -> AsyncIterator[AgentChunk]:
        raise __import__("asyncio").CancelledError
        yield AgentChunk(kind="delta")  # pragma: no cover - unreachable


def _session(tmp_path: Path, *, auto_accept: bool = True) -> Session:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    return Session(
        id="sess1",
        goal="build a thing",
        project_dir=tmp_path,
        state=State.IDLE,
        workflow_state=WorkflowState(workflow_name="default", workflow_version="1.0"),
        config_snapshot={"limits": {"auto_accept_plan": auto_accept}},
        created_at=now,
        updated_at=now,
    )


def _build(
    tmp_path: Path,
    *,
    planner: FakeAdapter,
    implementer: FakeAdapter,
    reviewer: FakeAdapter | _CancelAdapter,
    exit_codes: Sequence[int] = (0,),
    max_review: int = 3,
    max_check: int = 2,
    policy_config: PolicyConfig | None = None,
) -> Orchestrator:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    prompts = PromptManager(_PROMPTS)
    artifacts = ArtifactManager(ws, "sess1")
    engine = WorkflowEngine()
    defn = engine.load(_WORKFLOW, _AGENTS)
    # Cùng MỘT PolicyConfig cho check_runner và orchestrator: policy thật, không stub.
    policy = PolicyEngine(policy_config if policy_config is not None else PolicyConfig())
    return Orchestrator(
        workflow_engine=engine,
        workflow_def=defn,
        planning_service=PlanningService(prompts, artifacts),
        check_runner=ShellCheckRunner(_FakeRunner(exit_codes), policy),
        review_loop=ReviewLoop(max_review_iterations=max_review, max_check_retries=max_check),
        instruction_queue=HumanInstructionQueue(),
        policy=policy,
        decision_log=DecisionLog(ws, "sess1"),
        prompts=prompts,
        artifacts=artifacts,
        workspace=ws,
        event_store=JsonlEventStore(ws),
        state_repo=FileStateRepository(ws),
        event_bus=EventBus(),
        planner=planner,
        implementer=implementer,
        reviewer=reviewer,  # type: ignore[arg-type]
        checks=[CheckConfig(name="lint", command=["true"], required=True)],
    )


async def _events(tmp_path: Path) -> list[Event]:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    store = JsonlEventStore(ws)
    return [e async for e in store.read("sess1")]


# ── happy path ─────────────────────────────────────────────────────────


async def test_happy_path_reaches_done(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([[AgentChunk(kind="delta", text="patch")]]),
        reviewer=_codex([[AgentChunk(kind="result", result=_review_result("approved"))]]),
        exit_codes=[0],
    )
    session = await orch.run(_session(tmp_path))
    assert session.state is State.DONE
    assert session.plan is not None
    assert len(session.reviews) == 1
    review = session.reviews[0]
    # Metadata điều phối do hệ thống lắp, KHÔNG lấy từ payload agent (P10-008C).
    assert len(review.id) == 32  # uuid4().hex
    assert review.iteration == 0  # = session.review_iteration lúc review
    assert review.created_at.tzinfo is not None
    assert review.reviewer is AgentName.CODEX  # default của model


async def test_persist_before_act_ordering(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([[AgentChunk(kind="delta", text="patch")]]),
        reviewer=_codex([[AgentChunk(kind="result", result=_review_result("approved"))]]),
        exit_codes=[0],
    )
    await orch.run(_session(tmp_path))
    events = await _events(tmp_path)
    types = [e.type for e in events]
    assert types == [
        EventType.GOAL_SUBMITTED,
        EventType.STATE_CHANGED,
        EventType.PLAN_PRODUCED,
        EventType.STATE_CHANGED,
        EventType.IMPLEMENTATION_DONE,
        EventType.STATE_CHANGED,
        EventType.CHECKS_RAN,
        EventType.STATE_CHANGED,
        EventType.REVIEW_PRODUCED,
        EventType.STATE_CHANGED,
    ]
    # seq monotonic starting at 1.
    assert [e.seq for e in events] == list(range(1, len(events) + 1))


async def test_plan_needs_approval_halts(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([]),
        reviewer=_codex([]),
    )
    session = await orch.run(_session(tmp_path, auto_accept=False))
    assert session.state is State.WAITING_FOR_USER
    assert session.plan is not None


# ── checks retry ─────────────────────────────────────────────────────────


async def test_checks_retry_then_pass(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude(
            [[AgentChunk(kind="delta", text="impl")], [AgentChunk(kind="delta", text="fix")]]
        ),
        reviewer=_codex([[AgentChunk(kind="result", result=_review_result("approved"))]]),
        exit_codes=[1, 0],
    )
    session = await orch.run(_session(tmp_path))
    assert session.state is State.DONE
    assert session.check_retries == 1


async def test_checks_retry_exhausted_waits(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude(
            [[AgentChunk(kind="delta", text="impl")], [AgentChunk(kind="delta", text="fix")]]
        ),
        reviewer=_codex([]),
        exit_codes=[1, 1],
        max_check=1,
    )
    session = await orch.run(_session(tmp_path))
    assert session.state is State.WAITING_FOR_USER
    assert session.check_retries == 1


# ── review retry ─────────────────────────────────────────────────────────


async def test_review_retry_then_approve(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude(
            [[AgentChunk(kind="delta", text="impl")], [AgentChunk(kind="delta", text="fix")]]
        ),
        reviewer=_codex(
            [
                [AgentChunk(kind="result", result=_review_result("changes_requested"))],
                [AgentChunk(kind="result", result=_review_result("approved"))],
            ]
        ),
        exit_codes=[0, 0],
        max_review=2,
    )
    session = await orch.run(_session(tmp_path))
    assert session.state is State.DONE
    assert session.review_iteration == 1
    assert len(session.reviews) == 2
    # iteration do caller cấp: Orchestrator đếm vòng, agent không biết số này.
    assert [r.iteration for r in session.reviews] == [0, 1]
    # id do parser sinh: hai review cùng payload vẫn khác id (agent gửi 0 id nào).
    assert session.reviews[0].id != session.reviews[1].id


async def test_review_retry_exhausted_waits(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude(
            [[AgentChunk(kind="delta", text="impl")], [AgentChunk(kind="delta", text="fix")]]
        ),
        reviewer=_codex(
            [
                [AgentChunk(kind="result", result=_review_result("changes_requested"))],
                [AgentChunk(kind="result", result=_review_result("changes_requested"))],
            ]
        ),
        exit_codes=[0, 0],
        max_review=1,
    )
    session = await orch.run(_session(tmp_path))
    assert session.state is State.WAITING_FOR_USER
    assert session.review_iteration == 1


# ── spec change ──────────────────────────────────────────────────────────


async def test_spec_change_required_halts(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude(
            [
                [
                    AgentChunk(
                        kind="result",
                        result={"type": "spec_change_required", "detail": "change API"},
                    )
                ]
            ]
        ),
        reviewer=_codex([]),
    )
    session = await orch.run(_session(tmp_path))
    assert session.state is State.WAITING_FOR_USER
    events = await _events(tmp_path)
    spec = [e for e in events if e.type is EventType.SPEC_CHANGE_REQUIRED]
    assert len(spec) == 1
    assert spec[0].payload == {"detail": "change API"}


# ── instruction enqueue + merge ──────────────────────────────────────────


async def test_instruction_enqueue_and_merge(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([[AgentChunk(kind="delta", text="impl")]]),
        reviewer=_codex([[AgentChunk(kind="result", result=_review_result("approved"))]]),
        exit_codes=[0],
    )
    session = _session(tmp_path)
    instr = await orch.enqueue_instruction(session, "please use dataclasses")
    assert session.pending_instructions == [instr]
    await orch.run(session)
    assert session.state is State.DONE
    assert session.pending_instructions == []
    assert instr.consumed_at is not None
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.INSTRUCTION_ENQUEUED in types
    assert EventType.INSTRUCTION_MERGED in types


async def test_enqueue_empty_text_raises(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([]),
        implementer=_claude([]),
        reviewer=_codex([]),
    )
    with pytest.raises(DomainError, match="Instruction text must not be empty"):
        await orch.enqueue_instruction(_session(tmp_path), "   ")


# ── fatal error + cancellation ───────────────────────────────────────────


async def test_fatal_error_transitions_to_failed(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([[AgentChunk(kind="error", text="boom")]]),
        reviewer=_codex([]),
    )
    session = await orch.run(_session(tmp_path))
    assert session.state is State.FAILED
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.ERROR in types


async def test_cancelled_error_propagates(tmp_path: Path) -> None:
    import asyncio

    orch = _build(
        tmp_path,
        planner=_CancelAdapter(),  # type: ignore[arg-type]
        implementer=_claude([]),
        reviewer=_codex([]),
    )
    with pytest.raises(asyncio.CancelledError):
        await orch.run(_session(tmp_path))


async def test_require_boundary_rejects_wrong_reviewer(tmp_path: Path) -> None:
    # Claude (no REVIEW cap) as reviewer → require() raises at review step.
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([[AgentChunk(kind="delta", text="impl")]]),
        reviewer=_claude([[AgentChunk(kind="delta", text="x")]]),
        exit_codes=[0],
    )
    session = await orch.run(_session(tmp_path))
    # require() raised inside review → fatal → FAILED (REVIEWING→FAILED legal).
    assert session.state is State.FAILED


# ── user actions ở WAITING_FOR_USER (P9-003B) ──────────────────────────────


def _waiting(tmp_path: Path) -> Session:
    """Session đang chờ user (WAITING_FOR_USER) — điểm vào của approve/continue_/abort."""
    session = _session(tmp_path)
    session.state = State.WAITING_FOR_USER
    return session


def _idle_orch(tmp_path: Path) -> Orchestrator:
    """Orchestrator với adapter rỗng: mọi invoke sẽ lỗi ⇒ chứng minh không gọi agent."""
    return _build(
        tmp_path,
        planner=_codex([]),
        implementer=_claude([]),
        reviewer=_codex([]),
    )


_NON_WAITING = (
    State.IDLE,
    State.PLANNING,
    State.IMPLEMENTING,
    State.CHECKING,
    State.REVIEWING,
    State.DONE,
    State.FAILED,
)


@pytest.mark.parametrize("state", _NON_WAITING)
async def test_approve_rejects_non_waiting_state(tmp_path: Path, state: State) -> None:
    session = _session(tmp_path)
    session.state = state
    with pytest.raises(DomainError, match="approve requires state waiting_for_user"):
        await _idle_orch(tmp_path).approve(session)


@pytest.mark.parametrize("state", _NON_WAITING)
async def test_continue_rejects_non_waiting_state(tmp_path: Path, state: State) -> None:
    session = _session(tmp_path)
    session.state = state
    with pytest.raises(DomainError, match="continue_ requires state waiting_for_user"):
        await _idle_orch(tmp_path).continue_(session)


@pytest.mark.parametrize("state", _NON_WAITING)
async def test_abort_rejects_non_waiting_state(tmp_path: Path, state: State) -> None:
    session = _session(tmp_path)
    session.state = state
    with pytest.raises(DomainError, match="abort requires state waiting_for_user"):
        await _idle_orch(tmp_path).abort(session)


async def test_reject_message_names_actual_state(tmp_path: Path) -> None:
    session = _session(tmp_path)
    session.state = State.DONE
    with pytest.raises(DomainError, match="got done"):
        await _idle_orch(tmp_path).approve(session)


async def test_reject_does_not_emit_or_save(tmp_path: Path) -> None:
    session = _session(tmp_path)  # IDLE
    with pytest.raises(DomainError):
        await _idle_orch(tmp_path).abort(session)
    assert await _events(tmp_path) == []
    assert session.state is State.IDLE


async def test_approve_transitions_to_implementing(tmp_path: Path) -> None:
    session = await _idle_orch(tmp_path).approve(_waiting(tmp_path))
    assert session.state is State.IMPLEMENTING


async def test_continue_transitions_to_implementing(tmp_path: Path) -> None:
    session = await _idle_orch(tmp_path).continue_(_waiting(tmp_path))
    assert session.state is State.IMPLEMENTING


async def test_abort_transitions_to_failed(tmp_path: Path) -> None:
    session = await _idle_orch(tmp_path).abort(_waiting(tmp_path))
    assert session.state is State.FAILED


async def test_approve_emits_user_responded_then_state_changed(tmp_path: Path) -> None:
    await _idle_orch(tmp_path).approve(_waiting(tmp_path))
    types = [e.type for e in await _events(tmp_path)]
    assert types == [EventType.USER_RESPONDED, EventType.STATE_CHANGED]


async def test_continue_emits_user_responded_then_state_changed(tmp_path: Path) -> None:
    await _idle_orch(tmp_path).continue_(_waiting(tmp_path))
    types = [e.type for e in await _events(tmp_path)]
    assert types == [EventType.USER_RESPONDED, EventType.STATE_CHANGED]


async def test_abort_emits_user_responded_error_then_state_changed(tmp_path: Path) -> None:
    # §6 hành động của user_abort là "emit ERROR(aborted)".
    await _idle_orch(tmp_path).abort(_waiting(tmp_path))
    types = [e.type for e in await _events(tmp_path)]
    assert types == [
        EventType.USER_RESPONDED,
        EventType.ERROR,
        EventType.STATE_CHANGED,
    ]


async def test_state_changed_payload_documents_src_dst(tmp_path: Path) -> None:
    await _idle_orch(tmp_path).approve(_waiting(tmp_path))
    changed = [e for e in await _events(tmp_path) if e.type is EventType.STATE_CHANGED]
    assert changed[0].payload == {
        "src": State.WAITING_FOR_USER.value,
        "dst": State.IMPLEMENTING.value,
    }


async def test_abort_state_changed_payload(tmp_path: Path) -> None:
    await _idle_orch(tmp_path).abort(_waiting(tmp_path))
    changed = [e for e in await _events(tmp_path) if e.type is EventType.STATE_CHANGED]
    assert changed[0].payload == {
        "src": State.WAITING_FOR_USER.value,
        "dst": State.FAILED.value,
    }


async def test_plan_produced_payload_carries_summary_and_tasks(tmp_path: Path) -> None:
    """P12-001: TUI chỉ có nguồn dữ liệu nếu event mang nội dung plan."""
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([]),
        reviewer=_codex([]),
    )
    await orch.run(_session(tmp_path, auto_accept=False))
    produced = [e for e in await _events(tmp_path) if e.type is EventType.PLAN_PRODUCED]
    assert produced[0].payload == {
        "summary": "do it",
        "tasks": [{"id": "t1", "title": "T1", "detail": "d1", "done": False}],
    }


async def test_checks_ran_payload_carries_results(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([[AgentChunk(kind="delta", text="patch")]]),
        reviewer=_codex([[AgentChunk(kind="result", result=_review_result("approved"))]]),
        exit_codes=[0],
    )
    await orch.run(_session(tmp_path))
    ran = [e for e in await _events(tmp_path) if e.type is EventType.CHECKS_RAN]
    results = ran[0].payload["results"]
    assert isinstance(results, list)
    assert results[0]["name"] == "lint"
    assert results[0]["passed"] is True
    # Dump ĐẦY ĐỦ CheckResult: read-model dựng lại model từ payload này.
    assert set(results[0]) == {
        "name",
        "command",
        "exit_code",
        "passed",
        "stdout_tail",
        "stderr_tail",
        "duration_s",
    }


async def test_review_produced_payload_carries_verdict_and_comments(tmp_path: Path) -> None:
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([[AgentChunk(kind="delta", text="patch")]]),
        reviewer=_codex(
            [
                [
                    AgentChunk(
                        kind="result",
                        result={
                            "verdict": "approved",
                            "comments": [
                                {"file": "a.py", "line": 1, "body": "ok", "severity": "info"}
                            ],
                        },
                    )
                ]
            ]
        ),
        exit_codes=[0],
    )
    await orch.run(_session(tmp_path))
    produced = [e for e in await _events(tmp_path) if e.type is EventType.REVIEW_PRODUCED]
    payload = produced[0].payload
    assert payload["verdict"] == "approved"
    assert payload["iteration"] == 0
    comments = payload["comments"]
    assert isinstance(comments, list)
    assert comments[0]["body"] == "ok"
    assert comments[0]["severity"] == "info"


async def test_user_responded_payload_is_empty(tmp_path: Path) -> None:
    # USER_RESPONDED chưa có payload contract → payload={} (Phase-7 ruling 1).
    await _idle_orch(tmp_path).approve(_waiting(tmp_path))
    responded = [e for e in await _events(tmp_path) if e.type is EventType.USER_RESPONDED]
    assert responded[0].payload == {}


async def test_user_responded_has_no_agent(tmp_path: Path) -> None:
    await _idle_orch(tmp_path).approve(_waiting(tmp_path))
    responded = [e for e in await _events(tmp_path) if e.type is EventType.USER_RESPONDED]
    assert responded[0].agent is None


async def test_events_persisted_before_session_saved(tmp_path: Path) -> None:
    """Snapshot trên đĩa mang state MỚI ⇒ save xảy ra sau append/publish."""
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    await _idle_orch(tmp_path).approve(_waiting(tmp_path))
    saved = await FileStateRepository(ws).load("sess1")
    assert saved is not None
    assert saved.state is State.IMPLEMENTING
    # Event log đã có STATE_CHANGED tương ứng.
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.STATE_CHANGED in types


async def test_abort_saves_failed_snapshot(tmp_path: Path) -> None:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    await _idle_orch(tmp_path).abort(_waiting(tmp_path))
    saved = await FileStateRepository(ws).load("sess1")
    assert saved is not None
    assert saved.state is State.FAILED


async def test_user_action_publishes_to_event_bus(tmp_path: Path) -> None:
    received: list[Event] = []

    async def sub(event: Event) -> None:
        received.append(event)

    orch = _idle_orch(tmp_path)
    orch._event_bus.subscribe(sub)
    await orch.approve(_waiting(tmp_path))
    assert [e.type for e in received] == [
        EventType.USER_RESPONDED,
        EventType.STATE_CHANGED,
    ]


async def test_seq_continues_from_existing_log(tmp_path: Path) -> None:
    orch = _idle_orch(tmp_path)
    session = _waiting(tmp_path)
    await orch.approve(session)
    session.state = State.WAITING_FOR_USER  # quay lại chờ user
    await orch.continue_(session)
    seqs = [e.seq for e in await _events(tmp_path)]
    assert seqs == [1, 2, 3, 4]


async def test_user_actions_do_not_invoke_agents(tmp_path: Path) -> None:
    """Adapter rỗng: nếu có invoke thì FakeAdapter sẽ lỗi ⇒ pass nghĩa là không gọi."""
    orch = _idle_orch(tmp_path)
    await orch.approve(_waiting(tmp_path))
    await orch.continue_(_waiting(tmp_path))
    await orch.abort(_waiting(tmp_path))
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.PLAN_PRODUCED not in types
    assert EventType.IMPLEMENTATION_DONE not in types
    assert EventType.REVIEW_PRODUCED not in types


async def test_user_actions_do_not_run_checks(tmp_path: Path) -> None:
    orch = _idle_orch(tmp_path)
    await orch.approve(_waiting(tmp_path))
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.CHECKS_RAN not in types


async def test_user_actions_do_not_touch_plan_or_reviews(tmp_path: Path) -> None:
    session = _waiting(tmp_path)
    await _idle_orch(tmp_path).approve(session)
    assert session.plan is None
    assert session.reviews == []
    assert session.last_checks == []


async def test_user_actions_do_not_advance_workflow_cursor(tmp_path: Path) -> None:
    session = _waiting(tmp_path)
    before = session.workflow_state.cursor
    await _idle_orch(tmp_path).approve(session)
    assert session.workflow_state.cursor == before


async def test_user_actions_do_not_consume_instructions(tmp_path: Path) -> None:
    orch = _idle_orch(tmp_path)
    session = _waiting(tmp_path)
    await orch.enqueue_instruction(session, "hãy thêm test")
    await orch.approve(session)
    assert len(session.pending_instructions) == 1
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.INSTRUCTION_MERGED not in types


async def test_abort_is_terminal_second_abort_rejected(tmp_path: Path) -> None:
    orch = _idle_orch(tmp_path)
    session = await orch.abort(_waiting(tmp_path))
    with pytest.raises(DomainError, match="got failed"):
        await orch.abort(session)


# ── policy denied (P10-013, DEF-3) ─────────────────────────────────────────
#
# Smoke P10-010 (DEF-3): `allow_shell: false` → `ShellCheckRunner.guard` raise
# `PolicyDenied`, exception chạy qua `except Exception` chung nên log CHỈ có
# `error{}` trần rồi FAILED. `EventType.POLICY_DENIED` và payload `{action,reason}`
# đã có sẵn trong hợp đồng freeze nhưng KHÔNG ai phát. Ruling 6 của P7-005C gọi nó
# "unreachable ở Phase 7" — đúng lúc đó, sai từ khi checks chạy lệnh thật.
#
# `PolicyDenied` là con của `DomainError` nên nhánh bắt riêng PHẢI đứng trước
# `except Exception`; các test dưới ghim cả thứ tự đó lẫn payload.

_DENY_SHELL = PolicyConfig(allow_shell=False)


def _deny_shell_orch(tmp_path: Path) -> Orchestrator:
    """Orchestrator chạy tới CHECKING rồi bị deny SHELL (không stub engine)."""
    return _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([[AgentChunk(kind="delta", text="impl")]]),
        reviewer=_codex([[AgentChunk(kind="result", result=_review_result("approved"))]]),
        policy_config=_DENY_SHELL,
    )


async def test_shell_denial_emits_policy_denied(tmp_path: Path) -> None:
    session = await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.POLICY_DENIED in types
    assert session.state is State.FAILED


async def test_policy_denied_payload_is_action_and_reason(tmp_path: Path) -> None:
    """Payload đúng hai khóa hợp đồng freeze, giá trị lấy từ chính exception."""
    await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    denied = [e for e in await _events(tmp_path) if e.type is EventType.POLICY_DENIED]
    assert len(denied) == 1
    assert denied[0].payload == {
        "action": PolicyAction.SHELL.value,
        "reason": "action 'shell' denied by policy",
    }


async def test_policy_denied_payload_keys_match_frozen_contract(tmp_path: Path) -> None:
    """Không thêm/bớt khóa: khớp `EXPECTED_PAYLOAD_KEYS[POLICY_DENIED]`."""
    from agent_loop.domain.events import EXPECTED_PAYLOAD_KEYS

    await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    denied = [e for e in await _events(tmp_path) if e.type is EventType.POLICY_DENIED]
    expected = EXPECTED_PAYLOAD_KEYS[EventType.POLICY_DENIED]
    assert tuple(sorted(denied[0].payload)) == tuple(sorted(expected))


async def test_policy_denied_precedes_error_and_state_changed(tmp_path: Path) -> None:
    """Thứ tự bắt buộc: POLICY_DENIED → ERROR → STATE_CHANGED(→failed)."""
    await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    events = await _events(tmp_path)
    denied_at = next(e.seq for e in events if e.type is EventType.POLICY_DENIED)
    error_at = next(e.seq for e in events if e.type is EventType.ERROR)
    failed_at = next(
        e.seq
        for e in events
        if e.type is EventType.STATE_CHANGED and e.payload.get("dst") == State.FAILED.value
    )
    assert denied_at < error_at < failed_at


async def test_policy_denied_tail_is_exactly_denied_error_state_changed(
    tmp_path: Path,
) -> None:
    """Ba event cuối đúng thứ tự, không chèn gì ở giữa."""
    await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    tail = [e.type for e in await _events(tmp_path)][-3:]
    assert tail == [EventType.POLICY_DENIED, EventType.ERROR, EventType.STATE_CHANGED]


async def test_policy_denied_final_state_is_failed(tmp_path: Path) -> None:
    session = await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    assert session.state is State.FAILED


async def test_policy_denied_does_not_route_to_waiting_for_user(tmp_path: Path) -> None:
    """Deny KHÔNG escalate cho user (giữ nguyên đường lỗi hiện tại)."""
    session = await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    assert session.state is not State.WAITING_FOR_USER
    types = [e.type for e in await _events(tmp_path)]
    # USER_INPUT_REQUESTED chỉ thuộc nhánh escalate — không được xuất hiện ở đây.
    assert EventType.USER_INPUT_REQUESTED not in types


async def test_policy_denied_persisted_snapshot_is_failed(tmp_path: Path) -> None:
    """Snapshot trên ĐĨA cũng FAILED (persist, không chỉ object in-memory)."""
    await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    reloaded = await FileStateRepository(ws).load("sess1")
    assert reloaded is not None
    assert reloaded.state is State.FAILED


async def test_one_denial_emits_exactly_one_policy_denied(tmp_path: Path) -> None:
    """Một PolicyDenied = đúng một event (không double-emit, không retry)."""
    await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    types = [e.type for e in await _events(tmp_path)]
    assert types.count(EventType.POLICY_DENIED) == 1
    assert types.count(EventType.ERROR) == 1


async def test_policy_denied_seq_strictly_increasing(tmp_path: Path) -> None:
    """seq vẫn tăng đơn điệu 1..n sau khi chèn event mới."""
    await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    seqs = [e.seq for e in await _events(tmp_path)]
    assert seqs == sorted(seqs)
    assert len(seqs) == len(set(seqs))
    assert seqs == list(range(1, len(seqs) + 1))


async def test_policy_denied_events_carry_session_id(tmp_path: Path) -> None:
    await _deny_shell_orch(tmp_path).run(_session(tmp_path))
    denied = [e for e in await _events(tmp_path) if e.type is EventType.POLICY_DENIED]
    assert denied[0].session_id == "sess1"


async def test_policy_denied_reaches_event_bus(tmp_path: Path) -> None:
    """append → publish giữ nguyên: subscriber thấy POLICY_DENIED."""
    orch = _deny_shell_orch(tmp_path)
    seen: list[Event] = []

    async def spy(event: Event) -> None:
        seen.append(event)

    orch._event_bus.subscribe(spy)
    await orch.run(_session(tmp_path))
    assert [e.type for e in seen if e.type is EventType.POLICY_DENIED]


async def test_generic_exception_emits_no_policy_denied(tmp_path: Path) -> None:
    """Lỗi thường vẫn đi đường cũ: ERROR, KHÔNG có POLICY_DENIED."""
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([[AgentChunk(kind="error", text="boom")]]),
        reviewer=_codex([]),
    )
    session = await orch.run(_session(tmp_path))
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.POLICY_DENIED not in types
    assert EventType.ERROR in types
    assert session.state is State.FAILED


async def test_domain_error_emits_no_policy_denied(tmp_path: Path) -> None:
    """`PolicyDenied` là con của `DomainError` — nhưng DomainError thường thì không."""
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result={"bad": "payload"})]]),
        implementer=_claude([]),
        reviewer=_codex([]),
    )
    session = await orch.run(_session(tmp_path))
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.POLICY_DENIED not in types
    assert session.state is State.FAILED


async def test_cancelled_error_emits_no_policy_denied(tmp_path: Path) -> None:
    """CancelledError propagate nguyên trạng: không event nào bị thêm."""
    import asyncio

    orch = _build(
        tmp_path,
        planner=_CancelAdapter(),  # type: ignore[arg-type]
        implementer=_claude([]),
        reviewer=_codex([]),
    )
    with pytest.raises(asyncio.CancelledError):
        await orch.run(_session(tmp_path))
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.POLICY_DENIED not in types
    assert EventType.ERROR not in types


async def test_happy_path_emits_no_policy_denied(tmp_path: Path) -> None:
    """Không hồi quy: run thành công vẫn sạch (allow_shell mặc định true)."""
    orch = _build(
        tmp_path,
        planner=_codex([[AgentChunk(kind="result", result=dict(_PLAN_RESULT))]]),
        implementer=_claude([[AgentChunk(kind="delta", text="impl")]]),
        reviewer=_codex([[AgentChunk(kind="result", result=_review_result("approved"))]]),
    )
    session = await orch.run(_session(tmp_path))
    assert session.state is State.DONE
    types = [e.type for e in await _events(tmp_path)]
    assert EventType.POLICY_DENIED not in types
