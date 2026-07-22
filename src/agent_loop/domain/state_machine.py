"""State machine — bảng transition hợp lệ (§6 + §7B.3 + §7C.4).

Thuần domain, deterministic, không side-effect: chỉ trả lời "cặp (src, dst) có
hợp lệ không". Guard nghiệp vụ (vd `iteration < max`) do orchestration tương lai
đánh giá — KHÔNG nằm ở đây. Không emit event, không đọc file/thời gian, không
chạm `Session`.

Bảng `TRANSITIONS` là "hiến pháp" của workflow: tập transition hợp lệ đóng. Thêm
hay bớt một cặp là thay đổi có kiểm soát (sửa bảng + test), không tùy tiện (§12.3).
"""

from typing import Final

from .enums import State
from .errors import IllegalTransition

# Bảng transition bất biến. IDLE chỉ tới PLANNING (không IDLE→FAILED, Q1).
# FAILED tới được từ mọi state active non-terminal (PLANNING/IMPLEMENTING/
# CHECKING/REVIEWING/WAITING_FOR_USER). DONE/FAILED là terminal (out-set rỗng).
TRANSITIONS: Final[dict[State, frozenset[State]]] = {
    State.IDLE: frozenset({State.PLANNING}),
    State.PLANNING: frozenset(
        {State.IMPLEMENTING, State.WAITING_FOR_USER, State.FAILED}
    ),
    State.IMPLEMENTING: frozenset(
        {State.CHECKING, State.WAITING_FOR_USER, State.FAILED}
    ),
    State.CHECKING: frozenset(
        {State.REVIEWING, State.IMPLEMENTING, State.WAITING_FOR_USER, State.FAILED}
    ),
    State.REVIEWING: frozenset(
        {State.DONE, State.IMPLEMENTING, State.WAITING_FOR_USER, State.FAILED}
    ),
    State.WAITING_FOR_USER: frozenset(
        {
            State.PLANNING,
            State.CHECKING,
            State.REVIEWING,
            State.IMPLEMENTING,
            State.FAILED,
        }
    ),
    State.DONE: frozenset(),
    State.FAILED: frozenset(),
}

_TERMINAL: Final[frozenset[State]] = frozenset({State.DONE, State.FAILED})


def is_terminal(state: State) -> bool:
    """True nếu `state` là terminal (DONE/FAILED) — không có transition ra."""
    return state in _TERMINAL


def can_transition(src: State, dst: State) -> bool:
    """True nếu chuyển từ `src` sang `dst` là hợp lệ theo TRANSITIONS.

    Self-transition (src == dst) luôn False (không state nào nằm trong out-set
    của chính nó).
    """
    return dst in TRANSITIONS[src]


def assert_transition(src: State, dst: State) -> None:
    """Raise IllegalTransition nếu (src, dst) không hợp lệ; ngược lại no-op."""
    if not can_transition(src, dst):
        raise IllegalTransition(src=src, dst=dst)
