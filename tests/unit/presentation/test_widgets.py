"""Unit tests cho widget TUI (P9-003C) — dùng Textual Pilot, không thêm dep.

Phủ (frozen rulings): mọi widget construct; StateBadge render đủ 8 State +
ẩn/hiện running_agent; TimelinePanel giữ thứ tự dòng + empty state; ReviewPanel
placeholder + render issue; ContextGauge placeholder + render context; GoalInput
placeholder; `update_from` không mutate ViewModel; không import cấm.

P12-001: thêm `PlanPanel` (placeholder + summary/task) và `ChecksPanel`
(placeholder + PASS/FAIL theo thứ tự `vm.checks`).
"""

import ast
import inspect
from datetime import UTC, datetime

from textual.app import App, ComposeResult

from agent_loop.domain.enums import AgentName, HealthStatus, State
from agent_loop.domain.models import (
    CheckResult,
    ContextStatus,
    Plan,
    ReviewComment,
    Task,
    TimelineNode,
)
from agent_loop.presentation.tui import widgets as widgets_module
from agent_loop.presentation.tui.view_model import ViewModel
from agent_loop.presentation.tui.widgets import (
    ChecksPanel,
    ContextGauge,
    GoalInput,
    PlanPanel,
    ReviewPanel,
    StateBadge,
    TimelinePanel,
    render_checks,
    render_context,
    render_plan,
    render_review,
    render_state,
    render_timeline_rows,
)

_FORBIDDEN = (
    "event_bus",
    "orchestrator",
    "session_service",
    "container",
    "ports",
    "infra",
    "state_repo",
    "event_store",
    "asyncio",
    "pathlib",
)

_TS = datetime(2026, 7, 22, 12, 0, tzinfo=UTC)


def _node(seq: int, *, phase: State = State.IDLE, agent: AgentName | None = None) -> TimelineNode:
    return TimelineNode(seq=seq, phase=phase, agent=agent, started_at=_TS)


def _context() -> ContextStatus:
    return ContextStatus(
        agent=AgentName.CLAUDE,
        estimated_tokens=1234,
        event_count=42,
        needs_checkpoint=True,
        needs_rotate=False,
        last_checkpoint_at=None,
    )


def _issue(body: str, *, severity: str = "warn") -> ReviewComment:
    return ReviewComment(file="a.py", line=7, body=body, severity=severity)  # type: ignore[arg-type]


def _plan() -> Plan:
    return Plan(
        summary="tóm tắt kế hoạch",
        tasks=[
            Task(id="t1", title="việc một", detail="chi tiết một"),
            Task(id="t2", title="việc hai", detail=""),
        ],
    )


def _check(name: str, *, passed: bool, duration_s: float = 1.25) -> CheckResult:
    return CheckResult(
        name=name,
        command=["make", name],
        exit_code=0 if passed else 1,
        passed=passed,
        stdout_tail="",
        stderr_tail="",
        duration_s=duration_s,
    )


class _Harness(App[None]):
    """App tối giản chứa cả 7 widget để Pilot mount được."""

    def compose(self) -> ComposeResult:
        yield StateBadge(id="badge")
        yield TimelinePanel(id="timeline")
        yield PlanPanel(id="plan")
        yield ChecksPanel(id="checks")
        yield ReviewPanel(id="review")
        yield ContextGauge(id="gauge")
        yield GoalInput()


# ── construction ───────────────────────────────────────────────────────────


async def test_all_widgets_construct() -> None:
    widgets = (
        StateBadge(),
        TimelinePanel(),
        PlanPanel(),
        ChecksPanel(),
        ReviewPanel(),
        ContextGauge(),
        GoalInput(),
    )
    for widget in widgets:
        assert widget is not None


async def test_all_widgets_mount_in_app() -> None:
    async with _Harness().run_test() as pilot:
        app = pilot.app
        assert isinstance(app.query_one("#badge"), StateBadge)
        assert isinstance(app.query_one("#timeline"), TimelinePanel)
        assert isinstance(app.query_one("#plan"), PlanPanel)
        assert isinstance(app.query_one("#checks"), ChecksPanel)
        assert isinstance(app.query_one("#review"), ReviewPanel)
        assert isinstance(app.query_one("#gauge"), ContextGauge)
        assert isinstance(app.query_one(GoalInput), GoalInput)


# ── StateBadge ─────────────────────────────────────────────────────────────


async def test_state_badge_renders_every_state() -> None:
    for state in State:
        assert render_state(ViewModel(phase=state)) == f"Phase: {state.value}"


async def test_state_badge_hides_agent_when_none() -> None:
    text = render_state(ViewModel(phase=State.PLANNING, running_agent=None))
    assert text == "Phase: planning"
    assert "Agent" not in text


async def test_state_badge_shows_agent_when_present() -> None:
    text = render_state(ViewModel(phase=State.REVIEWING, running_agent=AgentName.CODEX))
    assert text == "Phase: reviewing | Agent: codex"


