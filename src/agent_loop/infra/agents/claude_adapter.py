"""ClaudeAdapter — BaseCliAdapter cho Claude (P4-004 khung, P10-009 transport thật).

P10-009: thay parser "mỗi dòng = 1 result" (khung P4-004) bằng **state machine
stream-json** đúng theo output đã capture:

- 1 dòng stdout = 1 JSON object; discriminator là key `type` ở top level, với
  `subtype` phân loại thêm cho `system`/`result`.
- `system{subtype:"init"}` mở stream; `system{subtype:"api_retry"}` lặp lại nhiều
  lần khi provider lỗi (thực đo: 10 lần) — tất cả là tiến trình, không phải kết quả.
- `assistant` mang `message.content` là LIST block: `{"type":"text"}` hoặc
  `{"type":"tool_use"}`. `user` mang block `tool_result`.
- Record kết thúc là `result{subtype:"success"}` với `is_error` + `result` (string).
  `is_error=True` vẫn đi kèm `subtype:"success"` — nên **`is_error` mới là cờ
  đáng tin**, không phải `subtype`.
- Kết quả cuối = `result` (string) của record `result`; string đó lại là JSON →
  phải `json.loads` tầng hai, giống Codex.

Text của các `assistant` trung gian hạ xuống `status` để giữ hợp đồng "đúng 1
result" của `collect_plan_result`/`collect_review_result`.

Caps cố định {IMPLEMENT,TEST}; `result` = dict JSON thô (KHÔNG validate thành
domain model); bỏ qua `context_refs`.
"""

import json
import re
from collections.abc import Iterable, Sequence

from ...domain.enums import AgentName, Capability
from ...ports import AgentChunk, AgentRequest, ProcessEvent, ProcessRunner
from .base_cli_adapter import BaseCliAdapter, CliInvocation

_CLAUDE_CAPABILITIES = frozenset({Capability.IMPLEMENT, Capability.TEST})

_DEFAULT_COMMAND = (
    "claude",
    "--print",
    "--output-format",
    "stream-json",
    "--verbose",
)

_RESULT = "result"
_ASSISTANT = "assistant"
_TEXT_BLOCK = "text"

# Fence bọc TRỌN chuỗi: ```[lang]\n …payload… \n``` (whitespace hai đầu cho phép).
# `\Z` neo cuối chuỗi nên prose sau fence KHÔNG khớp; DOTALL để payload đa dòng.
# Giống hệt `codex_adapter._FENCE`: cùng hành vi cho cả hai agent (P10-014).
_FENCE = re.compile(r"\A\s*```[^\n`]*\n(.*?)\n?```\s*\Z", re.DOTALL)
_FENCE_MARKER = "```"


