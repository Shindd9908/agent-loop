Dưới đây là thiết kế 11 Phase (Option A — dependency-first). Mỗi phase gồm 5 mục theo yêu cầu; trích nguồn DESIGN để truy vết.

---

## Phase 1 — Project Bootstrap
**Nguồn:** §8 P1

**Objective:** Dựng bộ khung chạy được + nền tảng cross-cutting (config, logging, CLI entry, composition root rỗng). Không có business logic.

**Deliverables:**
- `pyproject.toml`: deps (`typer`, `textual`, `pydantic`, `pyyaml`, `anyio`), dev (`pytest`, `pytest-asyncio`, `ruff`, `mypy`), entry point `agent-loop`, cấu hình `ruff`/`mypy`/`pytest`.
- Layout `src/agent_loop/` + `tests/` theo §2 (mọi package có `__init__.py`, `__main__.py`).
- `cli.py` (Typer app): `--version`, `init`.
- `core/config.py`: `AppConfig` (Pydantic) + `ConfigLoader` + defaults.
- Logging ra `.agent-loop/logs/agent-loop.log`.
- `container.py`: composition root rỗng (khung wiring).
- `agent-loop init`: tạo `.agent-loop/` + `config.yaml` + `workflow.yaml` + `policy.yaml` + copy `prompts/` mẫu + `logs/`.

**Exit Criteria:** `agent-loop --version` in version; `init` tạo scaffold đầy đủ (§2 runtime storage); `ConfigLoader.load` round-trip (đọc lại = ghi); `ruff` + `mypy` xanh.

**Dependency:** _(none — phase gốc)_

---

## Phase 2 — Domain + Contracts
**Nguồn:** §8 P3 (domain) + §8 P2 (ports)

**Objective:** Lớp trong cùng — entity thuần + state machine + 3 port. Đây là nền đóng băng mà mọi phase sau import; không I/O, không async logic (trừ chữ ký Protocol).

**Deliverables:**
- `domain/enums.py`: `State, AgentName, Capability, ReviewVerdict, HealthStatus, ArtifactKind, StepStatus, DecisionStatus, PolicyAction, PolicyEffect, EventType`.
- `domain/errors.py`: `DomainError, IllegalTransition, MaxIterationsExceeded, SpecChangeRequired, PolicyDenied`.
- `domain/models.py`: toàn bộ entity §5 (Task, Plan, Review*, CheckSpec/Result, ContextStatus, Handoff, Artifact, AgentSession, TimelineNode, Instruction, Workflow*, Decision, Policy*, SessionSummary, Session).
- `domain/events.py`: `Event` + payload types + factory (event-sourcing, immutable).
- `domain/state_machine.py`: `TRANSITIONS` (gồm nhánh §7B.3/§7C.4), `can_transition`, `assert_transition`, `is_terminal`.
- `ports.py`: `ProcessRunner`/`ProcessEvent`, `AgentAdapter`/`AgentRequest`/`AgentChunk`, `EventStore`/`StateRepository`, `require()`.

**Exit Criteria:** Test phủ **mọi** transition hợp lệ + reject bất hợp lệ (`IllegalTransition`); DONE/FAILED là terminal; model serialize/deserialize round-trip; `require()` chặn Claude REVIEW / Codex IMPLEMENT; `ports.py` type-check độc lập; `ruff`/`mypy` xanh.

**Dependency:** Phase 1.

---

## Phase 3 — Persistence + Workspace
**Nguồn:** §8 P3 (persistence/workspace/artifacts)

**Objective:** Cổng filesystem duy nhất + persistence event-sourcing (nguồn sự thật) + quản lý artifact có version.

**Deliverables:**
- `core/workspace.py`: `WorkspaceManager` — session dirs, `write_temp`, `artifacts_dir`, `logs_path`, `git_diff`, `git_is_dirty`; `checkpoint_commit` khai báo (roadmap).
- `infra/persistence/jsonl_event_store.py`: `JsonlEventStore` (`append`/`read`/`last_seq`, append-only).
- `infra/persistence/file_state_repo.py`: `FileStateRepository` (`save` atomic temp+rename, `load`, `list_sessions`).
- `core/artifact_manager.py`: `ArtifactManager` (`save`/`load`/`latest`/`list`, đặt tên `<kind>.v<major>.<iter>.<ext>`, mọi I/O qua WorkspaceManager).
- `core/session_service.py`: `SessionService.create` / `load`.

**Exit Criteria:** append→read event đúng thứ tự `seq`; save→load session bằng nhau; snapshot **atomic** (cắt giữa chừng không hỏng file); artifact lưu/nạp đúng version+iteration; **mọi FS I/O đi qua WorkspaceManager** (test bằng `root=tmp_path`).

