"""Unit tests cho WorkflowEngine (P6-001) — dùng tmp_path cho load.

Phủ (frozen decisions 1-11 + ràng buộc thêm):
- load: default workflow.yaml round-trip; unwrap khóa gốc `workflow:`; file thiếu /
  YAML hỏng / thiếu khóa gốc → DomainError; validate lỗi → DomainError (fail sớm).
- validate_against: rỗng step; trùng tên; agent lạ; capability↔agent mismatch;
  message sort tất định; workflow hợp lệ → [].
- current: step tại cursor; ngoài phạm vi → None; paused vẫn trả step (Decision 3).
- advance: ghi outcome + cursor+1, không đọc on_fail (Decision 1); ngoài phạm vi no-op.
- skip: SKIPPED + cursor+1. retry: retries+1, PENDING, cursor giữ nguyên.
- pause/resume: toggle cờ paused; resume không đụng cursor (Decision 6).
- immutability: state gốc không bị mutate (Decision 5).
"""

from pathlib import Path

import pytest

from agent_loop.core.workflow_engine import WorkflowEngine
from agent_loop.domain.enums import AgentName, Capability, StepStatus
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import WorkflowDef, WorkflowState, WorkflowStep

_SHIPPED_WORKFLOW = (
    Path(__file__).parents[3] / "src" / "agent_loop" / "templates" / "workflow.yaml"
)

_AGENTS: dict[AgentName, set[Capability]] = {
    AgentName.CODEX: {Capability.PLAN, Capability.SPLIT, Capability.REVIEW},
    AgentName.CLAUDE: {Capability.IMPLEMENT, Capability.TEST},
}


def _step(
    name: str,
    agent: AgentName = AgentName.CODEX,
    capability: Capability = Capability.PLAN,
) -> WorkflowStep:
    return WorkflowStep(name=name, agent=agent, capability=capability, prompt_id=name)


def _defn(*steps: WorkflowStep) -> WorkflowDef:
    return WorkflowDef(name="t", version="1.0", steps=list(steps))


def _state(cursor: int = 0, *, paused: bool = False) -> WorkflowState:
    return WorkflowState(
        workflow_name="t", workflow_version="1.0", cursor=cursor, paused=paused
    )


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


# ── load ─────────────────────────────────────────────────────────────


def test_load_shipped_default_workflow() -> None:
    defn = WorkflowEngine().load(_SHIPPED_WORKFLOW, _AGENTS)
    assert defn.name == "default"
    assert defn.version == "1.0"
    assert [s.name for s in defn.steps] == [
        "planner",
        "implement",
        "checks",
        "review",
        "fix",
    ]
    assert defn.steps[0].required_approval is True
    assert defn.steps[1].on_fail == "retry"
    assert defn.steps[1].max_retries == 2


def test_load_unwraps_workflow_root(tmp_path: Path) -> None:
    yaml_text = (
        "workflow:\n"
        "  name: mini\n"
        '  version: "1.0"\n'
        "  steps:\n"
        "    - {name: planner, agent: codex, capability: plan, prompt_id: planner}\n"
    )
    defn = WorkflowEngine().load(_write(tmp_path / "wf.yaml", yaml_text), _AGENTS)
    assert defn.name == "mini"
    assert len(defn.steps) == 1


def test_load_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(DomainError, match="Workflow file not found"):
        WorkflowEngine().load(tmp_path / "nope.yaml", _AGENTS)


def test_load_missing_root_key_raises(tmp_path: Path) -> None:
    yaml_text = 'name: x\nversion: "1.0"\nsteps: []\n'
    with pytest.raises(DomainError, match="root 'workflow' mapping"):
        WorkflowEngine().load(_write(tmp_path / "wf.yaml", yaml_text), _AGENTS)


def test_load_non_mapping_root_raises(tmp_path: Path) -> None:
    with pytest.raises(DomainError, match="'workflow' root must be a mapping"):
        WorkflowEngine().load(_write(tmp_path / "wf.yaml", "workflow: 42\n"), _AGENTS)


def test_load_malformed_yaml_raises(tmp_path: Path) -> None:
    with pytest.raises(DomainError, match="YAML parse error"):
        WorkflowEngine().load(_write(tmp_path / "wf.yaml", "workflow: [::\n"), _AGENTS)


def test_load_invalid_definition_raises(tmp_path: Path) -> None:
    # steps entry missing required 'agent' → pydantic ValidationError → DomainError
    yaml_text = (
        "workflow:\n"
        "  name: bad\n"
        '  version: "1.0"\n'
        "  steps:\n"
        "    - {name: planner, capability: plan, prompt_id: planner}\n"
    )
    with pytest.raises(DomainError, match="Invalid workflow definition"):
        WorkflowEngine().load(_write(tmp_path / "wf.yaml", yaml_text), _AGENTS)


def test_load_validation_error_raises(tmp_path: Path) -> None:
    # claude cannot plan → capability↔agent mismatch surfaced at load
    yaml_text = (
        "workflow:\n"
        "  name: bad\n"
        '  version: "1.0"\n'
        "  steps:\n"
        "    - {name: planner, agent: claude, capability: plan, prompt_id: planner}\n"
    )
    with pytest.raises(DomainError, match="Invalid workflow"):
        WorkflowEngine().load(_write(tmp_path / "wf.yaml", yaml_text), _AGENTS)


# ── validate_against ───────────────────────────────────────────────────


def test_validate_ok_returns_empty() -> None:
    defn = _defn(_step("planner", AgentName.CODEX, Capability.PLAN))
    assert WorkflowEngine().validate_against(defn, _AGENTS) == []


