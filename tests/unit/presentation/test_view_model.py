"""Unit tests cho ViewModel + ViewModelBuilder (P9-002).

Phủ (frozen rulings):
- ViewModel default trung tính + mutable default cô lập theo instance.
- `apply` trả ViewModel mới mỗi lần; snapshot cũ không bị sửa; list không alias.
- phase = phase của node mới nhất (STATE_CHANGED); chuỗi state hợp lệ → DONE.
- running_agent: cập nhật khi có agent, giữ khi None, xóa khi DONE/FAILED.
- timeline khớp đúng projection của Timeline; trùng seq idempotent.
- Field không có nguồn dữ liệu giữ trung tính vĩnh viễn (giới hạn event-contract).
- P12-001: fold payload PLAN_PRODUCED/CHECKS_RAN/REVIEW_PRODUCED vào
  plan/checks/review_issues/iteration; payload hỏng hoặc rỗng KHÔNG làm chết
  `apply` và giữ nguyên giá trị trước đó; `reset()` xóa cả state mới.
- DomainError từ Timeline propagate nguyên trạng (session lệch, dst thiếu/sai).
- Không I/O, không import bị cấm.
"""

import ast
import inspect
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_loop.core.timeline import Timeline
from agent_loop.domain.enums import AgentName, EventType, State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.events import Event
from agent_loop.presentation.tui import view_model as view_model_module
from agent_loop.presentation.tui.view_model import ViewModel, ViewModelBuilder

_SESSION = "s1"

_FORBIDDEN = (
    "ports",
    "infra",
    "orchestrator",
    "session_service",
    "context_manager",
    "artifact_manager",
    "workspace",
    "event_store",
    "state_repo",
    "event_bus",
    "prompt_manager",
    "asyncio",
    "pathlib",
    "textual",
)


def _event(
    seq: int,
    *,
    type: EventType = EventType.AGENT_OUTPUT,
    agent: AgentName | None = None,
    payload: dict[str, object] | None = None,
    session_id: str = _SESSION,
) -> Event:
    return Event(
        seq=seq,
        session_id=session_id,
        type=type,
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        agent=agent,
        payload=payload or {},
    )


def _state_changed(seq: int, src: State, dst: State) -> Event:
    return _event(
        seq,
        type=EventType.STATE_CHANGED,
        payload={"src": src.value, "dst": dst.value},
    )


# ── ViewModel defaults ────────────────────────────────────────────────────


def test_view_model_neutral_defaults() -> None:
    vm = ViewModel()
    assert vm.phase is State.IDLE
    assert vm.running_agent is None
    assert vm.progress == 0.0
    assert vm.plan is None
    assert vm.review_issues == []
    assert vm.checks == []
    assert vm.context is None
    assert vm.iteration == 0
    assert vm.timeline == []


def test_view_model_has_exactly_the_frozen_fields() -> None:
    # `plan` là field thứ 9, thêm ở P12-001 cùng payload PLAN_PRODUCED.
    assert set(ViewModel.model_fields) == {
        "phase",
        "running_agent",
        "progress",
        "plan",
        "review_issues",
        "checks",
        "context",
        "iteration",
        "timeline",
    }


def test_mutable_defaults_isolated_per_instance() -> None:
    first = ViewModel()
    second = ViewModel()
    first.timeline.append(
        Timeline.rebuild([_event(1)]).nodes()[0],
    )
    first.review_issues.append(
        # severity là Literal; dùng model tối thiểu hợp lệ
        __import__(
            "agent_loop.domain.models", fromlist=["ReviewComment"]
        ).ReviewComment(body="x", severity="info")
    )
    assert second.timeline == []
    assert second.review_issues == []


# ── apply: contract cơ bản ────────────────────────────────────────────────


def test_apply_returns_view_model() -> None:
    builder = ViewModelBuilder()
    assert isinstance(builder.apply(_event(1)), ViewModel)


