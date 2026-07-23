"""FileStateRepository — impl port `StateRepository`, ghi snapshot atomic (P3-004).

`session.json` là snapshot phái sinh (§619); `events.jsonl` mới là nguồn sự thật.
`save` ghi temp cùng thư mục rồi `os.replace` (atomic trên cùng filesystem) → cắt
giữa chừng không để file hỏng (§4.1, R5). Không fsync/lock/backup/migration.

`infra` → phụ thuộc `core` (WorkspaceManager) + `domain` (Session/SessionSummary)
+ `ports` (StateRepository Protocol) — hướng vào trong. Path đi qua WorkspaceManager.
"""

import os
import tempfile

from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.models import Session, SessionSummary

_SESSIONS = "sessions"
_STATE_FILE = "session.json"


class FileStateRepository:
    """Đọc/ghi `session.json` snapshot; ghi atomic qua temp + `os.replace`."""

    def __init__(self, workspace: WorkspaceManager) -> None:
        self.workspace = workspace

    async def save(self, session: Session) -> None:
        """Ghi snapshot atomic: temp cùng thư mục → `os.replace` → `session.json`.

        Không mutate `session`. Lỗi ghi/replace → xoá temp best-effort, giữ nguyên
        `session.json` cũ, re-raise lỗi gốc.
        """
        path = self.workspace.state_path(session.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = session.model_dump_json()
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix="session.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass  # cleanup best-effort; không che lỗi gốc
            raise

    async def load(self, session_id: str) -> Session | None:
        """Trả `Session` (validate) hoặc `None` nếu thiếu; JSON/Session hỏng → raise."""
        path = self.workspace.state_path(session_id)
        if not path.exists():
            return None
        return Session.model_validate_json(path.read_text(encoding="utf-8"))

    async def list_sessions(self) -> list[SessionSummary]:
        """Quét `sessions/*/session.json` → SessionSummary, sort theo `id` tăng dần.

        Snapshot hỏng → raise (không skip/repair).
        """
        sessions_root = self.workspace.root / _SESSIONS
        summaries: list[SessionSummary] = []
        if sessions_root.is_dir():
            for child in sessions_root.iterdir():
                state_file = child / _STATE_FILE
                if not state_file.is_file():
                    continue
                session = Session.model_validate_json(state_file.read_text(encoding="utf-8"))
                summaries.append(
                    SessionSummary(
                        id=session.id,
                        goal=session.goal,
                        state=session.state,
                        updated_at=session.updated_at,
                    )
                )
        return sorted(summaries, key=lambda s: s.id)
