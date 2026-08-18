"""Typer CLI cho agent-loop (entry point ``agent-loop`` / ``python -m agent_loop``).

P1-003: khung CLI + ``--version`` + lệnh ``init`` (stub).
P1-008: hoàn tất ``init`` — scaffold ``.agent-loop/`` + ``prompts/`` từ template đóng gói
(P1-007), idempotent (không ghi đè trừ ``--force``).
P11: launch TUI (``agent-loop`` mặc định khi có TTY, ``agent-loop run`` tường minh) +
preflight thân thiện tại ranh giới CLI — dự án chưa init, thiếu agent binary, working
tree dirty. Preflight KHÔNG mutate gì và KHÔNG dựng service/port mới (§ kiến trúc đóng
băng): chỉ đọc file config, PATH, và ``WorkspaceManager.git_is_dirty()``.
"""

import asyncio
import shutil
import sys
import textwrap
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml  # type: ignore[import-untyped]  # AN-7: add types-PyYAML in dev-deps to drop this

from agent_loop import __version__
from agent_loop.core.config import AppConfig, ConfigLoader
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import State
from agent_loop.domain.errors import DomainError
from agent_loop.domain.events import Event
from agent_loop.domain.models import CheckResult, Instruction, Plan, Review, Session
from agent_loop.ports import EventStore, StateRepository

app = typer.Typer(
    add_completion=False,
    # P11: KHÔNG dùng no_args_is_help — `agent-loop` trần phải mở TUI khi có TTY.
    # Nhánh không-TTY in help ngay trong `_root` (exit 0), nên hành vi phi tương
    # tác vẫn giữ nguyên như trước.
    no_args_is_help=False,
    help="agent-loop — Local-first AI Agent Orchestrator.",
)

_RUNTIME_DIR = ".agent-loop"
_PROMPTS_DIR = "prompts"
_CONFIG_FILES = ("config.yaml", "workflow.yaml", "policy.yaml")
_MAIN_CONFIG = _CONFIG_FILES[0]
# `show`: bề rộng wrap cho text tự do và số dòng log giữ lại cho check FAIL.
_WRAP_WIDTH = 88
_CHECK_TAIL_LINES = 3


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"agent-loop {__version__}")
        raise typer.Exit


def _is_interactive() -> bool:
    """True khi cả stdin và stdout là TTY — điều kiện tối thiểu để chạy Textual.

    Pipe/CI/redirect → False. Dùng ``sys.stdin``/``sys.stdout`` động (không cache)
    để test monkeypatch được, và bọc ``AttributeError``/``ValueError`` cho các
    stream giả lập thiếu ``isatty`` hoặc đã đóng.
    """
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def _fail(message: str) -> typer.Exit:
    """In `message` ra stderr và trả về Exit(1) để caller `raise`."""
    typer.echo(message, err=True)
    return typer.Exit(code=1)


def _require_initialized(target: Path) -> Path:
    """Chốt "dự án đã init" tại ranh giới CLI; trả path config nếu hợp lệ.

    ``ConfigLoader`` cố tình trả default an toàn khi thiếu file, nên không thể
    dựa vào nó để phát hiện dự án chưa init — phải kiểm tra sự tồn tại tường minh
    ở đây. KHÔNG sửa ``ConfigLoader``.
    """
    config_path = target / _RUNTIME_DIR / _MAIN_CONFIG
    if not config_path.is_file():
        raise _fail(
            f"Chưa khởi tạo agent-loop tại {target} (thiếu {_RUNTIME_DIR}/{_MAIN_CONFIG}).\n"
            f"Chạy trước: agent-loop init {target}"
        )
    return config_path


def _load_config(target: Path) -> AppConfig:
    """`ConfigLoader.load` nhưng lỗi cấu hình thành thông điệp CLI, không phải traceback.

    Bắt hẹp đúng quanh lời gọi load: YAML hỏng (``yaml.YAMLError``), không phải
    mapping hoặc validate trượt (``ValueError``, gồm cả ``pydantic.ValidationError``),
    file không đọc được (``OSError``). KHÔNG sửa ``ConfigLoader``.
    """
    try:
        return ConfigLoader().load(target)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        detail = "\n".join(f"  {line}" for line in str(exc).splitlines()[:3] if line.strip())
        raise _fail(
            f"Cấu hình không hợp lệ: {target / _RUNTIME_DIR / _MAIN_CONFIG}\n"
            f"{detail}\n"
            "Sửa file cấu hình (hoặc chạy `agent-loop init --force`) rồi thử lại."
        ) from exc



