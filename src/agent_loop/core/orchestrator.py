"""Orchestrator — headless runtime loop điều phối luồng (P7-005C).

Trái tim runtime (§4/§6/§7): hỏi state machine bước kế → gate qua PolicyEngine →
gọi agent/checks qua collaborator → emit event (persist-before-act) → transition.
KHÔNG review code, KHÔNG quyết định kỹ thuật, KHÔNG định nghĩa quy trình (đó là
Codex / Claude / WorkflowEngine). Headless — không UI.

State machine (§6) là nguồn điều khiển vòng lặp (Ruling 2: WorkflowEngine
forward-only; state machine drive retry). Mỗi transition `assert_transition` +
emit `STATE_CHANGED{src,dst}` + persist + save TRƯỚC khi hành động kế.

Accepted rulings (P7-005C):
1. Event chưa có payload doc → `payload={}`. Chỉ giữ key doc: STATE_CHANGED{src,dst},
   POLICY_DENIED{action,reason}, SPEC_CHANGE_REQUIRED{detail}.
   **Sửa đổi (P12-001)**: thêm ba payload nữa để TUI có nguồn dữ liệu —
   PLAN_PRODUCED{summary,tasks}, CHECKS_RAN{results}, REVIEW_PRODUCED{verdict,
   iteration,comments}. Không có payload thì `ViewModel` (§4.2) buộc phải để
   `checks`/`review_issues` trung tính vĩnh viễn và không thể hiện plan, nên người
   dùng không thấy được thứ mình đang được hỏi để duyệt. Các event còn lại giữ
   nguyên `payload={}`. `results` là dump ĐẦY ĐỦ `CheckResult` (kể cả stdout/stderr
   tail đã cap 200 dòng ở ShellCheckRunner): event log là audit trail, nên nó giữ
   luôn output của check thay vì bản rút gọn khác với snapshot.
2. WorkflowEngine forward-only; state machine drive retry loop.
3. Đúng MỘT lần invoke implement/fix mỗi bước (không per Plan.task).
4. Review `spec` = `session.plan.summary`, fallback `session.goal`.
5. `enqueue_instruction` async: queue.enqueue → append event → publish → save.
6. POLICY_DENIED unreachable ở Phase 7 (AGENT_INVOKE luôn allow; SHELL gate trong runner).
7. CancelledError propagate nguyên trạng; lỗi khác theo bảng FAILED frozen.

Chỉ phụ thuộc domain + core collaborator + ports (AgentAdapter/EventStore/
StateRepository). KHÔNG import adapter cụ thể (R7).
"""

import asyncio
from datetime import UTC, datetime

from ..domain.enums import (
    AgentName,
    ArtifactKind,
    Capability,
    EventType,
    PolicyAction,
    State,
    StepStatus,
)
from ..domain.errors import DomainError, PolicyDenied
from ..domain.events import make_event
from ..domain.models import (
    CheckResult,
    CheckSpec,
    Instruction,
    Plan,
    Review,
    Session,
    WorkflowDef,
)
from ..domain.state_machine import assert_transition, can_transition, is_terminal
from ..ports import AgentAdapter, AgentRequest, EventStore, StateRepository, require
from .artifact_manager import ArtifactManager
from .check_runner import ShellCheckRunner
from .config import CheckConfig
from .decision_log import DecisionLog
from .event_bus import EventBus
from .instruction_queue import HumanInstructionQueue
from .planning_service import PlanningService
from .policy_engine import PolicyEngine
from .prompt_manager import PromptManager
from .review_loop import LoopDecision, ReviewLoop
from .review_parser import collect_review_result, parse_review_result
from .workflow_engine import WorkflowEngine
from .workspace import WorkspaceManager

_SPEC_CHANGE_TYPE = "spec_change_required"


