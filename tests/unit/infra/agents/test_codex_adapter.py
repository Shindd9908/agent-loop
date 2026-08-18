"""Unit tests cho CodexAdapter (P4-003 khung → P10-008B2 transport thật).

Phủ: identity/capabilities (frozenset, boundary R7); command mặc định mới +
command tuỳ biến + `--output-schema`; prompt qua stdin; state machine JSONL
(status/error/result), quy tắc "chỉ agent_message cuối là result", reset state
giữa hai invoke; dòng hỏng không dừng stream; exit code do base xử lý.

Fixture: `tests/fixtures/codex/*.jsonl` capture từ Codex CLI thật (P10-008A)
nhưng ĐÃ SANITIZE — thread_id/item id đổi thành id giả ổn định, URL provider +
đường dẫn cá nhân + tên user bị thay bằng chuỗi vô hại, output lệnh cắt ngắn.
KHÔNG phải bản verbatim; cấu trúc record (key + thứ tự + discriminator) là thật.
"""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from agent_loop.domain.enums import AgentName, Capability
from agent_loop.domain.errors import DomainError
from agent_loop.infra.agents.codex_adapter import CodexAdapter
from agent_loop.ports import (
    AgentAdapter,
    AgentChunk,
    AgentRequest,
    ProcessEvent,
    require,
)

_FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "codex"


class _FakeRunner:
    """ProcessRunner scripted: phát lại một chuỗi ProcessEvent cố định."""

    def __init__(self, events: list[ProcessEvent]) -> None:
        self._events = events
        self.spawn_calls: list[dict[str, object]] = []

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        self.spawn_calls.append(
            {"cmd": cmd, "cwd": cwd, "env": env, "stdin": stdin, "timeout_s": timeout_s}
        )

        async def _gen() -> AsyncIterator[ProcessEvent]:
            for e in self._events:
                yield e

        return _gen()


def _request(prompt: str = "do plan") -> AgentRequest:
    return AgentRequest(role=Capability.PLAN, prompt=prompt, working_dir=Path("/tmp/p"))


async def _collect(adapter: CodexAdapter, request: AgentRequest) -> list[AgentChunk]:
    return [c async for c in adapter.invoke(request)]


def _stdout(*lines: str) -> list[ProcessEvent]:
    return [ProcessEvent(kind="stdout", line=line) for line in lines]


def _fixture_events(name: str) -> list[ProcessEvent]:
    text = (_FIXTURES / name).read_text(encoding="utf-8")
    return _stdout(*[ln for ln in text.splitlines() if ln.strip()])


def _results(chunks: list[AgentChunk]) -> list[AgentChunk]:
    return [c for c in chunks if c.kind == "result"]


def _kinds(chunks: list[AgentChunk]) -> list[str]:
    return [c.kind for c in chunks]


# ── 1. identity / port ────────────────────────────────────────────────
def test_identity_and_capabilities() -> None:
    adapter = CodexAdapter(_FakeRunner([]))
    assert adapter.name == AgentName.CODEX
    assert adapter.capabilities == frozenset(
        {Capability.PLAN, Capability.SPLIT, Capability.REVIEW}
    )
    assert isinstance(adapter.capabilities, frozenset)


def test_structural_agent_adapter() -> None:
    assert isinstance(CodexAdapter(_FakeRunner([])), AgentAdapter)


def test_capability_boundary_r7() -> None:
    adapter = CodexAdapter(_FakeRunner([]))
    require(adapter, Capability.REVIEW)  # có quyền
    with pytest.raises(DomainError):
        require(adapter, Capability.IMPLEMENT)  # Codex không IMPLEMENT


# ── 2. command contract ───────────────────────────────────────────────
async def test_default_command_is_codex_exec_json() -> None:
    runner = _FakeRunner([])
    adapter = CodexAdapter(runner, timeout_s=5.0)
    await _collect(adapter, _request("hello"))
    call = runner.spawn_calls[0]
    assert call["cmd"] == ["codex", "exec", "--json", "--skip-git-repo-check"]
    assert call["cwd"] == Path("/tmp/p")
    assert call["env"] is None
    assert call["timeout_s"] == 5.0


