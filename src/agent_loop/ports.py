"""Ports — hợp đồng (Protocol) cho 3 seam cần abstraction (§4.1, §12.2).

Phần 1 (P2-008): 2 seam I/O phi-tất-định — `ProcessRunner` (subprocess) và
`AgentAdapter` (LLM CLI) + `require()` (capability guard). Phần 2 (P2-009) sẽ
nối persistence port (`EventStore`/`StateRepository`).

Ports chỉ hướng domain: import stdlib typing/pathlib + `domain.enums` +
`domain.errors`. KHÔNG import `domain.models`, core, infra, presentation, CLI.
Streaming method dùng dạng async-generator: `def m(...) -> AsyncIterator[T]`,
tiêu thụ bằng `async for` (không `await`).
"""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel

from .domain.enums import AgentName, Capability
from .domain.errors import DomainError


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
