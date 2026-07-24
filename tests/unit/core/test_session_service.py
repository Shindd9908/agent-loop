"""Unit tests cho SessionService (P3-006) — dùng real FileStateRepository + tmp_path.

Phủ: create → State.IDLE, window=0, WorkflowState khởi tạo, config/policy snapshot,
created_at==updated_at (tz-aware UTC), ensure_session dir + session.json tồn tại;
create→load bằng nhau; 2 create id khác nhau; id hex path-safe; load thiếu →
DomainError tất định; phụ thuộc StateRepository port.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_loop.core.agent_session import AgentSessionRegistry
from agent_loop.core.artifact_manager import ArtifactManager
from agent_loop.core.config import AppConfig, ContextConfig
from agent_loop.core.context_manager import ContextManager
from agent_loop.core.session_service import SessionService
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import EventType, State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.events import Event, make_event
from agent_loop.domain.models import PolicyConfig, WorkflowState
from agent_loop.infra.persistence.file_state_repo import FileStateRepository
from agent_loop.infra.persistence.jsonl_event_store import JsonlEventStore
from agent_loop.ports import StateRepository


def _service(tmp_path: Path) -> SessionService:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    repo = FileStateRepository(ws)
    return SessionService(ws, repo)


def _resume_service(tmp_path: Path) -> SessionService:
    """SessionService wired with a real EventStore + ContextManager for resume."""
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    repo = FileStateRepository(ws)
    store = JsonlEventStore(ws)
    ctx = ContextManager(
        workspace=ws,
        artifacts=ArtifactManager(ws, "unused"),
        registry=AgentSessionRegistry("unused"),
        config=ContextConfig(),
    )
    return SessionService(ws, repo, event_store=store, context_manager=ctx)


def _event(session_id: str, seq: int, event_type: EventType, **payload: object) -> Event:
    return make_event(
        seq=seq,
        session_id=session_id,
        type=event_type,
        timestamp=datetime.now(UTC),
        payload=payload or None,
    )


async def _seed(tmp_path: Path, *events: Event) -> None:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    store = JsonlEventStore(ws)
    for event in events:
        await store.append(event)


async def test_create_produces_idle_state(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    session = await svc.create("ship it", tmp_path, AppConfig())
    assert session.state is State.IDLE


async def test_create_window_zero(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    session = await svc.create("g", tmp_path, AppConfig())
    assert session.window == 0


async def test_create_initializes_workflow_state(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    session = await svc.create("g", tmp_path, AppConfig())
    ws = session.workflow_state
    assert isinstance(ws, WorkflowState)
    assert ws.workflow_name == "default"
    assert ws.workflow_version == "1"
    assert ws.cursor == 0
    assert ws.paused is False


async def test_config_snapshot_equals_appconfig_dump(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    config = AppConfig()
    session = await svc.create("g", tmp_path, config)
    assert session.config_snapshot == config.model_dump(mode="json")


async def test_policy_snapshot_equals_policyconfig_defaults(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    session = await svc.create("g", tmp_path, AppConfig())
    assert session.policy_snapshot == PolicyConfig().model_dump(mode="json")


async def test_created_at_equals_updated_at(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    session = await svc.create("g", tmp_path, AppConfig())
    assert session.created_at == session.updated_at


async def test_timestamps_are_timezone_aware_utc(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    session = await svc.create("g", tmp_path, AppConfig())
    assert session.created_at.tzinfo is not None
    assert session.created_at.utcoffset() == datetime.now(UTC).utcoffset()
    assert session.created_at.utcoffset().total_seconds() == 0  # type: ignore[union-attr]


async def test_ensure_session_structure_exists(tmp_path: Path) -> None:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    svc = SessionService(ws, FileStateRepository(ws))
    session = await svc.create("g", tmp_path, AppConfig())
    assert ws.session_dir(session.id).is_dir()
    assert ws.artifacts_dir(session.id).is_dir()
    assert (ws.session_dir(session.id) / "windows").is_dir()


async def test_session_json_exists(tmp_path: Path) -> None:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    svc = SessionService(ws, FileStateRepository(ws))
    session = await svc.create("g", tmp_path, AppConfig())
    assert ws.state_path(session.id).is_file()


async def test_create_then_load_equal(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())
    loaded = await svc.load(created.id)
    assert loaded == created


async def test_two_creates_distinct_ids(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    a = await svc.create("g", tmp_path, AppConfig())
    b = await svc.create("g", tmp_path, AppConfig())
    assert a.id != b.id


async def test_ids_are_lowercase_hex_and_path_safe(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    session = await svc.create("g", tmp_path, AppConfig())
    assert len(session.id) == 32
    assert all(c in "0123456789abcdef" for c in session.id)
    assert "/" not in session.id and ".." not in session.id


async def test_load_missing_raises_deterministic_domain_error(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    with pytest.raises(DomainError) as exc:
        await svc.load("nope")
    assert str(exc.value) == "Session not found: nope"


def test_depends_on_state_repository_port() -> None:
    """State repo tham số phải là StateRepository Protocol (structural)."""
    import inspect

    sig = inspect.signature(SessionService.__init__)
    assert "state_repo" in sig.parameters
    # FileStateRepository thỏa Protocol structural
    assert issubclass(FileStateRepository, StateRepository) or isinstance(
        FileStateRepository.__new__(FileStateRepository), StateRepository
    )


# ── resume (P8-003) ────────────────────────────────────────────────────────


async def test_resume_missing_snapshot_raises(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    with pytest.raises(DomainError) as exc:
        await svc.resume("nope")
    assert str(exc.value) == "Session not found: nope"


async def test_resume_empty_event_log_returns_snapshot_state(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())  # IDLE, no events
    resumed = await svc.resume(created.id)
    assert resumed.state is State.IDLE
    assert resumed.id == created.id


async def test_resume_verify_failure_raises(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())
    # Duplicate seq → ContextManager.verify() returns False.
    await _seed(
        tmp_path,
        _event(created.id, 1, EventType.STATE_CHANGED, src="idle", dst="planning"),
        _event(created.id, 1, EventType.STATE_CHANGED, src="planning", dst="implementing"),
    )
    with pytest.raises(DomainError) as exc:
        await svc.resume(created.id)
    assert "drift" in str(exc.value)


async def test_resume_single_state_changed(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())
    await _seed(
        tmp_path,
        _event(created.id, 1, EventType.STATE_CHANGED, src="idle", dst="planning"),
    )
    resumed = await svc.resume(created.id)
    assert resumed.state is State.PLANNING


async def test_resume_multiple_state_changed_uses_last(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())
    await _seed(
        tmp_path,
        _event(created.id, 1, EventType.STATE_CHANGED, src="idle", dst="planning"),
        _event(created.id, 2, EventType.STATE_CHANGED, src="planning", dst="implementing"),
        _event(created.id, 3, EventType.STATE_CHANGED, src="implementing", dst="checking"),
    )
    resumed = await svc.resume(created.id)
    assert resumed.state is State.CHECKING


async def test_resume_is_idempotent(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())
    await _seed(
        tmp_path,
        _event(created.id, 1, EventType.STATE_CHANGED, src="idle", dst="planning"),
        _event(created.id, 2, EventType.STATE_CHANGED, src="planning", dst="implementing"),
    )
    first = await svc.resume(created.id)
    second = await svc.resume(created.id)
    assert first.state is State.IMPLEMENTING
    assert second.state is State.IMPLEMENTING


async def test_resume_plan_produced_does_not_mutate_plan(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())
    await _seed(
        tmp_path,
        _event(created.id, 1, EventType.PLAN_PRODUCED),
    )
    resumed = await svc.resume(created.id)
    assert resumed.plan is None  # snapshot had no plan; PLAN_PRODUCED is audit-only


async def test_resume_review_produced_does_not_mutate_reviews(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())
    await _seed(
        tmp_path,
        _event(created.id, 1, EventType.REVIEW_PRODUCED),
    )
    resumed = await svc.resume(created.id)
    assert resumed.reviews == []


async def test_resume_checks_ran_does_not_mutate_last_checks(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())
    await _seed(
        tmp_path,
        _event(created.id, 1, EventType.CHECKS_RAN),
    )
    resumed = await svc.resume(created.id)
    assert resumed.last_checks == []


async def test_resume_instruction_events_do_not_mutate_pending(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())
    await _seed(
        tmp_path,
        _event(created.id, 1, EventType.INSTRUCTION_ENQUEUED),
        _event(created.id, 2, EventType.INSTRUCTION_MERGED),
    )
    resumed = await svc.resume(created.id)
    assert resumed.pending_instructions == []


async def test_resume_audit_only_events_do_not_change_state(tmp_path: Path) -> None:
    svc = _resume_service(tmp_path)
    created = await svc.create("g", tmp_path, AppConfig())
    # A batch of audit-only events with no STATE_CHANGED leaves state at snapshot.
    await _seed(
        tmp_path,
        _event(created.id, 1, EventType.GOAL_SUBMITTED),
        _event(created.id, 2, EventType.PLAN_PRODUCED),
        _event(created.id, 3, EventType.IMPLEMENTATION_DONE),
        _event(created.id, 4, EventType.CHECKS_RAN),
        _event(created.id, 5, EventType.REVIEW_PRODUCED),
    )
    resumed = await svc.resume(created.id)
    assert resumed.state is State.IDLE


async def test_resume_does_not_save_snapshot(tmp_path: Path) -> None:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    repo = FileStateRepository(ws)
    store = JsonlEventStore(ws)
    ctx = ContextManager(
        workspace=ws,
        artifacts=ArtifactManager(ws, "unused"),
        registry=AgentSessionRegistry("unused"),
        config=ContextConfig(),
    )
    svc = SessionService(ws, repo, event_store=store, context_manager=ctx)
    created = await svc.create("g", tmp_path, AppConfig())
    await _seed(
        tmp_path,
        _event(created.id, 1, EventType.STATE_CHANGED, src="idle", dst="planning"),
    )
    await svc.resume(created.id)
    # R8: resume must not persist — on-disk snapshot still reflects IDLE.
    reloaded = await svc.load(created.id)
    assert reloaded.state is State.IDLE


async def test_resume_requires_event_store_and_context_manager(tmp_path: Path) -> None:
    svc = _service(tmp_path)  # no event_store / context_manager wired
    created = await svc.create("g", tmp_path, AppConfig())
    with pytest.raises(DomainError):
        await svc.resume(created.id)