def test_apply_returns_fresh_object_each_call() -> None:
    builder = ViewModelBuilder()
    first = builder.apply(_event(1))
    second = builder.apply(_event(2))
    assert first is not second


def test_builder_exposes_only_apply_and_reset() -> None:
    public = {name for name in dir(ViewModelBuilder) if not name.startswith("_")}
    assert public == {"apply", "reset"}


# ── phase ─────────────────────────────────────────────────────────────────


def test_phase_starts_idle_for_non_state_event() -> None:
    builder = ViewModelBuilder()
    assert builder.apply(_event(1)).phase is State.IDLE


def test_state_changed_updates_phase() -> None:
    builder = ViewModelBuilder()
    vm = builder.apply(_state_changed(1, State.IDLE, State.PLANNING))
    assert vm.phase is State.PLANNING


def test_phase_persists_across_following_events() -> None:
    builder = ViewModelBuilder()
    builder.apply(_state_changed(1, State.IDLE, State.PLANNING))
    assert builder.apply(_event(2)).phase is State.PLANNING


def test_legal_state_sequence_reaches_done() -> None:
    builder = ViewModelBuilder()
    seq = 0
    pairs = [
        (State.IDLE, State.PLANNING),
        (State.PLANNING, State.IMPLEMENTING),
        (State.IMPLEMENTING, State.CHECKING),
        (State.CHECKING, State.REVIEWING),
        (State.REVIEWING, State.DONE),
    ]
    vm = ViewModel()
    for src, dst in pairs:
        seq += 1
        vm = builder.apply(_state_changed(seq, src, dst))
    assert vm.phase is State.DONE


def test_waiting_for_user_phase() -> None:
    builder = ViewModelBuilder()
    builder.apply(_state_changed(1, State.IDLE, State.PLANNING))
    vm = builder.apply(_state_changed(2, State.PLANNING, State.WAITING_FOR_USER))
    assert vm.phase is State.WAITING_FOR_USER


def test_failed_phase() -> None:
    builder = ViewModelBuilder()
    builder.apply(_state_changed(1, State.IDLE, State.PLANNING))
    vm = builder.apply(_state_changed(2, State.PLANNING, State.FAILED))
    assert vm.phase is State.FAILED


# ── running_agent ─────────────────────────────────────────────────────────


def test_event_agent_updates_running_agent() -> None:
    builder = ViewModelBuilder()
    vm = builder.apply(_event(1, agent=AgentName.CODEX))
    assert vm.running_agent is AgentName.CODEX


def test_running_agent_switches_between_agents() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1, agent=AgentName.CODEX))
    vm = builder.apply(_event(2, agent=AgentName.CLAUDE))
    assert vm.running_agent is AgentName.CLAUDE


def test_agent_none_keeps_previous_running_agent() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1, agent=AgentName.CLAUDE))
    vm = builder.apply(_event(2, agent=None))
    assert vm.running_agent is AgentName.CLAUDE


def test_running_agent_none_before_any_agent_event() -> None:
    builder = ViewModelBuilder()
    assert builder.apply(_event(1)).running_agent is None


def test_done_clears_running_agent() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1, agent=AgentName.CODEX))
    vm = builder.apply(_state_changed(2, State.IDLE, State.DONE))
    assert vm.running_agent is None


def test_failed_clears_running_agent() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1, agent=AgentName.CLAUDE))
    vm = builder.apply(_state_changed(2, State.IDLE, State.FAILED))
    assert vm.running_agent is None


def test_running_agent_stays_cleared_after_terminal_phase() -> None:
    builder = ViewModelBuilder()
    builder.apply(_state_changed(1, State.IDLE, State.DONE))
    vm = builder.apply(_event(2))
    assert vm.running_agent is None


def test_agent_not_inferred_from_event_type() -> None:
    builder = ViewModelBuilder()
    # PLAN_PRODUCED thường do Codex, nhưng agent=None ⇒ không được suy diễn.
    vm = builder.apply(_event(1, type=EventType.PLAN_PRODUCED, agent=None))
    assert vm.running_agent is None


