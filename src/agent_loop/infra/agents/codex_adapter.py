"""CodexAdapter — BaseCliAdapter cho Codex (P4-003, {plan,split,review}).

Skeleton (coding-order step 19 "khung"): chỉ **transport-level parsing** — mỗi
dòng stdout coi là MỘT JSON object hoàn chỉnh → `AgentChunk`. KHÔNG parse thành
`Plan`/`Review`/`Task` (domain model) — Phase 10 sở hữu parse output thật + fixtures.

Quyết định (Q1–Q8): stdin=request.prompt là transport *tạm* (chưa freeze, §12.5
CLI thật chưa chốt); command mặc định `("codex","--json")`; caps cố định
{PLAN,SPLIT,REVIEW}; JSON hỏng → 1 `AgentChunk(kind="error")` (không raise, không
dừng); `result` = dict JSON thô (không validate/normalize); bỏ qua `context_refs`.
"""

import json
from collections.abc import Iterable, Sequence

from ...domain.enums import AgentName, Capability
from ...ports import AgentChunk, AgentRequest, ProcessEvent, ProcessRunner
from .base_cli_adapter import BaseCliAdapter, CliInvocation

_CODEX_CAPABILITIES = frozenset(
    {Capability.PLAN, Capability.SPLIT, Capability.REVIEW}
)


class CodexAdapter(BaseCliAdapter):
    """Adapter Codex: build lệnh CLI + map JSON stdout → chunk (không parse domain)."""

    def __init__(
        self,
        runner: ProcessRunner,
        *,
        command: Sequence[str] = ("codex", "--json"),
        timeout_s: float | None = None,
    ) -> None:
        super().__init__(
            runner=runner,
            _name=AgentName.CODEX,
            _capabilities=_CODEX_CAPABILITIES,
            base_command=list(command),
            timeout_s=timeout_s,
        )

    def build_invocation(self, request: AgentRequest) -> CliInvocation:
        """Prompt đưa qua stdin (transport TẠM — chưa freeze, §12.5). Bỏ qua context_refs."""
        return CliInvocation(cmd=list(self.base_command), stdin=request.prompt)

    def handle_stdout(self, event: ProcessEvent) -> Iterable[AgentChunk]:
        """Mỗi dòng stdout = 1 JSON object → `result` chunk; JSON hỏng → 1 `error` chunk.

        Không buffer, không parser tăng dần, không dựng domain model (Phase 10).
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
