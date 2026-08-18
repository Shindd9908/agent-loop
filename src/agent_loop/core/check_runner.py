"""ShellCheckRunner — chạy check deterministic → CheckResult (P7-002).

Concrete core collaborator (§1.1/§3): với mỗi `CheckSpec`, gate qua PolicyEngine
rồi spawn subprocess qua `ProcessRunner` port (không biết impl cụ thể), gom
stdout/stderr + exit code → `CheckResult`. Không phán xét ngoài exit-code
(`passed == exit_code == 0`); không emit event / mutate Session / persist (đó là
Orchestrator, Phase 7 #27).

Frozen rulings (P7-002):
- Constructor `(runner: ProcessRunner, policy: PolicyEngine)`; chỉ phụ thuộc
  ProcessRunner protocol + PolicyEngine (KHÔNG import AsyncProcessRunner).
- `run_all(checks, *, cwd) -> list[CheckResult]`.
- Trước mỗi check: `policy.guard(PolicyAction.SHELL)`; PolicyDenied propagate ngay.
- `timeout_s` được inject qua constructor; TimeoutError propagate; spawn failure
  propagate; KHÔNG bao giờ chế `CheckResult` giả khi lỗi.
- Tuần tự nghiêm, giữ thứ tự input; stdout/stderr gom độc lập, giữ thứ tự dòng.
- Giữ 200 dòng cuối (`_TAIL_LINES`) cho mỗi tail.
- `passed == (exit_code == 0)`; không có exit event → DomainError.
- `required` bị bỏ qua hoàn toàn; `duration_s` dùng `time.perf_counter()`.

`core` → domain (`CheckSpec`/`CheckResult`, `PolicyAction`, `DomainError`) +
`ports` (`ProcessRunner`) + core `PolicyEngine` + stdlib.
"""

import time
from pathlib import Path

from ..domain.enums import PolicyAction
from ..domain.errors import DomainError
from ..domain.models import CheckResult, CheckSpec
from ..ports import ProcessRunner
from .policy_engine import PolicyEngine

_TAIL_LINES = 200


class ShellCheckRunner:
    """Chạy các `CheckSpec` tuần tự qua ProcessRunner; gate SHELL qua PolicyEngine."""

    def __init__(
        self,
        runner: ProcessRunner,
        policy: PolicyEngine,
        *,
        timeout_s: float | None = 900.0,
    ) -> None:
        self._runner = runner
        self._policy = policy
        if timeout_s is not None and timeout_s <= 0:
            raise ValueError("check timeout must be positive or None")
        self._timeout_s = timeout_s

    async def run_all(
        self, checks: list[CheckSpec], *, cwd: Path
    ) -> list[CheckResult]:
        """Chạy từng check theo thứ tự; trả list `CheckResult` cùng thứ tự input."""
        results: list[CheckResult] = []
        for spec in checks:
            results.append(await self._run_one(spec, cwd=cwd))
        return results

    async def _run_one(self, spec: CheckSpec, *, cwd: Path) -> CheckResult:
        # Gate side-effect trước khi chạy (PolicyDenied propagate ngay).
        self._policy.guard(PolicyAction.SHELL)

        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        exit_code: int | None = None

        start = time.perf_counter()
        # Spawn failure / TimeoutError propagate ra ngoài (KHÔNG chế CheckResult).
        async for event in self._runner.spawn(
            spec.command, cwd=cwd, env=None, stdin=None, timeout_s=self._timeout_s
        ):
            if event.kind == "stdout":
                if event.line is not None:
                    stdout_lines.append(event.line)
            elif event.kind == "stderr":
                if event.line is not None:
                    stderr_lines.append(event.line)
            elif event.kind == "exit":
                exit_code = event.exit_code
        duration_s = time.perf_counter() - start

        if exit_code is None:
            raise DomainError("Process exited without exit event")

        return CheckResult(
            name=spec.name,
            command=spec.command,
            exit_code=exit_code,
            passed=exit_code == 0,
            stdout_tail="\n".join(stdout_lines[-_TAIL_LINES:]),
            stderr_tail="\n".join(stderr_lines[-_TAIL_LINES:]),
            duration_s=duration_s,
        )