# ── timeline ──────────────────────────────────────────────────────────────


def test_timeline_grows_in_event_order() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1))
    builder.apply(_event(2))
    vm = builder.apply(_event(3))
    assert [node.seq for node in vm.timeline] == [1, 2, 3]


def test_timeline_matches_timeline_projection() -> None:
    events = [
        _event(1, type=EventType.GOAL_SUBMITTED),
        _state_changed(2, State.IDLE, State.PLANNING),
        _event(3, type=EventType.PLAN_PRODUCED, agent=AgentName.CODEX),
    ]
    builder = ViewModelBuilder()
    vm = ViewModel()
    for event in events:
        vm = builder.apply(event)
    assert vm.timeline == Timeline.rebuild(events).nodes()


def test_duplicate_seq_does_not_add_timeline_node() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1))
    vm = builder.apply(_event(1))
    assert len(vm.timeline) == 1


def test_duplicate_apply_is_idempotent() -> None:
    builder = ViewModelBuilder()
    first = builder.apply(_event(1, agent=AgentName.CODEX))
    second = builder.apply(_event(1, agent=AgentName.CODEX))
    assert first == second


# ── field trung tính (giới hạn event-contract) ────────────────────────────


def test_unavailable_fields_stay_neutral_across_full_stream() -> None:
    """Event KHÔNG mang payload → mọi field phái sinh vẫn trung tính (ruling 9).

    Đây là chốt tương thích ngược: event log ghi trước P12-001 có `payload={}`
    cho cả PLAN_PRODUCED/CHECKS_RAN/REVIEW_PRODUCED, và nó phải fold được thay vì
    làm chết `apply`. `progress`/`context` thì trung tính vĩnh viễn.
    """
    events = [
        _event(1, type=EventType.GOAL_SUBMITTED),
        _state_changed(2, State.IDLE, State.PLANNING),
        _event(3, type=EventType.PLAN_PRODUCED, agent=AgentName.CODEX),
        _state_changed(4, State.PLANNING, State.IMPLEMENTING),
        _event(5, type=EventType.IMPLEMENTATION_DONE, agent=AgentName.CLAUDE),
        _state_changed(6, State.IMPLEMENTING, State.CHECKING),
        _event(7, type=EventType.CHECKS_RAN),
        _state_changed(8, State.CHECKING, State.REVIEWING),
        _event(9, type=EventType.REVIEW_PRODUCED, agent=AgentName.CODEX),
    ]
    builder = ViewModelBuilder()
    for event in events:
        vm = builder.apply(event)
        assert vm.progress == 0.0
        assert vm.review_issues == []
        assert vm.checks == []
        assert vm.context is None
        assert vm.iteration == 0


def test_progress_not_derived_from_timeline_length() -> None:
    builder = ViewModelBuilder()
    for seq in range(1, 11):
        vm = builder.apply(_event(seq))
    assert len(vm.timeline) == 10
    assert vm.progress == 0.0


# ── fold payload có contract (P12-001) ────────────────────────────────────

_PLAN_PAYLOAD: dict[str, object] = {
    "summary": "tóm tắt",
    "tasks": [{"id": "t1", "title": "việc một", "detail": "chi tiết"}],
}

_CHECK_PAYLOAD: dict[str, object] = {
    "results": [
        {
            "name": "tests",
            "command": ["make", "test"],
            "exit_code": 1,
            "passed": False,
            "stdout_tail": "",
            "stderr_tail": "bung",
            "duration_s": 2.5,
        }
    ]
}

_REVIEW_PAYLOAD: dict[str, object] = {
    "verdict": "changes_requested",
    "iteration": 2,
    "comments": [{"file": "a.py", "line": 3, "body": "sửa đi", "severity": "block"}],
}


