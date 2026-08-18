"""Wiring tests cho composition root (P1-009 smoke → P10-001 đầy đủ).

Phủ (approved test list):
- container build thành công; mọi dependency được wire.
- ĐÚNG MỘT EventBus dùng chung; Orchestrator publish vào đúng bus App subscribe.
- shared vs transient: shared trả cùng object, transient trả object mới.
- không singleton global, không cache ẩn (hai container độc lập).
- không forbidden import (container là nơi DUY NHẤT được chạm infra).
"""

import ast
import asyncio
import inspect
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_loop import container as container_module
from agent_loop.container import Container, build, build_resume_service
from agent_loop.core import policy_engine as policy_engine_module
from agent_loop.core.agent_session import AgentSessionRegistry
from agent_loop.core.artifact_manager import ArtifactManager
from agent_loop.core.check_runner import ShellCheckRunner
from agent_loop.core.config import AppConfig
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
from agent_loop.domain.enums import AgentName, Capability, EventType, PolicyAction, State
from agent_loop.domain.errors import DomainError, PolicyDenied
from agent_loop.domain.events import Event, make_event
from agent_loop.domain.models import CheckSpec, PolicyConfig
from agent_loop.ports import AgentAdapter, EventStore, ProcessRunner, StateRepository
from agent_loop.presentation.tui.app import AgentLoopApp
from agent_loop.presentation.tui.view_model import ViewModelBuilder

_WORKFLOW_YAML = """\
workflow:
  name: default
  version: "1.0"
  steps:
    - {name: planner,   agent: codex,  capability: plan,      prompt_id: planner}
    - {name: implement, agent: claude, capability: implement, prompt_id: implement}
    - {name: review,    agent: codex,  capability: review,    prompt_id: review}
"""

_SESSION_ID = "sid"

_TEMPLATES = Path(__file__).parents[2] / "src" / "agent_loop" / "templates"


def _project(tmp_path: Path) -> Path:
    """Scaffold tối thiểu: `.agent-loop/workflow.yaml`."""
    runtime = tmp_path / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "workflow.yaml").write_text(_WORKFLOW_YAML, encoding="utf-8")
    return tmp_path


def _container(tmp_path: Path) -> Container:
    return build(AppConfig(), _project(tmp_path))


# ── build + wiring ─────────────────────────────────────────────────────────
def test_build_returns_container(tmp_path: Path) -> None:
    container = build(AppConfig(), tmp_path)
    assert isinstance(container, Container)
    assert container.config == AppConfig()
    assert container.project_dir == tmp_path


def test_shared_io_seams_wired(tmp_path: Path) -> None:
    container = _container(tmp_path)
    assert isinstance(container.event_bus, EventBus)
    assert isinstance(container.workspace, WorkspaceManager)
    assert isinstance(container.process_runner, ProcessRunner)
    assert isinstance(container.event_store, EventStore)
    assert isinstance(container.state_repository, StateRepository)


def test_workspace_root_under_runtime_dir(tmp_path: Path) -> None:
    container = _container(tmp_path)
    assert container.workspace.root == tmp_path / ".agent-loop"


def test_every_collaborator_builder_returns_right_type(tmp_path: Path) -> None:
    c = _container(tmp_path)
    assert isinstance(c.build_event_bus(), EventBus)
    assert isinstance(c.build_prompt_manager(), PromptManager)
    assert isinstance(c.build_artifact_manager(_SESSION_ID), ArtifactManager)
    assert isinstance(c.build_workflow_engine(), WorkflowEngine)
    assert isinstance(c.build_decision_log(_SESSION_ID), DecisionLog)
    assert isinstance(c.build_policy_engine(), PolicyEngine)
    assert isinstance(c.build_planning_service(_SESSION_ID), PlanningService)
    assert isinstance(c.build_check_runner(), ShellCheckRunner)
    assert isinstance(c.build_review_loop(), ReviewLoop)
    assert isinstance(c.build_instruction_queue(), HumanInstructionQueue)
    assert isinstance(c.build_agent_session_registry(_SESSION_ID), AgentSessionRegistry)
    assert isinstance(c.build_context_manager(_SESSION_ID), ContextManager)
    assert isinstance(c.build_session_service(_SESSION_ID), SessionService)
    assert isinstance(c.build_orchestrator(_SESSION_ID), Orchestrator)
    assert isinstance(c.build_view_model_builder(), ViewModelBuilder)
    assert isinstance(c.build_app(), AgentLoopApp)


def test_adapters_wired_with_config_commands(tmp_path: Path) -> None:
    c = _container(tmp_path)
    codex = c.build_codex_adapter()
    claude = c.build_claude_adapter()
    assert isinstance(codex, AgentAdapter)
    assert isinstance(claude, AgentAdapter)
    assert codex.name is AgentName.CODEX
    assert claude.name is AgentName.CLAUDE
    assert codex.base_command == AppConfig().agents.codex.command
    assert claude.base_command == AppConfig().agents.claude.command


