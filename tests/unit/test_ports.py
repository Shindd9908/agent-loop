"""Unit tests cho ports.py phần 1 (P2-008).

Phủ: structural runtime protocol check; async-for consumption; capability
collection bất biến (frozenset); require pass/fail + message tất định; DTO
round-trip; Literal validation; AST import purity (không import domain.models,
core, infra, presentation, cli).
"""

import ast
import inspect
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_loop import ports as ports_module
from agent_loop.domain.enums import AgentName, Capability
from agent_loop.domain.errors import DomainError
from agent_loop.ports import (
    AgentAdapter,
    AgentChunk,
    AgentRequest,
    ProcessEvent,
    ProcessRunner,
    require,
)


class _FakeRunner:
    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        async def _gen() -> AsyncIterator[ProcessEvent]:
            yield ProcessEvent(kind="stdout", line="hi")
            yield ProcessEvent(kind="exit", exit_code=0)

        return _gen()


class _FakeAgent:
    def __init__(self, name: AgentName, caps: frozenset[Capability]) -> None:
        self._name = name
        self._caps = caps

    @property
    def name(self) -> AgentName:
        return self._name

    @property
    def capabilities(self) -> frozenset[Capability]:
        return self._caps

    def invoke(self, request: AgentRequest) -> AsyncIterator[AgentChunk]:
        async def _gen() -> AsyncIterator[AgentChunk]:
            yield AgentChunk(kind="delta", text="working")
            yield AgentChunk(kind="result", result={"ok": True})

        return _gen()


def _codex() -> _FakeAgent:
    return _FakeAgent(AgentName.CODEX, frozenset({Capability.PLAN, Capability.REVIEW}))


def _claude() -> _FakeAgent:
    return _FakeAgent(AgentName.CLAUDE, frozenset({Capability.IMPLEMENT, Capability.TEST}))


def test_structural_runtime_protocol_checks() -> None:
    assert isinstance(_FakeRunner(), ProcessRunner)
    assert isinstance(_codex(), AgentAdapter)

    class _Missing:
        pass

    assert not isinstance(_Missing(), ProcessRunner)
    assert not isinstance(_Missing(), AgentAdapter)


async def test_async_for_consumption_runner() -> None:
    events = [e async for e in _FakeRunner().spawn(["echo", "hi"], cwd=Path("."))]
    assert [e.kind for e in events] == ["stdout", "exit"]
    assert events[-1].exit_code == 0


async def test_async_for_consumption_agent() -> None:
    req = AgentRequest(role=Capability.PLAN, prompt="p", working_dir=Path("."))
    chunks = [c async for c in _codex().invoke(req)]
    assert [c.kind for c in chunks] == ["delta", "result"]
    assert chunks[-1].result == {"ok": True}


def test_capabilities_is_frozenset() -> None:
    assert isinstance(_codex().capabilities, frozenset)


def test_require_passes_when_capability_present() -> None:
    require(_codex(), Capability.REVIEW)
    require(_claude(), Capability.IMPLEMENT)


def test_require_raises_when_capability_absent() -> None:
    with pytest.raises(DomainError):
        require(_claude(), Capability.REVIEW)  # Claude không REVIEW
    with pytest.raises(DomainError):
        require(_codex(), Capability.IMPLEMENT)  # Codex không IMPLEMENT


def test_require_error_message_deterministic() -> None:
    with pytest.raises(DomainError) as e1:
        require(_claude(), Capability.REVIEW)
    with pytest.raises(DomainError) as e2:
        require(_claude(), Capability.REVIEW)
    assert str(e1.value) == str(e2.value)
    assert "claude" in str(e1.value)
    assert "review" in str(e1.value)


def test_dto_round_trip() -> None:
    for m in (
        ProcessEvent(kind="stdout", line="x"),
        ProcessEvent(kind="exit", exit_code=1),
        AgentRequest(role=Capability.IMPLEMENT, prompt="do", working_dir=Path("/tmp/p")),
        AgentChunk(kind="result", result={"k": 1}),
    ):
        assert type(m).model_validate(m.model_dump()) == m


def test_dto_defaults() -> None:
    pe = ProcessEvent(kind="stdout")
    assert pe.line is None and pe.exit_code is None
    ar = AgentRequest(role=Capability.PLAN, prompt="p", working_dir=Path("."))
    assert ar.context_refs == []
    ac = AgentChunk(kind="delta")
    assert ac.text is None and ac.result is None


def test_literal_validation() -> None:
    with pytest.raises(ValidationError):
        ProcessEvent(kind="bogus")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        AgentChunk(kind="bogus")  # type: ignore[arg-type]


def test_import_purity() -> None:
    tree = ast.parse(inspect.getsource(ports_module))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    forbidden = ("domain.models", "core", "infra", "presentation", "cli")
    for name in imported:
        assert not any(f in name for f in forbidden), f"import bị cấm: {name}"


def test_persistence_ports_absent() -> None:
    """P2-009 chưa triển khai: EventStore/StateRepository chưa tồn tại."""
    assert not hasattr(ports_module, "EventStore")
    assert not hasattr(ports_module, "StateRepository")
