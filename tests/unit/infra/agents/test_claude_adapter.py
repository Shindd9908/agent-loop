"""Unit tests cho ClaudeAdapter (P4-004 khung, P10-009 transport thật).

Phủ: name/capabilities cố định; AgentAdapter structural; require boundary (R7);
command mặc định (có `--verbose` — CLI BẮT BUỘC khi `--print` + stream-json) +
stdin transport; forward cwd/timeout; state machine stream-json (system/assistant/
user/result) → status/result/error; parse tầng hai `result` string; đúng 1 result
mỗi invoke; reset state giữa hai invoke; stderr → status; exit≠0 → error; không
import domain.models; CodexAdapter không đổi.

Fixture `tests/fixtures/claude/*`: DẪN XUẤT từ capture thật của
`claude --print --output-format stream-json --verbose` rồi **sanitize** (xem
docstring `_FIXTURES` bên dưới) — KHÔNG phải bản verbatim.
"""

import ast
import inspect
import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from agent_loop.domain.enums import AgentName, Capability
from agent_loop.domain.errors import DomainError
from agent_loop.infra.agents import claude_adapter as claude_module
from agent_loop.infra.agents import codex_adapter as codex_module
from agent_loop.infra.agents.claude_adapter import ClaudeAdapter
from agent_loop.ports import (
    AgentAdapter,
    AgentChunk,
    AgentRequest,
    ProcessEvent,
    require,
)

# Fixture đã sanitize: session/uuid/msg id → id giả ổn định; cwd → "/sample/project";
# model → "sample-model"; apiKeySource → "none"; bỏ tools/skills/slash_commands thật,
# provider URL, username, đường dẫn tuyệt đối cá nhân. Thứ tự record + tên key giữ NGUYÊN.
_FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "claude"

_DEFAULT_CMD = [
    "claude",
    "--print",
    "--output-format",
    "stream-json",
    "--verbose",
]


def _imported_modules(module: object) -> set[str]:
    """Tên module được import trong source — dùng AST, không so khớp text thô.

    Docstring có thể tham chiếu adapter kia (ví dụ "giống Codex") mà không phải
    phụ thuộc thật; chỉ import mới tính.
    """
    tree = ast.parse(inspect.getsource(module))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


class _FakeRunner:
    """ProcessRunner giả: ghi lại tham số spawn + phát lại kịch bản ProcessEvent."""

    def __init__(self, events: list[ProcessEvent]) -> None:
        self._events = events
        self.calls: list[dict[str, object]] = []

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        self.calls.append(
            {"cmd": cmd, "cwd": cwd, "env": env, "stdin": stdin, "timeout_s": timeout_s}
        )

        async def _gen() -> AsyncIterator[ProcessEvent]:
            for ev in self._events:
                yield ev

        return _gen()


class _ReplayRunner:
    """ProcessRunner giả nhiều lượt: mỗi spawn phát lại 1 kịch bản (test reset state)."""

    def __init__(self, turns: list[list[ProcessEvent]]) -> None:
        self._turns = list(turns)
        self.calls: list[dict[str, object]] = []

    def spawn(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]:
        self.calls.append({"cmd": cmd, "stdin": stdin})
        events = self._turns.pop(0) if self._turns else []

        async def _gen() -> AsyncIterator[ProcessEvent]:
            for ev in events:
                yield ev

        return _gen()


def _request(prompt: str = "do it", cwd: str = "/tmp/proj") -> AgentRequest:
    return AgentRequest(role=Capability.IMPLEMENT, prompt=prompt, working_dir=Path(cwd))


async def _collect(adapter: ClaudeAdapter, request: AgentRequest) -> list[AgentChunk]:
    return [c async for c in adapter.invoke(request)]


def _stdout(*lines: str) -> list[ProcessEvent]:
    return [ProcessEvent(kind="stdout", line=line) for line in lines]


def _fixture_events(name: str) -> list[ProcessEvent]:
    """Đọc fixture JSONL → chuỗi ProcessEvent stdout (1 dòng = 1 event)."""
    text = _FIXTURES.joinpath(name).read_text(encoding="utf-8")
    return _stdout(*[line for line in text.splitlines() if line.strip()])


def _kinds(chunks: list[AgentChunk]) -> list[str]:
    return [c.kind for c in chunks]


