"""Integration wiring tests: GoalInput → Orchestrator thật (P10-002).

Phủ (approved test list):
- nhập goal → orchestrator được dựng + `run` được gọi (đúng một task).
- event Orchestrator publish tới được UI (ViewModel/widget cập nhật).
- goal thứ hai khi đang chạy bị từ chối (không task thứ hai, không queue).
- run kết thúc → goal kế tiếp được nhận.
- EventBus dùng chung (App ↔ Orchestrator ↔ container), không tạo bus mới.
- startup vẫn chạy (`main()` với `run` stub).
- không forbidden import / không create_task-explosion / không polling.

Orchestrator THẬT cần binary agent + workflow.yaml → test thay `build_orchestrator`
bằng stub publish event vào bus dùng chung. `SessionService` là thật (ghi tmp_path),
nên nhánh `create → build_orchestrator(session.id) → run` được kiểm nguyên vẹn.
"""

import ast
import asyncio
import inspect
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_loop import main as main_module
from agent_loop.container import build
from agent_loop.core.config import AppConfig
from agent_loop.domain.enums import EventType, State
from agent_loop.domain.events import Event
from agent_loop.domain.models import Session
from agent_loop.main import GoalRunner, build_app, build_container, main
from agent_loop.presentation.tui.app import AgentLoopApp
from agent_loop.presentation.tui.widgets import render_state


def _project(tmp_path: Path) -> Path:
    (tmp_path / ".agent-loop").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _event(seq: int, session_id: str, dst: State) -> Event:
    return Event(
        seq=seq,
        session_id=session_id,
        type=EventType.STATE_CHANGED,
        timestamp=datetime(2026, 7, 22, 12, 0, tzinfo=UTC),
        payload={"src": State.IDLE.value, "dst": dst.value},
    )


class _StubOrchestrator:
    """Thay Orchestrator thật: ghi lại `run`, publish event vào bus dùng chung."""

    def __init__(self, bus: Any, *, publish: list[State] | None = None) -> None:
        self._bus = bus
        self._publish = publish or []
        self.runs: list[str] = []
        self.gate: asyncio.Event | None = None

    async def run(self, session: Session) -> Session:
        self.runs.append(session.id)
        for index, dst in enumerate(self._publish, start=1):
            await self._bus.publish(_event(index, session.id, dst))
        if self.gate is not None:
            await self.gate.wait()
        return session


def _wire(tmp_path: Path, *, publish: list[State] | None = None) -> tuple[Any, Any, Any]:
    """Dựng container + stub orchestrator + app đã nối runner."""
    container = build(AppConfig(), _project(tmp_path))
    stub = _StubOrchestrator(container.event_bus, publish=publish)
    built: list[str] = []

    def build_orchestrator(session_id: str) -> _StubOrchestrator:
        built.append(session_id)
        return stub

    # Shadow method trên instance (không đụng class) — container là transient.
    container.build_orchestrator = build_orchestrator  # type: ignore[method-assign]
    app = build_app(container)
    stub.built = built  # type: ignore[attr-defined]
    return container, stub, app


async def _submit(pilot: Any, text: str) -> None:
    """Nhập goal như người dùng thật: focus ô nhập → gõ → Enter (qua Pilot)."""
    pilot.app.goal_input.focus()
    await pilot.pause()
    if text:
        await pilot.press(*text)
    await pilot.press("enter")
    await pilot.pause()


# ── goal → orchestrator ────────────────────────────────────────────────────
async def test_entering_goal_starts_orchestrator(tmp_path: Path) -> None:
    _, stub, app = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "build a thing")
        await app.workers.wait_for_complete()
    assert len(stub.runs) == 1


async def test_orchestrator_built_with_created_session_id(tmp_path: Path) -> None:
    _, stub, app = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
    assert stub.built == stub.runs  # build_orchestrator(session.id) == session đã run


async def test_session_persisted_by_session_service(tmp_path: Path) -> None:
    container, stub, app = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
    session_id = stub.runs[0]
    loaded = await container.state_repository.load(session_id)
    assert loaded is not None
    assert loaded.goal == "goal"


async def test_empty_goal_does_not_start_orchestrator(tmp_path: Path) -> None:
    _, stub, app = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "   ")
        await app.workers.wait_for_complete()
    assert stub.runs == []


# ── event → UI ─────────────────────────────────────────────────────────────
async def test_events_reach_ui(tmp_path: Path) -> None:
    _, _, app = _wire(tmp_path, publish=[State.PLANNING])
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        assert app.view_model.phase is State.PLANNING
        assert len(app.view_model.timeline) == 1


async def test_events_reach_widgets(tmp_path: Path) -> None:
    _, _, app = _wire(tmp_path, publish=[State.PLANNING, State.IMPLEMENTING])
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        assert render_state(app.view_model) == f"Phase: {State.IMPLEMENTING.value}"
        assert app.timeline_panel.row_count == 2


