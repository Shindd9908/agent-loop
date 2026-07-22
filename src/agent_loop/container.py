"""Composition root — khung wiring rỗng (P1-009).

`build(config, project_dir)` trả về một `Container` với slot placeholder cho 3 port
seam (đã đóng băng ở DESIGN §12.2/§4.1) và một registry generic cho collaborator.
Hiện chưa gắn implementation nào — **wiring thật bổ sung từ Phase 2 trở đi** (khi
`ports.py` + các collaborator concrete xuất hiện). Cố tình KHÔNG đóng băng tên
collaborator tương lai thành field để giữ composition root tối thiểu.
"""

from dataclasses import dataclass, field
from pathlib import Path

from agent_loop.core.config import AppConfig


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
