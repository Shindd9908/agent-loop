"""Module entry point: ``python -m agent_loop`` → Typer CLI (``agent_loop.cli:main``).

Resolves AN-4: uỷ quyền thực thi module cho CLI, để ``python -m agent_loop`` và
console script ``agent-loop`` cho kết quả giống hệt.
"""

from agent_loop.cli import main

if __name__ == "__main__":
    main()
