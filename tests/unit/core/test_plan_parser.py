"""Unit tests cho plan_parser (P5-003) — collect_plan_result + parse_plan_result.

Phủ (Decision 1-4, 6, 8):
- collect: đúng 1 result → payload; delta/status bỏ qua; error → raise; 0 result →
  "no result"; result=None → "no result"; >1 result → "multiple results".
- parse: payload đúng schema → Plan (default áp dụng); ValidationError gói vào
  DomainError (không rò Pydantic); không suy field ngoài Plan.
"""

from collections.abc import AsyncIterator

import pytest

from agent_loop.core.plan_parser import collect_plan_result, parse_plan_result
from agent_loop.domain.enums import AgentName
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import Plan
from agent_loop.ports import AgentChunk

_VALID_PAYLOAD: dict[str, object] = {
    "summary": "do the thing",
    "tasks": [
        {"id": "t1", "title": "first", "detail": "do first"},
        {"id": "t2", "title": "second", "detail": "do second"},
    ],
}


async def _stream(chunks: list[AgentChunk]) -> AsyncIterator[AgentChunk]:
    for chunk in chunks:
        yield chunk


# ── collect_plan_result ──────────────────────────────────────────────


async def test_collect_returns_single_result_payload() -> None:
    payload = {"summary": "s", "tasks": []}
    got = await collect_plan_result(_stream([AgentChunk(kind="result", result=payload)]))
    assert got == payload


async def test_collect_ignores_delta_and_status() -> None:
    payload = {"summary": "s", "tasks": []}
    chunks = [
        AgentChunk(kind="delta", text="thinking..."),
        AgentChunk(kind="status", text="running"),
        AgentChunk(kind="result", result=payload),
    ]
    got = await collect_plan_result(_stream(chunks))
    assert got == payload


async def test_collect_error_chunk_raises() -> None:
    chunks = [AgentChunk(kind="error", text="boom")]
    with pytest.raises(DomainError, match="Planning agent error: boom"):
        await collect_plan_result(_stream(chunks))


async def test_collect_error_before_result_short_circuits() -> None:
    chunks = [
        AgentChunk(kind="error", text="early"),
        AgentChunk(kind="result", result={"summary": "s", "tasks": []}),
    ]
    with pytest.raises(DomainError, match="Planning agent error: early"):
        await collect_plan_result(_stream(chunks))


async def test_collect_no_result_raises() -> None:
    chunks = [AgentChunk(kind="delta", text="a"), AgentChunk(kind="status", text="b")]
    with pytest.raises(DomainError, match="Planning produced no result"):
        await collect_plan_result(_stream(chunks))


async def test_collect_empty_stream_raises() -> None:
    with pytest.raises(DomainError, match="Planning produced no result"):
        await collect_plan_result(_stream([]))


async def test_collect_result_none_raises() -> None:
    chunks = [AgentChunk(kind="result", result=None)]
    with pytest.raises(DomainError, match="Planning produced no result"):
        await collect_plan_result(_stream(chunks))


async def test_collect_multiple_results_raises() -> None:
    chunks = [
        AgentChunk(kind="result", result={"summary": "a", "tasks": []}),
        AgentChunk(kind="result", result={"summary": "b", "tasks": []}),
    ]
    with pytest.raises(DomainError, match="Planning produced multiple results"):
        await collect_plan_result(_stream(chunks))


# ── parse_plan_result ────────────────────────────────────────────────


def test_parse_valid_payload_returns_plan() -> None:
    plan = parse_plan_result(_VALID_PAYLOAD)
    assert isinstance(plan, Plan)
    assert plan.summary == "do the thing"
    assert [t.id for t in plan.tasks] == ["t1", "t2"]


def test_parse_applies_frozen_defaults() -> None:
    plan = parse_plan_result(_VALID_PAYLOAD)
    # Task.done defaults False; Plan.created_by defaults CODEX.
    assert all(t.done is False for t in plan.tasks)
    assert plan.created_by == AgentName.CODEX


def test_parse_empty_tasks_ok() -> None:
    plan = parse_plan_result({"summary": "nothing to do", "tasks": []})
    assert plan.tasks == []


def test_parse_missing_tasks_wrapped() -> None:
    with pytest.raises(DomainError, match="Invalid plan payload:"):
        parse_plan_result({"summary": "no tasks key"})


def test_parse_missing_summary_wrapped() -> None:
    with pytest.raises(DomainError, match="Invalid plan payload:"):
        parse_plan_result({"tasks": []})


def test_parse_task_missing_field_wrapped() -> None:
    with pytest.raises(DomainError, match="Invalid plan payload:"):
        parse_plan_result({"summary": "s", "tasks": [{"id": "t1", "title": "x"}]})


def test_parse_does_not_leak_pydantic_error() -> None:
    from pydantic import ValidationError

    try:
        parse_plan_result({"tasks": []})
    except DomainError as exc:
        assert not isinstance(exc, ValidationError)
    else:  # pragma: no cover - defensive
        pytest.fail("expected DomainError")
