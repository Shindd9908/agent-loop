"""ArtifactManager — CRUD artifact có version/iteration/metadata (P3-005).

Đặt tên theo quy ước `<kind>.v<major>.<iter>.<ext>` (§2); major cố định 1 ở MVP.
Mỗi artifact có 1 sidecar `<ref>.meta.json` lưu bản ghi `Artifact` (ref/kind/
version/iteration/created_at/produced_by/meta) để `load` dựng lại đầy đủ.

Path đi qua WorkspaceManager (`artifacts_dir`); content I/O qua `Path` trả về
(không tự tính path ngoài workspace). Concrete core class — không có port (§1.1).
"""

from datetime import UTC, datetime

from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import AgentName, ArtifactKind
from agent_loop.domain.models import Artifact

_MAJOR = 1
_META_SUFFIX = ".meta.json"

_EXT: dict[ArtifactKind, str] = {
    ArtifactKind.GOAL: ".md",
    ArtifactKind.SPEC: ".md",
    ArtifactKind.PLAN: ".json",
    ArtifactKind.REVIEW: ".json",
    ArtifactKind.IMPL_REPORT: ".md",
    ArtifactKind.HANDOFF: ".md",
    ArtifactKind.TEST_REPORT: ".md",
    ArtifactKind.DIFF: ".patch",
    ArtifactKind.DECISION_LOG: ".json",
}


class ArtifactManager:
    """CRUD artifact có version cho một session; mọi path qua WorkspaceManager."""

    def __init__(self, workspace: WorkspaceManager, session_id: str) -> None:
        self.workspace = workspace
        self.session_id = session_id

    def _ref(self, kind: ArtifactKind, iteration: int) -> str:
        return f"{kind.value}.v{_MAJOR}.{iteration}"

    def _content_name(self, kind: ArtifactKind, iteration: int) -> str:
        return f"{self._ref(kind, iteration)}{_EXT[kind]}"

    def save(
        self,
        kind: ArtifactKind,
        content: bytes | str,
        *,
        iteration: int,
        meta: dict[str, object],
        produced_by: AgentName | None = None,
    ) -> Artifact:
        """Ghi content + sidecar meta vào `artifacts_dir`; trả `Artifact`.

        Ref trùng (content hoặc sidecar đã tồn tại) → raise `FileExistsError`.
        """
        artifacts_dir = self.workspace.artifacts_dir(self.session_id)
        artifacts_dir.mkdir(parents=True, exist_ok=True)

        ref = self._ref(kind, iteration)
        content_path = artifacts_dir / self._content_name(kind, iteration)
        meta_path = artifacts_dir / f"{ref}{_META_SUFFIX}"
        if content_path.exists() or meta_path.exists():
            raise FileExistsError(f"artifact đã tồn tại: {ref}")

        if isinstance(content, bytes):
            content_path.write_bytes(content)
        else:
            content_path.write_text(content, encoding="utf-8")

        artifact = Artifact(
            ref=ref,
            kind=kind,
            version=str(_MAJOR),
            iteration=iteration,
            path=content_path,
            created_at=datetime.now(UTC),
            produced_by=produced_by,
            meta=meta,
        )
        meta_path.write_text(artifact.model_dump_json(), encoding="utf-8")
        return artifact

    def load(self, ref: str) -> Artifact:
        """Nạp lại `Artifact` từ sidecar; sidecar hoặc content thiếu → raise."""
        artifacts_dir = self.workspace.artifacts_dir(self.session_id)
        meta_path = artifacts_dir / f"{ref}{_META_SUFFIX}"
        if not meta_path.exists():
            raise FileNotFoundError(f"artifact meta thiếu: {ref}")
        artifact = Artifact.model_validate_json(meta_path.read_text(encoding="utf-8"))
        if not artifact.path.exists():
            raise FileNotFoundError(f"artifact content thiếu: {artifact.path}")
        return artifact

    def latest(self, kind: ArtifactKind) -> Artifact | None:
        """Bản có iteration cao nhất của `kind`; `None` nếu chưa có."""
        items = [a for a in self.list(kind) if a.kind == kind]
        if not items:
            return None
        return max(items, key=lambda a: a.iteration)

    def list(self, kind: ArtifactKind | None = None) -> list[Artifact]:
        """Liệt kê artifact (lọc theo `kind` nếu có); sort theo kind.value, major, iteration."""
        artifacts_dir = self.workspace.artifacts_dir(self.session_id)
        if not artifacts_dir.is_dir():
            return []
        artifacts: list[Artifact] = []
        for meta_file in artifacts_dir.iterdir():
            if not meta_file.name.endswith(_META_SUFFIX):
                continue
            artifact = Artifact.model_validate_json(meta_file.read_text(encoding="utf-8"))
            if kind is None or artifact.kind == kind:
                artifacts.append(artifact)
        return sorted(artifacts, key=lambda a: (a.kind.value, a.version, a.iteration))
