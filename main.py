"""Compatibility launcher for a source checkout.

Use the installed ``agent-loop`` command for normal operation. This file keeps
the PyCharm-style ``python main.py`` entry useful after the package is installed
in the active environment.
"""

from agent_loop.cli import main


if __name__ == "__main__":
    main()
