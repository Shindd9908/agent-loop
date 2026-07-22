"""Domain event model (§5) — nguồn sự thật cho event sourcing.

`Event` là bản ghi **immutable, append-only** (`model_config frozen`): đơn vị để
build ViewModel, persist (`events.jsonl`), resume, và dựng Timeline (§1.1). Model
thuần domain — chỉ phụ thuộc stdlib `datetime` + pydantic + `domain.enums`;
KHÔNG import `domain.models` (payload là `dict` tự do, không nhúng entity).

`seq` được lưu như-nhận; phân bổ seq, tính đơn điệu và enforce append-only là
trách nhiệm của EventStore (P3), không phải của model này.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from .enums import AgentName, EventType


class Event(BaseModel):
    """Một sự kiện bất biến trong event log (§5)."""

    model_config = ConfigDict(frozen=True)

    seq: int
    session_id: str
    type: EventType
    timestamp: datetime
    agent: AgentName | None = None
    payload: dict[str, object] = {}


def make_event(
    *,
    seq: int,
    session_id: str,
    type: EventType,
    timestamp: datetime,
    agent: AgentName | None = None,
    payload: dict[str, object] | None = None,
) -> Event:
    """Dựng `Event` với `type` + `payload` cho trước.

    `payload=None` → dict rỗng mới (tránh chia sẻ mutable default). Không sinh
    `seq`/`timestamp`, không kiểm tra key payload, không có convenience
    constructor riêng theo từng `EventType`.
    """
    return Event(
        seq=seq,
        session_id=session_id,
        type=type,
        timestamp=timestamp,
        agent=agent,
        payload={} if payload is None else payload,
    )


# Bản đồ *thông tin, một phần*: khóa payload kỳ vọng cho từng EventType — chỉ
# gồm các event mà DESIGN mô tả khóa payload một cách tường minh. KHÔNG đầy đủ,
# KHÔNG enforce lúc chạy; chỉ để tài liệu hóa/tra cứu cho bên tạo & tiêu thụ event.
EXPECTED_PAYLOAD_KEYS: dict[EventType, tuple[str, ...]] = {
    EventType.STATE_CHANGED: ("src", "dst"),
    EventType.POLICY_DENIED: ("action", "reason"),
    EventType.SPEC_CHANGE_REQUIRED: ("detail",),
}
