"""AgentSessionRegistry — trạng thái runtime từng agent (P8-001).

Concrete core collaborator (§1.1/§3): giữ `AgentSession` in-memory cho mỗi
`AgentName` trong một session; `get` lazy-create, `touch` cập nhật các field theo
dõi (usage/phase/health/counts). MVP chỉ đọc-ghi trạng thái — KHÔNG tính token,
KHÔNG suy health, KHÔNG spawn process, KHÔNG persist, KHÔNG emit event, KHÔNG chạm
`Session`/`Session.agent_sessions` (đó là SessionService/Orchestrator).

Frozen decisions (P8-001):
1. Constructor nhận `session_id` (dùng khi lazy-create).
2. `get`: thiếu agent → tạo `AgentSession` với now UTC + default frozen model; trả
   entry hiện tại.
3. `touch(agent, **fields)`: chỉ cho phép current_role/current_phase/estimated_tokens/
   compact_count/restart_count/health; field lạ/cấm → DomainError thông điệp cố định.
4. `touch`: lazy-create qua `get`; refresh last_activity_at; thay thế qua
   `model_copy(update=...)` (KHÔNG mutate tại chỗ); Pydantic validate giá trị.

Chỉ phụ thuộc `domain` (AgentSession/AgentName/errors) + stdlib datetime/UTC.
"""

from datetime import UTC, datetime

from ..domain.enums import AgentName
from ..domain.errors import DomainError
from ..domain.models import AgentSession

# Chỉ các field được phép cập nhật qua touch (Decision 3). agent/session_id/
# started_at/last_activity_at là identity/timestamp — không cho caller đổi.
_ALLOWED_FIELDS = frozenset(
    {
        "current_role",
        "current_phase",
        "estimated_tokens",
        "compact_count",
        "restart_count",
        "health",
    }
)


class AgentSessionRegistry:
    """Registry in-memory `AgentName → AgentSession` cho một session."""

    def __init__(self, session_id: str) -> None:
        self._session_id = session_id
        self._sessions: dict[AgentName, AgentSession] = {}

    def get(self, agent: AgentName) -> AgentSession:
        """Trả `AgentSession` của `agent`; lazy-create nếu chưa có (Decision 2)."""
        existing = self._sessions.get(agent)
        if existing is not None:
            return existing
        now = datetime.now(UTC)
        created = AgentSession(
            agent=agent,
            session_id=self._session_id,
            started_at=now,
            last_activity_at=now,
        )
        self._sessions[agent] = created
        return created

    def touch(self, agent: AgentName, **fields: object) -> None:
        """Cập nhật field được phép của agent; thay thế entry (Decision 3/4).

        Field lạ/cấm → `DomainError` thông điệp cố định (tên sort, phẩy-cách).
        """
        bad = sorted(set(fields) - _ALLOWED_FIELDS)
        if bad:
            raise DomainError(
                f"Unsupported AgentSession field(s): {', '.join(bad)}"
            )
        current = self.get(agent)
        updated = current.model_copy(
            update={**fields, "last_activity_at": datetime.now(UTC)}
        )
        self._sessions[agent] = updated