def test_agent_capabilities_from_adapters(tmp_path: Path) -> None:
    caps = _container(tmp_path).build_agent_capabilities()
    assert caps[AgentName.CODEX] == {
        Capability.PLAN,
        Capability.SPLIT,
        Capability.REVIEW,
    }
    assert caps[AgentName.CLAUDE] == {Capability.IMPLEMENT, Capability.TEST}


def test_workflow_def_loaded_and_validated(tmp_path: Path) -> None:
    defn = _container(tmp_path).build_workflow_def()
    assert [step.name for step in defn.steps] == ["planner", "implement", "review"]


def test_workflow_def_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(DomainError):
        build(AppConfig(), tmp_path).build_workflow_def()


def test_review_loop_limits_from_config(tmp_path: Path) -> None:
    config = AppConfig()
    config.limits.max_review_iterations = 7
    config.limits.max_check_retries = 5
    loop = Container(config, _project(tmp_path)).build_review_loop()
    assert loop._max_review_iterations == 7
    assert loop._max_check_retries == 5


def test_orchestrator_receives_shared_seams(tmp_path: Path) -> None:
    c = _container(tmp_path)
    orch = c.build_orchestrator(_SESSION_ID)
    assert orch._event_bus is c.event_bus
    assert orch._event_store is c.event_store
    assert orch._state_repo is c.state_repository
    assert orch._workspace is c.workspace
    assert orch._checks == list(c.config.checks)


def test_orchestrator_planner_and_reviewer_are_codex(tmp_path: Path) -> None:
    orch = _container(tmp_path).build_orchestrator(_SESSION_ID)
    assert orch._planner.name is AgentName.CODEX
    assert orch._reviewer.name is AgentName.CODEX
    assert orch._implementer.name is AgentName.CLAUDE


def test_session_service_wired_for_resume(tmp_path: Path) -> None:
    c = _container(tmp_path)
    service = c.build_session_service(_SESSION_ID)
    assert service.workspace is c.workspace
    assert service.state_repo is c.state_repository
    assert service._event_store is c.event_store
    assert service._context_manager is not None


def test_build_resume_service_still_wired(tmp_path: Path) -> None:
    service = build_resume_service(AppConfig(), tmp_path, _SESSION_ID)
    assert isinstance(service, SessionService)
    assert service._event_store is not None
    assert service._context_manager is not None


# ── policy_snapshot wiring (P10-012, DEF-2) ────────────────────────────────
#
# `PolicyEngine` và `SessionService` phải dùng CÙNG MỘT `PolicyConfig`: engine
# thực thi nó, service ghi nó vào `session.json`. Trước P10-012 service tự dựng
# `PolicyConfig()` nên hai bên lệch nhau khi `policy.yaml` khác default.

_POLICY_YAML = """\
policy:
  allow_git_commit: false
  allow_git_push: false
  allow_delete: false
  allow_network: false
  allow_shell: false
  allow_write_file: false
"""


def _project_with_policy(tmp_path: Path) -> Path:
    """Scaffold có `policy.yaml` deny-all (khác hoàn toàn default)."""
    project = _project(tmp_path)
    (project / ".agent-loop" / "policy.yaml").write_text(_POLICY_YAML, encoding="utf-8")
    return project


def test_session_service_receives_container_policy_config(tmp_path: Path) -> None:
    """Service nhận ĐÚNG object policy Container đã nạp (identity, không phải copy)."""
    c = _container(tmp_path)
    service = c.build_session_service()
    assert service._policy_config is c.policy_config


def test_session_service_policy_config_wired_for_resume_variant(tmp_path: Path) -> None:
    """Cả hai nhánh `build_session_service` (có/không session_id) đều được wire."""
    c = _container(tmp_path)
    assert c.build_session_service(_SESSION_ID)._policy_config is c.policy_config


def test_container_loads_policy_yaml_into_session_service(tmp_path: Path) -> None:
    """`policy.yaml` deny-all → service giữ đúng cờ đã nạp, không phải default."""
    c = build(AppConfig(), _project_with_policy(tmp_path))
    policy = c.build_session_service()._policy_config
    assert policy is not None
    assert policy.allow_shell is False
    assert policy.allow_write_file is False


def test_enforced_policy_and_session_service_policy_are_same_object(
    tmp_path: Path,
) -> None:
    """Chốt DEF-2: policy engine THỰC THI và policy service GHI là một."""
    c = build(AppConfig(), _project_with_policy(tmp_path))
    engine = c.build_policy_engine()
    service = c.build_session_service()
    assert engine._config is service._policy_config


