"""Unit tests cho ports.py (P2-008 phần 1 + P2-009 phần 2).

Phủ: structural runtime protocol check; async-for consumption; capability
collection bất biến (frozenset); require pass/fail + message tất định; DTO
round-trip; Literal validation; AST import purity (không import core, infra,
presentation, cli); persistence port (EventStore/StateRepository) — fake
in-memory impl thỏa Protocol, async-for read, coroutine methods, load→None.
"""

import ast
import inspect
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_loop import ports as ports_module
from agent_loop.domain.enums import AgentName, Capability, EventType
from agent_loop.domain.errors import DomainError
from agent_loop.domain.events import Event
from agent_loop.domain.models import Session, SessionSummary, WorkflowState
from agent_loop.ports import (
    AgentAdapter,
    AgentChunk,
    AgentRequest,
    EventStore,
    ProcessEvent,
    ProcessRunner,
    StateRepository,
    require,
)


class _FakeRunner:
    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        async def _gen() -> AsyncIterator[ProcessEvent]:
            yield ProcessEvent(kind="stdout", line="hi")
            yield ProcessEvent(kind="exit", exit_code=0)

        return _gen()


class _FakeAgent:
    def __init__(self, name: AgentName, caps: frozenset[Capability]) -> None:
        self._name = name
        self._caps = caps

    @property
    def name(self) -> AgentName:
        return self._name

    @property
    def capabilities(self) -> frozenset[Capability]:
        return self._caps

    def invoke(self, request: AgentRequest) -> AsyncIterator[AgentChunk]:
        async def _gen() -> AsyncIterator[AgentChunk]:
            yield AgentChunk(kind="delta", text="working")
            yield AgentChunk(kind="result", result={"ok": True})

        return _gen()


def _codex() -> _FakeAgent:
    return _FakeAgent(AgentName.CODEX, frozenset({Capability.PLAN, Capability.REVIEW}))


def _claude() -> _FakeAgent:
    return _FakeAgent(AgentName.CLAUDE, frozenset({Capability.IMPLEMENT, Capability.TEST}))


def test_structural_runtime_protocol_checks() -> None:
    assert isinstance(_FakeRunner(), ProcessRunner)
    assert isinstance(_codex(), AgentAdapter)

    class _Missing:
        pass

    assert not isinstance(_Missing(), ProcessRunner)
    assert not isinstance(_Missing(), AgentAdapter)


async def test_async_for_consumption_runner() -> None:
    events = [e async for e in _FakeRunner().spawn(["echo", "hi"], cwd=Path("."))]
    assert [e.kind for e in events] == ["stdout", "exit"]
    assert events[-1].exit_code == 0


async def test_async_for_consumption_agent() -> None:
    req = AgentRequest(role=Capability.PLAN, prompt="p", working_dir=Path("."))
    chunks = [c async for c in _codex().invoke(req)]
    assert [c.kind for c in chunks] == ["delta", "result"]
    assert chunks[-1].result == {"ok": True}


def test_capabilities_is_frozenset() -> None:
    assert isinstance(_codex().capabilities, frozenset)


def test_require_passes_when_capability_present() -> None:
    require(_codex(), Capability.REVIEW)
    require(_claude(), Capability.IMPLEMENT)


def test_require_raises_when_capability_absent() -> None:
    with pytest.raises(DomainError):
        require(_claude(), Capability.REVIEW)  # Claude không REVIEW
    with pytest.raises(DomainError):
        require(_codex(), Capability.IMPLEMENT)  # Codex không IMPLEMENT


def test_require_error_message_deterministic() -> None:
    with pytest.raises(DomainError) as e1:
        require(_claude(), Capability.REVIEW)
    with pytest.raises(DomainError) as e2:
        require(_claude(), Capability.REVIEW)
    assert str(e1.value) == str(e2.value)
    assert "claude" in str(e1.value)
    assert "review" in str(e1.value)


