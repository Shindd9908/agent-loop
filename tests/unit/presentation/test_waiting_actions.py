"""Hành động WAITING_FOR_USER: approve/continue/abort/inject (P10-003).

Phủ (approved test list):
- approve → `Orchestrator.approve()` rồi `run` tiếp (resume).
- continue → `Orchestrator.continue_()` rồi `run` tiếp.
- abort → `Orchestrator.abort()`, KHÔNG `run` tiếp (terminal).
- inject → `Orchestrator.enqueue_instruction(session, text)`.
- không có session paused → hành động bị BỎ QUA (không raise, không gọi gì).
- callback KHÔNG bao giờ tự sửa `ViewModel`/widget.
- EventBus vẫn là đường duy nhất cập nhật UI.
- không forbidden import; App không import Orchestrator.

Orchestrator thật cần binary agent → dùng stub ghi lại lời gọi + publish event
vào bus dùng chung. Ranh giới được kiểm là *wiring*: App phát callback →
GoalRunner gọi đúng method public của Orchestrator với đúng (session, text).
"""

import ast
import inspect
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_loop.container import build
from agent_loop.core.config import AppConfig
from agent_loop.domain.enums import EventType, State
from agent_loop.domain.events import Event
from agent_loop.domain.models import Session
from agent_loop.main import GoalRunner, build_app
from agent_loop.presentation.tui import app as app_module
from agent_loop.presentation.tui.app import AgentLoopApp

_FORBIDDEN_APP_IMPORTS = (
    "orchestrator",
    "container",
    "session_service",
    "state_repository",
    "event_store",
    "workspace",
    "artifact_manager",
    "main",
)


def _project(tmp_path: Path) -> Path:
    (tmp_path / ".agent-loop").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _event(seq: int, session_id: str, dst: State) -> Event:
    return Event(
        seq=seq,
        session_id=session_id,
        type=EventType.STATE_CHANGED,
        timestamp=datetime(2026, 7, 22, 12, 0, tzinfo=UTC),
        payload={"src": State.WAITING_FOR_USER.value, "dst": dst.value},
    )


class _StubOrchestrator:
    """Ghi lại lời gọi; `run` đầu tiên park ở WAITING_FOR_USER (như thật)."""

    def __init__(self, bus: Any) -> None:
        self._bus = bus
        self.calls: list[str] = []
        self.instructions: list[str] = []
        self.run_count = 0

    async def run(self, session: Session) -> Session:
        self.run_count += 1
        self.calls.append("run")
        if self.run_count == 1:
            # Lượt đầu: park ở WAITING_FOR_USER (Orchestrator.run trả về ở đó).
            session.state = State.WAITING_FOR_USER
        return session

    async def approve(self, session: Session) -> Session:
        self.calls.append("approve")
        session.state = State.IMPLEMENTING
        await self._bus.publish(_event(1, session.id, State.IMPLEMENTING))
        return session

    async def continue_(self, session: Session) -> Session:
        self.calls.append("continue_")
        session.state = State.IMPLEMENTING
        await self._bus.publish(_event(1, session.id, State.IMPLEMENTING))
        return session

    async def abort(self, session: Session) -> Session:
        self.calls.append("abort")
        session.state = State.FAILED
        await self._bus.publish(_event(1, session.id, State.FAILED))
        return session

    async def enqueue_instruction(self, session: Session, text: str) -> object:
        self.calls.append("enqueue_instruction")
        self.instructions.append(text)
        return object()


def _wire(tmp_path: Path) -> tuple[Any, _StubOrchestrator, AgentLoopApp, GoalRunner]:
    """Container + stub orchestrator + App đã nối cả 5 callback."""
    container = build(AppConfig(), _project(tmp_path))
    stub = _StubOrchestrator(container.event_bus)
    container.build_orchestrator = lambda session_id: stub  # type: ignore[method-assign]
    app = build_app(container)
    runner = app._on_approve.__self__  # type: ignore[union-attr]
    return container, stub, app, runner


async def _submit(pilot: Any, text: str) -> None:
    """Nhập text vào GoalInput như người dùng thật rồi Enter."""
    pilot.app.goal_input.focus()
    await pilot.pause()
    await pilot.press(*text)
    await pilot.press("enter")
    await pilot.pause()