def _results(chunks: list[AgentChunk]) -> list[dict[str, object]]:
    return [c.result for c in chunks if c.kind == "result" and c.result is not None]


# ── identity / boundary (P4-004, không đổi) ──────────────────────────────


def test_name_and_capabilities() -> None:
    adapter = ClaudeAdapter(_FakeRunner([]))
    assert adapter.name == AgentName.CLAUDE
    assert adapter.capabilities == frozenset({Capability.IMPLEMENT, Capability.TEST})
    assert isinstance(adapter.capabilities, frozenset)


def test_structural_conformance() -> None:
    assert isinstance(ClaudeAdapter(_FakeRunner([])), AgentAdapter)


def test_require_implement_passes() -> None:
    require(ClaudeAdapter(_FakeRunner([])), Capability.IMPLEMENT)
    require(ClaudeAdapter(_FakeRunner([])), Capability.TEST)


def test_require_review_plan_split_fail() -> None:
    adapter = ClaudeAdapter(_FakeRunner([]))
    for cap in (Capability.REVIEW, Capability.PLAN, Capability.SPLIT):
        with pytest.raises(DomainError):
            require(adapter, cap)


# ── command contract ─────────────────────────────────────────────────────


def test_default_command_includes_verbose() -> None:
    """CLI thật: `--print` + `--output-format=stream-json` BẮT BUỘC có `--verbose`."""
    assert ClaudeAdapter(_FakeRunner([])).base_command == _DEFAULT_CMD


def test_verbose_required_message_is_captured() -> None:
    """Chứng cứ cho `--verbose`: stderr thật khi thiếu flag (exit ≠ 0, stdout rỗng)."""
    text = _FIXTURES.joinpath("verbose_required.txt").read_text(encoding="utf-8")
    assert "--output-format=stream-json requires --verbose" in text


async def test_default_command_forwarded_to_runner() -> None:
    runner = _FakeRunner([])
    await _collect(ClaudeAdapter(runner), _request())
    assert runner.calls[0]["cmd"] == _DEFAULT_CMD


async def test_custom_command_still_supported() -> None:
    runner = _FakeRunner([])
    adapter = ClaudeAdapter(runner, command=("claude", "--print"))
    await _collect(adapter, _request())
    assert runner.calls[0]["cmd"] == ["claude", "--print"]


async def test_prompt_goes_to_stdin_not_argv() -> None:
    runner = _FakeRunner([])
    await _collect(ClaudeAdapter(runner), _request(prompt="hello"))
    assert runner.calls[0]["stdin"] == "hello"
    assert "hello" not in (runner.calls[0]["cmd"] or [])


async def test_working_dir_and_timeout_forwarding() -> None:
    runner = _FakeRunner([])
    adapter = ClaudeAdapter(runner, timeout_s=12.5)
    await _collect(adapter, _request(cwd="/work/here"))
    assert runner.calls[0]["cwd"] == Path("/work/here")
    assert runner.calls[0]["timeout_s"] == 12.5
    assert runner.calls[0]["env"] is None


# ── fixture: success ─────────────────────────────────────────────────────


def test_success_fixture_record_inventory() -> None:
    """Chốt hình dạng fixture: đổi cấu trúc phải làm test này đỏ trước."""
    records = [
        json.loads(e.line or "") for e in _fixture_events("implement_success.jsonl")
    ]
    assert [(r["type"], r.get("subtype")) for r in records] == [
        ("system", "init"),
        ("assistant", None),
        ("result", "success"),
    ]


async def test_success_fixture_yields_exactly_one_result() -> None:
    runner = _FakeRunner(_fixture_events("implement_success.jsonl"))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks).count("result") == 1


async def test_success_fixture_result_is_raw_dict() -> None:
    runner = _FakeRunner(_fixture_events("implement_success.jsonl"))
    results = _results(await _collect(ClaudeAdapter(runner), _request()))
    assert results == [
        {
            "summary": "fix subtraction bug",
            "tasks": [{"id": "t1", "title": "Fix add", "detail": "use plus"}],
        }
    ]
    assert isinstance(results[0], dict)


async def test_success_fixture_system_init_is_status() -> None:
    runner = _FakeRunner(_fixture_events("implement_success.jsonl"))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks[0].kind == "status"
    assert chunks[0].text == "system: init"


