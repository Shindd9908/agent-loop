"""Unit tests cho FileStateRepository (P3-004) — pytest-asyncio, tmp_path.

Phủ: protocol conformance; save/load round-trip (minimal + full); missing→None;
UTF-8 JSON; atomic (os.replace lỗi → snapshot cũ nguyên vẹn + temp dọn sạch);
parent-dir auto-create; list_sessions completeness + projection + sort theo id;
empty root → []; snapshot hỏng → load/list raise; Path/datetime/enum/nested/
enum-keyed dict round-trip; save không mutate Session; P3-005 chưa tồn tại.
"""

from datetime import datetime
from pathlib import Path

import pytest

from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import AgentName, State
from agent_loop.domain.models import (
    AgentSession,
    Plan,
    Session,
    SessionSummary,
    Task,
    WorkflowState,
)
from agent_loop.infra.persistence.file_state_repo import FileStateRepository
from agent_loop.ports import StateRepository

_NOW = datetime(2026, 7, 22, 12, 0, 0)


def _ws(tmp_path: Path) -> WorkspaceManager:
    return WorkspaceManager(root=tmp_path / ".agent-loop")


def _repo(tmp_path: Path) -> FileStateRepository:
    return FileStateRepository(_ws(tmp_path))


def _minimal_session(sid: str = "s1") -> Session:
    return Session(
        id=sid,
        goal="g",
        project_dir=Path("/tmp/proj"),
        workflow_state=WorkflowState(workflow_name="default", workflow_version="1.0"),
        created_at=_NOW,
        updated_at=_NOW,
    )


def _full_session(sid: str = "s2") -> Session:
    return Session(
        id=sid,
        goal="ship",
        project_dir=Path("/tmp/proj2"),
        state=State.REVIEWING,
        window=1,
        plan=Plan(summary="s", tasks=[Task(id="t1", title="T", detail="d")]),
        agent_sessions={
            AgentName.CODEX: AgentSession(
                agent=AgentName.CODEX,
                session_id=sid,
                started_at=_NOW,
                last_activity_at=_NOW,
            )
        },
        workflow_state=WorkflowState(workflow_name="default", workflow_version="1.0"),
        created_at=_NOW,
        updated_at=_NOW,
    )


def test_protocol_conformance(tmp_path: Path) -> None:
    assert isinstance(_repo(tmp_path), StateRepository)


async def test_minimal_round_trip(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    session = _minimal_session()
    await repo.save(session)
    loaded = await repo.load(session.id)
    assert loaded == session


async def test_full_round_trip(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    session = _full_session()
    await repo.save(session)
    loaded = await repo.load(session.id)
    assert loaded == session
    # Path/datetime/enum/nested/enum-keyed dict đều round-trip
    assert loaded is not None
    assert loaded.project_dir == Path("/tmp/proj2")
    assert loaded.state == State.REVIEWING
    assert loaded.agent_sessions[AgentName.CODEX].agent == AgentName.CODEX
    assert loaded.plan is not None and loaded.plan.tasks[0].id == "t1"


async def test_load_missing_returns_none(tmp_path: Path) -> None:
    assert await _repo(tmp_path).load("nope") is None


async def test_saved_file_is_utf8_json(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    session = _minimal_session()
    await repo.save(session)
    path = _ws(tmp_path).state_path(session.id)
    text = path.read_text(encoding="utf-8")
    import json

    assert json.loads(text)["id"] == session.id


async def test_save_creates_parent_dir(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    session = _minimal_session()
    # parent chưa tồn tại (không gọi ensure_session)
    assert not _ws(tmp_path).session_dir(session.id).exists()
    await repo.save(session)
    assert _ws(tmp_path).state_path(session.id).is_file()


async def test_old_snapshot_intact_when_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    session = _minimal_session()
    await repo.save(session)  # snapshot ban đầu
    original = _ws(tmp_path).state_path(session.id).read_text(encoding="utf-8")

    import os

    def _boom(src: str, dst: str) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", _boom)
    updated = _minimal_session()
    updated = updated.model_copy(update={"goal": "CHANGED"})
    with pytest.raises(OSError):
        await repo.save(updated)
    # snapshot cũ còn nguyên
    assert _ws(tmp_path).state_path(session.id).read_text(encoding="utf-8") == original


async def test_temp_file_cleaned_up_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    session = _minimal_session()
    await repo.save(session)  # tạo session dir

    import os

    monkeypatch.setattr(os, "replace", lambda src, dst: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(OSError):
        await repo.save(session)
    # không còn temp *.tmp sót lại trong session dir
    session_dir = _ws(tmp_path).session_dir(session.id)
    leftovers = [p for p in session_dir.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


async def test_list_sessions_returns_all(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    await repo.save(_minimal_session("s1"))
    await repo.save(_full_session("s2"))
    summaries = await repo.list_sessions()
    assert len(summaries) == 2
    assert {s.id for s in summaries} == {"s1", "s2"}


async def test_list_sessions_projection_fields(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    await repo.save(_full_session("s2"))
    summary = (await repo.list_sessions())[0]
    assert isinstance(summary, SessionSummary)
    assert summary.id == "s2"
    assert summary.goal == "ship"
    assert summary.state == State.REVIEWING
    assert summary.updated_at == _NOW
    # đúng 4 field (id/goal/state/updated_at)
    assert set(summary.model_dump().keys()) == {"id", "goal", "state", "updated_at"}


async def test_list_sessions_sorted_by_id(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    for sid in ("s3", "s1", "s2"):
        await repo.save(_minimal_session(sid))
    ids = [s.id for s in await repo.list_sessions()]
    assert ids == ["s1", "s2", "s3"]


async def test_list_sessions_empty_root(tmp_path: Path) -> None:
    assert await _repo(tmp_path).list_sessions() == []


async def test_corrupt_snapshot_load_raises(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    ws = _ws(tmp_path)
    ws.ensure_session("s1")
    ws.state_path("s1").write_text("{ not valid json", encoding="utf-8")
    with pytest.raises(ValueError):
        await repo.load("s1")


async def test_corrupt_member_makes_list_raise(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    await repo.save(_minimal_session("s1"))
    ws = _ws(tmp_path)
    ws.ensure_session("s2")
    ws.state_path("s2").write_text('{"id": "s2"}', encoding="utf-8")  # thiếu field
    with pytest.raises(ValueError):
        await repo.list_sessions()


async def test_save_does_not_mutate_session(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    session = _full_session()
    before = session.model_dump_json()
    await repo.save(session)
    assert session.model_dump_json() == before


def test_p3_005_artifact_manager_absent() -> None:
    """P3-005 chưa triển khai."""
    path = Path(__file__).parents[4] / "src" / "agent_loop" / "core" / "artifact_manager.py"
    assert not path.exists(), "artifact_manager.py (P3-005) chưa nên tồn tại"
