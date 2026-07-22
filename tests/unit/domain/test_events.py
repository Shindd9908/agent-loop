"""Unit tests cho domain/events.py (P2-006).

Phủ: field/default của Event; frozen mutation raise; round-trip; JSON
serializable + json.loads; enum→string; timestamp ISO; make_event chính xác +
payload=None isolation; EXPECTED_PAYLOAD_KEYS chỉ chứa entry đã duyệt;
events.py không import domain.models; state_machine.py chưa tồn tại.
"""

import ast
import inspect
import json
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_loop.domain import events as events_module
from agent_loop.domain.enums import AgentName, EventType
from agent_loop.domain.events import EXPECTED_PAYLOAD_KEYS, Event, make_event

_NOW = datetime(2026, 7, 22, 12, 0, 0)


def _sample_event() -> Event:
    return Event(seq=1, session_id="s1", type=EventType.GOAL_SUBMITTED, timestamp=_NOW)


def test_fields_and_defaults() -> None:
    e = _sample_event()
    assert e.seq == 1
    assert e.session_id == "s1"
    assert e.type == EventType.GOAL_SUBMITTED
    assert e.timestamp == _NOW
    assert e.agent is None
    assert e.payload == {}


def test_construction_all_fields() -> None:
    e = Event(
        seq=7,
        session_id="s2",
        type=EventType.STATE_CHANGED,
        timestamp=_NOW,
        agent=AgentName.CODEX,
        payload={"src": "idle", "dst": "planning"},
    )
    assert e.agent == AgentName.CODEX
    assert e.payload == {"src": "idle", "dst": "planning"}


def test_frozen_mutation_raises() -> None:
    e = _sample_event()
    with pytest.raises(ValidationError):
        e.seq = 2  # type: ignore[misc]
    with pytest.raises(ValidationError):
        e.type = EventType.ERROR  # type: ignore[misc]


def test_round_trip() -> None:
    e = Event(
        seq=3,
        session_id="s3",
        type=EventType.POLICY_DENIED,
        timestamp=_NOW,
        agent=AgentName.CLAUDE,
        payload={"action": "git_commit", "reason": "not allowed"},
    )
    assert Event.model_validate(e.model_dump()) == e


def test_model_dump_json_mode_serializable() -> None:
    e = _sample_event()
    dumped = e.model_dump(mode="json")
    # mode="json" trả primitive JSON-serializable
    json.dumps(dumped)


def test_model_dump_json_parses() -> None:
    e = _sample_event()
    parsed = json.loads(e.model_dump_json())
    assert parsed["seq"] == 1
    assert parsed["session_id"] == "s1"


def test_enum_serializes_as_string() -> None:
    e = Event(
        seq=1,
        session_id="s1",
        type=EventType.PLAN_PRODUCED,
        timestamp=_NOW,
        agent=AgentName.CODEX,
    )
    parsed = json.loads(e.model_dump_json())
    assert parsed["type"] == "plan_produced"
    assert parsed["agent"] == "codex"


def test_timestamp_iso_deterministic() -> None:
    parsed = json.loads(_sample_event().model_dump_json())
    assert parsed["timestamp"] == "2026-07-22T12:00:00"


def test_make_event_returns_exact_values() -> None:
    payload = {"action": "shell", "reason": "ok"}
    e = make_event(
        seq=9,
        session_id="sX",
        type=EventType.POLICY_DENIED,
        timestamp=_NOW,
        agent=AgentName.CLAUDE,
        payload=payload,
    )
    assert e.seq == 9
    assert e.session_id == "sX"
    assert e.type == EventType.POLICY_DENIED
    assert e.timestamp == _NOW
    assert e.agent == AgentName.CLAUDE
    assert e.payload == payload


def test_make_event_none_payload_is_fresh_dict() -> None:
    e1 = make_event(seq=1, session_id="s", type=EventType.ERROR, timestamp=_NOW)
    e2 = make_event(seq=2, session_id="s", type=EventType.ERROR, timestamp=_NOW)
    assert e1.payload == {}
    e1.payload["k"] = "v"
    assert e2.payload == {}


def test_event_instances_do_not_share_payload_default() -> None:
    a = _sample_event()
    b = _sample_event()
    a.payload["x"] = 1
    assert b.payload == {}


def test_expected_payload_keys_is_partial_documentation() -> None:
    assert EXPECTED_PAYLOAD_KEYS == {
        EventType.STATE_CHANGED: ("src", "dst"),
        EventType.POLICY_DENIED: ("action", "reason"),
        EventType.SPEC_CHANGE_REQUIRED: ("detail",),
    }
    # partial: không phủ mọi EventType
    assert len(EXPECTED_PAYLOAD_KEYS) < len(EventType)


def test_events_module_does_not_import_domain_models() -> None:
    """AST-based: không có import statement nào chạm domain.models (prose docstring OK)."""
    tree = ast.parse(inspect.getsource(events_module))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    assert not any("models" in name for name in imported), imported


def test_state_machine_absent() -> None:
    sm = Path(events_module.__file__).parent / "state_machine.py"
    assert not sm.exists(), "state_machine.py (P2-007) chưa được triển khai"
