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
from agent_loop.domain.enums import AgentName, ArtifactKind, Capability, EventType, State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.events import Event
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


_ACTION_KEYS = {"approve": "ctrl+p", "continue": "ctrl+r", "abort": "ctrl+q"}


async def _action(pilot: object, name: str) -> None:
    """Kích hoạt action WAITING_FOR_USER bằng KEY THẬT (P10-005A).

    Trước P10-005A phải gọi `run_action` vì ctrl+a/ctrl+x bị `Input` của Textual
    chiếm. Bindings mới (ctrl+p/ctrl+r/ctrl+q + `priority=True`) nổi lên tới App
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
        for key in ("ctrl+p", "ctrl+r", "ctrl+q"):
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