def test_persisted_snapshot_matches_enforced_policy(tmp_path: Path) -> None:
    """End-to-end wiring: cờ trong `session.json` khớp quyết định của engine."""
    c = build(AppConfig(), _project_with_policy(tmp_path))
    session = asyncio.run(
        c.build_session_service().create("g", c.project_dir, c.config)
    )
    engine = c.build_policy_engine()
    assert session.policy_snapshot["allow_shell"] is False
    assert engine.check(PolicyAction.SHELL).allowed is False
    assert session.policy_snapshot["allow_shell"] == engine.check(
        PolicyAction.SHELL
    ).allowed


def test_snapshot_reflects_deny_all_not_defaults(tmp_path: Path) -> None:
    """Hồi quy trực tiếp: snapshot KHÔNG được rơi về `PolicyConfig()` default."""
    c = build(AppConfig(), _project_with_policy(tmp_path))
    session = asyncio.run(
        c.build_session_service().create("g", c.project_dir, c.config)
    )
    assert session.policy_snapshot != PolicyConfig().model_dump(mode="json")
    assert not any(session.policy_snapshot.values())


# ── một EventBus dùng chung ────────────────────────────────────────────────
def test_event_bus_builder_returns_same_instance(tmp_path: Path) -> None:
    c = _container(tmp_path)
    assert c.build_event_bus() is c.build_event_bus() is c.event_bus


def test_app_and_orchestrator_share_one_event_bus(tmp_path: Path) -> None:
    c = _container(tmp_path)
    app = c.build_app()
    orch = c.build_orchestrator(_SESSION_ID)
    assert app.event_bus is c.event_bus
    assert orch._event_bus is c.event_bus


def test_orchestrator_publish_reaches_app_subscriber(tmp_path: Path) -> None:
    """Orchestrator publish vào đúng bus App đọc → ViewModel của App cập nhật."""
    c = _container(tmp_path)
    app = c.build_app()
    orch = c.build_orchestrator(_SESSION_ID)
    event: Event = make_event(
        seq=1,
        session_id=_SESSION_ID,
        type=EventType.STATE_CHANGED,
        timestamp=datetime.now(UTC),
        payload={"src": "idle", "dst": "planning"},
    )

    async def scenario() -> None:
        async with app.run_test() as pilot:
            await orch._event_bus.publish(event)
            await pilot.pause()

    asyncio.run(scenario())
    assert app.view_model.phase is State.PLANNING
    assert [node.seq for node in app.view_model.timeline] == [1]


def test_two_containers_do_not_share_bus(tmp_path: Path) -> None:
    first = _container(tmp_path)
    second = _container(tmp_path)
    assert first.event_bus is not second.event_bus


# ── shared vs transient (no hidden cache) ──────────────────────────────────
def test_shared_builders_return_same_object(tmp_path: Path) -> None:
    c = _container(tmp_path)
    assert c.build_event_store() is c.build_event_store()
    assert c.build_state_repository() is c.build_state_repository()
    assert c.build_process_runner() is c.build_process_runner()
    assert c.build_workspace() is c.build_workspace()


def test_transient_builders_return_new_objects(tmp_path: Path) -> None:
    c = _container(tmp_path)
    assert c.build_prompt_manager() is not c.build_prompt_manager()
    assert c.build_instruction_queue() is not c.build_instruction_queue()
    assert c.build_view_model_builder() is not c.build_view_model_builder()
    assert c.build_orchestrator(_SESSION_ID) is not c.build_orchestrator(_SESSION_ID)
    assert c.build_app() is not c.build_app()


def test_no_module_level_singleton() -> None:
    """Không instance nào ở module level (chỉ class/def/import/hằng str)."""
    tree = ast.parse(inspect.getsource(container_module))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            assert isinstance(node.value, ast.Constant), (
                f"module-level non-constant assignment: {ast.dump(node)}"
            )


# ── forbidden imports / boundaries ─────────────────────────────────────────
def _imported_modules(module: object) -> set[str]:
    tree = ast.parse(inspect.getsource(module))  # type: ignore[arg-type]
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_container_does_not_import_cli_or_typer() -> None:
    """Composition root không phụ thuộc CLI/argparse (main/cli sở hữu entry)."""
    segments = {
        seg for module in _imported_modules(container_module) for seg in module.split(".")
    }
    for bad in ("typer", "cli", "argparse", "click"):
        assert bad not in segments, f"forbidden import present: {bad}"


def test_container_has_no_async_or_background_work() -> None:
    """Container chỉ dựng object: không asyncio, không gather/create_task."""
    tree = ast.parse(inspect.getsource(container_module))
    called: set[str] = set()
    for node in ast.walk(tree):
        assert not isinstance(node, ast.AsyncFunctionDef), "container must stay sync"
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                called.add(func.id)
            elif isinstance(func, ast.Attribute):
                called.add(func.attr)
    for bad in ("gather", "create_task", "run", "sleep"):
        assert bad not in called, f"forbidden call present: {bad}"


