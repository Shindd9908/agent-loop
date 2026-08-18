"""Unit tests cho ConfigLoader (P1-005) — dùng tmp_path."""

import ast
import inspect
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from agent_loop.core import policy_engine as policy_engine_module
from agent_loop.core.config import AppConfig, ConfigLoader, PolicyLoader
from agent_loop.domain.errors import DomainError
from agent_loop.domain.models import PolicyConfig


def _write_config(project_dir: Path, data: dict[str, object]) -> Path:
    cfg_dir = project_dir / ".agent-loop"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    path = cfg_dir / "config.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_round_trip_default(tmp_path: Path) -> None:
    """AC1: dump default → YAML → load → object bằng nhau."""
    default = AppConfig()
    _write_config(tmp_path, default.model_dump())
    assert ConfigLoader().load(tmp_path) == default


def test_missing_file_returns_default(tmp_path: Path) -> None:
    """AC3: không có config.yaml → default, không crash."""
    assert ConfigLoader().load(tmp_path) == AppConfig()


def test_missing_key_uses_default(tmp_path: Path) -> None:
    """AC2: key thiếu → lấy default (kể cả sâu, và section vắng)."""
    _write_config(tmp_path, {"limits": {"max_review_iterations": 9}})
    loaded = ConfigLoader().load(tmp_path)
    assert loaded.limits.max_review_iterations == 9
    assert loaded.limits.max_check_retries == 2
    assert loaded.limits.check_timeout_s == 900.0
    assert loaded.limits.auto_accept_plan is False
    assert loaded.agents == AppConfig().agents
    assert loaded.workflow_file == "workflow.yaml"


def test_extra_key_raises(tmp_path: Path) -> None:
    """AC2: key thừa → raise rõ ràng (không nuốt lặng)."""
    _write_config(tmp_path, {"unknown_top_level": 1})
    with pytest.raises(ValidationError):
        ConfigLoader().load(tmp_path)


def test_invalid_value_raises(tmp_path: Path) -> None:
    """AC2: value không hợp lệ → raise rõ ràng."""
    _write_config(tmp_path, {"limits": {"max_review_iterations": "not-an-int"}})
    with pytest.raises(ValidationError):
        ConfigLoader().load(tmp_path)


# ── PolicyLoader (P10-007) ────────────────────────────────────────────────


def _write_policy(project_dir: Path, text: str, *, name: str = "policy.yaml") -> Path:
    cfg_dir = project_dir / ".agent-loop"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    path = cfg_dir / name
    path.write_text(text, encoding="utf-8")
    return path


_SHIPPED_POLICY = (
    Path(__file__).parents[3] / "src" / "agent_loop" / "templates" / "policy.yaml"
)


def test_policy_missing_file_returns_defaults(tmp_path: Path) -> None:
    """Project chưa `init` → default, KHÔNG crash (ruling 2)."""
    assert PolicyLoader().load(tmp_path, AppConfig()) == PolicyConfig()


def test_policy_missing_dir_returns_defaults(tmp_path: Path) -> None:
    assert PolicyLoader().load(tmp_path / "nope", AppConfig()) == PolicyConfig()


def test_policy_empty_file_returns_defaults(tmp_path: Path) -> None:
    _write_policy(tmp_path, "")
    assert PolicyLoader().load(tmp_path, AppConfig()) == PolicyConfig()


def test_shipped_template_matches_defaults(tmp_path: Path) -> None:
    """Template đóng gói phải TRÙNG default → `init` không đổi hành vi."""
    _write_policy(tmp_path, _SHIPPED_POLICY.read_text(encoding="utf-8"))
    assert PolicyLoader().load(tmp_path, AppConfig()) == PolicyConfig()


def test_shipped_template_root_key_is_unwrapped(tmp_path: Path) -> None:
    """Template có khóa gốc `policy:`; giá trị non-default phải thực sự tới model."""
    _write_policy(tmp_path, "policy:\n  allow_network: true\n")
    assert PolicyLoader().load(tmp_path, AppConfig()).allow_network is True


def test_policy_flat_mapping_also_accepted(tmp_path: Path) -> None:
    _write_policy(tmp_path, "allow_network: true\n")
    assert PolicyLoader().load(tmp_path, AppConfig()).allow_network is True


@pytest.mark.parametrize(
    "field",
    [
        "allow_git_commit",
        "allow_git_push",
        "allow_delete",
        "allow_network",
        "allow_shell",
        "allow_write_file",
    ],
)
def test_every_flag_loads_both_ways(tmp_path: Path, field: str) -> None:
    """Mỗi cờ boolean nạp đúng ở CẢ true và false (không chỉ khác default)."""
    for value in (True, False):
        _write_policy(tmp_path, f"policy:\n  {field}: {str(value).lower()}\n")
        loaded = PolicyLoader().load(tmp_path, AppConfig())
        assert getattr(loaded, field) is value


