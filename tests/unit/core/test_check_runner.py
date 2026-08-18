"""Unit tests cho ShellCheckRunner (P7-002) — fake ProcessRunner, offline.

Phủ (frozen rulings):
- pass (exit 0) / fail (exit 1): passed, exit_code, tails, name/command echoed.
- nhiều check: kết quả đúng thứ tự input; mixed pass/fail.
- stdout/stderr gom độc lập, giữ thứ tự dòng.
- tail giữ 200 dòng cuối (_TAIL_LINES).
- duration_s là float >= 0.
- policy SHELL deny (allow_shell=False) → PolicyDenied propagate; không spawn.
- checks rỗng → [].
- spawn failure propagate (KHÔNG chế CheckResult).
- TimeoutError propagate.
- không có exit event → DomainError.
- required bị bỏ qua (không ảnh hưởng passed).
"""

from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import pytest

from agent_loop.core.check_runner import ShellCheckRunner
from agent_loop.core.policy_engine import PolicyEngine
from agent_loop.domain.errors import DomainError, PolicyDenied
from agent_loop.domain.models import CheckSpec, PolicyConfig
from agent_loop.ports import ProcessEvent


class _FakeRunner:
    """ProcessRunner giả: phát 1 kịch bản ProcessEvent cho mỗi lần spawn."""

    def __init__(self, scripts: Sequence[Sequence[ProcessEvent]]) -> None:
        self._scripts = [list(s) for s in scripts]
        self._index = 0
        self.timeouts: list[float | None] = []
        self.spawn_count = 0

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        self.timeouts.append(timeout_s)
        self.spawn_count += 1
        script = self._scripts[self._index]
        self._index += 1
        return self._emit(script)

    async def _emit(self, script: list[ProcessEvent]) -> AsyncIterator[ProcessEvent]:
        for event in script:
            yield event


class _RaisingRunner:
    """ProcessRunner giả: spawn raise (spawn failure / timeout)."""

    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        return self._raise()

    async def _raise(self) -> AsyncIterator[ProcessEvent]:
        raise self._exc
        yield  # pragma: no cover - unreachable, makes this an async generator


def _policy(*, allow_shell: bool = True) -> PolicyEngine:
    return PolicyEngine(PolicyConfig(allow_shell=allow_shell))


def _spec(
    name: str = "lint",
    command: list[str] | None = None,
    *,
    required: bool = True,
) -> CheckSpec:
    return CheckSpec(name=name, command=command or ["ruff", "check", "."], required=required)


def _out(line: str) -> ProcessEvent:
    return ProcessEvent(kind="stdout", line=line)


def _err(line: str) -> ProcessEvent:
    return ProcessEvent(kind="stderr", line=line)


def _exit(code: int) -> ProcessEvent:
    return ProcessEvent(kind="exit", exit_code=code)


# ── pass / fail ─────────────────────────────────────────────────────────


async def test_passing_check(tmp_path: Path) -> None:
    runner = _FakeRunner([[_out("all good"), _exit(0)]])
    scr = ShellCheckRunner(runner, _policy())
    [result] = await scr.run_all([_spec()], cwd=tmp_path)
    assert result.name == "lint"
    assert result.command == ["ruff", "check", "."]
    assert result.exit_code == 0
    assert result.passed is True
    assert result.stdout_tail == "all good"
    assert result.stderr_tail == ""


async def test_failing_check(tmp_path: Path) -> None:
    runner = _FakeRunner([[_err("boom"), _exit(1)]])
    scr = ShellCheckRunner(runner, _policy())
    [result] = await scr.run_all([_spec()], cwd=tmp_path)
    assert result.exit_code == 1
    assert result.passed is False
    assert result.stderr_tail == "boom"


# ── multiple checks / ordering ────────────────────────────────────────


async def test_multiple_checks_preserve_order(tmp_path: Path) -> None:
    runner = _FakeRunner(
        [
            [_out("a"), _exit(0)],
            [_err("b"), _exit(1)],
            [_out("c"), _exit(0)],
        ]
    )
    scr = ShellCheckRunner(runner, _policy())
    results = await scr.run_all(
        [_spec("one"), _spec("two"), _spec("three")], cwd=tmp_path
    )
    assert [r.name for r in results] == ["one", "two", "three"]
    assert [r.passed for r in results] == [True, False, True]


