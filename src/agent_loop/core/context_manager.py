"""ContextManager — assess/checkpoint/rotate/verify (P8-002, reduced scope).

Concrete core collaborator (§1.1/§3): đánh giá heuristic cần checkpoint/rotate,
ghi mốc handoff, xoay window, và verify cấu trúc snapshot vs event log. MVP
heuristic — KHÔNG tokenizer thật, KHÔNG PTY, KHÔNG tự /compact/restart.

`resume()` (replay event log) KHÔNG thuộc task này — thuộc P8-003
(SessionService.resume). Component này KHÔNG emit event, KHÔNG persist Session,
KHÔNG dùng EventStore/StateRepository/SessionService/Orchestrator/EventBus/
PromptManager/AgentAdapter.

Frozen decisions (P8-002):
1. `assess` thuần, không I/O.
2. `estimated_tokens` chỉ lấy từ `registry.get(agent).estimated_tokens`.
3. Ngưỡng: needs_checkpoint = event_count >= checkpoint_after_events;
   needs_rotate = event_count >= rotate_after_events.
4. `last_checkpoint_at`: mapping in-memory session_id → datetime (không đổi schema).
5. `checkpoint`: build Handoff, lưu đúng 1 HANDOFF artifact (iteration=window,
   meta={}), ghi checkpoint time, trả Handoff. Không emit, không save Session.
6. `rotate`: checkpoint → window+1 → tạo windows_dir → ghi handoff.md → trả
   Session copy mới (không mutate/không save input).
7. `verify`: kiểm cấu trúc thuần (session_id khớp, seq tăng nghiêm, không trùng,
   updated_at >= created_at). Không replay, không so payload.

`core` → domain (ContextStatus/Handoff/Session/Event/Task/Review/enums) + core
collaborator (WorkspaceManager/ArtifactManager/AgentSessionRegistry) +
config (ContextConfig) + stdlib.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

from ..domain.enums import AgentName, ArtifactKind
from ..domain.events import Event
from ..domain.models import ContextStatus, Handoff, Session
from .agent_session import AgentSessionRegistry
from .artifact_manager import ArtifactManager
from .config import ContextConfig
from .workspace import WorkspaceManager

_HANDOFF_FILE = "handoff.md"


class ContextManager:
    """Heuristic context assessment + checkpoint/rotate/verify (MVP, no resume)."""

    def __init__(
        self,
        *,
        workspace: WorkspaceManager,
        artifacts: ArtifactManager,
        registry: AgentSessionRegistry,
        config: ContextConfig,
    ) -> None:
        self._workspace = workspace
        self._artifacts = artifacts
        self._registry = registry
        self._config = config
        self._last_checkpoint_at: dict[str, datetime] = {}

    def assess(
        self, session: Session, *, agent: AgentName, event_count: int
    ) -> ContextStatus:
        """Heuristic thuần → ContextStatus; token lấy từ registry (Decision 1/2/3)."""
        return ContextStatus(
            agent=agent,
            estimated_tokens=self._registry.get(agent).estimated_tokens,
            event_count=event_count,
            needs_checkpoint=event_count >= self._config.checkpoint_after_events,
            needs_rotate=event_count >= self._config.rotate_after_events,
            last_checkpoint_at=self._last_checkpoint_at.get(session.id),
        )

    async def checkpoint(self, session: Session) -> Handoff:
        """Build Handoff, lưu 1 HANDOFF artifact, ghi checkpoint time; trả Handoff."""
        handoff = self._build_handoff(session)
        self._artifacts.save(
            ArtifactKind.HANDOFF,
            handoff.model_dump_json(),
            iteration=session.window,
            meta={},
        )
        self._last_checkpoint_at[session.id] = handoff.created_at
        return handoff

    async def rotate(self, session: Session) -> Session:
        """Checkpoint → tạo window mới + seed handoff.md → trả Session copy mới."""
        handoff = await self.checkpoint(session)
        new_window = session.window + 1
        window_dir = self._workspace.windows_dir(session.id, new_window)
        window_dir.mkdir(parents=True, exist_ok=True)
        (window_dir / _HANDOFF_FILE).write_text(
            handoff.model_dump_json(), encoding="utf-8"
        )
        return session.model_copy(update={"window": new_window})

    def verify(self, session: Session, events: Sequence[Event]) -> bool:
        """Kiểm cấu trúc thuần (Decision 7); không replay, không so payload."""
        if session.updated_at < session.created_at:
            return False
        prev_seq: int | None = None
        for event in events:
            if event.session_id != session.id:
                return False
            if prev_seq is not None and event.seq <= prev_seq:
                return False
            prev_seq = event.seq
        return True

    def _build_handoff(self, session: Session) -> Handoff:
        plan = session.plan
        if plan is not None:
            summary = plan.summary
            open_tasks = [task for task in plan.tasks if not task.done]
        else:
            summary = session.goal
            open_tasks = []
        return Handoff(
            session_id=session.id,
            from_window=session.window,
            goal=session.goal,
            summary=summary,
            open_tasks=open_tasks,
            last_review=session.reviews[-1] if session.reviews else None,
            created_at=datetime.now(UTC),
        )
