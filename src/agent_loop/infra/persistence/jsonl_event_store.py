"""JsonlEventStore — impl port `EventStore` bằng file append-only `events.jsonl` (P3-003).

Mỗi event là **một dòng JSON** (`Event.model_dump_json()`), ghi thêm (append) vào
`events_path(session_id)` do WorkspaceManager cấp — cổng filesystem duy nhất (§1.1).
`events.jsonl` là nguồn sự thật (§12.2): chỉ ghi thêm, không sửa/xoá dòng cũ.

Quyết định (P3-003): seq do caller sở hữu (store không sinh seq/timestamp);
`read` stream theo thứ tự file (không buffer/sort); `last_seq` quét max; dòng
trắng bỏ qua, JSON hỏng / Event không hợp lệ → raise ngay (không nuốt lặng).
Không fsync/lock/repair/compaction; I/O đồng bộ stdlib bên trong method async.
"""

from collections.abc import AsyncIterator

from ...core.workspace import WorkspaceManager
from ...domain.events import Event


class JsonlEventStore:
    """Append-only JSONL event log; thoả Protocol `EventStore` (structural)."""

    def __init__(self, workspace: WorkspaceManager) -> None:
        self._workspace = workspace

    async def append(self, event: Event) -> None:
        """Ghi một dòng JSON vào events.jsonl (tạo thư mục/file nếu thiếu)."""
        path = self._workspace.events_path(event.session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(event.model_dump_json() + "\n")

    async def read(self, session_id: str) -> AsyncIterator[Event]:
        """Stream event theo thứ tự file; file thiếu → rỗng.

        Dòng chỉ chứa khoảng trắng được bỏ qua; JSON hỏng / Event không hợp lệ
        raise ngay (không skip lặng).
        """
        path = self._workspace.events_path(session_id)
        if not path.exists():
            return
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                yield Event.model_validate_json(line)

    async def last_seq(self, session_id: str) -> int:
        """Trả seq lớn nhất trong log; 0 nếu chưa có event."""
        max_seq = 0
        async for event in self.read(session_id):
            if event.seq > max_seq:
                max_seq = event.seq
        return max_seq
