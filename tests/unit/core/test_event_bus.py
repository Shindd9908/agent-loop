"""Unit tests cho EventBus (P7-001).

Phủ (frozen rulings):
- subscribe + publish → subscriber nhận đúng Event.
- nhiều subscriber → tất cả nhận, theo thứ tự đăng ký.
- không subscriber → publish no-op.
- nhiều publish → giao theo thứ tự gọi.
- subscriber async được await (ordering giữ qua await sleep(0)).
- trùng subscription → gọi độc lập (2 lần).
- exception fail-fast: propagate ngay, subscriber sau KHÔNG gọi.
- bus không cấp/sửa seq (Event đi qua nguyên trạng).
"""

import asyncio
from datetime import UTC, datetime

import pytest

from agent_loop.core.event_bus import EventBus
from agent_loop.domain.enums import EventType
from agent_loop.domain.events import Event


def _event(seq: int) -> Event:
    return Event(
        seq=seq,
        session_id="sess1",
        type=EventType.AGENT_OUTPUT,
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
    )


async def test_single_subscriber_receives_event() -> None:
    bus = EventBus()
    received: list[Event] = []

    async def sub(e: Event) -> None:
        received.append(e)

    bus.subscribe(sub)
    ev = _event(1)
    await bus.publish(ev)
    assert received == [ev]


async def test_multiple_subscribers_in_registration_order() -> None:
    bus = EventBus()
    log: list[str] = []

    async def first(_e: Event) -> None:
        log.append("first")

    async def second(_e: Event) -> None:
        log.append("second")

    async def third(_e: Event) -> None:
        log.append("third")

    bus.subscribe(first)
    bus.subscribe(second)
    bus.subscribe(third)
    await bus.publish(_event(1))
    assert log == ["first", "second", "third"]


async def test_no_subscribers_is_noop() -> None:
    bus = EventBus()
    await bus.publish(_event(1))  # no error


async def test_multiple_publishes_deliver_in_call_order() -> None:
    bus = EventBus()
    seqs: list[int] = []

    async def sub(e: Event) -> None:
        seqs.append(e.seq)

    bus.subscribe(sub)
    await bus.publish(_event(1))
    await bus.publish(_event(2))
    await bus.publish(_event(3))
    assert seqs == [1, 2, 3]


async def test_subscriber_is_awaited() -> None:
    bus = EventBus()
    log: list[str] = []

    async def slow(_e: Event) -> None:
        await asyncio.sleep(0)
        log.append("slow-done")

    async def fast(_e: Event) -> None:
        log.append("fast-done")

    bus.subscribe(slow)
    bus.subscribe(fast)
    await bus.publish(_event(1))
    # slow fully awaited before fast runs (sequential delivery).
    assert log == ["slow-done", "fast-done"]


async def test_duplicate_subscription_invoked_independently() -> None:
    bus = EventBus()
    count = 0

    async def sub(_e: Event) -> None:
        nonlocal count
        count += 1

    bus.subscribe(sub)
    bus.subscribe(sub)
    await bus.publish(_event(1))
    assert count == 2


async def test_subscriber_exception_propagates_fail_fast() -> None:
    bus = EventBus()
    log: list[str] = []

    async def ok(_e: Event) -> None:
        log.append("ok")

    async def boom(_e: Event) -> None:
        log.append("boom")
        raise RuntimeError("subscriber failed")

    async def never(_e: Event) -> None:  # pragma: no cover - must not run
        log.append("never")

    bus.subscribe(ok)
    bus.subscribe(boom)
    bus.subscribe(never)
    with pytest.raises(RuntimeError, match="subscriber failed"):
        await bus.publish(_event(1))
    # ok + boom ran; never was NOT invoked (fail-fast).
    assert log == ["ok", "boom"]


async def test_event_passed_through_unmodified() -> None:
    bus = EventBus()
    received: list[Event] = []

    async def sub(e: Event) -> None:
        received.append(e)

    bus.subscribe(sub)
    ev = _event(42)
    await bus.publish(ev)
    # Same object, seq untouched (bus never allocates/mutates seq).
    assert received[0] is ev
    assert received[0].seq == 42
