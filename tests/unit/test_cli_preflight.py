"""Preflight tại ranh giới CLI (P11) — Typer CliRunner.

Phủ (approved test list):
- dự án chưa init: `run` và `resume` fail sớm, exit 1, kèm hướng dẫn `agent-loop init`.
- thiếu agent binary được cấu hình: `run` exit 1, nêu đích danh binary thiếu.
- đủ binary: không phát sinh lỗi binary.
- working tree dirty: CẢNH BÁO nhưng KHÔNG chặn và KHÔNG mutate gì.
- tree sạch / không phải git repo: im lặng.
- `resume` KHÔNG kiểm tra binary, KHÔNG cảnh báo dirty (load-only).
- THỨ TỰ preflight đứng trước chốt TTY — hợp đồng với CI smoke (không TTY):
  lỗi phải là nguyên nhân thật ("chưa init" / "thiếu binary"), không phải lỗi TTY.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_loop import cli as cli_module
from agent_loop.cli import app

runner = CliRunner()


def _init_project(project_dir: Path) -> None:
    """Seed `.agent-loop/config.yaml` (rỗng → AppConfig mặc định)."""
    runtime = project_dir / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text("# seeded by tests\n", encoding="utf-8")


def _digest(root: Path) -> list[tuple[str, bytes]]:
    """Snapshot nội dung cây thư mục để chứng minh preflight không mutate."""
    return sorted(
        (str(path.relative_to(root)), path.read_bytes())
        for path in root.rglob("*")
        if path.is_file()
    )


@pytest.fixture
def all_binaries_present(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mọi executable đều coi như có trên PATH."""
    monkeypatch.setattr(cli_module.shutil, "which", lambda name: f"/usr/bin/{name}")


@pytest.fixture
def clean_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_module.WorkspaceManager, "git_is_dirty", lambda self: False)


@pytest.fixture
def interactive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_module, "_is_interactive", lambda: True)


