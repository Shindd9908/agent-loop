"""CodexAdapter — BaseCliAdapter cho Codex (P4-003 khung, P10-008B2 transport thật).

P10-008B2: thay parser "mỗi dòng = 1 result" (khung P4-003, chưa từng khớp CLI
thật) bằng **state machine JSONL** đúng theo output đã capture ở P10-008A:

- 1 dòng stdout = 1 JSON object; discriminator là key `type` ở top level.
- KHÔNG có record delta: text về nguyên khối trong `item.completed`.
- Kết quả cuối = `item.text` của `agent_message` **cuối cùng** trước record kết
  thúc turn; text đó lại là một JSON string → phải `json.loads` tầng hai.
- Một turn có thể phát NHIỀU `agent_message` (thực đo: 3). Chỉ cái cuối là
  `result`; các cái trước hạ xuống `status` để giữ hợp đồng "đúng 1 result" của
  `collect_plan_result`/`collect_review_result`.

Command mặc định `("codex","exec","--json","--skip-git-repo-check")`: `exec` +
`--json` là BẮT BUỘC (top-level `--json` bị CLI từ chối, JSONL chỉ có ở `exec`);
`--skip-git-repo-check` để chạy được trong project dir không phải git repo.

Caps cố định {PLAN,SPLIT,REVIEW}; `result` = dict JSON thô (KHÔNG validate thành
`Plan`/`Review` — parser domain sở hữu việc đó); bỏ qua `context_refs`.
"""

import json
import re
from collections.abc import Iterable, Sequence

from ...domain.enums import AgentName, Capability
from ...ports import AgentChunk, AgentRequest, ProcessEvent, ProcessRunner
from .base_cli_adapter import BaseCliAdapter, CliInvocation

_CODEX_CAPABILITIES = frozenset(
    {Capability.PLAN, Capability.SPLIT, Capability.REVIEW}
)

_DEFAULT_COMMAND = ("codex", "exec", "--json", "--skip-git-repo-check")
_SCHEMA_FLAG = "--output-schema"

# Record kết thúc turn (terminal) và các sub-type của `item`.
_TURN_COMPLETED = "turn.completed"
_TURN_FAILED = "turn.failed"
_ITEM_COMPLETED = "item.completed"
_TOP_LEVEL_ERROR = "error"
_ITEM_AGENT_MESSAGE = "agent_message"
_ITEM_ERROR = "error"

# Fence bọc TRỌN chuỗi: ```[lang]\n …payload… \n``` (whitespace hai đầu cho phép).
# `\Z` neo cuối chuỗi nên prose sau fence KHÔNG khớp; `(?s)` để payload đa dòng.
_FENCE = re.compile(r"\A\s*```[^\n`]*\n(.*?)\n?```\s*\Z", re.DOTALL)
_FENCE_MARKER = "```"


