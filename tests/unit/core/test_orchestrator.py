"""Unit tests cho Orchestrator (P7-005C) — luồng offline deterministic.

Dùng FakeAdapter cho agent, fake ProcessRunner cho checks, và collaborator thật
(WorkflowEngine/ReviewLoop/PolicyEngine/EventBus/DecisionLog/PromptManager/
ArtifactManager/WorkspaceManager/HumanInstructionQueue) + JsonlEventStore/
FileStateRepository trên tmp_path. Phủ: happy path→DONE; checks retry; review
retry; retry exhausted→WAITING_FOR_USER; SPEC_CHANGE_REQUIRED→WAITING_FOR_USER;
instruction enqueue+merge; persist-before-act ordering; fatal error→FAILED;
CancelledError propagate. POLICY_DENIED không test (unreachable ở Phase 7).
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
from agent_loop.domain.enums import AgentName, Capability, EventType, State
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
    return {
        "id": "r1",
        "iteration": 0,
        "verdict": verdict,
        "comments": [],
        "created_at": "2026-07-22T12:00:00+00:00",
    }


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
) -> Orchestrator:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    prompts = PromptManager(_PROMPTS)
    artifacts = ArtifactManager(ws, "sess1")
    engine = WorkflowEngine()
    defn = engine.load(_WORKFLOW, _AGENTS)
    return Orchestrator(
        workflow_engine=engine,
        workflow_def=defn,
        planning_service=PlanningService(prompts, artifacts),
        check_runner=ShellCheckRunner(_FakeRunner(exit_codes), PolicyEngine(PolicyConfig())),
        review_loop=ReviewLoop(max_review_iterations=max_review, max_check_retries=max_check),
        instruction_queue=HumanInstructionQueue(),
        policy=PolicyEngine(PolicyConfig()),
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
