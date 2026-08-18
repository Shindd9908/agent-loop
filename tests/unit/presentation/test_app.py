"""Unit tests cho AgentLoopApp (P9-003D) — dùng Textual Pilot, không thêm dep.

Phủ (frozen rulings): app construct; 7 widget mount; subscribe bus đúng một chỗ;
một event publish → StateBadge cập nhật; timeline mọc theo event; trùng seq không
nhân dòng; submit goal phát callback (không gọi Orchestrator); placeholder của
ReviewPanel/ContextGauge sống sót; đúng một consumer (không worker phụ);
không import bị cấm.

P12-001: PLAN_PRODUCED/CHECKS_RAN publish qua bus phải chảy tới PlanPanel/
ChecksPanel, và `reset_view()` phải dọn cả hai khi bắt đầu goal mới.
"""

import ast
import asyncio
import inspect
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_loop.core.event_bus import EventBus
from agent_loop.domain.enums import AgentName, EventType, State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.events import Event
from agent_loop.presentation.tui import app as app_module
from agent_loop.presentation.tui.app import AgentLoopApp
from agent_loop.presentation.tui.widgets import (
    ChecksPanel,
    ContextGauge,
    GoalInput,
    PlanPanel,
    ReviewPanel,
    StateBadge,
    TimelinePanel,
    render_context,
    render_review,
    render_state,
)

_FORBIDDEN = (
    "container",
    "orchestrator",
    "session_service",
    "state_repo",
    "state_repository",
    "event_store",
    "workspace",
    "artifact_manager",
    "context_manager",
    "gather",
    "create_task",
)


def _event(
    seq: int,
    *,
    type: EventType = EventType.AGENT_OUTPUT,
    agent: AgentName | None = None,
    payload: dict[str, object] | None = None,
    session_id: str = "s1",
) -> Event:
    return Event(
        seq=seq,
        session_id=session_id,
        type=type,
        timestamp=datetime(2026, 7, 22, 12, 0, tzinfo=UTC),
        agent=agent,
        payload=payload or {},
    )


def _state_changed(seq: int, dst: State) -> Event:
    return _event(seq, type=EventType.STATE_CHANGED, payload={"dst": dst.value})


# ── construction / mounting ────────────────────────────────────────────────


def test_app_constructs() -> None:
    app = AgentLoopApp()
    assert isinstance(app, AgentLoopApp)


def test_app_owns_event_bus_by_default() -> None:
    app = AgentLoopApp()
    assert isinstance(app.event_bus, EventBus)


def test_app_accepts_injected_event_bus() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    assert app.event_bus is bus


def test_app_starts_with_neutral_view_model() -> None:
    app = AgentLoopApp()
    assert app.view_model.phase is State.IDLE
    assert app.view_model.timeline == []


async def test_all_widgets_mounted() -> None:
    app = AgentLoopApp()
    async with app.run_test():
        assert len(app.query(StateBadge)) == 1
        assert len(app.query(TimelinePanel)) == 1
        assert len(app.query(PlanPanel)) == 1
        assert len(app.query(ChecksPanel)) == 1
        assert len(app.query(ReviewPanel)) == 1
        assert len(app.query(ContextGauge)) == 1
        assert len(app.query(GoalInput)) == 1


async def test_mounted_widgets_are_the_owned_instances() -> None:
    app = AgentLoopApp()
    async with app.run_test():
        assert app.query_one(StateBadge) is app.state_badge
        assert app.query_one(TimelinePanel) is app.timeline_panel
        assert app.query_one(PlanPanel) is app.plan_panel
        assert app.query_one(ChecksPanel) is app.checks_panel
        assert app.query_one(ReviewPanel) is app.review_panel
        assert app.query_one(ContextGauge) is app.context_gauge
        assert app.query_one(GoalInput) is app.goal_input


# ── EventBus subscription ──────────────────────────────────────────────────


async def test_subscription_registered_on_mount() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    assert bus._subscribers == []
    async with app.run_test():
        assert len(bus._subscribers) == 1


async def test_exactly_one_consumer_no_extra_workers() -> None:
    """Đúng một consumer: một subscriber, và app KHÔNG spawn worker phụ."""
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        assert len(bus._subscribers) == 1
        assert len(app.workers) == 0


