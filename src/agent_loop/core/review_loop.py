"""ReviewLoop — policy vòng review↔fix + checks retry (P7-003).

Đối tượng policy THUẦN (§1.1/§260): chỉ quyết định `PROCEED`/`RETRY`/`ESCALATE`
từ review verdict + kết quả checks so với ngưỡng iteration/retry. KHÔNG đánh giá
chất lượng code, KHÔNG render prompt, KHÔNG invoke agent, KHÔNG parse AgentChunk/
JSON, KHÔNG persist/mutate Session/emit event, KHÔNG gọi WorkflowEngine/
PromptManager/ArtifactManager/EventBus. Orchestrator (Phase 7 #27) đọc quyết định
này rồi transition + tăng counter + emit event.

R4 (chống vòng lặp vô hạn): vượt ngưỡng → `ESCALATE` (Orchestrator → WAITING_FOR_USER).

Frozen rulings (P7-003):
- Pure policy; chỉ trả `LoopDecision` (core-local enum, KHÔNG phải State/EventType).
- KHÔNG giả định mọi check là required — dùng `CheckSpec.required` (frozen model)
  qua các cặp `(CheckSpec, CheckResult)`. Chỉ required check fail mới chặn.
- Đọc counter, KHÔNG tự tăng (Orchestrator tăng khi hành động trên RETRY).
- Vượt ngưỡng → ESCALATE (→WAITING_FOR_USER); FAILED dành cho fatal error khác.

`core` → chỉ domain (`ReviewVerdict`, `CheckSpec`, `CheckResult`, `DomainError`)
+ stdlib. Không I/O, không async.
"""

from enum import StrEnum

from ..domain.enums import ReviewVerdict
from ..domain.errors import DomainError
from ..domain.models import CheckResult, CheckSpec


class LoopDecision(StrEnum):
    """Quyết định policy (core-local; KHÔNG phải domain State/EventType)."""

    PROCEED = "proceed"    # review approved / checks pass → bước kế
    RETRY = "retry"        # còn dưới ngưỡng → quay lại fix
    ESCALATE = "escalate"  # chạm ngưỡng → WAITING_FOR_USER (R4)


class ReviewLoop:
    """Policy thuần review↔fix + checks retry; ngưỡng inject 1 lần qua constructor."""

    def __init__(self, *, max_review_iterations: int, max_check_retries: int) -> None:
        if max_review_iterations < 0 or max_check_retries < 0:
            raise DomainError("ReviewLoop limits must be non-negative")
        self._max_review_iterations = max_review_iterations
        self._max_check_retries = max_check_retries

    def evaluate_review(
        self, verdict: ReviewVerdict, *, review_iteration: int
    ) -> LoopDecision:
        """APPROVED → PROCEED; CHANGES_REQUESTED → RETRY nếu còn ngưỡng, ngược lại ESCALATE.

        `review_iteration` = số vòng review đã hoàn tất; so với `max_review_iterations`.
        """
        if review_iteration < 0:
            raise DomainError("review_iteration must be non-negative")
        if verdict is ReviewVerdict.APPROVED:
            return LoopDecision.PROCEED
        # CHANGES_REQUESTED
        if review_iteration < self._max_review_iterations:
            return LoopDecision.RETRY
        return LoopDecision.ESCALATE

    def evaluate_checks(
        self,
        results: list[tuple[CheckSpec, CheckResult]],
        *,
        check_retries: int,
    ) -> LoopDecision:
        """PROCEED nếu KHÔNG required check nào fail; ngược lại RETRY/ESCALATE theo ngưỡng.

        Nhận cặp `(CheckSpec, CheckResult)` để đọc `spec.required` (frozen model) —
        chỉ required check `passed=False` mới chặn; optional check fail bị bỏ qua.
        `check_retries` = số lần retry đã dùng; so với `max_check_retries`.
        """
        if check_retries < 0:
            raise DomainError("check_retries must be non-negative")
        required_failed = any(
            spec.required and not result.passed for spec, result in results
        )
        if not required_failed:
            return LoopDecision.PROCEED
        if check_retries < self._max_check_retries:
            return LoopDecision.RETRY
        return LoopDecision.ESCALATE