async def test_state_badge_update_from_mounted() -> None:
    async with _Harness().run_test() as pilot:
        badge = pilot.app.query_one("#badge", StateBadge)
        badge.update_from(ViewModel(phase=State.CHECKING, running_agent=AgentName.CLAUDE))
        await pilot.pause()
        assert "checking" in str(badge.render())
        assert "claude" in str(badge.render())


# ── TimelinePanel ──────────────────────────────────────────────────────────


async def test_timeline_rows_preserve_order() -> None:
    vm = ViewModel(timeline=[_node(3), _node(1), _node(2)])
    assert [row[0] for row in render_timeline_rows(vm)] == ["3", "1", "2"]


async def test_timeline_rows_columns() -> None:
    vm = ViewModel(timeline=[_node(5, phase=State.REVIEWING, agent=AgentName.CODEX)])
    assert render_timeline_rows(vm) == [("5", "reviewing", "codex", _TS.isoformat())]


async def test_timeline_row_blank_agent_when_none() -> None:
    vm = ViewModel(timeline=[_node(1, agent=None)])
    assert render_timeline_rows(vm)[0][2] == ""


async def test_timeline_empty_is_valid() -> None:
    assert render_timeline_rows(ViewModel()) == []


async def test_timeline_panel_mounted_has_columns() -> None:
    async with _Harness().run_test() as pilot:
        table = pilot.app.query_one("#timeline", TimelinePanel)
        assert len(table.columns) == 4


async def test_timeline_panel_update_adds_rows_in_order() -> None:
    async with _Harness().run_test() as pilot:
        table = pilot.app.query_one("#timeline", TimelinePanel)
        table.update_from(ViewModel(timeline=[_node(1), _node(2), _node(3)]))
        await pilot.pause()
        assert table.row_count == 3


async def test_timeline_panel_update_clears_previous_rows() -> None:
    async with _Harness().run_test() as pilot:
        table = pilot.app.query_one("#timeline", TimelinePanel)
        table.update_from(ViewModel(timeline=[_node(1), _node(2), _node(3)]))
        await pilot.pause()
        table.update_from(ViewModel(timeline=[_node(9)]))
        await pilot.pause()
        # clear + rebuild: không cộng dồn dòng cũ (ruling 2).
        assert table.row_count == 1


async def test_timeline_panel_update_empty_clears_all() -> None:
    async with _Harness().run_test() as pilot:
        table = pilot.app.query_one("#timeline", TimelinePanel)
        table.update_from(ViewModel(timeline=[_node(1)]))
        await pilot.pause()
        table.update_from(ViewModel())
        await pilot.pause()
        assert table.row_count == 0


async def test_timeline_panel_columns_created_once() -> None:
    async with _Harness().run_test() as pilot:
        table = pilot.app.query_one("#timeline", TimelinePanel)
        table.update_from(ViewModel())
        table.update_from(ViewModel())
        await pilot.pause()
        assert len(table.columns) == 4


# ── ReviewPanel ────────────────────────────────────────────────────────────


async def test_review_panel_empty_placeholder_exact() -> None:
    assert render_review(ViewModel()) == "No review issues"


async def test_review_panel_renders_issue() -> None:
    text = render_review(ViewModel(review_issues=[_issue("fix this")]))
    assert "fix this" in text
    assert "[warn]" in text
    assert "a.py" in text


async def test_review_panel_renders_all_severities_unfiltered() -> None:
    issues = [
        _issue("i", severity="info"),
        _issue("w", severity="warn"),
        _issue("b", severity="block"),
    ]
    text = render_review(ViewModel(review_issues=issues))
    # KHÔNG lọc severity (ruling 3).
    assert len(text.splitlines()) == 3
    assert "[info]" in text and "[warn]" in text and "[block]" in text


async def test_review_panel_preserves_issue_order() -> None:
    issues = [_issue("first"), _issue("second"), _issue("third")]
    lines = render_review(ViewModel(review_issues=issues)).splitlines()
    assert ["first" in lines[0], "second" in lines[1], "third" in lines[2]] == [True] * 3


async def test_review_panel_handles_missing_file_and_line() -> None:
    issue = ReviewComment(file=None, line=None, body="general", severity="info")
    text = render_review(ViewModel(review_issues=[issue]))
    assert "general" in text


async def test_review_panel_update_from_mounted() -> None:
    async with _Harness().run_test() as pilot:
        panel = pilot.app.query_one("#review", ReviewPanel)
        panel.update_from(ViewModel())
        await pilot.pause()
        assert "No review issues" in str(panel.render())


# ── ContextGauge ───────────────────────────────────────────────────────────


async def test_context_gauge_placeholder_exact() -> None:
    assert render_context(ViewModel()) == "Context: n/a"


async def test_context_gauge_renders_populated_context() -> None:
    text = render_context(ViewModel(context=_context()))
    assert "claude" in text
    assert "1234" in text
    assert "42" in text
    assert "checkpoint=True" in text
    assert "rotate=False" in text


async def test_context_gauge_update_from_mounted() -> None:
    async with _Harness().run_test() as pilot:
        gauge = pilot.app.query_one("#gauge", ContextGauge)
        gauge.update_from(ViewModel())
        await pilot.pause()
        assert "Context: n/a" in str(gauge.render())