def _plan_event(seq: int = 1, payload: dict[str, object] | None = None) -> Event:
    return _event(
        seq,
        type=EventType.PLAN_PRODUCED,
        agent=AgentName.CODEX,
        payload=_PLAN_PAYLOAD if payload is None else payload,
    )


def test_plan_payload_folds_into_view_model() -> None:
    vm = ViewModelBuilder().apply(_plan_event())
    assert vm.plan is not None
    assert vm.plan.summary == "tóm tắt"
    assert [task.id for task in vm.plan.tasks] == ["t1"]
    assert vm.plan.tasks[0].detail == "chi tiết"


def test_checks_payload_folds_into_view_model() -> None:
    vm = ViewModelBuilder().apply(
        _event(1, type=EventType.CHECKS_RAN, payload=_CHECK_PAYLOAD)
    )
    assert [check.name for check in vm.checks] == ["tests"]
    assert vm.checks[0].passed is False
    assert vm.checks[0].duration_s == 2.5


def test_review_payload_folds_into_issues_and_iteration() -> None:
    vm = ViewModelBuilder().apply(
        _event(1, type=EventType.REVIEW_PRODUCED, payload=_REVIEW_PAYLOAD)
    )
    assert [issue.body for issue in vm.review_issues] == ["sửa đi"]
    assert vm.review_issues[0].severity == "block"
    assert vm.iteration == 2


def test_folded_state_persists_across_later_events() -> None:
    """Plan/checks phải còn nguyên ở snapshot sau, không chỉ ở event mang chúng."""
    builder = ViewModelBuilder()
    builder.apply(_plan_event(1))
    builder.apply(_event(2, type=EventType.CHECKS_RAN, payload=_CHECK_PAYLOAD))
    vm = builder.apply(_state_changed(3, State.IDLE, State.PLANNING))
    assert vm.plan is not None
    assert len(vm.checks) == 1


def test_later_checks_run_replaces_previous_results() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1, type=EventType.CHECKS_RAN, payload=_CHECK_PAYLOAD))
    vm = builder.apply(
        _event(2, type=EventType.CHECKS_RAN, payload={"results": []})
    )
    # `results: []` là dữ liệu hợp lệ (không có check nào), khác với "không có payload".
    assert vm.checks == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"summary": "thiếu tasks"},
        {"summary": "sai kiểu", "tasks": "not-a-list"},
        {"tasks": [{"id": "t1"}]},
    ],
)
def test_malformed_plan_payload_is_ignored(payload: dict[str, object]) -> None:
    """Ruling 9: payload lạ KHÔNG raise (bus fail-fast sẽ giết cả run)."""
    vm = ViewModelBuilder().apply(_plan_event(1, payload))
    assert vm.plan is None


@pytest.mark.parametrize(
    "payload",
    [{}, {"results": "not-a-list"}, {"results": [{"name": "thiếu field"}]}],
)
def test_malformed_checks_payload_keeps_previous_value(
    payload: dict[str, object],
) -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1, type=EventType.CHECKS_RAN, payload=_CHECK_PAYLOAD))
    vm = builder.apply(_event(2, type=EventType.CHECKS_RAN, payload=payload))
    assert [check.name for check in vm.checks] == ["tests"]


@pytest.mark.parametrize(
    "payload",
    [{}, {"comments": "not-a-list"}, {"comments": [{"severity": "block"}]}],
)
def test_malformed_review_payload_keeps_previous_value(
    payload: dict[str, object],
) -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1, type=EventType.REVIEW_PRODUCED, payload=_REVIEW_PAYLOAD))
    vm = builder.apply(_event(2, type=EventType.REVIEW_PRODUCED, payload=payload))
    assert [issue.body for issue in vm.review_issues] == ["sửa đi"]
    assert vm.iteration == 2


def test_review_payload_without_iteration_defaults_to_zero() -> None:
    vm = ViewModelBuilder().apply(
        _event(
            1,
            type=EventType.REVIEW_PRODUCED,
            payload={"comments": [{"body": "x", "severity": "info"}]},
        )
    )
    assert vm.iteration == 0