# ── một task mỗi goal ──────────────────────────────────────────────────────
async def test_second_goal_while_running_rejected(tmp_path: Path) -> None:
    _, stub, app = _wire(tmp_path)
    stub.gate = asyncio.Event()
    async with app.run_test() as pilot:
        await _submit(pilot, "first")
        await asyncio.sleep(0)
        await _submit(pilot, "second")
        await asyncio.sleep(0)
        assert len(stub.runs) == 1  # goal thứ hai không mở task mới
        stub.gate.set()
        await app.workers.wait_for_complete()
    assert len(stub.runs) == 1


async def test_finished_run_allows_another_goal(tmp_path: Path) -> None:
    _, stub, app = _wire(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "first")
        await app.workers.wait_for_complete()
        await _submit(pilot, "second")
        await app.workers.wait_for_complete()
    assert len(stub.runs) == 2
    assert stub.runs[0] != stub.runs[1]  # mỗi goal một session riêng


async def test_runner_clears_busy_after_failure(tmp_path: Path) -> None:
    container = build(AppConfig(), _project(tmp_path))
    runner = GoalRunner(container)

    def boom(session_id: str) -> Any:
        raise RuntimeError("nope")

    container.build_orchestrator = boom  # type: ignore[method-assign]
    app = container.build_app(on_goal=runner.submit)
    runner.attach(app)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
    assert runner.busy is False
    assert isinstance(runner.last_error, RuntimeError)


def test_submit_before_attach_is_noop(tmp_path: Path) -> None:
    runner = GoalRunner(build(AppConfig(), _project(tmp_path)))
    runner.submit("goal")
    assert runner.busy is False


# ── shared bus / startup ───────────────────────────────────────────────────
def test_event_bus_shared_between_app_and_orchestrator(tmp_path: Path) -> None:
    container = build_container(AppConfig(), _project(tmp_path))
    app = build_app(container)
    assert app.event_bus is container.event_bus
    assert container.build_event_bus() is app.event_bus


def test_build_app_does_not_create_second_bus(tmp_path: Path) -> None:
    container = build_container(AppConfig(), _project(tmp_path))
    before = container.event_bus
    build_app(container)
    build_app(container)
    assert container.event_bus is before


def test_startup_still_succeeds(tmp_path: Path, monkeypatch) -> None:
    ran: list[AgentLoopApp] = []

    def fake_run(self: AgentLoopApp, *args: Any, **kwargs: Any) -> None:
        ran.append(self)

    monkeypatch.setattr(AgentLoopApp, "run", fake_run)
    main(_project(tmp_path))
    assert len(ran) == 1


def test_startup_wires_goal_callback(tmp_path: Path, monkeypatch) -> None:
    ran: list[AgentLoopApp] = []

    def fake_run(self: AgentLoopApp, *args: Any, **kwargs: Any) -> None:
        ran.append(self)

    monkeypatch.setattr(AgentLoopApp, "run", fake_run)
    main(_project(tmp_path))
    # Callback được nối (không còn None) → GoalInput có người nhận.
    assert ran[0]._on_goal is not None


# ── boundaries ─────────────────────────────────────────────────────────────
def _tree() -> ast.Module:
    return ast.parse(inspect.getsource(main_module))


def _imported_modules() -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(_tree()):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def _called_names() -> set[str]:
    called: set[str] = set()
    for node in ast.walk(_tree()):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                called.add(func.id)
            elif isinstance(func, ast.Attribute):
                called.add(func.attr)
    return called


def test_no_forbidden_imports() -> None:
    segments = {seg for module in _imported_modules() for seg in module.split(".")}
    for bad in ("typer", "click", "argparse", "asyncio", "widgets", "timeline"):
        assert bad not in segments, f"forbidden import present: {bad}"


def test_no_queue_or_background_manager() -> None:
    called = _called_names()
    for bad in ("create_task", "gather", "Queue", "sleep", "set_interval", "Thread"):
        assert bad not in called, f"forbidden call present: {bad}"


def test_exactly_one_run_worker_call() -> None:
    assert sum(name == "run_worker" for name in _worker_calls()) == 1


def _worker_calls() -> list[str]:
    names: list[str] = []
    for node in ast.walk(_tree()):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            names.append(node.func.attr)
    return names


def test_main_does_not_touch_widgets_or_view_model() -> None:
    src = inspect.getsource(main_module)
    for bad in ("state_badge", "timeline_panel", "review_panel", "context_gauge"):
        assert bad not in src, f"main must not touch widget: {bad}"
    assert "view_model" not in src, "main must not mutate ViewModel"


def test_main_creates_no_event_bus() -> None:
    assert "EventBus" not in _called_names()
    segments = {seg for module in _imported_modules() for seg in module.split(".")}
    assert "event_bus" not in segments
