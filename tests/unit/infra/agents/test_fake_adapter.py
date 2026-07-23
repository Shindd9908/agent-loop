"""Unit tests cho FakeAdapter (P4-005).

Phủ: AgentAdapter structural conformance; name/capabilities inject đúng
(frozenset); 1 turn phát chunk đúng thứ tự; invoke liên tiếp tiêu thụ turn liên
tiếp; turn rỗng → 0 chunk; hết script → DomainError message tất định; error chunk
đi thẳng; constructor copy input (mutate sau không đổi output); request không ảnh
hưởng chọn turn; require() ngoài adapter cho cap cho phép/bị chặn; AST purity
(không subprocess/BaseCliAdapter/core/presentation/cli/random/sleep/time).
"""

import ast
import inspect
from pathlib import Path

import pytest

from agent_loop.domain.enums import AgentName, Capability
from agent_loop.domain.errors import DomainError
from agent_loop.infra.agents import fake_adapter as fake_module
from agent_loop.infra.agents.fake_adapter import FakeAdapter
from agent_loop.ports import AgentAdapter, AgentChunk, AgentRequest, require


def _req() -> AgentRequest:
    return AgentRequest(role=Capability.PLAN, prompt="p", working_dir=Path("."))


def _codex_fake(turns: list[list[AgentChunk]]) -> FakeAdapter:
    return FakeAdapter(
        turns,
        name=AgentName.CODEX,
        capabilities=frozenset({Capability.PLAN, Capability.SPLIT, Capability.REVIEW}),
    )


def test_structural_conformance() -> None:
    assert isinstance(_codex_fake([]), AgentAdapter)


def test_injected_name_and_capabilities() -> None:
    fake = FakeAdapter(
        [], name=AgentName.CLAUDE, capabilities=frozenset({Capability.IMPLEMENT})
    )
    assert fake.name == AgentName.CLAUDE
    assert fake.capabilities == frozenset({Capability.IMPLEMENT})


def test_capabilities_is_frozenset() -> None:
    assert isinstance(_codex_fake([]).capabilities, frozenset)


async def test_one_turn_yields_chunks_in_order() -> None:
    turn = [
        AgentChunk(kind="delta", text="a"),
        AgentChunk(kind="delta", text="b"),
        AgentChunk(kind="result", result={"ok": True}),
    ]
    fake = _codex_fake([turn])
    out = [c async for c in fake.invoke(_req())]
    assert out == turn


async def test_successive_invokes_consume_successive_turns() -> None:
    fake = _codex_fake(
        [
            [AgentChunk(kind="delta", text="turn0")],
            [AgentChunk(kind="delta", text="turn1")],
        ]
    )
    first = [c async for c in fake.invoke(_req())]
    second = [c async for c in fake.invoke(_req())]
    assert first[0].text == "turn0"
    assert second[0].text == "turn1"


async def test_empty_turn_yields_no_chunks() -> None:
    fake = _codex_fake([[]])
    out = [c async for c in fake.invoke(_req())]
    assert out == []


async def test_exhausted_script_raises_exact_message() -> None:
    fake = _codex_fake([[AgentChunk(kind="delta", text="only")]])
    _ = [c async for c in fake.invoke(_req())]  # consume the one turn
    with pytest.raises(DomainError) as exc:
        _ = [c async for c in fake.invoke(_req())]
    assert str(exc.value) == "FakeAdapter script exhausted"


async def test_exhausted_from_empty_script_raises() -> None:
    fake = _codex_fake([])
    with pytest.raises(DomainError) as exc:
        _ = [c async for c in fake.invoke(_req())]
    assert str(exc.value) == "FakeAdapter script exhausted"


async def test_error_chunk_passes_through() -> None:
    turn = [AgentChunk(kind="error", text="boom")]
    fake = _codex_fake([turn])
    out = [c async for c in fake.invoke(_req())]
    assert out[0].kind == "error"
    assert out[0].text == "boom"


async def test_constructor_copies_input() -> None:
    turns: list[list[AgentChunk]] = [[AgentChunk(kind="delta", text="orig")]]
    fake = _codex_fake(turns)
    # Mutate caller data AFTER construction.
    turns[0].append(AgentChunk(kind="delta", text="injected"))
    turns.append([AgentChunk(kind="delta", text="extra-turn")])
    out = [c async for c in fake.invoke(_req())]
    assert [c.text for c in out] == ["orig"]  # injection did not leak in


async def test_request_does_not_affect_turn_selection() -> None:
    fake = _codex_fake(
        [
            [AgentChunk(kind="delta", text="turn0")],
            [AgentChunk(kind="delta", text="turn1")],
        ]
    )
    # Wildly different requests; selection is purely positional.
    r1 = AgentRequest(role=Capability.REVIEW, prompt="x", working_dir=Path("/a"))
    r2 = AgentRequest(role=Capability.PLAN, prompt="y", working_dir=Path("/b"))
    first = [c async for c in fake.invoke(r1)]
    second = [c async for c in fake.invoke(r2)]
    assert first[0].text == "turn0"
    assert second[0].text == "turn1"


def test_require_external_allows_and_denies() -> None:
    fake = _codex_fake([])
    require(fake, Capability.REVIEW)  # allowed
    with pytest.raises(DomainError):
        require(fake, Capability.IMPLEMENT)  # Codex không IMPLEMENT


def test_import_purity() -> None:
    tree = ast.parse(inspect.getsource(fake_module))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    forbidden = (
        "subprocess",
        "base_cli_adapter",
        "core",
        "presentation",
        "cli",
        "random",
        "time",
        "asyncio",
        "socket",
        "urllib",
        "ProcessRunner",
    )
    for name in imported:
        assert not any(f in name for f in forbidden), f"import bị cấm: {name}"