async def test_prompt_goes_to_stdin_not_argv() -> None:
    runner = _FakeRunner([])
    await _collect(CodexAdapter(runner), _request("plan this"))
    call = runner.spawn_calls[0]
    assert call["stdin"] == "plan this"
    assert "plan this" not in call["cmd"]  # type: ignore[operator]


async def test_custom_command_supported() -> None:
    runner = _FakeRunner([])
    adapter = CodexAdapter(runner, command=("codex", "exec", "--json"))
    await _collect(adapter, _request())
    assert runner.spawn_calls[0]["cmd"] == ["codex", "exec", "--json"]


async def test_output_schema_appended_only_when_supplied() -> None:
    runner = _FakeRunner([])
    await _collect(CodexAdapter(runner), _request())
    assert "--output-schema" not in runner.spawn_calls[0]["cmd"]  # type: ignore[operator]

    runner2 = _FakeRunner([])
    adapter = CodexAdapter(runner2, output_schema="/schemas/plan.json")
    await _collect(adapter, _request())
    assert runner2.spawn_calls[0]["cmd"] == [
        "codex",
        "exec",
        "--json",
        "--skip-git-repo-check",
        "--output-schema",
        "/schemas/plan.json",
    ]


# ── 3. fixture-driven: kết quả cuối ───────────────────────────────────
async def test_plan_success_fixture_yields_exactly_one_result() -> None:
    runner = _FakeRunner(_fixture_events("plan_success.jsonl"))
    chunks = await _collect(CodexAdapter(runner), _request())
    results = _results(chunks)
    assert len(results) == 1
    assert results[0].result == {
        "summary": "fix subtraction bug in add()",
        "tasks": [{"id": "t1", "title": "Fix add()", "detail": "use + instead of -"}],
    }
    assert not [c for c in chunks if c.kind == "error"]
    assert not [c for c in chunks if c.kind == "delta"]


async def test_plan_success_fixture_progress_records_are_status() -> None:
    runner = _FakeRunner(_fixture_events("plan_success.jsonl"))
    chunks = await _collect(CodexAdapter(runner), _request())
    # thread.started + turn.started → status; agent_message buffer (0 chunk);
    # turn.completed → result.
    assert _kinds(chunks) == ["status", "status", "result"]


async def test_tool_call_fixture_only_last_agent_message_is_result() -> None:
    runner = _FakeRunner(_fixture_events("plan_with_tool_calls.jsonl"))
    chunks = await _collect(CodexAdapter(runner), _request())
    results = _results(chunks)
    assert len(results) == 1
    assert results[0].result is not None
    assert results[0].result["summary"] == "add() returns a - b at calc.py:2"

    statuses = [c.text for c in chunks if c.kind == "status"]
    # hai agent_message trước bị hạ xuống status, nguyên văn text
    assert '{"summary":"first draft: inspect then plan","tasks":[]}' in statuses
    assert (
        '{"summary":"second draft after reading calc.py","tasks":[]}' in statuses
    )
    assert not [c for c in chunks if c.kind == "error"]


async def test_tool_call_fixture_command_and_todo_records_are_status() -> None:
    runner = _FakeRunner(_fixture_events("plan_with_tool_calls.jsonl"))
    chunks = await _collect(CodexAdapter(runner), _request())
    statuses = [c.text for c in chunks if c.kind == "status"]
    assert "item.completed: command_execution" in statuses
    assert "item.started: command_execution" in statuses
    assert "item.started: todo_list" in statuses
    assert "item.updated: todo_list" in statuses
    assert "item.completed: todo_list" in statuses


async def test_turn_failed_fixture_errors_and_yields_no_result() -> None:
    runner = _FakeRunner(_fixture_events("turn_failed.jsonl"))
    chunks = await _collect(CodexAdapter(runner), _request())
    assert _results(chunks) == []
    errors = [c.text for c in chunks if c.kind == "error"]
    # item error (×2) + top-level error (×3) + turn.failed
    assert "Model metadata for `sample-model` not found." in " ".join(errors)
    assert errors[-1] == (
        "unexpected status 404 Not Found: model `sample-model` is not available"
    )