**Dependency:** Phase 2.

---

## Phase 4 — Process + Agent Adapters
**Nguồn:** §8 P2

**Objective:** Lớp I/O ra agent, chạy offline được (impl 2 trong 3 port: ProcessRunner, AgentAdapter).

**Deliverables:**
- `infra/async_runner.py`: `AsyncProcessRunner` — spawn, stream stdout/stderr song song, `timeout_s`, cancel, `stdin`.
- `infra/agents/base_cli_adapter.py`: build cmd/env/cwd, invoke runner, map dòng → `AgentChunk` (ưu tiên JSON mode, fallback text).
- `infra/agents/codex_adapter.py` (`{plan,split,review}`), `claude_adapter.py` (`{implement,test}`).
- `infra/agents/fake_adapter.py`: scripted từ fixtures (deterministic).
- `tests/fixtures/`: sample output + script cho FakeAdapter.

**Exit Criteria:** Runner test với `echo`/`sleep`/exit≠0; timeout kill process; cancel không để zombie; đọc stdout/stderr song song không deadlock (R3); FakeAdapter phát chunk theo fixture deterministic; capability set đúng cho từng adapter.

**Dependency:** Phase 2 (ports + enums). *Độc lập với Phase 3* → chạy song song được.

---

## Phase 5 — Prompt + Planning
**Nguồn:** §8 P4

**Objective:** Prompt ra file có version + luồng Goal→Plan chạy được với FakeAdapter.

**Deliverables:**
- `prompts/*.md` (header YAML `id/version/role/vars`): `planner, implement, review, fix, resume, handoff, spec_change`; `compact`/`dispute` chừa placeholder.
- `core/prompt_manager.py`: `PromptTemplate` parse header+body, `render(template_id, **vars)`, `version_of`, cache theo version.
- Helper parse `AgentChunk.result` → `Plan` (Pydantic validate).

**Exit Criteria:** render điền biến đúng; đổi wording không đụng `.py`; `prompt_version` ghi được vào event/artifact (audit); Goal→Codex(PLAN, fake)→parse→`Plan` hợp lệ + lưu Spec/Plan artifact.

**Dependency:** Phase 3 (ArtifactManager), Phase 4 (Adapter/FakeAdapter).

---

## Phase 6 — Governance Layer
**Nguồn:** §7A (Workflow Engine) + §7B (Decision Log/Spec Freeze) + §7C (Policy Engine)

**Objective:** Ba trục điều phối làm *prerequisite* cho Orchestrator: quy trình-là-dữ-liệu, spec-freeze, gate side-effect. Đều là hàm/con-trỏ thuần, không tự gọi agent.

**Deliverables:**
- `core/workflow_engine.py`: `WorkflowEngine.load`/`validate_against`/`current`/`advance`/`skip`/`retry`/`pause`/`resume` (đọc `workflow.yaml`).
- `core/decision_log.py`: `DecisionLog.propose`/`accept`/`reject`/`supersede`/`accepted`/`as_prompt_context` (persist `decisions.jsonl`).
- `core/policy_engine.py`: `PolicyEngine.check`/`guard` (đọc `policy.yaml`, fail-safe deny khi không rõ).
- Template mặc định `workflow.yaml` + `policy.yaml` (khớp §7A.3/§7C.2).

**Exit Criteria:** `validate_against` bắt lỗi capability↔agent / step lạ / thứ tự vô lý *khi load*, không giữa phiên; cursor advance/skip/retry/pause/resume đúng; DecisionLog accept→`as_prompt_context` render read-only rules; PolicyEngine deny action tắt cờ (git_commit/push/delete/network) + fail-safe unknown; đổi quy trình = sửa YAML, **không sửa Python**.

**Dependency:** Phase 2 (models), Phase 3 (Workspace cho persist decisions/YAML).

---

## Phase 7 — Orchestration
**Nguồn:** §8 P5 (+ tích hợp §7A.4/§7B.4/§7C.1 runtime)

**Objective:** Trái tim runtime — thực thi step do WorkflowEngine phát, gate qua PolicyEngine, gọi agent/checks, emit event, transition. Headless (không UI).

**Deliverables:**
- `core/event_bus.py`: pub/sub asyncio (Orchestrator publish; EventStore + ViewModel subscribe).
- `core/check_runner.py`: `ShellCheckRunner.run_all` → `CheckResult`.
- `core/review_loop.py`: policy `max_review_iterations`/`max_check_retries` → continue/escalate.
- `core/instruction_queue.py`: `HumanInstructionQueue.enqueue`/`drain`.
- `core/orchestrator.py`: vòng lặp `while not terminal`; drain instruction ở ranh giới bước; enforce `require()`; xử lý `SPEC_CHANGE_REQUIRED` (→WAITING_FOR_USER, không apply) + `POLICY_DENIED`.

