"""Textual App — render `ViewModel`, zero business logic (P9-003D, P10-003).

App là *composition* của presentation layer (§1.1/§3): sở hữu `EventBus`,
`ViewModelBuilder`, năm widget, và ĐÚNG MỘT worker tiêu thụ event. UI không
subscribe event thô để render — worker fold event qua builder rồi đẩy `ViewModel`
xuống widget.

Frozen rulings (P9-003D):
1. `AgentLoopApp(App[None])`; sở hữu bus + builder + 7 widget (P12-001 thêm
   `PlanPanel`/`ChecksPanel`; trước đó là 5).
2. Startup: tạo widget (`compose`) → mount → subscribe bus ĐÚNG MỘT chỗ (`on_mount`).
3. Đúng MỘT worker: nhận `Event` từ bus → `builder.apply(event)` → update widget.
   KHÔNG batching/debounce/buffering/polling/gather/create_task ngoài worker đó.
4. Mỗi `ViewModel` đẩy tới StateBadge/TimelinePanel/PlanPanel/ChecksPanel/
   ReviewPanel/ContextGauge. `GoalInput` KHÔNG bao giờ nhận update.
5. Submit goal: KHÔNG gọi Orchestrator trực tiếp — phát callback do App sở hữu.
   KHÔNG tự động bắt đầu planning.

Hành động WAITING_FOR_USER (P10-003) — cùng nguyên tắc ruling 5: App chỉ *phát
callback*, KHÔNG biết Orchestrator tồn tại.
6. `action_approve`/`action_continue`/`action_abort` (key binding) và inject
   (goal bắt đầu bằng "!") mỗi cái phát đúng một callback do caller inject.
7. Callback là `None` → hành động bị bỏ qua im lặng (không paused session nào).
8. Callback KHÔNG bao giờ sửa `ViewModel`/widget — UI chỉ cập nhật khi event từ
   EventBus đi qua `_consume_event`.

Reuse nhiều session + key binding (P10-005A):
9. `reset_view()` là hành động THUẦN presentation: gọi `builder.reset()` rồi render
   snapshot trung tính. Gọi ĐÚNG MỘT chỗ — ngay trước `on_goal` trong
   `on_input_submitted` — để read-model sẵn sàng cho `session_id` mới. KHÔNG chạm
   Orchestrator/Session/persistence, KHÔNG emit event, KHÔNG reset khi inject.
10. Binding hành động: ctrl+p (approve) / ctrl+r (continue) / ctrl+b (abort), tất cả
    `priority=True` vì `Input` đang focus xử lý key trước App. Ba key này KHÔNG đụng
    phím sửa text của `Input`; ctrl+a/ctrl+x trả lại cho `Input` (home/cut).
    **Sửa đổi (P12-002)**: abort dời từ ctrl+q sang ctrl+b. Bản cũ đè ctrl+q của
    Textual (`action="quit"`) nên app KHÔNG còn phím thoát nào: ctrl+c chạy
    `action_help_quit`, đi tìm binding quit để mách người dùng, không thấy, rồi im
    lặng — muốn ra phải kill tiến trình. Tệ hơn: ctrl+q là phím thoát theo phản xạ,
    mà ở đây bấm vào là abort session thành FAILED. Trả ctrl+q về cho quit (kế thừa
    từ `App`, không khai báo lại ở đây) và đặt abort ở một phím không phản xạ.

Error surface (P10-006) — lỗi runtime phải THẤY được, không kẹt im lặng (R1):
11. App sở hữu ĐÚNG MỘT chuỗi lỗi tạm `self.error: str | None`. Thuần presentation:
    KHÔNG persist, KHÔNG emit, KHÔNG đưa vào EventBus, KHÔNG vào `ViewModel`/
    `Timeline`/payload event. Không có EventType/field/widget/port/model mới.
12. Nguồn phát hiện là `Worker.StateChanged` do Textual *đẩy* tới App (không polling,
    không task phụ). Runner đã `except` lỗi vào cờ của chính nó nên worker kết thúc
    SUCCESS và `worker.error` là None → App đọc thêm cờ `last_error` của owner
    callback `on_goal` bằng `getattr` (duck-typed, KHÔNG import main/GoalRunner).
13. Lỗi đã báo được ghi nhớ theo *identity* để không báo lại: goal mới xóa chuỗi lỗi,
    và cờ `last_error` cũ (runner không tự xóa) không làm lỗi cũ hiện lại.
14. Render dùng lại `StateBadge`: có lỗi → "ERROR: <message>"; không có lỗi →
    `StateBadge` render y như trước. Timeline/Review/Context luôn theo `ViewModel`.

App KHÔNG sở hữu planning/implement/checks/review/persistence/session loading.
KHÔNG import container, orchestrator, session_service, repository, workspace,
artifact_manager; KHÔNG dùng asyncio.gather hay create_task.
"""