async def test_subscription_not_duplicated_across_renders() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_state_changed(1, State.PLANNING))
        await bus.publish(_state_changed(2, State.IMPLEMENTING))
        assert len(bus._subscribers) == 1


# ── event → ViewModel → widget ─────────────────────────────────────────────


async def test_published_event_updates_state_badge() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_state_changed(1, State.PLANNING))
        assert app.view_model.phase is State.PLANNING
        assert render_state(app.view_model) == "Phase: planning"


async def test_published_event_sets_running_agent() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_event(1, agent=AgentName.CODEX))
        assert app.view_model.running_agent is AgentName.CODEX
        assert "codex" in render_state(app.view_model)


async def test_timeline_grows_after_events() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_event(1))
        assert len(app.view_model.timeline) == 1
        await bus.publish(_event(2))
        await bus.publish(_event(3))
        assert len(app.view_model.timeline) == 3
        assert app.timeline_panel.row_count == 3


async def test_timeline_rows_follow_event_order() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        for seq in (5, 6, 7):
            await bus.publish(_event(seq))
        assert [n.seq for n in app.view_model.timeline] == [5, 6, 7]


async def test_duplicate_seq_does_not_duplicate_rows() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_event(1))
        await bus.publish(_event(1))
        await bus.publish(_event(1))
        assert len(app.view_model.timeline) == 1
        assert app.timeline_panel.row_count == 1


async def test_state_sequence_folds_to_final_phase() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_state_changed(1, State.PLANNING))
        await bus.publish(_state_changed(2, State.IMPLEMENTING))
        await bus.publish(_state_changed(3, State.CHECKING))
        await bus.publish(_state_changed(4, State.REVIEWING))
        await bus.publish(_state_changed(5, State.DONE))
        assert app.view_model.phase is State.DONE
        assert app.view_model.running_agent is None


async def test_timeline_panel_columns() -> None:
    app = AgentLoopApp()
    async with app.run_test():
        labels = [str(c.label) for c in app.timeline_panel.columns.values()]
        assert labels == ["seq", "phase", "agent", "started_at"]


# ── placeholders survive (no data source — B3/D1) ──────────────────────────


async def test_review_panel_placeholder_survives() -> None:
    """REVIEW_PRODUCED KHÔNG kèm payload (log cũ) → placeholder giữ nguyên."""
    from agent_loop.presentation.tui.widgets import render_review

    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_event(1, type=EventType.REVIEW_PRODUCED, agent=AgentName.CODEX))
        assert app.view_model.review_issues == []
        assert render_review(app.view_model) == "No review issues"


async def test_context_gauge_placeholder_survives() -> None:
    from agent_loop.presentation.tui.widgets import render_context

    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_event(1, type=EventType.CHECKPOINT))
        assert app.view_model.context is None
        assert render_context(app.view_model) == "Context: n/a"


# ── payload event → PlanPanel / ChecksPanel (P12-001) ──────────────────────

_PLAN_PAYLOAD: dict[str, object] = {
    "summary": "tóm tắt kế hoạch",
    "tasks": [{"id": "t1", "title": "việc một", "detail": "chi tiết"}],
}

_CHECKS_PAYLOAD: dict[str, object] = {
    "results": [
        {
            "name": "tests",
            "command": ["make", "test"],
            "exit_code": 1,
            "passed": False,
            "stdout_tail": "",
            "stderr_tail": "bung",
            "duration_s": 3.0,
        }
    ]
}


async def test_plan_event_reaches_plan_panel() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        assert "Plan: (none)" in str(app.plan_panel.render())
        await bus.publish(
            _event(
                1,
                type=EventType.PLAN_PRODUCED,
                agent=AgentName.CODEX,
                payload=_PLAN_PAYLOAD,
            )
        )
        assert app.view_model.plan is not None
        rendered = str(app.plan_panel.render())
        assert "tóm tắt kế hoạch" in rendered
        assert "[t1] việc một" in rendered


async def test_checks_event_reaches_checks_panel() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        assert "Checks: (not run)" in str(app.checks_panel.render())
        await bus.publish(_event(1, type=EventType.CHECKS_RAN, payload=_CHECKS_PAYLOAD))
        assert "FAIL  tests" in str(app.checks_panel.render())


