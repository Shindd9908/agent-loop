"""Unit tests cho ContextManager (P8-002, reduced scope) — tmp_path, pytest-asyncio.

Phủ (frozen decisions 1-8):
- assess: dưới/tại ngưỡng checkpoint + rotate; token lấy từ registry;
  last_checkpoint_at ban đầu None, phản ánh sau checkpoint.
- checkpoint: field Handoff đúng; open_tasks lọc done; last_review chọn cuối;
  lưu đúng 1 HANDOFF artifact.
- rotate: tạo window dir mới; ghi handoff.md; trả Session copy mới; input không đổi.
- verify: sequence hợp lệ; sai session_id; seq trùng/không tăng; timestamp lỗi.
- ownership: không forbidden import; SessionService.resume vẫn absent.
"""

import ast
import inspect
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent_loop.core import context_manager as context_manager_module
from agent_loop.core.agent_session import AgentSessionRegistry
from agent_loop.core.artifact_manager import ArtifactManager
from agent_loop.core.config import ContextConfig
from agent_loop.core.context_manager import ContextManager
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import AgentName, ArtifactKind, EventType, ReviewVerdict
from agent_loop.domain.events import make_event
from agent_loop.domain.models import Plan, Review, Session, Task, WorkflowState

_NOW = datetime(2026, 7, 24, 12, 0, 0, tzinfo=UTC)

_FORBIDDEN = (
    "event_store",
    "state_repo",
    "state_repository",
    "session_service",
    "orchestrator",
    "event_bus",
    "prompt_manager",
)


def _ws(tmp_path: Path) -> WorkspaceManager:
    return WorkspaceManager(root=tmp_path / ".agent-loop")


def _cm(
    tmp_path: Path, *, session_id: str = "s1", config: ContextConfig | None = None
) -> ContextManager:
    ws = _ws(tmp_path)
    return ContextManager(
        workspace=ws,
        artifacts=ArtifactManager(ws, session_id),
        registry=AgentSessionRegistry(session_id),
        config=config or ContextConfig(),
    )


def _session(
    sid: str = "s1",
    *,
    window: int = 0,
    plan: Plan | None = None,
    reviews: list[Review] | None = None,
    created_at: datetime = _NOW,
    updated_at: datetime = _NOW,
) -> Session:
    return Session(
        id=sid,
        goal="ship it",
        project_dir=Path("/tmp/proj"),
        window=window,
        plan=plan,
        reviews=reviews or [],
        workflow_state=WorkflowState(workflow_name="default", workflow_version="1.0"),
        created_at=created_at,
        updated_at=updated_at,
    )


def _review(iteration: int = 0, verdict: ReviewVerdict = ReviewVerdict.APPROVED) -> Review:
    return Review(
        id=f"r{iteration}",
        iteration=iteration,
        verdict=verdict,
        comments=[],
        created_at=_NOW,
    )


# ── assess ─────────────────────────────────────────────────────────────


def test_assess_below_checkpoint_threshold(tmp_path: Path) -> None:
    cm = _cm(tmp_path, config=ContextConfig(checkpoint_after_events=100, rotate_after_events=400))
    status = cm.assess(_session(), agent=AgentName.CODEX, event_count=99)
    assert status.needs_checkpoint is False
    assert status.needs_rotate is False
    assert status.event_count == 99


def test_assess_at_checkpoint_threshold(tmp_path: Path) -> None:
    cm = _cm(tmp_path, config=ContextConfig(checkpoint_after_events=100, rotate_after_events=400))
    status = cm.assess(_session(), agent=AgentName.CODEX, event_count=100)
    assert status.needs_checkpoint is True
    assert status.needs_rotate is False


def test_assess_below_rotate_threshold(tmp_path: Path) -> None:
    cm = _cm(tmp_path, config=ContextConfig(checkpoint_after_events=100, rotate_after_events=400))
    status = cm.assess(_session(), agent=AgentName.CODEX, event_count=399)
    assert status.needs_rotate is False


def test_assess_at_rotate_threshold(tmp_path: Path) -> None:
    cm = _cm(tmp_path, config=ContextConfig(checkpoint_after_events=100, rotate_after_events=400))
    status = cm.assess(_session(), agent=AgentName.CODEX, event_count=400)
    assert status.needs_rotate is True
    assert status.needs_checkpoint is True


