"""AppConfig + ConfigLoader — cấu hình runtime (self-contained, KHÔNG import domain).

Khớp `config.yaml` (DESIGN Phụ lục A): `agents`, `checks`, `limits`, `context`,
`workflow_file`, `policy_file`. Mọi trường có default an toàn nên `AppConfig()`
khởi tạo hợp lệ không cần tham số.

P1-004: schema + default. P1-005: `ConfigLoader.load(...)` đọc YAML + merge lên
default. Loader đọc trực tiếp qua `pathlib` (bootstrap) — WorkspaceManager (P3)
sẽ là cổng FS về sau (xem Coding Order 🔧#3), chưa cần ở đây.
"""

from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]  # AN-7: add types-PyYAML in dev-deps to drop this
from pydantic import BaseModel, ConfigDict, Field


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
            command=["codex", "--json"],
            capabilities=["plan", "split", "review"],
        )
    )
    claude: AgentConfig = Field(
        default_factory=lambda: AgentConfig(
            command=["claude", "--print", "--output-format", "stream-json"],
            capabilities=["implement", "test"],
        )
    )


class LimitsConfig(_StrictModel):
    """Ngưỡng vòng lặp review/checks + auto-accept plan."""

    max_review_iterations: int = 3
    max_check_retries: int = 2
    auto_accept_plan: bool = False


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