async def test_review_payload_reaches_review_panel() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(
            _event(
                1,
                type=EventType.REVIEW_PRODUCED,
                agent=AgentName.CODEX,
                payload={
                    "verdict": "changes_requested",
                    "iteration": 1,
                    "comments": [{"file": "a.py", "line": 2, "body": "sửa", "severity": "block"}],
                },
            )
        )
        assert "sửa" in str(app.review_panel.render())


async def test_malformed_payload_does_not_break_the_bus() -> None:
    """Bus fail-fast: subscriber raise là giết cả run — payload lạ phải bị nuốt."""
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(
            _event(1, type=EventType.PLAN_PRODUCED, payload={"tasks": "not-a-list"})
        )
        assert app.view_model.plan is None
        assert "Plan: (none)" in str(app.plan_panel.render())


@pytest.mark.parametrize("size", [(80, 24), (142, 33), (100, 20)])
async def test_goal_input_stays_on_screen_with_long_plan(size: tuple[int, int]) -> None:
    """Ô nhập goal KHÔNG được rơi khỏi màn hình khi plan/timeline dài.

    Hồi quy cho P12-001: với `Vertical` phẳng, plan (14 dòng) + timeline (mọc theo
    event) + checks đẩy `GoalInput` xuống y=35 trên terminal 33 dòng — bấm gì cũng
    không thấy ô nhập. Vùng hiển thị phải nằm trong `VerticalScroll`.
    """
    long_plan: dict[str, object] = {
        "summary": "tóm tắt " * 30,
        "tasks": [
            {"id": f"t{i}", "title": f"việc {i}", "detail": "chi tiết " * 10}
            for i in range(10)
        ],
    }
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test(size=size) as pilot:
        for seq in range(1, 30):
            await bus.publish(_state_changed(seq, State.PLANNING))
        await bus.publish(_event(30, type=EventType.PLAN_PRODUCED, payload=long_plan))
        await bus.publish(_event(31, type=EventType.CHECKS_RAN, payload=_CHECKS_PAYLOAD))
        await pilot.pause()
        region = app.goal_input.region
        screen_height = app.screen.size.height
        assert region.height > 0
        assert region.y >= 0
        assert region.y + region.height <= screen_height


async def test_reset_view_clears_plan_and_checks_panels() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_event(1, type=EventType.PLAN_PRODUCED, payload=_PLAN_PAYLOAD))
        await bus.publish(_event(2, type=EventType.CHECKS_RAN, payload=_CHECKS_PAYLOAD))
        app.reset_view()
        assert app.view_model.plan is None
        assert app.view_model.checks == []
        assert "Plan: (none)" in str(app.plan_panel.render())
        assert "Checks: (not run)" in str(app.checks_panel.render())


# ── goal submission ────────────────────────────────────────────────────────


async def test_goal_submit_emits_callback() -> None:
    seen: list[str] = []
    app = AgentLoopApp(on_goal=seen.append)
    async with app.run_test() as pilot:
        app.goal_input.focus()
        await pilot.press(*"build a thing")
        await pilot.press("enter")
        assert seen == ["build a thing"]


async def test_goal_submit_clears_input() -> None:
    app = AgentLoopApp(on_goal=lambda _t: None)
    async with app.run_test() as pilot:
        app.goal_input.focus()
        await pilot.press(*"goal")
        await pilot.press("enter")
        assert app.goal_input.value == ""


async def test_blank_goal_does_not_emit_callback() -> None:
    seen: list[str] = []
    app = AgentLoopApp(on_goal=seen.append)
    async with app.run_test() as pilot:
        app.goal_input.focus()
        await pilot.press("space")
        await pilot.press("enter")
        assert seen == []


async def test_goal_submit_without_callback_is_noop() -> None:
    app = AgentLoopApp()
    async with app.run_test() as pilot:
        app.goal_input.focus()
        await pilot.press(*"goal")
        await pilot.press("enter")  # no callback registered → no error
        assert app.goal_input.value == ""


