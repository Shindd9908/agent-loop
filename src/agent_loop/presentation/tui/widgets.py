"""Widget TUI — render `ViewModel`, zero business logic (P9-003C).

Bảy widget: `StateBadge`, `TimelinePanel`, `PlanPanel`, `ChecksPanel`,
`ReviewPanel`, `ContextGauge`, `GoalInput`. Mỗi widget nhận TOÀN BỘ `ViewModel`
qua `update_from(vm)` rồi tự chọn phần của mình → thêm field sau này chỉ sửa một
widget, không sửa vòng refresh của App.

Frozen rulings (P9-003C):
1. `StateBadge(Static)`: render phase; chỉ render `running_agent` khi khác None.
2. `TimelinePanel(DataTable)`: cột `seq/phase/agent/started_at`, giữ đúng thứ tự
   `vm.timeline`; mỗi lần update là clear + rebuild; timeline rỗng là hợp lệ.
3. `ReviewPanel(Static)`: `review_issues` rỗng → đúng chuỗi "No review issues";
   ngược lại render từng issue deterministic, KHÔNG lọc severity.
4. `ContextGauge(Static)`: `context` None → đúng chuỗi "Context: n/a"; ngược lại
   render agent/estimated_tokens/event_count/needs_checkpoint/needs_rotate.
   KHÔNG dùng ProgressBar (giá trị hiện luôn None — gauge 0% gây hiểu sai).
5. `GoalInput(Input)`: placeholder "Enter goal"; KHÔNG gọi Orchestrator, KHÔNG
   tạo Session — xử lý input thuộc app.py.
6. `update_from` KHÔNG bao giờ mutate `ViewModel` (chỉ đọc).

Bổ sung (P12-001) — hai widget cho dữ liệu payload mới:
7. `PlanPanel(Static)`: `plan` None → đúng chuỗi "Plan: (none)"; ngược lại render
   summary + từng task (id/title/detail). Cao tối đa 14 dòng, tự cuộn — plan dài
   không được đẩy ô nhập goal ra khỏi màn hình.
8. `ChecksPanel(Static)`: `checks` rỗng → đúng chuỗi "Checks: (not run)"; ngược
   lại mỗi check một dòng `PASS|FAIL <tên> <giây>s`, giữ thứ tự `vm.checks`.
9. Mọi panel `Static` đẩy nội dung qua `Content` (KHÔNG phải str): `Static.update`
   mặc định parse Rich markup, nên `[t1]` của task id và `[block]` của severity bị
   NUỐT như thẻ style. Đây là lỗi có thật của `ReviewPanel` trước P12-001 — chuỗi
   do `render_review` sinh ra đúng, nhưng thứ hiện lên màn hình mất nhãn severity.
   `Content` giữ nguyên văn bản, không cần escape thủ công.

Chỉ phụ thuộc textual widget primitive + `ViewModel`. KHÔNG import EventBus,
Orchestrator, SessionService, container, ports, infra, repository, asyncio, pathlib.
"""

from textual.content import Content
from textual.widgets import DataTable, Input, Static

from .view_model import ViewModel

_NO_PLAN = "Plan: (none)"
_NO_CHECKS = "Checks: (not run)"
_NO_REVIEW_ISSUES = "No review issues"
_NO_CONTEXT = "Context: n/a"
_GOAL_PLACEHOLDER = "Enter goal"
_TIMELINE_COLUMNS = ("seq", "phase", "agent", "started_at")


class StateBadge(Static):
    """Hiển thị phase hiện tại + agent đang chạy (nếu có)."""

    def update_from(self, vm: ViewModel) -> None:
        """Render `phase`, kèm `running_agent` chỉ khi khác None (ruling 1)."""
        self.update(Content(render_state(vm)))


class TimelinePanel(DataTable[str]):
    """Bảng timeline: mỗi `TimelineNode` một dòng, đúng thứ tự projection.

    Chặn chiều cao (P12-001): timeline mọc theo từng event nên để `auto` thì sau
    vài chục event nó chiếm trọn màn hình và đẩy plan/checks/goal ra ngoài.
    `DataTable` tự cuộn nên không mất dòng nào.
    """

    DEFAULT_CSS = """
    TimelinePanel {
        max-height: 8;
    }
    """

    def on_mount(self) -> None:
        """Tạo cột một lần khi mount (seq/phase/agent/started_at)."""
        if not self.columns:
            self.add_columns(*_TIMELINE_COLUMNS)

    def update_from(self, vm: ViewModel) -> None:
        """Clear rồi rebuild toàn bộ dòng theo `vm.timeline` (ruling 2)."""
        if not self.columns:
            self.add_columns(*_TIMELINE_COLUMNS)
        self.clear()
        for row in render_timeline_rows(vm):
            self.add_row(*row)


