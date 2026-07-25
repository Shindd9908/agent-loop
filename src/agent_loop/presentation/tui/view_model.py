"""ViewModel + ViewModelBuilder — read-model cho UI (P9-002).

Lớp đệm để TUI **không** subscribe event thô (§1.1/§3): builder fold chuỗi `Event`
→ `ViewModel` đọc-sẵn. Zero business logic, thuần đồng bộ, deterministic — test
được không cần Textual.

Frozen rulings (P9-002):
1. `ViewModel` giữ đúng 8 field §4.2 với default trung tính; không thêm/bớt field.
2. `ViewModelBuilder` no-arg, tự sở hữu một `Timeline`; KHÔNG inject Session,
   EventBus, ContextManager, ArtifactManager, EventStore, repository.
3. API đúng `apply(event) -> ViewModel`; KHÔNG rebuild/current/view/snapshot/
   from_session/apply_session.
4. Projection event giao cho `Timeline`; `phase` = phase của node mới nhất.
   `DomainError` từ Timeline (session lệch, `dst` thiếu/sai) propagate nguyên trạng.
5. `event.agent` khác None → cập nhật `running_agent`; None → giữ agent trước đó;
   phase kết quả là DONE/FAILED → `running_agent = None`. KHÔNG suy agent từ
   `EventType`.
6. Field không có nguồn trong payload event hiện tại giữ trung tính vĩnh viễn:
   `progress=0.0`, `review_issues=[]`, `checks=[]`, `context=None`, `iteration=0`.
   KHÔNG suy diễn từ phase/độ dài timeline, KHÔNG đọc Session, KHÔNG bơm payload.
7. Mỗi `apply` trả về `ViewModel` MỚI; snapshot cũ không bao giờ bị sửa; list field
   của mỗi snapshot độc lập.

Reuse nhiều session (P10-005A):
8. `reset()` là API DUY NHẤT được thêm: thay `Timeline` bằng instance mới + xóa
   `running_agent` + trả `ViewModel()` trung tính. KHÔNG nới lỏng validate lệch
   session của Timeline (P9-001 ruling 8) — một Timeline vẫn chỉ chứa một session;
   sang session mới thì THAY Timeline. Không I/O, không emit, không sửa snapshot cũ.

Frozen ruling bổ sung (P10-005A):
8. `reset()` là API DUY NHẤT được thêm: thay `Timeline` bằng instance mới, xóa
   `running_agent`, trả `ViewModel` trung tính mới. KHÔNG I/O, KHÔNG emit event,
   KHÔNG sửa snapshot đã trả trước đó, KHÔNG nới lỏng validate mixed-session của
   `Timeline` (một `Timeline` vẫn chỉ chứa đúng một session).

Chỉ phụ thuộc pydantic + `domain` + `core.timeline`. KHÔNG import EventBus (P9-003
sở hữu wrapper async + wiring ở composition root), ports, infra, orchestrator,
session_service, context_manager, workspace, artifact_manager, event_store,
asyncio, pathlib, textual.
"""

from pydantic import BaseModel

from ...core.timeline import Timeline
from ...domain.enums import AgentName, State
from ...domain.events import Event
from ...domain.models import CheckResult, ContextStatus, ReviewComment, TimelineNode

# Phase kết thúc: không còn agent nào đang chạy (ruling 5).
_TERMINAL_PHASES = (State.DONE, State.FAILED)


class ViewModel(BaseModel):
    """Projection đọc-sẵn cho UI (§4.2) — render thuần, không business logic."""

    phase: State = State.IDLE
    running_agent: AgentName | None = None
    progress: float = 0.0
    review_issues: list[ReviewComment] = []
    checks: list[CheckResult] = []
    context: ContextStatus | None = None
    iteration: int = 0
    timeline: list[TimelineNode] = []


class ViewModelBuilder:
    """Fold `Event` → `ViewModel`; UI chỉ render kết quả này (§4.2)."""

    def __init__(self) -> None:
        self._timeline = Timeline()
        self._running_agent: AgentName | None = None

    def apply(self, event: Event) -> ViewModel:
        """Nạp một `Event` và trả snapshot `ViewModel` mới.

        Giao projection cho `Timeline` (idempotent theo `seq`); `DomainError` từ
        Timeline propagate nguyên trạng. Field không có nguồn dữ liệu giữ default
        trung tính — xem ruling 6.
        """
        self._timeline.append_from_event(event)
        nodes = self._timeline.nodes()
        phase = nodes[-1].phase if nodes else State.IDLE

        if event.agent is not None:
            self._running_agent = event.agent
        if phase in _TERMINAL_PHASES:
            self._running_agent = None

        return ViewModel(
            phase=phase,
            running_agent=self._running_agent,
            timeline=nodes,
        )

    def reset(self) -> ViewModel:
        """Bắt đầu session mới: `Timeline` mới + xóa `running_agent` (ruling 8).

        `Timeline` ghim `session_id` ở event đầu tiên (P9-001 ruling 8), nên muốn
        fold session khác thì phải *thay* Timeline — KHÔNG nới lỏng validate đó.
        Snapshot đã trả trước đây giữ list node riêng nên không bị ảnh hưởng.
        """
        self._timeline = Timeline()
        self._running_agent = None
        return ViewModel()