async def test_goal_submit_does_not_change_phase() -> None:
    """Submit goal KHÔNG tự bắt đầu planning (ruling 5)."""
    app = AgentLoopApp(on_goal=lambda _t: None)
    async with app.run_test() as pilot:
        app.goal_input.focus()
        await pilot.press(*"goal")
        await pilot.press("enter")
        assert app.view_model.phase is State.IDLE
        assert app.view_model.timeline == []


# ── key binding WAITING_FOR_USER (P10-005A ruling 10) ─────────────────────


def _binding_map() -> dict[str, str]:
    """key → action theo `BINDINGS` khai báo trên App."""
    return {binding.key: binding.action for binding in AgentLoopApp.BINDINGS}


def test_bindings_use_approved_keys() -> None:
    assert _binding_map() == {
        "ctrl+p": "approve",
        "ctrl+r": "continue",
        "ctrl+b": "abort",
    }


def test_ctrl_q_is_left_to_textual_quit() -> None:
    """P12-002: giành ctrl+q là xóa sạch đường thoát của app."""
    assert "ctrl+q" not in _binding_map()


def test_old_conflicting_keys_are_not_app_bindings() -> None:
    """ctrl+a (home) / ctrl+x (cut) thuộc `Input` — App KHÔNG được giành."""
    keys = set(_binding_map())
    assert "ctrl+a" not in keys
    assert "ctrl+x" not in keys


def test_all_bindings_have_priority() -> None:
    """Không có priority thì `Input` đang focus tiêu thụ key trước App."""
    assert all(binding.priority for binding in AgentLoopApp.BINDINGS)


async def test_ctrl_p_approves_while_input_focused() -> None:
    seen: list[str] = []
    app = AgentLoopApp(on_approve=lambda: seen.append("approve"))
    async with app.run_test() as pilot:
        app.goal_input.focus()
        await pilot.pause()
        await pilot.press("ctrl+p")
        assert seen == ["approve"]


async def test_ctrl_r_continues_while_input_focused() -> None:
    seen: list[str] = []
    app = AgentLoopApp(on_continue=lambda: seen.append("continue"))
    async with app.run_test() as pilot:
        app.goal_input.focus()
        await pilot.pause()
        await pilot.press("ctrl+r")
        assert seen == ["continue"]


async def test_ctrl_b_aborts_while_input_focused() -> None:
    seen: list[str] = []
    app = AgentLoopApp(on_abort=lambda: seen.append("abort"))
    async with app.run_test() as pilot:
        app.goal_input.focus()
        await pilot.pause()
        await pilot.press("ctrl+b")
        assert seen == ["abort"]


async def test_action_keys_do_not_break_text_editing() -> None:
    """Ba key được duyệt không đụng phím sửa text; ctrl+a vẫn là `home` của Input."""
    app = AgentLoopApp(on_approve=lambda: None)
    async with app.run_test() as pilot:
        app.goal_input.focus()
        await pilot.pause()
        await pilot.press(*"abc")
        await pilot.press("ctrl+p")
        assert app.goal_input.value == "abc"
        await pilot.press("ctrl+a")  # Input.home
        assert app.goal_input.cursor_position == 0


async def test_binding_keys_without_callbacks_are_noop() -> None:
    app = AgentLoopApp()
    async with app.run_test() as pilot:
        app.goal_input.focus()
        await pilot.pause()
        for key in ("ctrl+p", "ctrl+r", "ctrl+b"):
            await pilot.press(key)
        assert app.view_model.phase is State.IDLE
        assert app.is_running


# ── reset_view: nhận session mới (P10-005A ruling 9) ──────────────────────


async def test_reset_view_clears_read_model() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_state_changed(1, State.DONE))
        assert app.view_model.phase is State.DONE
        app.reset_view()
        assert app.view_model.phase is State.IDLE
        assert app.view_model.timeline == []
        assert app.timeline_panel.row_count == 0
        assert render_state(app.view_model) == "Phase: idle"


async def test_new_goal_resets_view_before_callback() -> None:
    bus = EventBus()
    phases: list[State] = []
    app = AgentLoopApp(event_bus=bus)
    app._on_goal = lambda _t: phases.append(app.view_model.phase)
    async with app.run_test() as pilot:
        await bus.publish(_state_changed(1, State.DONE))
        app.goal_input.focus()
        await pilot.pause()
        await pilot.press(*"next")
        await pilot.press("enter")
    # callback thấy read-model ĐÃ dọn → event đầu của session mới fold được.
    assert phases == [State.IDLE]


