"""Unit tests cho PromptManager + PromptTemplate (P5-001) — dùng tmp_path.

Phủ: parse header/body; role→Capability; version_of; render đúng; literal brace
JSON/code giữ nguyên; template thiếu; id/filename mismatch; thiếu/thừa biến +
message tất định; cache load-once; đổi wording không cần đổi `.py`; smoke test
mọi template shipped parse được.
"""

from pathlib import Path

import pytest

from agent_loop.core.prompt_manager import PromptManager, PromptTemplate
from agent_loop.domain.enums import Capability
from agent_loop.domain.errors import DomainError

_SHIPPED = Path(__file__).parents[3] / "src" / "agent_loop" / "templates" / "prompts"


def _write(dir_: Path, stem: str, *, header: str, body: str) -> None:
    dir_.mkdir(parents=True, exist_ok=True)
    (dir_ / f"{stem}.md").write_text(f"---\n{header}\n---\n{body}", encoding="utf-8")


def _greeter(tmp_path: Path) -> PromptManager:
    _write(
        tmp_path,
        "greeter",
        header='id: greeter\nversion: "2.1"\nrole: plan\nvars: [name, goal]',
        body="Hello {name}, your goal is {goal}.",
    )
    return PromptManager(tmp_path)


def test_parse_header_and_body(tmp_path: Path) -> None:
    pm = _greeter(tmp_path)
    rendered = pm.render("greeter", name="Ada", goal="ship")
    assert rendered == "Hello Ada, your goal is ship."


def test_role_parsed_as_capability(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "rev",
        header='id: rev\nversion: "1.0"\nrole: review\nvars: []',
        body="body",
    )
    pm = PromptManager(tmp_path)
    # render with no vars exercises the load → PromptTemplate.role is a Capability
    assert pm.render("rev") == "body"


def test_version_of(tmp_path: Path) -> None:
    pm = _greeter(tmp_path)
    assert pm.version_of("greeter") == "2.1"


def test_render_correct_substitution(tmp_path: Path) -> None:
    pm = _greeter(tmp_path)
    assert pm.render("greeter", name="X", goal="Y") == "Hello X, your goal is Y."


def test_literal_braces_preserved(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "jsonic",
        header='id: jsonic\nversion: "1.0"\nrole: plan\nvars: [name]',
        body='Hi {name}. Example: {"key": 1, "nested": {"a": 2}} and { spaced }.',
    )
    pm = PromptManager(tmp_path)
    out = pm.render("jsonic", name="Z")
    # {name} replaced; JSON braces and `{ spaced }` (not a bare identifier) preserved
    assert out == 'Hi Z. Example: {"key": 1, "nested": {"a": 2}} and { spaced }.'


def test_missing_template(tmp_path: Path) -> None:
    pm = PromptManager(tmp_path)
    with pytest.raises(DomainError) as exc:
        pm.render("nope")
    assert str(exc.value) == "Prompt template not found: nope"


def test_id_filename_mismatch(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "wrongname",
        header='id: actual\nversion: "1.0"\nrole: plan\nvars: []',
        body="b",
    )
    pm = PromptManager(tmp_path)
    with pytest.raises(DomainError) as exc:
        pm.render("wrongname")
    assert str(exc.value) == "Prompt template id mismatch: expected wrongname, got actual"


def test_missing_variable_deterministic(tmp_path: Path) -> None:
    pm = _greeter(tmp_path)
    with pytest.raises(DomainError) as exc:
        pm.render("greeter", name="only")
    # sorted names in the message
    assert str(exc.value) == "Prompt template greeter missing variables: ['goal']"


def test_extra_variable_deterministic(tmp_path: Path) -> None:
    pm = _greeter(tmp_path)
    with pytest.raises(DomainError) as exc:
        pm.render("greeter", name="a", goal="b", zzz="c", aaa="d")
    assert str(exc.value) == "Prompt template greeter unexpected variables: ['aaa', 'zzz']"


def test_cache_load_once(tmp_path: Path) -> None:
    pm = _greeter(tmp_path)
    first = pm.render("greeter", name="a", goal="b")
    # mutate the file on disk after first load; load-once means no re-read
    _write(
        tmp_path,
        "greeter",
        header='id: greeter\nversion: "9.9"\nrole: plan\nvars: [name, goal]',
        body="CHANGED {name} {goal}",
    )
    assert pm.render("greeter", name="a", goal="b") == first
    assert pm.version_of("greeter") == "2.1"  # still the originally-loaded version


def test_wording_change_needs_no_python(tmp_path: Path) -> None:
    # A fresh manager reads whatever body the file has — behaviour driven by the
    # template file, not Python code.
    _write(
        tmp_path,
        "greeter",
        header='id: greeter\nversion: "2.1"\nrole: plan\nvars: [name, goal]',
        body="Totally different wording: {goal} for {name}",
    )
    pm = PromptManager(tmp_path)
    assert pm.render("greeter", name="Ada", goal="ship") == (
        "Totally different wording: ship for Ada"
    )


