"""HumanInstructionQueue — FIFO instruction user inject giữa chừng (P7-004).

Concrete core collaborator (§1.1/§272): giữ hàng đợi FIFO in-memory các
`Instruction` user inject; Orchestrator quyết định *khi nào* drain + merge vào
prompt kế tiếp (ranh giới bước) → không gửi thẳng tới agent, không phá prompt
đang chạy. Component thuần in-memory, đồng bộ, deterministic (trừ id/created_at
bắt buộc theo model frozen).

Frozen decisions (P7-004):
- API: `enqueue(text) -> Instruction`; `drain() -> list[Instruction]`. Không method khác.
- `enqueue`: `text.strip()` rỗng → DomainError thông điệp cố định; giữ nguyên text
  gốc; `id=uuid4().hex`, `created_at=datetime.now(UTC)`, `consumed_at=None`; append tail.
- `drain`: trả FIFO rồi clear; rỗng → []; KHÔNG set `consumed_at` (Orchestrator sở hữu
  timestamp merge thật).
- Trùng text cho phép; mỗi enqueue là Instruction riêng (id riêng); không dedup.
- KHÔNG đọc/ghi Session/pending_instructions, persist, emit event, render prompt,
  invoke agent, wait/block, tạo task, asyncio.Queue, poll, lock, retry.

Chỉ import `domain` (Instruction/DomainError) + stdlib datetime/UTC + uuid4.
"""

from datetime import UTC, datetime
from uuid import uuid4

from ..domain.errors import DomainError
from ..domain.models import Instruction


class HumanInstructionQueue:
    """Hàng đợi FIFO in-memory cho instruction user inject; drain ở ranh giới bước."""

    def __init__(self) -> None:
        self._items: list[Instruction] = []

    def enqueue(self, text: str) -> Instruction:
        """Tạo `Instruction` mới (id/created_at cấp tại đây), append tail, trả về.

        `text.strip()` rỗng → DomainError; text gốc giữ nguyên (không strip khi lưu).
        """
        if not text.strip():
            raise DomainError("Instruction text must not be empty")
        instruction = Instruction(
            id=uuid4().hex,
            text=text,
            created_at=datetime.now(UTC),
            consumed_at=None,
        )
        self._items.append(instruction)
        return instruction

    def drain(self) -> list[Instruction]:
        """Trả mọi instruction theo FIFO rồi clear hàng đợi; rỗng → []."""
        drained = self._items
        self._items = []
        return drained
