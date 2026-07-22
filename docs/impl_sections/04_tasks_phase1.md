# Phase 1 — Project Bootstrap · Task Breakdown

> Nguồn: DESIGN §8 P1. Mọi task độc lập, 15–30 phút. `Files` dùng path theo §2. Kỳ vọng test gộp trong Acceptance Criteria.

> **Quy ước hợp đồng file — áp dụng cho MỌI task trong tài liệu này (mọi phase):**
> Trường **`Files`** của mỗi task liệt kê **Required Source Files** — file production bắt buộc (giữ nguyên, không thay đổi). Ngoài ra, mỗi task mặc nhiên được phép tạo **Allowed Supporting Files** *khi và chỉ khi cần để thỏa Acceptance Criteria của chính task đó*, mà **không cần liệt kê riêng** và **không** bị coi là vượt phạm vi:
> - `tests/**` (unit/integration test của task, gồm `__init__.py` để tạo package test)
> - `tests/fixtures/**`
> - `conftest.py`
> - test utilities / helper cho test
> - snapshots
> - file helper tạm thời do task yêu cầu
>
> Tạo các Allowed Supporting Files nêu trên để đáp ứng Acceptance Criteria **không cần** Architecture Note. Quy ước này chỉ làm rõ phạm vi output; **không** thay đổi thứ tự task, dependency, acceptance criteria hay roadmap.

---

### P1-001
**Objective:** Khởi tạo `pyproject.toml` — khai báo deps runtime, deps dev, entry point `agent-loop`, và cấu hình `ruff`/`mypy`/`pytest`.
**Files:** `pyproject.toml`
**Acceptance Criteria:**
- `requires-python = ">=3.11"`; runtime deps: `typer`, `textual`, `pydantic`, `pyyaml`, `anyio`; dev deps: `pytest`, `pytest-asyncio`, `ruff`, `mypy`.
- `[project.scripts]` map `agent-loop` → `agent_loop.cli:main`.
- Có block cấu hình `ruff`, `mypy` (strict cho `src/`), `pytest` (testpaths=`tests`, `asyncio_mode=auto`).
- `pip install -e .` (hoặc `uv pip install -e .`) chạy không lỗi trong `.venv`.
**Dependencies:** —
**Estimated Time:** 20 phút

---

### P1-002
**Objective:** Dựng cây thư mục `src/agent_loop/` + `tests/` theo §2, mọi package có `__init__.py`, `__main__.py` gọi CLI.
**Files:** `src/agent_loop/__init__.py` (có `__version__`), `src/agent_loop/__main__.py`, `src/agent_loop/{domain,core,infra,infra/agents,infra/persistence,presentation,presentation/tui}/__init__.py`, `tests/{__init__.py,unit,integration,fixtures}/`
**Acceptance Criteria:**
- `import agent_loop` thành công; `agent_loop.__version__` khớp version trong `pyproject.toml`.
- `python -m agent_loop` gọi được entry (kể cả khi chỉ in help/version tạm thời).
- `ruff check src` + `mypy src` xanh trên cây rỗng.
**Dependencies:** P1-001
**Estimated Time:** 20 phút

---

### P1-003
**Objective:** CLI skeleton bằng Typer trong `cli.py`: hàm `main()` khởi tạo app + lệnh/callback `--version`.
**Files:** `src/agent_loop/cli.py`
**Acceptance Criteria:**
- `agent-loop --version` in đúng version (đọc từ `agent_loop.__version__`) rồi exit 0.
- `agent-loop --help` liệt kê command; `init` xuất hiện dưới dạng stub (chưa cần logic — sẽ hoàn tất ở P1-008).
- `python -m agent_loop --version` cho kết quả giống hệt.
**Dependencies:** P1-002
**Estimated Time:** 20 phút

---

### P1-004
**Objective:** Định nghĩa `AppConfig` + các model con (Pydantic, self-contained, **không** import `domain`) khớp Phụ lục A: `agents`, `checks`, `limits`, `context`, `workflow_file`, `policy_file`, có default an toàn.
**Files:** `src/agent_loop/core/config.py`
**Acceptance Criteria:**
- Model phủ: `agents.{codex,claude}.{command,capabilities}`; `checks[]` (`name/command/required`); `limits.{max_review_iterations=3,max_check_retries=2,auto_accept_plan=false}`; `context.{rotate_after_events=400,checkpoint_after_events=100}`; `workflow_file="workflow.yaml"`, `policy_file="policy.yaml"`.
- Khởi tạo `AppConfig()` không tham số → dùng toàn bộ default hợp lệ (validate pass).
- `mypy` strict xanh; không import từ `agent_loop.domain`.
**Dependencies:** P1-002
**Estimated Time:** 30 phút

---

