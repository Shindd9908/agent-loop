"""Module entry point: ``python -m agent_loop``.

Tạm thời in version để entry point chạy được (P1-002 AC2). P1-003 sẽ gắn
Typer CLI thật (``agent_loop.cli:main``).
"""

from agent_loop import __version__


def _main() -> None:
    print(f"agent-loop {__version__}")


if __name__ == "__main__":
    _main()