def test_shipped_templates_parse() -> None:
    """Smoke: every shipped prompt template parses + id matches filename."""
    pm = PromptManager(_SHIPPED)
    stems = sorted(p.stem for p in _SHIPPED.glob("*.md"))
    assert stems  # sanity: templates exist
    for stem in stems:
        version = pm.version_of(stem)  # loads + validates header/filename/role
        assert version


def test_prompt_template_is_pydantic() -> None:
    t = PromptTemplate(id="x", version="1.0", role=Capability.PLAN, vars=("a",), body="{a}")
    assert t.role is Capability.PLAN
    assert t.vars == ("a",)


# ── Shipped output contracts (P10-011, DEF-1) ─────────────────────────────
#
# Smoke P10-010 chứng minh: template cũ mô tả output bằng prose nên Codex trả
# prose → `json.loads` tầng hai thất bại → run FAILED ngay bước planning. Các
# test dưới ghim HỢP ĐỒNG OUTPUT của 4 template sinh payload máy đọc, để một lần
# sửa wording không âm thầm làm rơi yêu cầu "raw JSON only".

# Header đóng băng: id/role/vars KHÔNG được đổi khi sửa nội dung (rule 1).
_CONTRACT_TEMPLATES: dict[str, tuple[Capability, tuple[str, ...]]] = {
    "planner": (Capability.PLAN, ("goal", "decisions")),
    "review": (Capability.REVIEW, ("diff", "spec", "decisions")),
    "implement": (Capability.IMPLEMENT, ("task", "plan", "decisions")),
    "fix": (Capability.IMPLEMENT, ("review_comments", "checks", "decisions")),
}

# Giá trị var giả để render: nội dung không quan trọng, chỉ cần render thành công.
_STUB_VARS: dict[str, str] = {
    "goal": "GOAL-STUB",
    "decisions": "DECISIONS-STUB",
    "diff": "DIFF-STUB",
    "spec": "SPEC-STUB",
    "task": "TASK-STUB",
    "plan": "PLAN-STUB",
    "review_comments": "COMMENTS-STUB",
    "checks": "CHECKS-STUB",
}

# Metadata thuộc runtime (P10-008C): template KHÔNG được hỏi agent những khóa này.
_ORCHESTRATION_KEYS = ('"id"', '"iteration"', '"created_at"', '"reviewer"')


def _squeeze(text: str) -> str:
    """Gộp mọi run whitespace thành một space — bỏ ảnh hưởng của wrap dòng."""
    return " ".join(text.split())


def _render_shipped(template_id: str) -> str:
    """Render template đóng gói với var giả (dùng manager mới → không cache chéo)."""
    _capability, declared = _CONTRACT_TEMPLATES[template_id]
    pm = PromptManager(_SHIPPED)
    return pm.render(template_id, **{name: _STUB_VARS[name] for name in declared})


@pytest.mark.parametrize("template_id", sorted(_CONTRACT_TEMPLATES))
def test_contract_template_headers_unchanged(template_id: str) -> None:
    """id/role/vars đóng băng: đổi wording KHÔNG được đổi hợp đồng gọi."""
    capability, declared = _CONTRACT_TEMPLATES[template_id]
    template = PromptManager(_SHIPPED)._load(template_id)
    assert template.id == template_id
    assert template.role is capability
    assert template.vars == declared  # đúng thứ tự khai báo, không chỉ cùng tập hợp


@pytest.mark.parametrize("template_id", sorted(_CONTRACT_TEMPLATES))
def test_contract_template_version_is_1_1(template_id: str) -> None:
    """Bump 1.0 → 1.1: `meta.prompt_version` của artifact phải phân biệt được."""
    assert PromptManager(_SHIPPED).version_of(template_id) == "1.1"


@pytest.mark.parametrize("template_id", sorted(_CONTRACT_TEMPLATES))
def test_contract_template_references_every_declared_var(template_id: str) -> None:
    """Mọi var khai báo phải xuất hiện trong body — var chết = prompt mất dữ liệu."""
    _capability, declared = _CONTRACT_TEMPLATES[template_id]
    body = PromptManager(_SHIPPED)._load(template_id).body
    for name in declared:
        assert f"{{{name}}}" in body
    rendered = _render_shipped(template_id)
    for name in declared:
        assert _STUB_VARS[name] in rendered  # thay thật, không chỉ có mặt


@pytest.mark.parametrize("template_id", sorted(_CONTRACT_TEMPLATES))
def test_contract_template_forbids_fences_and_surrounding_prose(template_id: str) -> None:
    """DEF-1 cốt lõi: cấm fence + cấm prose hai đầu phải nói TƯỜNG MINH.

    So khớp trên bản đã gộp whitespace: template wrap dòng ở 80 cột nên một câu
    có thể bị cắt ngang bởi newline. Chuẩn hoá ở test để việc wrap lại wording
    KHÔNG làm đỏ test (và ngược lại, test không ép template phải wrap kiểu nào).
    """
    rendered = _squeeze(_render_shipped(template_id))
    assert "one raw JSON object and nothing else" in rendered
    assert "No Markdown code fences" in rendered
    assert "no prose before the JSON" in rendered
    assert "no prose after the JSON" in rendered
    assert "no comments" in rendered


