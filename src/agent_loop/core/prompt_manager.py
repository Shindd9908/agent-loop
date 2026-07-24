"""PromptManager + PromptTemplate — load/render prompt template (P5-001).

Prompt đi ra file `prompts/*.md` (versioned, §4.2) — nơi *duy nhất* biết nội dung
prompt; đổi wording không đụng `.py` (R11). Mỗi file có YAML front matter
(`id/version/role/vars`) + body Markdown. `render` thay placeholder `{var}` bằng
regex tuỳ biến (không `str.format`/`eval`); vars khai báo trong header là nguồn
chân lý — thiếu/thừa biến → `DomainError` tất định.

`core` → chỉ phụ thuộc `domain.enums` (Capability) + `domain.errors` (DomainError)
+ stdlib + pyyaml. KHÔNG phụ thuộc WorkspaceManager — đọc trực tiếp từ
`prompts_dir` inject (giống ConfigLoader bootstrap, Coding Order 🔧#3).
"""

import re
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel

from ..domain.enums import Capability
from ..domain.errors import DomainError

# Placeholder `{identifier}` — identifier là tên Python hợp lệ. Literal brace
# không khớp mẫu này (vd JSON `{"k": 1}`) giữ nguyên.
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.DOTALL)


class PromptTemplate(BaseModel):
    """Một prompt template: header YAML + body, parse từ `prompts/<id>.md`."""

    id: str
    version: str
    role: Capability
    vars: tuple[str, ...]
    body: str


class PromptManager:
    """Load + render template từ `prompts_dir`; cache load-once theo lifetime."""

    def __init__(self, prompts_dir: Path) -> None:
        self.prompts_dir = prompts_dir
        self._by_id: dict[str, PromptTemplate] = {}
        self._by_id_version: dict[tuple[str, str], PromptTemplate] = {}

    def render(self, template_id: str, **vars: object) -> str:
        """Trả prompt cuối: thay `{var}` bằng giá trị. Thiếu/thừa biến → DomainError."""
        template = self._load(template_id)
        declared = set(template.vars)
        provided = set(vars)
        if provided != declared:
            missing = sorted(declared - provided)
            extra = sorted(provided - declared)
            if missing:
                raise DomainError(f"Prompt template {template_id} missing variables: {missing}")
            raise DomainError(f"Prompt template {template_id} unexpected variables: {extra}")

        def _sub(match: re.Match[str]) -> str:
            return str(vars[match.group(1)])

        return _PLACEHOLDER.sub(_sub, template.body)

    def version_of(self, template_id: str) -> str:
        """Trả `version` header (ghi vào event/artifact meta.prompt_version — audit)."""
        return self._load(template_id).version

    # ── private: load + parse (load-once theo lifetime) ──────────────
    def _load(self, template_id: str) -> PromptTemplate:
        cached = self._by_id.get(template_id)
        if cached is not None:
            return cached
        path = self.prompts_dir / f"{template_id}.md"
        if not path.is_file():
            raise DomainError(f"Prompt template not found: {template_id}")
        template = self._parse(path)
        self._by_id[template_id] = template
        self._by_id_version[(template.id, template.version)] = template
        return template

    @staticmethod
    def _parse(path: Path) -> PromptTemplate:
        text = path.read_text(encoding="utf-8")
        match = _FRONT_MATTER.match(text)
        if match is None:
            raise DomainError(f"Prompt template malformed front matter: {path.stem}")
        header = yaml.safe_load(match.group(1))
        if not isinstance(header, dict):
            raise DomainError(f"Prompt template malformed front matter: {path.stem}")
        header_id = header.get("id")
        if header_id != path.stem:
            raise DomainError(
                f"Prompt template id mismatch: expected {path.stem}, got {header_id}"
            )
        return PromptTemplate(
            id=header["id"],
            version=str(header["version"]),
            role=Capability(header["role"]),
            vars=tuple(header.get("vars", [])),
            body=match.group(2),
        )