from collections.abc import Callable

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.content import Content
from textual.widgets import Footer, Header
from textual.worker import Worker, WorkerState

from ...core.event_bus import EventBus
from ...domain.events import Event
from .view_model import ViewModel, ViewModelBuilder
from .widgets import (
    ChecksPanel,
    ContextGauge,
    GoalInput,
    PlanPanel,
    ReviewPanel,
    StateBadge,
    TimelinePanel,
)

GoalCallback = Callable[[str], None]
ActionCallback = Callable[[], None]

_WORKER_NAME = "event-consumer"

_INJECT_PREFIX = "!"

_ERROR_PREFIX = "ERROR: "

# Cờ lỗi mà owner của `on_goal` phơi ra (GoalRunner.last_error). Đọc bằng getattr
# để KHÔNG import main/GoalRunner vào presentation (ruling 12).
_LAST_ERROR_ATTR = "last_error"


def _describe(error: BaseException) -> str:
    """Chuỗi hiển thị cho một exception: "<Type>: <message>".

    Exception không có message (vd `RuntimeError()`) → chỉ tên lớp, tránh hiện
    "RuntimeError: " lửng lơ. Thuần hàm, không I/O.
    """
    message = str(error)
    if not message:
        return type(error).__name__
    return f"{type(error).__name__}: {message}"


