"""Unit tests cho WorkspaceManager (P3-001) — dùng tmp_path.

Phủ: path tương đối chính xác của mọi helper; helper thuần không tạo path;
ensure_session tạo đúng cấu trúc + idempotent + không tạo file persistence,
không tạo windows/<n>; write_temp tạo root/tmp/, ghi UTF-8, ghi đè; AST
dependency-purity; không có method git/checkpoint (P3-002).
"""

import ast
import inspect
from pathlib import Path

from agent_loop.core import workspace as workspace_module
from agent_loop.core.workspace import WorkspaceManager


def _ws(tmp_path: Path) -> WorkspaceManager:
    return WorkspaceManager(root=tmp_path / ".agent-loop")


def test_path_helpers_exact_relative_paths(tmp_path: Path) -> None:
    root = tmp_path / ".agent-loop"
    ws = WorkspaceManager(root=root)
    sid = "sess1"
    assert ws.session_dir(sid) == root / "sessions" / sid
    assert ws.artifacts_dir(sid) == root / "sessions" / sid / "artifacts"
    assert ws.windows_dir(sid, 3) == root / "sessions" / sid / "windows" / "3"
    assert ws.logs_path() == root / "logs" / "agent-loop.log"
    assert ws.events_path(sid) == root / "sessions" / sid / "events.jsonl"
    assert ws.state_path(sid) == root / "sessions" / sid / "session.json"
    assert ws.decisions_path(sid) == root / "sessions" / sid / "decisions.jsonl"


def test_path_helpers_do_not_create_anything(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    sid = "sess1"
    ws.session_dir(sid)
    ws.artifacts_dir(sid)
    ws.windows_dir(sid, 1)
    ws.logs_path()
    ws.events_path(sid)
    ws.state_path(sid)
    ws.decisions_path(sid)
    # không có gì được tạo trên đĩa
    assert not (tmp_path / ".agent-loop").exists()


def test_ensure_session_creates_expected_structure(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    sid = "sess1"
    ws.ensure_session(sid)
    assert ws.session_dir(sid).is_dir()
    assert ws.artifacts_dir(sid).is_dir()
    assert (ws.session_dir(sid) / "windows").is_dir()


def test_ensure_session_idempotent(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    ws.ensure_session("sess1")
    ws.ensure_session("sess1")  # không lỗi
    assert ws.session_dir("sess1").is_dir()


def test_ensure_session_does_not_create_persistence_files(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    sid = "sess1"
    ws.ensure_session(sid)
    assert not ws.events_path(sid).exists()
    assert not ws.state_path(sid).exists()
    assert not ws.decisions_path(sid).exists()
    assert not ws.logs_path().exists()


def test_ensure_session_does_not_create_numbered_window(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    sid = "sess1"
    ws.ensure_session(sid)
    assert not ws.windows_dir(sid, 0).exists()
    assert not ws.windows_dir(sid, 1).exists()


def test_write_temp_creates_tmp_and_writes_utf8(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    content = "xin chào — café ☕"
    path = ws.write_temp("note.txt", content)
    assert path == (tmp_path / ".agent-loop" / "tmp" / "note.txt")
    assert path.exists()
    assert path.read_text(encoding="utf-8") == content


def test_write_temp_overwrites_same_name(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    ws.write_temp("a.txt", "first")
    path = ws.write_temp("a.txt", "second")
    assert path.read_text(encoding="utf-8") == "second"


def test_module_imports_only_stdlib(tmp_path: Path) -> None:
    tree = ast.parse(inspect.getsource(workspace_module))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    forbidden = ("domain", "ports", "infra", "presentation", "cli", "pydantic")
    for mod in modules:
        assert not any(f in mod for f in forbidden), f"import bị cấm: {mod}"


def test_no_git_or_checkpoint_methods() -> None:
    """P3-002 chưa triển khai: không có method git/checkpoint."""
    for attr in ("git_diff", "git_is_dirty", "checkpoint_commit"):
        assert not hasattr(WorkspaceManager, attr), f"{attr} thuộc P3-002"
