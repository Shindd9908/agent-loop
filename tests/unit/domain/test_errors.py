"""Unit tests cho cây exception domain (P2-002)."""

from agent_loop.domain.enums import PolicyAction
from agent_loop.domain.errors import (
    DomainError,
    IllegalTransition,
    MaxIterationsExceeded,
    PolicyDenied,
    SpecChangeRequired,
)


def test_all_children_are_domain_error() -> None:
    """AC1: mọi con là instance của DomainError (và Exception)."""
    for exc in (
        IllegalTransition("idle", "done"),
        MaxIterationsExceeded(),
        SpecChangeRequired("đổi public API"),
        PolicyDenied(PolicyAction.GIT_COMMIT, "not allowed"),
    ):
        assert isinstance(exc, DomainError)
        assert isinstance(exc, Exception)


def test_illegal_transition_fields_and_message() -> None:
    """AC2: src/dst truy cập được + xuất hiện trong message."""
    exc = IllegalTransition("idle", "done")
    assert exc.src == "idle"
    assert exc.dst == "done"
    assert "idle" in str(exc)
    assert "done" in str(exc)


def test_policy_denied_fields_and_message() -> None:
    """AC2: action/reason truy cập được + trong message."""
    exc = PolicyDenied(PolicyAction.GIT_PUSH, "push disabled")
    assert exc.action is PolicyAction.GIT_PUSH
    assert exc.reason == "push disabled"
    assert "git_push" in str(exc)
    assert "push disabled" in str(exc)


def test_spec_change_required_field_and_message() -> None:
    """AC2: detail truy cập được + trong message."""
    exc = SpecChangeRequired("đổi navigation")
    assert exc.detail == "đổi navigation"
    assert "đổi navigation" in str(exc)


def test_max_iterations_default_and_custom_message() -> None:
    """AC1/AC2: raisable, bắt được như DomainError, message không rỗng."""
    default = MaxIterationsExceeded()
    assert isinstance(default, DomainError)
    assert str(default) != ""

    custom = MaxIterationsExceeded("review loop hit limit 3")
    assert str(custom) == "review loop hit limit 3"


def test_messages_are_deterministic() -> None:
    """Yêu cầu bổ sung: cùng tham số → str(exc) giống hệt."""
    assert str(IllegalTransition("a", "b")) == str(IllegalTransition("a", "b"))
    assert str(PolicyDenied(PolicyAction.DELETE, "no")) == str(
        PolicyDenied(PolicyAction.DELETE, "no")
    )
    assert str(SpecChangeRequired("x")) == str(SpecChangeRequired("x"))
    assert str(MaxIterationsExceeded()) == str(MaxIterationsExceeded())
