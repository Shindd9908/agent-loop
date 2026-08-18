"""End-to-end runtime tests — offline, deterministic (P10-004).

Chạy TOÀN BỘ chuỗi thật: `GoalInput` → `GoalRunner` → `SessionService.create` →
`Container.build_orchestrator` → `Orchestrator.run` → `EventBus` → `AgentLoopApp`
→ `ViewModelBuilder` → widget. Chỉ hai thứ là test double:

- agent: `FakeAdapter` scripted (KHÔNG gọi binary codex/claude thật).
- `ProcessRunner`: fake phát exit code kịch bản (KHÔNG spawn subprocess thật).

Mọi thành phần còn lại là đồ thật trên `tmp_path`: WorkflowEngine + workflow.yaml
đóng gói, PromptManager + prompts đóng gói, ArtifactManager, DecisionLog,
JsonlEventStore, FileStateRepository, EventBus, Timeline, ViewModel, widget.
KHÔNG network, KHÔNG clock/random phụ thuộc môi trường.
"""

import asyncio
import json
import shutil
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_loop.container import Container, build
from agent_loop.core.artifact_manager import ArtifactManager
from agent_loop.core.config import AppConfig, CheckConfig, LimitsConfig
from agent_loop.core.prompt_manager import PromptManager
from agent_loop.domain.enums import (
    AgentName,
    ArtifactKind,
    Capability,
    EventType,
    PolicyAction,
    State,
)
from agent_loop.domain.errors import DomainError
from agent_loop.domain.events import Event
from agent_loop.domain.models import PolicyConfig
from agent_loop.infra.agents.fake_adapter import FakeAdapter
from agent_loop.main import GoalRunner, build_app
from agent_loop.ports import AgentChunk, AgentRequest, ProcessEvent
from agent_loop.presentation.tui.app import AgentLoopApp
from agent_loop.presentation.tui.widgets import render_state

_TEMPLATES = Path(__file__).parents[2] / "src" / "agent_loop" / "templates"

_CODEX_CAPS = frozenset({Capability.PLAN, Capability.SPLIT, Capability.REVIEW})
_CLAUDE_CAPS = frozenset({Capability.IMPLEMENT, Capability.TEST})

_PLAN_RESULT: dict[str, object] = {
    "summary": "ship it",
    "tasks": [{"id": "t1", "title": "T1", "detail": "d1"}],
}


def _review_result(verdict: str) -> dict[str, object]:
    """Payload agent CHỈ mang phần agent sở hữu (P10-008C): verdict + comments.

    `id`/`iteration`/`created_at` do parser lắp từ metadata điều phối.
    """
    return {"verdict": verdict, "comments": []}


def _plan_turn() -> list[AgentChunk]:
    return [AgentChunk(kind="result", result=_PLAN_RESULT)]


def _review_turn(verdict: str = "approved") -> list[AgentChunk]:
    return [AgentChunk(kind="result", result=_review_result(verdict))]


def _impl_turn() -> list[AgentChunk]:
    return [AgentChunk(kind="status", text="working"), AgentChunk(kind="result", result={})]


class _FakeRunner:
    """ProcessRunner giả: mỗi spawn phát 1 stdout + 1 exit theo exit code kịch bản."""

    def __init__(self, exit_codes: Sequence[int] = (0,)) -> None:
        self._codes = list(exit_codes)
        self.spawns: list[list[str]] = []

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        self.spawns.append(list(cmd))
        code = self._codes.pop(0) if self._codes else 0
        return self._stream(code)

    async def _stream(self, code: int) -> AsyncIterator[ProcessEvent]:
        yield ProcessEvent(kind="stdout", line="out")
        yield ProcessEvent(kind="exit", exit_code=code)


class _BlockingAdapter:
    """Planner treo tới khi `gate` mở — dùng để test run đang chạy / cancel."""

    def __init__(self) -> None:
        self.gate = asyncio.Event()
        self.entered = asyncio.Event()

    @property
    def name(self) -> AgentName:
        return AgentName.CODEX

    @property
    def capabilities(self) -> frozenset[Capability]:
        return _CODEX_CAPS

    async def invoke(self, request: AgentRequest) -> AsyncIterator[AgentChunk]:
        self.entered.set()
        await self.gate.wait()
        yield AgentChunk(kind="result", result=_PLAN_RESULT)


def _project(tmp_path: Path) -> Path:
    """Scaffold project thật: `.agent-loop/workflow.yaml` + `prompts/*.md`."""
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    shutil.copy(_TEMPLATES / "workflow.yaml", runtime / "workflow.yaml")
    shutil.copytree(_TEMPLATES / "prompts", tmp_path / "prompts")
    return tmp_path


def _config(*, auto_accept: bool = True) -> AppConfig:
    """Config tối thiểu: 1 check, auto-accept plan tuỳ ca."""
    return AppConfig(
        checks=[CheckConfig(name="lint", command=["true"], required=True)],
        limits=LimitsConfig(
            max_review_iterations=3, max_check_retries=2, auto_accept_plan=auto_accept
        ),
    )


def _wire(
    tmp_path: Path,
    *,
    codex_turns: Sequence[Sequence[AgentChunk]],
    claude_turns: Sequence[Sequence[AgentChunk]],
    exit_codes: Sequence[int] = (0,),
    auto_accept: bool = True,
    planner: object | None = None,
) -> tuple[Container, AgentLoopApp, _FakeRunner]:
    """Container thật + adapter/runner giả; App qua `build_app` (composition root)."""
    container = build(_config(auto_accept=auto_accept), _project(tmp_path))
    runner = _FakeRunner(exit_codes)
    codex = planner if planner is not None else FakeAdapter(
        codex_turns, name=AgentName.CODEX, capabilities=_CODEX_CAPS
    )
    claude = FakeAdapter(claude_turns, name=AgentName.CLAUDE, capabilities=_CLAUDE_CAPS)
    container.process_runner = runner
    container.build_codex_adapter = lambda: codex  # type: ignore[method-assign]
    container.build_claude_adapter = lambda: claude  # type: ignore[method-assign]
    app = build_app(container)
    return container, app, runner


def _happy(tmp_path: Path, **kwargs: object) -> tuple[Container, AgentLoopApp, _FakeRunner]:
    """Kịch bản happy path: plan → implement → checks pass → review approved."""
    return _wire(
        tmp_path,
        codex_turns=[_plan_turn(), _review_turn()],
        claude_turns=[_impl_turn()],
        **kwargs,  # type: ignore[arg-type]
    )


