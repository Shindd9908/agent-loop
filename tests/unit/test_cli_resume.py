"""Smoke + wiring tests cho `agent-loop resume <id>` (P8-004) — Typer CliRunner.

Phủ (approved test list):
- resume session tồn tại → exit 0; output chứa id + state đúng định dạng.
- project_dir mặc định = cwd; project_dir tường minh cũng chạy.
- session thiếu → exit 1 + thông điệp tất định; history lệch (dup seq) → exit 1 + "drift".
- STATE_CHANGED reconcile phản ánh vào state in ra.
- SessionService nhận EventStore + ContextManager (qua build_resume_service).
- command KHÔNG gọi Orchestrator, KHÔNG lưu Session.
- không import/gọi prompt/agent/check.
- CLI help liệt kê lệnh resume.

P11: `resume` có preflight "dự án đã init" (chỉ kiểm tra config tồn tại), nên mọi
test dựng session trực tiếp qua SessionService phải seed `.agent-loop/config.yaml`.
`_create_session` lo việc đó để thân test giữ nguyên ý định ban đầu.
"""

import ast
import inspect
from datetime import UTC, datetime
from pathlib import Path

from typer.testing import CliRunner

from agent_loop import cli as cli_module
from agent_loop.cli import app
from agent_loop.container import build_resume_service
from agent_loop.core.config import AppConfig
from agent_loop.core.session_service import SessionService
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import EventType, State
from agent_loop.domain.events import Event, make_event
from agent_loop.infra.persistence.file_state_repo import FileStateRepository
from agent_loop.infra.persistence.jsonl_event_store import JsonlEventStore

runner = CliRunner()


def _init_project(project_dir: Path) -> None:
    """Seed `.agent-loop/config.yaml` để qua preflight "đã init" của `resume` (P11).

    File rỗng là hợp lệ: `ConfigLoader` trả `AppConfig()` mặc định khi YAML rỗng,
    nên seed này không thay đổi cấu hình mà test đang giả định.
    """
    runtime = project_dir / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text("# seeded by tests\n", encoding="utf-8")


async def _create_session(project_dir: Path, *, goal: str = "g") -> str:
    """Tạo một session (IDLE) dưới project_dir/.agent-loop; trả session_id."""
    _init_project(project_dir)
    ws = WorkspaceManager(root=project_dir / ".agent-loop")
    svc = SessionService(ws, FileStateRepository(ws))
    session = await svc.create(goal, project_dir, AppConfig())
    return session.id


async def _seed(project_dir: Path, *events: Event) -> None:
    ws = WorkspaceManager(root=project_dir / ".agent-loop")
    store = JsonlEventStore(ws)
    for event in events:
        await store.append(event)


def _event(session_id: str, seq: int, event_type: EventType, **payload: object) -> Event:
    return make_event(
        seq=seq,
        session_id=session_id,
        type=event_type,
        timestamp=datetime.now(UTC),
        payload=payload or None,
    )


def test_resume_existing_session_exit_zero(tmp_path: Path) -> None:
    import asyncio

    session_id = asyncio.run(_create_session(tmp_path))
    result = runner.invoke(app, ["resume", session_id, str(tmp_path)])
    assert result.exit_code == 0, result.output


def test_resume_success_output_contains_id_and_state(tmp_path: Path) -> None:
    import asyncio

    session_id = asyncio.run(_create_session(tmp_path))
    result = runner.invoke(app, ["resume", session_id, str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert f"Session: {session_id}" in result.output
    assert f"State: {State.IDLE.value}" in result.output


def test_resume_explicit_project_dir(tmp_path: Path) -> None:
    import asyncio

    session_id = asyncio.run(_create_session(tmp_path))
    result = runner.invoke(app, ["resume", session_id, str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert session_id in result.output


def test_resume_defaults_project_dir_to_cwd(tmp_path: Path, monkeypatch) -> None:
    import asyncio

    session_id = asyncio.run(_create_session(tmp_path))
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["resume", session_id])
    assert result.exit_code == 0, result.output
    assert f"Session: {session_id}" in result.output


def test_resume_missing_session_exit_one(tmp_path: Path) -> None:
    # Dự án đã init nhưng không có session: phải là lỗi "not found", KHÔNG phải
    # lỗi preflight — đó là điều phân biệt hai nhánh.
    _init_project(tmp_path)
    result = runner.invoke(app, ["resume", "nope", str(tmp_path)])
    assert result.exit_code == 1
    assert "Session not found: nope" in result.output


def test_resume_drift_exit_one(tmp_path: Path) -> None:
    import asyncio

    session_id = asyncio.run(_create_session(tmp_path))
    # Duplicate seq → ContextManager.verify() returns False → drift DomainError.
    asyncio.run(
        _seed(
            tmp_path,
            _event(session_id, 1, EventType.STATE_CHANGED, src="idle", dst="planning"),
            _event(session_id, 1, EventType.STATE_CHANGED, src="planning", dst="checking"),
        )
    )
    result = runner.invoke(app, ["resume", session_id, str(tmp_path)])
    assert result.exit_code == 1
    assert "drift" in result.output


def test_resume_reflects_state_changed(tmp_path: Path) -> None:
    import asyncio

    session_id = asyncio.run(_create_session(tmp_path))
    asyncio.run(
        _seed(
            tmp_path,
            _event(session_id, 1, EventType.STATE_CHANGED, src="idle", dst="planning"),
            _event(session_id, 2, EventType.STATE_CHANGED, src="planning", dst="implementing"),
        )
    )
    result = runner.invoke(app, ["resume", session_id, str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert f"State: {State.IMPLEMENTING.value}" in result.output


def test_build_resume_service_wires_dependencies(tmp_path: Path) -> None:
    service = build_resume_service(AppConfig(), tmp_path, "sid")
    assert isinstance(service, SessionService)
    # SessionService nhận EventStore + ContextManager (nếu thiếu, resume raise).
    assert service._event_store is not None
    assert service._context_manager is not None


def test_resume_does_not_save_session(tmp_path: Path) -> None:
    import asyncio

    session_id = asyncio.run(_create_session(tmp_path))
    asyncio.run(
        _seed(
            tmp_path,
            _event(session_id, 1, EventType.STATE_CHANGED, src="idle", dst="planning"),
        )
    )
    result = runner.invoke(app, ["resume", session_id, str(tmp_path)])
    assert result.exit_code == 0, result.output
    # R8: on-disk snapshot must still reflect IDLE (resume never persists).
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    svc = SessionService(ws, FileStateRepository(ws))
    reloaded = asyncio.run(svc.load(session_id))
    assert reloaded.state is State.IDLE


def test_cli_does_not_reference_orchestrator_or_agents() -> None:
    """cli.py không import Orchestrator/adapter/prompt/check (load-only guarantee)."""
    src = inspect.getsource(cli_module)
    tree = ast.parse(src)
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            seen.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            seen.add(node.module)
    joined = " ".join(seen)
    for bad in ("orchestrator", "agent_adapter", "prompt_manager", "check_runner"):
        assert bad not in joined, f"cli.py must not import: {bad}"


def test_help_lists_resume_command() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "resume" in result.output