def _build_container_or_exit(config: AppConfig, target: Path) -> Any:
    """Build the runtime graph with a concise CLI-facing error boundary."""
    from agent_loop.container import build

    try:
        return build(config, target)
    except (DomainError, OSError, ValueError) as exc:
        detail = "\n".join(
            f"  {line}" for line in str(exc).splitlines()[:3] if line.strip()
        )
        raise _fail(
            f"Không thể nạp cấu hình runtime tại {target / _RUNTIME_DIR}:\n"
            f"{detail}\n"
            "Sửa config/workflow/policy rồi thử lại."
        ) from exc
def _require_agent_binaries(config: AppConfig) -> None:
    """Chốt "agent binary khai báo hợp lệ và có trên PATH".

    Hai lỗi tách bạch vì cách xử lý khác nhau: ``command`` rỗng là lỗi CẤU HÌNH
    (sửa file), binary vắng mặt là lỗi MÔI TRƯỜNG (cài CLI). Không chạy agent,
    không kiểm tra version/credential — đó là việc của runtime.
    """
    declared = (
        ("codex", config.agents.codex.command),
        ("claude", config.agents.claude.command),
    )
    empty = [name for name, command in declared if not command]
    if empty:
        lines = "\n".join(f"  - `agents.{name}.command` rỗng" for name in empty)
        raise _fail(
            "Cấu hình agent không hợp lệ:\n"
            f"{lines}\n"
            f"Khai báo lệnh chạy agent trong {_RUNTIME_DIR}/{_MAIN_CONFIG}, "
            'ví dụ: command: ["codex", "exec"]'
        )

    missing = [(name, command[0]) for name, command in declared if shutil.which(command[0]) is None]
    if missing:
        lines = "\n".join(f"  - {name}: không tìm thấy `{binary}`" for name, binary in missing)
        raise _fail(
            "Thiếu agent binary được cấu hình:\n"
            f"{lines}\n"
            f"Cài đặt các CLI trên, hoặc sửa `agents.*.command` trong "
            f"{_RUNTIME_DIR}/{_MAIN_CONFIG}."
        )


def _warn_if_dirty(target: Path) -> None:
    """Cảnh báo (KHÔNG chặn, KHÔNG mutate) khi working tree có thay đổi chưa commit.

    ``git_is_dirty()`` chỉ đọc và đã trả False khi không phải git repo hoặc thiếu
    git, nên nhánh đó im lặng đúng như thiết kế.
    """
    if WorkspaceManager(root=target / _RUNTIME_DIR).git_is_dirty():
        typer.echo(
            f"Cảnh báo: working tree tại {target} có thay đổi chưa commit. "
            "agent-loop sẽ không tự commit/stash/revert — hãy tự xử lý nếu cần.",
            err=True,
        )


def _require_tty() -> None:
    """TUI cần terminal tương tác; môi trường phi tương tác phải fail rõ ràng.

    Đặt SAU preflight có chủ đích: trong CI (không TTY) lỗi hữu ích phải là
    "chưa init" / "thiếu binary", không phải "không có TTY".
    """
    if not _is_interactive():
        raise _fail(
            "Cần terminal tương tác (TTY) để mở TUI; stdin/stdout hiện không phải TTY.\n"
            "Dùng `agent-loop --help` để xem các lệnh chạy được phi tương tác."
        )


def _launch(target: Path) -> None:
    """Mở TUI cho `target`.

    Import trễ (`agent_loop.main` kéo theo Textual + toàn bộ graph) để `--version`,
    `--help`, `init`, `resume` không phải trả giá import đó.
    """
    from agent_loop.main import main as run_app

    run_app(target)


def _run_in(target: Path) -> None:
    """Đường chạy TUI dùng chung cho `agent-loop` (mặc định) và `agent-loop run`.

    Thứ tự cố định (hợp đồng với CI smoke): config tồn tại → agent binary → cảnh
    báo dirty → TTY → launch. Preflight đứng TRƯỚC chốt TTY để môi trường phi
    tương tác vẫn nhận đúng lỗi nguyên nhân thay vì lỗi TTY.
    """
    _require_initialized(target)
    _require_agent_binaries(_load_config(target))
    _warn_if_dirty(target)
    _require_tty()
    _launch(target)


@app.callback(invoke_without_command=True)
def _root(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="In version rồi thoát.",
        ),
    ] = False,
) -> None:
    """Điều phối workflow giữa Codex (planner/reviewer) và Claude (implementer).

    Không kèm subcommand: mở TUI ở cwd khi có TTY; phi tương tác thì in help
    (exit 0) để không treo pipe/CI.
    """
    if ctx.invoked_subcommand is not None:
        return
    if not _is_interactive():
        typer.echo(ctx.get_help())
        raise typer.Exit
    _run_in(Path.cwd())


def _copy_template(src: Traversable, dst: Path, *, force: bool) -> bool:
    """Ghi template `src` ra `dst`; trả True nếu ghi, False nếu bỏ qua (đã tồn tại)."""
    if dst.exists() and not force:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes())
    return True