def test_payload_on_unrelated_event_type_is_not_absorbed() -> None:
    """Chỉ 3 event type có contract mới được đọc payload."""
    vm = ViewModelBuilder().apply(
        _event(1, type=EventType.AGENT_OUTPUT, payload=_PLAN_PAYLOAD)
    )
    assert vm.plan is None


def test_reset_clears_folded_state() -> None:
    builder = ViewModelBuilder()
    builder.apply(_plan_event(1))
    builder.apply(_event(2, type=EventType.CHECKS_RAN, payload=_CHECK_PAYLOAD))
    builder.apply(_event(3, type=EventType.REVIEW_PRODUCED, payload=_REVIEW_PAYLOAD))
    vm = builder.reset()
    assert vm.plan is None
    assert vm.checks == []
    assert vm.review_issues == []
    assert vm.iteration == 0


def test_folded_lists_do_not_alias_across_snapshots() -> None:
    builder = ViewModelBuilder()
    first = builder.apply(_event(1, type=EventType.CHECKS_RAN, payload=_CHECK_PAYLOAD))
    second = builder.apply(_state_changed(2, State.IDLE, State.PLANNING))
    assert first.checks is not second.checks
    first.checks.clear()
    assert len(second.checks) == 1


# ── snapshot độc lập ──────────────────────────────────────────────────────


def test_previous_snapshot_not_mutated_by_later_apply() -> None:
    builder = ViewModelBuilder()
    first = builder.apply(_event(1))
    builder.apply(_event(2))
    assert [node.seq for node in first.timeline] == [1]


def test_timeline_lists_do_not_alias_across_snapshots() -> None:
    builder = ViewModelBuilder()
    first = builder.apply(_event(1))
    second = builder.apply(_event(2))
    assert first.timeline is not second.timeline


def test_mutating_returned_timeline_does_not_corrupt_builder() -> None:
    builder = ViewModelBuilder()
    first = builder.apply(_event(1))
    first.timeline.clear()
    second = builder.apply(_event(2))
    assert [node.seq for node in second.timeline] == [1, 2]


def test_phase_snapshot_stable_after_later_transition() -> None:
    builder = ViewModelBuilder()
    first = builder.apply(_state_changed(1, State.IDLE, State.PLANNING))
    builder.apply(_state_changed(2, State.PLANNING, State.IMPLEMENTING))
    assert first.phase is State.PLANNING


def test_running_agent_snapshot_stable_after_terminal() -> None:
    builder = ViewModelBuilder()
    first = builder.apply(_event(1, agent=AgentName.CODEX))
    builder.apply(_state_changed(2, State.IDLE, State.DONE))
    assert first.running_agent is AgentName.CODEX


# ── determinism ───────────────────────────────────────────────────────────


def test_two_builders_over_same_events_are_equal() -> None:
    events = [
        _event(1, type=EventType.GOAL_SUBMITTED),
        _state_changed(2, State.IDLE, State.PLANNING),
        _event(3, type=EventType.PLAN_PRODUCED, agent=AgentName.CODEX),
    ]
    left = ViewModelBuilder()
    right = ViewModelBuilder()
    left_vm = ViewModel()
    right_vm = ViewModel()
    for event in events:
        left_vm = left.apply(event)
    for event in events:
        right_vm = right.apply(event)
    assert left_vm == right_vm


def test_independent_builders_do_not_share_state() -> None:
    left = ViewModelBuilder()
    right = ViewModelBuilder()
    left.apply(_event(1, agent=AgentName.CODEX))
    vm = right.apply(_event(1))
    assert vm.running_agent is None
    assert len(vm.timeline) == 1


# ── lỗi propagate ─────────────────────────────────────────────────────────


def test_mixed_session_id_propagates_domain_error() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1))
    with pytest.raises(DomainError, match="session mismatch"):
        builder.apply(_event(2, session_id="other"))


