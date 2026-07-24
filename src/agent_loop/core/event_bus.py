"""EventBus — asyncio pub/sub thuần cho event runtime (P7-001).

Bộ phát message tối giản (§1.1): Orchestrator publish; EventStore + ViewModel
subscribe (được wiring ở composition root, KHÔNG do bus biết). Bus chỉ giữ danh
sách subscriber theo thứ tự đăng ký và giao `Event` tuần tự. Là projection driver,
KHÔNG phải nguồn sự thật (event log mới là — §12.2).

Frozen rulings (P7-001):
- Subscriber async duy nhất: `Callable[[Event], Awaitable[None]]`.
- API: `subscribe(subscriber) -> None`; `async publish(event) -> None`.
- Bus KHÔNG tạo/sửa/cấp `Event.seq` — nhận Event dựng sẵn, giao nguyên trạng.
- Giao tuần tự theo thứ tự đăng ký. KHÔNG gather/create_task/queue/lock/semaphore.
- Exception subscriber: fail-fast, propagate ngay; subscriber sau KHÔNG được gọi.
- `publish` chỉ trả về sau khi mọi subscriber đã gọi xong.
- Trùng subscription hợp lệ, gọi độc lập; lưu theo thứ tự đăng ký.
- KHÔNG unsubscribe/topic/filter/priority/replay/buffering.

Chỉ phụ thuộc `domain` (Event) + stdlib typing. Bus KHÔNG biết EventStore,
Orchestrator, WorkflowEngine, StateRepository, Session, Timeline, ViewModel.
"""

from collections.abc import Awaitable, Callable

from ..domain.events import Event

Subscriber = Callable[[Event], Awaitable[None]]


class EventBus:
    """Pub/sub asyncio: giữ subscriber theo thứ tự đăng ký, giao Event tuần tự."""

    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []

    def subscribe(self, subscriber: Subscriber) -> None:
        """Đăng ký một subscriber async; trùng cho phép (gọi độc lập, giữ thứ tự)."""
        self._subscribers.append(subscriber)

    async def publish(self, event: Event) -> None:
        """Giao `event` tuần tự theo thứ tự đăng ký.

        Fail-fast: subscriber raise → propagate ngay, subscriber sau KHÔNG gọi.
        Chỉ trả về sau khi mọi subscriber đã gọi được await xong.
        """
        for subscriber in self._subscribers:
            await subscriber(event)
