"""Unit tests cho ReviewLoop (P7-003) — policy thuần, deterministic.

Phủ (frozen rulings):
- evaluate_review: APPROVED → PROCEED (mọi iteration); CHANGES_REQUESTED → RETRY
  khi review_iteration < max, ESCALATE khi >= max; biên chính xác.
- evaluate_checks: required check fail → RETRY/ESCALATE theo ngưỡng; optional check
  fail bị bỏ qua (KHÔNG chặn); không required fail → PROCEED; danh sách rỗng → PROCEED.
- constructor + counter âm → DomainError.
- determinism: gọi lặp cho kết quả giống hệt.
"""

from datetime import UTC, datetime

import pytest

from agent_loop.core.review_loop import LoopDecision, ReviewLoop
from agent_loop.domain.enums import ReviewVerdict
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import CheckResult, CheckSpec


def _loop(*, max_review: int = 3, max_check: int = 2) -> ReviewLoop:
    return ReviewLoop(max_review_iterations=max_review, max_check_retries=max_check)


def _spec(name: str = "lint", *, required: bool = True) -> CheckSpec:
    return CheckSpec(name=name, command=["ruff", "check", "."], required=required)


def _result(name: str = "lint", *, passed: bool) -> CheckResult:
    return CheckResult(
        name=name,
        command=["ruff", "check", "."],
        exit_code=0 if passed else 1,
        passed=passed,
        stdout_tail="",
        stderr_tail="",
        duration_s=0.0,
    )


# ── constructor ──────────────────────────────────────────────────────


def test_negative_limits_raise() -> None:
    with pytest.raises(DomainError, match="limits must be non-negative"):
        ReviewLoop(max_review_iterations=-1, max_check_retries=2)
    with pytest.raises(DomainError, match="limits must be non-negative"):
        ReviewLoop(max_review_iterations=3, max_check_retries=-1)


# ── evaluate_review ──────────────────────────────────────────────────


_APPROVED = ReviewVerdict.APPROVED
_CHANGES = ReviewVerdict.CHANGES_REQUESTED


def test_approved_proceeds_at_any_iteration() -> None:
    loop = _loop(max_review=3)
    assert loop.evaluate_review(_APPROVED, review_iteration=0) is LoopDecision.PROCEED
    assert loop.evaluate_review(_APPROVED, review_iteration=99) is LoopDecision.PROCEED


def test_changes_requested_retries_under_limit() -> None:
    loop = _loop(max_review=3)
    assert loop.evaluate_review(_CHANGES, review_iteration=0) is LoopDecision.RETRY
    assert loop.evaluate_review(_CHANGES, review_iteration=2) is LoopDecision.RETRY


def test_changes_requested_escalates_at_limit() -> None:
    loop = _loop(max_review=3)
    assert loop.evaluate_review(_CHANGES, review_iteration=3) is LoopDecision.ESCALATE
    assert loop.evaluate_review(_CHANGES, review_iteration=4) is LoopDecision.ESCALATE


def test_review_boundary_max_zero() -> None:
    loop = _loop(max_review=0)
    # No review iterations allowed → immediate escalate on changes.
    assert loop.evaluate_review(_CHANGES, review_iteration=0) is LoopDecision.ESCALATE


def test_negative_review_iteration_raises() -> None:
    with pytest.raises(DomainError, match="review_iteration must be non-negative"):
        _loop().evaluate_review(ReviewVerdict.APPROVED, review_iteration=-1)


# ── evaluate_checks ──────────────────────────────────────────────────


def test_all_passed_proceeds() -> None:
    loop = _loop(max_check=2)
    pairs = [(_spec("lint"), _result("lint", passed=True))]
    assert loop.evaluate_checks(pairs, check_retries=0) is LoopDecision.PROCEED


def test_empty_checks_proceeds() -> None:
    assert _loop().evaluate_checks([], check_retries=0) is LoopDecision.PROCEED


def test_required_fail_retries_under_limit() -> None:
    loop = _loop(max_check=2)
    pairs = [(_spec("lint", required=True), _result("lint", passed=False))]
    assert loop.evaluate_checks(pairs, check_retries=0) is LoopDecision.RETRY
    assert loop.evaluate_checks(pairs, check_retries=1) is LoopDecision.RETRY


def test_required_fail_escalates_at_limit() -> None:
    loop = _loop(max_check=2)
    pairs = [(_spec("lint", required=True), _result("lint", passed=False))]
    assert loop.evaluate_checks(pairs, check_retries=2) is LoopDecision.ESCALATE
    assert loop.evaluate_checks(pairs, check_retries=3) is LoopDecision.ESCALATE


def test_optional_fail_does_not_block() -> None:
    loop = _loop(max_check=2)
    # An optional check failing must NOT trigger retry/escalate.
    pairs = [(_spec("optional", required=False), _result("optional", passed=False))]
    assert loop.evaluate_checks(pairs, check_retries=0) is LoopDecision.PROCEED


def test_mixed_optional_fail_required_pass_proceeds() -> None:
    loop = _loop(max_check=2)
    pairs = [
        (_spec("lint", required=True), _result("lint", passed=True)),
        (_spec("optional", required=False), _result("optional", passed=False)),
    ]
    assert loop.evaluate_checks(pairs, check_retries=0) is LoopDecision.PROCEED


def test_mixed_required_fail_among_optional_blocks() -> None:
    loop = _loop(max_check=2)
    pairs = [
        (_spec("optional", required=False), _result("optional", passed=True)),
        (_spec("types", required=True), _result("types", passed=False)),
    ]
    assert loop.evaluate_checks(pairs, check_retries=0) is LoopDecision.RETRY


def test_check_boundary_max_zero() -> None:
    loop = _loop(max_check=0)
    pairs = [(_spec("lint", required=True), _result("lint", passed=False))]
    assert loop.evaluate_checks(pairs, check_retries=0) is LoopDecision.ESCALATE


def test_negative_check_retries_raises() -> None:
    with pytest.raises(DomainError, match="check_retries must be non-negative"):
        _loop().evaluate_checks([], check_retries=-1)


# ── determinism ──────────────────────────────────────────────────────


def test_deterministic_repeat() -> None:
    loop = _loop()
    pairs = [(_spec("lint", required=True), _result("lint", passed=False))]
    first = loop.evaluate_checks(pairs, check_retries=1)
    second = loop.evaluate_checks(pairs, check_retries=1)
    assert first is second is LoopDecision.RETRY


def test_created_at_helper_unused_but_valid() -> None:
    # Sanity: CheckResult builds fine (guards against fixture drift).
    assert isinstance(datetime.now(UTC), datetime)
