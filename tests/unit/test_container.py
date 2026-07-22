"""Smoke test cho composition root (P1-009)."""

from pathlib import Path

from agent_loop.container import Container, build
from agent_loop.core.config import AppConfig


def test_build_returns_container_with_empty_slots(tmp_path: Path) -> None:
    container = build(AppConfig(), tmp_path)
    assert isinstance(container, Container)
    assert container.config == AppConfig()
    assert container.project_dir == tmp_path
    # 3 port seam placeholder → None (chưa wiring)
    assert container.agent_adapter is None
    assert container.process_runner is None
    assert container.event_store is None
    assert container.state_repository is None
    # collaborator registry rỗng
    assert container.collaborators == {}
