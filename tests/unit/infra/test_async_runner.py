"""Unit tests cho AsyncProcessRunner (P4-001) — subprocess thật, deterministic.

Phủ: echo→stdout+exit(0); exit≠0; timeout kill + raise TimeoutError; cancel không
zombie; stdout/stderr song song không deadlock (R3); stdin echo; structural
ProcessRunner conformance. Dùng `sys.executable -c ...` để tránh lệnh shell-specific.
"""

import asyncio
import sys
from pathlib import Path

import pytest

from agent_loop.infra.async_runner import AsyncProcessRunner
from agent_loop.ports import ProcessEvent, ProcessRunner


def _py(code: str) -> list[str]:
    return [sys.executable, "-c", code]


async def _collect(runner: AsyncProcessRunner, cmd: list[str], **kw: object) -> list[ProcessEvent]:
    return [e async for e in runner.spawn(cmd, **kw)]  # type: ignore[arg-type]


def test_structural_protocol_conformance() -> None:
    assert isinstance(AsyncProcessRunner(), ProcessRunner)


async def test_echo_stdout_then_exit(tmp_path: Path) -> None:
    events = await _collect(
        AsyncProcessRunner(), _py("print('hello')"), cwd=tmp_path
    )
    assert events[-1].kind == "exit"
    assert events[-1].exit_code == 0
    stdout = [e.line for e in events if e.kind == "stdout"]
    assert "hello" in stdout


async def test_nonzero_exit_code(tmp_path: Path) -> None:
    events = await _collect(
        AsyncProcessRunner(), _py("import sys; sys.exit(3)"), cwd=tmp_path
    )
    assert events[-1].kind == "exit"
    assert events[-1].exit_code == 3


async def test_exit_event_is_last(tmp_path: Path) -> None:
    events = await _collect(
        AsyncProcessRunner(),
        _py("print('a'); import sys; print('b', file=sys.stderr)"),
        cwd=tmp_path,
    )
    kinds = [e.kind for e in events]
    assert kinds[-1] == "exit"
    assert kinds.count("exit") == 1


async def test_stdout_and_stderr_both_captured(tmp_path: Path) -> None:
    code = "import sys; print('OUT'); print('ERR', file=sys.stderr)"
    events = await _collect(AsyncProcessRunner(), _py(code), cwd=tmp_path)
    assert "OUT" in [e.line for e in events if e.kind == "stdout"]
    assert "ERR" in [e.line for e in events if e.kind == "stderr"]


async def test_large_concurrent_output_no_deadlock(tmp_path: Path) -> None:
    # Ghi nhiều dòng ra cả 2 stream → nếu không đọc song song sẽ deadlock pipe buffer.
    code = (
        "import sys\n"
        "for i in range(2000):\n"
        "    print('o%d' % i)\n"
        "    print('e%d' % i, file=sys.stderr)\n"
    )
    events = await asyncio.wait_for(
        _collect(AsyncProcessRunner(), _py(code), cwd=tmp_path), timeout=30
    )
    out = [e.line for e in events if e.kind == "stdout"]
    err = [e.line for e in events if e.kind == "stderr"]
    assert len(out) == 2000
    assert len(err) == 2000
    assert events[-1].kind == "exit" and events[-1].exit_code == 0


async def test_stdin_is_fed(tmp_path: Path) -> None:
    code = "import sys; data = sys.stdin.read(); print('got:' + data.strip())"
    events = await _collect(
        AsyncProcessRunner(), _py(code), cwd=tmp_path, stdin="ping"
    )
    assert "got:ping" in [e.line for e in events if e.kind == "stdout"]


async def test_timeout_raises_and_reaps(tmp_path: Path) -> None:
    runner = AsyncProcessRunner()
    with pytest.raises(asyncio.TimeoutError):
        async for _ in runner.spawn(
            _py("import time; time.sleep(30)"), cwd=tmp_path, timeout_s=0.3
        ):
            pass


async def test_cancel_no_zombie(tmp_path: Path) -> None:
    runner = AsyncProcessRunner()
    gen = runner.spawn(_py("import time; time.sleep(30)"), cwd=tmp_path)

    async def _drain() -> None:
        async for _ in gen:
            pass

    task = asyncio.create_task(_drain())
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # aclose() chạy finally → reap child; không còn tiến trình treo.
    await gen.aclose()


async def test_spawn_failure_propagates(tmp_path: Path) -> None:
    runner = AsyncProcessRunner()
    with pytest.raises(FileNotFoundError):
        async for _ in runner.spawn(
            ["definitely-not-a-real-binary-xyz"], cwd=tmp_path
        ):
            pass