async def test_success_fixture_no_delta_chunks() -> None:
    runner = _FakeRunner(_fixture_events("implement_success.jsonl"))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert "delta" not in _kinds(chunks)


# ── fixture: tool calls + nhiều assistant message ────────────────────────


def test_tool_fixture_record_inventory() -> None:
    records = [
        json.loads(e.line or "")
        for e in _fixture_events("implement_with_tool_calls.jsonl")
    ]
    assert [(r["type"], r.get("subtype")) for r in records] == [
        ("system", "init"),
        ("assistant", None),  # tool_use block
        ("user", None),  # tool_result block
        ("assistant", None),  # text trung gian #1
        ("assistant", None),  # text cuối
        ("result", "success"),
    ]


async def test_tool_fixture_yields_exactly_one_result() -> None:
    """3 assistant message + tool records → vẫn đúng 1 result (hợp đồng collect_*)."""
    runner = _FakeRunner(_fixture_events("implement_with_tool_calls.jsonl"))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks).count("result") == 1


async def test_tool_fixture_result_comes_from_result_record() -> None:
    runner = _FakeRunner(_fixture_events("implement_with_tool_calls.jsonl"))
    results = _results(await _collect(ClaudeAdapter(runner), _request()))
    assert results == [{"summary": "add() returns a - b", "tasks": []}]


async def test_tool_use_record_is_status_with_tool_name() -> None:
    runner = _FakeRunner(_fixture_events("implement_with_tool_calls.jsonl"))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks[1].kind == "status"
    assert chunks[1].text == "assistant: Read"


async def test_tool_result_record_is_status() -> None:
    runner = _FakeRunner(_fixture_events("implement_with_tool_calls.jsonl"))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks[2].kind == "status"
    assert chunks[2].text == "user"


async def test_intermediate_assistant_text_becomes_status() -> None:
    runner = _FakeRunner(_fixture_events("implement_with_tool_calls.jsonl"))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks[3].kind == "status"
    assert chunks[3].text == "Reading calc.py first to confirm the operator."


async def test_final_assistant_text_is_status_not_result() -> None:
    """Text cuối của assistant KHÔNG thành result — chỉ record `result` mới là result."""
    runner = _FakeRunner(_fixture_events("implement_with_tool_calls.jsonl"))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks[4].kind == "status"
    assert _kinds(chunks) == ["status"] * 5 + ["result"]


# ── fixture: error / api_retry ───────────────────────────────────────────


def test_api_error_fixture_record_inventory() -> None:
    records = [json.loads(e.line or "") for e in _fixture_events("api_error.jsonl")]
    assert [(r["type"], r.get("subtype")) for r in records] == [
        ("system", "init"),
        ("system", "api_retry"),
        ("system", "api_retry"),
        ("assistant", None),
        ("result", "success"),  # subtype vẫn "success" dù is_error=True
    ]


async def test_api_error_fixture_yields_error_and_no_result() -> None:
    runner = _FakeRunner(_fixture_events("api_error.jsonl"))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks).count("result") == 0
    assert _kinds(chunks)[-1] == "error"


async def test_is_error_flag_beats_success_subtype() -> None:
    """Bằng chứng thực đo: `subtype:"success"` + `is_error:true` → PHẢI là error."""
    line = json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": True,
            "result": "API Error: 503 server error.",
        }
    )
    runner = _FakeRunner(_stdout(line))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks[0].kind == "error"
    assert chunks[0].text == "API Error: 503 server error."


async def test_repeated_api_retry_records_are_status() -> None:
    """api_retry lặp lại (thực đo: 10 lần) là tiến trình, không phải kết quả."""
    line = json.dumps(
        {
            "type": "system",
            "subtype": "api_retry",
            "attempt": 1,
            "error_status": 503,
            "error": "server_error",
        }
    )
    runner = _FakeRunner(_stdout(*([line] * 10)))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["status"] * 10
    assert {c.text for c in chunks} == {"system: api_retry"}


# ── malformed / invalid payload ──────────────────────────────────────────


async def test_malformed_line_then_valid_records_continue() -> None:
    runner = _FakeRunner(
        _stdout(
            "{not json",
            json.dumps({"type": "system", "subtype": "init"}),
            json.dumps(
                {"type": "result", "subtype": "success", "is_error": False,
                 "result": '{"ok": true}'}
            ),
        )
    )
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["error", "status", "result"]
    assert chunks[2].result == {"ok": True}


