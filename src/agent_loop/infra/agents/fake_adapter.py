"""FakeAdapter — AgentAdapter scripted deterministic cho test offline (P4-005).

Công dân hạng nhất của test suite (§11.1, R2): phát `AgentChunk` theo kịch bản
nạp sẵn, KHÔNG subprocess/LLM/clock/random → toàn bộ orchestrator/TUI test được
offline, lặp lại tuyệt đối.

Không kế thừa `BaseCliAdapter`, không dùng `ProcessRunner` (không chạy CLI). Impl
thẳng port `AgentAdapter`. Quyết định (Q1–Q9): script là `Sequence[Sequence[
AgentChunk]]` inject qua constructor (fixture-agnostic); mỗi lần `invoke` tiêu thụ
đúng 1 turn theo thứ tự; request bị bỏ qua (request-agnostic); hết turn → raise
`DomainError("FakeAdapter script exhausted")`; turn rỗng hợp lệ (0 chunk).

`infra` → chỉ phụ thuộc `ports` (port + DTO) + `domain.enums`/`domain.errors`.
"""

from collections.abc import AsyncIterator, Sequence

from ...domain.enums import AgentName, Capability
from ...domain.errors import DomainError
from ...ports import AgentChunk, AgentRequest


class FakeAdapter:
    """AgentAdapter scripted: mỗi `invoke` phát 1 turn `AgentChunk` theo thứ tự."""

    def __init__(
        self,
        turns: Sequence[Sequence[AgentChunk]],
        *,
        name: AgentName,
        capabilities: frozenset[Capability],
    ) -> None:
        # Copy bất biến: caller mutate list gốc sau đó không đổi được script.
        self._turns: tuple[tuple[AgentChunk, ...], ...] = tuple(
            tuple(turn) for turn in turns
        )
        self._index = 0
        self._name = name
        self._capabilities = capabilities

    @property
    def name(self) -> AgentName:
        return self._name

    @property
    def capabilities(self) -> frozenset[Capability]:
        return self._capabilities

    async def invoke(self, request: AgentRequest) -> AsyncIterator[AgentChunk]:
        """Tiêu thụ turn kế tiếp (request-agnostic); hết turn → raise DomainError."""
        if self._index >= len(self._turns):
            raise DomainError("FakeAdapter script exhausted")
        turn = self._turns[self._index]
        self._index += 1
        for chunk in turn:
            yield chunk
