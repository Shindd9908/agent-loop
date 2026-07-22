"""Unit tests cho ConfigLoader (P1-005) — dùng tmp_path."""

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from agent_loop.core.config import AppConfig, ConfigLoader


def _write_config(project_dir: Path, data: dict[str, object]) -> Path:
    cfg_dir = project_dir / ".agent-loop"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    path = cfg_dir / "config.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_round_trip_default(tmp_path: Path) -> None:
    """AC1: dump default → YAML → load → object bằng nhau."""
    default = AppConfig()
    _write_config(tmp_path, default.model_dump())
    assert ConfigLoader().load(tmp_path) == default


def test_missing_file_returns_default(tmp_path: Path) -> None:
    """AC3: không có config.yaml → default, không crash."""
    assert ConfigLoader().load(tmp_path) == AppConfig()


def test_missing_key_uses_default(tmp_path: Path) -> None:
    """AC2: key thiếu → lấy default (kể cả sâu, và section vắng)."""
    _write_config(tmp_path, {"limits": {"max_review_iterations": 9}})
    loaded = ConfigLoader().load(tmp_path)
    assert loaded.limits.max_review_iterations == 9
    assert loaded.limits.max_check_retries == 2
    assert loaded.limits.auto_accept_plan is False
    assert loaded.agents == AppConfig().agents
    assert loaded.workflow_file == "workflow.yaml"


def test_extra_key_raises(tmp_path: Path) -> None:
    """AC2: key thừa → raise rõ ràng (không nuốt lặng)."""
    _write_config(tmp_path, {"unknown_top_level": 1})
    with pytest.raises(ValidationError):
        ConfigLoader().load(tmp_path)


def test_invalid_value_raises(tmp_path: Path) -> None:
    """AC2: value không hợp lệ → raise rõ ràng."""
    _write_config(tmp_path, {"limits": {"max_review_iterations": "not-an-int"}})
    with pytest.raises(ValidationError):
        ConfigLoader().load(tmp_path)
