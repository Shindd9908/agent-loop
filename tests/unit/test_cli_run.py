"""Launch TUI qua CLI (P11): `agent-loop` mặc định + `agent-loop run` — Typer CliRunner.

Phủ (approved test list):
- `run` mở TUI đúng project_dir (tường minh và mặc định = cwd).
- `run` phi tương tác → exit 1, thông điệp TTY rõ ràng, KHÔNG launch (không treo CI).
- `agent-loop` trần + TTY → mở TUI ở cwd.
- `agent-loop` trần, phi tương tác → in help, exit 0, KHÔNG launch.
- `--version` / `--help` vẫn hoạt động sau khi bỏ `no_args_is_help`.
- help liệt kê `run` cạnh `init`/`resume`.
- `_is_interactive()` đúng trên tổ hợp stdin/stdout và với stream lỗi.
- import `agent_loop.cli` KHÔNG kéo theo `agent_loop.main`/Textual (import trễ).

KHÔNG test nào được chạy Textual thật: `_launch` luôn bị monkeypatch.
"""

import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_loop import __version__
from agent_loop import cli as cli_module
from agent_loop.cli import app

runner = CliRunner()


def _init_project(project_dir: Path) -> None:
    runtime = project_dir / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text("# seeded by tests\n", encoding="utf-8")


@pytest.fixture
def launchable(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Dự án chạy được: có binary, tree sạch, có TTY; `_launch` bị chặn và ghi lại."""
    launched: list[Path] = []
    monkeypatch.setattr(cli_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cli_module.WorkspaceManager, "git_is_dirty", lambda self: False)
    monkeypatch.setattr(cli_module, "_is_interactive", lambda: True)
    monkeypatch.setattr(cli_module, "_launch", launched.append)
    return launched


# ── lệnh `run` tường minh ──────────────────────────────────────────────────
def test_run_launches_explicit_project_dir(tmp_path: Path, launchable: list[Path]) -> None:
    _init_project(tmp_path)
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert launchable == [tmp_path]


def test_run_defaults_project_dir_to_cwd(
    tmp_path: Path, launchable: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["run"])
    assert result.exit_code == 0, result.output
    assert launchable == [Path.cwd()]


def test_run_non_interactive_exits_one(
    tmp_path: Path, launchable: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_project(tmp_path)
    monkeypatch.setattr(cli_module, "_is_interactive", lambda: False)
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert "TTY" in result.output
    assert launchable == [], "run phi tương tác phải fail, tuyệt đối không treo trên launch"


# ── `agent-loop` trần (đường mặc định) ─────────────────────────────────────
def test_bare_invocation_launches_cwd_when_interactive(
    tmp_path: Path, launchable: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, [])
    assert result.exit_code == 0, result.output
    assert launchable == [Path.cwd()]


def test_bare_invocation_prints_help_when_non_interactive(
    tmp_path: Path, launchable: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli_module, "_is_interactive", lambda: False)
    result = runner.invoke(app, [])
    assert result.exit_code == 0, result.output
    assert "Usage" in result.output
    assert launchable == [], "phi tương tác phải in help, không mở TUI"


def test_bare_invocation_non_interactive_does_not_require_init(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nhánh help không chạy preflight: `agent-loop` trong thư mục bất kỳ vẫn in help."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli_module, "_is_interactive", lambda: False)
    result = runner.invoke(app, [])
    assert result.exit_code == 0, result.output
    assert "Usage" in result.output


# ── các lệnh phi tương tác vẫn nguyên vẹn ──────────────────────────────────
def test_version_still_works() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_help_lists_run_alongside_init_and_resume() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in ("run", "init", "resume"):
        assert command in result.output


def test_run_help_documents_project_dir() -> None:
    result = runner.invoke(app, ["run", "--help"])
    assert result.exit_code == 0
    assert "project_dir" in result.output.lower()


# ── `_is_interactive()` ────────────────────────────────────────────────────
class _Stream:
    def __init__(self, tty: bool) -> None:
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class _ClosedStream:
    def isatty(self) -> bool:
        raise ValueError("I/O operation on closed file")


@pytest.mark.parametrize(
    ("stdin_tty", "stdout_tty", "expected"),
    [(True, True, True), (True, False, False), (False, True, False), (False, False, False)],
)
def test_is_interactive_requires_both_streams(
    monkeypatch: pytest.MonkeyPatch, stdin_tty: bool, stdout_tty: bool, expected: bool
) -> None:
    monkeypatch.setattr(sys, "stdin", _Stream(stdin_tty))
    monkeypatch.setattr(sys, "stdout", _Stream(stdout_tty))
    assert cli_module._is_interactive() is expected


def test_is_interactive_false_on_closed_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", _ClosedStream())
    monkeypatch.setattr(sys, "stdout", _Stream(True))
    assert cli_module._is_interactive() is False


def test_is_interactive_false_when_stream_lacks_isatty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", object())
    monkeypatch.setattr(sys, "stdout", _Stream(True))
    assert cli_module._is_interactive() is False


# ── import trễ ─────────────────────────────────────────────────────────────
def test_importing_cli_does_not_import_runtime_graph() -> None:
    """Import `agent_loop.cli` phải nhẹ: không `agent_loop.main`, `container`, hay Textual.

    `--version`/`--help`/`init` không cần graph runtime, nên cả `_launch` lẫn
    `resume` import trễ. Chạy trong subprocess vì các test khác trong cùng phiên
    đã import sẵn những module đó.
    """
    code = (
        "import sys; import agent_loop.cli; "
        "print([m for m in ('agent_loop.main', 'agent_loop.container', 'textual') "
        "if m in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "[]", f"import thừa khi nạp cli: {result.stdout}"


def test_resume_still_works_after_lazy_container_import(tmp_path: Path) -> None:
    """Import trễ không được làm hỏng `resume`: vẫn tới được lỗi nghiệp vụ thật."""
    _init_project(tmp_path)
    result = runner.invoke(app, ["resume", "nope", str(tmp_path)])
    assert result.exit_code == 1
    assert "Session not found: nope" in result.output
