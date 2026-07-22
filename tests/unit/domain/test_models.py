"""Unit tests cho domain/models.py phần 1 (P2-003).

Phủ: round-trip model_validate(model_dump()) cho cả 8 model; default tài liệu;
required-nullable phải fail khi thiếu và accept khi None tường minh; severity sai
phải fail; và chưa có model P2-004 nào tồn tại.
"""

from datetime import datetime

import pytest
from pydantic import ValidationError

from agent_loop.domain import models
from agent_loop.domain.enums import AgentName, ReviewVerdict
from agent_loop.domain.models import (
    CheckResult,
    CheckSpec,
    ContextStatus,
    Handoff,
    Plan,
    Review,
    ReviewComment,
    Task,
)

_NOW = datetime(2026, 7, 22, 12, 0, 0)


def _sample_task() -> Task:
    return Task(id="t1", title="T", detail="d")


def _sample_review() -> Review:
    return Review(
        id="r1",
        iteration=1,
        verdict=ReviewVerdict.APPROVED,
        comments=[ReviewComment(body="ok", severity="info")],
        created_at=_NOW,
    )


def _all_instances() -> list[object]:
    return [
        _sample_task(),
        Plan(summary="s", tasks=[_sample_task()]),
        ReviewComment(body="b", severity="warn"),
        _sample_review(),
        CheckSpec(name="lint", command=["ruff", "check", "."]),
        CheckResult(
            name="lint",
            command=["ruff"],
            exit_code=0,
            passed=True,
            stdout_tail="",
            stderr_tail="",
            duration_s=0.1,
        ),
        ContextStatus(
            agent=AgentName.CLAUDE,
            estimated_tokens=10,
            event_count=2,
            needs_checkpoint=False,
            needs_rotate=False,
            last_checkpoint_at=None,
        ),
        Handoff(
            session_id="s1",
            from_window=0,
            goal="g",
            summary="sum",
            open_tasks=[_sample_task()],
            last_review=None,
            created_at=_NOW,
        ),
    ]


@pytest.mark.parametrize("instance", _all_instances())
def test_round_trip(instance: object) -> None:
    """AC3: construct + model_validate(model_dump()) round-trip cho mọi model."""
    cls = type(instance)
    assert cls.model_validate(instance.model_dump()) == instance  # type: ignore[attr-defined]


def test_documented_defaults() -> None:
    """Default đúng tài liệu §5."""
    assert _sample_task().done is False
    assert Plan(summary="s", tasks=[]).created_by == AgentName.CODEX
    assert CheckSpec(name="c", command=["x"]).required is True
    assert _sample_review().reviewer == AgentName.CODEX
    rc = ReviewComment(body="b", severity="info")
    assert rc.file is None and rc.line is None


def test_required_nullable_fails_when_omitted() -> None:
    """last_checkpoint_at / last_review không có default → thiếu là lỗi."""
    with pytest.raises(ValidationError):
        ContextStatus(
            agent=AgentName.CODEX,
            estimated_tokens=0,
            event_count=0,
            needs_checkpoint=False,
            needs_rotate=False,
        )  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        Handoff(
            session_id="s",
            from_window=0,
            goal="g",
            summary="s",
            open_tasks=[],
            created_at=_NOW,
        )  # type: ignore[call-arg]


def test_required_nullable_accepts_explicit_none() -> None:
    """Truyền None tường minh thì hợp lệ."""
    cs = ContextStatus(
        agent=AgentName.CODEX,
        estimated_tokens=0,
        event_count=0,
        needs_checkpoint=False,
        needs_rotate=False,
        last_checkpoint_at=None,
    )
    assert cs.last_checkpoint_at is None
    ho = Handoff(
        session_id="s",
        from_window=0,
        goal="g",
        summary="s",
        open_tasks=[],
        last_review=None,
        created_at=_NOW,
    )
    assert ho.last_review is None


def test_invalid_severity_fails() -> None:
    with pytest.raises(ValidationError):
        ReviewComment(body="b", severity="fatal")  # type: ignore[arg-type]


def test_p2_004_models_absent() -> None:
    """Chưa triển khai model P2-004 trong file này."""
    for name in (
        "Artifact",
        "AgentSession",
        "TimelineNode",
        "Instruction",
        "WorkflowStep",
        "WorkflowDef",
        "WorkflowState",
        "Decision",
        "PolicyConfig",
        "PolicyDecision",
    ):
        assert not hasattr(models, name), f"{name} không nên tồn tại ở P2-003"
