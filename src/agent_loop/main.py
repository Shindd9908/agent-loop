"""Entry point ứng dụng — load config → Container → App → chạy (P10-001, P10-002).

`main()` là bốn bước tuyến tính, KHÔNG parse CLI (đó là `cli.py`). Mọi
construction thuộc `Container`; `main` chỉ nối các bước lại.

P10-002 bổ sung mảnh còn thiếu: nối `GoalInput` với `Orchestrator` THẬT qua
`GoalRunner` — callback `on_goal` do App phát ra, `GoalRunner` biến nó thành
đúng MỘT task orchestration:

    goal → SessionService.create → Container.build_orchestrator(session.id)
         → Orchestrator.run → publish event → EventBus → App → ViewModel → widget

`GoalRunner` KHÔNG chạm widget, KHÔNG sửa `ViewModel`, KHÔNG tạo `EventBus` mới
(dùng chung bus của container), KHÔNG queue/poll/busy-loop. Đúng một task
orchestration mỗi goal: goal thứ hai khi đang chạy bị TỪ CHỐI (no-op).
"""

from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from agent_loop.container import Container, build
from agent_loop.core.config import AppConfig, ConfigLoader
from agent_loop.domain.enums import State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import Session
from agent_loop.presentation.tui.app import AgentLoopApp

# approve/continue_ cùng chữ ký: (orchestrator, session) -> awaitable.
_ResumeAction = Callable[[Any, Session], Coroutine[Any, Any, Any]]


class GoalRunner:
    """Biến một goal text thành đúng MỘT task `Orchestrator.run` (P10-002).

    Sở hữu ranh giới sync→async: `on_goal` của App là callback sync, nên
    `submit()` chỉ *đăng ký* work với App (`run_worker`) — App là UI task duy
    nhất và cũng là owner của task orchestration đó. Không tạo task rời ngoài
    vòng đời App (không create_task trần, không background manager).

    `busy` là cờ tường minh: chỉ một run tại một thời điểm. Goal mới khi đang
    chạy → bỏ qua (không queue, không huỷ run đang chạy). Run kết thúc (thành
    công hay lỗi) → cờ hạ, goal kế tiếp được nhận.
    """

    def __init__(self, container: Container) -> None:
        self._container = container
        self._app: AgentLoopApp | None = None
        self.busy = False
        self.last_error: BaseException | None = None
        # Runtime handle của run hiện tại (P10-003): runner SỞ HỮU cặp
        # orchestrator ↔ session để phục vụ hành động WAITING_FOR_USER.
        self.orchestrator: Any | None = None
        self.session: Session | None = None

    def attach(self, app: AgentLoopApp) -> None:
        """Gắn App sở hữu task (App dựng sau runner vì cần `submit` làm callback)."""
        self._app = app

    def submit(self, goal: str) -> None:
        """Callback sync cho `AgentLoopApp.on_goal`: mở đúng một task cho `goal`.

        Đang có run → return ngay (goal thứ hai bị từ chối, không queue).
        """
        if self.busy:
            return
        self._start(self._run(goal))

    async def _run(self, goal: str) -> None:
        """Task orchestration duy nhất: create session → build → run.

        Event do Orchestrator publish đi qua bus dùng chung → App tự fold thành
        `ViewModel` (runner KHÔNG chạm widget/ViewModel). Lỗi được ghi lại và cờ
        `busy` luôn được hạ ở `finally` để goal kế tiếp chạy được.

        Orchestrator + Session được giữ lại (`self.orchestrator`/`self.session`)
        vì `run` TRẢ VỀ khi vào WAITING_FOR_USER — hành động approve/continue/
        abort/inject cần đúng cặp đó để tiếp tục (P10-003).
        """
        try:
            session_service = self._container.build_session_service()
            session = await session_service.create(
                goal, self._container.project_dir, self._container.config
            )
            self.session = session
            self.orchestrator = self._container.build_orchestrator(session.id)
            await self.orchestrator.run(session)
        except Exception as exc:  # UI boundary: một run lỗi không giết App.
            self.last_error = exc
        finally:
            self.busy = False

    # ── hành động WAITING_FOR_USER (P10-003) ───────────────────────────────
    def approve(self) -> None:
        """Callback `on_approve`: `Orchestrator.approve()` rồi chạy tiếp vòng lặp."""
        self._start_action(self._approve())

    def continue_(self) -> None:
        """Callback `on_continue`: `Orchestrator.continue_()` rồi chạy tiếp."""
        self._start_action(self._continue())

    def abort(self) -> None:
        """Callback `on_abort`: `Orchestrator.abort()` → FAILED (không chạy tiếp)."""
        self._start_action(self._abort())

    def inject(self, text: str) -> None:
        """Callback `on_inject`: `Orchestrator.enqueue_instruction(session, text)`."""
        self._start_action(self._inject(text))

    # ── action helpers ─────────────────────────────────────────────────────
    def _paused(self) -> tuple[Any, Session] | None:
        """Cặp (orchestrator, session) nếu đang có session paused; ngược lại None.

        Không có run nào, hoặc run đang chạy (`busy`), hoặc session không ở
        WAITING_FOR_USER → trả None → hành động bị BỎ QUA (không raise).
        """
        if self.busy or self.orchestrator is None or self.session is None:
            return None
        if self.session.state is not State.WAITING_FOR_USER:
            return None
        return self.orchestrator, self.session

    def _start_action(self, coro: Coroutine[Any, Any, None]) -> None:
        """Hành động WAITING_FOR_USER: chỉ mở task khi ĐANG có session paused.

        Không có App, hoặc không có session paused → đóng coroutine và BỎ QUA
        (không raise, không queue).
        """
        if self._paused() is None:
            coro.close()
            return
        self._start(coro)

    def _start(self, coro: Coroutine[Any, Any, None]) -> None:
        """Điểm DUY NHẤT mở task: một `run_worker` cho cả goal và user action.

        Không có App (chưa `attach`) → đóng coroutine và bỏ qua.
        """
        if self._app is None:
            coro.close()
            return
        self.busy = True
        self._app.run_worker(coro, exclusive=True)

    async def _approve(self) -> None:
        await self._resume(lambda orch, session: orch.approve(session))

    async def _continue(self) -> None:
        await self._resume(lambda orch, session: orch.continue_(session))

    async def _resume(self, action: _ResumeAction) -> None:
        """approve/continue: transition khỏi WAITING_FOR_USER rồi `run` tiếp.

        `Orchestrator.run` tiếp tục vòng lặp từ state mới (IMPLEMENTING) và lại
        trả về khi gặp terminal hoặc WAITING_FOR_USER kế tiếp.
        """
        try:
            paused = self._paused_or_raise()
            orchestrator, session = paused
            await action(orchestrator, session)
            await orchestrator.run(session)
        except Exception as exc:
            self.last_error = exc
        finally:
            self.busy = False

    async def _abort(self) -> None:
        """abort: `Orchestrator.abort()` → FAILED. KHÔNG gọi `run` (terminal)."""
        try:
            orchestrator, session = self._paused_or_raise()
            await orchestrator.abort(session)
        except Exception as exc:
            self.last_error = exc
        finally:
            self.busy = False

    async def _inject(self, text: str) -> None:
        """inject: enqueue instruction; session VẪN paused (không transition)."""
        try:
            orchestrator, session = self._paused_or_raise()
            await orchestrator.enqueue_instruction(session, text)
        except Exception as exc:
            self.last_error = exc
        finally:
            self.busy = False

    def _paused_or_raise(self) -> tuple[Any, Session]:
        """Cặp (orchestrator, session) đã xác nhận paused.

        `_start_action` đã kiểm trước khi mở task; đây là chốt cho trường hợp
        state đổi giữa lúc kiểm và lúc task chạy.
        """
        # `busy` đã bật bởi `_start_action` → kiểm tường minh, không qua `_paused`.
        orchestrator, session = self.orchestrator, self.session
        if orchestrator is None or session is None:
            raise DomainError("no active session for user action")
        if session.state is not State.WAITING_FOR_USER:
            raise DomainError(
                f"user action requires state {State.WAITING_FOR_USER.value}, "
                f"got {session.state.value}"
            )
        return orchestrator, session