class Orchestrator:
    """Runtime loop điều phối; state machine dẫn dắt, collaborator thực thi."""

    def __init__(
        self,
        *,
        workflow_engine: WorkflowEngine,
        workflow_def: WorkflowDef,
        planning_service: PlanningService,
        check_runner: ShellCheckRunner,
        review_loop: ReviewLoop,
        instruction_queue: HumanInstructionQueue,
        policy: PolicyEngine,
        decision_log: DecisionLog,
        prompts: PromptManager,
        artifacts: ArtifactManager,
        workspace: WorkspaceManager,
        event_store: EventStore,
        state_repo: StateRepository,
        event_bus: EventBus,
        planner: AgentAdapter,
        implementer: AgentAdapter,
        reviewer: AgentAdapter,
        checks: list[CheckConfig],
    ) -> None:
        self._workflow_engine = workflow_engine
        self._workflow_def = workflow_def
        self._planning_service = planning_service
        self._check_runner = check_runner
        self._review_loop = review_loop
        self._instruction_queue = instruction_queue
        self._policy = policy
        self._decision_log = decision_log
        self._prompts = prompts
        self._artifacts = artifacts
        self._workspace = workspace
        self._event_store = event_store
        self._state_repo = state_repo
        self._event_bus = event_bus
        self._planner = planner
        self._implementer = implementer
        self._reviewer = reviewer
        self._checks = checks
        self._next_seq = 1

    # ── public API ───────────────────────────────────────────────────────
    async def run(self, session: Session) -> Session:
        """Chạy vòng lặp tới terminal (DONE/FAILED) hoặc WAITING_FOR_USER; trả Session."""
        self._next_seq = await self._event_store.last_seq(session.id) + 1
        try:
            if session.state is State.IDLE:
                await self._emit(session, EventType.GOAL_SUBMITTED)
                await self._transition(session, State.PLANNING)
            while not is_terminal(session.state) and session.state is not State.WAITING_FOR_USER:
                if session.state is State.PLANNING:
                    await self._do_planning(session)
                elif session.state is State.IMPLEMENTING:
                    await self._do_implement(session)
                elif session.state is State.CHECKING:
                    await self._do_checks(session)
                elif session.state is State.REVIEWING:
                    await self._do_review(session)
                else:  # pragma: no cover - defensive; loop guard excludes others
                    break
        except asyncio.CancelledError:
            raise  # Ruling 7: propagate unchanged.
        except PolicyDenied as exc:
            # P10-013: deny phải để lại dấu vết TRƯỚC khi rơi vào đường lỗi chung,
            # nếu không audit trail chỉ thấy `error{}` trần (DEF-3). Bắt riêng vì
            # PolicyDenied là con của DomainError → phải đứng trước `except Exception`.
            await self._emit(
                session,
                EventType.POLICY_DENIED,
                payload={"action": exc.action.value, "reason": exc.reason},
            )
            await self._handle_fatal(session)
            if session.state is State.FAILED:
                return session
            raise
        except Exception:
            await self._handle_fatal(session)
            if session.state is State.FAILED:
                return session
            raise
        return session

    async def enqueue_instruction(self, session: Session, text: str) -> Instruction:
        """Enqueue instruction, sync snapshot, emit INSTRUCTION_ENQUEUED, save (Ruling 5)."""
        self._next_seq = await self._event_store.last_seq(session.id) + 1
        instruction = self._instruction_queue.enqueue(text)  # empty text → DomainError
        session.pending_instructions = [*session.pending_instructions, instruction]
        await self._emit(session, EventType.INSTRUCTION_ENQUEUED)
        await self._save(session)
        return instruction

    async def approve(self, session: Session) -> Session:
        """User approve ở WAITING_FOR_USER → IMPLEMENTING (§6 trigger `user_continue`).

        Bảng §6 chỉ định đúng một đích non-FAILED cho WAITING_FOR_USER, với guard
        "user approve/continue" — approve và `continue_` cùng dùng trigger đó.
        """
        return await self._resume_from_user(session, "approve")

    async def continue_(self, session: Session) -> Session:
        """User continue ở WAITING_FOR_USER → IMPLEMENTING (§6 trigger `user_continue`)."""
        return await self._resume_from_user(session, "continue_")

    async def abort(self, session: Session) -> Session:
        """User abort ở WAITING_FOR_USER → FAILED (§6 trigger `user_abort`).

        Hành động frozen của §6 là "emit ERROR(aborted)": emit USER_RESPONDED rồi
        ERROR trước khi transition (persist-before-act).
        """
        self._require_waiting(session, "abort")
        self._next_seq = await self._event_store.last_seq(session.id) + 1
        await self._emit(session, EventType.USER_RESPONDED)
        await self._emit(session, EventType.ERROR)
        await self._transition(session, State.FAILED)
        return session

    # ── user-action helpers ─────────────────────────────────────────────────
    async def _resume_from_user(self, session: Session, action: str) -> Session:
        """Emit USER_RESPONDED rồi transition WAITING_FOR_USER → IMPLEMENTING."""
        self._require_waiting(session, action)
        self._next_seq = await self._event_store.last_seq(session.id) + 1
        await self._emit(session, EventType.USER_RESPONDED)
        await self._transition(session, State.IMPLEMENTING)
        return session

    @staticmethod
    def _require_waiting(session: Session, action: str) -> None:
        """Raise DomainError (message deterministic) nếu không ở WAITING_FOR_USER."""
        if session.state is not State.WAITING_FOR_USER:
            raise DomainError(
                f"{action} requires state {State.WAITING_FOR_USER.value}, "
                f"got {session.state.value}"
            )

    # ── phase handlers ─────────────────────────────────────────────────────
    async def _do_planning(self, session: Session) -> None:
        self._policy.guard(PolicyAction.AGENT_INVOKE)
        plan = await self._planning_service.plan(
            self._planner,
            goal=session.goal,
            decisions=self._decision_log.as_prompt_context(),
            working_dir=session.project_dir,
        )
        session.plan = plan
        await self._emit(
            session,
            EventType.PLAN_PRODUCED,
            payload=_plan_payload(plan),
            agent=AgentName.CODEX,
        )
        await self._save(session)
        self._advance(session)
        if self._auto_accept_plan(session):
            await self._transition(session, State.IMPLEMENTING)
        else:
            await self._emit(session, EventType.USER_INPUT_REQUESTED)
            await self._transition(session, State.WAITING_FOR_USER)

    async def _do_implement(self, session: Session) -> None:
        prompt = await self._build_implement_prompt(session)
        self._policy.guard(PolicyAction.AGENT_INVOKE)
        spec_change = await self._invoke_implement(session, prompt)
        if spec_change is not None:
            await self._emit(
                session, EventType.SPEC_CHANGE_REQUIRED, payload={"detail": spec_change}
            )
            await self._transition(session, State.WAITING_FOR_USER)
            return
        await self._emit(session, EventType.IMPLEMENTATION_DONE, agent=AgentName.CLAUDE)
        await self._save(session)
        self._advance(session)
        await self._transition(session, State.CHECKING)

    async def _do_checks(self, session: Session) -> None:
        specs = [
            CheckSpec(name=c.name, command=c.command, required=c.required)
            for c in self._checks
        ]
        results = await self._check_runner.run_all(specs, cwd=session.project_dir)
        session.last_checks = results
        await self._emit(session, EventType.CHECKS_RAN, payload=_checks_payload(results))
        await self._save(session)
        decision = self._review_loop.evaluate_checks(
            list(zip(specs, results, strict=True)), check_retries=session.check_retries
        )
        if decision is LoopDecision.PROCEED:
            self._advance(session)
            await self._transition(session, State.REVIEWING)
        elif decision is LoopDecision.RETRY:
            session.check_retries += 1
            await self._save(session)
            await self._transition(session, State.IMPLEMENTING)
        else:  # ESCALATE
            await self._emit(session, EventType.USER_INPUT_REQUESTED)
            await self._transition(session, State.WAITING_FOR_USER)

    async def _do_review(self, session: Session) -> None:
        require(self._reviewer, Capability.REVIEW)
        self._policy.guard(PolicyAction.AGENT_INVOKE)
        instructions = await self._drain_and_merge(session)
        spec = session.plan.summary if session.plan is not None else session.goal
        prompt = self._prompts.render(
            "review",
            diff=self._workspace.git_diff(),
            spec=spec,
            decisions=self._decision_log.as_prompt_context(),
        )
        if instructions:
            prompt = f"{prompt}\n\n{instructions}"
        request = AgentRequest(
            role=Capability.REVIEW, prompt=prompt, working_dir=session.project_dir
        )
        result = await collect_review_result(self._reviewer.invoke(request))
        if result.get("type") == _SPEC_CHANGE_TYPE:
            await self._emit(
                session,
                EventType.SPEC_CHANGE_REQUIRED,
                payload={"detail": str(result.get("detail", ""))},
            )
            await self._transition(session, State.WAITING_FOR_USER)
            return
        review = parse_review_result(
            result,
            iteration=session.review_iteration,
        )
        session.reviews = [*session.reviews, review]
        self._artifacts.save(
            ArtifactKind.REVIEW,
            review.model_dump_json(),
            iteration=session.review_iteration,
            meta={"prompt_version": self._prompts.version_of("review")},
            produced_by=AgentName.CODEX,
        )
        await self._emit(
            session,
            EventType.REVIEW_PRODUCED,
            payload=_review_payload(review),
            agent=AgentName.CODEX,
        )
        await self._save(session)
        decision = self._review_loop.evaluate_review(
            review.verdict, review_iteration=session.review_iteration
        )
        if decision is LoopDecision.PROCEED:
            self._advance(session)
            await self._transition(session, State.DONE)
        elif decision is LoopDecision.RETRY:
            session.review_iteration += 1
            await self._save(session)
            await self._transition(session, State.IMPLEMENTING)
        else:  # ESCALATE
            await self._emit(session, EventType.USER_INPUT_REQUESTED)
            await self._transition(session, State.WAITING_FOR_USER)

    # ── agent-step helper ───────────────────────────────────────────────────
    async def _invoke_implement(self, session: Session, prompt: str) -> str | None:
        """Invoke implementer (IMPLEMENT); clean end = success. Trả detail nếu spec-change.

        Ignore delta/status; error chunk → DomainError; result mang
        `{"type":"spec_change_required","detail":...}` → trả detail (không apply).
        """
        require(self._implementer, Capability.IMPLEMENT)
        request = AgentRequest(
            role=Capability.IMPLEMENT, prompt=prompt, working_dir=session.project_dir
        )
        spec_change: str | None = None
        async for chunk in self._implementer.invoke(request):
            if chunk.kind == "error":
                raise DomainError(
                    f"{self._implementer.name.value} agent error: {chunk.text}"
                )
            if chunk.kind == "result" and chunk.result is not None:
                if chunk.result.get("type") == _SPEC_CHANGE_TYPE:
                    spec_change = str(chunk.result.get("detail", ""))
        return spec_change

    async def _build_implement_prompt(self, session: Session) -> str:
        """Render implement (lần đầu) hoặc fix (sau retry); merge instruction ở boundary."""
        decisions = self._decision_log.as_prompt_context()
        instructions = await self._drain_and_merge(session)
        if session.review_iteration == 0 and session.check_retries == 0:
            plan = session.plan
            base = self._prompts.render(
                "implement",
                task=_render_tasks(plan),
                plan=plan.summary if plan is not None else "",
                decisions=decisions,
            )
        else:
            base = self._prompts.render(
                "fix",
                review_comments=_render_review_comments(session),
                checks=_render_checks(session),
                decisions=decisions,
            )
        if instructions:
            base = f"{base}\n\n{instructions}"
        return base

    async def _drain_and_merge(self, session: Session) -> str:
        """Drain queue ở step boundary: stamp consumed_at, sync snapshot, emit MERGED."""
        drained = self._instruction_queue.drain()
        if not drained:
            return ""
        now = datetime.now(UTC)
        merged_text = "\n".join(i.text for i in drained)
        # Stamp consumed_at (Orchestrator sở hữu merge timestamp) trước khi xóa snapshot.
        for instruction in drained:
            instruction.consumed_at = now
        session.pending_instructions = []
        await self._emit(session, EventType.INSTRUCTION_MERGED)
        await self._save(session)
        return merged_text

    # ── event / transition / save helpers ───────────────────────────────────
    async def _emit(
        self,
        session: Session,
        event_type: EventType,
        *,
        payload: dict[str, object] | None = None,
        agent: AgentName | None = None,
    ) -> None:
        """Append rồi publish một event (persist-before-act); seq local tăng dần."""
        event = make_event(
            seq=self._next_seq,
            session_id=session.id,
            type=event_type,
            timestamp=datetime.now(UTC),
            agent=agent,
            payload=payload or {},
        )
        self._next_seq += 1
        await self._event_store.append(event)
        await self._event_bus.publish(event)

    async def _transition(self, session: Session, dst: State) -> None:
        """assert_transition → emit STATE_CHANGED{src,dst} → mutate state → save."""
        assert_transition(session.state, dst)  # raise IllegalTransition nếu bất hợp lệ
        await self._emit(
            session,
            EventType.STATE_CHANGED,
            payload={"src": session.state.value, "dst": dst.value},
        )
        session.state = dst
        await self._save(session)

    async def _save(self, session: Session) -> None:
        session.updated_at = datetime.now(UTC)
        await self._state_repo.save(session)

    async def _handle_fatal(self, session: Session) -> None:
        """Emit ERROR; nếu →FAILED hợp lệ (frozen matrix) thì transition, ngược lại save."""
        await self._emit(session, EventType.ERROR)
        if can_transition(session.state, State.FAILED):
            await self._transition(session, State.FAILED)
        else:
            await self._save(session)

    # ── workflow cursor (forward-only, advisory — Ruling 2) ─────────────────
    def _advance(self, session: Session) -> None:
        session.workflow_state = self._workflow_engine.advance(
            session.workflow_state, self._workflow_def, StepStatus.DONE
        )

    def _auto_accept_plan(self, session: Session) -> bool:
        limits = session.config_snapshot.get("limits")
        if isinstance(limits, dict):
            return bool(limits.get("auto_accept_plan", False))
        return False