class PlanPanel(Static):
    """Plan đang chờ duyệt: summary + task (ruling 7).

    Giới hạn chiều cao + tự cuộn: plan thật dài vài chục dòng, để `auto` thì nó
    đẩy `ChecksPanel`/`ReviewPanel`/`GoalInput` ra ngoài vùng nhìn thấy.
    """

    DEFAULT_CSS = """
    PlanPanel {
        max-height: 14;
        overflow-y: auto;
    }
    """

    def update_from(self, vm: ViewModel) -> None:
        """Render plan, hoặc placeholder khi chưa có (ruling 7)."""
        self.update(Content(render_plan(vm)))


class ChecksPanel(Static):
    """Kết quả lần chạy check gần nhất, mỗi check một dòng (ruling 8)."""

    DEFAULT_CSS = """
    ChecksPanel {
        max-height: 10;
        overflow-y: auto;
    }
    """

    def update_from(self, vm: ViewModel) -> None:
        """Render danh sách check, hoặc placeholder khi chưa chạy (ruling 8)."""
        self.update(Content(render_checks(vm)))


class ReviewPanel(Static):
    """Danh sách `ReviewComment` của review mới nhất."""

    def update_from(self, vm: ViewModel) -> None:
        """Render từng issue, hoặc placeholder khi rỗng (ruling 3)."""
        self.update(Content(render_review(vm)))


class ContextGauge(Static):
    """Chỉ số context của agent (hiện luôn n/a — không có nguồn dữ liệu)."""

    def update_from(self, vm: ViewModel) -> None:
        """Render `ContextStatus`, hoặc placeholder khi None (ruling 4)."""
        self.update(Content(render_context(vm)))


class GoalInput(Input):
    """Ô nhập Goal; chỉ thu text — app.py sở hữu việc xử lý submit (ruling 5)."""

    def __init__(self) -> None:
        super().__init__(placeholder=_GOAL_PLACEHOLDER)


# ── pure renderer (deterministic, không I/O, không mutate ViewModel) ────────
def render_state(vm: ViewModel) -> str:
    """Chuỗi cho `StateBadge`: phase, thêm agent chỉ khi `running_agent` khác None."""
    if vm.running_agent is None:
        return f"Phase: {vm.phase.value}"
    return f"Phase: {vm.phase.value} | Agent: {vm.running_agent.value}"


def render_timeline_rows(vm: ViewModel) -> list[tuple[str, str, str, str]]:
    """Dòng bảng cho `TimelinePanel`, giữ nguyên thứ tự `vm.timeline`."""
    return [
        (
            str(node.seq),
            node.phase.value,
            node.agent.value if node.agent is not None else "",
            node.started_at.isoformat(),
        )
        for node in vm.timeline
    ]


def render_plan(vm: ViewModel) -> str:
    """Chuỗi cho `PlanPanel`: summary + từng task, hoặc placeholder khi chưa có plan."""
    plan = vm.plan
    if plan is None:
        return _NO_PLAN
    lines = [f"Plan ({len(plan.tasks)} task): {plan.summary}"]
    for task in plan.tasks:
        lines.append(f"  - [{task.id}] {task.title}")
        if task.detail:
            lines.append(f"      {task.detail}")
    return "\n".join(lines)


def render_checks(vm: ViewModel) -> str:
    """Chuỗi cho `ChecksPanel`: mỗi check một dòng, giữ thứ tự `vm.checks`."""
    if not vm.checks:
        return _NO_CHECKS
    return "\n".join(
        f"{'PASS' if check.passed else 'FAIL'}  {check.name}  {check.duration_s:.1f}s"
        for check in vm.checks
    )


def render_review(vm: ViewModel) -> str:
    """Chuỗi cho `ReviewPanel`: mọi issue (không lọc severity) hoặc placeholder."""
    if not vm.review_issues:
        return _NO_REVIEW_ISSUES
    return "\n".join(
        f"[{c.severity}] {c.file or ''}:{c.line if c.line is not None else ''} {c.body}"
        for c in vm.review_issues
    )


def render_context(vm: ViewModel) -> str:
    """Chuỗi cho `ContextGauge`: số liệu `ContextStatus` hoặc placeholder."""
    ctx = vm.context
    if ctx is None:
        return _NO_CONTEXT
    return (
        f"Context: {ctx.agent.value} | tokens={ctx.estimated_tokens} "
        f"| events={ctx.event_count} | checkpoint={ctx.needs_checkpoint} "
        f"| rotate={ctx.needs_rotate}"
    )