def test_dto_round_trip() -> None:
    for m in (
        ProcessEvent(kind="stdout", line="x"),
        ProcessEvent(kind="exit", exit_code=1),
        AgentRequest(role=Capability.IMPLEMENT, prompt="do", working_dir=Path("/tmp/p")),
        AgentChunk(kind="result", result={"k": 1}),
    ):
        assert type(m).model_validate(m.model_dump()) == m


def test_dto_defaults() -> None:
    pe = ProcessEvent(kind="stdout")
    assert pe.line is None and pe.exit_code is None
    ar = AgentRequest(role=Capability.PLAN, prompt="p", working_dir=Path("."))
    assert ar.context_refs == []
    ac = AgentChunk(kind="delta")
    assert ac.text is None and ac.result is None


def test_literal_validation() -> None:
    with pytest.raises(ValidationError):
        ProcessEvent(kind="bogus")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        AgentChunk(kind="bogus")  # type: ignore[arg-type]


def test_import_purity() -> None:
    tree = ast.parse(inspect.getsource(ports_module))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    # P2-009: domain.models/events ĐƯỢC phép; core/infra/presentation/cli thì không.
    forbidden = ("core", "infra", "presentation", "cli")
    for name in imported:
        assert not any(f in name for f in forbidden), f"import bị cấm: {name}"


# ── P2-009: persistence ports ──


def _now() -> datetime:
    return datetime(2026, 7, 22, 12, 0, 0)


def _sample_event(seq: int = 1, sid: str = "s1") -> Event:
    return Event(seq=seq, session_id=sid, type=EventType.GOAL_SUBMITTED, timestamp=_now())


def _sample_session(sid: str = "s1") -> Session:
    return Session(
        id=sid,
        goal="g",
        project_dir=Path("/tmp/proj"),
        workflow_state=WorkflowState(workflow_name="default", workflow_version="1.0"),
        created_at=_now(),
        updated_at=_now(),
    )


class _FakeEventStore:
    def __init__(self) -> None:
        self._events: dict[str, list[Event]] = {}

    async def append(self, event: Event) -> None:
        self._events.setdefault(event.session_id, []).append(event)

    def read(self, session_id: str) -> AsyncIterator[Event]:
        async def _gen() -> AsyncIterator[Event]:
            for e in self._events.get(session_id, []):
                yield e

        return _gen()

    async def last_seq(self, session_id: str) -> int:
        events = self._events.get(session_id, [])
        return events[-1].seq if events else 0


class _FakeStateRepository:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    async def save(self, session: Session) -> None:
        self._sessions[session.id] = session

    async def load(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    async def list_sessions(self) -> list[SessionSummary]:
        return [
            SessionSummary(id=s.id, goal=s.goal, state=s.state, updated_at=s.updated_at)
            for s in self._sessions.values()
        ]


def test_persistence_structural_runtime_checks() -> None:
    assert isinstance(_FakeEventStore(), EventStore)
    assert isinstance(_FakeStateRepository(), StateRepository)

    class _Missing:
        pass

    assert not isinstance(_Missing(), EventStore)
    assert not isinstance(_Missing(), StateRepository)


async def test_event_store_append_and_read() -> None:
    store = _FakeEventStore()
    await store.append(_sample_event(1))
    await store.append(_sample_event(2))
    events = [e async for e in store.read("s1")]
    assert [e.seq for e in events] == [1, 2]
    assert await store.last_seq("s1") == 2


async def test_event_store_unknown_session() -> None:
    store = _FakeEventStore()
    assert [e async for e in store.read("nope")] == []
    assert await store.last_seq("nope") == 0


async def test_state_repository_save_load_list() -> None:
    repo = _FakeStateRepository()
    await repo.save(_sample_session("s1"))
    loaded = await repo.load("s1")
    assert loaded is not None and loaded.id == "s1"
    summaries = await repo.list_sessions()
    assert [s.id for s in summaries] == ["s1"]


async def test_state_repository_load_missing_returns_none() -> None:
    repo = _FakeStateRepository()
    assert await repo.load("missing") is None


def test_persistence_protocols_have_docstrings() -> None:
    assert (EventStore.__doc__ or "").strip()
    assert (StateRepository.__doc__ or "").strip()
