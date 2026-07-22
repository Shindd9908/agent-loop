"""Domain models — entity thuần (§5). Phần 1/3 (P2-003): entity thực thi.

Không I/O, không async, không method. Chỉ phụ thuộc stdlib + pydantic +
`domain.enums` (giữ domain thuần theo §1.2). Phần 2 (P2-004) và phần 3 (P2-005)
sẽ nối thêm model vào file này.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from .enums import AgentName, ReviewVerdict


class Task(BaseModel):
    id: str
    title: str
    detail: str
    done: bool = False


class Plan(BaseModel):
    summary: str
    tasks: list[Task]
    created_by: AgentName = AgentName.CODEX


class ReviewComment(BaseModel):
    file: str | None = None
    line: int | None = None
    body: str
    severity: Literal["info", "warn", "block"]


class Review(BaseModel):
    id: str
    iteration: int
    reviewer: AgentName = AgentName.CODEX
    verdict: ReviewVerdict
    comments: list[ReviewComment]
    created_at: datetime


class CheckSpec(BaseModel):
    name: str
    command: list[str]
    required: bool = True


class CheckResult(BaseModel):
    name: str
    command: list[str]
    exit_code: int
    passed: bool
    stdout_tail: str
    stderr_tail: str
    duration_s: float


class ContextStatus(BaseModel):
    agent: AgentName
    estimated_tokens: int
    event_count: int
    needs_checkpoint: bool
    needs_rotate: bool
    last_checkpoint_at: datetime | None


class Handoff(BaseModel):
    session_id: str
    from_window: int
    goal: str
    summary: str
    open_tasks: list[Task]
    last_review: Review | None
    created_at: datetime
