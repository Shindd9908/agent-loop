"""Composition root — wiring toàn bộ ứng dụng (P1-009, P8-004, P10-001).

`Container` là nơi DUY NHẤT chương trình chạm concrete adapter + presentation
(§1.2/§11.2: wiring thủ công, không DI framework). Container chỉ **dựng object**:
không emit event, không mutate Session, không gọi agent, không chạy vòng lặp.

Phạm vi sở hữu (P10-001):
- **Shared per container** (đúng một instance, dùng chung cho cả graph):
  `EventBus`, `WorkspaceManager`, `ProcessRunner`, `EventStore`, `StateRepository`.
  Đây là điều kiện để "Orchestrator publish vào đúng bus mà App đọc".
- **Transient** (mỗi lần build là object mới): mọi collaborator stateless hoặc
  session-scoped (`ArtifactManager`, `DecisionLog`, `ContextManager`,
  `HumanInstructionQueue`, `Orchestrator`, `ViewModelBuilder`, `AgentLoopApp`…).

KHÔNG singleton global (không instance ở module level), KHÔNG cache ẩn (builder
transient luôn trả object mới), KHÔNG thêm port/model/enum/EventType.
"""

from pathlib import Path

from agent_loop.core.agent_session import AgentSessionRegistry
from agent_loop.core.artifact_manager import ArtifactManager
from agent_loop.core.check_runner import ShellCheckRunner
from agent_loop.core.config import AppConfig, PolicyLoader
from agent_loop.core.context_manager import ContextManager
from agent_loop.core.decision_log import DecisionLog
from agent_loop.core.event_bus import EventBus
from agent_loop.core.instruction_queue import HumanInstructionQueue
from agent_loop.core.orchestrator import Orchestrator
from agent_loop.core.planning_service import PlanningService
from agent_loop.core.policy_engine import PolicyEngine
from agent_loop.core.prompt_manager import PromptManager
from agent_loop.core.review_loop import ReviewLoop
from agent_loop.core.session_service import SessionService
from agent_loop.core.workflow_engine import WorkflowEngine
from agent_loop.core.workspace import WorkspaceManager
from agent_loop.domain.enums import AgentName, Capability
from agent_loop.domain.models import PolicyConfig, WorkflowDef
from agent_loop.infra.agents.claude_adapter import ClaudeAdapter
from agent_loop.infra.agents.codex_adapter import CodexAdapter
from agent_loop.infra.async_runner import AsyncProcessRunner
from agent_loop.infra.persistence.file_state_repo import FileStateRepository
from agent_loop.infra.persistence.jsonl_event_store import JsonlEventStore
from agent_loop.ports import AgentAdapter, EventStore, ProcessRunner, StateRepository
from agent_loop.presentation.tui.app import ActionCallback, AgentLoopApp, GoalCallback
from agent_loop.presentation.tui.view_model import ViewModelBuilder

_RUNTIME_DIR = ".agent-loop"
_PROMPTS_DIR = "prompts"


