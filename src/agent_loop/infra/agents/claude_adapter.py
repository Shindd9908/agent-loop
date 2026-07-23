"""ClaudeAdapter — BaseCliAdapter cho Claude (P4-004, {implement,test}).

Skeleton (coding-order step 19 "khung"): chỉ **transport-level parsing** — mỗi
dòng stdout coi là MỘT JSON object hoàn chỉnh → `AgentChunk`. KHÔNG parse thành
domain model — Phase 10 sở hữu semantic mapping stream-json thật + fixtures.

Quyết định (Q1–Q6): stdin=request.prompt là transport *tạm* (chưa freeze, §12.5);
command mặc định `("claude","--print","--output-format","stream-json")`; caps cố
định {IMPLEMENT,TEST}; mỗi dòng = 1 JSON object (không buffer/stream state); dict
JSON → 1 `result` chunk (dict thô); JSON hỏng / non-dict → 1 `error` chunk (không
raise, không dừng); bỏ qua `context_refs`.
"""

import json
from collections.abc import Iterable, Sequence

from ...domain.enums import AgentName, Capability
from ...ports import AgentChunk, AgentRequest, ProcessEvent, ProcessRunner
from .base_cli_adapter import BaseCliAdapter, CliInvocation

_CLAUDE_CAPABILITIES = frozenset(
    {Capability.IMPLEMENT, Capability.TEST}
)


class ClaudeAdapter(BaseCliAdapter):
    """Adapter Claude: build lệnh CLI + map JSON stdout → chunk (không parse domain)."""

    def __init__(
        self,
        runner: ProcessRunner,
        *,
        command: Sequence[str] = (
            "claude",
            "--print",
            "--output-format",
            "stream-json",
        ),
        timeout_s: float | None = None,
    ) -> None:
        super().__init__(
            runner=runner,
            _name=AgentName.CLAUDE,
            _capabilities=_CLAUDE_CAPABILITIES,
            base_command=list(command),
            timeout_s=timeout_s,
        )

    def build_invocation(self, request: AgentRequest) -> CliInvocation:
        """Prompt đưa qua stdin (transport TẠM — chưa freeze, §12.5). Bỏ qua context_refs."""
        return CliInvocation(cmd=list(self.base_command), stdin=request.prompt)

    def handle_stdout(self, event: ProcessEvent) -> Iterable[AgentChunk]:
        """Mỗi dòng stdout = 1 JSON object → `result` chunk; JSON hỏng → 1 `error` chunk.

        Không buffer, không stream state, không parse domain model (Phase 10 sở hữu
        semantic mapping stream-json → delta/status/result).
        """
        try:
            parsed = json.loads(event.line or "")
        except json.JSONDecodeError:
            return [AgentChunk(kind="error", text=f"invalid JSON: {event.line!r}")]
        if not isinstance(parsed, dict):
            return [
                AgentChunk(
                    kind="error",
                    text=f"expected JSON object, got {type(parsed).__name__}",
                )
            ]
        return [AgentChunk(kind="result", result=parsed)]