@pytest.fixture
def no_launch(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Chặn `_launch`; trả list ghi lại target đã được yêu cầu mở."""
    launched: list[Path] = []
    monkeypatch.setattr(cli_module, "_launch", launched.append)
    return launched


# ── dự án chưa init ────────────────────────────────────────────────────────
def test_run_uninitialized_exits_one_with_remediation(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert "Chưa khởi tạo agent-loop" in result.output
    assert "agent-loop init" in result.output


def test_resume_uninitialized_exits_one_with_remediation(tmp_path: Path) -> None:
    result = runner.invoke(app, ["resume", "sid", str(tmp_path)])
    assert result.exit_code == 1
    assert "Chưa khởi tạo agent-loop" in result.output
    assert "agent-loop init" in result.output


def test_run_uninitialized_never_launches(tmp_path: Path, no_launch: list[Path]) -> None:
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert no_launch == []


def test_uninitialized_check_does_not_create_anything(tmp_path: Path) -> None:
    runner.invoke(app, ["run", str(tmp_path)])
    assert list(tmp_path.iterdir()) == []


# ── agent binary ───────────────────────────────────────────────────────────
def test_run_missing_agent_binary_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_launch: list[Path]
) -> None:
    _init_project(tmp_path)
    monkeypatch.setattr(cli_module.shutil, "which", lambda name: None)
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert "Thiếu agent binary" in result.output
    assert no_launch == []


def test_missing_binary_message_names_each_missing_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_project(tmp_path)
    monkeypatch.setattr(cli_module.shutil, "which", lambda name: None)
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert "codex" in result.output
    assert "claude" in result.output


def test_partial_binary_reports_only_the_missing_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_project(tmp_path)
    monkeypatch.setattr(
        cli_module.shutil, "which", lambda name: None if name == "claude" else f"/usr/bin/{name}"
    )
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert "claude" in result.output
    assert "- codex" not in result.output


def test_run_with_all_binaries_present_passes_binary_check(
    tmp_path: Path,
    all_binaries_present: None,
    clean_tree: None,
    interactive: None,
    no_launch: list[Path],
) -> None:
    _init_project(tmp_path)
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "Thiếu agent binary" not in result.output
    assert no_launch == [tmp_path]


def test_empty_command_is_a_config_error_not_a_binary_error(
    tmp_path: Path, all_binaries_present: None, no_launch: list[Path]
) -> None:
    """`command: []` phải chết ở preflight với lỗi CẤU HÌNH, không lọt xuống spawn."""
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text("agents:\n  codex:\n    command: []\n", encoding="utf-8")
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert "Cấu hình agent không hợp lệ" in result.output
    assert "agents.codex.command" in result.output
    assert "Thiếu agent binary" not in result.output, "command rỗng không phải lỗi môi trường"
    assert no_launch == []


def test_empty_command_reports_only_the_offending_agent(
    tmp_path: Path, all_binaries_present: None, no_launch: list[Path]
) -> None:
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text("agents:\n  claude:\n    command: []\n", encoding="utf-8")
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert "agents.claude.command" in result.output
    assert "agents.codex.command" not in result.output


# ── config hỏng ────────────────────────────────────────────────────────────
def test_malformed_yaml_is_a_clean_cli_error(tmp_path: Path, no_launch: list[Path]) -> None:
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text("agents: [unclosed\n", encoding="utf-8")
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert "Cấu hình không hợp lệ" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    assert no_launch == []


def test_non_mapping_yaml_is_a_clean_cli_error(tmp_path: Path, no_launch: list[Path]) -> None:
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text("- not\n- a mapping\n", encoding="utf-8")
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert "Cấu hình không hợp lệ" in result.output
    assert "Traceback" not in result.output


def test_schema_violation_is_a_clean_cli_error(tmp_path: Path, no_launch: list[Path]) -> None:
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text(
        "limits:\n  max_review_iterations: nope\n", encoding="utf-8"
    )
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert "Cấu hình không hợp lệ" in result.output
    assert "Traceback" not in result.output


def test_malformed_yaml_also_clean_for_resume(tmp_path: Path) -> None:
    """`resume` dùng chung `_load_config` nên cũng không được trả traceback."""
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text("agents: [unclosed\n", encoding="utf-8")
    result = runner.invoke(app, ["resume", "sid", str(tmp_path)])
    assert result.exit_code == 1
    assert "Cấu hình không hợp lệ" in result.output
    assert "Traceback" not in result.output


def test_config_error_message_stays_concise(tmp_path: Path, no_launch: list[Path]) -> None:
    """Chi tiết lỗi bị cắt còn tối đa 3 dòng để thông điệp không thành bãi log."""
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text(
        "limits:\n  max_review_iterations: nope\n  max_check_retries: nope\n", encoding="utf-8"
    )
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert len(result.output.strip().splitlines()) <= 6


def test_resume_does_not_check_agent_binaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_project(tmp_path)
    monkeypatch.setattr(cli_module.shutil, "which", lambda name: None)
    result = runner.invoke(app, ["resume", "nope", str(tmp_path)])
    # Đi qua preflight, chết ở "không tìm thấy session" — đúng bản chất load-only.
    assert "Thiếu agent binary" not in result.output
    assert "Session not found: nope" in result.output


# ── cảnh báo dirty ─────────────────────────────────────────────────────────
def test_dirty_tree_warns_but_does_not_block(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    all_binaries_present: None,
    interactive: None,
    no_launch: list[Path],
) -> None:
    _init_project(tmp_path)
    monkeypatch.setattr(cli_module.WorkspaceManager, "git_is_dirty", lambda self: True)
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "Cảnh báo" in result.output
    assert no_launch == [tmp_path], "cảnh báo dirty KHÔNG được chặn launch"


def test_dirty_warning_does_not_mutate_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    all_binaries_present: None,
    interactive: None,
    no_launch: list[Path],
) -> None:
    _init_project(tmp_path)
    monkeypatch.setattr(cli_module.WorkspaceManager, "git_is_dirty", lambda self: True)
    before = _digest(tmp_path)
    runner.invoke(app, ["run", str(tmp_path)])
    assert _digest(tmp_path) == before


def test_clean_tree_emits_no_warning(
    tmp_path: Path,
    all_binaries_present: None,
    clean_tree: None,
    interactive: None,
    no_launch: list[Path],
) -> None:
    _init_project(tmp_path)
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert "Cảnh báo" not in result.output


def test_non_git_directory_is_silent(
    tmp_path: Path,
    all_binaries_present: None,
    interactive: None,
    no_launch: list[Path],
) -> None:
    """`git_is_dirty()` thật trả False ngoài git repo → không cảnh báo, không nổ."""
    _init_project(tmp_path)
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "Cảnh báo" not in result.output


def test_resume_does_not_warn_on_dirty_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_project(tmp_path)
    monkeypatch.setattr(cli_module.WorkspaceManager, "git_is_dirty", lambda self: True)
    result = runner.invoke(app, ["resume", "nope", str(tmp_path)])
    assert "Cảnh báo" not in result.output


# ── thứ tự: preflight TRƯỚC chốt TTY (hợp đồng CI smoke) ───────────────────
def test_uninitialized_beats_tty_error_when_non_interactive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_module, "_is_interactive", lambda: False)
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert "Chưa khởi tạo agent-loop" in result.output
    assert "TTY" not in result.output


def test_missing_binary_beats_tty_error_when_non_interactive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_project(tmp_path)
    monkeypatch.setattr(cli_module, "_is_interactive", lambda: False)
    monkeypatch.setattr(cli_module.shutil, "which", lambda name: None)
    result = runner.invoke(app, ["run", str(tmp_path)])
    assert result.exit_code == 1
    assert "Thiếu agent binary" in result.output
    assert "TTY" not in result.output
