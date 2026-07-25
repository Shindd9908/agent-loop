"""Entry-point tests cho `main()` (P10-001).

Phủ (approved test list):
- startup thành công: load config → container → app → run (run bị stub).
- app được tạo ĐÚNG MỘT LẦN; container tạo đúng một lần.
- config được load từ `project_dir` (mặc định cwd).
- app dùng chung `event_bus` của container.
- main KHÔNG parse CLI, KHÔNG tạo Session, KHÔNG chạy Orchestrator.
- không forbidden import.
"""

import ast
import inspect
from pathlib import Path
from typing import Any

from agent_loop import main as main_module
from agent_loop.container import Container
from agent_loop.core.config import AppConfig
from agent_loop.main import build_app, build_container, load_config, main
from agent_loop.presentation.tui.app import AgentLoopApp

_CONFIG_YAML = """\
limits:
  max_review_iterations: 9
"""


def _project(tmp_path: Path) -> Path:
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text(_CONFIG_YAML, encoding="utf-8")
    return tmp_path


def _patch_run(monkeypatch) -> list[AgentLoopApp]:
    """Thay `AgentLoopApp.run` (không dựng terminal thật); trả list app đã `run()`."""
    calls: list[AgentLoopApp] = []

    def run(self: AgentLoopApp, *args: Any, **kwargs: Any) -> None:
        calls.append(self)

    monkeypatch.setattr(AgentLoopApp, "run", run)
    return calls


def _patch_build_container(monkeypatch) -> list[tuple[AppConfig, Path, Container]]:
    """Bọc `main.build_container` để đếm/ghi lại tham số; giữ hành vi thật."""
    seen: list[tuple[AppConfig, Path, Container]] = []
    original = main_module.build_container

    def capturing(config: AppConfig, project_dir: Path) -> Container:
        container = original(config, project_dir)
        seen.append((config, project_dir, container))
        return container

    monkeypatch.setattr(main_module, "build_container", capturing)
    return seen


# ── từng bước ──────────────────────────────────────────────────────────────
def test_load_config_reads_project_config(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path))
    assert config.limits.max_review_iterations == 9


def test_load_config_defaults_when_missing(tmp_path: Path) -> None:
    assert load_config(tmp_path) == AppConfig()


def test_build_container_returns_container(tmp_path: Path) -> None:
    container = build_container(AppConfig(), tmp_path)
    assert isinstance(container, Container)
    assert container.project_dir == tmp_path


def test_build_app_returns_app_sharing_bus(tmp_path: Path) -> None:
    container = build_container(AppConfig(), tmp_path)
    app = build_app(container)
    assert isinstance(app, AgentLoopApp)
    assert app.event_bus is container.event_bus


# ── main() ─────────────────────────────────────────────────────────────────
def test_main_runs_app(tmp_path: Path, monkeypatch) -> None:
    calls = _patch_run(monkeypatch)
    main(_project(tmp_path))
    assert len(calls) == 1


def test_main_creates_app_exactly_once(tmp_path: Path, monkeypatch) -> None:
    calls = _patch_run(monkeypatch)
    created: list[AgentLoopApp] = []
    original = main_module.build_app

    def counting_build_app(container: Container) -> AgentLoopApp:
        app = original(container)
        created.append(app)
        return app

    monkeypatch.setattr(main_module, "build_app", counting_build_app)
    main(_project(tmp_path))
    assert len(created) == 1
    assert calls == created


def test_main_creates_container_exactly_once(tmp_path: Path, monkeypatch) -> None:
    _patch_run(monkeypatch)
    seen = _patch_build_container(monkeypatch)
    main(_project(tmp_path))
    assert len(seen) == 1


def test_main_defaults_project_dir_to_cwd(tmp_path: Path, monkeypatch) -> None:
    _patch_run(monkeypatch)
    seen = _patch_build_container(monkeypatch)
    monkeypatch.chdir(_project(tmp_path))
    main()
    assert [project_dir for _, project_dir, _ in seen] == [Path.cwd()]


def test_main_uses_config_from_project_dir(tmp_path: Path, monkeypatch) -> None:
    _patch_run(monkeypatch)
    seen = _patch_build_container(monkeypatch)
    main(_project(tmp_path))
    assert seen[0][0].limits.max_review_iterations == 9


def test_main_app_shares_container_bus(tmp_path: Path, monkeypatch) -> None:
    calls = _patch_run(monkeypatch)
    seen = _patch_build_container(monkeypatch)
    main(_project(tmp_path))
    assert calls[0].event_bus is seen[0][2].event_bus


def test_main_does_not_create_session_dir(tmp_path: Path, monkeypatch) -> None:
    """Không tạo Session, không chạy Orchestrator → không có `sessions/`."""
    _patch_run(monkeypatch)
    project = _project(tmp_path)
    main(project)
    assert not (project / ".agent-loop" / "sessions").exists()


# ── boundaries ─────────────────────────────────────────────────────────────
def _imported_modules() -> set[str]:
    tree = ast.parse(inspect.getsource(main_module))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_main_does_not_parse_cli() -> None:
    segments = {seg for module in _imported_modules() for seg in module.split(".")}
    for bad in ("typer", "click", "argparse", "sys", "cli"):
        assert bad not in segments, f"forbidden import present: {bad}"


def test_main_does_not_import_orchestrator_or_session_service() -> None:
    segments = {seg for module in _imported_modules() for seg in module.split(".")}
    for bad in ("orchestrator", "session_service", "asyncio"):
        assert bad not in segments, f"forbidden import present: {bad}"


def test_main_entry_point_stays_sync() -> None:
    """`main()` + mọi callback là sync; coroutine chỉ là body của task runner.

    P10-002 thêm `_run` (goal); P10-003 thêm các action WAITING_FOR_USER. Mọi
    coroutine đều private (`_`-prefix) và chỉ chạy qua `run_worker` — không có
    entry point async nào lộ ra ngoài.
    """
    tree = ast.parse(inspect.getsource(main_module))
    async_names = {
        node.name for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)
    }
    assert async_names == {
        "_run",
        "_approve",
        "_continue",
        "_resume",
        "_abort",
        "_inject",
    }, f"unexpected coroutines in main.py: {async_names}"
    assert all(name.startswith("_") for name in async_names)


def test_main_has_no_background_work() -> None:
    tree = ast.parse(inspect.getsource(main_module))
    called: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                called.add(func.id)
            elif isinstance(func, ast.Attribute):
                called.add(func.attr)
    for bad in ("gather", "create_task", "sleep"):
        assert bad not in called, f"forbidden call present: {bad}"