async def _park(pilot: Any, app: AgentLoopApp) -> None:
    """Chạy một goal tới khi park ở WAITING_FOR_USER."""
    await _submit(pilot, "goal")
    await app.workers.wait_for_complete()


# ── approve / continue / abort ──────────────────────────────────────────────
async def test_approve_resumes_run(tmp_path: Path) -> None:
    _, stub, app, _ = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _park(pilot, app)
        app.action_approve()
        await app.workers.wait_for_complete()
    assert "approve" in stub.calls
    assert stub.run_count == 2  # run tiếp sau approve


async def test_continue_resumes_run(tmp_path: Path) -> None:
    _, stub, app, _ = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _park(pilot, app)
        app.action_continue()
        await app.workers.wait_for_complete()
    assert "continue_" in stub.calls
    assert stub.run_count == 2


async def test_abort_fails_run_and_does_not_resume(tmp_path: Path) -> None:
    _, stub, app, runner = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _park(pilot, app)
        app.action_abort()
        await app.workers.wait_for_complete()
    assert "abort" in stub.calls
    assert stub.run_count == 1  # abort là terminal → KHÔNG run tiếp
    assert runner.session is not None
    assert runner.session.state is State.FAILED


async def test_inject_calls_enqueue_instruction(tmp_path: Path) -> None:
    _, stub, app, _ = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _park(pilot, app)
        await _submit(pilot, "!fix the naming")
        await app.workers.wait_for_complete()
    assert stub.instructions == ["fix the naming"]
    assert stub.run_count == 1  # inject KHÔNG transition, KHÔNG run tiếp


async def test_inject_keeps_session_paused(tmp_path: Path) -> None:
    _, _, app, runner = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _park(pilot, app)
        await _submit(pilot, "!note")
        await app.workers.wait_for_complete()
    assert runner.session is not None
    assert runner.session.state is State.WAITING_FOR_USER


async def test_approve_then_second_approve_ignored_after_terminal(
    tmp_path: Path,
) -> None:
    """Sau abort (FAILED) approve bị bỏ qua — không còn session paused."""
    _, stub, app, _ = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _park(pilot, app)
        app.action_abort()
        await app.workers.wait_for_complete()
        app.action_approve()
        await app.workers.wait_for_complete()
    assert "approve" not in stub.calls


# ── không có session paused → bỏ qua ───────────────────────────────────────
async def test_actions_ignored_without_any_session(tmp_path: Path) -> None:
    _, stub, app, runner = _wire(tmp_path)
    async with app.run_test():
        app.action_approve()
        app.action_continue()
        app.action_abort()
        await app.workers.wait_for_complete()
    assert stub.calls == []
    assert runner.last_error is None  # bỏ qua, KHÔNG raise


async def test_inject_ignored_without_session(tmp_path: Path) -> None:
    _, stub, app, _ = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "!orphan instruction")
        await app.workers.wait_for_complete()
    assert stub.instructions == []


def test_actions_ignored_when_session_not_waiting(tmp_path: Path) -> None:
    """Session tồn tại nhưng không ở WAITING_FOR_USER → bỏ qua."""
    container = build(AppConfig(), _project(tmp_path))
    stub = _StubOrchestrator(container.event_bus)
    runner = GoalRunner(container)
    runner.orchestrator = stub
    runner.session = _session(State.IMPLEMENTING)
    runner.approve()
    runner.continue_()
    runner.abort()
    runner.inject("x")
    assert stub.calls == []


def test_actions_ignored_while_busy(tmp_path: Path) -> None:
    """Đang có run → hành động bị bỏ qua (không mở task thứ hai)."""
    container = build(AppConfig(), _project(tmp_path))
    stub = _StubOrchestrator(container.event_bus)
    runner = GoalRunner(container)
    runner.orchestrator = stub
    runner.session = _session(State.WAITING_FOR_USER)
    runner.busy = True
    runner.approve()
    assert stub.calls == []


def test_actions_ignored_before_attach(tmp_path: Path) -> None:
    """Chưa `attach` App → không có owner task → bỏ qua."""
    container = build(AppConfig(), _project(tmp_path))
    stub = _StubOrchestrator(container.event_bus)
    runner = GoalRunner(container)
    runner.orchestrator = stub
    runner.session = _session(State.WAITING_FOR_USER)
    runner.approve()
    assert stub.calls == []


