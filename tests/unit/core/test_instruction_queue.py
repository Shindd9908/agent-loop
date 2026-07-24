"""Unit tests cho HumanInstructionQueue (P7-004) — FIFO in-memory, deterministic.

Phủ (frozen decisions):
- enqueue: field hợp lệ (id hex, created_at UTC-aware, consumed_at None); giữ text gốc.
- FIFO order; drain clear queue; empty drain → []; enqueue sau drain hoạt động.
- trùng text → Instruction riêng, id khác; không dedup.
- empty/whitespace text → DomainError thông điệp chính xác.
- caller mutate list trả về không ảnh hưởng thứ tự queue.
- import bị giới hạn (AST): không import module cấm; Orchestrator vắng mặt.
"""

import ast
import inspect
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_loop.core import instruction_queue as iq_module
from agent_loop.core.instruction_queue import HumanInstructionQueue
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import Instruction


def _queue() -> HumanInstructionQueue:
    return HumanInstructionQueue()


# ── enqueue fields ─────────────────────────────────────────────────────


def test_enqueue_returns_instruction_with_valid_fields() -> None:
    ins = _queue().enqueue("do the thing")
    assert isinstance(ins, Instruction)
    assert ins.text == "do the thing"
    assert ins.id  # non-empty
    assert isinstance(ins.created_at, datetime)
    assert ins.consumed_at is None


def test_created_at_is_timezone_aware_utc() -> None:
    ins = _queue().enqueue("x")
    assert ins.created_at.tzinfo is not None
    assert ins.created_at.utcoffset() == UTC.utcoffset(ins.created_at)


def test_consumed_at_stays_none_after_drain() -> None:
    q = _queue()
    q.enqueue("a")
    drained = q.drain()
    assert drained[0].consumed_at is None


def test_original_text_preserved_not_stripped() -> None:
    ins = _queue().enqueue("  padded  ")
    assert ins.text == "  padded  "


# ── FIFO / drain ───────────────────────────────────────────────────────


def test_fifo_order() -> None:
    q = _queue()
    q.enqueue("first")
    q.enqueue("second")
    q.enqueue("third")
    assert [i.text for i in q.drain()] == ["first", "second", "third"]


def test_drain_clears_queue() -> None:
    q = _queue()
    q.enqueue("a")
    assert len(q.drain()) == 1
    assert q.drain() == []


def test_empty_drain_returns_empty_list() -> None:
    assert _queue().drain() == []


def test_enqueue_after_drain_starts_fresh_batch() -> None:
    q = _queue()
    q.enqueue("a")
    q.drain()
    q.enqueue("b")
    q.enqueue("c")
    assert [i.text for i in q.drain()] == ["b", "c"]


# ── duplicates ─────────────────────────────────────────────────────────


def test_duplicate_text_distinct_ids() -> None:
    q = _queue()
    first = q.enqueue("same")
    second = q.enqueue("same")
    assert first.text == second.text == "same"
    assert first.id != second.id


def test_ids_unique_across_enqueues() -> None:
    q = _queue()
    ids = {q.enqueue(f"t{n}").id for n in range(20)}
    assert len(ids) == 20


# ── validation ─────────────────────────────────────────────────────────


def test_empty_text_raises_exact_message() -> None:
    with pytest.raises(DomainError, match="^Instruction text must not be empty$"):
        _queue().enqueue("")


def test_whitespace_only_text_raises_exact_message() -> None:
    with pytest.raises(DomainError, match="^Instruction text must not be empty$"):
        _queue().enqueue("   \t\n ")


# ── caller cannot affect queue ordering ────────────────────────────────


def test_mutating_drained_list_does_not_affect_queue() -> None:
    q = _queue()
    q.enqueue("a")
    drained = q.drain()
    drained.clear()  # mutate the returned list
    q.enqueue("b")
    assert [i.text for i in q.drain()] == ["b"]


# ── AST purity: no forbidden imports, Orchestrator absent ───────────────

_FORBIDDEN = {
    "event_bus",
    "orchestrator",
    "file_state_repo",
    "jsonl_event_store",
    "workspace",
    "prompt_manager",
    "workflow_engine",
    "async_runner",
    "asyncio",
}


def test_no_forbidden_imports() -> None:
    source = inspect.getsource(iq_module)
    tree = ast.parse(source)
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            seen.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            seen.add(node.module)
    joined = " ".join(seen)
    for bad in _FORBIDDEN:
        assert bad not in joined, f"forbidden import present: {bad}"


def test_orchestrator_absent() -> None:
    orchestrator = (
        Path(__file__).parents[3] / "src" / "agent_loop" / "core" / "orchestrator.py"
    )
    assert not orchestrator.exists()