async def test_new_session_events_fold_after_submit() -> None:
    bus = EventBus()
    app = AgentLoopApp(on_goal=lambda _t: None, event_bus=bus)
    async with app.run_test() as pilot:
        await bus.publish(_event(1, session_id="s1"))
        app.goal_input.focus()
        await pilot.pause()
        await pilot.press(*"second")
        await pilot.press("enter")
        await bus.publish(_event(1, session_id="s2"))
        assert [node.seq for node in app.view_model.timeline] == [1]


async def test_inject_does_not_reset_view() -> None:
    """`!text` là instruction cho run ĐANG chạy → không dọn timeline."""
    bus = EventBus()
    app = AgentLoopApp(on_inject=lambda _t: None, event_bus=bus)
    async with app.run_test() as pilot:
        await bus.publish(_state_changed(1, State.PLANNING))
        app.goal_input.focus()
        await pilot.pause()
        await pilot.press(*"!tighten it")
        await pilot.press("enter")
        assert app.view_model.phase is State.PLANNING
        assert len(app.view_model.timeline) == 1


async def test_blank_goal_does_not_reset_view() -> None:
    bus = EventBus()
    app = AgentLoopApp(on_goal=lambda _t: None, event_bus=bus)
    async with app.run_test() as pilot:
        await bus.publish(_state_changed(1, State.PLANNING))
        app.goal_input.focus()
        await pilot.pause()
        await pilot.press("space")
        await pilot.press("enter")
        assert app.view_model.phase is State.PLANNING


async def test_reset_view_does_not_resubscribe_bus() -> None:
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        before = len(bus._subscribers)
        app.reset_view()
        assert len(bus._subscribers) == before


# ── error surface (P10-006) ───────────────────────────────────────────────


class _Runner:
    """Owner của callback `on_goal` — mô phỏng `GoalRunner` (cờ `last_error`).

    KHÔNG import `GoalRunner` thật (main.py là runtime layer); App đọc cờ bằng
    `getattr` nên chỉ cần một object có bound method + attribute `last_error`.
    """

    def __init__(self) -> None:
        self.goals: list[str] = []
        self.last_error: BaseException | None = None

    def submit(self, goal: str) -> None:
        self.goals.append(goal)


async def _finish_worker(app: AgentLoopApp) -> None:
    """Giả lập worker của runner kết thúc → App soi cờ lỗi (hook push của Textual)."""

    async def _noop() -> None:
        return None

    app.run_worker(_noop(), name="goal-runner")
    await app.workers.wait_for_complete()
    await app.workers.wait_for_complete()


async def _submit_goal(pilot: object, text: str) -> None:
    app = pilot.app  # type: ignore[attr-defined]
    app.goal_input.focus()
    await pilot.pause()  # type: ignore[attr-defined]
    await pilot.press(*text)  # type: ignore[attr-defined]
    await pilot.press("enter")  # type: ignore[attr-defined]
    await pilot.pause()  # type: ignore[attr-defined]


def test_app_starts_without_error() -> None:
    assert AgentLoopApp().error is None


async def test_state_badge_unchanged_when_no_error() -> None:
    """Không có lỗi → StateBadge render y như trước (ruling 14)."""
    bus = EventBus()
    app = AgentLoopApp(event_bus=bus)
    async with app.run_test():
        await bus.publish(_state_changed(1, State.PLANNING))
        assert str(app.state_badge.render()) == render_state(app.view_model)


async def test_runner_exception_becomes_visible_error() -> None:
    runner = _Runner()
    app = AgentLoopApp(on_goal=runner.submit)
    async with app.run_test():
        runner.last_error = DomainError("Workflow file not found: /x/workflow.yaml")
        await _finish_worker(app)
        assert app.error == "DomainError: Workflow file not found: /x/workflow.yaml"
        assert str(app.state_badge.render()) == (
            "ERROR: DomainError: Workflow file not found: /x/workflow.yaml"
        )


