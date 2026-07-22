"""Smoke tests cho `agent-loop init` (P1-008) — dùng tmp_path."""

from pathlib import Path

from typer.testing import CliRunner

from agent_loop.cli import app
from agent_loop.core.config import AppConfig, ConfigLoader

runner = CliRunner()


def test_init_creates_scaffold_and_loads(tmp_path: Path) -> None:
    """AC1 + AC4: scaffold đầy đủ + ConfigLoader đọc lại thành công."""
    result = runner.invoke(app, ["init", str(tmp_path)])
    assert result.exit_code == 0, result.output

    runtime = tmp_path / ".agent-loop"
    assert (runtime / "config.yaml").is_file()
    assert (runtime / "workflow.yaml").is_file()
    assert (runtime / "policy.yaml").is_file()
    assert (runtime / "logs").is_dir()
    assert (runtime / "sessions").is_dir()
    assert (tmp_path / "prompts" / "planner.md").is_file()

    assert ConfigLoader().load(tmp_path) == AppConfig()


def test_init_idempotent_no_overwrite(tmp_path: Path) -> None:
    """AC2: gọi lần hai không ghi đè file người dùng đã sửa; cảnh báo + exit 0."""
    assert runner.invoke(app, ["init", str(tmp_path)]).exit_code == 0
    cfg = tmp_path / ".agent-loop" / "config.yaml"
    cfg.write_text("# user edit\n", encoding="utf-8")

    result = runner.invoke(app, ["init", str(tmp_path)])
    assert result.exit_code == 0
    assert "đã tồn tại" in result.output
    assert cfg.read_text(encoding="utf-8") == "# user edit\n"


def test_init_force_overwrites(tmp_path: Path) -> None:
    """AC3: --force ghi đè về template mặc định."""
    assert runner.invoke(app, ["init", str(tmp_path)]).exit_code == 0
    cfg = tmp_path / ".agent-loop" / "config.yaml"
    cfg.write_text("# user edit\n", encoding="utf-8")

    result = runner.invoke(app, ["init", str(tmp_path), "--force"])
    assert result.exit_code == 0
    assert ConfigLoader().load(tmp_path) == AppConfig()
