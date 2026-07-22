"""Domain exception tree (P2-002).

Cây exception thuần domain: một gốc `DomainError` để bắt chung, bốn con mang
đúng field mà DESIGN §4/§6/§7B/§7C tham chiếu. Module domain-pure: chỉ import
stdlib và `PolicyAction` từ `domain.enums` (không I/O, không core/infra/ports).

Message phải *deterministic*: cùng tham số → `str(exc)` giống hệt (không timestamp,
địa chỉ bộ nhớ, hay repr đối tượng bất định).
"""

from .enums import PolicyAction


class DomainError(Exception):
    """Gốc mọi lỗi domain — cho phép bắt chung một chỗ."""


class IllegalTransition(DomainError):
    """State machine từ chối cặp (src → dst) không có trong bảng transition."""

    def __init__(self, src: str, dst: str) -> None:
        self.src = src
        self.dst = dst
        super().__init__(f"Illegal state transition: {src} -> {dst}")


class MaxIterationsExceeded(DomainError):
    """Vượt ngưỡng vòng lặp review/checks (§6)."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message if message is not None else "Max iterations exceeded")


class SpecChangeRequired(DomainError):
    """Agent xin đổi Decision/Spec đã khóa → user quyết, không tự sửa (§7B)."""

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(f"Spec change required: {detail}")


class PolicyDenied(DomainError):
    """Policy Engine chặn một action trước khi thực thi (§7C)."""

    def __init__(self, action: PolicyAction, reason: str) -> None:
        self.action = action
        self.reason = reason
        super().__init__(f"Policy denied action '{action.value}': {reason}")