async def test_top_level_non_dict_is_error() -> None:
    runner = _FakeRunner(_stdout("[1, 2, 3]"))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["error"]


async def test_result_string_invalid_json_is_error() -> None:
    line = json.dumps(
        {"type": "result", "subtype": "success", "is_error": False, "result": "not json"}
    )
    runner = _FakeRunner(_stdout(line))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["error"]


async def test_result_string_non_dict_payload_is_error() -> None:
    line = json.dumps(
        {"type": "result", "subtype": "success", "is_error": False, "result": "[1, 2]"}
    )
    runner = _FakeRunner(_stdout(line))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["error"]


async def test_result_record_without_result_key_is_error() -> None:
    line = json.dumps({"type": "result", "subtype": "success", "is_error": False})
    runner = _FakeRunner(_stdout(line))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["error"]


async def test_second_result_record_is_error_not_second_result() -> None:
    """Hợp đồng "đúng 1 result": record result thứ hai → error, không phải result."""
    line = json.dumps(
        {"type": "result", "subtype": "success", "is_error": False, "result": '{"a": 1}'}
    )
    runner = _FakeRunner(_stdout(line, line))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["result", "error"]


async def test_assistant_without_text_block_is_status() -> None:
    line = json.dumps({"type": "assistant", "message": {"content": [], "role": "assistant"}})
    runner = _FakeRunner(_stdout(line))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["status"]


async def test_assistant_with_malformed_message_is_status() -> None:
    runner = _FakeRunner(_stdout(json.dumps({"type": "assistant", "message": "oops"})))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["status"]


async def test_unknown_record_type_is_status() -> None:
    runner = _FakeRunner(_stdout(json.dumps({"type": "brand_new_kind_of_record"})))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["status"]
    assert chunks[0].text == "brand_new_kind_of_record"


async def test_record_without_type_is_status() -> None:
    runner = _FakeRunner(_stdout(json.dumps({"no_type": 1})))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["status"]


# ── empty stdout / exit / stderr ─────────────────────────────────────────


async def test_empty_stdout_yields_no_chunks() -> None:
    chunks = await _collect(ClaudeAdapter(_FakeRunner([])), _request())
    assert chunks == []


async def test_empty_line_is_error_not_crash() -> None:
    runner = _FakeRunner(_stdout(""))
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["error"]


async def test_stderr_maps_to_status() -> None:
    runner = _FakeRunner([ProcessEvent(kind="stderr", line="warning")])
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks[0].kind == "status"
    assert chunks[0].text == "warning"


async def test_nonzero_exit_maps_to_error() -> None:
    runner = _FakeRunner([ProcessEvent(kind="exit", exit_code=2)])
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["error"]


async def test_zero_exit_yields_nothing() -> None:
    runner = _FakeRunner([ProcessEvent(kind="exit", exit_code=0)])
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert chunks == []


async def test_arg_error_shape_empty_stdout_plus_nonzero_exit() -> None:
    """Lỗi tham số thật: stderr có message, stdout RỖNG → chỉ còn error của exit."""
    stderr = _FIXTURES.joinpath("arg_error.txt").read_text(encoding="utf-8").strip()
    assert "unknown option" in stderr
    runner = _FakeRunner(
        [ProcessEvent(kind="stderr", line=stderr), ProcessEvent(kind="exit", exit_code=1)]
    )
    chunks = await _collect(ClaudeAdapter(runner), _request())
    assert _kinds(chunks) == ["status", "error"]


# ── reset state giữa các invoke ──────────────────────────────────────────


async def test_state_resets_between_invokes() -> None:
    """Invoke 2 phải nhận được result của mình, không bị chặn bởi state invoke 1."""
    line = json.dumps(
        {"type": "result", "subtype": "success", "is_error": False, "result": '{"n": 1}'}
    )
    runner = _ReplayRunner([_stdout(line), _stdout(line)])
    adapter = ClaudeAdapter(runner)
    first = await _collect(adapter, _request())
    second = await _collect(adapter, _request())
    assert _kinds(first) == ["result"]
    assert _kinds(second) == ["result"]