async def _submit(pilot: object, text: str) -> None:
    """Nhập text vào GoalInput như người dùng thật rồi Enter."""
    app = pilot.app  # type: ignore[attr-defined]
    app.goal_input.focus()
    await pilot.pause()  # type: ignore[attr-defined]
    await pilot.press(*text)  # type: ignore[attr-defined]
    await pilot.press("enter")  # type: ignore[attr-defined]
    await pilot.pause()  # type: ignore[attr-defined]


_ACTION_KEYS = {"approve": "ctrl+p", "continue": "ctrl+r", "abort": "ctrl+b"}


async def _action(pilot: object, name: str) -> None:
    """Kích hoạt action WAITING_FOR_USER bằng KEY THẬT (P10-005A).

    Trước P10-005A phải gọi `run_action` vì ctrl+a/ctrl+x bị `Input` của Textual
    chiếm. Bindings mới (ctrl+p/ctrl+r/ctrl+b + `priority=True`) nổi lên tới App
    ngay cả khi `GoalInput` đang focus, nên test đi đúng đường người dùng thật.
    """
    await pilot.press(_ACTION_KEYS[name])  # type: ignore[attr-defined]
    await pilot.pause()  # type: ignore[attr-defined]


def _runner_of(app: AgentLoopApp) -> GoalRunner:
    """GoalRunner đang gắn với App (callback `on_goal` là `runner.submit`)."""
    submit = app._on_goal
    assert submit is not None
    runner = submit.__self__  # type: ignore[attr-defined]
    assert isinstance(runner, GoalRunner)
    return runner


async def _events_of(container: Container, session_id: str) -> list[Event]:
    return [event async for event in container.event_store.read(session_id)]


# ══════════════════════════════════════════════════════════════════════════
# 2. Happy path E2E
# ══════════════════════════════════════════════════════════════════════════
async def test_happy_path_reaches_done(tmp_path: Path) -> None:
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "build a thing")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
    assert runner.last_error is None, runner.last_error
    assert runner.session is not None
    assert runner.session.state is State.DONE


async def test_happy_path_persisted_snapshot_is_done(tmp_path: Path) -> None:
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
    assert runner.session is not None
    loaded = await container.state_repository.load(runner.session.id)
    assert loaded is not None
    assert loaded.state is State.DONE


async def test_happy_path_event_seq_strictly_increasing(tmp_path: Path) -> None:
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
    assert runner.session is not None
    seqs = [event.seq for event in await _events_of(container, runner.session.id)]
    assert seqs, "no events persisted"
    assert seqs == sorted(seqs)
    assert len(seqs) == len(set(seqs))
    assert all(b - a == 1 for a, b in zip(seqs, seqs[1:], strict=False))


async def test_happy_path_saves_plan_artifact(tmp_path: Path) -> None:
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
    assert runner.session is not None
    artifacts = ArtifactManager(container.workspace, runner.session.id)
    plan = artifacts.latest(ArtifactKind.PLAN)
    assert plan is not None
    assert plan.path.exists()


async def test_happy_path_saves_review_artifact(tmp_path: Path) -> None:
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
    assert runner.session is not None
    artifacts = ArtifactManager(container.workspace, runner.session.id)
    review = artifacts.latest(ArtifactKind.REVIEW)
    assert review is not None
    assert review.path.exists()


async def test_persisted_review_carries_orchestration_metadata(tmp_path: Path) -> None:
    """Artifact ghi ra đĩa mang metadata do parser/orchestrator lắp (P10-008C).

    Payload agent chỉ có verdict+comments; ba field còn lại phải tới từ runtime.
    """
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
    assert runner.session is not None
    artifacts = ArtifactManager(container.workspace, runner.session.id)
    saved = artifacts.latest(ArtifactKind.REVIEW)
    assert saved is not None
    payload = json.loads(saved.path.read_text(encoding="utf-8"))
    assert len(payload["id"]) == 32  # uuid4().hex, không phải "r1" của fixture cũ
    assert payload["iteration"] == 0  # session.review_iteration lúc review chạy
    assert datetime.fromisoformat(payload["created_at"]).tzinfo is not None
    assert payload["verdict"] == "approved"  # phần agent thật sự sở hữu


async def test_happy_path_view_model_reaches_done(tmp_path: Path) -> None:
    _, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        assert app.view_model.phase is State.DONE
        assert app.view_model.running_agent is None  # terminal clears agent


async def test_happy_path_timeline_contains_all_events(tmp_path: Path) -> None:
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        timeline_seqs = [node.seq for node in app.view_model.timeline]
        rows = app.timeline_panel.row_count
        runner = _runner_of(app)
    assert runner.session is not None
    stored = [event.seq for event in await _events_of(container, runner.session.id)]
    assert timeline_seqs == stored
    assert rows == len(stored)


async def test_happy_path_state_badge_renders_done(tmp_path: Path) -> None:
    _, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        assert render_state(app.view_model) == f"Phase: {State.DONE.value}"


async def test_app_and_orchestrator_share_same_event_bus(tmp_path: Path) -> None:
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
    assert app.event_bus is container.event_bus
    assert runner.orchestrator is not None
    assert runner.orchestrator._event_bus is app.event_bus


async def test_happy_path_runs_checks_through_process_runner(tmp_path: Path) -> None:
    _, app, runner_double = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
    assert runner_double.spawns == [["true"]]  # offline: chỉ lệnh check kịch bản


# ══════════════════════════════════════════════════════════════════════════
# 3. WAITING_FOR_USER E2E
# ══════════════════════════════════════════════════════════════════════════
def _pausing(tmp_path: Path) -> tuple[Container, AgentLoopApp, _FakeRunner]:
    """auto_accept=False → sau planning dừng ở WAITING_FOR_USER."""
    return _wire(
        tmp_path,
        codex_turns=[_plan_turn(), _review_turn()],
        claude_turns=[_impl_turn()],
        auto_accept=False,
    )


