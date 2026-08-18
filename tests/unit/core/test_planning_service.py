"""Unit tests cho PlanningService (P5-003) — dùng tmp_path + FakeAdapter.

Phủ luồng Goal→Plan deterministic offline (Decision 5, phạm vi chính xác):
happy path trả Plan hợp lệ + lưu đúng một PLAN artifact với meta.prompt_version;
`require()` chặn agent thiếu PLAN; payload hỏng → DomainError (gói ValidationError);
0/nhiều result chunk → lỗi hợp đồng stream; KHÔNG mutate/save Session, KHÔNG emit
Event, KHÔNG SPEC artifact (chỉ PLAN).
"""

from collections.abc import Sequence
from pathlib import Path

import pytest

from agent_loop.core.artifact_manager import ArtifactManager
from agent_loop.core.planning_service import PlanningService
from agent_loop.core.prompt_manager import PromptManager
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import AgentName, ArtifactKind, Capability
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import Plan
from agent_loop.infra.agents.fake_adapter import FakeAdapter
from agent_loop.ports import AgentChunk

_SHIPPED_PROMPTS = (
    Path(__file__).parents[3] / "src" / "agent_loop" / "templates" / "prompts"
)

_VALID_PLAN: dict[str, object] = {
    "summary": "do the thing",
    "tasks": [
        {"id": "t1", "title": "first", "detail": "do first"},
        {"id": "t2", "title": "second", "detail": "do second"},
    ],
}


def _service(tmp_path: Path) -> PlanningService:
    ws = WorkspaceManager(root=tmp_path / ".agent-loop")
    artifacts = ArtifactManager(ws, "sess1")
    prompts = PromptManager(_SHIPPED_PROMPTS)
    return PlanningService(prompts, artifacts)


def _codex(turns: Sequence[Sequence[AgentChunk]]) -> FakeAdapter:
    return FakeAdapter(
        turns,
        name=AgentName.CODEX,
        capabilities=frozenset({Capability.PLAN, Capability.SPLIT, Capability.REVIEW}),
    )


def _claude(turns: Sequence[Sequence[AgentChunk]]) -> FakeAdapter:
    return FakeAdapter(
        turns,
        name=AgentName.CLAUDE,
        capabilities=frozenset({Capability.IMPLEMENT, Capability.TEST}),
    )


async def test_happy_path_returns_valid_plan(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    agent = _codex([[AgentChunk(kind="result", result=dict(_VALID_PLAN))]])
    plan = await svc.plan(
        agent, goal="ship it", decisions="none", working_dir=tmp_path
    )
    assert isinstance(plan, Plan)
    assert plan.summary == "do the thing"
    assert [t.id for t in plan.tasks] == ["t1", "t2"]
    assert plan.created_by == AgentName.CODEX


async def test_persists_plan_artifact_with_prompt_version(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    agent = _codex([[AgentChunk(kind="result", result=dict(_VALID_PLAN))]])
    await svc.plan(agent, goal="g", decisions="d", working_dir=tmp_path)

    saved = svc.artifacts.list()
    assert len(saved) == 1
    art = saved[0]
    assert art.kind == ArtifactKind.PLAN
    assert art.ref == "plan.v1.0"
    assert art.iteration == 0
    assert art.meta["prompt_version"] == "1.1"
    # Content round-trips back into a Plan.
    reloaded = Plan.model_validate_json(art.path.read_text(encoding="utf-8"))
    assert reloaded == Plan.model_validate(dict(_VALID_PLAN))


async def test_only_plan_artifact_saved(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    agent = _codex([[AgentChunk(kind="result", result=dict(_VALID_PLAN))]])
    await svc.plan(agent, goal="g", decisions="d", working_dir=tmp_path)
    kinds = {a.kind for a in svc.artifacts.list()}
    assert kinds == {ArtifactKind.PLAN}


async def test_require_blocks_agent_without_plan(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    agent = _claude([[AgentChunk(kind="result", result=dict(_VALID_PLAN))]])
    with pytest.raises(DomainError):
        await svc.plan(agent, goal="g", decisions="d", working_dir=tmp_path)
    # No invoke happened → no artifact written.
    assert svc.artifacts.list() == []


async def test_invalid_payload_raises_domain_error(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    agent = _codex([[AgentChunk(kind="result", result={"summary": "no tasks"})]])
    with pytest.raises(DomainError, match="Invalid plan payload"):
        await svc.plan(agent, goal="g", decisions="d", working_dir=tmp_path)
    # Validation failed before persistence.
    assert svc.artifacts.list() == []


async def test_no_result_raises(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    agent = _codex([[AgentChunk(kind="delta", text="thinking")]])
    with pytest.raises(DomainError, match="Planning produced no result"):
        await svc.plan(agent, goal="g", decisions="d", working_dir=tmp_path)


async def test_multiple_results_raise(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    agent = _codex(
        [
            [
                AgentChunk(kind="result", result=dict(_VALID_PLAN)),
                AgentChunk(kind="result", result=dict(_VALID_PLAN)),
            ]
        ]
    )
    with pytest.raises(DomainError, match="Planning produced multiple results"):
        await svc.plan(agent, goal="g", decisions="d", working_dir=tmp_path)
