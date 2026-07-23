"""WorkspaceManager — cổng path duy nhất ra filesystem cho core (P3-001).

Sở hữu layout đĩa `.agent-loop/` (§2): tính path + tạo cấu trúc thư mục session
+ vùng temp. Chỉ phụ thuộc stdlib `pathlib` — KHÔNG import domain/ports/infra/
presentation/cli/pydantic (giữ đúng vai trò collaborator concrete ở core, §1.1).

Phần 1 (P3-001): path helper (thuần, không tạo file) + `ensure_session` +
`write_temp`. Git wrapper + `checkpoint_commit` là phần 2 (P3-002).

Bảo mật (quan sát, không phải nợ kỹ thuật ở MVP): `session_id`/`name`/`window`
được nội suy thẳng vào path, KHÔNG sanitize — giả định input do hệ thống sinh
(SessionService), không phải user nhập trực tiếp.
"""

from pathlib import Path

_SESSIONS = "sessions"
_ARTIFACTS = "artifacts"
_WINDOWS = "windows"
_LOGS = "logs"
_TMP = "tmp"
_LOG_FILE = "agent-loop.log"
_EVENTS_FILE = "events.jsonl"
_STATE_FILE = "session.json"
_DECISIONS_FILE = "decisions.jsonl"


class WorkspaceManager:
    """Cổng filesystem duy nhất cho core; `root` = `<project>/.agent-loop`."""

    def __init__(self, root: Path) -> None:
        self.root = root

    # ── path helpers (thuần: chỉ tính path, KHÔNG tạo file/thư mục) ──

    def session_dir(self, session_id: str) -> Path:
        return self.root / _SESSIONS / session_id

    def artifacts_dir(self, session_id: str) -> Path:
        return self.session_dir(session_id) / _ARTIFACTS

    def windows_dir(self, session_id: str, window: int) -> Path:
        return self.session_dir(session_id) / _WINDOWS / str(window)

    def logs_path(self) -> Path:
        return self.root / _LOGS / _LOG_FILE

    def events_path(self, session_id: str) -> Path:
        return self.session_dir(session_id) / _EVENTS_FILE

    def state_path(self, session_id: str) -> Path:
        return self.session_dir(session_id) / _STATE_FILE

    def decisions_path(self, session_id: str) -> Path:
        return self.session_dir(session_id) / _DECISIONS_FILE

    # ── tạo filesystem (chỉ 2 method dưới được phép ghi đĩa ở P3-001) ──

    def ensure_session(self, session_id: str) -> None:
        """Tạo idempotent cây thư mục session (session dir + artifacts + windows).

        KHÔNG tạo `windows/<n>/`, không tạo file persistence (events.jsonl,
        session.json, decisions.jsonl) hay logs/.
        """
        self.session_dir(session_id).mkdir(parents=True, exist_ok=True)
        self.artifacts_dir(session_id).mkdir(parents=True, exist_ok=True)
        (self.session_dir(session_id) / _WINDOWS).mkdir(parents=True, exist_ok=True)

    def write_temp(self, name: str, data: str) -> Path:
        """Ghi text UTF-8 vào `root/tmp/<name>` (ghi đè nếu trùng); trả Path."""
        tmp_dir = self.root / _TMP
        tmp_dir.mkdir(parents=True, exist_ok=True)
        path = tmp_dir / name
        path.write_text(data, encoding="utf-8")
        return path
