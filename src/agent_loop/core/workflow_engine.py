"""WorkflowEngine — quy trình-là-dữ-liệu, con trỏ bước thuần (P6-001).

Engine chỉ trả lời "chạy *bước nào* tiếp theo" (§7A.1): load + validate
`workflow.yaml`, và các thao tác con trỏ nguyên thủy. KHÔNG gọi agent, KHÔNG
emit event, KHÔNG chạy state machine (IDLE…DONE), KHÔNG chạm `Session` — đó là
Orchestrator (Phase 7). Đọc YAML trực tiếp từ `Path` được truyền vào (bootstrap,
Decision 10) — không qua WorkspaceManager.

Frozen decisions (P6-001):
1. `advance` KHÔNG diễn giải `step.on_fail`; engine chỉ có thao tác nguyên thủy
   `advance/retry/skip/pause/resume`. Policy là việc của Orchestrator.
2. Engine KHÔNG emit event.
3. `current`: cursor ≥ len(steps) → None; `paused=True` vẫn trả về step hiện tại.
4. `load`: parse → `validate_against` → raise `DomainError` nếu có bất kỳ lỗi nào.
5. KHÔNG mutate `WorkflowState` tại chỗ — mọi thao tác trả về `WorkflowState` mới.
6. `resume` chỉ bỏ cờ `paused`, trả state mới; KHÔNG tính lại cursor.
7. `workflow.yaml` bọc trong khóa gốc `workflow:`; engine unwrap thành
   `WorkflowDef` (KHÔNG sửa `WorkflowDef`).
8. `validate_against` thuộc `WorkflowEngine` (không nằm trong `WorkflowDef`).
9. KHÔNG validate prompt tồn tại; engine KHÔNG phụ thuộc PromptManager.
11. `WorkflowStep.agent` là bắt buộc — bỏ ghi chú "system step không agent" cũ.

Chỉ phụ thuộc `domain` (models/enums/errors) + stdlib + pyyaml. KHÔNG import
PromptManager, SessionService, ArtifactManager, EventStore, StateRepository,
state_machine, ports, hay WorkspaceManager (giữ chiều domain→core).
"""

from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import ValidationError

from ..domain.enums import AgentName, Capability, StepStatus
from ..domain.errors import DomainError
from ..domain.models import WorkflowDef, WorkflowState, WorkflowStep


class WorkflowEngine:
    """Cursor calculator + validator cho quy trình data-driven (stateless)."""

    # ── load + validate (khi khởi động, Decision 4/7/8) ─────────────────
    def load(
        self, path: Path, agents: dict[AgentName, set[Capability]]
    ) -> WorkflowDef:
        """Đọc `workflow.yaml` → unwrap khóa gốc `workflow:` → `WorkflowDef`.

        Parse → `validate_against`; bất kỳ lỗi validate nào → raise `DomainError`
        (fail sớm khi load, Decision 4). File thiếu / YAML hỏng / thiếu khóa gốc
        `workflow` → `DomainError` thông điệp tất định.
        """
        if not path.is_file():
            raise DomainError(f"Workflow file not found: {path}")
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise DomainError(f"Workflow YAML parse error: {exc}") from exc
        if not isinstance(data, dict) or "workflow" not in data:
            raise DomainError("Workflow YAML must have a root 'workflow' mapping")
        raw = data["workflow"]
        if not isinstance(raw, dict):
            raise DomainError("Workflow 'workflow' root must be a mapping")
        try:
            defn = WorkflowDef.model_validate(raw)
        except ValidationError as exc:
            raise DomainError(f"Invalid workflow definition: {exc}") from exc
        errors = self.validate_against(defn, agents)
        if errors:
            raise DomainError(f"Invalid workflow: {'; '.join(errors)}")
        return defn

    def validate_against(
        self, defn: WorkflowDef, agents: dict[AgentName, set[Capability]]
    ) -> list[str]:
        """Trả danh sách lỗi (đã sort — tất định); rỗng nghĩa là hợp lệ.

        Kiểm: có ≥1 step; không trùng tên step; agent tồn tại + capability khớp
        capability agent hiện có (capability↔agent). KHÔNG validate prompt tồn tại
        (Decision 9); KHÔNG validate thứ tự bước (chưa có spec/handler-registry —
        deferred, xem báo cáo).
        """
        errors: list[str] = []
        if not defn.steps:
            errors.append("workflow has no steps")

        seen: set[str] = set()
        dups: set[str] = set()
        for step in defn.steps:
            if step.name in seen:
                dups.add(step.name)
            seen.add(step.name)
        errors.extend(f"duplicate step name: {name}" for name in dups)

        for step in defn.steps:
            caps = agents.get(step.agent)
            if caps is None:
                errors.append(
                    f"step '{step.name}' references unknown agent: {step.agent.value}"
                )
            elif step.capability not in caps:
                errors.append(
                    f"step '{step.name}' requires capability "
                    f"'{step.capability.value}' which agent "
                    f"'{step.agent.value}' lacks"
                )
        return sorted(errors)

    # ── con trỏ (Decision 1/3/5/6) — mọi thao tác trả về state MỚI ──────
    def current(
        self, state: WorkflowState, defn: WorkflowDef
    ) -> WorkflowStep | None:
        """Step tại `cursor`; ngoài phạm vi → None. `paused` vẫn trả step (Decision 3)."""
        if state.cursor < 0 or state.cursor >= len(defn.steps):
            return None
        return defn.steps[state.cursor]

    def advance(
        self, state: WorkflowState, defn: WorkflowDef, outcome: StepStatus
    ) -> WorkflowState:
        """Ghi `outcome` cho step hiện tại rồi tiến cursor +1 (Decision 1: không đọc on_fail).

        Ngoài phạm vi (không có step hiện tại) → trả bản sao mới, không đổi.
        """
        step = self.current(state, defn)
        if step is None:
            return state.model_copy(deep=True)
        new_status = {**state.step_status, step.name: outcome}
        return state.model_copy(
            update={"step_status": new_status, "cursor": state.cursor + 1}, deep=True
        )

    def skip(self, state: WorkflowState, defn: WorkflowDef) -> WorkflowState:
        """Đánh dấu step hiện tại SKIPPED, tiến cursor +1."""
        step = self.current(state, defn)
        if step is None:
            return state.model_copy(deep=True)
        new_status = {**state.step_status, step.name: StepStatus.SKIPPED}
        return state.model_copy(
            update={"step_status": new_status, "cursor": state.cursor + 1}, deep=True
        )

    def retry(self, state: WorkflowState, defn: WorkflowDef) -> WorkflowState:
        """Tăng `step_retries` cho step hiện tại, đặt lại PENDING; cursor GIỮ NGUYÊN."""
        step = self.current(state, defn)
        if step is None:
            return state.model_copy(deep=True)
        new_retries = {
            **state.step_retries,
            step.name: state.step_retries.get(step.name, 0) + 1,
        }
        new_status = {**state.step_status, step.name: StepStatus.PENDING}
        return state.model_copy(
            update={"step_retries": new_retries, "step_status": new_status}, deep=True
        )

    def pause(self, state: WorkflowState) -> WorkflowState:
        """Đặt cờ `paused=True` (chỉ toggle cờ)."""
        return state.model_copy(update={"paused": True}, deep=True)

    def resume(self, state: WorkflowState) -> WorkflowState:
        """Bỏ cờ `paused` (Decision 6 — KHÔNG tính lại cursor)."""
        return state.model_copy(update={"paused": False}, deep=True)
