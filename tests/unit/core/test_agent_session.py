"""Unit tests cho AgentSessionRegistry (P8-001).

Phủ (frozen decisions 1-5):
- lazy creation: get thiếu agent → tạo với agent/session_id/default đúng.
- started_at/last_activity_at UTC-aware + bằng nhau lúc tạo.
- get lặp trả cùng object trước touch.
- touch cập nhật mọi field cho phép; refresh last_activity_at; thay thế (không mutate).
- distinct agents độc lập; touch lazy-create agent thiếu.
- field lạ/cấm → DomainError thông điệp cố định (tên sort).
- no forbidden imports; ContextManager vẫn absent.
"""

import ast
import inspect
from datetime import UTC
from pathlib import Path

import pytest

from agent_loop.core import agent_session as agent_session_module
from agent_loop.core.agent_session import AgentSessionRegistry
from agent_loop.domain.enums import AgentName, Capability, HealthStatus, State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import AgentSession

_FORBIDDEN = (
    "session_service",
    "context_manager",
    "orchestrator",
    "event_bus",
    "event_store",
    "state_repo",
    "state_repository",
)


def _reg() -> AgentSessionRegistry:
    return AgentSessionRegistry("sess1")


# ── lazy creation ──────────────────────────────────────────────────────


def test_get_lazy_creates() -> None:
    reg = _reg()
    sess = reg.get(AgentName.CODEX)
    assert isinstance(sess, AgentSession)
    assert sess.agent == AgentName.CODEX
    assert sess.session_id == "sess1"


def test_get_uses_frozen_defaults() -> None:
    sess = _reg().get(AgentName.CLAUDE)
    assert sess.current_role is None
    assert sess.current_phase is None
    assert sess.estimated_tokens == 0
    assert sess.compact_count == 0
    assert sess.restart_count == 0
    assert sess.health == HealthStatus.OK


def test_created_timestamps_are_utc_aware_and_equal() -> None:
    sess = _reg().get(AgentName.CODEX)
    assert sess.started_at.tzinfo == UTC
    assert sess.last_activity_at.tzinfo == UTC
    assert sess.started_at == sess.last_activity_at


def test_repeated_get_returns_same_object_before_touch() -> None:
    reg = _reg()
    first = reg.get(AgentName.CODEX)
    second = reg.get(AgentName.CODEX)
    assert first is second


def test_distinct_agents_independent() -> None:
    reg = _reg()
    codex = reg.get(AgentName.CODEX)
    claude = reg.get(AgentName.CLAUDE)
    assert codex is not claude
    assert codex.agent == AgentName.CODEX
    assert claude.agent == AgentName.CLAUDE


# ── touch ────────────────────────────────────────────────────────────────


def test_touch_updates_every_allowed_field() -> None:
    reg = _reg()
    reg.touch(
        AgentName.CODEX,
        current_role=Capability.REVIEW,
        current_phase=State.REVIEWING,
        estimated_tokens=1234,
        compact_count=2,
        restart_count=1,
        health=HealthStatus.DEGRADED,
    )
    sess = reg.get(AgentName.CODEX)
    assert sess.current_role == Capability.REVIEW
    assert sess.current_phase == State.REVIEWING
    assert sess.estimated_tokens == 1234
    assert sess.compact_count == 2
    assert sess.restart_count == 1
    assert sess.health == HealthStatus.DEGRADED


def test_touch_refreshes_last_activity_at() -> None:
    reg = _reg()
    created = reg.get(AgentName.CODEX)
    reg.touch(AgentName.CODEX, estimated_tokens=10)
    updated = reg.get(AgentName.CODEX)
    assert updated.last_activity_at >= created.last_activity_at
    # started_at is preserved, not refreshed.
    assert updated.started_at == created.started_at


def test_touch_replaces_not_mutates() -> None:
    reg = _reg()
    before = reg.get(AgentName.CODEX)
    reg.touch(AgentName.CODEX, estimated_tokens=99)
    after = reg.get(AgentName.CODEX)
    assert after is not before
    # Previous object left untouched.
    assert before.estimated_tokens == 0


def test_touch_lazy_creates_missing_agent() -> None:
    reg = _reg()
    reg.touch(AgentName.CLAUDE, health=HealthStatus.DEAD)
    sess = reg.get(AgentName.CLAUDE)
    assert sess.agent == AgentName.CLAUDE
    assert sess.session_id == "sess1"
    assert sess.health == HealthStatus.DEAD


def test_touch_unknown_field_raises() -> None:
    with pytest.raises(
        DomainError, match="Unsupported AgentSession field\\(s\\): bogus"
    ):
        _reg().touch(AgentName.CODEX, bogus=1)


def test_touch_forbidden_identity_field_raises() -> None:
    # `agent` is the positional parameter name and cannot reach **fields (Python
    # raises TypeError before the body), so `session_id` is the identity-field probe.
    with pytest.raises(
        DomainError, match="Unsupported AgentSession field\\(s\\): session_id"
    ):
        _reg().touch(AgentName.CODEX, session_id="other")


def test_touch_forbidden_timestamp_field_raises() -> None:
    with pytest.raises(
        DomainError, match="Unsupported AgentSession field\\(s\\): started_at"
    ):
        _reg().touch(AgentName.CODEX, started_at="nope")


def test_touch_multiple_bad_fields_sorted() -> None:
    with pytest.raises(
        DomainError,
        match="Unsupported AgentSession field\\(s\\): session_id, zzz",
    ):
        _reg().touch(AgentName.CODEX, zzz=1, session_id="x")


# ── ownership / structure ─────────────────────────────────────────────────


def test_no_forbidden_imports() -> None:
    src = inspect.getsource(agent_session_module)
    tree = ast.parse(src)
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            seen.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            seen.add(node.module)
    joined = " ".join(seen)
    for bad in _FORBIDDEN:
        assert bad not in joined, f"forbidden import present: {bad}"


def test_context_manager_absent() -> None:
    ctx = Path(__file__).parents[3] / "src" / "agent_loop" / "core" / "context_manager.py"
    assert not ctx.exists()
