"""PlanningService — luồng Goal→Plan (P5-003).

Điều phối các collaborator thuần thành một luồng planning (Decision 5, phạm vi
CHÍNH XÁC):

1. render prompt `planner` (PromptManager) với `goal` + `decisions`;
2. `require(agent, PLAN)` rồi `invoke` agent với `role=PLAN`;
3. `collect_plan_result` → payload của đúng một `result` chunk;
4. `parse_plan_result` → `Plan` (validate);
5. lưu **PLAN** artifact kèm `meta.prompt_version` (audit);
6. trả `Plan`.

KHÔNG mutate/save Session, KHÔNG emit Event, KHÔNG đổi workflow state (Decision 5
— thuộc Orchestrator/Phase sau). KHÔNG retry/heuristic (Decision 8). Chỉ lưu PLAN,
KHÔNG SPEC (Decision 7).

Phụ thuộc **port** `AgentAdapter` (Protocol, inject) — không import adapter cụ thể
→ không phá chiều `core`↛`infra`. PromptManager/ArtifactManager là collaborator
concrete cùng lớp `core`.
"""

from pathlib import Path

from ..domain.enums import ArtifactKind, Capability
from ..domain.models import Plan
from ..ports import AgentAdapter, AgentRequest, require
from .artifact_manager import ArtifactManager
from .plan_parser import collect_plan_result, parse_plan_result
from .prompt_manager import PromptManager

_PLANNER_TEMPLATE = "planner"


class PlanningService:
    """Chạy luồng Goal→Plan với một `AgentAdapter` có capability PLAN."""

    def __init__(self, prompts: PromptManager, artifacts: ArtifactManager) -> None:
        self.prompts = prompts
        self.artifacts = artifacts

    async def plan(
        self,
        agent: AgentAdapter,
        *,
        goal: str,
        decisions: str,
        working_dir: Path,
    ) -> Plan:
        """Goal→Plan: render → invoke(PLAN) → collect → validate → lưu PLAN → trả Plan."""
        require(agent, Capability.PLAN)
        prompt = self.prompts.render(_PLANNER_TEMPLATE, goal=goal, decisions=decisions)
        request = AgentRequest(
            role=Capability.PLAN,
            prompt=prompt,
            working_dir=working_dir,
        )
        result = await collect_plan_result(agent.invoke(request))
        plan = parse_plan_result(result)
        self.artifacts.save(
            ArtifactKind.PLAN,
            plan.model_dump_json(),
            iteration=0,
            meta={"prompt_version": self.prompts.version_of(_PLANNER_TEMPLATE)},
            produced_by=plan.created_by,
        )
        return plan