async def test_seen_result_flag_reset_on_new_invoke() -> None:
    line = json.dumps(
        {"type": "result", "subtype": "success", "is_error": False, "result": '{"n": 1}'}
    )
    runner = _ReplayRunner([_stdout(line, line), _stdout(line)])
    adapter = ClaudeAdapter(runner)
    first = await _collect(adapter, _request())
    second = await _collect(adapter, _request())
    assert _kinds(first) == ["result", "error"]  # result thứ hai trong CÙNG invoke
    assert _kinds(second) == ["result"]  # invoke mới: sạch


async def test_two_invokes_same_adapter_produce_independent_results() -> None:
    def _line(value: int) -> str:
        return json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": json.dumps({"n": value}),
            }
        )

    runner = _ReplayRunner([_stdout(_line(1)), _stdout(_line(2))])
    adapter = ClaudeAdapter(runner)
    first = _results(await _collect(adapter, _request()))
    second = _results(await _collect(adapter, _request()))
    assert first == [{"n": 1}]
    assert second == [{"n": 2}]


# ── boundary: không parse domain, không đụng CodexAdapter ────────────────


def test_no_domain_models_import() -> None:
    modules = _imported_modules(claude_module)
    assert not any("domain.models" in m for m in modules), modules


def test_no_domain_validation_calls() -> None:
    """Không `model_validate`/`Plan`/`Review` — adapter chỉ trả dict thô."""
    source = inspect.getsource(claude_module)
    for forbidden in ("model_validate", "Plan(", "Review(", "plan_parser", "review_parser"):
        assert forbidden not in source, forbidden


def test_claude_adapter_does_not_import_codex_adapter() -> None:
    """Hai adapter độc lập: không import lẫn nhau (docstring tham chiếu thì được)."""
    assert not any(
        "codex" in module.lower() for module in _imported_modules(claude_module)
    )


def test_codex_adapter_default_command_unchanged() -> None:
    """P10-009 không được sửa CodexAdapter — chốt lại hợp đồng của nó."""
    from agent_loop.infra.agents.codex_adapter import CodexAdapter

    assert CodexAdapter(_FakeRunner([])).base_command == [
        "codex",
        "exec",
        "--json",
        "--skip-git-repo-check",
    ]
    assert not any(
        "claude" in module.lower() for module in _imported_modules(codex_module)
    )


# ── fixture sanitization ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "name",
    [
        "implement_success.jsonl",
        "implement_with_tool_calls.jsonl",
        "api_error.jsonl",
        "arg_error.txt",
        "verbose_required.txt",
    ],
)
def test_fixtures_are_sanitized(name: str) -> None:
    """Không username/khoá/token/URL provider/đường dẫn cá nhân trong fixture."""
    text = _FIXTURES.joinpath(name).read_text(encoding="utf-8")
    for secret in (
        "khang",
        "/Users/",
        "/private/tmp",
        "ANTHROPIC_API_KEY",
        "sk-ant",
        "http://",
        "https://",
        "localhost",
        "toolu_bdrk",
    ):
        assert secret not in text, f"{name} leaks {secret!r}"
    assert text.isascii(), f"{name} must stay ASCII"


@pytest.mark.parametrize(
    "name",
    ["implement_success.jsonl", "implement_with_tool_calls.jsonl", "api_error.jsonl"],
)
def test_every_fixture_line_is_one_json_object(name: str) -> None:
    """Hợp đồng transport: 1 dòng stdout = 1 JSON object."""
    for line in _FIXTURES.joinpath(name).read_text(encoding="utf-8").splitlines():
        if line.strip():
            assert isinstance(json.loads(line), dict)


# ── chuẩn hoá fence trước json.loads tầng hai (P10-014, DEF-4) ───────────
#
# Template cấm fence tường minh (P10-011) nhưng model thật vẫn bọc ```json —
# DEF-4. `_unfence` bỏ ĐÚNG một khối fence bao TRỌN chuỗi `result`; mọi markdown
# khác giữ nguyên để `json.loads` từ chối như trước. Transport (`type`/`is_error`/
# `result`) KHÔNG đổi: chuẩn hoá chỉ chạm chuỗi payload tầng hai.

_PAYLOAD = '{"status": "ok"}'


def _result_record(payload: str) -> list[ProcessEvent]:
    """Record `result` terminal mang `payload` — đúng chỗ parse tầng hai."""
    return _stdout(
        json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": payload,
            }
        )
    )


