"""WorkspaceManager — cổng path duy nhất ra filesystem cho core (P3-001).

Sở hữu layout đĩa `.agent-loop/` (§2): tính path + tạo cấu trúc thư mục session
+ vùng temp. Chỉ phụ thuộc stdlib `pathlib` — KHÔNG import domain/ports/infra/
presentation/cli/pydantic (giữ đúng vai trò collaborator concrete ở core, §1.1).

Phần 1 (P3-001): path helper (thuần, không tạo file) + `ensure_session` +
`write_temp`. Phần 2 (P3-002): git wrapper read-only (`git_diff`/`git_is_dirty`,
subprocess đồng bộ, cwd = project root) + `checkpoint_commit` (stub roadmap R6).

Bảo mật: session IDs được kiểm tra là path-safe component trước khi nội suy vào
filesystem paths. CLI có thể nhận session ID từ user nên mọi caller đều đi qua
validation này.
"""

import subprocess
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
        self._validate_session_id(session_id)
        return self.root / _SESSIONS / session_id


    @staticmethod
    def _validate_session_id(session_id: str) -> None:
        """Reject path-like IDs before they reach the filesystem."""
        if (
            not session_id
            or session_id in {".", ".."}
            or "/" in session_id
            or chr(92) in session_id
            or Path(session_id).is_absolute()
        ):
            raise ValueError("session_id must be a non-empty path-safe component")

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

    # ── git wrapper (chỉ đọc; project root = self.root.parent) ──

    def git_diff(self) -> str:
        """`git diff` (unstaged, tracked files) tại project root; "" nếu lỗi/không phải repo."""
        try:
            result = subprocess.run(
                ["git", "diff"],
                cwd=self.root.parent,
                capture_output=True,
                text=True,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        if result.returncode != 0:
            return ""
        return result.stdout

    def git_is_dirty(self) -> bool:
        """True nếu `git status --porcelain` có output; False nếu sạch/lỗi/không phải repo."""
        try:
            result = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=self.root.parent,
                capture_output=True,
                text=True,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        if result.returncode != 0:
            return False
        return result.stdout.strip() != ""

    def checkpoint_commit(self, label: str) -> str:
        """(roadmap R6) git-snapshot để undo — chưa hiện thực ở MVP (§11.2).

        Undo tự động qua git checkpoint là roadmap; MVP chỉ cảnh báo khi working
        tree dirty. Không chạy git, không stage, không commit.
        """
        raise NotImplementedError("checkpoint_commit: roadmap R6 (git-snapshot undo)")
