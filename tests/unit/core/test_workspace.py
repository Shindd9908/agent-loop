"""Unit tests cho WorkspaceManager (P3-001 + P3-002) — dùng tmp_path.

Phủ: path tương đối chính xác của mọi helper; helper thuần không tạo path;
ensure_session tạo đúng cấu trúc + idempotent + không tạo file persistence,
không tạo windows/<n>; write_temp tạo root/tmp/, ghi UTF-8, ghi đè; AST
dependency-purity; git wrapper (P3-002) — clean/dirty/diff, non-git safe values,
git unavailable safe values, checkpoint_commit raise NotImplementedError.
"""

import ast
import inspect
import shutil
import subprocess
from pathlib import Path

import pytest

from agent_loop.core import workspace as workspace_module
from agent_loop.core.workspace import WorkspaceManager

_HAS_GIT = shutil.which("git") is not None


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, capture_output=True, text=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "t@t.test"], cwd=repo, capture_output=True, check=True
    )
    subprocess.run(
        ["git", "config", "user.name", "t"], cwd=repo, capture_output=True, check=True
    )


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


@pytest.mark.skipif(not _HAS_GIT, reason="git không có sẵn")
def test_git_clean_repo(tmp_path: Path) -> None:
    repo = tmp_path / "proj"
    _init_repo(repo)
    (repo / "a.txt").write_text("hello", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, capture_output=True, check=True)
    ws = WorkspaceManager(root=repo / ".agent-loop")
    assert ws.git_is_dirty() is False
    assert ws.git_diff() == ""


@pytest.mark.skipif(not _HAS_GIT, reason="git không có sẵn")
def test_git_modified_tracked_file(tmp_path: Path) -> None:
    repo = tmp_path / "proj"
    _init_repo(repo)
    (repo / "a.txt").write_text("hello", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, capture_output=True, check=True)
    (repo / "a.txt").write_text("changed", encoding="utf-8")
    ws = WorkspaceManager(root=repo / ".agent-loop")
    assert ws.git_is_dirty() is True
    assert "a.txt" in ws.git_diff()


def test_git_non_repo_safe_values(tmp_path: Path) -> None:
    """Thư mục không phải git repo → giá trị an toàn, không crash."""
    ws = WorkspaceManager(root=tmp_path / "plain" / ".agent-loop")
    assert ws.git_is_dirty() is False
    assert ws.git_diff() == ""


def test_git_unavailable_safe_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """git executable không có → giá trị an toàn (mô phỏng qua monkeypatch)."""

    def _raise(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError("git")

    monkeypatch.setattr(workspace_module.subprocess, "run", _raise)
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    assert ws.git_is_dirty() is False
    assert ws.git_diff() == ""


def test_git_uses_project_root_as_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """cwd truyền cho subprocess phải là self.root.parent (project root)."""
    seen: dict[str, object] = {}

    class _Result:
        returncode = 0
        stdout = ""

    def _fake_run(cmd: object, **kwargs: object) -> _Result:
        seen["cwd"] = kwargs.get("cwd")
        seen["shell"] = kwargs.get("shell", False)
        return _Result()

    monkeypatch.setattr(workspace_module.subprocess, "run", _fake_run)
    root = tmp_path / "proj" / ".agent-loop"
    ws = WorkspaceManager(root=root)
    ws.git_diff()
    assert seen["cwd"] == root.parent
    assert seen["shell"] is False


def test_checkpoint_commit_raises_not_implemented(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    with pytest.raises(NotImplementedError):
        ws.checkpoint_commit("label")

@pytest.mark.parametrize(
    "session_id", ["", ".", "..", "../outside", "nested/id", "nested\\id", "/absolute"]
)
def test_session_path_rejects_path_like_identifiers(tmp_path: Path, session_id: str) -> None:
    with pytest.raises(ValueError, match="path-safe"):
        _ws(tmp_path).session_dir(session_id)
