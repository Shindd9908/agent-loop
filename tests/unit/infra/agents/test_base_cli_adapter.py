"""Unit tests cho BaseCliAdapter (P4-002) — dùng fake ProcessRunner.

Phủ: build_invocation truyền cmd/cwd/stdin/timeout_s đúng vào spawn; stdout →
handle_stdout (default delta, override được); stderr → status; exit≠0 → đúng 1
error chunk; exit=0 → không error; structural AgentAdapter; capabilities là
frozenset; spawn-failure raise; timeout (TimeoutError) raise; cancel propagate.
"""

import asyncio
from collections.abc import AsyncIterator, Iterable
from pathlib import Path

import pytest

from agent_loop.domain.enums import AgentName, Capability
from agent_loop.infra.agents.base_cli_adapter import BaseCliAdapter, CliInvocation
from agent_loop.ports import AgentAdapter, AgentChunk, AgentRequest, ProcessEvent


class _FakeRunner:
    """Ghi lại tham số spawn + phát scripted ProcessEvent (hoặc raise)."""

    def __init__(
        self,
        events: list[ProcessEvent] | None = None,
        *,
        raise_on_spawn: BaseException | None = None,
    ) -> None:
        self.events = events or []
        self.raise_on_spawn = raise_on_spawn
        self.calls: list[dict[str, object]] = []

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        self.calls.append(
            {"cmd": cmd, "cwd": cwd, "env": env, "stdin": stdin, "timeout_s": timeout_s}
        )
        raise_on_spawn = self.raise_on_spawn
        events = self.events

        async def _gen() -> AsyncIterator[ProcessEvent]:
            if raise_on_spawn is not None:
                raise raise_on_spawn
            for ev in events:
                yield ev

        return _gen()


def _request() -> AgentRequest:
    return AgentRequest(role=Capability.PLAN, prompt="do it", working_dir=Path("/tmp/proj"))


def _adapter(runner: _FakeRunner, **kw: object) -> BaseCliAdapter:
    return BaseCliAdapter(
        runner=runner,
        _name=AgentName.CODEX,
        _capabilities=frozenset({Capability.PLAN}),
        base_command=["codex", "--json"],
        **kw,  # type: ignore[arg-type]
    )


def test_structural_agent_adapter() -> None:
    assert isinstance(_adapter(_FakeRunner()), AgentAdapter)


def test_capabilities_is_frozenset() -> None:
    assert isinstance(_adapter(_FakeRunner()).capabilities, frozenset)
    assert _adapter(_FakeRunner()).name == AgentName.CODEX


async def test_stdout_maps_to_delta_by_default() -> None:
    runner = _FakeRunner(
        [
            ProcessEvent(kind="stdout", line="hello"),
            ProcessEvent(kind="stdout", line="world"),
            ProcessEvent(kind="exit", exit_code=0),
        ]
    )
    chunks = [c async for c in _adapter(runner).invoke(_request())]
    assert [(c.kind, c.text) for c in chunks] == [("delta", "hello"), ("delta", "world")]


async def test_stderr_maps_to_status() -> None:
    runner = _FakeRunner(
        [ProcessEvent(kind="stderr", line="warn"), ProcessEvent(kind="exit", exit_code=0)]
    )
    chunks = [c async for c in _adapter(runner).invoke(_request())]
    assert [(c.kind, c.text) for c in chunks] == [("status", "warn")]


async def test_nonzero_exit_yields_one_error_chunk() -> None:
    runner = _FakeRunner(
        [ProcessEvent(kind="stdout", line="x"), ProcessEvent(kind="exit", exit_code=3)]
    )
    chunks = [c async for c in _adapter(runner).invoke(_request())]
    assert [(c.kind, c.text) for c in chunks] == [
        ("delta", "x"),
        ("error", "exit code 3"),
    ]


async def test_zero_exit_yields_no_error() -> None:
    runner = _FakeRunner([ProcessEvent(kind="exit", exit_code=0)])
    chunks = [c async for c in _adapter(runner).invoke(_request())]
    assert chunks == []


async def test_spawn_passes_cmd_cwd_stdin_timeout() -> None:
    runner = _FakeRunner([ProcessEvent(kind="exit", exit_code=0)])

    class _Sub(BaseCliAdapter):
        def build_invocation(self, request: AgentRequest) -> CliInvocation:
            return CliInvocation(cmd=[*self.base_command, "--extra"], stdin=request.prompt)

    adapter = _Sub(
        runner=runner,
        _name=AgentName.CODEX,
        _capabilities=frozenset({Capability.PLAN}),
        base_command=["codex", "--json"],
        timeout_s=12.0,
    )
    _ = [c async for c in adapter.invoke(_request())]
    call = runner.calls[0]
    assert call["cmd"] == ["codex", "--json", "--extra"]
    assert call["cwd"] == Path("/tmp/proj")
    assert call["stdin"] == "do it"
    assert call["env"] is None
    assert call["timeout_s"] == 12.0


async def test_handle_stdout_override() -> None:
    runner = _FakeRunner(
        [ProcessEvent(kind="stdout", line='{"k":1}'), ProcessEvent(kind="exit", exit_code=0)]
    )

    class _Sub(BaseCliAdapter):
        def handle_stdout(self, event: ProcessEvent) -> Iterable[AgentChunk]:
            return [AgentChunk(kind="result", result={"raw": event.line})]

    adapter = _Sub(
        runner=runner,
        _name=AgentName.CODEX,
        _capabilities=frozenset({Capability.PLAN}),
        base_command=["codex"],
    )
    chunks = [c async for c in adapter.invoke(_request())]
    assert [c.kind for c in chunks] == ["result"]
    assert chunks[0].result == {"raw": '{"k":1}'}


async def test_spawn_failure_propagates() -> None:
    runner = _FakeRunner(raise_on_spawn=FileNotFoundError("no codex"))
    with pytest.raises(FileNotFoundError):
        _ = [c async for c in _adapter(runner).invoke(_request())]


async def test_timeout_propagates() -> None:
    runner = _FakeRunner(raise_on_spawn=TimeoutError())
    with pytest.raises(TimeoutError):
        _ = [c async for c in _adapter(runner).invoke(_request())]


async def test_cancellation_propagates() -> None:
    runner = _FakeRunner(raise_on_spawn=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        _ = [c async for c in _adapter(runner).invoke(_request())]
