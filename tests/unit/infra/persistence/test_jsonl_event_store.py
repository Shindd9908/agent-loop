"""Unit tests cho JsonlEventStore (P3-003) — pytest-asyncio, tmp_path.

Phủ: protocol conformance; append/read round-trip; missing session; append-only;
blank-line tolerance; malformed JSON raise; invalid Event raise; last_seq max;
parent dir auto-create; UTF-8; newline termination; WorkspaceManager integration.
"""

from datetime import datetime
from pathlib import Path

import pytest

from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import EventType
from agent_loop.domain.events import Event
from agent_loop.infra.persistence.jsonl_event_store import JsonlEventStore
from agent_loop.ports import EventStore

_NOW = datetime(2026, 7, 22, 12, 0, 0)


def _ws(tmp_path: Path) -> WorkspaceManager:
    return WorkspaceManager(root=tmp_path / ".agent-loop")


def _event(seq: int, sid: str) -> Event:
    return Event(seq=seq, session_id=sid, type=EventType.GOAL_SUBMITTED, timestamp=_NOW)


def test_protocol_conformance(tmp_path: Path) -> None:
    assert isinstance(JsonlEventStore(_ws(tmp_path)), EventStore)


async def test_append_read_round_trip(tmp_path: Path) -> None:
    store = JsonlEventStore(_ws(tmp_path))
    events = [_event(i, "s1") for i in range(1, 6)]
    for e in events:
        await store.append(e)
    read_back = [e async for e in store.read("s1")]
    assert read_back == events
    assert [e.seq for e in read_back] == [1, 2, 3, 4, 5]


async def test_read_missing_session_empty(tmp_path: Path) -> None:
    store = JsonlEventStore(_ws(tmp_path))
    assert [e async for e in store.read("nope")] == []


async def test_last_seq_missing_is_zero(tmp_path: Path) -> None:
    store = JsonlEventStore(_ws(tmp_path))
    assert await store.last_seq("nope") == 0


async def test_last_seq_returns_max(tmp_path: Path) -> None:
    store = JsonlEventStore(_ws(tmp_path))
    for seq in (3, 1, 5, 2):
        await store.append(_event(seq, "s1"))
    assert await store.last_seq("s1") == 5


async def test_append_only_no_rewrite(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    store = JsonlEventStore(ws)
    await store.append(_event(1, "s1"))
    first_line = ws.events_path("s1").read_text(encoding="utf-8").splitlines()[0]
    await store.append(_event(2, "s1"))
    lines = ws.events_path("s1").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0] == first_line  # dòng cũ không đổi


async def test_parent_dir_auto_created(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    store = JsonlEventStore(ws)
    # chưa gọi ensure_session
    assert not ws.session_dir("s1").exists()
    await store.append(_event(1, "s1"))
    assert ws.events_path("s1").exists()


async def test_newline_termination_and_line_count(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    store = JsonlEventStore(ws)
    await store.append(_event(1, "s1"))
    await store.append(_event(2, "s1"))
    raw = ws.events_path("s1").read_text(encoding="utf-8")
    assert raw.endswith("\n")
    assert raw.count("\n") == 2


async def test_utf8_payload_round_trip(tmp_path: Path) -> None:
    store = JsonlEventStore(_ws(tmp_path))
    e = Event(
        seq=1,
        session_id="s1",
        type=EventType.AGENT_OUTPUT,
        timestamp=_NOW,
        payload={"text": "xin chào — café ☕"},
    )
    await store.append(e)
    (got,) = [x async for x in store.read("s1")]
    assert got.payload["text"] == "xin chào — café ☕"


async def test_blank_lines_tolerated(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    store = JsonlEventStore(ws)
    await store.append(_event(1, "s1"))
    # chèn dòng trắng
    with ws.events_path("s1").open("a", encoding="utf-8") as f:
        f.write("\n   \n")
    await store.append(_event(2, "s1"))
    read_back = [e async for e in store.read("s1")]
    assert [e.seq for e in read_back] == [1, 2]


async def test_malformed_json_raises(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    store = JsonlEventStore(ws)
    await store.append(_event(1, "s1"))
    with ws.events_path("s1").open("a", encoding="utf-8") as f:
        f.write("{not valid json\n")
    with pytest.raises(ValueError):
        [e async for e in store.read("s1")]


async def test_invalid_event_raises(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    store = JsonlEventStore(ws)
    path = ws.events_path("s1")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write('{"seq": 1}\n')  # thiếu field bắt buộc
    with pytest.raises(ValueError):
        [e async for e in store.read("s1")]