# ── pure payload builders (ruling 1, P12-001) ──────────────────────────────
# Chỉ chuyển model → dict JSON-safe. KHÔNG lọc/rút gọn: `ViewModel` dựng lại đúng
# model từ payload, nên payload phải đủ field để `model_validate` chạy được.


def _plan_payload(plan: Plan) -> dict[str, object]:
    """PLAN_PRODUCED{summary,tasks} — đủ để dựng lại `Plan` ở read-model."""
    return {
        "summary": plan.summary,
        "tasks": [task.model_dump(mode="json") for task in plan.tasks],
    }


def _checks_payload(results: list[CheckResult]) -> dict[str, object]:
    """CHECKS_RAN{results} — dump đầy đủ `CheckResult` (tail đã cap ở runner)."""
    return {"results": [result.model_dump(mode="json") for result in results]}


def _review_payload(review: Review) -> dict[str, object]:
    """REVIEW_PRODUCED{verdict,iteration,comments} — đủ cho badge + ReviewPanel."""
    return {
        "verdict": review.verdict.value,
        "iteration": review.iteration,
        "comments": [comment.model_dump(mode="json") for comment in review.comments],
    }


# ── pure prompt-var renderers (deterministic, no I/O) ──────────────────────
def _render_tasks(plan: Plan | None) -> str:
    if plan is None:
        return ""
    return "\n".join(f"- {t.id}: {t.title}\n  {t.detail}" for t in plan.tasks)


def _render_review_comments(session: Session) -> str:
    if not session.reviews:
        return ""
    last: Review = session.reviews[-1]
    return "\n".join(
        f"[{c.severity}] {c.file or ''}:{c.line if c.line is not None else ''} {c.body}"
        for c in last.comments
    )


def _render_checks(session: Session) -> str:
    return "\n".join(
        f"{r.name}: {'PASS' if r.passed else 'FAIL'}" for r in session.last_checks
    )