def _session(state: State) -> Session:
    from agent_loop.domain.models import WorkflowState

    now = datetime(2026, 7, 22, 12, 0, tzinfo=UTC)
    return Session(
        id="s1",
        goal="g",
        project_dir=Path("/tmp"),
        state=state,
        workflow_state=WorkflowState(workflow_name="default", workflow_version="1"),
        created_at=now,
        updated_at=now,
    )


# ── EventBus vẫn là đường duy nhất tới UI ──────────────────────────────────
async def test_event_bus_still_drives_ui(tmp_path: Path) -> None:
    """approve publish event → ViewModel/widget cập nhật (không do callback sửa)."""
    _, _, app, _ = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _park(pilot, app)
        assert app.view_model.phase is State.IDLE  # chưa có event nào
        app.action_approve()
        await app.workers.wait_for_complete()
        assert app.view_model.phase is State.IMPLEMENTING
        assert app.timeline_panel.row_count == 1


async def test_abort_reaches_ui_via_bus(tmp_path: Path) -> None:
    _, _, app, _ = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _park(pilot, app)
        app.action_abort()
        await app.workers.wait_for_complete()
        assert app.view_model.phase is State.FAILED


async def test_callbacks_do_not_mutate_view_model(tmp_path: Path) -> None:
    """Callback không publish gì → ViewModel KHÔNG đổi (chỉ bus mới đổi được)."""
    container = build(AppConfig(), _project(tmp_path))

    class _Silent(_StubOrchestrator):
        async def approve(self, session: Session) -> Session:
            self.calls.append("approve")
            session.state = State.IMPLEMENTING
            return session  # KHÔNG publish

    stub = _Silent(container.event_bus)
    container.build_orchestrator = lambda session_id: stub  # type: ignore[method-assign]
    app = build_app(container)
    async with app.run_test() as pilot:
        await _park(pilot, app)
        before = app.view_model
        app.action_approve()
        await app.workers.wait_for_complete()
        assert app.view_model is before  # không event → không ViewModel mới
        assert app.view_model.phase is State.IDLE


# ── boundaries ─────────────────────────────────────────────────────────────
def _app_tree() -> ast.Module:
    return ast.parse(inspect.getsource(app_module))


def test_app_does_not_import_orchestrator() -> None:
    modules: set[str] = set()
    for node in ast.walk(_app_tree()):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    segments = {seg for module in modules for seg in module.split(".")}
    for bad in _FORBIDDEN_APP_IMPORTS:
        assert bad not in segments, f"app.py must not import: {bad}"


def test_app_actions_only_emit_callbacks() -> None:
    """`action_*` chỉ gọi callback — không chạm widget/ViewModel/state."""
    src = inspect.getsource(app_module)
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        if not node.name.startswith("action_"):
            continue
        body = ast.unparse(node)
        for bad in ("view_model", "state_badge", "timeline_panel", "run_worker"):
            assert bad not in body, f"{node.name} must not touch {bad}"


def test_app_has_no_new_event_types_or_models() -> None:
    src = inspect.getsource(app_module)
    for bad in ("EventType.", "Session(", "make_event"):
        assert bad not in src, f"app.py must not use: {bad}"


def test_runner_uses_only_public_orchestrator_api() -> None:
    """GoalRunner chỉ gọi 5 method public của Orchestrator."""
    from agent_loop import main as main_module

    allowed = {"run", "approve", "continue_", "abort", "enqueue_instruction"}
    tree = ast.parse(inspect.getsource(main_module))
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == "orch" or node.value.id == "orchestrator":
                used.add(node.attr)
    assert used <= allowed, f"non-public orchestrator API used: {used - allowed}"


def test_no_new_orchestrator_methods() -> None:
    """Orchestrator giữ đúng API public đã đóng băng (không thêm method)."""
    from agent_loop.core.orchestrator import Orchestrator

    public = {n for n in vars(Orchestrator) if not n.startswith("_")}
    assert public == {"run", "enqueue_instruction", "approve", "continue_", "abort"}