@pytest.mark.parametrize(
    "raw",
    [
        _PAYLOAD,  # JSON trần: đường cũ, không được đổi
        f"```json\n{_PAYLOAD}\n```",  # fence có language tag
        f"```\n{_PAYLOAD}\n```",  # fence trần
        f"\n\n  ```json\n{_PAYLOAD}\n```  \n\n",  # whitespace hai đầu
        f"```json\n{_PAYLOAD}```",  # thiếu newline trước fence đóng
        '```json\n{\n  "status": "ok"\n}\n```',  # payload đa dòng
    ],
)
async def test_fenced_result_is_accepted(raw: str) -> None:
    chunks = await _collect(ClaudeAdapter(_FakeRunner(_result_record(raw))), _request())
    assert _kinds(chunks) == ["result"]
    assert chunks[0].result == {"status": "ok"}


@pytest.mark.parametrize(
    "raw",
    [
        f"Here is the patch\n\n```json\n{_PAYLOAD}\n```",  # prose trước
        f"```json\n{_PAYLOAD}\n```\n\nAnything else?",  # prose sau
        f"```json\n{_PAYLOAD}\n```\n```json\n{_PAYLOAD}\n```",  # hai khối
        f"intro\n```json\n{_PAYLOAD}\n```\noutro",  # prose lẫn hai đầu
        "```json\nnot json at all\n```",  # fence hợp lệ, ruột KHÔNG phải JSON
    ],
)
async def test_non_bare_fence_still_errors(raw: str) -> None:
    chunks = await _collect(ClaudeAdapter(_FakeRunner(_result_record(raw))), _request())
    assert _kinds(chunks) == ["error"]


async def test_error_message_quotes_original_text_not_normalized() -> None:
    """Thông điệp lỗi PHẢI byte-identical với trước P10-014: nêu chuỗi GỐC."""
    raw = "```json\nnope\n```"
    chunks = await _collect(ClaudeAdapter(_FakeRunner(_result_record(raw))), _request())
    assert chunks[0].text == f"invalid result JSON: {raw!r}"


async def test_fenced_non_object_payload_keeps_its_own_error() -> None:
    """Fence bọc mảng: unfence xong vẫn là list → error 'expected object' giữ nguyên."""
    events = _result_record("```json\n[1, 2]\n```")
    chunks = await _collect(ClaudeAdapter(_FakeRunner(events)), _request())
    assert _kinds(chunks) == ["error"]
    assert chunks[0].text == "expected result object, got list"


async def test_fence_normalization_does_not_touch_is_error_path() -> None:
    """`is_error: true` vẫn là error dù payload bọc fence — cờ thắng, không parse."""
    line = json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": True,
            "result": f"```json\n{_PAYLOAD}\n```",
        }
    )
    chunks = await _collect(ClaudeAdapter(_FakeRunner(_stdout(line))), _request())
    assert _kinds(chunks) == ["error"]


def test_unfence_is_not_a_markdown_parser() -> None:
    """Trực tiếp trên helper: chỉ khối bao TRỌN chuỗi bị bỏ, còn lại nguyên trạng."""
    assert claude_module._unfence(_PAYLOAD) is _PAYLOAD  # không fence → object cũ
    assert claude_module._unfence(f"```json\n{_PAYLOAD}\n```") == _PAYLOAD
    assert claude_module._unfence("`inline`") == "`inline`"
    assert claude_module._unfence("") == ""
    two = f"```\n{_PAYLOAD}\n```\n```\n{_PAYLOAD}\n```"
    assert claude_module._unfence(two) == two


def test_unfence_matches_codex_adapter_behaviour() -> None:
    """Hai adapter phải chuẩn hoá GIỐNG NHAU — lệch là hai agent hành xử khác nhau."""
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
        "",
    ]
    for case in cases:
        assert claude_module._unfence(case) == codex_module._unfence(case), case


async def test_existing_fixtures_unchanged_by_normalization() -> None:
    """Fixture thật (payload TRẦN) cho kết quả y như trước khi có `_unfence`."""
    runner = _FakeRunner(_fixture_events("implement_success.jsonl"))
    results = _results(await _collect(ClaudeAdapter(runner), _request()))
    assert results == [
        {
            "summary": "fix subtraction bug",
            "tasks": [{"id": "t1", "title": "Fix add", "detail": "use plus"}],
        }
    ]
