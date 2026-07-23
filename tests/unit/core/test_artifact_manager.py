"""Unit tests cho ArtifactManager (P3-005) — dùng tmp_path.

Phủ: save ghi đúng tên `<kind>.v1.<iter>.<ext>` + sidecar; load round-trip
Artifact; latest chọn iteration cao nhất; list deterministic; duplicate ref
raise FileExistsError; missing content/sidecar raise FileNotFoundError; content
str/bytes; meta round-trip; ext mapping đúng.
"""

from datetime import datetime
from pathlib import Path

import pytest

from agent_loop.core.artifact_manager import ArtifactManager
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import ArtifactKind
from agent_loop.domain.models import Artifact


def _am(tmp_path: Path) -> ArtifactManager:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    return ArtifactManager(ws, "sess1")


def test_save_returns_artifact_and_writes_file(tmp_path: Path) -> None:
    am = _am(tmp_path)
    art = am.save(ArtifactKind.REVIEW, '{"ok": true}', iteration=2, meta={"prompt_version": "v1"})
    assert isinstance(art, Artifact)
    assert art.ref == "review.v1.2"
    assert art.kind == ArtifactKind.REVIEW
    assert art.iteration == 2
    assert art.version == "1"
    assert art.meta == {"prompt_version": "v1"}
    assert isinstance(art.created_at, datetime)
    assert art.path.name == "review.v1.2.json"
    assert art.path.is_file()
    assert art.path.read_text(encoding="utf-8") == '{"ok": true}'


def test_filename_format_per_kind(tmp_path: Path) -> None:
    am = _am(tmp_path)
    assert am.save(ArtifactKind.SPEC, "# spec", iteration=0, meta={}).path.name == "spec.v1.0.md"
    assert am.save(ArtifactKind.PLAN, "{}", iteration=0, meta={}).path.name == "plan.v1.0.json"
    assert am.save(ArtifactKind.DIFF, "@@", iteration=1, meta={}).path.name == "diff.v1.1.patch"
    assert am.save(ArtifactKind.HANDOFF, "h", iteration=0, meta={}).path.name == "handoff.v1.0.md"


def test_load_round_trip(tmp_path: Path) -> None:
    am = _am(tmp_path)
    saved = am.save(ArtifactKind.PLAN, '{"a": 1}', iteration=0, meta={"checksum": "abc"})
    loaded = am.load(saved.ref)
    assert loaded == saved
    assert loaded.path.read_text(encoding="utf-8") == '{"a": 1}'


def test_latest_selects_highest_iteration(tmp_path: Path) -> None:
    am = _am(tmp_path)
    am.save(ArtifactKind.REVIEW, "a", iteration=0, meta={})
    am.save(ArtifactKind.REVIEW, "b", iteration=3, meta={})
    am.save(ArtifactKind.REVIEW, "c", iteration=1, meta={})
    latest = am.latest(ArtifactKind.REVIEW)
    assert latest is not None
    assert latest.iteration == 3


def test_latest_none_when_absent(tmp_path: Path) -> None:
    am = _am(tmp_path)
    assert am.latest(ArtifactKind.REVIEW) is None


def test_list_all_and_filtered_deterministic(tmp_path: Path) -> None:
    am = _am(tmp_path)
    am.save(ArtifactKind.REVIEW, "r0", iteration=0, meta={})
    am.save(ArtifactKind.PLAN, "p1", iteration=1, meta={})
    am.save(ArtifactKind.REVIEW, "r1", iteration=1, meta={})
    all_arts = am.list()
    # sorted by kind.value, major, iteration → plan trước review (p<r)
    assert [(a.kind, a.iteration) for a in all_arts] == [
        (ArtifactKind.PLAN, 1),
        (ArtifactKind.REVIEW, 0),
        (ArtifactKind.REVIEW, 1),
    ]
    reviews = am.list(ArtifactKind.REVIEW)
    assert [a.iteration for a in reviews] == [0, 1]


def test_list_empty(tmp_path: Path) -> None:
    am = _am(tmp_path)
    assert am.list() == []


def test_duplicate_ref_raises(tmp_path: Path) -> None:
    am = _am(tmp_path)
    am.save(ArtifactKind.REVIEW, "a", iteration=0, meta={})
    with pytest.raises(FileExistsError):
        am.save(ArtifactKind.REVIEW, "b", iteration=0, meta={})


def test_load_missing_raises(tmp_path: Path) -> None:
    am = _am(tmp_path)
    with pytest.raises(FileNotFoundError):
        am.load("review.v1.9")


def test_save_bytes_content(tmp_path: Path) -> None:
    am = _am(tmp_path)
    art = am.save(ArtifactKind.DIFF, b"binary\x00data", iteration=0, meta={})
    assert art.path.read_bytes() == b"binary\x00data"


def test_meta_round_trips_via_load(tmp_path: Path) -> None:
    am = _am(tmp_path)
    saved = am.save(ArtifactKind.PLAN, "{}", iteration=0, meta={"k": "v", "n": 5})
    loaded = am.load(saved.ref)
    assert loaded.meta == {"k": "v", "n": 5}