def test_state_changed_missing_dst_propagates_domain_error() -> None:
    builder = ViewModelBuilder()
    bad = _event(1, type=EventType.STATE_CHANGED, payload={"src": "idle"})
    with pytest.raises(DomainError, match="missing 'dst'"):
        builder.apply(bad)


def test_state_changed_invalid_dst_propagates_domain_error() -> None:
    builder = ViewModelBuilder()
    bad = _event(1, type=EventType.STATE_CHANGED, payload={"dst": "nope"})
    with pytest.raises(DomainError, match="invalid 'dst'"):
        builder.apply(bad)


# ── reset: session mới trong cùng builder (P10-005A) ──────────────────────


def test_reset_returns_neutral_view_model() -> None:
    builder = ViewModelBuilder()
    builder.apply(_state_changed(1, State.IDLE, State.PLANNING))
    vm = builder.reset()
    assert vm.phase is State.IDLE
    assert vm.running_agent is None
    assert vm.timeline == []
    assert vm.progress == 0.0
    assert vm.review_issues == []
    assert vm.checks == []
    assert vm.context is None
    assert vm.iteration == 0


def test_reset_clears_running_agent() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1, agent=AgentName.CODEX))
    assert builder.reset().running_agent is None
    # và không "hồi sinh" ở event kế tiếp của session mới
    assert builder.apply(_event(1, session_id="s2")).running_agent is None


def test_reset_does_not_mutate_previous_snapshots() -> None:
    builder = ViewModelBuilder()
    first = builder.apply(_event(1, agent=AgentName.CODEX))
    second = builder.apply(_state_changed(2, State.IDLE, State.PLANNING))
    builder.reset()
    assert [node.seq for node in first.timeline] == [1]
    assert first.running_agent is AgentName.CODEX
    assert [node.seq for node in second.timeline] == [1, 2]
    assert second.phase is State.PLANNING


def test_reset_allows_first_event_of_new_session() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1))
    builder.reset()
    vm = builder.apply(_event(1, session_id="s2"))
    assert [node.seq for node in vm.timeline] == [1]


def test_timeline_holds_only_current_session_after_reset() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1))
    builder.apply(_event(2))
    builder.reset()
    vm = builder.apply(_event(7, session_id="s2"))
    assert [node.seq for node in vm.timeline] == [7]


def test_reset_replaces_timeline_instance() -> None:
    builder = ViewModelBuilder()
    before = builder._timeline
    builder.reset()
    assert builder._timeline is not before


def test_mixed_session_without_reset_still_raises() -> None:
    """reset() KHÔNG nới lỏng validate của Timeline (P9-001 ruling 8)."""
    builder = ViewModelBuilder()
    builder.apply(_event(1))
    with pytest.raises(DomainError, match="session mismatch"):
        builder.apply(_event(2, session_id="s2"))


def test_mixed_session_still_raises_after_a_reset_cycle() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1))
    builder.reset()
    builder.apply(_event(1, session_id="s2"))
    with pytest.raises(DomainError, match="session mismatch"):
        builder.apply(_event(2, session_id="s3"))


def test_reset_resets_seq_dedup_scope() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1))
    builder.reset()
    # seq 1 của session mới KHÔNG bị coi là trùng.
    assert len(builder.apply(_event(1, session_id="s2")).timeline) == 1


def test_reset_is_idempotent() -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1))
    assert builder.reset() == builder.reset()


def test_reset_performs_no_filesystem_io(tmp_path: Path) -> None:
    builder = ViewModelBuilder()
    builder.apply(_event(1))
    builder.reset()
    assert list(tmp_path.iterdir()) == []


# ── ownership / structure ─────────────────────────────────────────────────


def test_no_filesystem_io(tmp_path: Path) -> None:
    builder = ViewModelBuilder()
    for seq in range(1, 6):
        builder.apply(_event(seq))
    assert list(tmp_path.iterdir()) == []


def test_no_forbidden_imports() -> None:
    src = inspect.getsource(view_model_module)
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
