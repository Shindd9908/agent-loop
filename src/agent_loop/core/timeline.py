"""Timeline — projection replayable từ event log (P9-001).

Projection **thuần, đọc-only** (§1.1/§3): fold chuỗi `Event` → `list[TimelineNode]`.
Là nguồn cho replay/debug/audit; KHÔNG tự chạy gì, không I/O, không async.

Frozen rulings (P9-001):
1. Một `Event` → đúng một `TimelineNode` (không nhóm theo step/state period/milestone).
2. `TimelineNode.seq = Event.seq` (không đánh số lại).
3. Mọi `EventType` đều tạo node (không bỏ qua loại nào).
4. Field không có nguồn dữ liệu trong payload → giữ `None`/`[]`. Payload event hiện
   tại (`payload={}` theo ruling P7-005C) KHÔNG chở prompt/output/diff/review ref,
   `CheckResult`, token, hay duration → KHÔNG suy diễn, để trống.
5. Phase chạy khởi tạo `State.IDLE`; chỉ `STATE_CHANGED` cập nhật, và node của chính
   event đó đã dùng phase đích. `dst` thiếu/sai → `DomainError`.
6. Trùng `seq` → no-op (không thêm node, không raise) ⇒ projection idempotent.
7. KHÔNG validate seq tăng dần/liền mạch; giữ đúng thứ tự append/input.
8. Event đầu tiên chốt `session_id`; event sau khác `session_id` → `DomainError`.
9. `type` không phải `EventType` hợp lệ → `DomainError`.
10. `nodes()` trả *shallow copy*, không trả list nội bộ.
11. `rebuild()` dựng `cls()` rồi gọi `append_from_event` từng event (không nhân bản
    logic projection).

Chỉ phụ thuộc `domain` + stdlib `collections.abc`. KHÔNG subscribe EventBus, không
đọc EventStore/Session/artifact, không persist, không emit, không sửa `Event`,
không import core collaborator khác / ports / infra / presentation / asyncio / pathlib.
"""

from collections.abc import Sequence

from ..domain.enums import EventType, State
from ..domain.errors import DomainError
from ..domain.events import Event
from ..domain.models import TimelineNode


class Timeline:
    """Projection replayable: chuỗi `Event` → `list[TimelineNode]` (§4.2)."""

    def __init__(self) -> None:
        self._nodes: list[TimelineNode] = []
        self._seen_seqs: set[int] = set()
        self._session_id: str | None = None
        self._phase: State = State.IDLE

    def append_from_event(self, event: Event) -> None:
        """Project một `Event` thành đúng một `TimelineNode` (idempotent theo `seq`).

        Raise `DomainError` nếu: `type` không phải `EventType`, `session_id` lệch khỏi
        event đầu tiên, hoặc `STATE_CHANGED` thiếu/sai khóa `dst`.
        """
        if not isinstance(event.type, EventType):
            raise DomainError(f"Unknown event type: {event.type!r}")

        if self._session_id is None:
            self._session_id = event.session_id
        elif event.session_id != self._session_id:
            raise DomainError(
                f"Event session mismatch: expected {self._session_id}, got {event.session_id}"
            )

        if event.seq in self._seen_seqs:
            return

        if event.type is EventType.STATE_CHANGED:
            self._phase = self._read_dst(event)

        self._nodes.append(
            TimelineNode(
                seq=event.seq,
                phase=self._phase,
                agent=event.agent,
                started_at=event.timestamp,
            )
        )
        self._seen_seqs.add(event.seq)

    def nodes(self) -> list[TimelineNode]:
        """Trả shallow copy danh sách node theo đúng thứ tự đã append."""
        return list(self._nodes)

    @classmethod
    def rebuild(cls, events: Sequence[Event]) -> "Timeline":
        """Dựng lại Timeline từ event log: fold `events` qua `append_from_event`."""
        timeline = cls()
        for event in events:
            timeline.append_from_event(event)
        return timeline

    @staticmethod
    def _read_dst(event: Event) -> State:
        """Đọc phase đích từ `STATE_CHANGED.payload['dst']` (thiếu/sai → DomainError)."""
        if "dst" not in event.payload:
            raise DomainError(f"STATE_CHANGED event {event.seq} missing 'dst' payload key")
        raw = event.payload["dst"]
        try:
            return State(str(raw))
        except ValueError as exc:
            raise DomainError(
                f"STATE_CHANGED event {event.seq} has invalid 'dst': {raw!r}"
            ) from exc
