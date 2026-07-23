"""SessionService — tạo/nạp session, điều phối persistence (P3-006).

`create` dựng `Session` mới (id ổn định, `state=IDLE`, `workflow_state` khởi tạo,
snapshot config/policy) → `ensure_session` → `StateRepository.save`. `load` nạp
qua `StateRepository.load`; thiếu → `DomainError` thông điệp tất định.

Phụ thuộc **port** `StateRepository` (inject) + `WorkspaceManager` — không phụ
thuộc impl cụ thể (§12.2, AC3). `resume` thuộc Phase 8, không làm ở đây.
"""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from agent_loop.core.config import AppConfig
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import PolicyConfig, Session, WorkflowState
from agent_loop.ports import StateRepository

_DEFAULT_WORKFLOW_NAME = "default"
_DEFAULT_WORKFLOW_VERSION = "1"


class SessionService:
    """Tạo/nạp `Session` qua `StateRepository` port + `WorkspaceManager`."""

    def __init__(self, workspace: WorkspaceManager, state_repo: StateRepository) -> None:
        self.workspace = workspace
        self.state_repo = state_repo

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
            policy_snapshot=PolicyConfig().model_dump(mode="json"),
            config_snapshot=config.model_dump(mode="json"),
            created_at=now,
            updated_at=now,
        )
        self.workspace.ensure_session(session_id)
        await self.state_repo.save(session)
        return session

    async def load(self, session_id: str) -> Session:
        """Nạp `Session` qua port; thiếu → `DomainError` thông điệp tất định."""
        session = await self.state_repo.load(session_id)
        if session is None:
            raise DomainError(f"Session not found: {session_id}")
        return session
