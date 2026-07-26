"""Unit tests cho review_parser (P7-005A, P10-008C).

- collect: đúng 1 result → payload; delta/status bỏ qua; error → raise; 0 result →
  "no result"; result=None → "no result"; >1 result → "multiple results".
- parse (P10-008C): validate CHỈ `verdict`/`comments` của agent; `id` sinh cục bộ
  (uuid4), `iteration` do caller cấp, `created_at` = now(UTC), `reviewer` = default
  model. Khóa metadata do agent gửi bị bỏ qua. ValidationError luôn gói DomainError.
"""

import inspect
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from agent_loop.core.review_parser import collect_review_result, parse_review_result
from agent_loop.domain.enums import AgentName, ReviewVerdict
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import Review
from agent_loop.ports import AgentChunk

# Payload agent-owned: CHỈ verdict + comments (P10-008C).
_VALID_PAYLOAD: dict[str, object] = {
    "verdict": "approved",
    "comments": [
        {"body": "looks good", "severity": "info"},
        {"file": "src/x.py", "line": 10, "body": "tighten this", "severity": "warn"},
    ],
}


async def _stream(chunks: list[AgentChunk]) -> AsyncIterator[AgentChunk]:
    for chunk in chunks:
        yield chunk


# ── collect_review_result ────────────────────────────────────────────


async def test_collect_returns_single_result_payload() -> None:
    payload = {"verdict": "approved", "comments": []}
    got = await collect_review_result(
        _stream([AgentChunk(kind="result", result=payload)])
    )
    assert got == payload


async def test_collect_ignores_delta_and_status() -> None:
    payload = {"verdict": "approved", "comments": []}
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
        AgentChunk(kind="result", result={"verdict": "approved"}),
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
        AgentChunk(kind="result", result={"verdict": "approved"}),
        AgentChunk(kind="result", result={"verdict": "approved"}),
    ]
    with pytest.raises(DomainError, match="Review produced multiple results"):
        await collect_review_result(_stream(chunks))


# ── parse_review_result: hợp đồng lắp ghép (P10-008C) ────────────────


def test_parse_valid_payload_returns_review() -> None:
    review = parse_review_result(_VALID_PAYLOAD, iteration=0)
    assert isinstance(review, Review)


