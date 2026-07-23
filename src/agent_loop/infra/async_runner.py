"""AsyncProcessRunner — impl port `ProcessRunner` (P4-001).

Spawn subprocess qua `asyncio`, stream stdout/stderr song song (mỗi stream 1
reader task đẩy vào 1 `asyncio.Queue` chung) để tránh deadlock pipe buffer (R3).
Hỗ trợ `timeout_s` (tổng wall-clock), cancel (reap child, không zombie), `stdin`.

`infra` → chỉ phụ thuộc `ports` (`ProcessRunner`/`ProcessEvent`) + stdlib `asyncio`.
Agent-agnostic (không biết agent nào; adapter dựng `cmd`). Streaming method dùng
dạng async-generator `def spawn(...) -> AsyncIterator[...]` (D-006), tiêu thụ bằng
`async for`.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from pathlib import Path

from agent_loop.ports import ProcessEvent


class AsyncProcessRunner:
    """Chạy subprocess và stream `ProcessEvent`; impl `ProcessRunner` port."""

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        return self._stream(cmd, cwd=cwd, env=env, stdin=stdin, timeout_s=timeout_s)

    async def _stream(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None,
        stdin: str | None,
        timeout_s: float | None,
    ) -> AsyncIterator[ProcessEvent]:
        # Spawn failure (vd binary không tồn tại) → propagate, KHÔNG emit event (Q5).
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE if stdin is not None else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        queue: asyncio.Queue[ProcessEvent | None] = asyncio.Queue()

        async def _pump(stream: asyncio.StreamReader, kind: str) -> None:
            while True:
                raw = await stream.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip("\n")
                await queue.put(ProcessEvent(kind=kind, line=line))  # type: ignore[arg-type]

        async def _finish() -> None:
            if stdin is not None and proc.stdin is not None:
                proc.stdin.write(stdin.encode("utf-8"))
                await proc.stdin.drain()
                proc.stdin.close()
            assert proc.stdout is not None
            assert proc.stderr is not None
            readers = [
                asyncio.create_task(_pump(proc.stdout, "stdout")),
                asyncio.create_task(_pump(proc.stderr, "stderr")),
            ]
            try:
                await asyncio.gather(*readers)
            finally:
                for reader in readers:
                    reader.cancel()
            await proc.wait()
            await queue.put(None)  # sentinel: chỉ sau khi drain xong + proc exit

        finisher = asyncio.create_task(_finish())
        loop = asyncio.get_running_loop()
        deadline = None if timeout_s is None else loop.time() + timeout_s

        try:
            while True:
                if deadline is None:
                    item = await queue.get()
                else:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        raise TimeoutError
                    item = await asyncio.wait_for(queue.get(), remaining)
                if item is None:
                    break
                yield item
            # Mọi stdout/stderr đã drain + proc exit → exit event luôn cuối cùng.
            yield ProcessEvent(kind="exit", exit_code=proc.returncode)
        finally:
            finisher.cancel()
            with contextlib.suppress(BaseException):
                await finisher
            await self._reap(proc)

    @staticmethod
    async def _reap(proc: asyncio.subprocess.Process) -> None:
        """terminate → wait(1) → kill → wait; đảm bảo child được reap (Q7)."""
        if proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=1)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
