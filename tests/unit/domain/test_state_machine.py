"""Unit tests cho domain/state_machine.py (P2-007).

Phủ: mọi transition hợp lệ pass; mọi cặp bất hợp lệ (gồm self-transition, từ
terminal) raise IllegalTransition; is_terminal; can_transition/assert_transition;
IllegalTransition mang enum member; bảng TRANSITIONS bất biến (frozenset); module
thuần (không import core/infra/ports/... , không emit event, không đụng Session).
"""

import ast
import inspect
from pathlib import Path

import pytest

from agent_loop.domain import state_machine as sm_module
from agent_loop.domain.enums import State
from agent_loop.domain.errors import IllegalTransition
from agent_loop.domain.state_machine import (
    TRANSITIONS,
    assert_transition,
    can_transition,
    is_terminal,
)

# Ma trận hợp lệ mong đợi (§6 + §7B.3 + §7C.4, sau quyết định Q1: KHÔNG có IDLE→FAILED).
_EXPECTED: dict[State, set[State]] = {
    State.IDLE: {State.PLANNING},
    State.PLANNING: {State.IMPLEMENTING, State.WAITING_FOR_USER, State.FAILED},
    State.IMPLEMENTING: {State.CHECKING, State.WAITING_FOR_USER, State.FAILED},
    State.CHECKING: {State.REVIEWING, State.IMPLEMENTING, State.WAITING_FOR_USER, State.FAILED},
    State.REVIEWING: {State.DONE, State.IMPLEMENTING, State.WAITING_FOR_USER, State.FAILED},
    State.WAITING_FOR_USER: {
        State.PLANNING,
        State.CHECKING,
        State.REVIEWING,
        State.IMPLEMENTING,
        State.FAILED,
    },
    State.DONE: set(),
    State.FAILED: set(),
}

_ALLOWED_PAIRS = [(src, dst) for src, dsts in _EXPECTED.items() for dst in dsts]
_FORBIDDEN_PAIRS = [
    (src, dst)
    for src in State
    for dst in State
    if dst not in _EXPECTED[src]
]


def test_table_matches_expected_matrix() -> None:
    assert {src: set(dsts) for src, dsts in TRANSITIONS.items()} == _EXPECTED


@pytest.mark.parametrize(("src", "dst"), _ALLOWED_PAIRS)
def test_allowed_transitions(src: State, dst: State) -> None:
    assert can_transition(src, dst) is True
    assert_transition(src, dst)  # không raise


@pytest.mark.parametrize(("src", "dst"), _FORBIDDEN_PAIRS)
def test_forbidden_transitions(src: State, dst: State) -> None:
    assert can_transition(src, dst) is False
    with pytest.raises(IllegalTransition):
        assert_transition(src, dst)


@pytest.mark.parametrize("state", list(State))
def test_self_transitions_invalid(state: State) -> None:
    """Q2: mọi State.X → State.X là bất hợp lệ."""
    assert can_transition(state, state) is False
    with pytest.raises(IllegalTransition):
        assert_transition(state, state)


def test_idle_to_failed_forbidden() -> None:
    """Q1: IDLE → FAILED không được phép."""
    assert can_transition(State.IDLE, State.FAILED) is False
    with pytest.raises(IllegalTransition):
        assert_transition(State.IDLE, State.FAILED)


def test_terminal_states() -> None:
    assert is_terminal(State.DONE) is True
    assert is_terminal(State.FAILED) is True
    for state in State:
        if state not in (State.DONE, State.FAILED):
            assert is_terminal(state) is False


@pytest.mark.parametrize("terminal", [State.DONE, State.FAILED])
def test_no_transition_out_of_terminal(terminal: State) -> None:
    for dst in State:
        assert can_transition(terminal, dst) is False


def test_illegal_transition_carries_enum_members() -> None:
    with pytest.raises(IllegalTransition) as exc_info:
        assert_transition(State.PLANNING, State.REVIEWING)
    err = exc_info.value
    assert err.src is State.PLANNING
    assert err.dst is State.REVIEWING


def test_transition_table_is_immutable() -> None:
    """Q3: giá trị là frozenset → không mutate được."""
    for dsts in TRANSITIONS.values():
        assert isinstance(dsts, frozenset)
        with pytest.raises(AttributeError):
            dsts.add(State.FAILED)  # type: ignore[attr-defined]


def test_deterministic_repeated_calls() -> None:
    for _ in range(3):
        assert can_transition(State.IDLE, State.PLANNING) is True
        assert can_transition(State.IDLE, State.DONE) is False


def test_module_pure_imports_only_domain() -> None:
    """Không import core/infra/ports/persistence/services/CLI; không emit event."""
    source = inspect.getsource(sm_module)
    tree = ast.parse(source)
    modules: set[str] = set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
            names.update(alias.name for alias in node.names)
    forbidden = ("core", "infra", "ports", "persistence", "session_service", "cli")
    for mod in modules:
        assert not any(f in mod for f in forbidden), f"import bị cấm: {mod}"
    # không import/emit event, không chạm Session (kiểm tra tên đã import, không phải prose)
    assert "make_event" not in names
    assert "Event" not in names
    assert "Session" not in names


def test_p2_008_ports_absent() -> None:
    ports = Path(sm_module.__file__).parent.parent / "ports.py"
    assert not ports.exists(), "ports.py (P2-008) chưa được triển khai"