def load_config(project_dir: Path) -> AppConfig:
    """Đọc `.agent-loop/config.yaml` (thiếu file → default an toàn)."""
    return ConfigLoader().load(project_dir)


def build_container(config: AppConfig, project_dir: Path) -> Container:
    """Dựng composition root cho `project_dir`."""
    return build(config, project_dir)


def build_runner(container: Container) -> GoalRunner:
    """Dựng `GoalRunner` (chưa gắn App — App cần `submit` làm callback trước)."""
    return GoalRunner(container)


def build_app(container: Container) -> AgentLoopApp:
    """Dựng TUI + nối `GoalInput` → `GoalRunner` (bus dùng chung với Orchestrator).

    Thứ tự: runner trước (App cần `runner.submit` làm `on_goal`), rồi
    `runner.attach(app)` để runner biết App nào sở hữu task. Callback đi qua
    keyword công khai `build_app(on_goal=...)` — KHÔNG chạm nội bộ `app.py`.
    """
    runner = build_runner(container)
    app = AgentLoopApp(
        event_bus=container.build_event_bus(),
        on_goal=runner.submit,
        on_approve=runner.approve,
        on_continue=runner.continue_,
        on_abort=runner.abort,
        on_inject=runner.inject,
    )
    runner.attach(app)
    return app


def main(project_dir: Path | None = None) -> None:
    """Load config → container → app (đã nối runner) → run."""
    target = project_dir if project_dir is not None else Path.cwd()
    config = load_config(target)
    container = build_container(config, target)
    app = build_app(container)
    app.run()


if __name__ == "__main__":
    main()