async def test_reaches_waiting_for_user(tmp_path: Path) -> None:
    container, app, _ = _pausing(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
        assert app.view_model.phase is State.WAITING_FOR_USER
    assert runner.session is not None
    assert runner.session.state is State.WAITING_FOR_USER
    loaded = await container.state_repository.load(runner.session.id)
    assert loaded is not None and loaded.state is State.WAITING_FOR_USER


async def test_approve_resumes_execution(tmp_path: Path) -> None:
    _, app, _ = _pausing(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
        await _action(pilot, "approve")
        await app.workers.wait_for_complete()
    assert runner.last_error is None, runner.last_error
    assert runner.session is not None
    assert runner.session.state is State.DONE  # approve → IMPLEMENTING → … → DONE


async def test_continue_resumes_execution(tmp_path: Path) -> None:
    _, app, _ = _pausing(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
        await _action(pilot, "continue")
        await app.workers.wait_for_complete()
    assert runner.last_error is None, runner.last_error
    assert runner.session is not None
    assert runner.session.state is State.DONE


async def test_abort_reaches_failed(tmp_path: Path) -> None:
    container, app, _ = _pausing(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
        await _action(pilot, "abort")
        await app.workers.wait_for_complete()
        assert app.view_model.phase is State.FAILED
    assert runner.session is not None
    assert runner.session.state is State.FAILED
    loaded = await container.state_repository.load(runner.session.id)
    assert loaded is not None and loaded.state is State.FAILED


async def test_injected_instruction_persisted_then_merged(tmp_path: Path) -> None:
    container, app, _ = _pausing(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
        assert runner.session is not None
        session_id = runner.session.id

        # inject: enqueue + persist, session vẫn WAITING_FOR_USER.
        await _submit(pilot, "!tighten the loop")
        await app.workers.wait_for_complete()
        pending = await container.state_repository.load(session_id)
        assert pending is not None
        assert [i.text for i in pending.pending_instructions] == ["tighten the loop"]
        assert pending.state is State.WAITING_FOR_USER

        # boundary kế tiếp (approve → implement) drain + merge instruction.
        await _action(pilot, "approve")
        await app.workers.wait_for_complete()

    stored = await container.state_repository.load(session_id)
    assert stored is not None
    assert stored.pending_instructions == []
    types = [event.type for event in await _events_of(container, session_id)]
    assert EventType.INSTRUCTION_ENQUEUED in types
    assert EventType.INSTRUCTION_MERGED in types


async def test_user_action_without_paused_session_is_ignored(tmp_path: Path) -> None:
    _, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        runner = _runner_of(app)
        for key in ("ctrl+p", "ctrl+r", "ctrl+b"):
            await pilot.press(key)
        await pilot.pause()
        assert runner.orchestrator is None
        assert runner.session is None
        assert runner.busy is False
        assert runner.last_error is None
        assert app.view_model.phase is State.IDLE


# ══════════════════════════════════════════════════════════════════════════
# 4. Runtime boundaries
# ══════════════════════════════════════════════════════════════════════════
async def test_second_goal_while_running_is_rejected(tmp_path: Path) -> None:
    blocking = _BlockingAdapter()
    _, app, _ = _wire(
        tmp_path,
        codex_turns=[],
        claude_turns=[_impl_turn()],
        planner=blocking,
    )
    async with app.run_test() as pilot:
        await _submit(pilot, "first")
        await asyncio.wait_for(blocking.entered.wait(), timeout=2)
        runner = _runner_of(app)
        first_session = runner.session
        assert runner.busy is True

        await _submit(pilot, "second")
        await pilot.pause()
        assert runner.session is first_session  # không mở run thứ hai
        assert len([w for w in app.workers]) == 1

        blocking.gate.set()
        await app.workers.wait_for_complete()


async def test_only_one_orchestration_worker_per_goal(tmp_path: Path) -> None:
    blocking = _BlockingAdapter()
    _, app, _ = _wire(
        tmp_path, codex_turns=[], claude_turns=[_impl_turn()], planner=blocking
    )
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await asyncio.wait_for(blocking.entered.wait(), timeout=2)
        assert len([w for w in app.workers]) == 1
        blocking.gate.set()
        await app.workers.wait_for_complete()
        assert len([w for w in app.workers]) == 0


async def test_completed_run_permits_new_goal(tmp_path: Path) -> None:
    _, app, _ = _wire(
        tmp_path,
        codex_turns=[_plan_turn(), _review_turn(), _plan_turn(), _review_turn()],
        claude_turns=[_impl_turn(), _impl_turn()],
        exit_codes=(0, 0),
    )
    async with app.run_test() as pilot:
        await _submit(pilot, "first")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
        first = runner.session
        assert first is not None and first.state is State.DONE

        await _submit(pilot, "second")
        await app.workers.wait_for_complete()
        second = runner.session
    # Goal thứ hai ĐƯỢC nhận (busy đã hạ), tạo session MỚI và chạy tới DONE.
    # P10-005A: `App.reset_view()` thay `Timeline` trong builder TRƯỚC khi phát
    # `on_goal`, nên event đầu của session hai không còn đụng `session_id` mà
    # Timeline cũ đã ghim (trước đây DomainError trong subscriber làm vỡ
    # `Orchestrator._emit` và run hai đứng ở IDLE).
    assert second is not None
    assert second.id != first.id
    assert second.state is State.DONE
    assert runner.last_error is None, runner.last_error


async def test_second_run_timeline_holds_only_second_session(tmp_path: Path) -> None:
    """Sau reset, timeline chỉ chứa event của session đang chạy (P10-005A)."""
    container, app, _ = _wire(
        tmp_path,
        codex_turns=[_plan_turn(), _review_turn(), _plan_turn(), _review_turn()],
        claude_turns=[_impl_turn(), _impl_turn()],
        exit_codes=(0, 0),
    )
    async with app.run_test() as pilot:
        await _submit(pilot, "first")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
        first = runner.session
        assert first is not None
        first_count = len(app.view_model.timeline)

        await _submit(pilot, "second")
        await app.workers.wait_for_complete()
        second = runner.session
        assert second is not None
        nodes = app.view_model.timeline
        rows = app.timeline_panel.row_count

    second_seqs = [event.seq for event in await _events_of(container, second.id)]
    assert [node.seq for node in nodes] == second_seqs
    assert rows == len(second_seqs)
    # Không phải "cộng dồn hai session": timeline mới không dài hơn tổng hai run.
    assert len(nodes) < first_count + len(second_seqs)
    assert app.view_model.phase is State.DONE


async def test_new_goal_clears_previous_view_before_run(tmp_path: Path) -> None:
    """`reset_view()` chạy TRƯỚC callback: view trung tính khi run mới bắt đầu."""
    blocking = _BlockingAdapter()
    _, app, _ = _wire(
        tmp_path,
        codex_turns=[_plan_turn(), _review_turn()],
        claude_turns=[_impl_turn()],
    )
    async with app.run_test() as pilot:
        await _submit(pilot, "first")
        await app.workers.wait_for_complete()
        assert app.view_model.phase is State.DONE
        assert app.view_model.timeline != []

        # Chặn planner của run hai để quan sát view NGAY sau khi submit.
        _runner_of(app)._container.build_codex_adapter = lambda: blocking  # type: ignore[method-assign]
        await _submit(pilot, "second")
        assert app.view_model.timeline != []  # đã có event của session mới
        seqs = [node.seq for node in app.view_model.timeline]
        assert seqs == sorted(seqs)
        assert min(seqs) == 1  # đánh số lại từ đầu ⇒ Timeline mới

        blocking.gate.set()
        await app.workers.wait_for_complete()


async def test_cancellation_leaves_no_leaked_worker(tmp_path: Path) -> None:
    blocking = _BlockingAdapter()
    _, app, _ = _wire(
        tmp_path, codex_turns=[], claude_turns=[_impl_turn()], planner=blocking
    )
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await asyncio.wait_for(blocking.entered.wait(), timeout=2)
        runner = _runner_of(app)
        assert runner.busy is True

        app.workers.cancel_all()
        await pilot.pause()

        assert len([w for w in app.workers]) == 0
        assert runner.busy is False  # finally hạ cờ → goal mới nhận được


async def test_duplicate_seq_does_not_duplicate_rows(tmp_path: Path) -> None:
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
        assert runner.session is not None
        before_nodes = len(app.view_model.timeline)
        before_rows = app.timeline_panel.row_count

        stored = await _events_of(container, runner.session.id)
        await container.event_bus.publish(stored[-1])  # replay seq đã thấy
        await pilot.pause()

        assert len(app.view_model.timeline) == before_nodes
        assert app.timeline_panel.row_count == before_rows


async def test_mixed_session_event_fails_loudly_without_corrupting_view(
    tmp_path: Path,
) -> None:
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        snapshot = app.view_model

        foreign = Event(
            seq=9999,
            session_id="some-other-session",
            type=EventType.AGENT_OUTPUT,
            timestamp=datetime(2026, 7, 22, 12, 0, tzinfo=UTC),
            payload={},
        )
        with pytest.raises(DomainError):
            await container.event_bus.publish(foreign)

        assert app.view_model is snapshot  # ViewModel cũ nguyên vẹn
        assert app.view_model.phase is State.DONE


async def test_malformed_state_changed_fails_loudly(tmp_path: Path) -> None:
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        runner = _runner_of(app)
        assert runner.session is not None
        snapshot = app.view_model

        malformed = Event(
            seq=9999,
            session_id=runner.session.id,
            type=EventType.STATE_CHANGED,
            timestamp=datetime(2026, 7, 22, 12, 0, tzinfo=UTC),
            payload={"src": "done", "dst": "not-a-state"},
        )
        with pytest.raises(DomainError):
            await container.event_bus.publish(malformed)

        assert app.view_model is snapshot
        assert app.view_model.phase is State.DONE


# ══════════════════════════════════════════════════════════════════════════
# 5. Composition cleanup
# ══════════════════════════════════════════════════════════════════════════
def test_main_builds_app_through_container(tmp_path: Path) -> None:
    """`build_app` phải đi qua `Container.build_app` (composition root duy nhất)."""
    container = build(_config(), _project(tmp_path))
    seen: list[AgentLoopApp] = []
    original = Container.build_app

    def spy(self: Container, *args: object, **kwargs: object) -> AgentLoopApp:
        app = original(self, *args, **kwargs)  # type: ignore[arg-type]
        seen.append(app)
        return app

    Container.build_app = spy  # type: ignore[method-assign]
    try:
        app = build_app(container)
    finally:
        Container.build_app = original  # type: ignore[method-assign]
    assert seen == [app]
    assert app.event_bus is container.event_bus


def test_container_build_app_wires_all_callbacks(tmp_path: Path) -> None:
    container = build(_config(), _project(tmp_path))
    app = build_app(container)
    assert app._on_goal is not None
    assert app._on_approve is not None
    assert app._on_continue is not None
    assert app._on_abort is not None
    assert app._on_inject is not None


# ══════════════════════════════════════════════════════════════════════════
# 6. Error surface (P10-006)
# ══════════════════════════════════════════════════════════════════════════
def _project_without_workflow(tmp_path: Path) -> Path:
    """Project THIẾU `.agent-loop/workflow.yaml` (prompts vẫn có)."""
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    shutil.copytree(_TEMPLATES / "prompts", tmp_path / "prompts")
    return tmp_path


def _wire_without_workflow(tmp_path: Path) -> tuple[Container, AgentLoopApp]:
    container = build(_config(), _project_without_workflow(tmp_path))
    container.process_runner = _FakeRunner((0,))
    container.build_codex_adapter = lambda: FakeAdapter(  # type: ignore[method-assign]
        [_plan_turn()], name=AgentName.CODEX, capabilities=_CODEX_CAPS
    )
    container.build_claude_adapter = lambda: FakeAdapter(  # type: ignore[method-assign]
        [_impl_turn()], name=AgentName.CLAUDE, capabilities=_CLAUDE_CAPS
    )
    return container, build_app(container)


async def test_missing_workflow_shows_visible_error(tmp_path: Path) -> None:
    """workflow.yaml thiếu → KHÔNG im lặng: StateBadge hiện ERROR (rule 7)."""
    _, app = _wire_without_workflow(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.error is not None
        assert "Workflow file not found" in app.error
        assert str(app.state_badge.render()).startswith("ERROR: ")


async def test_missing_workflow_error_names_domain_error(tmp_path: Path) -> None:
    _, app = _wire_without_workflow(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.error is not None
        assert app.error.startswith("DomainError: ")


async def test_missing_workflow_leaves_view_model_neutral(tmp_path: Path) -> None:
    """Lỗi render KHÔNG chạm read-model: ViewModel/Timeline vẫn trung tính."""
    _, app = _wire_without_workflow(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.view_model.phase is State.IDLE
        assert app.view_model.timeline == []
        assert app.timeline_panel.row_count == 0


async def test_missing_workflow_emits_no_event(tmp_path: Path) -> None:
    """Lỗi UI KHÔNG đi qua EventBus (rule 2)."""
    container, app = _wire_without_workflow(tmp_path)
    seen: list[Event] = []

    async def spy(event: Event) -> None:
        seen.append(event)

    container.event_bus.subscribe(spy)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.error is not None
        assert seen == []


async def test_error_surface_writes_nothing_to_disk(tmp_path: Path) -> None:
    """Chuỗi lỗi là TẠM: không file nào chứa nó (không persist)."""
    _, app = _wire_without_workflow(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.error is not None
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert "ERROR:" not in path.read_text(encoding="utf-8", errors="ignore")


async def test_repeated_identical_failures_stay_stable(tmp_path: Path) -> None:
    """Hai goal lỗi giống nhau → thông điệp giống nhau, không nhân bản/không kẹt."""
    _, app = _wire_without_workflow(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "first")
        await app.workers.wait_for_complete()
        await pilot.pause()
        first = app.error

        await _submit(pilot, "second")
        await app.workers.wait_for_complete()
        await pilot.pause()
        second = app.error

    assert first is not None
    assert second == first
    assert str(app.state_badge.render()).count("ERROR:") == 1


async def test_successful_run_after_failure_clears_error(tmp_path: Path) -> None:
    """Chuỗi lỗi → thành công: goal mới xóa lỗi và chạy tới DONE (rule 3)."""
    container = build(_config(), _project_without_workflow(tmp_path))
    container.process_runner = _FakeRunner((0,))
    container.build_codex_adapter = lambda: FakeAdapter(  # type: ignore[method-assign]
        [_plan_turn(), _review_turn()], name=AgentName.CODEX, capabilities=_CODEX_CAPS
    )
    container.build_claude_adapter = lambda: FakeAdapter(  # type: ignore[method-assign]
        [_impl_turn()], name=AgentName.CLAUDE, capabilities=_CLAUDE_CAPS
    )
    app = build_app(container)

    async with app.run_test() as pilot:
        await _submit(pilot, "will fail")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.error is not None

        # Sửa nguyên nhân: đặt workflow.yaml vào đúng chỗ rồi thử lại.
        shutil.copy(_TEMPLATES / "workflow.yaml", tmp_path / ".agent-loop" / "workflow.yaml")

        await _submit(pilot, "will pass")
        await app.workers.wait_for_complete()
        await pilot.pause()
        runner = _runner_of(app)

    assert app.error is None
    assert runner.session is not None
    assert runner.session.state is State.DONE
    assert render_state(app.view_model) == "Phase: done"
    assert str(app.state_badge.render()) == "Phase: done"


async def test_happy_path_never_shows_error(tmp_path: Path) -> None:
    """Run thành công: `error` là None, StateBadge y như trước (rule 6)."""
    _, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.error is None
        assert str(app.state_badge.render()) == render_state(app.view_model)


async def test_error_does_not_block_later_user_actions(tmp_path: Path) -> None:
    """Lỗi rồi → runner vẫn nhận goal mới (busy đã hạ, không kẹt — R1)."""
    _, app = _wire_without_workflow(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        runner = _runner_of(app)
        assert runner.busy is False
        assert app.error is not None


# ══════════════════════════════════════════════════════════════════════════
# 7. Shipped prompt contract → transport → domain parser (P10-011, DEF-1)
# ══════════════════════════════════════════════════════════════════════════
#
# Smoke P10-010 (DEF-1) hỏng ở đúng chỗ KHÔNG test nào phủ: template *mô tả*
# output bằng prose, nên agent trả prose và `json.loads` tầng hai chết. Test cũ
# dùng payload viết tay nên vẫn xanh — payload đó không đến từ template.
#
# Các test dưới đóng vòng lặp đó OFFLINE: lấy chuỗi hợp đồng JSON *ngay trong
# template đóng gói*, đẩy qua adapter THẬT (transport parser) rồi qua parser
# domain THẬT. Không gọi CLI, không subprocess: dòng stdout do fake runner phát.
# Nếu ai sửa template làm lệch hợp đồng, các test này đỏ ngay.

_CONTRACT_STUBS: dict[str, str] = {
    "goal": "G",
    "decisions": "D",
    "diff": "DIFF",
    "spec": "SPEC",
    "task": "T",
    "plan": "P",
    "review_comments": "RC",
    "checks": "C",
}


def _rendered_shipped(template_id: str, declared: tuple[str, ...]) -> str:
    """Render template ĐÓNG GÓI (không phải bản copy trong tmp_path)."""
    return PromptManager(_TEMPLATES / "prompts").render(
        template_id, **{name: _CONTRACT_STUBS[name] for name in declared}
    )


def _contract_line(rendered: str, prefix: str) -> str:
    """Lấy dòng hợp đồng JSON trong prompt (dòng duy nhất bắt đầu bằng `prefix`)."""
    lines = [line for line in rendered.splitlines() if line.startswith(prefix)]
    assert len(lines) == 1, f"expected exactly one contract line for {prefix!r}"
    return lines[0]


class _LineRunner:
    """ProcessRunner giả phát ĐÚNG các dòng stdout cho trước rồi exit 0.

    Khác `_FakeRunner`: ở đây nội dung dòng là dữ liệu của test (bản ghi JSONL /
    stream-json), vì mục đích là chạy transport parser thật trên đúng chuỗi mà
    template yêu cầu agent trả về.
    """

    def __init__(self, lines: Sequence[str]) -> None:
        self._lines = list(lines)

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        return self._stream()

    async def _stream(self) -> AsyncIterator[ProcessEvent]:
        for line in self._lines:
            yield ProcessEvent(kind="stdout", line=line)
        yield ProcessEvent(kind="exit", exit_code=0)


def _codex_jsonl(payload: str) -> list[str]:
    """Bọc `payload` thành JSONL Codex thật: agent_message rồi turn.completed."""
    return [
        json.dumps({"type": "thread.started", "thread_id": "t-0"}),
        json.dumps({"type": "turn.started"}),
        json.dumps(
            {
                "type": "item.completed",
                "item": {"id": "item_0", "type": "agent_message", "text": payload},
            }
        ),
        json.dumps({"type": "turn.completed"}),
    ]


def _claude_stream_json(payload: str) -> list[str]:
    """Bọc `payload` thành stream-json Claude thật: system/init rồi result."""
    return [
        json.dumps({"type": "system", "subtype": "init", "session_id": "s-0"}),
        json.dumps(
            {"type": "result", "subtype": "success", "is_error": False, "result": payload}
        ),
    ]


def _plan_contract_payload() -> str:
    """Instance JSON hợp lệ theo ĐÚNG hợp đồng planner.md yêu cầu."""
    rendered = _rendered_shipped("planner", ("goal", "decisions"))
    contract = _contract_line(rendered, '{"summary"')
    # Hợp đồng in ra là schema (giá trị là tên kiểu); thay bằng giá trị thật cùng shape.
    assert '"summary": "string"' in contract
    assert '"tasks": [{"id": "string", "title": "string", "detail": "string"}]' in contract
    return json.dumps(
        {"summary": "s", "tasks": [{"id": "t1", "title": "T", "detail": "d"}]}
    )


async def test_shipped_planner_contract_parses_through_codex_transport(
    tmp_path: Path,
) -> None:
    """Hợp đồng planner → JSONL Codex thật → CodexAdapter → `Plan`. Không heuristic."""
    from agent_loop.core.plan_parser import collect_plan_result, parse_plan_result
    from agent_loop.infra.agents.codex_adapter import CodexAdapter

    adapter = CodexAdapter(_LineRunner(_codex_jsonl(_plan_contract_payload())))
    result = await collect_plan_result(
        adapter.invoke(
            AgentRequest(role=Capability.PLAN, prompt="p", working_dir=tmp_path)
        )
    )
    plan = parse_plan_result(result)
    assert plan.summary == "s"
    assert [t.id for t in plan.tasks] == ["t1"]
    assert plan.created_by is AgentName.CODEX  # default runtime, agent không gửi


async def test_shipped_review_contract_parses_through_codex_transport(
    tmp_path: Path,
) -> None:
    """Hợp đồng review → JSONL Codex thật → `Review`, metadata do runtime lắp."""
    from agent_loop.core.review_parser import collect_review_result, parse_review_result
    from agent_loop.infra.agents.codex_adapter import CodexAdapter

    rendered = _rendered_shipped("review", ("diff", "spec", "decisions"))
    contract = _contract_line(rendered, '{"verdict"')
    assert '"verdict": "approved | changes_requested"' in contract
    payload = json.dumps(
        {
            "verdict": "changes_requested",
            "comments": [
                {"severity": "block", "file": "a.py", "line": 3, "body": "fix this"}
            ],
        }
    )
    adapter = CodexAdapter(_LineRunner(_codex_jsonl(payload)))
    result = await collect_review_result(
        adapter.invoke(
            AgentRequest(role=Capability.REVIEW, prompt="p", working_dir=tmp_path)
        )
    )
    review = parse_review_result(result, iteration=7)
    assert review.verdict.value == "changes_requested"
    assert [c.severity for c in review.comments] == ["block"]
    # Metadata điều phối: parser cấp id/created_at, caller cấp iteration (P10-008C).
    assert len(review.id) == 32
    assert review.iteration == 7
    assert review.created_at.tzinfo is not None
    assert review.reviewer is AgentName.CODEX


@pytest.mark.parametrize("template_id", ["implement", "fix"])
async def test_shipped_implement_contract_parses_through_claude_transport(
    tmp_path: Path, template_id: str
) -> None:
    """`{"status": "ok"}` của implement/fix → stream-json thật → result dict."""
    from agent_loop.infra.agents.claude_adapter import ClaudeAdapter

    declared = {
        "implement": ("task", "plan", "decisions"),
        "fix": ("review_comments", "checks", "decisions"),
    }[template_id]
    rendered = _rendered_shipped(template_id, declared)
    payload = _contract_line(rendered, '{"status"')
    assert json.loads(payload) == {"status": "ok"}

    adapter = ClaudeAdapter(_LineRunner(_claude_stream_json(payload)))
    chunks = [
        chunk
        async for chunk in adapter.invoke(
            AgentRequest(role=Capability.IMPLEMENT, prompt="p", working_dir=tmp_path)
        )
    ]
    results = [c for c in chunks if c.kind == "result"]
    assert len(results) == 1  # hợp đồng single-result giữ nguyên
    assert results[0].result == {"status": "ok"}
    assert not [c for c in chunks if c.kind == "error"]


@pytest.mark.parametrize("template_id", ["implement", "fix", "review"])
async def test_shipped_spec_change_contract_is_recognised(
    tmp_path: Path, template_id: str
) -> None:
    """Tín hiệu spec-change trong template khớp ĐÚNG khóa consumer đọc (`type`)."""
    from agent_loop.infra.agents.claude_adapter import ClaudeAdapter

    declared = {
        "implement": ("task", "plan", "decisions"),
        "fix": ("review_comments", "checks", "decisions"),
        "review": ("diff", "spec", "decisions"),
    }[template_id]
    rendered = _rendered_shipped(template_id, declared)
    payload = _contract_line(rendered, '{"type": "spec_change_required"')
    parsed = json.loads(payload.replace("<reason>", "locked decision 4 blocks this"))
    # Orchestrator so `result.get("type") == "spec_change_required"` rồi đọc `detail`.
    assert parsed["type"] == "spec_change_required"
    assert parsed["detail"]

    adapter = ClaudeAdapter(_LineRunner(_claude_stream_json(json.dumps(parsed))))
    results = [
        chunk
        async for chunk in adapter.invoke(
            AgentRequest(role=Capability.IMPLEMENT, prompt="p", working_dir=tmp_path)
        )
        if chunk.kind == "result"
    ]
    assert len(results) == 1
    assert results[0].result is not None
    assert results[0].result["type"] == "spec_change_required"


async def test_shipped_planner_contract_has_no_markdown_fence(tmp_path: Path) -> None:
    """Hợp đồng in trong template vẫn là JSON TRẦN — template không được dạy fence.

    Vẫn chốt nguyên nhân DEF-1: nếu ai bọc lại ví dụ trong ```json thì test đỏ.
    Phần "fence làm parse chết" đã chuyển sang test dưới (P10-014 nay dung nạp).
    """
    rendered = _rendered_shipped("planner", ("goal", "decisions"))
    contract = _contract_line(rendered, '{"summary"')
    assert "```" not in contract
    assert json.loads(contract)  # hợp đồng tự nó parse được, không cần chuẩn hoá


async def test_fenced_planner_payload_now_parses_end_to_end(tmp_path: Path) -> None:
    """DEF-4: model thật bọc ```json quanh payload đúng → phải ra result, không lỗi.

    Đi qua transport Codex thật + `collect_plan_result` thật: chuẩn hoá nằm ngay
    trước `json.loads` tầng hai nên toàn bộ chuỗi phía sau không biết có fence —
    dict thu được PHẢI trùng khít bản JSON trần.
    """
    from agent_loop.core.plan_parser import collect_plan_result
    from agent_loop.infra.agents.codex_adapter import CodexAdapter

    fenced = f"```json\n{_plan_contract_payload()}\n```"
    adapter = CodexAdapter(_LineRunner(_codex_jsonl(fenced)))
    result = await collect_plan_result(
        adapter.invoke(
            AgentRequest(role=Capability.PLAN, prompt="p", working_dir=tmp_path)
        )
    )
    assert result == json.loads(_plan_contract_payload())


async def test_prose_wrapped_planner_payload_still_fails(tmp_path: Path) -> None:
    """Chuẩn hoá KHÔNG phải markdown parser: prose quanh fence vẫn là lỗi như cũ."""
    from agent_loop.core.plan_parser import collect_plan_result
    from agent_loop.infra.agents.codex_adapter import CodexAdapter

    chatty = f"Here is the plan:\n\n```json\n{_plan_contract_payload()}\n```\n\nEnjoy!"
    adapter = CodexAdapter(_LineRunner(_codex_jsonl(chatty)))
    with pytest.raises(DomainError) as exc:
        await collect_plan_result(
            adapter.invoke(
                AgentRequest(role=Capability.PLAN, prompt="p", working_dir=tmp_path)
            )
        )
    assert "invalid result JSON" in str(exc.value)


# ══════════════════════════════════════════════════════════════════════════
# 8. policy_snapshot phản ánh policy ĐƯỢC THỰC THI (P10-012, DEF-2)
# ══════════════════════════════════════════════════════════════════════════
#
# Smoke P10-010 (DEF-2): `policy.yaml` đặt `allow_shell: false` nhưng
# `session.json` vẫn ghi `allow_shell: true`, vì `create()` dump `PolicyConfig()`
# mặc định thay vì policy Container đã nạp. Bản ghi audit nói NGƯỢC LẠI policy mà
# `PolicyEngine` thực thi — dạng lỗi tệ nhất cho một event-sourced audit trail.
#
# Các test dưới đi qua Container THẬT + PolicyLoader THẬT + file `policy.yaml`
# thật trên `tmp_path`, rồi so bản ghi trên đĩa với quyết định của engine.

_RESTRICTIVE_POLICY = """\
policy:
  allow_git_commit: false
  allow_git_push: false
  allow_delete: false
  allow_network: false
  allow_shell: false
  allow_write_file: false
"""


def _project_with_policy(tmp_path: Path, policy_yaml: str) -> Path:
    """Scaffold project thật kèm `.agent-loop/policy.yaml` do test chỉ định."""
    project = _project(tmp_path)
    (project / ".agent-loop" / "policy.yaml").write_text(policy_yaml, encoding="utf-8")
    return project


async def test_policy_snapshot_records_loaded_policy_not_defaults(tmp_path: Path) -> None:
    """DEF-2 regression: snapshot phải mang giá trị TỪ FILE, không phải default."""
    container = build(_config(), _project_with_policy(tmp_path, _RESTRICTIVE_POLICY))
    session = await container.build_session_service().create(
        "g", container.project_dir, container.config
    )
    # Default là True cho cả hai cờ → nếu vẫn dump default, hai assert này đỏ.
    assert session.policy_snapshot["allow_shell"] is False
    assert session.policy_snapshot["allow_write_file"] is False


async def test_persisted_policy_snapshot_matches_enforced_policy(tmp_path: Path) -> None:
    """Bản ghi trên ĐĨA khớp đúng quyết định `PolicyEngine` đang thực thi."""
    container = build(_config(), _project_with_policy(tmp_path, _RESTRICTIVE_POLICY))
    session = await container.build_session_service().create(
        "g", container.project_dir, container.config
    )
    engine = container.build_policy_engine()
    on_disk = json.loads(
        container.workspace.state_path(session.id).read_text(encoding="utf-8")
    )
    snapshot = on_disk["policy_snapshot"]
    # Mỗi cờ trong snapshot phải khớp allow/deny thực tế của engine.
    assert snapshot["allow_shell"] == engine.check(PolicyAction.SHELL).allowed
    assert snapshot["allow_write_file"] == engine.check(PolicyAction.WRITE_FILE).allowed
    assert snapshot["allow_network"] == engine.check(PolicyAction.NETWORK).allowed
    assert snapshot["allow_delete"] == engine.check(PolicyAction.DELETE).allowed
    assert snapshot["allow_git_commit"] == engine.check(PolicyAction.GIT_COMMIT).allowed
    assert snapshot["allow_git_push"] == engine.check(PolicyAction.GIT_PUSH).allowed


async def test_policy_snapshot_survives_create_load_round_trip(tmp_path: Path) -> None:
    """Snapshot đi qua `save`→`load` không đổi (nguồn chính khi resume)."""
    container = build(_config(), _project_with_policy(tmp_path, _RESTRICTIVE_POLICY))
    service = container.build_session_service()
    created = await service.create("g", container.project_dir, container.config)
    loaded = await service.load(created.id)
    assert loaded.policy_snapshot == created.policy_snapshot
    assert loaded.policy_snapshot["allow_shell"] is False


async def test_missing_policy_file_snapshots_defaults(tmp_path: Path) -> None:
    """Không có `policy.yaml` → default (PolicyLoader ruling 2), snapshot khớp default."""
    container = build(_config(), _project(tmp_path))  # không ghi policy.yaml
    session = await container.build_session_service().create(
        "g", container.project_dir, container.config
    )
    assert session.policy_snapshot == PolicyConfig().model_dump(mode="json")
    assert session.policy_snapshot["allow_shell"] is True


async def test_policy_snapshot_does_not_mutate_container_policy(tmp_path: Path) -> None:
    """`create` chỉ DUMP policy: object Container/engine dùng chung không bị sửa."""
    container = build(_config(), _project_with_policy(tmp_path, _RESTRICTIVE_POLICY))
    before = container.policy_config.model_dump(mode="json")
    await container.build_session_service().create(
        "g", container.project_dir, container.config
    )
    assert container.policy_config.model_dump(mode="json") == before


async def test_full_run_persists_enforced_policy_snapshot(tmp_path: Path) -> None:
    """Chạy hết vòng lặp qua TUI: snapshot cuối vẫn là policy đã nạp, không default."""
    project = _project_with_policy(tmp_path, _RESTRICTIVE_POLICY)
    container = build(_config(), project)
    container.process_runner = _FakeRunner((0,))
    container.build_codex_adapter = lambda: FakeAdapter(  # type: ignore[method-assign]
        [_plan_turn(), _review_turn()], name=AgentName.CODEX, capabilities=_CODEX_CAPS
    )
    container.build_claude_adapter = lambda: FakeAdapter(  # type: ignore[method-assign]
        [_impl_turn()], name=AgentName.CLAUDE, capabilities=_CLAUDE_CAPS
    )
    app = build_app(container)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        runner = _runner_of(app)
    assert runner.session is not None
    on_disk = json.loads(
        container.workspace.state_path(runner.session.id).read_text(encoding="utf-8")
    )
    assert on_disk["policy_snapshot"]["allow_shell"] is False
    assert on_disk["policy_snapshot"]["allow_write_file"] is False


# ══════════════════════════════════════════════════════════════════════════
# 9. POLICY_DENIED qua toàn chuỗi runtime (P10-013, DEF-3)
# ══════════════════════════════════════════════════════════════════════════
#
# Smoke P10-010 (DEF-3): `allow_shell: false` trong `policy.yaml` → deny ĐÚNG,
# nhưng event log chỉ ghi `error{}` trần nên không ai biết vì sao FAILED. Các test
# dưới đi qua Container THẬT + PolicyLoader THẬT + file `policy.yaml` thật, rồi
# đọc `events.jsonl` trên ĐĨA — đúng nơi khiếm khuyết bị phát hiện.

_DENY_SHELL_YAML = """\
policy:
  allow_shell: false
"""


def _deny_shell_project(tmp_path: Path) -> Path:
    """Project thật với `policy.yaml` chặn shell (checks sẽ bị deny)."""
    project = _project(tmp_path)
    (project / ".agent-loop" / "policy.yaml").write_text(
        _DENY_SHELL_YAML, encoding="utf-8"
    )
    return project


def _deny_shell_wire(tmp_path: Path) -> tuple[Container, AgentLoopApp]:
    """Container thật trên project bị deny shell; agent scripted tới bước checks."""
    container = build(_config(), _deny_shell_project(tmp_path))
    container.process_runner = _FakeRunner((0,))
    container.build_codex_adapter = lambda: FakeAdapter(  # type: ignore[method-assign]
        [_plan_turn(), _review_turn()], name=AgentName.CODEX, capabilities=_CODEX_CAPS
    )
    container.build_claude_adapter = lambda: FakeAdapter(  # type: ignore[method-assign]
        [_impl_turn()], name=AgentName.CLAUDE, capabilities=_CLAUDE_CAPS
    )
    return container, build_app(container)


async def _run_deny(tmp_path: Path) -> tuple[Container, AgentLoopApp, str]:
    container, app = _deny_shell_wire(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        session = _runner_of(app).session
    assert session is not None
    return container, app, session.id


async def test_denied_shell_emits_policy_denied_on_disk(tmp_path: Path) -> None:
    """Event log THẬT chứa POLICY_DENIED (trước P10-013 chỉ có `error{}`)."""
    container, _, session_id = await _run_deny(tmp_path)
    types = [e.type for e in await _events_of(container, session_id)]
    assert EventType.POLICY_DENIED in types


async def test_denied_shell_payload_names_the_action(tmp_path: Path) -> None:
    """Payload nói RÕ action nào bị chặn và vì sao — mục đích của DEF-3."""
    container, _, session_id = await _run_deny(tmp_path)
    denied = [
        e
        for e in await _events_of(container, session_id)
        if e.type is EventType.POLICY_DENIED
    ]
    assert len(denied) == 1
    assert denied[0].payload["action"] == PolicyAction.SHELL.value
    assert "denied by policy" in str(denied[0].payload["reason"])


async def test_denied_shell_ordering_denied_error_failed(tmp_path: Path) -> None:
    container, _, session_id = await _run_deny(tmp_path)
    events = await _events_of(container, session_id)
    tail = [e.type for e in events][-3:]
    assert tail == [EventType.POLICY_DENIED, EventType.ERROR, EventType.STATE_CHANGED]
    assert events[-1].payload["dst"] == State.FAILED.value


async def test_denied_shell_persisted_state_is_failed(tmp_path: Path) -> None:
    container, _, session_id = await _run_deny(tmp_path)
    snapshot = await container.build_state_repository().load(session_id)
    assert snapshot is not None
    assert snapshot.state is State.FAILED


async def test_denied_shell_seq_strictly_increasing(tmp_path: Path) -> None:
    container, _, session_id = await _run_deny(tmp_path)
    seqs = [e.seq for e in await _events_of(container, session_id)]
    assert seqs == list(range(1, len(seqs) + 1))


async def test_denied_shell_snapshot_matches_enforced_policy(tmp_path: Path) -> None:
    """P10-012 + P10-013 cùng nhau: snapshot ghi false VÀ log giải thích deny."""
    container, _, session_id = await _run_deny(tmp_path)
    snapshot = await container.build_state_repository().load(session_id)
    assert snapshot is not None
    assert snapshot.policy_snapshot["allow_shell"] is False
    types = [e.type for e in await _events_of(container, session_id)]
    assert EventType.POLICY_DENIED in types


async def test_denied_shell_view_model_reaches_failed(tmp_path: Path) -> None:
    """TUI hiển thị FAILED; POLICY_DENIED đi qua bus chung nên vào timeline."""
    container, app = _deny_shell_wire(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.view_model.phase is State.FAILED
        assert str(app.state_badge.render()) == "Phase: failed"


async def test_allowed_shell_emits_no_policy_denied(tmp_path: Path) -> None:
    """Không hồi quy: policy mặc định → DONE, log sạch."""
    container, app, _ = _happy(tmp_path)
    async with app.run_test() as pilot:
        await _submit(pilot, "goal")
        await app.workers.wait_for_complete()
        await pilot.pause()
        session = _runner_of(app).session
    assert session is not None
    assert session.state is State.DONE
    types = [e.type for e in await _events_of(container, session.id)]
    assert EventType.POLICY_DENIED not in types
