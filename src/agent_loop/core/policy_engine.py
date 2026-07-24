"""PolicyEngine — side-effect gate allow/deny (P6-003).

Điểm chặn kiến trúc DUY NHẤT (§7C): mọi action side-effect qua `check()` trước
khi thực thi → `PolicyDecision(allowed, reason)`. Thuần hàm, tất định, không state,
không I/O, không event. Orchestrator (Phase 7) gọi `guard()` trước mỗi side-effect
và sở hữu emit `POLICY_DENIED` + transition WAITING_FOR_USER — KHÔNG phải engine.

Frozen decisions (P6-003):
1. `AGENT_INVOKE` luôn ALLOW (không có `allow_agent_invoke`).
2. Engine chỉ nhận `PolicyConfig`; KHÔNG đọc `policy.yaml`.
3. Engine KHÔNG emit event.
4. Allow → `reason == ""`.
5. Giữ `PolicyDecision.allowed(bool)`; KHÔNG dùng `PolicyEffect`.
6. `guard(action, *, context=None)`; KHÔNG chế `ActionRequest`.
7. `context` chưa dùng ở MVP (seam mở §7C.3 — không đổi chữ ký sau này).
8. Tra cứu qua MỘT bảng mapping tường minh (không if/elif dài).
9. Reason strings đóng băng (xem hằng số).
11. Không thêm PolicyAction/PolicyConfig field; không YAML/retry/persistence/state.

Chỉ phụ thuộc `domain` (enums/models/errors) + stdlib. KHÔNG import WorkflowEngine,
DecisionLog, PlanningService, PromptManager, SessionService, ArtifactManager.
"""

from collections.abc import Callable

from ..domain.enums import PolicyAction
from ..domain.errors import PolicyDenied
from ..domain.models import PolicyConfig, PolicyDecision

# Bảng mapping tường minh (Decision 8): action → hàm đọc cờ tương ứng từ
# PolicyConfig. AGENT_INVOKE luôn allow (Decision 1) → lambda hằng True. Action
# vắng mặt trong bảng → fail-safe deny (Decision 9 "unknown"); hiện mọi
# PolicyAction đều có mục nên nhánh unknown chỉ kích hoạt nếu enum mở rộng mà
# quên thêm rule (fail-safe đúng nghĩa).
_ALLOW_LOOKUP: dict[PolicyAction, Callable[[PolicyConfig], bool]] = {
    PolicyAction.AGENT_INVOKE: lambda _config: True,
    PolicyAction.SHELL: lambda config: config.allow_shell,
    PolicyAction.WRITE_FILE: lambda config: config.allow_write_file,
    PolicyAction.GIT_COMMIT: lambda config: config.allow_git_commit,
    PolicyAction.GIT_PUSH: lambda config: config.allow_git_push,
    PolicyAction.DELETE: lambda config: config.allow_delete,
    PolicyAction.NETWORK: lambda config: config.allow_network,
}


class PolicyEngine:
    """Gate thuần: tra cờ `PolicyConfig` theo `PolicyAction`; fail-safe deny."""

    def __init__(self, config: PolicyConfig) -> None:
        self._config = config

    def check(
        self, action: PolicyAction, *, context: dict[str, object] | None = None
    ) -> PolicyDecision:
        """Allow iff cờ mapping bật; action không có rule → fail-safe deny.

        `context` chưa dùng (MVP); nhận sẵn để thêm rule chi tiết sau (§7C.3).
        Allow → `reason=""` (Decision 4). Reason deny/unknown đóng băng (Decision 9).
        """
        rule = _ALLOW_LOOKUP.get(action)
        if rule is None:
            return PolicyDecision(
                action=action,
                allowed=False,
                reason=f"no policy rule for '{action.value}'; denied by default",
            )
        if rule(self._config):
            return PolicyDecision(action=action, allowed=True, reason="")
        return PolicyDecision(
            action=action,
            allowed=False,
            reason=f"action '{action.value}' denied by policy",
        )

    def guard(
        self, action: PolicyAction, *, context: dict[str, object] | None = None
    ) -> None:
        """`check` rồi raise `PolicyDenied` nếu deny; allow → no-op (Decision 6)."""
        decision = self.check(action, context=context)
        if not decision.allowed:
            raise PolicyDenied(action=action, reason=decision.reason)