# ── 4. state machine: từng nhánh ──────────────────────────────────────
async def test_item_error_maps_to_error_with_item_message() -> None:
    line = json.dumps(
        {
            "type": "item.completed",
            "item": {"id": "item_0", "type": "error", "message": "boom"},
        }
    )
    chunks = await _collect(CodexAdapter(_FakeRunner(_stdout(line))), _request())
    assert _kinds(chunks) == ["error"]
    assert chunks[0].text == "boom"


async def test_top_level_error_maps_to_error_with_message() -> None:
    line = json.dumps({"type": "error", "message": "reconnecting"})
    chunks = await _collect(CodexAdapter(_FakeRunner(_stdout(line))), _request())
    assert _kinds(chunks) == ["error"]
    assert chunks[0].text == "reconnecting"


async def test_turn_failed_discards_buffered_candidate() -> None:
    events = _stdout(
        json.dumps(
            {
                "type": "item.completed",
                "item": {"id": "i0", "type": "agent_message", "text": '{"a": 1}'},
            }
        ),
        json.dumps({"type": "turn.failed", "error": {"message": "gone"}}),
    )
    chunks = await _collect(CodexAdapter(_FakeRunner(events)), _request())
    assert _kinds(chunks) == ["error"]
    assert chunks[0].text == "gone"


async def test_unknown_record_type_maps_to_status() -> None:
    line = json.dumps({"type": "turn.paused.for.no.reason"})
    chunks = await _collect(CodexAdapter(_FakeRunner(_stdout(line))), _request())
    assert _kinds(chunks) == ["status"]
    assert chunks[0].text == "turn.paused.for.no.reason"


async def test_unknown_item_subtype_maps_to_status() -> None:
    line = json.dumps(
        {"type": "item.completed", "item": {"id": "i0", "type": "brand_new_thing"}}
    )
    chunks = await _collect(CodexAdapter(_FakeRunner(_stdout(line))), _request())
    assert _kinds(chunks) == ["status"]
    assert chunks[0].text == "item.completed: brand_new_thing"


async def test_turn_completed_without_candidate_yields_error() -> None:
    events = _stdout(json.dumps({"type": "turn.completed", "usage": {}}))
    chunks = await _collect(CodexAdapter(_FakeRunner(events)), _request())
    assert _kinds(chunks) == ["error"]
    assert chunks[0].text == "turn completed without agent message"


async def test_final_candidate_invalid_json_yields_error() -> None:
    events = _stdout(
        json.dumps(
            {
                "type": "item.completed",
                "item": {"id": "i0", "type": "agent_message", "text": "not json at all"},
            }
        ),
        json.dumps({"type": "turn.completed"}),
    )
    chunks = await _collect(CodexAdapter(_FakeRunner(events)), _request())
    assert _kinds(chunks) == ["error"]
    assert chunks[0].text is not None
    assert chunks[0].text.startswith("invalid result JSON:")


async def test_final_candidate_non_dict_yields_error() -> None:
    events = _stdout(
        json.dumps(
            {
                "type": "item.completed",
                "item": {"id": "i0", "type": "agent_message", "text": "[1, 2]"},
            }
        ),
        json.dumps({"type": "turn.completed"}),
    )
    chunks = await _collect(CodexAdapter(_FakeRunner(events)), _request())
    assert _kinds(chunks) == ["error"]
    assert chunks[0].text == "expected result object, got list"


async def test_malformed_line_errors_then_stream_continues() -> None:
    events = _stdout(
        "{not json",
        json.dumps(
            {
                "type": "item.completed",
                "item": {"id": "i0", "type": "agent_message", "text": '{"ok": true}'},
            }
        ),
        json.dumps({"type": "turn.completed"}),
    )
    chunks = await _collect(CodexAdapter(_FakeRunner(events)), _request())
    assert _kinds(chunks) == ["error", "result"]
    assert chunks[1].result == {"ok": True}


async def test_top_level_non_object_yields_error() -> None:
    chunks = await _collect(CodexAdapter(_FakeRunner(_stdout("[1, 2, 3]"))), _request())
    assert _kinds(chunks) == ["error"]
    assert chunks[0].text == "expected JSON object, got list"


