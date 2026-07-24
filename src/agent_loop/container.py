"""Composition root — wiring port + collaborator (P1-009, P8-004).

`build(config, project_dir)` trả về một `Container` với slot placeholder cho 3 port
seam (đã đóng băng ở DESIGN §12.2/§4.1) và một registry generic cho collaborator.
`build_resume_service` (P8-004) là wiring THẬT đầu tiên: dựng đúng đồ thị phụ thuộc
`SessionService.resume` cần (persistence port + ContextManager) cho một session_id
cụ thể — composition root là nơi DUY NHẤT core chạm infra (§1.2).
"""

from dataclasses import dataclass, field
from pathlib import Path

from agent_loop.core.agent_session import AgentSessionRegistry
from agent_loop.core.artifact_manager import ArtifactManager
from agent_loop.core.config import AppConfig
from agent_loop.core.context_manager import ContextManager
from agent_loop.core.session_service import SessionService
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.infra.persistence.file_state_repo import FileStateRepository
from agent_loop.infra.persistence.jsonl_event_store import JsonlEventStore

_RUNTIME_DIR = ".agent-loop"


@dataclass
class Container:
    """Giữ tham chiếu tới port + collaborator đã wiring.

    3 port seam (§12.2): `agent_adapter`, `process_runner`, và persistence
    (`event_store` + `state_repository`, hai Protocol theo §4.1). `collaborators`
    là registry generic (name → instance) cho các collaborator core; điền dần ở
    Phase 2 trở đi thay vì cố định tên vào API của Container.
    """

    config: AppConfig
    project_dir: Path
    agent_adapter: object | None = None
    process_runner: object | None = None
    event_store: object | None = None
    state_repository: object | None = None
    collaborators: dict[str, object] = field(default_factory=dict)


def build(config: AppConfig, project_dir: Path) -> Container:
    """Dựng Container rỗng. Wiring implementation thật bổ sung từ Phase 2 trở đi."""
    return Container(config=config, project_dir=project_dir)


def build_resume_service(
    config: AppConfig, project_dir: Path, session_id: str
) -> SessionService:
    """Wire `SessionService` đủ để `resume(session_id)` chạy (load-only, P8-004).

    Dựng persistence port (FileStateRepository/JsonlEventStore) + ContextManager
    (registry/artifacts gắn với `session_id`, `config.context`) rồi inject vào
    `SessionService`. KHÔNG wiring Orchestrator/adapter/TUI (ngoài phạm vi P8-004).
    """
    workspace = WorkspaceManager(root=project_dir / _RUNTIME_DIR)
    state_repo = FileStateRepository(workspace)
    event_store = JsonlEventStore(workspace)
    context_manager = ContextManager(
        workspace=workspace,
        artifacts=ArtifactManager(workspace, session_id),
        registry=AgentSessionRegistry(session_id),
        config=config.context,
    )
    return SessionService(
        workspace,
        state_repo,
        event_store=event_store,
        context_manager=context_manager,
    )
