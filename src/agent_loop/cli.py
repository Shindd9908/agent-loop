"""Typer CLI cho agent-loop (entry point ``agent-loop`` / ``python -m agent_loop``).

P1-003: khung CLI + ``--version`` + lệnh ``init`` (stub — hoàn tất ở P1-008).
"""

from typing import Annotated

import typer

from agent_loop import __version__

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="agent-loop — Local-first AI Agent Orchestrator.",
)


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


@app.command()
def init() -> None:
    """Khởi tạo .agent-loop/ (stub — logic hoàn tất ở P1-008)."""
    typer.echo("init: chưa triển khai (P1-008).")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