async def test_result_stays_raw_dict_without_domain_validation() -> None:
    """`result` là dict thô: key lạ + thiếu key `Plan` vẫn đi qua."""
    events = _stdout(
        json.dumps(
            {
                "type": "item.completed",
                "item": {
                    "id": "i0",
                    "type": "agent_message",
                    "text": '{"totally": "unrelated", "n": 1}',
                },
            }
        ),
        json.dumps({"type": "turn.completed"}),
    )
    chunks = await _collect(CodexAdapter(_FakeRunner(events)), _request())
    assert chunks[0].kind == "result"
    assert chunks[0].result == {"totally": "unrelated", "n": 1}


# ── 5. state không rò giữa hai invoke ─────────────────────────────────
async def test_state_resets_between_invokes() -> None:
    first = _stdout(
        json.dumps(
            {
                "type": "item.completed",
                "item": {"id": "i0", "type": "agent_message", "text": '{"run": 1}'},
            }
        ),
    )  # KHÔNG có turn.completed → candidate còn treo
    adapter = CodexAdapter(_FakeRunner(first))
    chunks1 = await _collect(adapter, _request())
    assert _results(chunks1) == []

    second = _stdout(json.dumps({"type": "turn.completed"}))
    adapter.runner = _FakeRunner(second)
    chunks2 = await _collect(adapter, _request())
    # candidate của invoke trước KHÔNG được dùng làm result ở invoke sau
    assert _results(chunks2) == []
    assert _kinds(chunks2) == ["error"]


# ── 6. hành vi kế thừa base (exit/stderr) ─────────────────────────────
async def test_stderr_maps_to_status() -> None:
    runner = _FakeRunner([ProcessEvent(kind="stderr", line="warn: slow")])
    chunks = await _collect(CodexAdapter(runner), _request())
    assert chunks[0].kind == "status"
    assert chunks[0].text == "warn: slow"


async def test_nonzero_exit_yields_error_chunk_from_base() -> None:
    """Arg error (exit 2, stdout rỗng) do base xử lý — adapter không nhân bản."""
    runner = _FakeRunner(
        [
            ProcessEvent(
                kind="stderr",
                line=(_FIXTURES / "arg_error.txt").read_text(encoding="utf-8").strip(),
            ),
            ProcessEvent(kind="exit", exit_code=2),
        ]
    )
    chunks = await _collect(CodexAdapter(runner), _request())
    assert _kinds(chunks) == ["status", "error"]
    assert chunks[1].text == "exit code 2"


async def test_zero_exit_yields_nothing() -> None:
    runner = _FakeRunner([ProcessEvent(kind="exit", exit_code=0)])
    chunks = await _collect(CodexAdapter(runner), _request())
    assert chunks == []


# ── 7. biên kiến trúc ─────────────────────────────────────────────────
def test_adapter_module_does_not_import_domain_models() -> None:
    """Adapter chỉ được dùng `ports` + `domain.enums`; KHÔNG dựng domain model."""
    source = Path(
        CodexAdapter.__module__.replace(".", "/") + ".py"
    )
    text = (Path("src") / source).read_text(encoding="utf-8")
    assert "domain.models" not in text
    assert "from ...domain.models" not in text


def test_claude_adapter_untouched_by_codex_state_machine() -> None:
    """ClaudeAdapter vẫn dùng hành vi base (không có state machine của Codex)."""
    from agent_loop.infra.agents.claude_adapter import ClaudeAdapter

    assert not hasattr(ClaudeAdapter(_FakeRunner([])), "_pending")


# ── 8. chuẩn hoá fence trước json.loads tầng hai (P10-014, DEF-4) ─────
#
# Template đã cấm fence tường minh (P10-011) nhưng model thật vẫn bọc ```json.
# `_unfence` bỏ ĐÚNG một khối fence bao TRỌN chuỗi; mọi markdown khác giữ nguyên
# để `json.loads` từ chối như trước.

_PAYLOAD = '{"summary": "s", "tasks": []}'


def _agent_message(text: str) -> list[ProcessEvent]:
    """agent_message chứa `text` + turn.completed → text đi vào parse tầng hai."""
    return _stdout(
        json.dumps(
            {
                "type": "item.completed",
                "item": {"id": "i0", "type": "agent_message", "text": text},
            }
        ),
        json.dumps({"type": "turn.completed"}),
    )