class CodexAdapter(BaseCliAdapter):
    """Adapter Codex: build lệnh CLI + state machine JSONL → chunk (không parse domain)."""

    def __init__(
        self,
        runner: ProcessRunner,
        *,
        command: Sequence[str] = _DEFAULT_COMMAND,
        output_schema: str | None = None,
        timeout_s: float | None = None,
    ) -> None:
        super().__init__(
            runner=runner,
            _name=AgentName.CODEX,
            _capabilities=_CODEX_CAPABILITIES,
            base_command=list(command),
            timeout_s=timeout_s,
        )
        self.output_schema = output_schema
        # State của MỘT lần invoke; reset trong build_invocation (xem _reset).
        self._pending: str | None = None

    # ── build lệnh ────────────────────────────────────────────────────
    def build_invocation(self, request: AgentRequest) -> CliInvocation:
        """Prompt qua stdin (KHÔNG vào argv). Reset state trước mỗi invoke.

        `--output-schema` chỉ thêm khi được cấp tường minh; adapter không tự
        đoán schema theo capability (chưa thuộc task này).
        """
        self._reset()
        cmd = list(self.base_command)
        if self.output_schema is not None:
            cmd += [_SCHEMA_FLAG, self.output_schema]
        return CliInvocation(cmd=cmd, stdin=request.prompt)

    def _reset(self) -> None:
        """Xoá buffer để dữ liệu của invoke trước không rò sang invoke sau."""
        self._pending = None

    # ── state machine JSONL ───────────────────────────────────────────
    def handle_stdout(self, event: ProcessEvent) -> Iterable[AgentChunk]:
        """1 dòng JSONL → 0..n chunk. Không raise: mọi lỗi thành `error` chunk."""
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
        if kind == _TURN_COMPLETED:
            return self._flush()
        if kind == _TURN_FAILED:
            self._pending = None  # bỏ candidate: turn thất bại, không có result
            return [AgentChunk(kind="error", text=self._nested_message(record))]
        if kind == _TOP_LEVEL_ERROR:
            return [AgentChunk(kind="error", text=_text_of(record.get("message")))]
        if kind == _ITEM_COMPLETED:
            return self._item_completed(record)
        # thread.started / turn.started / item.started / item.updated / type lạ
        return [AgentChunk(kind="status", text=_summarize(record))]

    def _item_completed(self, record: dict[str, object]) -> list[AgentChunk]:
        item = record.get("item")
        if not isinstance(item, dict):
            return [AgentChunk(kind="status", text=_summarize(record))]
        item_type = item.get("type")
        if item_type == _ITEM_ERROR:
            return [AgentChunk(kind="error", text=_text_of(item.get("message")))]
        if item_type == _ITEM_AGENT_MESSAGE:
            return self._buffer(_text_of(item.get("text")))
        # command_execution / todo_list / sub-type lạ
        return [AgentChunk(kind="status", text=_summarize(record))]

    def _buffer(self, text: str) -> list[AgentChunk]:
        """Giữ agent_message mới nhất; cái cũ hạ xuống `status` (chỉ 1 result/turn)."""
        previous = self._pending
        self._pending = text
        if previous is None:
            return []
        return [AgentChunk(kind="status", text=previous)]

    def _flush(self) -> list[AgentChunk]:
        """turn.completed: parse tầng hai candidate cuối → đúng 1 `result`."""
        pending, self._pending = self._pending, None
        if pending is None:
            return [
                AgentChunk(kind="error", text="turn completed without agent message")
            ]
        try:
            payload = json.loads(_unfence(pending))
        except json.JSONDecodeError:
            return [
                AgentChunk(kind="error", text=f"invalid result JSON: {pending!r}")
            ]
        if not isinstance(payload, dict):
            return [
                AgentChunk(
                    kind="error",
                    text=f"expected result object, got {type(payload).__name__}",
                )
            ]
        return [AgentChunk(kind="result", result=payload)]

    def _nested_message(self, record: dict[str, object]) -> str:
        """`turn.failed` mang lý do ở `error.message` (không phải `message`)."""
        error = record.get("error")
        if isinstance(error, dict):
            return _text_of(error.get("message"))
        return _text_of(error)


def _unfence(text: str) -> str:
    """Bỏ ĐÚNG một khối ```-fence bọc toàn bộ `text`; ngược lại trả nguyên trạng (P10-014).

    Template đã cấm fence tường minh (P10-011) nhưng model thật vẫn đôi khi bọc
    `​```json` — DEF-4. Chỉ chấp nhận fence bao TRỌN chuỗi (cho phép whitespace hai
    đầu). KHÔNG phải markdown parser: prose trước/sau, hay nhiều khối fence, đều
    trả về nguyên trạng để `json.loads` từ chối như trước.
    """
    match = _FENCE.match(text)
    if match is None:
        return text
    inner = match.group(1)
    # Còn ``` bên trong ⇒ không phải MỘT khối duy nhất (vd hai block liền nhau).
    return text if _FENCE_MARKER in inner else inner


def _text_of(value: object) -> str:
    """Chỉ nhận str; kiểu khác → chuỗi hoá để không mất thông tin lỗi."""
    return value if isinstance(value, str) else str(value)


def _summarize(record: dict[str, object]) -> str:
    """Nhãn status ngắn: `type` (+ sub-type của item) — không dump cả record."""
    kind = _text_of(record.get("type"))
    item = record.get("item")
    if isinstance(item, dict):
        return f"{kind}: {_text_of(item.get('type'))}"
    return kind
