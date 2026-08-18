"""SessionService — tạo/nạp/resume session, điều phối persistence (P3-006, P8-003).

`create` dựng `Session` mới (id ổn định, `state=IDLE`, `workflow_state` khởi tạo,
snapshot config/policy) → `ensure_session` → `StateRepository.save`. `load` nạp
qua `StateRepository.load`; thiếu → `DomainError` thông điệp tất định. `resume`
(P8-003) nạp snapshot → verify cấu trúc → fold event log reconcile `state`.

Phụ thuộc **port** `StateRepository`/`EventStore` (inject) + `WorkspaceManager` +
`ContextManager` (verify) — không phụ thuộc impl cụ thể (§12.2, AC3).

P10-012: `policy_config` inject qua constructor để `policy_snapshot` ghi ĐÚNG
policy đang được thực thi. Service KHÔNG đọc `policy.yaml` (đó là `PolicyLoader`)
và KHÔNG dò nội bộ `PolicyEngine` — composition root sở hữu việc nạp.

Resume (P8-003, snapshot-based reconcile — DESIGN §2 line 619):
- Snapshot là nguồn chính MỌI field; event log CHỈ để reconcile `state` (R1).
- Fold TOÀN BỘ log, idempotent; KHÔNG tail-detection (R3). Chỉ `STATE_CHANGED`
  cập nhật `session.state = payload["dst"]`; mọi event khác audit-only (R4).
- Thiếu snapshot → DomainError, KHÔNG dựng lại từ event (R5).
- `ContextManager.verify` False → DomainError (R6). KHÔNG emit/publish/save (R7/R8).
- KHÔNG rebuild AgentSessionRegistry (R9) — composition root lo.
"""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from agent_loop.core.config import AppConfig
from agent_loop.core.context_manager import ContextManager
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import EventType, State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import PolicyConfig, Session, WorkflowState
from agent_loop.ports import EventStore, StateRepository

_DEFAULT_WORKFLOW_NAME = "default"
_DEFAULT_WORKFLOW_VERSION = "1"


class SessionService:
    """Tạo/nạp `Session` qua `StateRepository` port + `WorkspaceManager`."""

    def __init__(
        self,
        workspace: WorkspaceManager,
        state_repo: StateRepository,
        *,
        event_store: EventStore | None = None,
        context_manager: ContextManager | None = None,
        policy_config: PolicyConfig | None = None,
    ) -> None:
        self.workspace = workspace
        self.state_repo = state_repo
        self._event_store = event_store
        self._context_manager = context_manager
        # Policy HIỆU LỰC do composition root nạp (P10-012). None → default, giữ
        # tương thích cho caller cũ; service KHÔNG tự đọc file, KHÔNG dò PolicyEngine.
        self._policy_config = policy_config

    async def create(self, goal: str, project_dir: Path, config: AppConfig) -> Session:
        """Dựng `Session` mới (IDLE), tạo thư mục, lưu snapshot; trả `Session` đã lưu."""
        session_id = uuid4().hex
        now = datetime.now(UTC)
        session = Session(
            id=session_id,
            goal=goal,
            project_dir=project_dir,
            state=State.IDLE,
            window=0,
            workflow_state=WorkflowState(
                workflow_name=_DEFAULT_WORKFLOW_NAME,
                workflow_version=_DEFAULT_WORKFLOW_VERSION,
                cursor=0,
                paused=False,
            ),
            policy_snapshot=self._policy_snapshot(),
            config_snapshot=config.model_dump(mode="json"),
            created_at=now,
            updated_at=now,
        )
        self.workspace.ensure_session(session_id)
        await self.state_repo.save(session)
        return session

    def _policy_snapshot(self) -> dict[str, object]:
        """Dump policy HIỆU LỰC; không inject → default (P10-012).

        Trước P10-012 hàm này luôn dump `PolicyConfig()` nên `policy_snapshot`
        ghi `allow_shell: true` dù `policy.yaml` đặt `false` — bản ghi audit nói
        ngược lại policy mà `PolicyEngine` thực thi (DEF-2). Dump là bản copy nên
        `PolicyConfig` được inject KHÔNG bị mutate.
        """
        config = self._policy_config if self._policy_config is not None else PolicyConfig()
        return config.model_dump(mode="json")

    async def load(self, session_id: str) -> Session:
        """Nạp `Session` qua port; thiếu → `DomainError` thông điệp tất định."""
        session = await self.state_repo.load(session_id)
        if session is None:
            raise DomainError(f"Session not found: {session_id}")
        return session

    async def resume(self, session_id: str) -> Session:
        """Snapshot-based resume (P8-003): load snapshot → verify → fold `state`.

        Snapshot là nguồn chính (R1); event log CHỈ reconcile `state`. Fold TOÀN
        BỘ log (R3, idempotent): chỉ `STATE_CHANGED` set `session.state =
        payload["dst"]`, mọi event khác audit-only (R4). Thiếu snapshot →
        DomainError (R5); `verify` False → DomainError (R6). KHÔNG emit/save (R7/R8).
        """
        if self._event_store is None or self._context_manager is None:
            raise DomainError("resume requires event_store and context_manager")
        session = await self.state_repo.load(session_id)
        if session is None:
            raise DomainError(f"Session not found: {session_id}")
        events = [event async for event in self._event_store.read(session_id)]
        if not self._context_manager.verify(session, events):
            raise DomainError(f"Session snapshot drift detected: {session_id}")
        for event in events:
            if event.type is EventType.STATE_CHANGED:
                session.state = State(str(event.payload["dst"]))
        return session