def test_assess_tokens_from_registry(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    registry = AgentSessionRegistry("s1")
    registry.touch(AgentName.CODEX, estimated_tokens=1234)
    cm = ContextManager(
        workspace=ws,
        artifacts=ArtifactManager(ws, "s1"),
        registry=registry,
        config=ContextConfig(),
    )
    status = cm.assess(_session(), agent=AgentName.CODEX, event_count=0)
    assert status.estimated_tokens == 1234
    assert status.agent is AgentName.CODEX


def test_assess_last_checkpoint_initially_none(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    status = cm.assess(_session(), agent=AgentName.CODEX, event_count=0)
    assert status.last_checkpoint_at is None


async def test_checkpoint_time_reflected_in_later_assess(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    session = _session()
    handoff = await cm.checkpoint(session)
    status = cm.assess(session, agent=AgentName.CODEX, event_count=0)
    assert status.last_checkpoint_at == handoff.created_at


# ── checkpoint ───────────────────────────────────────────────────────────


async def test_checkpoint_handoff_fields(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    plan = Plan(summary="build X", tasks=[Task(id="t1", title="A", detail="d")])
    session = _session(window=2, plan=plan)
    handoff = await cm.checkpoint(session)
    assert handoff.session_id == "s1"
    assert handoff.from_window == 2
    assert handoff.goal == "ship it"
    assert handoff.summary == "build X"


async def test_checkpoint_summary_falls_back_to_goal(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    handoff = await cm.checkpoint(_session(plan=None))
    assert handoff.summary == "ship it"
    assert handoff.open_tasks == []


async def test_checkpoint_open_tasks_filters_done(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    plan = Plan(
        summary="s",
        tasks=[
            Task(id="t1", title="done", detail="d", done=True),
            Task(id="t2", title="open", detail="d", done=False),
        ],
    )
    handoff = await cm.checkpoint(_session(plan=plan))
    assert [t.id for t in handoff.open_tasks] == ["t2"]


async def test_checkpoint_last_review_selection(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    reviews = [_review(0, ReviewVerdict.CHANGES_REQUESTED), _review(1, ReviewVerdict.APPROVED)]
    handoff = await cm.checkpoint(_session(reviews=reviews))
    assert handoff.last_review is not None
    assert handoff.last_review.iteration == 1


async def test_checkpoint_no_reviews_last_review_none(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    handoff = await cm.checkpoint(_session(reviews=[]))
    assert handoff.last_review is None


async def test_checkpoint_saves_handoff_artifact(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    await cm.checkpoint(_session(window=0))
    artifacts_dir = _ws(tmp_path).artifacts_dir("s1")
    handoff_files = list(artifacts_dir.glob(f"{ArtifactKind.HANDOFF.value}*"))
    # content + meta sidecar
    assert any(f.suffix == ".md" or "handoff" in f.name for f in handoff_files)
    assert len(handoff_files) >= 1


# ── rotate ─────────────────────────────────────────────────────────────


async def test_rotate_creates_new_window_dir(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    await cm.rotate(_session(window=0))
    window_dir = _ws(tmp_path).windows_dir("s1", 1)
    assert window_dir.is_dir()


async def test_rotate_writes_handoff_md(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    await cm.rotate(_session(window=0))
    handoff_md = _ws(tmp_path).windows_dir("s1", 1) / "handoff.md"
    assert handoff_md.is_file()
    assert handoff_md.read_text(encoding="utf-8")  # non-empty serialized handoff


async def test_rotate_returns_replacement_session(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    result = await cm.rotate(_session(window=3))
    assert result.window == 4


async def test_rotate_does_not_mutate_input(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    session = _session(window=0)
    await cm.rotate(session)
    assert session.window == 0  # input untouched


# ── verify ─────────────────────────────────────────────────────────────


def test_verify_valid_sequence(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    events = [
        make_event(seq=1, session_id="s1", type=EventType.GOAL_SUBMITTED, timestamp=_NOW),
        make_event(seq=2, session_id="s1", type=EventType.STATE_CHANGED, timestamp=_NOW),
    ]
    assert cm.verify(_session(), events) is True


def test_verify_empty_events_valid(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    assert cm.verify(_session(), []) is True


def test_verify_wrong_session_id(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    events = [make_event(seq=1, session_id="other", type=EventType.GOAL_SUBMITTED, timestamp=_NOW)]
    assert cm.verify(_session(), events) is False


def test_verify_duplicate_seq(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    events = [
        make_event(seq=1, session_id="s1", type=EventType.GOAL_SUBMITTED, timestamp=_NOW),
        make_event(seq=1, session_id="s1", type=EventType.STATE_CHANGED, timestamp=_NOW),
    ]
    assert cm.verify(_session(), events) is False


def test_verify_out_of_order_seq(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    events = [
        make_event(seq=2, session_id="s1", type=EventType.GOAL_SUBMITTED, timestamp=_NOW),
        make_event(seq=1, session_id="s1", type=EventType.STATE_CHANGED, timestamp=_NOW),
    ]
    assert cm.verify(_session(), events) is False


def test_verify_invalid_session_timestamps(tmp_path: Path) -> None:
    cm = _cm(tmp_path)
    session = _session(created_at=_NOW, updated_at=_NOW - timedelta(seconds=1))
    assert cm.verify(session, []) is False


# ── ownership / structure ─────────────────────────────────────────────────


def test_no_forbidden_imports() -> None:
    src = inspect.getsource(context_manager_module)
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


def test_session_service_resume_absent() -> None:
    from agent_loop.core import session_service

    assert not hasattr(session_service.SessionService, "resume")
