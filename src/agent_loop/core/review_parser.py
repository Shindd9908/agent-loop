"""Review parser + result collector — Review→verdict bridge (P7-005A, P10-008C).

Hai hàm thuần, tách bạch trách nhiệm (mirror P5-003 `plan_parser`):

- `collect_review_result(stream)`: tiêu thụ `AgentChunk` stream, trả về payload dict
  của **đúng một** `result` chunk. Chỉ đọc `kind="result"`; `error` chunk raise ngay
  (không nuốt lỗi); `delta`/`status` bị bỏ qua (không parse prose). Hợp đồng stream
  nghiêm: 0 result → "no result"; >1 → "multiple results".
- `parse_review_result(result, *, iteration)`: validate **chỉ phần agent sở hữu**
  (`verdict` + `comments`) rồi tự lắp `Review`.

P10-008C — quyền sở hữu field (thay hợp đồng `Review.model_validate` trực tiếp của
P7-005A). Agent chỉ sở hữu ĐÁNH GIÁ, không sở hữu metadata điều phối:

| field      | nguồn                        |
|------------|------------------------------|
| verdict    | payload agent                |
| comments   | payload agent                |
| reviewer   | default của model (CODEX)    |
| id         | `uuid4().hex` sinh tại đây   |
| iteration  | caller truyền vào            |
| created_at | `datetime.now(UTC)`          |

Lý do: `id`/`iteration`/`created_at` là dữ liệu **audit**. Bắt model tự bịa ra chúng
làm bản ghi audit mất giá trị (id trùng, timestamp sai, iteration không khớp vòng lặp
mà Orchestrator đang đếm). Payload agent có gửi các khóa đó cũng bị **bỏ qua**.

Validate bằng `TypeAdapter` trên chính kiểu domain (`ReviewVerdict`,
`list[ReviewComment]`) — không thêm model/dataclass wrapper. `ValidationError` gói vào
`DomainError` (không rò rỉ exception Pydantic ra API công khai).

Không retry, không heuristic, không regex phục hồi. `core` → chỉ phụ thuộc `domain`
(Review/errors) + `ports` (AgentChunk DTO) + stdlib.
"""

from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from ..domain.enums import ReviewVerdict
from ..domain.errors import DomainError
from ..domain.models import Review, ReviewComment
from ..ports import AgentChunk

_VERDICT = TypeAdapter(ReviewVerdict)
_COMMENTS = TypeAdapter(list[ReviewComment])
_ERROR_PREFIX = "Invalid review payload:"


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


def parse_review_result(result: Mapping[str, object], *, iteration: int) -> Review:
    """Validate `verdict`/`comments` của agent → lắp `Review` với metadata cục bộ.

    `iteration` do caller (Orchestrator) cấp — nó là bên duy nhất biết vòng review
    hiện tại. `id`/`created_at` sinh tại đây. Mọi khóa khác trong `result` bị bỏ qua,
    kể cả khi agent tự gửi `id`/`iteration`/`created_at`.

    `ValidationError` gói vào `DomainError` — không rò Pydantic ra API công khai.
    """
    try:
        verdict = _VERDICT.validate_python(result.get("verdict"))
        # Thiếu `comments` = review không có nhận xét: hợp lệ, không phải payload hỏng.
        comments = _COMMENTS.validate_python(result.get("comments", []))
    except ValidationError as exc:
        raise DomainError(f"{_ERROR_PREFIX} {exc}") from exc
    return Review(
        id=uuid4().hex,
        iteration=iteration,
        verdict=verdict,
        comments=comments,
        created_at=datetime.now(UTC),
    )
