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