# ── stdout/stderr collection ───────────────────────────────────────────


async def test_stdout_stderr_independent_and_ordered(tmp_path: Path) -> None:
    runner = _FakeRunner(
        [[_out("o1"), _err("e1"), _out("o2"), _err("e2"), _exit(0)]]
    )
    scr = ShellCheckRunner(runner, _policy())
    [result] = await scr.run_all([_spec()], cwd=tmp_path)
    assert result.stdout_tail == "o1\no2"
    assert result.stderr_tail == "e1\ne2"


def test_tail_lines_constant() -> None:
    from agent_loop.core.check_runner import _TAIL_LINES

    assert _TAIL_LINES == 200


async def test_tail_keeps_last_200_lines(tmp_path: Path) -> None:
    events = [_out(f"line{i}") for i in range(500)]
    events.append(_exit(0))
    runner = _FakeRunner([events])
    scr = ShellCheckRunner(runner, _policy())
    [result] = await scr.run_all([_spec()], cwd=tmp_path)
    lines = result.stdout_tail.split("\n")
    assert len(lines) == 200
    assert lines[0] == "line300"
    assert lines[-1] == "line499"


# ── duration ─────────────────────────────────────────────────────────


async def test_duration_is_nonnegative_float(tmp_path: Path) -> None:
    runner = _FakeRunner([[_exit(0)]])
    scr = ShellCheckRunner(runner, _policy())
    [result] = await scr.run_all([_spec()], cwd=tmp_path)
    assert isinstance(result.duration_s, float)
    assert result.duration_s >= 0.0


# ── policy gating ─────────────────────────────────────────────────────


async def test_policy_denied_propagates_before_spawn(tmp_path: Path) -> None:
    runner = _FakeRunner([[_exit(0)]])
    scr = ShellCheckRunner(runner, _policy(allow_shell=False))
    with pytest.raises(PolicyDenied):
        await scr.run_all([_spec()], cwd=tmp_path)
    assert runner.spawn_count == 0  # gate blocks before spawn


# ── empty ─────────────────────────────────────────────────────────────


async def test_empty_checks_returns_empty(tmp_path: Path) -> None:
    runner = _FakeRunner([])
    scr = ShellCheckRunner(runner, _policy())
    assert await scr.run_all([], cwd=tmp_path) == []
    assert runner.spawn_count == 0


# ── failures propagate (never synthesize CheckResult) ──────────────────


async def test_spawn_failure_propagates(tmp_path: Path) -> None:
    runner = _RaisingRunner(FileNotFoundError("no such binary"))
    scr = ShellCheckRunner(runner, _policy())
    with pytest.raises(FileNotFoundError):
        await scr.run_all([_spec()], cwd=tmp_path)


async def test_timeout_propagates(tmp_path: Path) -> None:
    runner = _RaisingRunner(TimeoutError())
    scr = ShellCheckRunner(runner, _policy())
    with pytest.raises(TimeoutError):
        await scr.run_all([_spec()], cwd=tmp_path)


async def test_no_exit_event_raises(tmp_path: Path) -> None:
    runner = _FakeRunner([[_out("output"), _err("more")]])  # no exit event
    scr = ShellCheckRunner(runner, _policy())
    with pytest.raises(DomainError, match="Process exited without exit event"):
        await scr.run_all([_spec()], cwd=tmp_path)


# ── required ignored ──────────────────────────────────────────────────


async def test_required_is_ignored(tmp_path: Path) -> None:
    # optional check that fails still reports passed=False (no special-casing).
    runner = _FakeRunner([[_exit(1)]])
    scr = ShellCheckRunner(runner, _policy())
    [result] = await scr.run_all([_spec(required=False)], cwd=tmp_path)
    assert result.passed is False

async def test_configured_timeout_is_forwarded(tmp_path: Path) -> None:
    runner = _FakeRunner([[_exit(0)]])
    scr = ShellCheckRunner(runner, _policy(), timeout_s=12.5)
    await scr.run_all([_spec()], cwd=tmp_path)
    assert runner.timeouts == [12.5]

def test_non_positive_timeout_is_rejected() -> None:
    with pytest.raises(ValueError, match="positive"):
        ShellCheckRunner(_FakeRunner([]), _policy(), timeout_s=0)