class AgentLoopApp(App[None]):
    """Textual App: render ViewModel do một worker fold từ EventBus."""

    TITLE = "agent-loop"

    # Hành động WAITING_FOR_USER (P10-003) — chỉ phát callback, không gọi Orchestrator.
    # `priority=True` (P10-005A ruling 10): `Input` đang focus xử lý key TRƯỚC App,
    # nên binding thường không bao giờ nổi lên. Ba key này không đụng phím sửa text.
    # ctrl+q KHÔNG có ở đây một cách CÓ CHỦ Ý: để nguyên binding `quit` kế thừa từ
    # `App` (P12-002). Khai báo lại key đó cho hành động khác là xóa sạch đường
    # thoát của app.
    BINDINGS = [
        Binding("ctrl+p", "approve", "Approve", priority=True),
        Binding("ctrl+r", "continue", "Continue", priority=True),
        Binding("ctrl+b", "abort", "Abort", priority=True),
    ]

    def __init__(
        self,
        *,
        event_bus: EventBus | None = None,
        on_goal: GoalCallback | None = None,
        on_approve: ActionCallback | None = None,
        on_continue: ActionCallback | None = None,
        on_abort: ActionCallback | None = None,
        on_inject: GoalCallback | None = None,
    ) -> None:
        super().__init__()
        self.event_bus = event_bus if event_bus is not None else EventBus()
        self._builder = ViewModelBuilder()
        self._on_goal = on_goal
        self._on_approve = on_approve
        self._on_continue = on_continue
        self._on_abort = on_abort
        self._on_inject = on_inject
        # Chuỗi lỗi TẠM của UI (ruling 11): không persist, không emit, không vào bus.
        self.error: str | None = None
        # Exception đã báo (theo identity) để không báo lại cờ cũ (ruling 13).
        self._seen_error: BaseException | None = None
        self.view_model = ViewModel()
        self.state_badge = StateBadge()
        self.timeline_panel = TimelinePanel()
        self.plan_panel = PlanPanel()
        self.checks_panel = ChecksPanel()
        self.review_panel = ReviewPanel()
        self.context_gauge = ContextGauge()
        self.goal_input = GoalInput()

    # ── composition ────────────────────────────────────────────────────────
    def compose(self) -> ComposeResult:
        """Tạo cây widget (ruling 2): badge/timeline/plan/checks/review/gauge + goal.

        Plan đứng ngay dưới timeline vì đó là thứ người dùng phải đọc để bấm
        approve. Phần hiển thị nằm trong `VerticalScroll` còn `GoalInput` là anh
        em của nó, KHÔNG nằm trong: với `Vertical` phẳng, plan + checks + timeline
        cộng lại vượt chiều cao terminal và đẩy ô nhập goal ra ngoài màn hình
        (đo được ở 80x24 và 142x33 — goal_input rơi xuống y=35). Vùng cuộn co lại
        theo không gian còn lại nên ô nhập luôn thấy được.
        """
        yield Header()
        yield VerticalScroll(
            self.state_badge,
            self.timeline_panel,
            self.plan_panel,
            self.checks_panel,
            self.review_panel,
            self.context_gauge,
        )
        yield self.goal_input
        yield Footer()

    def on_mount(self) -> None:
        """Subscribe bus ĐÚNG MỘT chỗ + render snapshot khởi tạo (ruling 2)."""
        self.event_bus.subscribe(self._consume_event)
        self._render(self.view_model)

    # ── worker: bus → builder → widget (ruling 3) ──────────────────────────
    async def _consume_event(self, event: Event) -> None:
        """Worker duy nhất: fold một `Event` rồi đẩy `ViewModel` xuống widget.

        Không batching/debounce/buffering: mỗi event xử lý ngay, tuần tự theo thứ
        tự bus giao. `DomainError` từ builder được giữ lại ở biên UI (không phá
        vòng lặp Orchestrator qua bus fail-fast).
        """
        self.view_model = self._builder.apply(event)
        self._render(self.view_model)

    def _render(self, vm: ViewModel) -> None:
        """Đẩy `vm` tới 6 widget hiển thị; `GoalInput` không nhận update (ruling 4).

        Có lỗi UI → `StateBadge` render "ERROR: <message>" thay cho phase (ruling 14);
        không có lỗi → y như trước. Các widget còn lại luôn theo `ViewModel` (lỗi là
        chuyện của presentation, KHÔNG chạm read-model).
        """
        if self.error is None:
            self.state_badge.update_from(vm)
        else:
            # `Content` như mọi panel khác (widgets ruling 9): message lỗi có thể
            # chứa `[...]` và Rich markup sẽ nuốt mất đoạn đó.
            self.state_badge.update(Content(f"{_ERROR_PREFIX}{self.error}"))
        self.timeline_panel.update_from(vm)
        self.plan_panel.update_from(vm)
        self.checks_panel.update_from(vm)
        self.review_panel.update_from(vm)
        self.context_gauge.update_from(vm)

    # ── input: goal submit / inject (ruling 5, P10-003 ruling 7) ───────────
    def on_input_submitted(self, event: GoalInput.Submitted) -> None:
        """Phát callback do App sở hữu; KHÔNG gọi Orchestrator, KHÔNG tự planning.

        Text mở đầu bằng `!` là *instruction* cho run đang chạy → `on_inject`;
        còn lại là goal mới → `on_goal`. Cùng một ô nhập, hai callback riêng —
        App KHÔNG tự quyết định dựa trên state (đó là việc của người nhận).
        """
        text = event.value.strip()
        event.input.value = ""
        if not text:
            return
        if text.startswith(_INJECT_PREFIX):
            instruction = text[len(_INJECT_PREFIX) :].strip()
            if instruction and self._on_inject is not None:
                self._on_inject(instruction)
            return
        if self._on_goal is not None:
            self.clear_error()
            self.reset_view()
            self._on_goal(text)

    # ── error surface (P10-006) ────────────────────────────────────────────
    def clear_error(self) -> None:
        """Xóa chuỗi lỗi tạm + ghi nhớ cờ hiện tại của runner là "đã xử lý".

        Runner KHÔNG tự xóa `last_error` (hành vi của nó bị freeze), nên chỉ xóa
        `self.error` là chưa đủ: lần worker kết thúc kế tiếp sẽ thấy lại cờ cũ và
        báo lại lỗi đã cũ. Vì vậy nhớ *identity* của exception đã báo (ruling 13).
        """
        self.error = None
        self._seen_error = self._runner_error()

    def show_error(self, message: str) -> None:
        """Đặt chuỗi lỗi tạm rồi render lại (ruling 11/14).

        Thuần presentation: KHÔNG persist, KHÔNG emit, KHÔNG đẩy vào EventBus.
        `ViewModel`/Timeline không bị chạm — chỉ `StateBadge` đổi nội dung.
        """
        self.error = message
        self._render(self.view_model)

    def _runner_error(self) -> BaseException | None:
        """Đọc cờ `last_error` của owner callback `on_goal` (duck-typed, ruling 12).

        Dùng `getattr` để presentation KHÔNG import `main`/`GoalRunner` (sẽ là
        dependency hướng ra ngoài). Callback không phải bound method, hoặc owner
        không có cờ → None.
        """
        owner = getattr(self._on_goal, "__self__", None)
        error = getattr(owner, _LAST_ERROR_ATTR, None)
        return error if isinstance(error, BaseException) else None

    def on_worker_state_changed(self, event: Worker.StateChanged) -> None:
        """Worker kết thúc → soi cờ lỗi của runner và hiện ra nếu là lỗi MỚI.

        Đây là hook *push* của Textual (ruling 12): không polling, không timer,
        không task phụ. Runner `except` lỗi vào cờ của chính nó nên worker về
        SUCCESS và `event.worker.error` là None — phải đọc cờ mới thấy lỗi.
        """
        if event.worker.state is WorkerState.PENDING:
            return
        if event.worker.state is WorkerState.RUNNING:
            return
        error = self._runner_error()
        if error is None or error is self._seen_error:
            return
        self._seen_error = error
        self.show_error(_describe(error))

    def reset_view(self) -> None:
        """Dọn read-model để nhận session MỚI (P10-005A ruling 9).

        Thuần presentation: thay `Timeline` trong builder rồi render snapshot trung
        tính. KHÔNG chạm Orchestrator/Session/persistence, KHÔNG emit event. Gọi
        TRƯỚC `on_goal` để event đầu tiên của session mới không đụng `session_id`
        mà Timeline cũ đã ghim.
        """
        self.view_model = self._builder.reset()
        self._render(self.view_model)

    # ── hành động WAITING_FOR_USER (P10-003) — chỉ phát callback ───────────
    def action_approve(self) -> None:
        """Phát `on_approve`; App KHÔNG gọi Orchestrator, KHÔNG sửa state/ViewModel."""
        if self._on_approve is not None:
            self._on_approve()

    def action_continue(self) -> None:
        """Phát `on_continue` (Textual không cho tên action `continue_`)."""
        if self._on_continue is not None:
            self._on_continue()

    def action_abort(self) -> None:
        """Phát `on_abort`."""
        if self._on_abort is not None:
            self._on_abort()

    @property
    def worker_name(self) -> str:
        """Tên worker duy nhất (dùng cho assertion/debug)."""
        return _WORKER_NAME
