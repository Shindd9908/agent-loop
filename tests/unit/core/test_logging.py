"""Unit tests cho setup_logging (P1-006) — dùng tmp_path."""

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from agent_loop.core.logging import LOGGER_NAME, log_path, setup_logging


@pytest.fixture(autouse=True)
def _isolate_logger() -> Iterator[None]:
    """Cô lập logger toàn cục 'agent_loop' giữa các test."""
    logger = logging.getLogger(LOGGER_NAME)
    logger.handlers.clear()
    try:
        yield
    finally:
        for handler in logger.handlers:
            handler.close()
        logger.handlers.clear()


def test_setup_creates_dir_and_writes_to_file(tmp_path: Path) -> None:
    """AC1 + AC3: tạo logs/ + file handler; log ra file."""
    logger = setup_logging(tmp_path)
    logger.info("hello-p1006")
    for handler in logger.handlers:
        handler.flush()
    path = log_path(tmp_path)
    assert path.exists()
    content = path.read_text(encoding="utf-8")
    assert "hello-p1006" in content
    assert "INFO" in content  # format có level


def test_repeat_call_does_not_duplicate_handler(tmp_path: Path) -> None:
    """AC2: gọi lại lần hai không nhân đôi handler."""
    first = setup_logging(tmp_path)
    count = len(first.handlers)
    second = setup_logging(tmp_path)
    assert second is first
    assert len(second.handlers) == count


def test_does_not_spam_stdout(tmp_path: Path) -> None:
    """AC1: không spam stdout — propagate tắt."""
    logger = setup_logging(tmp_path)
    assert logger.propagate is False
