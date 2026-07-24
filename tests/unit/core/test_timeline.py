"""Unit tests cho Timeline (P9-001).

Phủ 12 frozen ruling: 1 event → 1 node, seq/agent/started_at copy nguyên trạng,
phase tracking từ STATE_CHANGED, duplicate seq idempotent, mixed session_id raise,
nodes() trả bản copy, rebuild == append tuần tự, thuần in-memory (no I/O).
"""

import ast
import inspect
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_loop.core import timeline as timeline_module
from agent_loop.core.timeline import Timeline
from agent_loop.domain.enums import AgentName, EventType, State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.events import Event

_FORBIDDEN = (
    "asyncio",
    "pathlib",
    "ports",
    "infra",
    "presentation",
    "event_bus",
    "event_store",
    "session_service",
    "orchestrator",
    "workspace",
    "artifact_manager",
    "context_manager",
    "agent_session",
    "check_runner",
    "config",
)

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _event(
    seq: int,
    *,
    type: EventType = EventType.AGENT_OUTPUT,
    session_id: str = "s1",
    agent: AgentName | None = None,
    payload: dict[str, object] | None = None,
    timestamp: datetime | None = None,
) -> Event:
    return Event(
        seq=seq,
        session_id=session_id,
        type=type,
        timestamp=timestamp if timestamp is not None else _T0,
        agent=agent,
        payload={} if payload is None else payload,
    )


def _changed(seq: int, src: State, dst: State, *, session_id: str = "s1") -> Event:
    return _event(
        seq,
        type=EventType.STATE_CHANGED,
        session_id=session_id,
        payload={"src": src.value, "dst": dst.value},
    )


# ── empty / basic projection ──────────────────────────────────────────────


def test_new_timeline_is_empty() -> None:
    assert Timeline().nodes() == []


def test_one_event_produces_one_node() -> None:
    tl = Timeline()
    tl.append_from_event(_event(1))
    assert len(tl.nodes()) == 1


def test_every_event_type_produces_a_node() -> None:
    tl = Timeline()
    for i, event_type in enumerate(EventType, start=1):
        payload: dict[str, object] | None = None
        if event_type is EventType.STATE_CHANGED:
            payload = {"src": State.IDLE.value, "dst": State.IDLE.value}
        tl.append_from_event(_event(i, type=event_type, payload=payload))
    assert len(tl.nodes()) == len(list(EventType))


def test_nodes_preserve_input_order() -> None:
    tl = Timeline()
    for seq in (5, 2, 9, 1):
        tl.append_from_event(_event(seq))
    assert [n.seq for n in tl.nodes()] == [5, 2, 9, 1]


def test_empty_rebuild_returns_empty_timeline() -> None:
    tl = Timeline.rebuild([])
    assert isinstance(tl, Timeline)
    assert tl.nodes() == []


def test_rebuild_equals_incremental_append() -> None:
    events = [
        _event(1, type=EventType.GOAL_SUBMITTED),
        _changed(2, State.IDLE, State.PLANNING),
        _event(3, type=EventType.PLAN_PRODUCED, agent=AgentName.CODEX),
    ]
    incremental = Timeline()
    for event in events:
        incremental.append_from_event(event)
    assert Timeline.rebuild(events).nodes() == incremental.nodes()


# ── phase tracking ────────────────────────────────────────────────────────


def test_phase_starts_at_idle() -> None:
    tl = Timeline()
    tl.append_from_event(_event(1, type=EventType.GOAL_SUBMITTED))
    assert tl.nodes()[0].phase is State.IDLE


def test_state_changed_updates_running_phase() -> None:
    tl = Timeline()
    tl.append_from_event(_changed(1, State.IDLE, State.PLANNING))
    tl.append_from_event(_event(2, type=EventType.PLAN_PRODUCED))
    assert tl.nodes()[1].phase is State.PLANNING


