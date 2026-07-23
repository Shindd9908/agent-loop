"""Unit tests cho SessionService (P3-006) — dùng real FileStateRepository + tmp_path.

Phủ: create → State.IDLE, window=0, WorkflowState khởi tạo, config/policy snapshot,
created_at==updated_at (tz-aware UTC), ensure_session dir + session.json tồn tại;
create→load bằng nhau; 2 create id khác nhau; id hex path-safe; load thiếu →
DomainError tất định; phụ thuộc StateRepository port.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_loop.core.config import AppConfig
from agent_loop.core.session_service import SessionService
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import PolicyConfig, WorkflowState
from agent_loop.infra.persistence.file_state_repo import FileStateRepository
from agent_loop.ports import StateRepository


def _service(tmp_path: Path) -> SessionService:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    repo = FileStateRepository(ws)
    return SessionService(ws, repo)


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