async def test_missing_workflow_message_is_visible_not_silent() -> None:
    """workflow.yaml thiếu → thông điệp hiện rõ trên badge (ruling 7)."""
    runner = _Runner()
    app = AgentLoopApp(on_goal=runner.submit)
    async with app.run_test():
        runner.last_error = DomainError("Workflow file not found: /p/.agent-loop/workflow.yaml")
        await _finish_worker(app)
        rendered = str(app.state_badge.render())
        assert rendered.startswith("ERROR: ")
        assert "workflow.yaml" in rendered


async def test_error_does_not_touch_view_model_or_timeline() -> None:
    bus = EventBus()
    runner = _Runner()
    app = AgentLoopApp(event_bus=bus, on_goal=runner.submit)
    async with app.run_test():
        await bus.publish(_state_changed(1, State.PLANNING))
        before = app.view_model
        runner.last_error = RuntimeError("boom")
        await _finish_worker(app)
        assert app.view_model is before
        assert app.view_model.phase is State.PLANNING
        assert [node.seq for node in app.view_model.timeline] == [1]


async def test_error_does_not_touch_other_widgets() -> None:
    runner = _Runner()
    app = AgentLoopApp(on_goal=runner.submit)
    async with app.run_test():
        runner.last_error = RuntimeError("boom")
        await _finish_worker(app)
        assert app.timeline_panel.row_count == 0
        assert str(app.review_panel.render()) == render_review(app.view_model)
        assert str(app.context_gauge.render()) == render_context(app.view_model)


async def test_error_publishes_no_event() -> None:
    bus = EventBus()
    seen: list[Event] = []

    async def spy(event: Event) -> None:
        seen.append(event)

    runner = _Runner()
    app = AgentLoopApp(event_bus=bus, on_goal=runner.submit)
    async with app.run_test():
        bus.subscribe(spy)
        runner.last_error = RuntimeError("boom")
        await _finish_worker(app)
        assert app.error is not None
        assert seen == []


async def test_error_writes_nothing_to_disk(tmp_path: Path) -> None:
    runner = _Runner()
    app = AgentLoopApp(on_goal=runner.submit)
    async with app.run_test():
        runner.last_error = RuntimeError("boom")
        await _finish_worker(app)
        assert app.error is not None
    assert list(tmp_path.iterdir()) == []


async def test_new_goal_clears_previous_error() -> None:
    runner = _Runner()
    app = AgentLoopApp(on_goal=runner.submit)
    async with app.run_test() as pilot:
        runner.last_error = RuntimeError("boom")
        await _finish_worker(app)
        assert app.error is not None

        await _submit_goal(pilot, "next goal")
        assert app.error is None
        assert str(app.state_badge.render()) == render_state(app.view_model)
        assert runner.goals == ["next goal"]


async def test_stale_runner_flag_does_not_resurrect_error() -> None:
    """Runner KHÔNG tự xóa `last_error` → App phải nhớ lỗi đã báo (ruling 13)."""
    runner = _Runner()
    app = AgentLoopApp(on_goal=runner.submit)
    async with app.run_test() as pilot:
        runner.last_error = RuntimeError("boom")
        await _finish_worker(app)
        await _submit_goal(pilot, "next goal")
        assert app.error is None

        await _finish_worker(app)  # cờ cũ vẫn còn nhưng đã báo rồi
        assert app.error is None


async def test_repeated_identical_failures_are_stable() -> None:
    runner = _Runner()
    app = AgentLoopApp(on_goal=runner.submit)
    async with app.run_test():
        runner.last_error = RuntimeError("boom")
        for _ in range(3):
            await _finish_worker(app)
        assert app.error == "RuntimeError: boom"
        assert str(app.state_badge.render()) == "ERROR: RuntimeError: boom"


async def test_second_distinct_failure_replaces_message() -> None:
    runner = _Runner()
    app = AgentLoopApp(on_goal=runner.submit)
    async with app.run_test():
        runner.last_error = RuntimeError("first")
        await _finish_worker(app)
        runner.last_error = DomainError("second")
        await _finish_worker(app)
        assert app.error == "DomainError: second"


