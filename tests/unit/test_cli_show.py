"""Tests cho `agent-loop show` — Typer CliRunner.

`show` là cửa sổ đọc-đĩa bù cho TUI: `ViewModel` (P9-002 ruling 6) giữ
`review_issues`/`checks`/`context` trung tính vĩnh viễn và không có field plan,
nên nội dung session chỉ xem được từ `session.json`.

Phủ:
- session tường minh / mặc định (session `updated_at` mới nhất) → exit 0.
- render plan, checks (PASS/FAIL + đuôi log của check hỏng), review comment,
  instruction đang chờ, gợi ý phím khi WAITING_FOR_USER.
- session rỗng (chưa plan/checks/review) → in nhãn "(chưa có)"/"(chưa chạy)".
- `--events N` in đúng N event cuối; mặc định không in event.
- lỗi: dự án chưa init, dự án chưa có session nào, `--session` không tồn tại.
- load-only: snapshot trên đĩa KHÔNG đổi sau khi chạy (kể cả khi event log có
  STATE_CHANGED mới hơn — `show` in snapshot, không reconcile như `resume`).
- CLI help liệt kê `show`.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from typer.testing import CliRunner

from agent_loop.cli import app
from agent_loop.core.config import AppConfig
from agent_loop.core.session_service import SessionService
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import AgentName, EventType, ReviewVerdict, State
from agent_loop.domain.events import make_event
from agent_loop.domain.models import (
    CheckResult,
    Instruction,
    Plan,
    Review,
    ReviewComment,
    Session,
    Task,
)
from agent_loop.infra.persistence.file_state_repo import FileStateRepository
from agent_loop.infra.persistence.jsonl_event_store import JsonlEventStore

runner = CliRunner()


def _init_project(project_dir: Path) -> None:
    """Seed `.agent-loop/config.yaml` để qua preflight "đã init" (P11)."""
    runtime = project_dir / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "config.yaml").write_text("# seeded by tests\n", encoding="utf-8")


def _repo(project_dir: Path) -> FileStateRepository:
    return FileStateRepository(WorkspaceManager(root=project_dir / ".agent-loop"))


async def _create(project_dir: Path, *, goal: str = "g") -> Session:
    _init_project(project_dir)
    workspace = WorkspaceManager(root=project_dir / ".agent-loop")
    service = SessionService(workspace, FileStateRepository(workspace))
    return await service.create(goal, project_dir, AppConfig())


def _plan() -> Plan:
    return Plan(
        summary="Tóm tắt kế hoạch",
        tasks=[Task(id="t1", title="Việc một", detail="Chi tiết việc một")],
    )


def _checks() -> list[CheckResult]:
    return [
        CheckResult(
            name="format",
            command=["make", "format"],
            exit_code=0,
            passed=True,
            stdout_tail="",
            stderr_tail="",
            duration_s=1.5,
        ),
        CheckResult(
            name="analyze",
            command=["make", "analyze"],
            exit_code=1,
            passed=False,
            stdout_tail="",
            stderr_tail="dòng bỏ qua\n\nlỗi cuối cùng",
            duration_s=42.0,
        ),
    ]


def _review() -> Review:
    return Review(
        id="r1",
        iteration=0,
        reviewer=AgentName.CODEX,
        verdict=ReviewVerdict.CHANGES_REQUESTED,
        comments=[
            ReviewComment(file="lib/a.dart", line=12, body="thiếu test", severity="block")
        ],
        created_at=datetime.now(UTC),
    )


async def _seed_full(project_dir: Path) -> Session:
    """Session đã có plan + checks + review + instruction, state WAITING_FOR_USER."""
    session = await _create(project_dir, goal="mục tiêu")
    session.plan = _plan()
    session.last_checks = _checks()
    session.reviews = [_review()]
    session.pending_instructions = [
        Instruction(id="i1", text="nhớ giữ style cũ", created_at=datetime.now(UTC))
    ]
    session.state = State.WAITING_FOR_USER
    await _repo(project_dir).save(session)
    return session


def test_show_renders_plan_checks_and_review(tmp_path: Path) -> None:
    session = asyncio.run(_seed_full(tmp_path))
    result = runner.invoke(app, ["show", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert f"Session: {session.id}" in result.output
    assert "State:   waiting_for_user" in result.output
    assert "Goal:    mục tiêu" in result.output
    assert "Plan (1 task, by codex):" in result.output
    assert "Tóm tắt kế hoạch" in result.output
    assert "- [t1] Việc một" in result.output
    assert "Chi tiết việc một" in result.output


def test_show_marks_failed_check_and_keeps_log_tail(tmp_path: Path) -> None:
    asyncio.run(_seed_full(tmp_path))
    result = runner.invoke(app, ["show", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "PASS  format" in result.output
    assert "FAIL  analyze" in result.output
    # Đuôi log chỉ hiện cho check hỏng, và dòng trắng bị loại.
    assert "lỗi cuối cùng" in result.output


def test_show_renders_review_comment_and_pending_instruction(tmp_path: Path) -> None:
    asyncio.run(_seed_full(tmp_path))
    result = runner.invoke(app, ["show", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "verdict=changes_requested, 1 comment" in result.output
    assert "[block] lib/a.dart:12 thiếu test" in result.output
    assert "nhớ giữ style cũ" in result.output


def test_show_hints_keys_only_when_waiting_for_user(tmp_path: Path) -> None:
    session = asyncio.run(_seed_full(tmp_path))
    waiting = runner.invoke(app, ["show", str(tmp_path)])
    assert "^p approve" in waiting.output

    session.state = State.DONE
    asyncio.run(_repo(tmp_path).save(session))
    done = runner.invoke(app, ["show", str(tmp_path)])
    assert done.exit_code == 0, done.output
    assert "^p approve" not in done.output


def test_show_empty_session_uses_neutral_labels(tmp_path: Path) -> None:
    asyncio.run(_create(tmp_path))
    result = runner.invoke(app, ["show", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "Plan: (chưa có)" in result.output
    assert "Checks: (chưa chạy)" in result.output
    assert "Review: (chưa có)" in result.output


def test_show_defaults_to_latest_updated_session(tmp_path: Path) -> None:
    older = asyncio.run(_create(tmp_path, goal="cũ"))
    newer = asyncio.run(_create(tmp_path, goal="mới"))
    # `updated_at` là tiêu chí chọn — đặt tường minh để test không phụ thuộc đồng hồ.
    older.updated_at = datetime.now(UTC) - timedelta(hours=1)
    newer.updated_at = datetime.now(UTC)
    asyncio.run(_repo(tmp_path).save(older))
    asyncio.run(_repo(tmp_path).save(newer))

    result = runner.invoke(app, ["show", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert f"Session: {newer.id}" in result.output


def test_show_explicit_session_option(tmp_path: Path) -> None:
    older = asyncio.run(_create(tmp_path, goal="cũ"))
    asyncio.run(_create(tmp_path, goal="mới"))
    result = runner.invoke(app, ["show", str(tmp_path), "--session", older.id])
    assert result.exit_code == 0, result.output
    assert f"Session: {older.id}" in result.output
    assert "Goal:    cũ" in result.output


def test_show_defaults_project_dir_to_cwd(tmp_path: Path, monkeypatch) -> None:
    session = asyncio.run(_create(tmp_path))
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["show"])
    assert result.exit_code == 0, result.output
    assert f"Session: {session.id}" in result.output


def test_show_events_option_prints_tail(tmp_path: Path) -> None:
    session = asyncio.run(_create(tmp_path))
    workspace = WorkspaceManager(root=tmp_path / ".agent-loop")
    store = JsonlEventStore(workspace)
    for seq, event_type in enumerate(
        (
            EventType.GOAL_SUBMITTED,
            EventType.PLAN_PRODUCED,
            EventType.USER_INPUT_REQUESTED,
        ),
        start=1,
    ):
        asyncio.run(
            store.append(
                make_event(
                    seq=seq,
                    session_id=session.id,
                    type=event_type,
                    timestamp=datetime.now(UTC),
                )
            )
        )

    result = runner.invoke(app, ["show", str(tmp_path), "--events", "2"])
    assert result.exit_code == 0, result.output
    assert "Event (2 dòng cuối)" in result.output
    assert "plan_produced" in result.output
    assert "user_input_requested" in result.output
    assert "goal_submitted" not in result.output


def test_show_without_events_option_prints_no_event_section(tmp_path: Path) -> None:
    asyncio.run(_create(tmp_path))
    result = runner.invoke(app, ["show", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "dòng cuối" not in result.output


def test_show_uninitialized_project_exit_one(tmp_path: Path) -> None:
    result = runner.invoke(app, ["show", str(tmp_path)])
    assert result.exit_code == 1
    assert "Chưa khởi tạo agent-loop" in result.output


def test_show_without_any_session_exit_one(tmp_path: Path) -> None:
    _init_project(tmp_path)
    result = runner.invoke(app, ["show", str(tmp_path)])
    assert result.exit_code == 1
    assert "Chưa có session nào" in result.output


def test_show_unknown_session_exit_one(tmp_path: Path) -> None:
    asyncio.run(_create(tmp_path))
    result = runner.invoke(app, ["show", str(tmp_path), "--session", "nope"])
    assert result.exit_code == 1
    assert "Session not found: nope" in result.output


def test_show_is_load_only(tmp_path: Path) -> None:
    """Không lưu Session và không reconcile state từ event log (khác `resume`)."""
    session = asyncio.run(_create(tmp_path))
    workspace = WorkspaceManager(root=tmp_path / ".agent-loop")
    asyncio.run(
        JsonlEventStore(workspace).append(
            make_event(
                seq=1,
                session_id=session.id,
                type=EventType.STATE_CHANGED,
                timestamp=datetime.now(UTC),
                payload={"src": "idle", "dst": "planning"},
            )
        )
    )
    snapshot_before = workspace.state_path(session.id).read_text(encoding="utf-8")

    result = runner.invoke(app, ["show", str(tmp_path)])
    assert result.exit_code == 0, result.output
    # In snapshot (idle), KHÔNG fold event log thành planning.
    assert "State:   idle" in result.output
    assert workspace.state_path(session.id).read_text(encoding="utf-8") == snapshot_before


def test_help_lists_show_command() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "show" in result.output

def test_show_invalid_policy_has_no_traceback(tmp_path: Path) -> None:
    _init_project(tmp_path)
    (tmp_path / ".agent-loop" / "policy.yaml").write_text(
        "unknown_field: true\n", encoding="utf-8"
    )
    result = runner.invoke(app, ["show", str(tmp_path)])
    assert result.exit_code == 1
    assert "Không thể nạp cấu hình runtime" in result.output
    assert "Traceback" not in result.output
