"""DecisionLog — Spec Freeze append-only log (P6-002).

Decision Log biến quyết định đã chốt thành **bất biến chạy được** (§7B): mỗi
lifecycle transition **append một snapshot mới** vào `decisions.jsonl`; đọc =
fold latest-per-id. Không bao giờ rewrite/sửa dòng cũ (Decision 1). Thuần cấu
trúc dữ liệu governance — KHÔNG gọi agent, KHÔNG emit event (Decision 8), KHÔNG
chạy state machine, KHÔNG gate side-effect. Đó là Orchestrator/PolicyEngine.

Frozen decisions (P6-002):
1. Append-only; mọi transition append snapshot; đọc fold latest-per-id.
2. id bắt đầu 1; next id = max(existing)+1.
3. KHÔNG có is_frozen() (model không có topic).
4. Lifecycle hợp lệ: PROPOSED→ACCEPTED, PROPOSED→REJECTED, ACCEPTED→SUPERSEDED;
   REJECTED/SUPERSEDED là terminal; transition khác → DomainError.
5. supersede: cấp id mới, set supersedes, append old(SUPERSEDED) + new(ACCEPTED);
   không tin id/status của caller.
6. Đồng bộ (concrete collaborator như ArtifactManager).
7. `proposed_by`: `AgentName | Literal["user"]` (frozen model, không None).
9. Persist trực tiếp qua `WorkspaceManager.decisions_path()` (không ArtifactManager).
11. Tự tạo thư mục cha (không phụ thuộc SessionService).
12. Snapshot trùng KHỚP HỆT cho cùng id khi fold → DomainError (log hỏng).
13. KHÔNG import PromptManager/PlanningService/WorkflowEngine/PolicyEngine/Orchestrator.

Chỉ phụ thuộc `domain` (models/enums/errors) + core `WorkspaceManager` + stdlib.
"""

from datetime import UTC, datetime
from typing import Literal

from ..domain.enums import AgentName, DecisionStatus
from ..domain.errors import DomainError
from ..domain.models import Decision
from .workspace import WorkspaceManager


class DecisionLog:
    """Append-only Decision Log cho một session; fold latest-per-id khi đọc."""

    def __init__(self, workspace: WorkspaceManager, session_id: str) -> None:
        self._workspace = workspace
        self._session_id = session_id

    # ── mutations (mỗi thao tác append đúng snapshot mới) ────────────────
    def propose(
        self, title: str, detail: str, by: AgentName | Literal["user"]
    ) -> Decision:
        """Thêm một Decision PROPOSED mới (id = max+1); trả decision đã ghi."""
        folded = self._fold()
        new_id = self._next_id(folded)
        decision = Decision(
            id=new_id,
            title=title,
            detail=detail,
            status=DecisionStatus.PROPOSED,
            created_at=datetime.now(UTC),
            proposed_by=by,
        )
        self._append(decision)
        return decision

    def accept(self, decision_id: int) -> Decision:
        """PROPOSED → ACCEPTED (Decision 4); transition khác → DomainError."""
        return self._transition(
            decision_id, DecisionStatus.PROPOSED, DecisionStatus.ACCEPTED
        )

    def reject(self, decision_id: int) -> Decision:
        """PROPOSED → REJECTED (Decision 4); transition khác → DomainError."""
        return self._transition(
            decision_id, DecisionStatus.PROPOSED, DecisionStatus.REJECTED
        )

    def supersede(self, old_id: int, new: Decision) -> Decision:
        """ACCEPTED(old) → SUPERSEDED + append new(ACCEPTED) với id mới (Decision 5).

        Không tin `new.id`/`new.status`: log tự cấp id, set `supersedes=old_id`,
        status ACCEPTED. Lấy title/detail/proposed_by/created_at từ `new`.
        """
        folded = self._fold()
        old = self._require(folded, old_id)
        if old.status is not DecisionStatus.ACCEPTED:
            raise DomainError(
                f"Illegal decision transition for #{old_id}: "
                f"{old.status.value} -> superseded"
            )
        now = datetime.now(UTC)
        superseded_old = old.model_copy(
            update={"status": DecisionStatus.SUPERSEDED, "decided_at": now}
        )
        new_id = self._next_id(folded)
        new_decision = new.model_copy(
            update={
                "id": new_id,
                "status": DecisionStatus.ACCEPTED,
                "supersedes": old_id,
                "decided_at": now,
            }
        )
        self._append(superseded_old)
        self._append(new_decision)
        return new_decision

    # ── queries (fold latest-per-id) ─────────────────────────────────────
    def accepted(self) -> list[Decision]:
        """Tập ACCEPTED hiện hành (frozen set), sort theo id tăng dần."""
        return [
            d
            for d in self._sorted(self._fold())
            if d.status is DecisionStatus.ACCEPTED
        ]

    def all(self) -> list[Decision]:
        """Mọi decision (latest-per-id), mọi status, sort theo id tăng dần."""
        return self._sorted(self._fold())

    def as_prompt_context(self) -> str:
        """Render CHỈ accepted decisions (Decision 10), theo thứ tự id tất định.

        Không chèn chỉ thị SPEC_CHANGE_REQUIRED (đã nằm trong prompt template).
        Log rỗng / không có accepted → chuỗi rỗng.
        """
        lines = [f"#{d.id}: {d.title}\n{d.detail}".rstrip() for d in self.accepted()]
        return "\n\n".join(lines)

    # ── private ──────────────────────────────────────────────────────────
    def _transition(
        self, decision_id: int, expected: DecisionStatus, target: DecisionStatus
    ) -> Decision:
        folded = self._fold()
        current = self._require(folded, decision_id)
        if current.status is not expected:
            raise DomainError(
                f"Illegal decision transition for #{decision_id}: "
                f"{current.status.value} -> {target.value}"
            )
        updated = current.model_copy(
            update={"status": target, "decided_at": datetime.now(UTC)}
        )
        self._append(updated)
        return updated

    @staticmethod
    def _require(folded: dict[int, Decision], decision_id: int) -> Decision:
        decision = folded.get(decision_id)
        if decision is None:
            raise DomainError(f"Decision not found: #{decision_id}")
        return decision

    @staticmethod
    def _next_id(folded: dict[int, Decision]) -> int:
        return max(folded, default=0) + 1

    @staticmethod
    def _sorted(folded: dict[int, Decision]) -> list[Decision]:
        return [folded[i] for i in sorted(folded)]

    def _append(self, decision: Decision) -> None:
        path = self._workspace.decisions_path(self._session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(decision.model_dump_json() + "\n")

    def _fold(self) -> dict[int, Decision]:
        """Đọc decisions.jsonl → latest-per-id.

        Dòng trắng bỏ qua; JSON hỏng / Decision không hợp lệ → raise. Snapshot
        trùng KHỚP HỆT cho cùng id → DomainError (log hỏng, Decision 12).
        """
        path = self._workspace.decisions_path(self._session_id)
        if not path.exists():
            return {}
        latest: dict[int, Decision] = {}
        seen: dict[int, list[Decision]] = {}
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                decision = Decision.model_validate_json(line)
                prior = seen.setdefault(decision.id, [])
                if any(decision == existing for existing in prior):
                    raise DomainError(
                        f"Duplicate identical snapshot for decision #{decision.id}"
                    )
                prior.append(decision)
                latest[decision.id] = decision
        return latest