**Exit Criteria (fake):** Goal→Plan→Implement→Checks(pass)→Review(approved)→DONE; checks fail retry đúng số lần rồi WAITING_FOR_USER; CHANGES_REQUESTED lặp tới `max`→WAITING_FOR_USER; **không vòng lặp vô hạn** (R4); instruction merge đúng thời điểm; mọi event persist trước hành động (crash-safe); Orchestrator không review/không quyết kỹ thuật.

**Dependency:** Phase 3, Phase 4, Phase 5, Phase 6 (đủ collaborator + governance).

---

## Phase 8 — Context + Resume
**Nguồn:** §8 P6

**Objective:** Sống sót qua crash + xoay session + theo dõi trạng thái agent.

**Deliverables:**
- `core/agent_session.py`: `AgentSessionRegistry.get`/`touch` (usage/phase/health).
- `core/context_manager.py`: `assess` (heuristic event/diff/token), `checkpoint`, `rotate` (window mới + seed handoff), `resume`, `verify` (snapshot vs event log).
- `SessionService.resume`: load snapshot → replay đuôi nếu `last_seq > snapshot.seq`.
- `agent-loop resume <id>` CLI.
- Nội dung `prompts/handoff.md` + `resume.md`.

**Exit Criteria:** rotate tạo window mới + `handoff.md`; kill giữa chừng rồi `resume` phục hồi đúng state từ event log (R5); `verify()` phát hiện snapshot lệch; AgentSession theo dõi usage/health/compact-restart count.

**Dependency:** Phase 7 (event stream đầy đủ để replay/checkpoint).

---

## Phase 9 — Presentation + Timeline
**Nguồn:** §8 P7

**Objective:** Giao diện TUI + replay; UI chỉ đọc ViewModel, zero business logic.

**Deliverables:**
- `core/timeline.py`: `Timeline.append_from_event`/`nodes`/`rebuild` (projection từ event log).
- `presentation/tui/view_model.py`: `ViewModel` + `ViewModelBuilder.apply(event)`.
- `presentation/tui/widgets.py`: `StateBadge, TimelinePanel, ReviewPanel, ContextGauge, GoalInput`.
- `presentation/tui/app.py`: Textual App render ViewModel; đẩy input (goal/approve/continue/abort/inject) về Orchestrator qua message.
- Container wiring đầy đủ + CLI khởi chạy TUI.

**Exit Criteria:** nhập goal trong TUI; ViewModel cập nhật realtime (UI **không** subscribe event thô); prompt approve/continue/abort/inject ở WAITING_FOR_USER; Timeline replay đúng thứ tự từ event log; Orchestrator vẫn test được không cần TUI (R9).

**Dependency:** Phase 7 (EventBus/event), Phase 8 (ContextStatus cho ContextGauge).

---

## Phase 10 — Real Agents
**Nguồn:** §8 P8

**Objective:** Thay FakeAdapter bằng Codex/Claude thật, parse resilient.

**Deliverables:**
- Hoàn thiện parse `CodexAdapter` (JSON mode) + `ClaudeAdapter` (`stream-json`) theo fixtures output thật.
- Wire agent command từ `config.yaml` (Phụ lục A) vào adapter qua container.
- Contract test với fixtures output thật; parse fallback + schema-validate.

**Exit Criteria:** chạy `agent-loop` trong project mẫu ra DONE với agent thật (manual smoke); parse resilient với output nhiễu; sai format → `ERROR` có thông báo rõ, **không kẹt** (R1); coi output agent là untrusted, validate Pydantic (R2).

**Dependency:** Phase 9 (luồng end-to-end + UI để smoke thủ công).

---

## Phase 11 — Polish
**Nguồn:** §8 P9

**Objective:** Sẵn sàng dùng hằng ngày + CI xanh.

**Deliverables:**
- `README.md` (install, `init`, usage, `resume`, config).
- Integration test end-to-end (FakeAdapter) trong CI.
- Xử lý edge: working tree dirty (cảnh báo, R6), config thiếu, agent chưa cài → thông điệp lỗi thân thiện.
- CI (ruff + mypy + pytest) — Actions/Makefile.

**Exit Criteria:** test suite xanh trong CI; cảnh báo khi git dirty; onboarding từ README chạy được ngay; toàn bộ Definition-of-Done MVP đạt.

**Dependency:** Phase 10 (và toàn bộ phase trước).

---

**Chuỗi phụ thuộc rút gọn:** `P1 → P2 → {P3 ∥ P4} → P5 → P6 → P7 → P8 → P9 → P10 → P11`
(P3 và P4 song song hóa được sau P2; P5 cần cả hai; P6 cần P2+P3.)