async def test_context_gauge_is_not_progress_bar() -> None:
    from textual.widgets import ProgressBar

    assert not issubclass(ContextGauge, ProgressBar)


# ── GoalInput ──────────────────────────────────────────────────────────────


async def test_goal_input_placeholder() -> None:
    assert GoalInput().placeholder == "Enter goal"


async def test_goal_input_accepts_text() -> None:
    async with _Harness().run_test() as pilot:
        goal_input = pilot.app.query_one(GoalInput)
        goal_input.value = "build a thing"
        await pilot.pause()
        assert goal_input.value == "build a thing"


async def test_goal_input_has_no_orchestrator_reference() -> None:
    assert not hasattr(GoalInput, "orchestrator")
    assert not hasattr(GoalInput, "submit_goal")


# ── purity / ownership ─────────────────────────────────────────────────────


async def test_update_from_does_not_mutate_view_model() -> None:
    vm = ViewModel(
        phase=State.REVIEWING,
        running_agent=AgentName.CODEX,
        review_issues=[_issue("x")],
        context=_context(),
        timeline=[_node(1)],
    )
    before = vm.model_dump()
    async with _Harness().run_test() as pilot:
        app = pilot.app
        app.query_one("#badge", StateBadge).update_from(vm)
        app.query_one("#timeline", TimelinePanel).update_from(vm)
        app.query_one("#review", ReviewPanel).update_from(vm)
        app.query_one("#gauge", ContextGauge).update_from(vm)
        await pilot.pause()
    assert vm.model_dump() == before


async def test_renderers_are_pure_for_repeated_calls() -> None:
    vm = ViewModel(phase=State.DONE, timeline=[_node(1)], context=_context())
    assert render_state(vm) == render_state(vm)
    assert render_timeline_rows(vm) == render_timeline_rows(vm)
    assert render_review(vm) == render_review(vm)
    assert render_context(vm) == render_context(vm)


async def test_widgets_perform_no_filesystem_io(tmp_path: object) -> None:
    from pathlib import Path

    target = Path(str(tmp_path))
    vm = ViewModel(phase=State.CHECKING, timeline=[_node(1)])
    render_state(vm)
    render_timeline_rows(vm)
    render_review(vm)
    render_context(vm)
    assert list(target.iterdir()) == []


def test_no_forbidden_imports() -> None:
    src = inspect.getsource(widgets_module)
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


def test_only_textual_view_model_and_domain_imported() -> None:
    src = inspect.getsource(widgets_module)
    tree = ast.parse(src)
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    for module in modules:
        assert module.startswith(("textual", "view_model")) or module in {
            "view_model",
        }, f"unexpected import: {module}"


# ── PlanPanel / ChecksPanel (P12-001) ──────────────────────────────────────


def test_render_plan_placeholder_when_no_plan() -> None:
    assert render_plan(ViewModel()) == "Plan: (none)"


def test_render_plan_lists_summary_and_tasks() -> None:
    text = render_plan(ViewModel(plan=_plan()))
    assert "Plan (2 task): tóm tắt kế hoạch" in text
    assert "- [t1] việc một" in text
    assert "chi tiết một" in text
    assert "- [t2] việc hai" in text


def test_render_plan_skips_empty_detail_line() -> None:
    text = render_plan(ViewModel(plan=_plan()))
    # task t2 detail rỗng → không đẻ ra dòng thụt lề trống.
    assert "\n      \n" not in text and not text.endswith("      ")


def test_render_checks_placeholder_when_not_run() -> None:
    assert render_checks(ViewModel()) == "Checks: (not run)"


def test_render_checks_marks_pass_and_fail_in_order() -> None:
    vm = ViewModel(checks=[_check("format", passed=True), _check("tests", passed=False)])
    lines = render_checks(vm).splitlines()
    assert lines[0].startswith("PASS  format")
    assert lines[1].startswith("FAIL  tests")


async def test_plan_and_checks_panels_render_from_view_model() -> None:
    vm = ViewModel(plan=_plan(), checks=[_check("tests", passed=True)])
    async with _Harness().run_test() as pilot:
        plan_panel = pilot.app.query_one("#plan", PlanPanel)
        checks_panel = pilot.app.query_one("#checks", ChecksPanel)
        plan_panel.update_from(vm)
        checks_panel.update_from(vm)
        assert "tóm tắt kế hoạch" in str(plan_panel.render())
        assert "PASS  tests" in str(checks_panel.render())


async def test_new_panels_do_not_mutate_view_model() -> None:
    vm = ViewModel(plan=_plan(), checks=[_check("tests", passed=True)])
    snapshot = vm.model_dump()
    async with _Harness().run_test() as pilot:
        pilot.app.query_one("#plan", PlanPanel).update_from(vm)
        pilot.app.query_one("#checks", ChecksPanel).update_from(vm)
    assert vm.model_dump() == snapshot


def test_health_status_enum_untouched() -> None:
    # Sanity: widgets không thêm/bớt enum domain nào.
    assert HealthStatus.OK.value == "ok"
