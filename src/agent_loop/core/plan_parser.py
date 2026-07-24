"""Plan parser + result collector — Goal→Plan bridge (P5-003).

Hai hàm thuần, tách bạch trách nhiệm (Decision 6):

- `collect_plan_result(stream)`: tiêu thụ `AgentChunk` stream, trả về payload dict
  của **đúng một** `result` chunk. Chỉ đọc `kind="result"` (Decision 2); `error`
  chunk raise ngay (không nuốt lỗi); `delta`/`status` bị bỏ qua (không parse prose).
  Hợp đồng stream nghiêm (Decision 3): 0 result → lỗi "no result"; >1 → lỗi
  "multiple results".
- `parse_plan_result(result)`: validate payload thô thành `Plan` bằng
  `Plan.model_validate` **trực tiếp** (Decision 1 — payload đã đúng schema Plan,
  không wrapper/envelope/khóa "plan"). `ValidationError` được gói vào `DomainError`
  (Decision 4 — không rò rỉ exception Pydantic ra API công khai).

Không retry, không heuristic, không regex phục hồi (Decision 8). `core` → chỉ phụ
thuộc `domain` (Plan/errors) + `ports` (AgentChunk DTO) + stdlib.
"""

from collections.abc import AsyncIterator, Mapping

from pydantic import ValidationError

from ..domain.errors import DomainError
from ..domain.models import Plan
from ..ports import AgentChunk


async def collect_plan_result(stream: AsyncIterator[AgentChunk]) -> Mapping[str, object]:
    """Trả payload của đúng một `result` chunk; hợp đồng stream nghiêm (Decision 3).

    Chỉ xét `kind="result"` cho payload. `error` → raise ngay (Decision 2, không
    nuốt). `delta`/`status` bỏ qua. 0 result → "no result"; >1 → "multiple results".
    """
    result: Mapping[str, object] | None = None
    seen = 0
    async for chunk in stream:
        if chunk.kind == "error":
            raise DomainError(f"Planning agent error: {chunk.text}")
        if chunk.kind != "result":
            continue
        seen += 1
        if seen > 1:
            raise DomainError("Planning produced multiple results")
        if chunk.result is None:
            raise DomainError("Planning produced no result")
        result = chunk.result
    if result is None:
        raise DomainError("Planning produced no result")
    return result


def parse_plan_result(result: Mapping[str, object]) -> Plan:
    """Validate payload thô → `Plan` (Decision 1: model_validate trực tiếp).

    `ValidationError` gói vào `DomainError` (Decision 4). Không thêm/suy field
    ngoài schema Plan đã freeze.
    """
    try:
        return Plan.model_validate(dict(result))
    except ValidationError as exc:
        raise DomainError(f"Invalid plan payload: {exc}") from exc
