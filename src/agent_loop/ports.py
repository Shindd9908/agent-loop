"""Ports — hợp đồng (Protocol) cho 3 seam cần abstraction (§4.1, §12.2).

Phần 1 (P2-008): 2 seam I/O phi-tất-định — `ProcessRunner` (subprocess) và
`AgentAdapter` (LLM CLI) + `require()` (capability guard). Phần 2 (P2-009):
persistence port (`EventStore`/`StateRepository`).

Ports chỉ hướng domain: import stdlib typing/pathlib + `domain` (enums, errors,
events, models). KHÔNG import core, infra, presentation, CLI. Streaming method
dùng dạng async-generator: `def m(...) -> AsyncIterator[T]`, tiêu thụ bằng
`async for` (không `await`).
"""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel

from .domain.enums import AgentName, Capability
from .domain.errors import DomainError
from .domain.events import Event
from .domain.models import Session, SessionSummary


# === PORT 1: ProcessRunner — cô lập subprocess ===
class ProcessEvent(BaseModel):
    kind: Literal["stdout", "stderr", "exit"]
    line: str | None = None
    exit_code: int | None = None


@runtime_checkable
class ProcessRunner(Protocol):
    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]: ...


# === PORT 2: AgentAdapter — cô lập LLM CLI phi-tất-định ===
class AgentRequest(BaseModel):
    role: Capability
    prompt: str
    working_dir: Path
    context_refs: list[str] = []


class AgentChunk(BaseModel):
    kind: Literal["delta", "status", "result", "error"]
    text: str | None = None
    result: dict[str, object] | None = None


@runtime_checkable
class AgentAdapter(Protocol):
    @property
    def name(self) -> AgentName: ...
    @property
    def capabilities(self) -> frozenset[Capability]: ...
    def invoke(self, request: AgentRequest) -> AsyncIterator[AgentChunk]: ...


def require(agent: AgentAdapter, cap: Capability) -> None:
    """Chặn agent dùng capability nó không có (Claude≠REVIEW, Codex≠IMPLEMENT)."""
    if cap not in agent.capabilities:
        raise DomainError(f"{agent.name.value} không có quyền {cap.value}")


# === PORT 3: persistence (P2-009) — cô lập I/O đĩa; cho fake in-memory khi test ===


@runtime_checkable
class EventStore(Protocol):
    """Lưu trữ event append-only — nguồn sự thật (§12.2).

    Sở hữu: chuỗi event của mỗi session (`events.jsonl` ở impl cụ thể). Chỉ ghi
    thêm (append-only), không sửa/xoá; `seq` do store cấp phát và tăng đơn điệu
    theo từng session. Impl KHÔNG được mutate `Event` truyền vào (`Event` là
    immutable/frozen — P2-006); lưu bản sao logic, không đổi object gốc.
    """

    async def append(self, event: Event) -> None:
        """Ghi thêm một `Event` vào cuối log của session (không mutate event)."""
        ...

    def read(self, session_id: str) -> AsyncIterator[Event]:
        """Stream event theo thứ tự `seq` tăng dần; session lạ → không yield gì."""
        ...

    async def last_seq(self, session_id: str) -> int:
        """`seq` lớn nhất đã lưu cho session; session lạ → 0."""
        ...


@runtime_checkable
class StateRepository(Protocol):
    """Lưu/nạp snapshot `Session` (phái sinh, để load nhanh — §5 note).

    Sở hữu: snapshot `session.json` mỗi session. `save` ghi atomic (impl cụ thể
    dùng temp+rename). Snapshot là bản chụp trạng thái; nguồn sự thật vẫn là
    EventStore. Không mutate `Session` truyền vào.
    """

    async def save(self, session: Session) -> None:
        """Ghi snapshot `Session` một cách atomic (không mutate session)."""
        ...

    async def load(self, session_id: str) -> Session | None:
        """Nạp snapshot; trả `None` nếu chưa có snapshot cho session."""
        ...

    async def list_sessions(self) -> list[SessionSummary]:
        """Liệt kê summary mọi session đã lưu."""
        ...
