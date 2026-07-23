"""Unit tests cho CodexAdapter (P4-003) — fake ProcessRunner, không subprocess.

Phủ: identity/capabilities (frozenset, boundary R7); build_invocation (command +
stdin=prompt placeholder); handle_stdout JSON→result; JSON hỏng / non-object →
error chunk (không raise, không dừng); non-zero exit → error chunk (kế thừa base);
structural AgentAdapter.
"""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from agent_loop.domain.enums import AgentName, Capability
from agent_loop.domain.errors import DomainError
from agent_loop.infra.agents.codex_adapter import CodexAdapter
from agent_loop.ports import (
    AgentAdapter,
    AgentChunk,
    AgentRequest,
    ProcessEvent,
    require,
)


class _FakeRunner:
    """ProcessRunner scripted: phát lại một chuỗi ProcessEvent cố định."""

    def __init__(self, events: list[ProcessEvent]) -> None:
        self._events = events
        self.spawn_calls: list[dict[str, object]] = []

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        self.spawn_calls.append(
            {"cmd": cmd, "cwd": cwd, "env": env, "stdin": stdin, "timeout_s": timeout_s}
        )

        async def _gen() -> AsyncIterator[ProcessEvent]:
            for e in self._events:
                yield e

        return _gen()


def _request(prompt: str = "do plan") -> AgentRequest:
    return AgentRequest(role=Capability.PLAN, prompt=prompt, working_dir=Path("/tmp/p"))


async def _collect(adapter: CodexAdapter, request: AgentRequest) -> list[AgentChunk]:
    return [c async for c in adapter.invoke(request)]


def test_identity_and_capabilities() -> None:
    adapter = CodexAdapter(_FakeRunner([]))
    assert adapter.name == AgentName.CODEX
    assert adapter.capabilities == frozenset(
        {Capability.PLAN, Capability.SPLIT, Capability.REVIEW}
    )
    assert isinstance(adapter.capabilities, frozenset)


def test_structural_agent_adapter() -> None:
    assert isinstance(CodexAdapter(_FakeRunner([])), AgentAdapter)


def test_capability_boundary_r7() -> None:
    adapter = CodexAdapter(_FakeRunner([]))
    require(adapter, Capability.REVIEW)  # có quyền
    with pytest.raises(DomainError):
        require(adapter, Capability.IMPLEMENT)  # Codex không IMPLEMENT


async def test_build_invocation_command_and_stdin() -> None:
    runner = _FakeRunner([])
    adapter = CodexAdapter(runner, timeout_s=5.0)
    await _collect(adapter, _request("hello"))
    call = runner.spawn_calls[0]
    assert call["cmd"] == ["codex", "--json"]
    assert call["cwd"] == Path("/tmp/p")
    assert call["stdin"] == "hello"  # transport tạm (Q2)
    assert call["env"] is None
    assert call["timeout_s"] == 5.0


async def test_custom_command() -> None:
    runner = _FakeRunner([])
    adapter = CodexAdapter(runner, command=("codex", "exec", "--json"))
    await _collect(adapter, _request())
    assert runner.spawn_calls[0]["cmd"] == ["codex", "exec", "--json"]


async def test_stdout_json_object_to_result() -> None:
    payload = {"type": "plan", "summary": "s"}
    runner = _FakeRunner([ProcessEvent(kind="stdout", line=json.dumps(payload))])
    chunks = await _collect(CodexAdapter(runner), _request())
    assert len(chunks) == 1
    assert chunks[0].kind == "result"
    assert chunks[0].result == payload  # dict thô (Q8)


async def test_multiple_stdout_lines_each_one_object() -> None:
    runner = _FakeRunner(
        [
            ProcessEvent(kind="stdout", line='{"a": 1}'),
            ProcessEvent(kind="stdout", line='{"b": 2}'),
        ]
    )
    chunks = await _collect(CodexAdapter(runner), _request())
    assert [c.result for c in chunks] == [{"a": 1}, {"b": 2}]


async def test_malformed_json_yields_error_chunk_not_raise() -> None:
    runner = _FakeRunner(
        [
            ProcessEvent(kind="stdout", line="{not json"),
            ProcessEvent(kind="stdout", line='{"ok": true}'),
        ]
    )
    chunks = await _collect(CodexAdapter(runner), _request())
    # xử lý tiếp tục sau dòng hỏng (Q5)
    assert chunks[0].kind == "error"
    assert chunks[1].kind == "result"
    assert chunks[1].result == {"ok": True}


async def test_non_object_json_yields_error_chunk() -> None:
    runner = _FakeRunner([ProcessEvent(kind="stdout", line="[1, 2, 3]")])
    chunks = await _collect(CodexAdapter(runner), _request())
    assert len(chunks) == 1
    assert chunks[0].kind == "error"


async def test_stderr_maps_to_status() -> None:
    runner = _FakeRunner([ProcessEvent(kind="stderr", line="warn: slow")])
    chunks = await _collect(CodexAdapter(runner), _request())
    assert chunks[0].kind == "status"
    assert chunks[0].text == "warn: slow"


async def test_nonzero_exit_yields_error_chunk() -> None:
    runner = _FakeRunner([ProcessEvent(kind="exit", exit_code=2)])
    chunks = await _collect(CodexAdapter(runner), _request())
    assert len(chunks) == 1
    assert chunks[0].kind == "error"


async def test_zero_exit_yields_nothing() -> None:
    runner = _FakeRunner([ProcessEvent(kind="exit", exit_code=0)])
    chunks = await _collect(CodexAdapter(runner), _request())
    assert chunks == []
