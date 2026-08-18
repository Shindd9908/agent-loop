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
   **Sửa đổi (P12-001)**: Orchestrator nay phát PLAN_PRODUCED{summary,tasks},
   CHECKS_RAN{results} và REVIEW_PRODUCED{verdict,iteration,comments}, nên
   `plan`/`checks`/`review_issues`/`iteration` ĐÃ CÓ nguồn và được fold từ payload.
   `progress` và `context` vẫn trung tính vĩnh viễn — chưa event nào mang chúng.
   Nguyên tắc cũ giữ nguyên ở chỗ quan trọng nhất: read-model chỉ đọc payload
   event, KHÔNG đọc Session/artifact/đĩa và KHÔNG suy diễn từ phase.
9. Payload sai hình dạng KHÔNG được làm chết UI: parse hỏng → BỎ QUA event đó cho
   field tương ứng và giữ giá trị trước (event log cũ có `payload={}` vẫn fold
   được, chỉ là không có dữ liệu). Đây là ngoại lệ CÓ CHỦ Ý so với "fail-fast" của
   Timeline: `apply` chạy trong subscriber của EventBus, mà bus fail-fast sẽ ném
   lỗi ngược vào vòng lặp Orchestrator — một payload lạ không được phép giết run.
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

from pydantic import BaseModel, ValidationError

from ...core.timeline import Timeline
from ...domain.enums import AgentName, EventType, State
from ...domain.events import Event
from ...domain.models import (
    CheckResult,
    ContextStatus,
    Plan,
    ReviewComment,
    TimelineNode,
)

# Phase kết thúc: không còn agent nào đang chạy (ruling 5).
_TERMINAL_PHASES = (State.DONE, State.FAILED)


class ViewModel(BaseModel):
    """Projection đọc-sẵn cho UI (§4.2) — render thuần, không business logic."""

    phase: State = State.IDLE
    running_agent: AgentName | None = None
    progress: float = 0.0
    plan: Plan | None = None
    review_issues: list[ReviewComment] = []
    checks: list[CheckResult] = []
    context: ContextStatus | None = None
    iteration: int = 0
    timeline: list[TimelineNode] = []


def _parse_plan(payload: dict[str, object]) -> Plan | None:
    """PLAN_PRODUCED{summary,tasks} → `Plan`; payload lạ/thiếu → None (ruling 9)."""
    try:
        return Plan.model_validate(payload)
    except ValidationError:
        return None


def _parse_checks(payload: dict[str, object]) -> list[CheckResult] | None:
    """CHECKS_RAN{results} → list `CheckResult`; payload lạ/thiếu → None (ruling 9).

    Danh sách RỖNG hợp lệ (cấu hình không khai báo check nào) và khác None: nó
    ghi đè kết quả cũ, còn None nghĩa là "event này không mang dữ liệu, giữ nguyên".
    """
    results = payload.get("results")
    if not isinstance(results, list):
        return None
    try:
        return [CheckResult.model_validate(item) for item in results]
    except ValidationError:
        return None


def _parse_review(payload: dict[str, object]) -> tuple[list[ReviewComment], int] | None:
    """REVIEW_PRODUCED{comments,iteration} → (comments, iteration); lạ → None."""
    comments = payload.get("comments")
    if not isinstance(comments, list):
        return None
    iteration = payload.get("iteration")
    try:
        parsed = [ReviewComment.model_validate(item) for item in comments]
    except ValidationError:
        return None
    return parsed, iteration if isinstance(iteration, int) else 0


class ViewModelBuilder:
    """Fold `Event` → `ViewModel`; UI chỉ render kết quả này (§4.2)."""

    def __init__(self) -> None:
        self._timeline = Timeline()
        self._running_agent: AgentName | None = None
        # State tích lũy giữa các event, y như `_running_agent`: một `ViewModel`
        # phải mang plan/checks/review của cả session, không chỉ của event cuối.
        self._plan: Plan | None = None
        self._checks: list[CheckResult] = []
        self._review_issues: list[ReviewComment] = []
        self._iteration = 0

    def apply(self, event: Event) -> ViewModel:
        """Nạp một `Event` và trả snapshot `ViewModel` mới.

        Giao projection cho `Timeline` (idempotent theo `seq`); `DomainError` từ
        Timeline propagate nguyên trạng. `progress`/`context` giữ trung tính —
        chưa event nào mang chúng (ruling 6).
        """
        self._timeline.append_from_event(event)
        nodes = self._timeline.nodes()
        phase = nodes[-1].phase if nodes else State.IDLE

        if event.agent is not None:
            self._running_agent = event.agent
        if phase in _TERMINAL_PHASES:
            self._running_agent = None
        self._absorb(event)

        return ViewModel(
            phase=phase,
            running_agent=self._running_agent,
            plan=self._plan,
            review_issues=list(self._review_issues),
            checks=list(self._checks),
            iteration=self._iteration,
            timeline=nodes,
        )

    def _absorb(self, event: Event) -> None:
        """Lấy nội dung từ payload của 3 event có contract (ruling 6 sửa đổi).

        Parse hỏng → giữ giá trị cũ (ruling 9): event log cũ mang `payload={}`
        vẫn fold được, chỉ là không đóng góp dữ liệu.
        """
        if event.type is EventType.PLAN_PRODUCED:
            plan = _parse_plan(event.payload)
            if plan is not None:
                self._plan = plan
        elif event.type is EventType.CHECKS_RAN:
            checks = _parse_checks(event.payload)
            if checks is not None:
                self._checks = checks
        elif event.type is EventType.REVIEW_PRODUCED:
            review = _parse_review(event.payload)
            if review is not None:
                self._review_issues, self._iteration = review

    def reset(self) -> ViewModel:
        """Bắt đầu session mới: `Timeline` mới + xóa mọi state tích lũy (ruling 8).

        `Timeline` ghim `session_id` ở event đầu tiên (P9-001 ruling 8), nên muốn
        fold session khác thì phải *thay* Timeline — KHÔNG nới lỏng validate đó.
        Snapshot đã trả trước đây giữ list node riêng nên không bị ảnh hưởng.
        """
        self._timeline = Timeline()
        self._running_agent = None
        self._plan = None
        self._checks = []
        self._review_issues = []
        self._iteration = 0
        return ViewModel()