def test_parse_signature_requires_keyword_iteration() -> None:
    """`iteration` là keyword-only và KHÔNG có default → caller buộc phải cấp."""
    params = inspect.signature(parse_review_result).parameters
    assert params["iteration"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["iteration"].default is inspect.Parameter.empty


def test_parse_reviewer_uses_model_default() -> None:
    review = parse_review_result(_VALID_PAYLOAD, iteration=0)
    assert review.reviewer is AgentName.CODEX


def test_parse_generates_id() -> None:
    review = parse_review_result(_VALID_PAYLOAD, iteration=0)
    assert review.id
    assert len(review.id) == 32  # uuid4().hex
    assert review.id.isalnum()


def test_parse_ids_are_unique_across_calls() -> None:
    ids = {parse_review_result(_VALID_PAYLOAD, iteration=0).id for _ in range(50)}
    assert len(ids) == 50


def test_parse_created_at_is_utc_aware() -> None:
    review = parse_review_result(_VALID_PAYLOAD, iteration=0)
    assert review.created_at.tzinfo is not None
    assert review.created_at.utcoffset() == UTC.utcoffset(None)


def test_parse_created_at_is_now() -> None:
    before = datetime.now(UTC)
    review = parse_review_result(_VALID_PAYLOAD, iteration=0)
    after = datetime.now(UTC)
    assert before <= review.created_at <= after


def test_parse_propagates_caller_iteration() -> None:
    for iteration in (0, 1, 7):
        review = parse_review_result(_VALID_PAYLOAD, iteration=iteration)
        assert review.iteration == iteration


def test_parse_copies_verdict() -> None:
    review = parse_review_result(_VALID_PAYLOAD, iteration=0)
    assert review.verdict is ReviewVerdict.APPROVED


def test_parse_changes_requested_verdict() -> None:
    payload = {"verdict": "changes_requested", "comments": [{"body": "fix", "severity": "block"}]}
    review = parse_review_result(payload, iteration=1)
    assert review.verdict is ReviewVerdict.CHANGES_REQUESTED


def test_parse_copies_comments() -> None:
    review = parse_review_result(_VALID_PAYLOAD, iteration=0)
    assert [c.severity for c in review.comments] == ["info", "warn"]
    assert [c.body for c in review.comments] == ["looks good", "tighten this"]
    assert review.comments[1].file == "src/x.py"
    assert review.comments[1].line == 10
    assert review.comments[0].file is None
    assert review.comments[0].line is None


def test_parse_empty_comments_ok() -> None:
    review = parse_review_result({"verdict": "approved", "comments": []}, iteration=0)
    assert review.comments == []


def test_parse_omitted_comments_ok() -> None:
    """Không có nhận xét = review sạch, không phải payload hỏng."""
    review = parse_review_result({"verdict": "approved"}, iteration=0)
    assert review.comments == []


# ── metadata do agent gửi phải bị bỏ qua ─────────────────────────────


def test_parse_ignores_agent_supplied_id() -> None:
    payload = {**_VALID_PAYLOAD, "id": "agent-made-this-up"}
    assert parse_review_result(payload, iteration=0).id != "agent-made-this-up"


def test_parse_ignores_agent_supplied_iteration() -> None:
    payload = {**_VALID_PAYLOAD, "iteration": 99}
    assert parse_review_result(payload, iteration=3).iteration == 3


def test_parse_ignores_agent_supplied_created_at() -> None:
    payload = {**_VALID_PAYLOAD, "created_at": "1999-01-01T00:00:00Z"}
    review = parse_review_result(payload, iteration=0)
    assert review.created_at.year != 1999


def test_parse_ignores_agent_supplied_reviewer() -> None:
    payload = {**_VALID_PAYLOAD, "reviewer": "claude"}
    assert parse_review_result(payload, iteration=0).reviewer is AgentName.CODEX


def test_parse_ignores_unknown_extra_keys() -> None:
    payload = {**_VALID_PAYLOAD, "type": "review", "confidence": 0.9, "notes": "hi"}
    review = parse_review_result(payload, iteration=0)
    assert review.verdict is ReviewVerdict.APPROVED


# ── lỗi: luôn DomainError, không rò Pydantic ─────────────────────────


def test_parse_missing_verdict_wrapped() -> None:
    with pytest.raises(DomainError, match="Invalid review payload:"):
        parse_review_result({"comments": []}, iteration=0)


def test_parse_bad_verdict_wrapped() -> None:
    with pytest.raises(DomainError, match="Invalid review payload:"):
        parse_review_result({"verdict": "not_a_verdict", "comments": []}, iteration=0)


def test_parse_none_verdict_wrapped() -> None:
    with pytest.raises(DomainError, match="Invalid review payload:"):
        parse_review_result({"verdict": None, "comments": []}, iteration=0)


def test_parse_malformed_comment_missing_body_wrapped() -> None:
    payload = {"verdict": "approved", "comments": [{"severity": "info"}]}
    with pytest.raises(DomainError, match="Invalid review payload:"):
        parse_review_result(payload, iteration=0)


def test_parse_malformed_comment_bad_severity_wrapped() -> None:
    payload = {"verdict": "approved", "comments": [{"body": "x", "severity": "nope"}]}
    with pytest.raises(DomainError, match="Invalid review payload:"):
        parse_review_result(payload, iteration=0)


def test_parse_comments_not_a_list_wrapped() -> None:
    with pytest.raises(DomainError, match="Invalid review payload:"):
        parse_review_result({"verdict": "approved", "comments": "nope"}, iteration=0)


def test_parse_empty_payload_wrapped() -> None:
    with pytest.raises(DomainError, match="Invalid review payload:"):
        parse_review_result({}, iteration=0)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"comments": []},
        {"verdict": "nope"},
        {"verdict": None},
        {"verdict": "approved", "comments": "x"},
        {"verdict": "approved", "comments": [{"severity": "info"}]},
        {"verdict": "approved", "comments": [{"body": "x", "severity": "huge"}]},
    ],
)
def test_parse_never_leaks_validation_error(payload: dict[str, object]) -> None:
    """Mọi payload hỏng → DomainError, KHÔNG bao giờ là ValidationError."""
    with pytest.raises(DomainError) as excinfo:
        parse_review_result(payload, iteration=0)
    assert not isinstance(excinfo.value, ValidationError)


def test_parse_error_message_carries_pydantic_detail() -> None:
    with pytest.raises(DomainError) as excinfo:
        parse_review_result({"verdict": "approved", "comments": [{}]}, iteration=0)
    assert "body" in str(excinfo.value)


def test_parse_chains_original_validation_error() -> None:
    """`raise ... from exc` giữ nguyên nguyên nhân gốc cho debug."""
    with pytest.raises(DomainError) as excinfo:
        parse_review_result({}, iteration=0)
    assert isinstance(excinfo.value.__cause__, ValidationError)


def test_parse_does_not_mutate_input_payload() -> None:
    payload: dict[str, object] = {**_VALID_PAYLOAD, "id": "x"}
    snapshot = {**payload}
    parse_review_result(payload, iteration=0)
    assert payload == snapshot