class Container:
    """Đồ thị phụ thuộc của một lần chạy: shared I/O seam + builder transient."""

    def __init__(self, config: AppConfig, project_dir: Path) -> None:
        self.config = config
        self.project_dir = project_dir
        # ── shared (đúng một instance cho cả graph) ─────────────────────────
        self.event_bus = EventBus()
        self.workspace = WorkspaceManager(root=project_dir / _RUNTIME_DIR)
        self.process_runner: ProcessRunner = AsyncProcessRunner()
        self.event_store: EventStore = JsonlEventStore(self.workspace)
        self.state_repository: StateRepository = FileStateRepository(self.workspace)
        # Policy đọc MỘT LẦN theo lifecycle của Container (P10-007): file hỏng phải
        # fail ngay lúc dựng graph, không phải giữa phiên. KHÔNG cache riêng.
        self.policy_config: PolicyConfig = PolicyLoader().load(project_dir, config)

    # ── shared builders (trả về instance dùng chung) ────────────────────────
    def build_event_bus(self) -> EventBus:
        """Bus DUY NHẤT: Orchestrator publish vào đây, App subscribe từ đây."""
        return self.event_bus

    def build_event_store(self) -> EventStore:
        return self.event_store

    def build_state_repository(self) -> StateRepository:
        return self.state_repository

    def build_process_runner(self) -> ProcessRunner:
        return self.process_runner

    def build_workspace(self) -> WorkspaceManager:
        """Cổng filesystem duy nhất (§12.2 #9) — dùng chung."""
        return self.workspace

    # ── stateless collaborator (transient) ─────────────────────────────────
    def build_prompt_manager(self) -> PromptManager:
        """Prompt lấy từ `<project_dir>/prompts/` (scaffold bởi `agent-loop init`)."""
        return PromptManager(self.project_dir / _PROMPTS_DIR)

    def build_workflow_engine(self) -> WorkflowEngine:
        return WorkflowEngine()

    def build_policy_engine(self) -> PolicyEngine:
        """PolicyEngine nhận `PolicyConfig` đã nạp từ `.agent-loop/<policy_file>`.

        Đọc file thuộc `PolicyLoader` (lớp config), KHÔNG thuộc engine — engine
        freeze ở decision 2 "chỉ nhận `PolicyConfig`". Thiếu file → default;
        file tồn tại mà hỏng → `DomainError` (P10-007).
        """
        return PolicyEngine(self.policy_config)

    def build_check_runner(self) -> ShellCheckRunner:
        return ShellCheckRunner(
            self.process_runner,
            self.build_policy_engine(),
            timeout_s=self.config.limits.check_timeout_s,
        )

    def build_review_loop(self) -> ReviewLoop:
        """Ngưỡng vòng lặp lấy từ `config.limits`."""
        return ReviewLoop(
            max_review_iterations=self.config.limits.max_review_iterations,
            max_check_retries=self.config.limits.max_check_retries,
        )

    def build_instruction_queue(self) -> HumanInstructionQueue:
        return HumanInstructionQueue()

    def build_view_model_builder(self) -> ViewModelBuilder:
        return ViewModelBuilder()

    # ── agent adapter (command từ config.yaml — Phụ lục A) ─────────────────
    def build_codex_adapter(self) -> AgentAdapter:
        """Codex = planner + reviewer; command từ `config.agents.codex.command`."""
        return CodexAdapter(
            self.process_runner, command=tuple(self.config.agents.codex.command)
        )

    def build_claude_adapter(self) -> AgentAdapter:
        """Claude = implementer; command từ `config.agents.claude.command`."""
        return ClaudeAdapter(
            self.process_runner, command=tuple(self.config.agents.claude.command)
        )

    def build_agent_capabilities(self) -> dict[AgentName, set[Capability]]:
        """Capability thực tế của adapter — đầu vào validate `workflow.yaml`."""
        return {
            adapter.name: set(adapter.capabilities)
            for adapter in (self.build_codex_adapter(), self.build_claude_adapter())
        }

    def build_workflow_def(self) -> WorkflowDef:
        """Load + validate `<project_dir>/.agent-loop/<workflow_file>` (fail sớm)."""
        path = self.workspace.root / self.config.workflow_file
        return self.build_workflow_engine().load(path, self.build_agent_capabilities())

    # ── session-scoped collaborator (transient) ────────────────────────────
    def build_artifact_manager(self, session_id: str) -> ArtifactManager:
        return ArtifactManager(self.workspace, session_id)

    def build_agent_session_registry(self, session_id: str) -> AgentSessionRegistry:
        return AgentSessionRegistry(session_id)

    def build_decision_log(self, session_id: str) -> DecisionLog:
        return DecisionLog(self.workspace, session_id)

    def build_context_manager(self, session_id: str) -> ContextManager:
        return ContextManager(
            workspace=self.workspace,
            artifacts=self.build_artifact_manager(session_id),
            registry=self.build_agent_session_registry(session_id),
            config=self.config.context,
        )

    def build_planning_service(self, session_id: str) -> PlanningService:
        return PlanningService(
            self.build_prompt_manager(), self.build_artifact_manager(session_id)
        )

    def build_session_service(self, session_id: str | None = None) -> SessionService:
        """`SessionService` cho create/load/resume.

        `resume` cần `ContextManager` (session-scoped) → truyền `session_id`.
        `create` chưa biết id trước khi gọi (id do `SessionService` cấp) → gọi
        không tham số; khi đó `context_manager=None` (chỉ `resume` cần nó).

        `policy_config` là policy HIỆU LỰC Container đã nạp (P10-012): cùng một
        object `PolicyEngine` nhận, nên `policy_snapshot` trong `session.json`
        khớp đúng policy được thực thi.
        """
        return SessionService(
            self.workspace,
            self.state_repository,
            event_store=self.event_store,
            context_manager=(
                self.build_context_manager(session_id)
                if session_id is not None
                else None
            ),
            policy_config=self.policy_config,
        )

    def build_orchestrator(self, session_id: str) -> Orchestrator:
        """Runtime loop headless: collaborator + 3 adapter + shared bus/persistence."""
        codex = self.build_codex_adapter()
        return Orchestrator(
            workflow_engine=self.build_workflow_engine(),
            workflow_def=self.build_workflow_def(),
            planning_service=self.build_planning_service(session_id),
            check_runner=self.build_check_runner(),
            review_loop=self.build_review_loop(),
            instruction_queue=self.build_instruction_queue(),
            policy=self.build_policy_engine(),
            decision_log=self.build_decision_log(session_id),
            prompts=self.build_prompt_manager(),
            artifacts=self.build_artifact_manager(session_id),
            workspace=self.workspace,
            event_store=self.event_store,
            state_repo=self.state_repository,
            event_bus=self.event_bus,
            planner=codex,
            implementer=self.build_claude_adapter(),
            reviewer=codex,
            checks=list(self.config.checks),
        )

    # ── presentation ───────────────────────────────────────────────────────
    def build_app(
        self,
        on_goal: GoalCallback | None = None,
        *,
        on_approve: ActionCallback | None = None,
        on_continue: ActionCallback | None = None,
        on_abort: ActionCallback | None = None,
        on_inject: GoalCallback | None = None,
    ) -> AgentLoopApp:
        """TUI đọc chung `event_bus` với Orchestrator; callback do caller sở hữu.

        Container là composition root DUY NHẤT dựng `AgentLoopApp` (P10-004): mọi
        callback WAITING_FOR_USER đi qua đây, `main` không tự `AgentLoopApp(...)`.
        """
        return AgentLoopApp(
            event_bus=self.event_bus,
            on_goal=on_goal,
            on_approve=on_approve,
            on_continue=on_continue,
            on_abort=on_abort,
            on_inject=on_inject,
        )


def build(config: AppConfig, project_dir: Path) -> Container:
    """Dựng composition root cho một `project_dir` (không I/O tại thời điểm này)."""
    return Container(config, project_dir)


def build_resume_service(
    config: AppConfig, project_dir: Path, session_id: str
) -> SessionService:
    """Wire `SessionService` đủ để `resume(session_id)` chạy (load-only, P8-004)."""
    return build(config, project_dir).build_session_service(session_id)