@pytest.mark.parametrize(
    "raw",
    [
        _PAYLOAD,  # JSON trần: không fence
        f"```json\n{_PAYLOAD}\n```",  # fence có language tag
        f"```\n{_PAYLOAD}\n```",  # fence trần
        f"\n\n  ```json\n{_PAYLOAD}\n```  \n\n",  # whitespace hai đầu
        f"```json\n{_PAYLOAD}```",  # thiếu newline trước fence đóng
        '```json\n{\n  "summary": "s",\n  "tasks": []\n}\n```',  # payload đa dòng
    ],
)
async def test_fenced_result_is_accepted(raw: str) -> None:
    chunks = await _collect(CodexAdapter(_FakeRunner(_agent_message(raw))), _request())
    assert _kinds(chunks) == ["result"]
    assert chunks[0].result == {"summary": "s", "tasks": []}


@pytest.mark.parametrize(
    "raw",
    [
        f"Here is the plan\n\n```json\n{_PAYLOAD}\n```",  # prose trước
        f"```json\n{_PAYLOAD}\n```\n\nLet me know!",  # prose sau
        f"```json\n{_PAYLOAD}\n```\n```json\n{_PAYLOAD}\n```",  # hai khối
        f"intro\n```json\n{_PAYLOAD}\n```\noutro",  # prose lẫn hai đầu
        "```json\nnot json at all\n```",  # fence hợp lệ, ruột KHÔNG phải JSON
    ],
)
async def test_non_bare_fence_still_errors(raw: str) -> None:
    chunks = await _collect(CodexAdapter(_FakeRunner(_agent_message(raw))), _request())
    assert _kinds(chunks) == ["error"]
    assert chunks[0].text is not None
    assert chunks[0].text.startswith("invalid result JSON:")


async def test_error_message_quotes_original_text_not_normalized() -> None:
    """Thông điệp lỗi PHẢI byte-identical với trước P10-014: nêu chuỗi GỐC."""
    raw = "```json\nnope\n```"
    chunks = await _collect(CodexAdapter(_FakeRunner(_agent_message(raw))), _request())
    assert chunks[0].text == f"invalid result JSON: {raw!r}"


async def test_fenced_non_object_payload_keeps_its_own_error() -> None:
    """Fence bọc mảng: unfence xong vẫn là list → giữ nguyên error 'expected object'."""
    events = _agent_message("```json\n[1, 2]\n```")
    chunks = await _collect(CodexAdapter(_FakeRunner(events)), _request())
    assert _kinds(chunks) == ["error"]
    assert chunks[0].text == "expected result object, got list"


def test_unfence_is_not_a_markdown_parser() -> None:
    """Trực tiếp trên helper: chỉ khối bao TRỌN chuỗi bị bỏ, còn lại nguyên trạng."""
    from agent_loop.infra.agents.codex_adapter import _unfence

    assert _unfence(_PAYLOAD) is _PAYLOAD  # không fence → chính đối tượng cũ
    assert _unfence(f"```json\n{_PAYLOAD}\n```") == _PAYLOAD
    assert _unfence("`inline`") == "`inline`"
    assert _unfence("") == ""
    two = f"```\n{_PAYLOAD}\n```\n```\n{_PAYLOAD}\n```"
    assert _unfence(two) == two


def test_unfence_matches_claude_adapter_behaviour() -> None:
    """Hai adapter phải chuẩn hoá GIỐNG NHAU — nếu lệch, agent hành xử khác nhau."""
    from agent_loop.infra.agents.claude_adapter import _unfence as claude_unfence
    from agent_loop.infra.agents.codex_adapter import _unfence as codex_unfence

    cases = [
        _PAYLOAD,
        f"```json\n{_PAYLOAD}\n```",
        f"```\n{_PAYLOAD}\n```",
        f"  ```json\n{_PAYLOAD}\n```  ",
        f"```json\n{_PAYLOAD}```",
        f"prose\n```json\n{_PAYLOAD}\n```",
        f"```json\n{_PAYLOAD}\n```\nprose",
        f"```json\n{_PAYLOAD}\n```\n```json\n{_PAYLOAD}\n```",
        "```json\nnot json\n```",
    ]
    for case in cases:
        assert codex_unfence(case) == claude_unfence(case), case
