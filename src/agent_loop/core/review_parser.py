"""Review parser + result collector — Review→verdict bridge (P7-005A).

Hai hàm thuần, tách bạch trách nhiệm (mirror P5-003 `plan_parser`):

- `collect_review_result(stream)`: tiêu thụ `AgentChunk` stream, trả về payload dict
  của **đúng một** `result` chunk. Chỉ đọc `kind="result"`; `error` chunk raise ngay
  (không nuốt lỗi); `delta`/`status` bị bỏ qua (không parse prose). Hợp đồng stream
  nghiêm: 0 result → "no result"; >1 → "multiple results".
- `parse_review_result(result)`: validate payload thô thành `Review` bằng
  `Review.model_validate` **trực tiếp** (payload đã đúng schema Review — không
  wrapper/envelope/khóa "review"). `ValidationError` được gói vào `DomainError`
  (không rò rỉ exception Pydantic ra API công khai).

Không retry, không heuristic, không regex phục hồi. `core` → chỉ phụ thuộc `domain`
(Review/errors) + `ports` (AgentChunk DTO) + stdlib.
"""

from collections.abc import AsyncIterator, Mapping

from pydantic import ValidationError

from ..domain.errors import DomainError
from ..domain.models import Review
from ..ports import AgentChunk


async def collect_review_result(
    stream: AsyncIterator[AgentChunk],
) -> Mapping[str, object]:
    """Trả payload của đúng một `result` chunk; hợp đồng stream nghiêm.

    Chỉ xét `kind="result"` cho payload. `error` → raise ngay (không nuốt).
    `delta`/`status` bỏ qua. 0 result → "no result"; >1 → "multiple results".
    """
    result: Mapping[str, object] | None = None
    seen = 0
    async for chunk in stream:
        if chunk.kind == "error":
            raise DomainError(f"Review agent error: {chunk.text}")
        if chunk.kind != "result":
            continue
        seen += 1
        if seen > 1:
            raise DomainError("Review produced multiple results")
        if chunk.result is None:
            raise DomainError("Review produced no result")
        result = chunk.result
    if result is None:
        raise DomainError("Review produced no result")
    return result


def parse_review_result(result: Mapping[str, object]) -> Review:
    """Validate payload thô → `Review` (model_validate trực tiếp).

    `ValidationError` gói vào `DomainError`. Không thêm/suy field ngoài schema Review.
    """
    try:
        return Review.model_validate(dict(result))
    except ValidationError as exc:
        raise DomainError(f"Invalid review payload: {exc}") from exc