class ClaudeAdapter(BaseCliAdapter):
    """Adapter Claude: build lệnh CLI + state machine stream-json → chunk."""

    def __init__(
        self,
        runner: ProcessRunner,
        *,
        command: Sequence[str] = _DEFAULT_COMMAND,
        timeout_s: float | None = None,
    ) -> None:
        super().__init__(
            runner=runner,
            _name=AgentName.CLAUDE,
            _capabilities=_CLAUDE_CAPABILITIES,
            base_command=list(command),
            timeout_s=timeout_s,
        )
        # State của MỘT lần invoke; reset trong build_invocation (xem _reset).
        self._seen_result = False

    # ── build lệnh ────────────────────────────────────────────────────
    def build_invocation(self, request: AgentRequest) -> CliInvocation:
        """Prompt qua stdin (KHÔNG vào argv). Reset state trước mỗi invoke."""
        self._reset()
        return CliInvocation(cmd=list(self.base_command), stdin=request.prompt)

    def _reset(self) -> None:
        """Xoá state để invoke trước không ảnh hưởng invoke sau."""
        self._seen_result = False

    # ── state machine stream-json ─────────────────────────────────────
    def handle_stdout(self, event: ProcessEvent) -> Iterable[AgentChunk]:
        """1 dòng stream-json → 0..n chunk. Không raise: lỗi thành `error` chunk."""
        line = event.line or ""
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            return [AgentChunk(kind="error", text=f"invalid JSON: {line!r}")]
        if not isinstance(record, dict):
            return [
                AgentChunk(
                    kind="error",
                    text=f"expected JSON object, got {type(record).__name__}",
                )
            ]
        return self._route(record)

    def _route(self, record: dict[str, object]) -> list[AgentChunk]:
        kind = record.get("type")
        if kind == _RESULT:
            return self._terminal(record)
        if kind == _ASSISTANT:
            return self._assistant(record)
        # system{init,api_retry} / user{tool_result} / type lạ → tiến trình.
        return [AgentChunk(kind="status", text=_summarize(record))]

    def _assistant(self, record: dict[str, object]) -> list[AgentChunk]:
        """Text của assistant trung gian → `status` (chỉ record `result` mới là result)."""
        text = _assistant_text(record)
        if text is None:
            return [AgentChunk(kind="status", text=_summarize(record))]
        return [AgentChunk(kind="status", text=text)]

    def _terminal(self, record: dict[str, object]) -> list[AgentChunk]:
        """Record `result`: parse tầng hai `result` string → đúng 1 `result` chunk.

        `is_error=True` là lỗi kể cả khi `subtype="success"` (thực đo: API 503 vẫn
        cho `subtype:"success"`). Result thứ hai trong cùng invoke → `error`.
        """
        if self._seen_result:
            return [AgentChunk(kind="error", text="multiple result records")]
        self._seen_result = True
        payload = record.get("result")
        if record.get("is_error") is True:
            return [AgentChunk(kind="error", text=_text_of(payload))]
        if not isinstance(payload, str):
            return [
                AgentChunk(
                    kind="error",
                    text=f"expected result string, got {type(payload).__name__}",
                )
            ]
        try:
            parsed = json.loads(_unfence(payload))
        except json.JSONDecodeError:
            return [AgentChunk(kind="error", text=f"invalid result JSON: {payload!r}")]
        if not isinstance(parsed, dict):
            return [
                AgentChunk(
                    kind="error",
                    text=f"expected result object, got {type(parsed).__name__}",
                )
            ]
        return [AgentChunk(kind="result", result=parsed)]


def _unfence(text: str) -> str:
    """Bỏ ĐÚNG một khối ```-fence bọc toàn bộ `text`; ngược lại trả nguyên trạng (P10-014).

    Bản sao có chủ đích của `codex_adapter._unfence`: hai adapter KHÔNG import
    nhau (ranh giới đã ghim bằng test), và một module dùng chung cho 12 dòng là
    phần thân thừa. Hành vi phải giống hệt — test song song ở cả hai file.

    Template đã cấm fence tường minh (P10-011) nhưng model thật vẫn đôi khi bọc
    ` ```json ` — DEF-4. Chỉ chấp nhận fence bao TRỌN chuỗi (cho phép whitespace
    hai đầu). KHÔNG phải markdown parser: prose trước/sau, hay nhiều khối fence,
    đều trả về nguyên trạng để `json.loads` từ chối như trước.
    """
    match = _FENCE.match(text)
    if match is None:
        return text
    inner = match.group(1)
    # Còn ``` bên trong ⇒ không phải MỘT khối duy nhất (vd hai block liền nhau).
    return text if _FENCE_MARKER in inner else inner


def _assistant_text(record: dict[str, object]) -> str | None:
    """Nối text của các block `type:"text"`; None nếu không có block text nào."""
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if not isinstance(content, list):
        return None
    texts = [
        block["text"]
        for block in content
        if isinstance(block, dict)
        and block.get("type") == _TEXT_BLOCK
        and isinstance(block.get("text"), str)
    ]
    return "".join(texts) if texts else None


def _text_of(value: object) -> str:
    """Chỉ nhận str; kiểu khác → chuỗi hoá để không mất thông tin lỗi."""
    return value if isinstance(value, str) else str(value)


def _summarize(record: dict[str, object]) -> str:
    """Nhãn status ngắn: `type` (+ `subtype` hoặc tên tool) — không dump cả record."""
    kind = _text_of(record.get("type"))
    subtype = record.get("subtype")
    if isinstance(subtype, str):
        return f"{kind}: {subtype}"
    tool = _tool_name(record)
    if tool is not None:
        return f"{kind}: {tool}"
    return kind


def _tool_name(record: dict[str, object]) -> str | None:
    """Tên tool của block `tool_use` đầu tiên (nếu có) — cho nhãn status dễ đọc."""
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if not isinstance(content, list):
        return None
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            name = block.get("name")
            if isinstance(name, str):
                return name
    return None