### P1-005
**Objective:** `ConfigLoader.load(project_dir)` đọc `.agent-loop/config.yaml`, merge lên default, trả `AppConfig`; thiếu file → dùng default.
**Files:** `src/agent_loop/core/config.py`
**Acceptance Criteria:**
- Round-trip: dump `AppConfig` mặc định ra YAML → `load` lại → object bằng nhau.
- File thiếu key → key đó lấy default; key thừa/không hợp lệ → raise lỗi rõ ràng (không nuốt lặng).
- `.agent-loop/config.yaml` không tồn tại → trả `AppConfig` default (không crash).
- Unit test dùng `tmp_path`.
**Dependencies:** P1-004
**Estimated Time:** 30 phút

---

### P1-006
**Objective:** Thiết lập logging ghi ra `.agent-loop/logs/agent-loop.log` (tạo thư mục nếu thiếu), có format timestamp/level/module; hàm cấu hình gọi được từ CLI.
**Files:** `src/agent_loop/core/logging.py` *(hoặc helper trong `cli.py`)*
**Acceptance Criteria:**
- Gọi `setup_logging(project_dir)` tạo `logs/` + file handler; log ra file, không spam stdout (trừ mức ≥ WARNING nếu muốn).
- Gọi lại lần hai không nhân đôi handler.
- Unit test: emit 1 log → dòng xuất hiện trong file dưới `tmp_path`.
**Dependencies:** P1-002
**Estimated Time:** 20 phút

---

### P1-007
**Objective:** Đóng gói template mặc định để `init` scaffold: `config.yaml`, `workflow.yaml`, `policy.yaml` (+ stub `prompts/*.md` chỉ có header YAML `id/version/role/vars` + body placeholder — nội dung thật ở Phase 5).
**Files:** `src/agent_loop/templates/config.yaml`, `.../templates/workflow.yaml`, `.../templates/policy.yaml`, `.../templates/prompts/{planner,implement,review,fix,resume,handoff,spec_change}.md`
**Acceptance Criteria:**
- `config.yaml` khớp default của `AppConfig` (P1-004); `workflow.yaml` khớp ví dụ §7A.3; `policy.yaml` khớp §7C.2.
- Mỗi `prompts/*.md` có header YAML parse được (`id`, `version`, `role`, `vars`) + body placeholder.
- Template được khai báo là package data trong `pyproject.toml` (đóng gói khi cài).
**Dependencies:** P1-002 *(soft: P1-004 để đồng bộ default)*
**Estimated Time:** 30 phút

---

### P1-008
**Objective:** Hoàn tất lệnh `agent-loop init`: tạo `.agent-loop/` (`config.yaml`, `workflow.yaml`, `policy.yaml`, `logs/`) + scaffold `prompts/` từ template (P1-007); idempotent, không ghi đè khi đã tồn tại (trừ khi `--force`).
**Files:** `src/agent_loop/cli.py`
**Acceptance Criteria:**
- Chạy `init` trong thư mục sạch → tạo đủ scaffold theo §2 runtime storage; `ConfigLoader.load` đọc lại thành công.
- Chạy `init` lần hai (không `--force`) → cảnh báo "đã tồn tại", exit 0, **không** ghi đè file người dùng đã sửa.
- `--force` mới ghi đè.
- Smoke test trên `tmp_path`: sau `init`, tồn tại `.agent-loop/config.yaml` + `.agent-loop/workflow.yaml` + `.agent-loop/policy.yaml` + `prompts/planner.md`.
**Dependencies:** P1-003, P1-005, P1-007
**Estimated Time:** 30 phút

---

### P1-009
**Objective:** `container.py` — composition root rỗng: hàm `build(config, project_dir)` trả về một container object với các slot collaborator/port để **wiring dần ở phase sau** (hiện chưa gắn impl).
**Files:** `src/agent_loop/container.py`
**Acceptance Criteria:**
- `build(...)` chạy không lỗi, trả object có các thuộc tính placeholder (được phép `None`) đại diện cho 3 port + collaborator chính.
- Không import `infra` ở top-level theo kiểu bắt buộc phải có impl (tránh vỡ khi phase sau chưa xong) — chỉ khung.
- `mypy` xanh; có docstring nêu rõ "wiring thật bổ sung từ Phase 2 trở đi".
**Dependencies:** P1-002
**Estimated Time:** 15 phút

---

**Song song hóa nội bộ Phase 1:** sau **P1-002**, có thể chạy song song **P1-003 · P1-004 · P1-006 · P1-007 · P1-009**; **P1-005** nối sau P1-004; **P1-008** là bước hội tụ cuối (cần P1-003 + P1-005 + P1-007).

**Exit Criteria toàn Phase 1:** `agent-loop --version` in version · `init` tạo scaffold đầy đủ · load config round-trip · `ruff` + `mypy` + `pytest` xanh.
