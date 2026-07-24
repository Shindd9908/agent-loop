"""Typer CLI cho agent-loop (entry point ``agent-loop`` / ``python -m agent_loop``).

P1-003: khung CLI + ``--version`` + lệnh ``init`` (stub).
P1-008: hoàn tất ``init`` — scaffold ``.agent-loop/`` + ``prompts/`` từ template đóng gói
(P1-007), idempotent (không ghi đè trừ ``--force``).
"""

import asyncio
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Annotated

import typer

from agent_loop import __version__
from agent_loop.container import build_resume_service
from agent_loop.core.config import ConfigLoader
from agent_loop.domain.errors import DomainError

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="agent-loop — Local-first AI Agent Orchestrator.",
)

_RUNTIME_DIR = ".agent-loop"
_PROMPTS_DIR = "prompts"
_CONFIG_FILES = ("config.yaml", "workflow.yaml", "policy.yaml")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"agent-loop {__version__}")
        raise typer.Exit


@app.callback()
def _root(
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
    """Điều phối workflow giữa Codex (planner/reviewer) và Claude (implementer)."""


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
    target = project_dir if project_dir is not None else Path.cwd()
    config = ConfigLoader().load(target)
    service = build_resume_service(config, target, session_id)
    try:
        session = asyncio.run(service.resume(session_id))
    except DomainError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Session: {session.id}")
    typer.echo(f"State: {session.state.value}")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