@pytest.mark.parametrize("template_id", sorted(_CONTRACT_TEMPLATES))
def test_contract_template_has_no_stub_text(template_id: str) -> None:
    """Không còn TODO/FIXME/placeholder sót lại trong template đóng gói."""
    body = PromptManager(_SHIPPED)._load(template_id).body
    for marker in ("TODO", "FIXME", "XXX", "TBD", "<placeholder>"):
        assert marker not in body


def test_planner_requests_exact_plan_contract() -> None:
    """Payload planner phải khớp CHÍNH XÁC schema `Plan` mà `parse_plan_result` nhận."""
    rendered = _render_shipped("planner")
    assert (
        '{"summary": "string", "tasks": '
        '[{"id": "string", "title": "string", "detail": "string"}]}'
    ) in rendered
    # Không hỏi audit metadata: Plan chỉ có summary/tasks (+ created_by default).
    for banned in ('"created_at"', '"timestamp"', '"plan_id"', '"author"'):
        assert banned not in rendered


def test_review_requests_only_agent_owned_fields() -> None:
    """Review chỉ hỏi verdict + comments; id/iteration/created_at/reviewer là của runtime."""
    rendered = _render_shipped("review")
    assert '"verdict": "approved | changes_requested"' in rendered
    assert '"severity": "info | warn | block"' in rendered
    assert '"file": "string or null"' in rendered
    assert '"line": "integer or null"' in rendered


def test_review_excludes_orchestration_metadata() -> None:
    """Chốt hồi quy P10-008C: template KHÔNG được mời agent tự đặt metadata audit.

    Chỉ kiểm phần *sau* mốc "Response format" vì thân prompt có quyền nhắc rằng
    runtime sở hữu các khóa đó (đúng ý đồ) — cấm là cấm trong hợp đồng payload.
    """
    rendered = _render_shipped("review")
    contract = rendered.split("## Response format", 1)[1]
    schema_line = next(
        line for line in contract.splitlines() if line.startswith('{"verdict"')
    )
    for banned in _ORCHESTRATION_KEYS:
        assert banned not in schema_line


def test_review_verdict_values_match_domain_enum() -> None:
    """Chuỗi verdict trong prompt phải là giá trị enum thật, không phải APPROVED hoa."""
    from agent_loop.domain.enums import ReviewVerdict

    rendered = _render_shipped("review")
    for verdict in ReviewVerdict:
        assert verdict.value in rendered
    assert "APPROVED" not in rendered  # dạng hoa cũ (v1.0) đã bị loại


@pytest.mark.parametrize("template_id", ["implement", "fix"])
def test_implement_and_fix_request_minimal_status_payload(template_id: str) -> None:
    """implement/fix chỉ cần payload nhỏ nhất consumer đã nhận: `{"status": "ok"}`.

    `Orchestrator._invoke_implement` bỏ qua nội dung result trừ khóa `type`, nên
    KHÔNG chế model/parser mới cho bước này.
    """
    rendered = _render_shipped(template_id)
    assert '{"status": "ok"}' in rendered


@pytest.mark.parametrize("template_id", ["implement", "fix", "review"])
def test_spec_change_signal_uses_supported_json_shape(template_id: str) -> None:
    """Tín hiệu spec-change đi trong payload JSON mà consumer HIỆN TẠI đã đọc.

    `_invoke_implement` và `_do_review` đều so `result["type"] ==
    "spec_change_required"` → escape hatch nằm sẵn trong hợp đồng JSON, không cần
    token prose (token đó ở v1.0 không ai đọc).
    """
    rendered = _render_shipped(template_id)
    assert '"type": "spec_change_required"' in rendered
    assert '"detail"' in rendered


def test_planner_spec_change_uses_summary_token() -> None:
    """Planner KHÔNG có consumer cho `type`: giữ token trong `summary` + tasks rỗng.

    `parse_plan_result` validate thẳng thành `Plan`, nên payload
    `{"type": ...}` sẽ raise "Invalid plan payload" thay vì báo xung đột. Vì vậy
    planner phải dùng kênh khác — xem Architecture Notes (tension đã báo cáo).
    """
    rendered = _render_shipped("planner")
    assert "SPEC_CHANGE_REQUIRED" in rendered
    assert '"type": "spec_change_required"' not in rendered


@pytest.mark.parametrize("template_id", sorted(_CONTRACT_TEMPLATES))
def test_contract_template_preserves_spec_freeze_instruction(template_id: str) -> None:
    """Chỉ thị 'không tự đổi locked decision' phải còn nguyên sau khi viết lại."""
    rendered = _render_shipped(template_id)
    assert "locked" in rendered
    assert _STUB_VARS["decisions"] in rendered
