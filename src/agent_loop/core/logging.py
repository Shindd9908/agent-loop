"""Logging setup — ghi ra `.agent-loop/logs/agent-loop.log`.

`setup_logging(project_dir)` cấu hình logger gốc gói (`agent_loop`) với đúng một
`FileHandler`, idempotent (gọi lại không nhân đôi handler), không spam stdout
(`propagate=False`, không thêm console handler). Không dùng stdlib `logging` bị
che vì Python 3 import tuyệt đối.
"""

import logging
from pathlib import Path

LOGGER_NAME = "agent_loop"
_SUBDIR = ".agent-loop"
_LOGS = "logs"
_FILENAME = "agent-loop.log"
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def log_path(project_dir: Path) -> Path:
    """Đường dẫn file log dưới `project_dir`."""
    return project_dir / _SUBDIR / _LOGS / _FILENAME


def setup_logging(project_dir: Path, *, level: int = logging.INFO) -> logging.Logger:
    """Cấu hình logger `agent_loop` ghi ra file; gọi lại không nhân đôi handler."""
    path = log_path(project_dir)
    path.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False  # tránh bubble lên root → không spam stdout/stderr

    target = path.resolve()
    for handler in logger.handlers:
        base = getattr(handler, "baseFilename", None)
        if base is not None and Path(base).resolve() == target:
            return logger  # đã có FileHandler cho đúng file này → không thêm nữa

    file_handler = logging.FileHandler(path, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter(_FORMAT))
    logger.addHandler(file_handler)
    return logger