def test_validate_no_steps() -> None:
    errors = WorkflowEngine().validate_against(_defn(), _AGENTS)
    assert errors == ["workflow has no steps"]


def test_validate_duplicate_step_names() -> None:
    defn = _defn(
        _step("planner", AgentName.CODEX, Capability.PLAN),
        _step("planner", AgentName.CODEX, Capability.REVIEW),
    )
    errors = WorkflowEngine().validate_against(defn, _AGENTS)
    assert "duplicate step name: planner" in errors


def test_validate_unknown_agent() -> None:
    defn = _defn(_step("planner", AgentName.CODEX, Capability.PLAN))
    errors = WorkflowEngine().validate_against(defn, {AgentName.CLAUDE: set()})
    assert any("unknown agent: codex" in e for e in errors)


def test_validate_capability_mismatch() -> None:
    defn = _defn(_step("impl", AgentName.CODEX, Capability.IMPLEMENT))
    errors = WorkflowEngine().validate_against(defn, _AGENTS)
    assert any("requires capability 'implement'" in e for e in errors)


def test_validate_errors_are_sorted() -> None:
    defn = _defn(
        _step("zeta", AgentName.CODEX, Capability.IMPLEMENT),
        _step("alpha", AgentName.CLAUDE, Capability.PLAN),
    )
    errors = WorkflowEngine().validate_against(defn, _AGENTS)
    assert errors == sorted(errors)


# ── current ────────────────────────────────────────────────────────────


def test_current_returns_step_at_cursor() -> None:
    defn = _defn(_step("a"), _step("b"))
    assert WorkflowEngine().current(_state(cursor=1), defn) is defn.steps[1]


def test_current_past_end_returns_none() -> None:
    defn = _defn(_step("a"))
    assert WorkflowEngine().current(_state(cursor=1), defn) is None


def test_current_negative_cursor_returns_none() -> None:
    defn = _defn(_step("a"))
    assert WorkflowEngine().current(_state(cursor=-1), defn) is None


def test_current_paused_still_returns_step() -> None:
    defn = _defn(_step("a"))
    assert WorkflowEngine().current(_state(cursor=0, paused=True), defn) is defn.steps[0]


# ── advance ────────────────────────────────────────────────────────────


def test_advance_records_outcome_and_moves_cursor() -> None:
    defn = _defn(_step("a"), _step("b"))
    new = WorkflowEngine().advance(_state(cursor=0), defn, StepStatus.DONE)
    assert new.cursor == 1
    assert new.step_status == {"a": StepStatus.DONE}


def test_advance_does_not_interpret_on_fail() -> None:
    # even with FAILED outcome, advance just records + moves (Decision 1)
    defn = _defn(_step("a"), _step("b"))
    new = WorkflowEngine().advance(_state(cursor=0), defn, StepStatus.FAILED)
    assert new.cursor == 1
    assert new.step_status == {"a": StepStatus.FAILED}


def test_advance_past_end_is_noop_copy() -> None:
    defn = _defn(_step("a"))
    state = _state(cursor=1)
    new = WorkflowEngine().advance(state, defn, StepStatus.DONE)
    assert new.cursor == 1
    assert new.step_status == {}
    assert new is not state


def test_advance_does_not_mutate_input() -> None:
    defn = _defn(_step("a"), _step("b"))
    state = _state(cursor=0)
    WorkflowEngine().advance(state, defn, StepStatus.DONE)
    assert state.cursor == 0
    assert state.step_status == {}


# ── skip ───────────────────────────────────────────────────────────────


def test_skip_marks_skipped_and_moves() -> None:
    defn = _defn(_step("a"), _step("b"))
    new = WorkflowEngine().skip(_state(cursor=0), defn)
    assert new.cursor == 1
    assert new.step_status == {"a": StepStatus.SKIPPED}


def test_skip_past_end_noop() -> None:
    defn = _defn(_step("a"))
    new = WorkflowEngine().skip(_state(cursor=5), defn)
    assert new.cursor == 5
    assert new.step_status == {}


# ── retry ──────────────────────────────────────────────────────────────


def test_retry_increments_and_keeps_cursor() -> None:
    defn = _defn(_step("a"), _step("b"))
    new = WorkflowEngine().retry(_state(cursor=0), defn)
    assert new.cursor == 0
    assert new.step_retries == {"a": 1}
    assert new.step_status == {"a": StepStatus.PENDING}


def test_retry_accumulates() -> None:
    defn = _defn(_step("a"))
    eng = WorkflowEngine()
    once = eng.retry(_state(cursor=0), defn)
    twice = eng.retry(once, defn)
    assert twice.step_retries == {"a": 2}


def test_retry_does_not_mutate_input() -> None:
    defn = _defn(_step("a"))
    state = _state(cursor=0)
    WorkflowEngine().retry(state, defn)
    assert state.step_retries == {}


# ── pause / resume ─────────────────────────────────────────────────────


def test_pause_sets_flag() -> None:
    new = WorkflowEngine().pause(_state(cursor=2))
    assert new.paused is True
    assert new.cursor == 2


def test_resume_clears_flag_without_touching_cursor() -> None:
    new = WorkflowEngine().resume(_state(cursor=3, paused=True))
    assert new.paused is False
    assert new.cursor == 3


def test_pause_resume_do_not_mutate_input() -> None:
    state = _state(cursor=0, paused=False)
    WorkflowEngine().pause(state)
    assert state.paused is False
    paused = _state(cursor=0, paused=True)
    WorkflowEngine().resume(paused)
    assert paused.paused is True