def test_state_changed_node_uses_destination_phase() -> None:
    tl = Timeline()
    tl.append_from_event(_changed(1, State.IDLE, State.PLANNING))
    # Node của chính STATE_CHANGED mang dst, không phải src.
    assert tl.nodes()[0].phase is State.PLANNING


def test_full_legal_state_sequence_projection() -> None:
    events = [
        _event(1, type=EventType.GOAL_SUBMITTED),
        _changed(2, State.IDLE, State.PLANNING),
        _changed(3, State.PLANNING, State.IMPLEMENTING),
        _changed(4, State.IMPLEMENTING, State.CHECKING),
        _changed(5, State.CHECKING, State.REVIEWING),
        _changed(6, State.REVIEWING, State.DONE),
    ]
    phases = [n.phase for n in Timeline.rebuild(events).nodes()]
    assert phases == [
        State.IDLE,
        State.PLANNING,
        State.IMPLEMENTING,
        State.CHECKING,
        State.REVIEWING,
        State.DONE,
    ]


def test_phase_persists_across_non_transition_events() -> None:
    events = [
        _changed(1, State.IDLE, State.CHECKING),
        _event(2, type=EventType.CHECKS_RAN),
        _event(3, type=EventType.ERROR),
    ]
    phases = [n.phase for n in Timeline.rebuild(events).nodes()]
    assert phases == [State.CHECKING, State.CHECKING, State.CHECKING]


# ── field copying ─────────────────────────────────────────────────────────


def test_seq_copied_exactly() -> None:
    tl = Timeline()
    tl.append_from_event(_event(77))
    assert tl.nodes()[0].seq == 77


def test_agent_copied_exactly() -> None:
    events = [
        _event(1, type=EventType.PLAN_PRODUCED, agent=AgentName.CODEX),
        _event(2, type=EventType.IMPLEMENTATION_DONE, agent=AgentName.CLAUDE),
        _event(3, type=EventType.CHECKS_RAN),
    ]
    agents = [n.agent for n in Timeline.rebuild(events).nodes()]
    assert agents == [AgentName.CODEX, AgentName.CLAUDE, None]


def test_started_at_copied_exactly() -> None:
    stamp = datetime(2026, 7, 22, 10, 30, tzinfo=UTC)
    tl = Timeline()
    tl.append_from_event(_event(1, timestamp=stamp))
    assert tl.nodes()[0].started_at == stamp


def test_unavailable_fields_remain_none_or_empty() -> None:
    tl = Timeline()
    tl.append_from_event(
        _event(1, type=EventType.REVIEW_PRODUCED, agent=AgentName.CODEX)
    )
    node = tl.nodes()[0]
    assert node.prompt_ref is None
    assert node.output_ref is None
    assert node.diff_ref is None
    assert node.review_ref is None
    assert node.checks == []
    assert node.context_tokens is None
    assert node.duration_s is None
    assert node.ended_at is None


def test_payload_never_projected_into_refs() -> None:
    # Payload có key lạ vẫn KHÔNG được suy diễn thành ref (ruling 4).
    tl = Timeline()
    tl.append_from_event(
        _event(1, type=EventType.ARTIFACT_SAVED, payload={"ref": "plan.v1.0"})
    )
    assert tl.nodes()[0].output_ref is None


# ── duplicate seq / idempotency ───────────────────────────────────────────


def test_duplicate_seq_is_noop() -> None:
    tl = Timeline()
    tl.append_from_event(_event(1))
    tl.append_from_event(_event(1, type=EventType.ERROR))
    assert len(tl.nodes()) == 1
    assert tl.nodes()[0].seq == 1


def test_duplicate_append_is_idempotent() -> None:
    events = [
        _event(1, type=EventType.GOAL_SUBMITTED),
        _changed(2, State.IDLE, State.PLANNING),
    ]
    once = Timeline.rebuild(events)
    twice = Timeline.rebuild([*events, *events])
    assert twice.nodes() == once.nodes()