@app.command()
def init(
    project_dir: Annotated[
        Path | None,
        typer.Argument(help="Thư mục dự án (mặc định: cwd)."),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Ghi đè file đã tồn tại."),
    ] = False,
) -> None:
    """Khởi tạo `.agent-loop/` + `prompts/` từ template đóng gói (idempotent)."""
    target = project_dir if project_dir is not None else Path.cwd()
    runtime = target / _RUNTIME_DIR
    templates = resources.files("agent_loop") / "templates"

    (runtime / "logs").mkdir(parents=True, exist_ok=True)
    (runtime / "sessions").mkdir(parents=True, exist_ok=True)

    created: list[Path] = []
    skipped: list[Path] = []

    for name in _CONFIG_FILES:
        dst = runtime / name
        if _copy_template(templates / name, dst, force=force):
            created.append(dst)
        else:
            skipped.append(dst)

    for entry in (templates / "prompts").iterdir():
        if entry.is_file() and entry.name.endswith(".md"):
            dst = target / _PROMPTS_DIR / entry.name
            if _copy_template(entry, dst, force=force):
                created.append(dst)
            else:
                skipped.append(dst)

    for path in created:
        typer.echo(f"tạo: {path}")
    for path in skipped:
        typer.echo(f"đã tồn tại, bỏ qua (dùng --force để ghi đè): {path}")
    typer.echo(f"init hoàn tất tại {runtime}")


@app.command()
def run(
    project_dir: Annotated[
        Path | None,
        typer.Argument(help="Thư mục dự án (mặc định: cwd)."),
    ] = None,
) -> None:
    """Mở TUI cho dự án (tương đương `agent-loop` không kèm lệnh).

    Khác `agent-loop` trần ở chỗ phi tương tác là LỖI (exit 1) chứ không in help:
    gọi `run` tường minh nghĩa là thực sự muốn mở TUI.
    """
    _run_in(project_dir if project_dir is not None else Path.cwd())


@app.command()
def resume(
    session_id: Annotated[
        str,
        typer.Argument(help="ID session cần resume."),
    ],
    project_dir: Annotated[
        Path | None,
        typer.Argument(help="Thư mục dự án (mặc định: cwd)."),
    ] = None,
) -> None:
    """Load-only resume: nạp snapshot → reconcile state từ event log, in ra state.

    KHÔNG chạy Orchestrator, KHÔNG gọi agent/checks/prompts, KHÔNG emit event,
    KHÔNG lưu Session (P8-004). Chỉ inspect + reconcile + in.
    """
    # Import trễ như `_launch`: `container` kéo theo cả graph + Textual, nên
    # `--version`/`--help`/`init` không phải trả giá đó (P11).
    from agent_loop.container import build_resume_service

    target = project_dir if project_dir is not None else Path.cwd()
    # Chỉ chốt "đã init" — resume là load-only, KHÔNG cần agent binary và không
    # cảnh báo dirty (không có gì để ghi đè).
    _require_initialized(target)
    # Dùng chung `_load_config`: config hỏng phải ra lỗi CLI ở cả `run` lẫn
    # `resume`, không để `resume` rơi về traceback.
    config = _load_config(target)
    try:
        service = build_resume_service(config, target, session_id)
        session = asyncio.run(service.resume(session_id))
    except (DomainError, OSError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Session: {session.id}")
    typer.echo(f"State: {session.state.value}")


# ── `show`: đọc nội dung session từ đĩa ───────────────────────────────────────
# TUI chỉ chiếu timeline state: `ViewModel` giữ 8 field và ruling 6 (P9-002) buộc
# `review_issues`/`checks`/`context` trung tính vĩnh viễn, còn plan thì không có
# field nào. Nội dung thật nằm trong `session.json`, nên `show` đọc thẳng snapshot
# qua port thay vì chờ UI có nguồn dữ liệu.


async def _latest_session_id(state_repo: StateRepository) -> str:
    """ID của session `updated_at` mới nhất; chưa có session nào → DomainError."""
    summaries = await state_repo.list_sessions()
    if not summaries:
        raise DomainError(
            "Chưa có session nào trong dự án này. "
            "Chạy `agent-loop`, nhập một goal, rồi xem lại."
        )
    return max(summaries, key=lambda summary: summary.updated_at).id


async def _read_session(
    state_repo: StateRepository,
    event_store: EventStore,
    session_id: str | None,
    events: int,
) -> tuple[Session, list[Event]]:
    """Nạp snapshot + `events` dòng log cuối. Chỉ đọc: không emit, không save."""
    resolved = session_id if session_id is not None else await _latest_session_id(state_repo)
    session = await state_repo.load(resolved)
    if session is None:
        raise DomainError(f"Session not found: {resolved}")
    if events <= 0:
        return session, []
    log = [event async for event in event_store.read(resolved)]
    return session, log[-events:]


def _render_plan(plan: Plan | None) -> None:
    typer.echo("")
    if plan is None:
        typer.echo("Plan: (chưa có)")
        return
    typer.echo(f"Plan ({len(plan.tasks)} task, by {plan.created_by.value}):")
    for line in textwrap.wrap(plan.summary, _WRAP_WIDTH):
        typer.echo(f"  {line}")
    for task in plan.tasks:
        typer.echo(f"  - [{task.id}] {task.title}")
        for line in textwrap.wrap(task.detail, _WRAP_WIDTH):
            typer.echo(f"      {line}")


def _tail_lines(text: str) -> list[str]:
    """Vài dòng cuối, bỏ dòng trắng — đủ thấy nguyên nhân FAIL, không đổ cả log."""
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-_CHECK_TAIL_LINES:]


