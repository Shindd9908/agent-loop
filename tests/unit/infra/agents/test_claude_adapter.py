"""Unit tests cho ClaudeAdapter (P4-004) — fake ProcessRunner, inline ProcessEvent.

Phủ: name/capabilities cố định; AgentAdapter structural; require boundary (R7);
command mặc định + stdin placeholder transport; forward cwd/timeout; map JSON
stdout → result chunk (dict thô); JSON hỏng/non-dict → error chunk (không dừng);
stderr → status; exit≠0 → error; không import domain.models.
"""

import ast
import inspect
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from agent_loop.domain.enums import AgentName, Capability
from agent_loop.domain.errors import DomainError
from agent_loop.infra.agents import claude_adapter as claude_module
from agent_loop.infra.agents.claude_adapter import ClaudeAdapter
from agent_loop.ports import (
    AgentAdapter,
    AgentChunk,
    AgentRequest,
    ProcessEvent,
    require,
)


class _FakeRunner:
    """ProcessRunner giả: ghi lại tham số spawn + phát lại kịch bản ProcessEvent."""

    def __init__(self, events: list[ProcessEvent]) -> None:
        self._events = events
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

        async def _gen() -> AsyncIterator[ProcessEvent]:
            for ev in self._events:
                yield ev

        return _gen()


def _request(prompt: str = "do it", cwd: str = "/tmp/proj") -> AgentRequest:
    return AgentRequest(role=Capability.IMPLEMENT, prompt=prompt, working_dir=Path(cwd))


async def _collect(adapter: ClaudeAdapter, request: AgentRequest) -> list[AgentChunk]:
    return [c async for c in adapter.invoke(request)]


def test_name_and_capabilities() -> None:
    adapter = ClaudeAdapter(_FakeRunner([]))
    assert adapter.name == AgentName.CLAUDE
    assert adapter.capabilities == frozenset({Capability.IMPLEMENT, Capability.TEST})
    assert isinstance(adapter.capabilities, frozenset)


def test_structural_conformance() -> None:
    assert isinstance(ClaudeAdapter(_FakeRunner([])), AgentAdapter)


def test_require_implement_passes() -> None:
    require(ClaudeAdapter(_FakeRunner([])), Capability.IMPLEMENT)
    require(ClaudeAdapter(_FakeRunner([])), Capability.TEST)


def test_require_review_plan_split_fail() -> None:
    adapter = ClaudeAdapter(_FakeRunner([]))
    for cap in (Capability.REVIEW, Capability.PLAN, Capability.SPLIT):
        with pytest.raises(DomainError):
            require(adapter, cap)


def test_default_command() -> None:
    runner = _FakeRunner([])
    adapter = ClaudeAdapter(runner)
    assert adapter.base_command == [
        "claude",
        "--print",
        "--output-format",
        "stream-json",
    ]


async def test_stdin_placeholder_transport() -> None:
    runner = _FakeRunner([])
    await _collect(ClaudeAdapter(runner), _request(prompt="hello"))
    assert runner.calls[0]["stdin"] == "hello"


async def test_working_dir_and_timeout_forwarding() -> None:
    runner = _FakeRunner([])
    adapter = ClaudeAdapter(runner, timeout_s=12.5)
    await _collect(adapter, _request(cwd="/work/here"))
    assert runner.calls[0]["cwd"] == Path("/work/here")
    assert runner.calls[0]["timeout_s"] == 12.5
    assert runner.calls[0]["env"] is None


async def test_valid_json_maps_to_raw_result_chunk() -> None:
    runner = _FakeRunner([ProcessEvent(kind="stdout", line='{"type": "text", "value": 1}')])
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert len(chunks) == 1
    assert chunks[0].kind == "result"
    assert chunks[0].result == {"type": "text", "value": 1}


async def test_two_json_lines_two_independent_result_chunks() -> None:
    runner = _FakeRunner(
        [
            ProcessEvent(kind="stdout", line='{"a": 1}'),
            ProcessEvent(kind="stdout", line='{"b": 2}'),
        ]
    )
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert [c.result for c in chunks] == [{"a": 1}, {"b": 2}]


async def test_malformed_json_error_then_valid_line_still_processed() -> None:
    runner = _FakeRunner(
        [
            ProcessEvent(kind="stdout", line="not json"),
            ProcessEvent(kind="stdout", line='{"ok": true}'),
        ]
    )
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks[0].kind == "error"
    assert chunks[1].kind == "result"
    assert chunks[1].result == {"ok": True}


async def test_non_dict_json_is_error() -> None:
    runner = _FakeRunner([ProcessEvent(kind="stdout", line="[1, 2, 3]")])
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert len(chunks) == 1
    assert chunks[0].kind == "error"


async def test_stderr_maps_to_status() -> None:
    runner = _FakeRunner([ProcessEvent(kind="stderr", line="warning")])
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks[0].kind == "status"
    assert chunks[0].text == "warning"


async def test_nonzero_exit_maps_to_error() -> None:
    runner = _FakeRunner([ProcessEvent(kind="exit", exit_code=2)])
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks[0].kind == "error"


def test_no_domain_models_import() -> None:
    tree = ast.parse(inspect.getsource(claude_module))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    assert not any("domain.models" in m for m in modules), modules


def test_fake_adapter_absent() -> None:
    fake = Path(claude_module.__file__).parent / "fake_adapter.py"
    assert not fake.exists(), "fake_adapter.py (P4-005) chưa nên tồn tại"
