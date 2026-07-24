"""Unit tests cho PolicyEngine (P6-003) — thuần, tất định, không I/O.

Phủ (frozen decisions 1-11):
- default PolicyConfig: git_commit/git_push/delete/network → deny; shell/write_file
  → allow; agent_invoke luôn allow (Decision 1).
- flags bật → dangerous action allow; flags tắt → shell/write_file deny.
- check trả đúng action đã truyền; PolicyDecision.allowed(bool), allow → reason "".
- guard: allow → None; deny → PolicyDenied(action, reason).
- reason strings đóng băng (Decision 9).
- determinism: gọi lặp bằng nhau; context không đổi kết quả.
"""

import pytest

from agent_loop.core.policy_engine import PolicyEngine
from agent_loop.domain.enums import PolicyAction
from agent_loop.domain.errors import PolicyDenied
from agent_loop.domain.models import PolicyConfig, PolicyDecision

_DANGEROUS = [
    PolicyAction.GIT_COMMIT,
    PolicyAction.GIT_PUSH,
    PolicyAction.DELETE,
    PolicyAction.NETWORK,
]
_DEFAULT_ALLOWED = [PolicyAction.SHELL, PolicyAction.WRITE_FILE]


def _engine(config: PolicyConfig | None = None) -> PolicyEngine:
    return PolicyEngine(config if config is not None else PolicyConfig())


# ── default PolicyConfig ──────────────────────────────────────────────


@pytest.mark.parametrize("action", _DANGEROUS)
def test_default_denies_dangerous(action: PolicyAction) -> None:
    decision = _engine().check(action)
    assert decision.allowed is False
    assert decision.action == action
    assert decision.reason == f"action '{action.value}' denied by policy"


@pytest.mark.parametrize("action", _DEFAULT_ALLOWED)
def test_default_allows_shell_and_write_file(action: PolicyAction) -> None:
    decision = _engine().check(action)
    assert decision.allowed is True
    assert decision.reason == ""


def test_agent_invoke_always_allowed() -> None:
    # Decision 1: allowed even with the most restrictive config.
    restrictive = PolicyConfig(
        allow_git_commit=False,
        allow_git_push=False,
        allow_delete=False,
        allow_network=False,
        allow_shell=False,
        allow_write_file=False,
    )
    decision = _engine(restrictive).check(PolicyAction.AGENT_INVOKE)
    assert decision.allowed is True
    assert decision.reason == ""


# ── flags flipped ─────────────────────────────────────────────────────


@pytest.mark.parametrize("action", _DANGEROUS)
def test_flags_on_allow_dangerous(action: PolicyAction) -> None:
    permissive = PolicyConfig(
        allow_git_commit=True,
        allow_git_push=True,
        allow_delete=True,
        allow_network=True,
    )
    decision = _engine(permissive).check(action)
    assert decision.allowed is True
    assert decision.reason == ""


def test_shell_flag_off_denies() -> None:
    decision = _engine(PolicyConfig(allow_shell=False)).check(PolicyAction.SHELL)
    assert decision.allowed is False
    assert decision.reason == "action 'shell' denied by policy"


def test_write_file_flag_off_denies() -> None:
    decision = _engine(PolicyConfig(allow_write_file=False)).check(
        PolicyAction.WRITE_FILE
    )
    assert decision.allowed is False
    assert decision.reason == "action 'write_file' denied by policy"


# ── check shape ───────────────────────────────────────────────────────


def test_check_returns_same_action() -> None:
    for action in PolicyAction:
        assert _engine().check(action).action == action


def test_check_returns_policy_decision() -> None:
    assert isinstance(_engine().check(PolicyAction.SHELL), PolicyDecision)


# ── guard ─────────────────────────────────────────────────────────────


def test_guard_allow_is_noop() -> None:
    assert _engine().guard(PolicyAction.SHELL) is None
    assert _engine().guard(PolicyAction.AGENT_INVOKE) is None


def test_guard_deny_raises_policy_denied() -> None:
    with pytest.raises(PolicyDenied) as exc_info:
        _engine().guard(PolicyAction.GIT_COMMIT)
    assert exc_info.value.action == PolicyAction.GIT_COMMIT
    assert exc_info.value.reason == "action 'git_commit' denied by policy"


def test_guard_deny_message_deterministic() -> None:
    with pytest.raises(PolicyDenied, match="Policy denied action 'delete'"):
        _engine().guard(PolicyAction.DELETE)


# ── determinism / context ─────────────────────────────────────────────


def test_check_is_deterministic() -> None:
    engine = _engine()
    first = engine.check(PolicyAction.GIT_PUSH)
    second = engine.check(PolicyAction.GIT_PUSH)
    assert first == second


def test_context_does_not_change_outcome() -> None:
    engine = _engine()
    without = engine.check(PolicyAction.SHELL)
    with_ctx = engine.check(PolicyAction.SHELL, context={"command": "rm -rf /"})
    assert without == with_ctx
    # guard likewise ignores context in MVP.
    assert engine.guard(PolicyAction.SHELL, context={"command": "anything"}) is None