async def test_mixed_success_failure_sequence() -> None:
    """fail → goal mới (clear) → thành công (không lỗi) → fail lại (hiện lại)."""
    bus = EventBus()
    runner = _Runner()
    app = AgentLoopApp(event_bus=bus, on_goal=runner.submit)
    async with app.run_test() as pilot:
        runner.last_error = RuntimeError("first")
        await _finish_worker(app)
        assert app.error == "RuntimeError: first"

        await _submit_goal(pilot, "goal two")
        assert app.error is None

        await bus.publish(_state_changed(1, State.PLANNING))
        await _finish_worker(app)
        assert app.error is None
        assert str(app.state_badge.render()) == render_state(app.view_model)

        runner.last_error = DomainError("later")
        await _finish_worker(app)
        assert app.error == "DomainError: later"

        await _submit_goal(pilot, "goal three")
        assert app.error is None
        assert runner.goals == ["goal two", "goal three"]


async def test_no_runner_owner_means_no_error() -> None:
    """`on_goal` là plain function (không owner) → không có cờ để đọc, không lỗi."""
    app = AgentLoopApp(on_goal=lambda _t: None)
    async with app.run_test():
        await _finish_worker(app)
        assert app.error is None


async def test_running_worker_does_not_report_error() -> None:
    """Chỉ soi cờ khi worker KẾT THÚC; PENDING/RUNNING bị bỏ qua."""
    runner = _Runner()
    runner.last_error = RuntimeError("boom")
    app = AgentLoopApp(on_goal=runner.submit)
    async with app.run_test():
        gate = asyncio.Event()

        async def _blocked() -> None:
            await gate.wait()

        app.run_worker(_blocked(), name="goal-runner")
        await asyncio.sleep(0)
        assert app.error is None
        gate.set()
        await app.workers.wait_for_complete()


async def test_error_survives_further_events() -> None:
    """Event mới vẫn cập nhật ViewModel, nhưng badge giữ thông điệp lỗi."""
    bus = EventBus()
    runner = _Runner()
    app = AgentLoopApp(event_bus=bus, on_goal=runner.submit)
    async with app.run_test():
        runner.last_error = RuntimeError("boom")
        await _finish_worker(app)
        await bus.publish(_state_changed(1, State.PLANNING))
        assert app.view_model.phase is State.PLANNING
        assert str(app.state_badge.render()) == "ERROR: RuntimeError: boom"


def test_error_message_omits_empty_exception_text() -> None:
    app = AgentLoopApp()
    assert app.error is None
    runner = _Runner()
    runner.last_error = RuntimeError()
    app_module_describe = app_module._describe
    assert app_module_describe(RuntimeError()) == "RuntimeError"
    assert app_module_describe(DomainError("x")) == "DomainError: x"


# ── ownership / structure ──────────────────────────────────────────────────


def _imported_modules() -> set[str]:
    """Tên module được import trong app.py (theo AST, không quét văn bản)."""
    tree = ast.parse(inspect.getsource(app_module))
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            seen.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            seen.add(node.module)
    return seen


def test_no_forbidden_imports() -> None:
    # So sánh theo *segment* module, tránh khớp nhầm (vd textual.containers).
    segments = {seg for module in _imported_modules() for seg in module.split(".")}
    for bad in _FORBIDDEN:
        assert bad not in segments, f"forbidden import present: {bad}"


def test_only_allowed_modules_imported() -> None:
    # `ast` bỏ dấu chấm dẫn đầu của relative import → so sánh tên đã strip.
    assert _imported_modules() == {
        "collections.abc",
        "textual.app",
        "textual.binding",
        "textual.containers",
        # P12-001: `Content` để message lỗi không bị Rich markup nuốt (widgets ruling 9).
        "textual.content",
        "textual.widgets",
        "textual.worker",
        "core.event_bus",
        "domain.events",
        "view_model",
        "widgets",
    }


def test_no_gather_or_create_task_calls() -> None:
    # AST: không có call tới asyncio.gather / create_task / sleep ở bất kỳ đâu.
    tree = ast.parse(inspect.getsource(app_module))
    called: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                called.add(func.attr)
            elif isinstance(func, ast.Name):
                called.add(func.id)
    for bad in ("gather", "create_task", "sleep", "set_interval", "run_worker"):
        assert bad not in called, f"forbidden call present: {bad}"


def test_app_does_not_touch_filesystem(tmp_path: Path) -> None:
    AgentLoopApp()
    assert list(tmp_path.iterdir()) == []