def _render_checks(results: list[CheckResult], *, retries: int) -> None:
    typer.echo("")
    if not results:
        typer.echo("Checks: (chưa chạy)")
        return
    typer.echo(f"Checks (check_retries={retries}):")
    width = max(len(result.name) for result in results)
    for result in results:
        verdict = "PASS" if result.passed else "FAIL"
        typer.echo(f"  {verdict}  {result.name:<{width}}  {result.duration_s:7.1f}s")
        if not result.passed:
            for line in _tail_lines(result.stderr_tail or result.stdout_tail):
                typer.echo(f"        {line}")


def _render_reviews(reviews: list[Review]) -> None:
    typer.echo("")
    if not reviews:
        typer.echo("Review: (chưa có)")
        return
    for review in reviews:
        typer.echo(
            f"Review #{review.iteration} ({review.reviewer.value}): "
            f"verdict={review.verdict.value}, {len(review.comments)} comment"
        )
        for comment in review.comments:
            line = "?" if comment.line is None else str(comment.line)
            typer.echo(f"  [{comment.severity}] {comment.file or '?'}:{line} {comment.body}")


def _render_instructions(instructions: list[Instruction]) -> None:
    if not instructions:
        return
    typer.echo("")
    typer.echo(f"Instruction đang chờ ({len(instructions)}):")
    for instruction in instructions:
        typer.echo(f"  - {instruction.text}")


def _render_events(events: list[Event]) -> None:
    if not events:
        return
    typer.echo("")
    typer.echo(f"Event ({len(events)} dòng cuối):")
    for event in events:
        agent = f" [{event.agent.value}]" if event.agent is not None else ""
        payload = f" {event.payload}" if event.payload else ""
        stamp = event.timestamp.isoformat(timespec="seconds")
        typer.echo(f"  {event.seq:>4}  {stamp}  {event.type.value}{agent}{payload}")


def _render_session(session: Session) -> None:
    """In snapshot theo thứ tự cố định (hợp đồng với test): header → plan → checks → review."""
    typer.echo(f"Session: {session.id}")
    typer.echo(f"State:   {session.state.value}")
    typer.echo(f"Goal:    {session.goal}")
    typer.echo(f"Updated: {session.updated_at.isoformat(timespec='seconds')}")
    _render_plan(session.plan)
    _render_checks(session.last_checks, retries=session.check_retries)
    _render_reviews(session.reviews)
    _render_instructions(session.pending_instructions)
    if session.state is State.WAITING_FOR_USER:
        typer.echo("")
        typer.echo("Đang chờ bạn quyết định trong TUI: ^p approve · ^r continue · ^q abort")


@app.command()
def show(
    project_dir: Annotated[
        Path | None,
        typer.Argument(help="Thư mục dự án (mặc định: cwd)."),
    ] = None,
    session_id: Annotated[
        str | None,
        typer.Option(
            "--session",
            "-s",
            help="ID session cần xem (mặc định: session cập nhật gần nhất).",
        ),
    ] = None,
    events: Annotated[
        int,
        typer.Option("--events", "-e", min=0, help="In thêm N event cuối của event log."),
    ] = 0,
) -> None:
    """In nội dung session: plan, checks, review, instruction đang chờ.

    Load-only hệt `resume` (P8-004): KHÔNG chạy Orchestrator, KHÔNG gọi agent/
    checks/prompt, KHÔNG emit event, KHÔNG lưu Session. Khác `resume` ở chỗ
    KHÔNG reconcile state từ event log — in đúng snapshot đang nằm trên đĩa.
    """
    # Import trễ như `resume`: `container` kéo theo cả graph + Textual.

    target = project_dir if project_dir is not None else Path.cwd()
    _require_initialized(target)
    try:
        container = _build_container_or_exit(_load_config(target), target)
        session, tail = asyncio.run(
            _read_session(
                container.build_state_repository(),
                container.build_event_store(),
                session_id,
                events,
            )
        )
    except (DomainError, OSError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    _render_session(session)
    _render_events(tail)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