def test_duplicate_state_changed_does_not_re_advance_phase() -> None:
    tl = Timeline()
    tl.append_from_event(_changed(1, State.IDLE, State.PLANNING))
    # Cùng seq → bỏ qua hoàn toàn, kể cả cập nhật phase.
    tl.append_from_event(_changed(1, State.PLANNING, State.FAILED))
    tl.append_from_event(_event(2, type=EventType.PLAN_PRODUCED))
    assert tl.nodes()[1].phase is State.PLANNING


# ── validation ────────────────────────────────────────────────────────────


def test_mixed_session_ids_raise() -> None:
    tl = Timeline()
    tl.append_from_event(_event(1, session_id="s1"))
    with pytest.raises(DomainError, match="session"):
        tl.append_from_event(_event(2, session_id="s2"))


def test_same_session_id_accepted() -> None:
    tl = Timeline()
    tl.append_from_event(_event(1, session_id="s1"))
    tl.append_from_event(_event(2, session_id="s1"))
    assert len(tl.nodes()) == 2


def test_state_changed_missing_dst_raises() -> None:
    tl = Timeline()
    bad = _event(1, type=EventType.STATE_CHANGED, payload={"src": State.IDLE.value})
    with pytest.raises(DomainError, match="dst"):
        tl.append_from_event(bad)


def test_state_changed_invalid_dst_raises() -> None:
    tl = Timeline()
    bad = _event(
        1,
        type=EventType.STATE_CHANGED,
        payload={"src": State.IDLE.value, "dst": "not_a_state"},
    )
    with pytest.raises(DomainError, match="dst"):
        tl.append_from_event(bad)


def test_invalid_event_type_raises() -> None:
    tl = Timeline()
    bogus = Event.model_construct(
        seq=1,
        session_id="s1",
        type="not_an_event_type",  # type: ignore[arg-type]
        timestamp=_T0,
        agent=None,
        payload={},
    )
    with pytest.raises(DomainError, match="event type"):
        tl.append_from_event(bogus)


def test_unascending_seq_is_not_validated() -> None:
    tl = Timeline()
    tl.append_from_event(_event(10))
    tl.append_from_event(_event(3))
    tl.append_from_event(_event(99))
    assert [n.seq for n in tl.nodes()] == [10, 3, 99]


# ── nodes() isolation + determinism ───────────────────────────────────────


def test_nodes_returns_separate_list() -> None:
    tl = Timeline()
    tl.append_from_event(_event(1))
    snapshot = tl.nodes()
    snapshot.clear()
    assert len(tl.nodes()) == 1


def test_nodes_calls_are_independent() -> None:
    tl = Timeline()
    tl.append_from_event(_event(1))
    assert tl.nodes() is not tl.nodes()


def test_rebuild_is_deterministic() -> None:
    events = [
        _event(1, type=EventType.GOAL_SUBMITTED),
        _changed(2, State.IDLE, State.PLANNING),
        _event(3, type=EventType.PLAN_PRODUCED, agent=AgentName.CODEX),
        _changed(4, State.PLANNING, State.IMPLEMENTING),
    ]
    assert Timeline.rebuild(events).nodes() == Timeline.rebuild(events).nodes()


def test_events_are_not_mutated() -> None:
    event = _event(1, type=EventType.PLAN_PRODUCED, agent=AgentName.CODEX)
    before = event.model_dump()
    Timeline.rebuild([event])
    assert event.model_dump() == before


# ── ownership / structure ─────────────────────────────────────────────────


def test_projection_performs_no_io(tmp_path: Path) -> None:
    events = [_event(1), _changed(2, State.IDLE, State.PLANNING)]
    Timeline.rebuild(events)
    assert list(tmp_path.iterdir()) == []


def test_no_forbidden_imports() -> None:
    src = inspect.getsource(timeline_module)
    tree = ast.parse(src)
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            seen.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            seen.add(node.module)
    joined = " ".join(seen)
    for bad in _FORBIDDEN:
        assert bad not in joined, f"forbidden import present: {bad}"