def test_custom_allow_shell_false_is_honored(tmp_path: Path) -> None:
    _write_policy(tmp_path, "policy:\n  allow_shell: false\n")
    assert PolicyLoader().load(tmp_path, AppConfig()).allow_shell is False


def test_custom_allow_write_file_false_is_honored(tmp_path: Path) -> None:
    _write_policy(tmp_path, "policy:\n  allow_write_file: false\n")
    assert PolicyLoader().load(tmp_path, AppConfig()).allow_write_file is False


def test_partial_policy_keeps_other_defaults(tmp_path: Path) -> None:
    _write_policy(tmp_path, "policy:\n  allow_shell: false\n")
    loaded = PolicyLoader().load(tmp_path, AppConfig())
    assert loaded.allow_shell is False
    assert loaded.allow_write_file is True
    assert loaded.allow_git_commit is False


def test_policy_file_name_comes_from_config(tmp_path: Path) -> None:
    """Đường dẫn = project_dir/.agent-loop/<config.policy_file> (ruling 1)."""
    _write_policy(tmp_path, "policy:\n  allow_delete: true\n", name="other.yaml")
    config = AppConfig(policy_file="other.yaml")
    assert PolicyLoader().load(tmp_path, config).allow_delete is True
    # tên mặc định không tồn tại → default
    assert PolicyLoader().load(tmp_path, AppConfig()) == PolicyConfig()


def test_malformed_yaml_raises_domain_error(tmp_path: Path) -> None:
    _write_policy(tmp_path, "policy:\n  allow_shell: [unclosed\n")
    with pytest.raises(DomainError, match="^Invalid policy configuration:"):
        PolicyLoader().load(tmp_path, AppConfig())


def test_non_mapping_yaml_raises_domain_error(tmp_path: Path) -> None:
    _write_policy(tmp_path, "- just\n- a\n- list\n")
    with pytest.raises(DomainError, match="expected a YAML mapping"):
        PolicyLoader().load(tmp_path, AppConfig())


def test_non_mapping_root_key_raises_domain_error(tmp_path: Path) -> None:
    _write_policy(tmp_path, "policy: nope\n")
    with pytest.raises(DomainError, match="'policy' must be a mapping"):
        PolicyLoader().load(tmp_path, AppConfig())


def test_unknown_field_raises_domain_error(tmp_path: Path) -> None:
    """`PolicyConfig` bỏ qua key lạ → loader phải tự bắt (ruling 5)."""
    _write_policy(tmp_path, "policy:\n  allow_everything: true\n")
    with pytest.raises(DomainError, match="unknown field\\(s\\) allow_everything"):
        PolicyLoader().load(tmp_path, AppConfig())


def test_invalid_value_raises_domain_error(tmp_path: Path) -> None:
    _write_policy(tmp_path, "policy:\n  allow_shell: sometimes\n")
    with pytest.raises(DomainError, match="^Invalid policy configuration:"):
        PolicyLoader().load(tmp_path, AppConfig())


def test_invalid_file_never_falls_back_to_defaults(tmp_path: Path) -> None:
    """File TỒN TẠI mà sai → raise; KHÔNG âm thầm dùng default (ruling 3)."""
    _write_policy(tmp_path, "policy:\n  allow_shell: nope\n")
    with pytest.raises(DomainError):
        PolicyLoader().load(tmp_path, AppConfig())


def test_error_message_includes_path_and_detail(tmp_path: Path) -> None:
    path = _write_policy(tmp_path, "policy:\n  allow_shell: nope\n")
    with pytest.raises(DomainError) as excinfo:
        PolicyLoader().load(tmp_path, AppConfig())
    message = str(excinfo.value)
    assert message.startswith("Invalid policy configuration:")
    assert str(path) in message
    assert "allow_shell" in message


def test_policy_loader_writes_nothing(tmp_path: Path) -> None:
    project = tmp_path / "p"
    _write_policy(project, "policy:\n  allow_shell: false\n")
    before = sorted(p.name for p in (project / ".agent-loop").iterdir())
    PolicyLoader().load(project, AppConfig())
    assert sorted(p.name for p in (project / ".agent-loop").iterdir()) == before


def test_policy_loader_is_deterministic(tmp_path: Path) -> None:
    _write_policy(tmp_path, "policy:\n  allow_network: true\n")
    loader = PolicyLoader()
    assert loader.load(tmp_path, AppConfig()) == loader.load(tmp_path, AppConfig())


def test_policy_engine_does_not_read_files() -> None:
    """Engine vẫn freeze ở decision 2: không yaml/open/Path trong policy_engine.py."""
    tree = ast.parse(inspect.getsource(policy_engine_module))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    for bad in ("yaml", "pathlib", "config"):
        assert bad not in " ".join(imported), f"PolicyEngine must not import {bad}"
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "open" not in called


