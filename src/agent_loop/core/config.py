"""AppConfig + ConfigLoader + PolicyLoader — cấu hình runtime.

Khớp `config.yaml` (DESIGN Phụ lục A): `agents`, `checks`, `limits`, `context`,
`workflow_file`, `policy_file`. Mọi trường có default an toàn nên `AppConfig()`
khởi tạo hợp lệ không cần tham số.

P1-004: schema + default. P1-005: `ConfigLoader.load(...)` đọc YAML + merge lên
default. Loader đọc trực tiếp qua `pathlib` (bootstrap) — WorkspaceManager (P3)
sẽ là cổng FS về sau (xem Coding Order 🔧#3), chưa cần ở đây.

P10-007: `PolicyLoader.load(...)` đọc `.agent-loop/<policy_file>` → `PolicyConfig`.
Module này import `domain` (`PolicyConfig`/`DomainError`) — chiều hướng VÀO trong,
hợp lệ theo §1.2. `PolicyEngine` vẫn KHÔNG biết YAML/file: nó chỉ nhận `PolicyConfig`.
"""

from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]  # AN-7: add types-PyYAML in dev-deps to drop this
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..domain.errors import DomainError
from ..domain.models import PolicyConfig


class _StrictModel(BaseModel):
    """Base: cấm key thừa → AC2 'key thừa → raise lỗi rõ ràng'."""

    model_config = ConfigDict(extra="forbid")


class AgentConfig(_StrictModel):
    """Lệnh CLI + capabilities của một agent (chuỗi thô — map sang domain sau)."""

    command: list[str]
    capabilities: list[str]


class CheckConfig(_StrictModel):
    """Một deterministic check (lint/types/tests)."""

    name: str
    command: list[str]
    required: bool = True


class AgentsConfig(_StrictModel):
    """Hai agent MVP; default khớp Phụ lục A."""

    codex: AgentConfig = Field(
        default_factory=lambda: AgentConfig(
            command=["codex", "exec", "--json", "--skip-git-repo-check"],
            capabilities=["plan", "split", "review"],
        )
    )
    claude: AgentConfig = Field(
        default_factory=lambda: AgentConfig(
            command=["claude", "--print", "--output-format", "stream-json", "--verbose"],
            capabilities=["implement", "test"],
        )
    )


class LimitsConfig(_StrictModel):
    """Ngưỡng vòng lặp review/checks + auto-accept plan."""

    max_review_iterations: int = 3
    max_check_retries: int = 2
    auto_accept_plan: bool = False
    check_timeout_s: float | None = Field(default=900.0, gt=0)


class ContextConfig(_StrictModel):
    """Ngưỡng heuristic cho ContextManager (event count)."""

    rotate_after_events: int = 400
    checkpoint_after_events: int = 100


def _default_checks() -> list[CheckConfig]:
    return [
        CheckConfig(name="lint", command=["ruff", "check", "."], required=True),
        CheckConfig(name="types", command=["mypy", "src"], required=True),
        CheckConfig(name="tests", command=["pytest", "-q"], required=True),
    ]


class AppConfig(_StrictModel):
    """Cấu hình ứng dụng — nạp từ `.agent-loop/config.yaml` qua ConfigLoader."""

    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    checks: list[CheckConfig] = Field(default_factory=_default_checks)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    context: ContextConfig = Field(default_factory=ContextConfig)
    workflow_file: str = "workflow.yaml"
    policy_file: str = "policy.yaml"


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Merge `override` lên `base` theo chiều sâu (dict); giá trị khác dict thay thế."""
    result = dict(base)
    for key, value in override.items():
        existing = result.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            result[key] = _deep_merge(existing, value)
        else:
            result[key] = value
    return result


class ConfigLoader:
    """Đọc `.agent-loop/config.yaml`, merge lên default, trả `AppConfig`."""

    subdir = ".agent-loop"
    filename = "config.yaml"

    def load(self, project_dir: Path) -> AppConfig:
        path = project_dir / self.subdir / self.filename
        if not path.exists():
            return AppConfig()
        raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))
        if raw is None:
            return AppConfig()
        if not isinstance(raw, dict):
            raise ValueError(
                f"{path} phải là mapping YAML, nhận {type(raw).__name__}"
            )
        merged = _deep_merge(AppConfig().model_dump(), raw)
        return AppConfig.model_validate(merged)


class PolicyLoader:
    """Đọc `.agent-loop/<policy_file>` → `PolicyConfig` (P10-007).

    Tách khỏi `PolicyEngine` một cách CỐ Ý: engine freeze ở decision 2 ("engine chỉ
    nhận `PolicyConfig`; KHÔNG đọc `policy.yaml`") nên việc đọc file thuộc lớp
    config, không thuộc engine. Loader thuần I/O + validate, KHÔNG quyết định
    allow/deny.

    Frozen rulings (P10-007):
    1. Đường dẫn = `project_dir / ".agent-loop" / config.policy_file`.
    2. File không tồn tại (hoặc rỗng) → `PolicyConfig()` default, KHÔNG raise:
       project chưa `init` vẫn chạy được như trước.
    3. File TỒN TẠI mà hỏng → `DomainError` prefix "Invalid policy configuration:";
       KHÔNG âm thầm rơi về default.
    4. Khóa gốc `policy:` (đúng template đóng gói) được unwrap; file phẳng cũng
       nhận. KHÔNG thêm alias/mapping tương thích nào khác.
    5. Khóa lạ bị `PolicyConfig` bỏ qua (model freeze, không `extra="forbid"`) →
       loader tự bắt khóa lạ để cấu hình sai KHÔNG im lặng (ruling 3).
    """

    subdir = ".agent-loop"
    _root_key = "policy"
    _error_prefix = "Invalid policy configuration:"

    def load(self, project_dir: Path, config: AppConfig) -> PolicyConfig:
        """Trả `PolicyConfig` đã validate; thiếu file → default, file hỏng → DomainError."""
        path = project_dir / self.subdir / config.policy_file
        if not path.is_file():
            return PolicyConfig()
        try:
            raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise DomainError(f"{self._error_prefix} {path}: {exc}") from exc
        if raw is None:
            return PolicyConfig()
        return self._validate(self._unwrap(raw, path), path)

    def _unwrap(self, raw: object, path: Path) -> dict[str, object]:
        """Bỏ khóa gốc `policy:` nếu có; kiểu không phải mapping → DomainError."""
        if not isinstance(raw, dict):
            raise DomainError(
                f"{self._error_prefix} {path}: expected a YAML mapping, "
                f"got {type(raw).__name__}"
            )
        if self._root_key not in raw:
            return raw
        inner = raw[self._root_key]
        if not isinstance(inner, dict):
            raise DomainError(
                f"{self._error_prefix} {path}: '{self._root_key}' must be a mapping, "
                f"got {type(inner).__name__}"
            )
        return inner

    def _validate(self, data: dict[str, object], path: Path) -> PolicyConfig:
        """Bắt khóa lạ trước, rồi validate qua Pydantic (giá trị sai → DomainError)."""
        unknown = sorted(set(data) - set(PolicyConfig.model_fields))
        if unknown:
            raise DomainError(
                f"{self._error_prefix} {path}: unknown field(s) {', '.join(unknown)}"
            )
        try:
            return PolicyConfig.model_validate(data)
        except ValidationError as exc:
            raise DomainError(f"{self._error_prefix} {path}: {exc}") from exc
