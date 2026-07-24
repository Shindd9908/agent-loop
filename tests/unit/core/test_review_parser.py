"""Unit tests cho review_parser (P7-005A) — collect_review_result + parse_review_result.

Mirror test_plan_parser.py:
- collect: đúng 1 result → payload; delta/status bỏ qua; error → raise; 0 result →
  "no result"; result=None → "no result"; >1 result → "multiple results".
- parse: payload đúng schema → Review (default áp dụng); ValidationError gói vào
  DomainError (không rò Pydantic); không suy field ngoài Review.
"""

from collections.abc import AsyncIterator

import pytest

from agent_loop.core.review_parser import collect_review_result, parse_review_result
from agent_loop.domain.enums import AgentName, ReviewVerdict
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import Review
from agent_loop.ports import AgentChunk

_VALID_PAYLOAD: dict[str, object] = {
    "id": "r1",
    "iteration": 0,
    "verdict": "approved",
    "comments": [
        {"body": "looks good", "severity": "info"},
        {"file": "src/x.py", "line": 10, "body": "tighten this", "severity": "warn"},
    ],
    "created_at": "2026-07-22T00:00:00Z",
}


async def _stream(chunks: list[AgentChunk]) -> AsyncIterator[AgentChunk]:
    for chunk in chunks:
        yield chunk


# ── collect_review_result ────────────────────────────────────────────


async def test_collect_returns_single_result_payload() -> None:
    payload = {"id": "r1", "iteration": 0, "verdict": "approved", "comments": []}
    got = await collect_review_result(
        _stream([AgentChunk(kind="result", result=payload)])
    )
    assert got == payload


async def test_collect_ignores_delta_and_status() -> None:
    payload = {"id": "r1", "iteration": 0, "verdict": "approved", "comments": []}
    chunks = [
        AgentChunk(kind="delta", text="thinking..."),
        AgentChunk(kind="status", text="running"),
        AgentChunk(kind="result", result=payload),
    ]
    got = await collect_review_result(_stream(chunks))
    assert got == payload


async def test_collect_error_chunk_raises() -> None:
    chunks = [AgentChunk(kind="error", text="boom")]
    with pytest.raises(DomainError, match="Review agent error: boom"):
        await collect_review_result(_stream(chunks))


async def test_collect_error_before_result_short_circuits() -> None:
    chunks = [
        AgentChunk(kind="error", text="early"),
        AgentChunk(kind="result", result={"id": "r1"}),
    ]
    with pytest.raises(DomainError, match="Review agent error: early"):
        await collect_review_result(_stream(chunks))


async def test_collect_no_result_raises() -> None:
    chunks = [AgentChunk(kind="delta", text="a"), AgentChunk(kind="status", text="b")]
    with pytest.raises(DomainError, match="Review produced no result"):
        await collect_review_result(_stream(chunks))


async def test_collect_empty_stream_raises() -> None:
    with pytest.raises(DomainError, match="Review produced no result"):
        await collect_review_result(_stream([]))


async def test_collect_result_none_raises() -> None:
    chunks = [AgentChunk(kind="result", result=None)]
    with pytest.raises(DomainError, match="Review produced no result"):
        await collect_review_result(_stream(chunks))


async def test_collect_multiple_results_raises() -> None:
    chunks = [
        AgentChunk(kind="result", result={"id": "a"}),
        AgentChunk(kind="result", result={"id": "b"}),
    ]
    with pytest.raises(DomainError, match="Review produced multiple results"):
        await collect_review_result(_stream(chunks))


# ── parse_review_result ──────────────────────────────────────────────


def test_parse_valid_payload_returns_review() -> None:
    review = parse_review_result(_VALID_PAYLOAD)
    assert isinstance(review, Review)
    assert review.id == "r1"
    assert review.verdict is ReviewVerdict.APPROVED
    assert [c.severity for c in review.comments] == ["info", "warn"]


def test_parse_applies_frozen_defaults() -> None:
    review = parse_review_result(_VALID_PAYLOAD)
    # Review.reviewer defaults to CODEX when omitted.
    assert review.reviewer == AgentName.CODEX


def test_parse_changes_requested_verdict() -> None:
    payload = {
        "id": "r2",
        "iteration": 1,
        "verdict": "changes_requested",
        "comments": [{"body": "fix", "severity": "block"}],
        "created_at": "2026-07-22T00:00:00Z",
    }
    review = parse_review_result(payload)
    assert review.verdict is ReviewVerdict.CHANGES_REQUESTED


def test_parse_empty_comments_ok() -> None:
    payload = {
        "id": "r3",
        "iteration": 0,
        "verdict": "approved",
        "comments": [],
        "created_at": "2026-07-22T00:00:00Z",
    }
    review = parse_review_result(payload)
    assert review.comments == []


def test_parse_missing_verdict_wrapped() -> None:
    with pytest.raises(DomainError, match="Invalid review payload:"):
        parse_review_result({"id": "r1", "iteration": 0, "comments": []})


def test_parse_missing_id_wrapped() -> None:
    with pytest.raises(DomainError, match="Invalid review payload:"):
        parse_review_result({"iteration": 0, "verdict": "approved", "comments": []})


def test_parse_bad_verdict_wrapped() -> None:
    payload = {
        "id": "r1",
        "iteration": 0,
        "verdict": "not_a_verdict",
        "comments": [],
        "created_at": "2026-07-22T00:00:00Z",
    }
    with pytest.raises(DomainError, match="Invalid review payload:"):
        parse_review_result(payload)


def test_parse_does_not_leak_pydantic_error() -> None:
    from pydantic import ValidationError

    try:
        parse_review_result({"id": "r1"})
    except DomainError as exc:
        assert not isinstance(exc, ValidationError)
    else:  # pragma: no cover - defensive
        pytest.fail("expected DomainError")
