"""BaseCliAdapter — DRY base cho adapter agent CLI (P4-002).

Nhận `AgentRequest`, để subclass chuẩn bị lời gọi process (`build_invocation`),
lái `ProcessRunner.spawn`, map `ProcessEvent` → `AgentChunk`. Base **transport-
agnostic** (không tự quyết prompt đi qua stdin/argv/temp) và **không parse**
output provider — parsing thuộc subclass (Codex/Claude) qua hook `handle_stdout`.

Quy tắc map (base): stdout → hook `handle_stdout` (default: 1 chunk `delta`);
stderr → `AgentChunk(kind="status")`; exit code ≠ 0 → đúng 1 chunk `error`.
Lỗi spawn / timeout → raise; cancel → propagate (§Q8). `env=None` (kế thừa).

`infra` → chỉ phụ thuộc `ports` (port + DTO) + `domain.enums`. Compose trên
**port** `ProcessRunner` (inject) nên test được bằng fake runner, không cần
subprocess thật (runner thật đã test ở P4-001).
"""

from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field

from ...domain.enums import AgentName, Capability
from ...ports import AgentChunk, AgentRequest, ProcessEvent, ProcessRunner


@dataclass(frozen=True)
class CliInvocation:
    """Lời gọi process do subclass chuẩn bị: lệnh đầy đủ + stdin (transport tuỳ subclass)."""

    cmd: list[str]
    stdin: str | None = None


@dataclass
class BaseCliAdapter:
    """Base cụ thể (không ABC) cho adapter CLI; subclass override các hook."""

    runner: ProcessRunner
    _name: AgentName
    _capabilities: frozenset[Capability]
    base_command: list[str] = field(default_factory=list)
    timeout_s: float | None = None

    @property
    def name(self) -> AgentName:
        return self._name

    @property
    def capabilities(self) -> frozenset[Capability]:
        return self._capabilities

    # ── hook cho subclass ─────────────────────────────────────────────
    def build_invocation(self, request: AgentRequest) -> CliInvocation:
        """Chuẩn bị lời gọi process. Default: `base_command`, không stdin.

        Subclass quyết cách đưa `request.prompt`/`context_refs` vào (stdin/argv/…);
        base **không** áp đặt transport.
        """
        return CliInvocation(cmd=list(self.base_command), stdin=None)

    def handle_stdout(self, event: ProcessEvent) -> Iterable[AgentChunk]:
        """Diễn giải 1 dòng stdout → chunk. Default: 1 `delta` mang text.

        Subclass (Codex/Claude) override để parse JSON/text → `result`/`status`…
        Base không parse gì.
        """
        return [AgentChunk(kind="delta", text=event.line)]

    # ── driver ────────────────────────────────────────────────────────
    async def invoke(self, request: AgentRequest) -> AsyncIterator[AgentChunk]:
        invocation = self.build_invocation(request)
        stream = self.runner.spawn(
            invocation.cmd,
            cwd=request.working_dir,
            env=None,
            stdin=invocation.stdin,
            timeout_s=self.timeout_s,
        )
        async for event in stream:
            if event.kind == "stdout":
                for chunk in self.handle_stdout(event):
                    yield chunk
            elif event.kind == "stderr":
                yield AgentChunk(kind="status", text=event.line)
            elif event.kind == "exit" and event.exit_code not in (0, None):
                yield AgentChunk(kind="error", text=f"exit code {event.exit_code}")