# ── policy.yaml loading (P10-007) ─────────────────────────────────────────


def _write_policy(project_dir: Path, text: str) -> Path:
    """Ghi thô `.agent-loop/policy.yaml` (cho phép YAML hỏng)."""
    runtime = project_dir / ".agent-loop"
    runtime.mkdir(parents=True, exist_ok=True)
    path = runtime / "policy.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_policy_file_uses_defaults(tmp_path: Path) -> None:
    """Project chưa `init` → default, KHÔNG crash (giữ hành vi cũ)."""
    container = build(AppConfig(), _project(tmp_path))
    assert container.policy_config == PolicyConfig()


def test_build_policy_engine_receives_loaded_config(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write_policy(project, "policy:\n  allow_shell: false\n")
    container = build(AppConfig(), project)
    engine = container.build_policy_engine()
    assert engine.check(PolicyAction.SHELL).allowed is False


def test_build_policy_engine_uses_container_policy_config(tmp_path: Path) -> None:
    """Engine phải dùng đúng `container.policy_config`, không dựng default mới."""
    project = _project(tmp_path)
    _write_policy(project, "policy:\n  allow_write_file: false\n")
    container = build(AppConfig(), project)
    assert container.policy_config.allow_write_file is False
    engine = container.build_policy_engine()
    assert engine.check(PolicyAction.WRITE_FILE).allowed is False


def test_policy_flags_all_load_from_file(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write_policy(
        project,
        "policy:\n"
        "  allow_git_commit: true\n"
        "  allow_git_push: true\n"
        "  allow_delete: true\n"
        "  allow_network: true\n"
        "  allow_shell: false\n"
        "  allow_write_file: false\n",
    )
    engine = build(AppConfig(), project).build_policy_engine()
    assert engine.check(PolicyAction.GIT_COMMIT).allowed is True
    assert engine.check(PolicyAction.GIT_PUSH).allowed is True
    assert engine.check(PolicyAction.DELETE).allowed is True
    assert engine.check(PolicyAction.NETWORK).allowed is True
    assert engine.check(PolicyAction.SHELL).allowed is False
    assert engine.check(PolicyAction.WRITE_FILE).allowed is False


def test_shipped_template_matches_defaults(tmp_path: Path) -> None:
    """Template đóng gói phải cho đúng giá trị như default (không đổi hành vi)."""
    project = _project(tmp_path)
    shutil.copy(_TEMPLATES / "policy.yaml", project / ".agent-loop" / "policy.yaml")
    assert build(AppConfig(), project).policy_config == PolicyConfig()


def test_malformed_policy_yaml_raises_domain_error(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write_policy(project, "policy:\n  allow_shell: [unclosed\n")
    with pytest.raises(DomainError, match="Invalid policy configuration:"):
        build(AppConfig(), project)


def test_invalid_policy_value_raises_domain_error(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write_policy(project, "policy:\n  allow_shell: not-a-bool\n")
    with pytest.raises(DomainError, match="Invalid policy configuration:"):
        build(AppConfig(), project)


def test_unknown_policy_field_raises_domain_error(tmp_path: Path) -> None:
    """`PolicyConfig` bỏ qua key lạ → loader phải tự bắt để không im lặng."""
    project = _project(tmp_path)
    _write_policy(project, "policy:\n  allow_shel: false\n")
    with pytest.raises(DomainError, match="Invalid policy configuration:"):
        build(AppConfig(), project)


def test_check_runner_denied_when_shell_disabled(tmp_path: Path) -> None:
    """ShellCheckRunner dùng engine của container → shell bị chặn."""
    project = _project(tmp_path)
    _write_policy(project, "policy:\n  allow_shell: false\n")
    container = build(AppConfig(), project)
    runner = container.build_check_runner()
    with pytest.raises(PolicyDenied):
        asyncio.run(
            runner.run_all(
                [CheckSpec(name="lint", command=["true"], required=True)],
                cwd=project,
            )
        )


def test_orchestrator_receives_loaded_policy(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _write_policy(project, "policy:\n  allow_shell: false\n")
    container = build(AppConfig(), project)
    orchestrator = container.build_orchestrator(_SESSION_ID)
    assert orchestrator._policy.check(PolicyAction.SHELL).allowed is False


def test_policy_engine_module_reads_no_files() -> None:
    """Engine freeze decision 2: KHÔNG import yaml/pathlib, KHÔNG đọc file."""
    tree = ast.parse(inspect.getsource(policy_engine_module))
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            seen.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            seen.add(node.module)
    joined = " ".join(seen)
    for bad in ("yaml", "pathlib", "config"):
        assert bad not in joined, f"PolicyEngine must not import {bad}"