# ── Codex command contract (P10-008B2) ────────────────────────────────────

_SHIPPED_CONFIG = (
    Path(__file__).parents[3] / "src" / "agent_loop" / "templates" / "config.yaml"
)

_CODEX_COMMAND = ["codex", "exec", "--json", "--skip-git-repo-check"]


def test_codex_default_command_is_the_frozen_contract() -> None:
    """`exec` + `--json` bắt buộc; top-level `--json` bị CLI thật từ chối (P10-008A)."""
    assert AppConfig().agents.codex.command == _CODEX_COMMAND


def test_shipped_config_template_codex_command_matches_default() -> None:
    """Template đóng gói và default trong code KHÔNG được lệch nhau."""
    shipped = yaml.safe_load(_SHIPPED_CONFIG.read_text(encoding="utf-8"))
    assert shipped["agents"]["codex"]["command"] == _CODEX_COMMAND


def test_shipped_config_template_round_trips_to_defaults(tmp_path: Path) -> None:
    _write_config(tmp_path, yaml.safe_load(_SHIPPED_CONFIG.read_text(encoding="utf-8")))
    assert ConfigLoader().load(tmp_path) == AppConfig()


def test_codex_command_stays_one_flat_sequence(tmp_path: Path) -> None:
    """Không đổi shape field: vẫn là 1 list[str] phẳng, ghi đè được từ YAML."""
    _write_config(
        tmp_path,
        {
            "agents": {
                "codex": {
                    "command": ["codex", "exec", "--json"],
                    "capabilities": ["plan", "split", "review"],
                }
            }
        },
    )
    loaded = ConfigLoader().load(tmp_path)
    assert loaded.agents.codex.command == ["codex", "exec", "--json"]
    assert loaded.agents.claude == AppConfig().agents.claude


# ── Claude command contract (P10-009B) ────────────────────────────────────

# Thứ tự khớp `ClaudeAdapter._DEFAULT_COMMAND`: CLI thật yêu cầu `--verbose` khi
# dùng `--print --output-format stream-json` (thiếu → exit 1, stdout rỗng).
_CLAUDE_COMMAND = ["claude", "--print", "--output-format", "stream-json", "--verbose"]


def test_claude_default_command_is_the_frozen_contract() -> None:
    assert AppConfig().agents.claude.command == _CLAUDE_COMMAND


def test_shipped_config_template_claude_command_matches_default() -> None:
    """Template đóng gói và default trong code KHÔNG được lệch nhau."""
    shipped = yaml.safe_load(_SHIPPED_CONFIG.read_text(encoding="utf-8"))
    assert shipped["agents"]["claude"]["command"] == _CLAUDE_COMMAND


def test_claude_command_has_no_drift_between_code_and_template() -> None:
    """Một default chuẩn duy nhất: so trực tiếp code ↔ template, không qua hằng số."""
    shipped = yaml.safe_load(_SHIPPED_CONFIG.read_text(encoding="utf-8"))
    assert shipped["agents"]["claude"]["command"] == AppConfig().agents.claude.command


def test_claude_command_contains_verbose_exactly_once() -> None:
    """Cờ lặp lại là dấu hiệu merge sai; CLI cần đúng một `--verbose`."""
    assert AppConfig().agents.claude.command.count("--verbose") == 1


def test_claude_command_keeps_stream_json_output_format() -> None:
    """Parser P10-009 chỉ đọc được stream-json; đổi format là phá hợp đồng transport."""
    command = AppConfig().agents.claude.command
    assert command[command.index("--output-format") + 1] == "stream-json"


def test_claude_command_stays_one_flat_sequence(tmp_path: Path) -> None:
    """Không đổi shape field: vẫn là 1 list[str] phẳng, ghi đè được từ YAML."""
    assert all(isinstance(part, str) for part in AppConfig().agents.claude.command)
    _write_config(
        tmp_path,
        {
            "agents": {
                "claude": {
                    "command": ["claude", "--print"],
                    "capabilities": ["implement", "test"],
                }
            }
        },
    )
    loaded = ConfigLoader().load(tmp_path)
    assert loaded.agents.claude.command == ["claude", "--print"]
    assert loaded.agents.codex == AppConfig().agents.codex

def test_non_positive_check_timeout_is_rejected(tmp_path: Path) -> None:
    _write_config(tmp_path, {"limits": {"check_timeout_s": 0}})
    with pytest.raises(ValidationError):
        ConfigLoader().load(tmp_path)

def test_check_timeout_can_be_disabled(tmp_path: Path) -> None:
    _write_config(tmp_path, {"limits": {"check_timeout_s": None}})
    assert ConfigLoader().load(tmp_path).limits.check_timeout_s is None
