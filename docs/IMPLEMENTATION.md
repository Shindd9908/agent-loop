# agent-loop — IMPLEMENTATION.md

> Tài liệu triển khai bám theo `DESIGN.md` (Architecture **1.0-frozen**). Ghép từ các phần đã hoàn thành; không thay đổi kiến trúc, không thêm feature.

## Mục lục

1. Structure Decision — Dependency-first
2. Phase Overview (11 phases)
3. Dependency Graph
4. Task Breakdown — Phase 1 (Project Bootstrap)
5. Task Breakdown — Phase 2 (Domain + Contracts)
6. Task Breakdown — Phase 3 (Persistence + Workspace)
7. Coding Order
8. Testing Strategy
9. Code Review Strategy & Definition of Done


---

# Quyết định Structure của IMPLEMENTATION.md

## Bối cảnh

DESIGN.md `1.0-frozen` chia theo **feature slice** (§8): Bootstrap → Process → Domain+Persistence → Prompt → ReviewLoop → Context → UI → RealAgents → Polish.

Nhưng thứ tự đó có **mâu thuẫn dependency thật**:
- `ports.py` (Phase 2) `import` `AgentName`/`Event`/`Session` từ `domain/` (Phase 3) → Phase 2 không thể *done* trước Phase 3.
- Governance (§7A/7B/7C: Workflow/Decision/Policy Engine) là **prerequisite của Orchestrator** nhưng không nằm trong bất kỳ phase §8 nào.
- Chính coding-order mẫu trong §8 của DESIGN đã đặt `Models → StateMachine → Workspace → Persistence` **trước** `ProcessRunner → AgentAdapter` — tức DESIGN tự mâu thuẫn giữa "phase order" và "coding order".

---

## Option A — Dependency-first

| Tiêu chí | Đánh giá |
|---|---|
| **Ưu** | Không có backward-dependency; mỗi task chỉ phụ thuộc task đã DONE trước nó. `mypy`/`import` xanh sau *mỗi* task, không cần stub tạm. Governance được đặt đúng chỗ (trước Orchestrator). Khớp với §1.2 dependency graph và coding-order §8 của chính DESIGN. |
| **Nhược** | Số phase (11) và thứ tự lệch với §8 → cần **bảng mapping** để truy vết. Người quen DESIGN phải nhìn mapping 1 lần. |
| **Maintainability** | Cao. "Sửa layer trong → test lại layer ngoài" đi đúng chiều mũi tên phụ thuộc. Không có vòng phụ thuộc ẩn để bảo trì. |
| **Song song hóa** | Cao & *an toàn*. Sau khi domain+ports xong (P2), có thể fan-out thật: Persistence ∥ Adapters ∥ Prompt vì chúng chỉ chung phần đã đóng băng. Ranh giới song song = ranh giới đã-có-đủ-dependency. |
| **Codex/Claude workflow** | Tối ưu. Claude nhận task với dependency đã sẵn sàng → code + test ngay, không hỏi lại, không viết mock throwaway. Codex review từng task trên nền compile-được. Đúng mục tiêu "lấy bất kỳ Task ID nào là code được ngay". |

## Option B — Giữ nguyên thứ tự DESIGN.md

| Tiêu chí | Đánh giá |
|---|---|
| **Ưu** | Mapping 1:1 với §8, số phase = 9, quen mắt, dễ đối chiếu. |
| **Nhược** | Phase 2 (Process) phụ thuộc ngược Phase 3 (Domain) → phải tạo stub/`TYPE_CHECKING` tạm rồi gỡ. Governance không có nhà → nhét gượng vào Phase 5 làm phase phình to. Task **không** thật sự độc lập (vi phạm nguyên tắc "mỗi task độc lập" của IMPLEMENTATION.md). |
| **Maintainability** | Thấp hơn. Backward-dependency ẩn là bẫy bảo trì; đổi domain có thể vỡ Process đã "DONE" từ phase trước. |
| **Song song hóa** | Giả tạo. Phase 2∥Phase 3 nghe hợp lý nhưng Phase 2 chờ type của Phase 3 → thực chất tuần tự, dễ tạo merge conflict/half-done. |
| **Codex/Claude workflow** | Kém. Claude bốc task Phase 2 sẽ gặp `import` gãy → phải tự chế stub (nguy cơ lệch spec) hoặc dừng hỏi Orchestrator. Phá vỡ "code ngay không cần hỏi". |

---

## ✅ Quyết định: **Option A — Dependency-first**

**Lý do quyết định:** IMPLEMENTATION.md tồn tại để **thực thi**, không để đọc-đối-chiếu. Tiêu chí tối thượng của nó là *"mỗi Task ID độc lập, code được ngay"* — và điều đó chỉ đúng khi thứ tự phase = thứ tự dependency. Option B đẹp về hình thức nhưng đẻ ra backward-dependency và task giả-độc-lập, đúng thứ IMPLEMENTATION.md phải loại bỏ.

**Điểm mấu chốt:** đây **không phải** thay đổi kiến trúc — không thêm/bớt component, không đảo chiều import, không sửa DESIGN.md. Chỉ **re-sequence** các component đã đóng băng theo chiều phụ thuộc mà §1.2 và coding-order §8 vốn đã ngụ ý. Traceability được bảo toàn 100% qua **bảng mapping Phase → §8/§7A-C**.

**Cấu trúc chốt (11 phase):**

```
P1  Bootstrap         [§8 P1]
P2  Domain + Contracts [§8 P3-domain + P2-ports]   ← domain thuần trước, ports import domain
P3  Persistence + Workspace [§8 P3]
P4  Process + Adapters [§8 P2]
P5  Prompt + Planning  [§8 P4]
P6  Governance         [§7A/7B/7C]                 ← prerequisite của Orchestrator
P7  Orchestration      [§8 P5]
P8  Context + Resume   [§8 P6]
P9  Presentation       [§8 P7]
P10 Real Agents        [§8 P8]
P11 Polish             [§8 P9]
```


---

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


---

Dưới đây là Dependency Graph của 11 Phase (Option A). Không sinh task.

## Legend

| Ký hiệu | Nghĩa |
|---|---|
| `══>` **[SEQ]** | Hard dependency — phase nguồn **bắt buộc DONE** trước (code-level import/contract). |
| `∥` **[PAR]** | Chạy **song song** được (chỉ chung phần đã đóng băng, không đụng nhau). |
| `··>` **[SOFT]** | Phụ thuộc mềm — thứ tự khuyến nghị, **không** khóa code (có thể stub/hoãn). |
| **[OPT]** | **Deferrable** — không nằm trên critical path của *functional core loop*; vẫn thuộc phạm vi MVP nhưng có thể lùi/song song hóa. |

---

## Graph

```mermaid
flowchart TD
    P1[P1 · Bootstrap] ==> P2[P2 · Domain + Contracts]

    P2 ==> P3[P3 · Persistence + Workspace]
    P2 ==> P4[P4 · Process + Adapters]

    P3 ==> P5[P5 · Prompt + Planning]
    P4 ==> P5
    P2 ==> P6[P6 · Governance]
    P3 ==> P6

    P5 ==> P7[P7 · Orchestration ★]
    P6 ==> P7

    P7 ==> P8["P8 · Context + Resume [OPT]"]
    P7 ==> P9["P9 · Presentation [OPT]"]
    P8 -.soft.-> P9

    P7 ==> P10[P10 · Real Agents]
    P4 ==> P10
    P9 -.soft.-> P10

    P10 ==> P11[P11 · Polish]
    P8 -.soft.-> P11
    P9 -.soft.-> P11

    linkStyle default stroke:#888
```

`★ P7 = điểm join (fan-in) và fan-out lớn nhất của toàn hệ.`

---

## 1. Phase nào bắt buộc trước (hard predecessors)

| Phase | Hard prereq **[SEQ]** | Soft prereq **[SOFT]** |
|---|---|---|
| **P1** Bootstrap | — | — |
| **P2** Domain + Contracts | P1 | — |
| **P3** Persistence + Workspace | P2 | — |
| **P4** Process + Adapters | P2 | — |
| **P5** Prompt + Planning | P3, P4 | — |
| **P6** Governance | P2, P3 | — |
| **P7** Orchestration | **P5, P6** (⇒ P3, P4) | — |
| **P8** Context + Resume `[OPT]` | P7 | — |
| **P9** Presentation `[OPT]` | P7 | P8 (ContextGauge cần `ContextStatus`) |
| **P10** Real Agents | P7, P4 | P9 (phần *manual smoke* cần TUI khởi chạy) |
| **P11** Polish `[OPT]` | P10 | P8, P9 (README/CI phủ resume + UI) |

---

## 2. Phase chạy song song **[PAR]**

| Nhóm | Chạy song song | Điều kiện mở khóa | Vì sao an toàn |
|---|---|---|---|
| **PG-1** | **P3 ∥ P4** | sau khi P2 DONE | Cả hai chỉ import domain+ports đã đóng băng; P3 (đĩa/persistence) và P4 (subprocess/adapter) không giao nhau. |
| **PG-2** | **P6 ∥ P5** | sau khi P3 DONE | P6 (Governance) cần P2+P3; P5 (Prompt) cần P3+P4. Khi P3 xong, P6 khởi động ngay trong lúc P4 còn chạy / P5 đang chờ P4 → hai nhánh vuông góc, gặp lại tại P7. |
| **PG-3** | **P8 ∥ P9 ∥ P10ᵖᵃʳˢᵉ** | sau khi P7 DONE | Ba nhánh cùng "treo" trên P7: P8 (resume/context), P9 (view layer), P10 (parser+contract test). Khác vùng code, chỉ đọc event stream / ports. Chỉ hội tụ lại ở *manual smoke* (P9··>P10) và Polish (P11). |

> **Fan-out lớn nhất = ngay sau P7.** Đây là điểm Orchestrator có thể giao 3 agent làm việc đồng thời.

---

## 3. Optional / Deferrable **[OPT]**

Vẫn nằm trong phạm vi MVP đóng băng — nhưng **không khóa** functional core loop, nên có thể lùi lịch hoặc song song hóa với đuôi P10:

| Phase | Vì sao deferrable | Rủi ro khi lùi |
|---|---|---|
| **P8** Context + Resume | Happy-path (P7) xanh mà không cần resume; đây là *resilience* (R5), không phải luồng chính. | Không sống sót crash cho tới khi làm; chấp nhận được trong demo nội bộ. |
| **P9** Presentation | Orchestrator **headless**, test đầy đủ qua Fake/CLI không cần TUI (R9). UI là projection đọc-sẵn. | Chưa "dùng được bằng tay" đến khi xong; smoke thủ công P10 phải chờ. |
| **P11** Polish | Chất lượng/onboarding/CI, không phải chức năng. | Chưa sẵn sàng dùng hằng ngày. |

> Ba phase còn lại — **P1, P2, P3, P4, P5, P6, P7, P10** — là **mandatory core**: thiếu bất kỳ cái nào thì vòng lặp Goal→Plan→Implement→Checks→Review→DONE không chạy được với agent thật.

---

## 4. Critical Path

**Hard critical path (chuỗi phụ thuộc code dài nhất):**

```
P1 ══> P2 ══> P3 ══> P6 ══> P7 ══> P10 ══> P11
   Bootstrap  Domain  Persist  Gov   Orch   Real   Polish
                              (★join)
```

- Điểm quyết định là **fan-in tại P7**: P7 chờ *cả* P5 lẫn P6. Trong hai nhánh feeder:
  - nhánh **P3 → P6** (Governance) và
  - nhánh **max(P3, P4) → P5** (Prompt),

  nhánh **Governance (P3→P6)** dài hơn theo trọng số phạm vi ⇒ **P6 nằm trên critical path, không phải P5.**
- **P8 và P9 KHÔNG trên hard critical path** — chúng nhánh song song khỏi P7 và hội tụ mềm ở P10/P11.

**Delivery path nếu giữ P8/P9 tuần tự theo thứ tự DESIGN §8** (đưa resume+UI vào trước polish):

```
P1 ══> P2 ══> P3 ══> P6 ══> P7 ══> P8 ══> P9 ══> P10 ══> P11
```

---

## 5. Tóm tắt điều phối

- **Nút cổ chai (bottleneck):** `P2` (mọi thứ chờ nó) và `P7` (join của toàn bộ nhánh core + fan-out ra 3 nhánh cuối).
- **Cơ hội song song rõ nhất:** ngay sau **P2** (P3∥P4) và ngay sau **P7** (P8∥P9∥P10).
- **Tuần tự cứng không tránh được:** `P1→P2`, `P7` (chờ P5+P6), `P10→P11`.
- **Để rút ngắn tổng thời gian:** ưu tiên xong **P2 → P3** sớm nhất (mở khóa đồng thời P4, P5, P6), rồi dồn lực vào **P6** (nhánh critical) để P7 không phải chờ.


---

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


---

# Phase 2 — Domain + Contracts · Task Breakdown

> Nguồn: DESIGN §8 P3 (domain) + §8 P2 (ports), §4–§6, §7A/7B/7C. Lớp trong cùng — thuần, không I/O. Mọi task 15–30 phút. **Phase-level dependency: P1.**
>
> *Ghi chú nhất quán:* `Capability` đặt trong `domain/enums.py` (theo §2 folder structure); `ports.py` import lại — đây là chi tiết impl, không đổi kiến trúc (§12.5). `Event` đặt trong `domain/events.py` (theo §2), `Session` trong `models.py`.

---

### P2-001
**Objective:** `domain/enums.py` — toàn bộ `StrEnum` theo §5.
**Files:** `src/agent_loop/domain/enums.py`
**Acceptance Criteria:**
- Định nghĩa đủ: `State, AgentName, Capability, ReviewVerdict, HealthStatus, ArtifactKind, StepStatus, DecisionStatus, PolicyAction, PolicyEffect, EventType` — giá trị string khớp §5 (vd `State.WAITING_FOR_USER="waiting_for_user"`).
- `Capability` gồm `PLAN, SPLIT, REVIEW, IMPLEMENT, TEST`; `EventType` gồm cả nhóm Revision #2 (`STEP_*`, `WORKFLOW_PAUSED`, `DECISION_*`, `SPEC_CHANGE_REQUIRED`, `POLICY_DENIED`).
- Unit test: mỗi enum round-trip `Enum(value).value == value`; `mypy` xanh.
**Dependencies:** P1-002
**Estimated Time:** 25 phút

---

### P2-002
**Objective:** `domain/errors.py` — cây exception domain.
**Files:** `src/agent_loop/domain/errors.py`
**Acceptance Criteria:**
- `DomainError(Exception)` gốc; con: `IllegalTransition`, `MaxIterationsExceeded`, `SpecChangeRequired`, `PolicyDenied`.
- `IllegalTransition` mang `src`/`dst`; `PolicyDenied` mang `action`/`reason`; `SpecChangeRequired` mang `detail`; message người-đọc-được.
- Unit test: `isinstance(IllegalTransition(...), DomainError)` True; các field truy cập được.
**Dependencies:** P1-002
**Estimated Time:** 15 phút

---

### P2-003
**Objective:** `domain/models.py` phần 1 — entity thực thi (§5): `Task, Plan, ReviewComment, Review, CheckSpec, CheckResult, ContextStatus, Handoff`.
**Files:** `src/agent_loop/domain/models.py`
**Acceptance Criteria:**
- Trường + default khớp §5 (vd `Task.done=False`, `Plan.created_by=CODEX`, `ReviewComment.severity: Literal["info","warn","block"]`, `Review.verdict: ReviewVerdict`, `CheckSpec.required=True`).
- Import `AgentName`/`ReviewVerdict` từ `enums`; không import lớp ngoài `domain`.
- Unit test: khởi tạo + serialize/deserialize (`model_validate(model_dump())`) round-trip cho từng model.
**Dependencies:** P2-001
**Estimated Time:** 30 phút

---

### P2-004
**Objective:** `domain/models.py` phần 2 — entity Revision #1 + Governance: `Artifact, AgentSession, TimelineNode, Instruction, WorkflowStep, WorkflowDef, WorkflowState, Decision, PolicyConfig, PolicyDecision`.
**Files:** `src/agent_loop/domain/models.py`
**Acceptance Criteria:**
- Trường khớp §5/§7A.3/§7B.1/§7C.2 (vd `Artifact.ref`+`meta:dict={}`; `AgentSession.health=OK`; `TimelineNode.checks: list[CheckResult]`; `WorkflowStep.on_fail: Literal[...]`; `WorkflowState.cursor=0`+`paused=False`; `Decision.decided_by="user"`; `PolicyConfig` mặc định deny nguy hiểm — `allow_git_commit=False…allow_shell=True`).
- `TimelineNode` tái dùng `CheckResult` từ phần 1 (không định nghĩa lại).
- Unit test: round-trip từng model; `PolicyConfig()` default khớp §7C.2.
**Dependencies:** P2-001, P2-003
**Estimated Time:** 30 phút

---

### P2-005
**Objective:** `domain/models.py` phần 3 — aggregate `Session` + `SessionSummary` (§5).
**Files:** `src/agent_loop/domain/models.py`
**Acceptance Criteria:**
- `Session` gồm đủ trường §5: `state=IDLE`, `window=0`, `plan/reviews/last_checks/artifacts/agent_sessions/pending_instructions`, `workflow_state`, `decisions`, `policy_snapshot`, `review_iteration/check_retries` + `max_*`, `config_snapshot`, timestamps.
- `SessionSummary` (id/goal/state/updated_at…) đủ cho `StateRepository.list_sessions`.
- `Timeline` **không** nằm trong `Session` (projection — §5 ghi chú).
- Unit test: `Session` mặc định hợp lệ; round-trip đầy đủ gồm nested list/dict.
**Dependencies:** P2-004
**Estimated Time:** 30 phút

---

### P2-006
**Objective:** `domain/events.py` — model `Event` (immutable, append-only) + factory tạo event theo `EventType`.
**Files:** `src/agent_loop/domain/events.py`
**Acceptance Criteria:**
- `Event(seq, session_id, type, timestamp, agent=None, payload={})` khớp §5; `model_config` frozen (bất biến).
- Factory/helper dựng event với `type` + `payload` đúng; tài liệu hóa khóa payload kỳ vọng cho từng `EventType` (docstring/const).
- Import `EventType`/`AgentName` từ enums; **không** phụ thuộc `models` (payload là `dict`).
- Unit test: tạo event, `model_dump()` JSON-serializable; sửa field → raise (frozen).
**Dependencies:** P2-001
**Estimated Time:** 25 phút

---

### P2-007
**Objective:** `domain/state_machine.py` — bảng `TRANSITIONS` (gồm nhánh §7B.3 + §7C.4) + `can_transition`, `assert_transition`, `is_terminal`. Guard truyền từ ngoài; không đọc file/thời gian.
**Files:** `src/agent_loop/domain/state_machine.py`
**Acceptance Criteria:**
- Phủ transition §6: `IDLE→PLANNING`; `PLANNING→{IMPLEMENTING,WAITING_FOR_USER,FAILED}`; `IMPLEMENTING→{CHECKING,FAILED}`; `CHECKING→{REVIEWING,IMPLEMENTING,WAITING_FOR_USER}`; `REVIEWING→{DONE,IMPLEMENTING,WAITING_FOR_USER}`; mọi non-terminal `→FAILED`.
- Nhánh bổ sung: `IMPLEMENTING/REVIEWING→WAITING_FOR_USER` (spec_change §7B.3 & policy_denied §7C.4); `WAITING_FOR_USER→{PLANNING,CHECKING,REVIEWING,IMPLEMENTING,FAILED}` (override/resume/accept/reject).
- `assert_transition(src,dst)` raise `IllegalTransition` khi cặp không hợp lệ; `is_terminal(DONE)=is_terminal(FAILED)=True`.
- Unit test: **mọi** cặp hợp lệ pass; sample cặp bất hợp lệ (vd `IDLE→DONE`, `DONE→*`) raise.
**Dependencies:** P2-001, P2-002
**Estimated Time:** 30 phút

---

### P2-008
**Objective:** `ports.py` (phần 1) — port I/O agent/process + `require()`: `ProcessRunner`/`ProcessEvent`, `AgentAdapter`/`AgentRequest`/`AgentChunk`. Không phụ thuộc `models`.
**Files:** `src/agent_loop/ports.py`
**Acceptance Criteria:**
- Khớp §4.1: `ProcessEvent(kind: Literal["stdout","stderr","exit"], line?, exit_code?)`; `ProcessRunner.spawn(...)-> AsyncIterator[ProcessEvent]`; `AgentRequest(role: Capability, prompt, working_dir: Path, context_refs=[])`; `AgentChunk(kind: Literal["delta","status","result","error"], text?, result?)`; `AgentAdapter` có `name`/`capabilities`/`invoke`.
- `require(agent, cap)` raise `DomainError` khi `cap` không thuộc `agent.capabilities` (chặn Claude REVIEW / Codex IMPLEMENT).
- Protocol `@runtime_checkable`; import `Capability`/`AgentName` từ `enums`.
- Unit test: fake object thỏa Protocol qua structural check; `require()` pass/deny đúng.
**Dependencies:** P2-001, P2-002
**Estimated Time:** 30 phút

---

### P2-009
**Objective:** `ports.py` (phần 2) — port persistence: `EventStore` + `StateRepository`.
**Files:** `src/agent_loop/ports.py`
**Acceptance Criteria:**
- Khớp §4.1: `EventStore.{append(event), read(session_id)->AsyncIterator[Event], last_seq(session_id)->int}`; `StateRepository.{save(session), load(session_id)->Session|None, list_sessions()->list[SessionSummary]}`.
- Import `Event` (events), `Session`/`SessionSummary` (models); mọi method `async`.
- `mypy` xanh toàn `ports.py`; Protocol `@runtime_checkable`.
- Unit test: fake in-memory impl thỏa cả hai Protocol (structural).
**Dependencies:** P2-005, P2-006, P2-008
**Estimated Time:** 25 phút

---

**Song song hóa nội bộ Phase 2:**
- Ngay sau P1: **P2-001 ∥ P2-002** (enums và errors độc lập).
- Sau **P2-001**: nhánh models `P2-003 → P2-004 → P2-005` (cùng file `models.py` → tuần tự) chạy song song với **P2-006** (events) và **P2-008** (ports agent/process) và **P2-007** (state_machine, cần thêm P2-002).
- **P2-009** là bước hội tụ (cần P2-005 + P2-006 + P2-008).

**Lưu ý same-file:** P2-003/004/005 sửa chung `models.py`; P2-008/009 sửa chung `ports.py` → thực thi tuần tự theo dependency (hoặc dev nhánh riêng rồi gộp) để tránh conflict.

**Exit Criteria toàn Phase 2:** test phủ mọi transition hợp lệ + reject bất hợp lệ · `require()` chặn đúng boundary · model round-trip · `ports.py` type-check độc lập · `ruff` + `mypy` + `pytest` xanh.


---

# Phase 3 — Persistence + Workspace · Task Breakdown

> Nguồn: DESIGN §8 P3 (persistence/workspace/artifacts), §2 runtime storage, §4.2, §5. **Phase-level dependency: P2.** Mọi FS I/O của core đi qua WorkspaceManager; infra persistence là impl của 2 port (EventStore/StateRepository) và ghi atomic.

---

### P3-001
**Objective:** `WorkspaceManager` (phần 1) — sở hữu layout đĩa `.agent-loop/` + path helper + temp. Cổng path duy nhất cho core.
**Files:** `src/agent_loop/core/workspace.py`
**Acceptance Criteria:**
- Khởi tạo với `root: Path` (=`<project>/.agent-loop`); phơi `session_dir(id)`, `artifacts_dir(id)`, `windows_dir(id, n)`, `logs_path()`, `events_path(id)`, `state_path(id)` (`session.json`), `decisions_path(id)` — khớp cây §2.
- `ensure_session(id)` tạo cấu trúc thư mục (idempotent); `write_temp(name, data)` ghi vào vùng temp và trả `Path`.
- Inject `root=tmp_path` để test; **không** phụ thuộc `domain` (chỉ `pathlib`).
- Unit test: mọi path đúng vị trí tương đối; `ensure_session` gọi hai lần không lỗi.
**Dependencies:** P1-002 *(có thể bắt đầu ngay sau P1, chồng lấn Phase 2)*
**Estimated Time:** 30 phút

---

### P3-002
**Objective:** `WorkspaceManager` (phần 2) — git wrapper + khai báo `checkpoint_commit` (roadmap).
**Files:** `src/agent_loop/core/workspace.py`
**Acceptance Criteria:**
- `git_diff()` trả `git diff` (subprocess, cwd = project root); `git_is_dirty()` → `bool` (dựa `git status --porcelain`).
- `checkpoint_commit(label)` **khai báo** nhưng chưa hiện thực (raise `NotImplementedError` + docstring "roadmap R6") — không code undo bây giờ (§11.2).
- Ngoài repo git / git chưa init → trả giá trị an toàn (diff rỗng, `is_dirty=False`) hoặc lỗi rõ ràng, không crash.
- Unit test: repo tmp có/không thay đổi → `git_is_dirty` đúng; `git_diff` chứa tên file đã sửa.
**Dependencies:** P3-001
**Estimated Time:** 30 phút

---

### P3-003
**Objective:** `JsonlEventStore` — impl port `EventStore` (append-only `events.jsonl`).
**Files:** `src/agent_loop/infra/persistence/jsonl_event_store.py`
**Acceptance Criteria:**
- `append(event)` ghi **một dòng JSON** vào `events_path(session_id)` (tạo file nếu thiếu); không sửa dòng cũ.
- `read(session_id)` là `AsyncIterator[Event]` trả event **đúng thứ tự `seq`**; file thiếu → iterator rỗng.
- `last_seq(session_id)` trả `seq` lớn nhất, `0` nếu chưa có event.
- Thỏa Protocol `EventStore` (structural). Unit test (`pytest-asyncio`, `tmp_path`): append N event → read ra đúng N theo thứ tự; `last_seq` khớp.
**Dependencies:** P2-006, P3-001
**Estimated Time:** 30 phút

---

### P3-004
**Objective:** `FileStateRepository` — impl port `StateRepository`, ghi snapshot **atomic** (temp + rename).
**Files:** `src/agent_loop/infra/persistence/file_state_repo.py`
**Acceptance Criteria:**
- `save(session)` ghi ra temp rồi `os.replace` → `session.json` (§4.1 "atomic write"); cắt giữa chừng không để file hỏng.
- `load(session_id)` trả `Session` (validate Pydantic) hoặc `None` nếu thiếu.
- `list_sessions()` quét `sessions/*/session.json` → `list[SessionSummary]`.
- Unit test: save→load bằng nhau; mô phỏng ghi dở (ghi temp, không rename) → `session.json` cũ còn nguyên; `list_sessions` đếm đúng.
**Dependencies:** P2-005, P3-001
**Estimated Time:** 30 phút

---

### P3-005
**Objective:** `ArtifactManager` — CRUD artifact có version/iteration/metadata; đặt tên `<kind>.v<major>.<iter>.<ext>`; mọi I/O qua WorkspaceManager.
**Files:** `src/agent_loop/core/artifact_manager.py`
**Acceptance Criteria:**
- `save(kind, content, *, iteration, meta)` ghi file vào `artifacts_dir` với tên theo quy ước (vd `review.v1.2.json`), trả `Artifact` (ref + metadata + `created_at`).
- `load(ref)` nạp lại; `latest(kind)` trả bản mới nhất; `list(kind=None)` liệt kê.
- **Không** tự `open()` — dùng path từ WorkspaceManager; `meta` lưu kèm (prompt_version/checksum…).
- Unit test (`tmp_path`): save nhiều iteration cùng kind → `latest` đúng bản cao nhất; `load(ref)` khớp nội dung; tên file đúng format.
**Dependencies:** P2-004, P3-001
**Estimated Time:** 30 phút

---

### P3-006
**Objective:** `SessionService` — `create` / `load` (điều phối persistence). *`resume` thuộc Phase 8.*
**Files:** `src/agent_loop/core/session_service.py`
**Acceptance Criteria:**
- `create(goal, project_dir, config)` dựng `Session` mới (id sinh ổn định, `state=IDLE`, `workflow_state` khởi tạo, `config_snapshot`/`policy_snapshot` gắn) + `ensure_session` + `StateRepository.save`.
- `load(session_id)` trả `Session` qua `StateRepository.load`; không có → lỗi rõ ràng.
- Phụ thuộc **port** `StateRepository` (inject), không phụ thuộc impl cụ thể; dùng WorkspaceManager cho thư mục.
- Unit test: `create` → file `session.json` tồn tại + `load` trả session bằng nhau; id duy nhất giữa 2 lần create.
**Dependencies:** P2-005, P3-001, P3-004
**Estimated Time:** 25 phút

---

**Song song hóa nội bộ Phase 3:**
- **P3-001** có thể khởi động ngay sau P1 (không cần P2) → chồng lấn Phase 2.
- Sau **P3-001** (và các model P2 tương ứng): **P3-003 ∥ P3-004 ∥ P3-005** độc lập (khác file: event store / state repo / artifact manager).
- **P3-002** nối sau P3-001 (cùng file `workspace.py`). **P3-006** hội tụ cuối (cần P3-004).

**Exit Criteria toàn Phase 3:** append→read event đúng thứ tự `seq` · save→load session bằng nhau · snapshot atomic (cắt giữa chừng không hỏng) · artifact đúng version+iteration · mọi FS I/O của core qua WorkspaceManager · `ruff` + `mypy` + `pytest` xanh.


---

# Coding Order (thứ tự triển khai tối ưu)

Thứ tự dưới đây là **luồng viết code thực tế** — bám chiều phụ thuộc *từ trong ra ngoài* (domain → core → infra → presentation), fake trước real, headless trước UI. Ký hiệu: `∥` = nhánh song song hóa được; 🔧 = *seam đã chừa sẵn, dễ mở rộng sau*; 🔒 = *khó đổi về sau, phải làm đúng ngay*.

```
── Nền tảng (cross-cutting) ─────────────────────────────
 1. pyproject + layout + tooling            (P1-001, P1-002)
 2. CLI --version skeleton                   (P1-003)
 3. AppConfig + ConfigLoader                 (P1-004, P1-005)   🔧
 4. Logging                                  (P1-006)
 5. Default templates + `init`               (P1-007, P1-008)
 6. container.py (rỗng)                       (P1-009)

── Domain (innermost, không phụ thuộc ai) ───────────────
 7. enums                                     (P2-001)          🔒
 8. errors                                    (P2-002)
 9. models: execution → rev#1/gov → Session   (P2-003→004→005)
10. events (Event immutable + factory)        (P2-006)          🔒
11. state_machine (TRANSITIONS)               (P2-007)          🔒
12. ports.py: agent/process → persistence     (P2-008→009)      🔒 (số lượng port)

── Persistence + Workspace ──────────────────────────────
13. WorkspaceManager: layout → git            (P3-001→002)      🔧 (checkpoint_commit)
      ↑ P3-001 khởi động sớm, chồng lấn Phase 2
14.  JsonlEventStore   ∥  FileStateRepository ∥ ArtifactManager   (P3-003 ∥ 004 ∥ 005)
15. SessionService create/load                (P3-006)

── Process + Agent Adapters ─────────────────────────────
16. AsyncProcessRunner                        (P4)              🔧 (→ PtyRunner)
17. base_cli_adapter                          (P4)              🔧 (parse/JSON mode)
18. FakeAdapter  ← LÀM TRƯỚC codex/claude      (P4)
19. CodexAdapter ∥ ClaudeAdapter (khung)       (P4)

── Prompt + Planning ────────────────────────────────────
20. prompts/*.md + PromptManager              (P5)              🔧 (wording/version)
21. Plan parser + luồng Goal→Plan (fake)      (P5)

── Governance (prerequisite của Orchestrator) ───────────
22. WorkflowEngine (load/validate/cursor)     (P6)              🔧 (linear→DAG)
23. DecisionLog                               (P6)
24. PolicyEngine                              (P6)              🔧 (flags→rules)

── Orchestration (điểm hội tụ ★) ────────────────────────
25. EventBus                                  (P7)
26. ShellCheckRunner ∥ ReviewLoop ∥ InstructionQueue (P7)
27. Orchestrator (vòng lặp + guard + drain)   (P7)              🔧 (execute→gather)

── Context + Resume ─────────────────────────────────────
28. AgentSessionRegistry                      (P8)
29. ContextManager (assess/checkpoint/rotate/verify) (P8)       🔧 (heuristic→PTY signal)
30. SessionService.resume + `resume` CLI      (P8)

── Presentation (projection, headless-first) ────────────
31. Timeline                                  (P9)              🔧 (+Metrics/Graph)
32. ViewModel + ViewModelBuilder              (P9)              🔧 (+Web UI subscriber)
33. widgets → app + wiring container đầy đủ    (P9)

── Real Agents → Polish ─────────────────────────────────
34. Codex/Claude real parse + config wiring + contract test (P10)  🔧
35. README + integration(fake) + edge + CI    (P11)
```

---

## Vì sao thứ tự này

1. **Nền tảng trước tất cả (1–6):** không có `pyproject`/layout/config/logging thì không module nào import/test/chạy được. `init` phải xong sớm vì mọi test tích hợp cần scaffold `.agent-loop/`.
2. **Domain trước mọi thứ (7–12):** đây là lớp trong cùng, *bị* mọi lớp khác import. Đặc biệt `ports.py` **import** `enums`/`models`/`events` → domain bắt buộc trước ports. Đây chính là chỗ thứ tự DESIGN §8 (Process trước Domain) sai chiều, ta đã đảo lại.
3. **WorkspaceManager chèn sớm (13):** chỉ phụ thuộc P1 → có thể viết song song với Phase 2. Làm trước vì ArtifactManager/SessionService/ContextManager đều đi qua nó (cổng FS duy nhất) → dựng cổng trước khi có người dùng cổng.
4. **Persistence fan-out (14):** EventStore/StateRepo/ArtifactManager độc lập (khác file, cùng chỉ cần WS + domain) → nhánh song song rõ nhất của Phase 3.
5. **FakeAdapter trước Codex/Claude (18):** đây là *xương sống test* (R2, §11.1). Có Fake trước thì toàn bộ Prompt/Governance/Orchestrator/UI test được offline, deterministic, không chờ agent thật.
6. **Governance trước Orchestrator (22–24):** Orchestrator = "chạy step *ra sao*"; nó hỏi `WorkflowEngine.current()` rồi `PolicyEngine.guard()` trước mỗi side-effect. Không dựng được vòng lặp nếu hai cái này chưa có.
7. **Orchestrator là linchpin (27):** mọi collaborator (EventBus, CheckRunner, ReviewLoop, InstructionQueue, WorkflowEngine, PolicyEngine, DecisionLog, PromptManager, adapters) đều hội tụ ở đây → phải sau tất cả.
8. **Context/Resume sau Orchestrator (28–30):** `verify()`/`resume()` cần *event stream đầy đủ* mà chỉ Orchestrator mới phát ra.
9. **UI cuối cùng, headless-first (31–33):** Orchestrator thuần event, test không cần TUI (R9). UI chỉ là projection đọc ViewModel → làm sau cùng, rủi ro Textual+asyncio không chặn lõi.
10. **Real agents áp chót (34):** giữ logic deterministic với Fake tới phút cuối; chỉ swap sang parse thật khi mọi luồng đã xanh → cô lập rủi ro R1 vào một bước.
11. **Polish cuối (35).**

---

## Chỗ dễ refactor sau (đã chừa sẵn — 🔧)

| # | Seam | Bây giờ (tối thiểu) | Mở rộng sau — **không đụng kiến trúc** | Rủi ro |
|---|---|---|---|---|
| 3 | `ConfigLoader` | Đọc `config.yaml` trực tiếp qua `pathlib` (bootstrap) | Route qua WorkspaceManager nếu cần thống nhất | Thấp |
| 13 | `WorkspaceManager.checkpoint_commit` | Khai báo, `NotImplementedError` | Git snapshot/undo (R6) — chữ ký đã có | Thấp |
| 16 | `ProcessRunner` | `AsyncProcessRunner` one-shot | Thêm `PtyProcessRunner` (§10) — chỉ thêm 1 impl port | Thấp |
| 17 | `base_cli_adapter` parse | JSON mode + fallback text | Hardening parse output nhiễu (R1) — cô lập trong adapter | **Trung bình** |
| 20 | `prompts/*.md` + `compact.md`/`dispute.md` | Placeholder | Điền khi bật auto-compact/dispute; đổi wording không đụng `.py` | Thấp |
| 22 | `WorkflowDef.steps` | Tuyến tính | DAG (§5 ghi chú "DAG là roadmap") — mở rộng model + engine | **Trung bình** |
| 24 | `PolicyEngine.check` | Cờ boolean tĩnh | dangerous-cmd / path-allowlist / MCP / network; `context` param đã mở (§7C.3) → **không đổi call-site** | Thấp |
| 27 | Orchestrator `execute(action)` | Tuần tự từng task | `asyncio.gather` cho song song task (§11.3) — đổi trong loop | **Trung bình** |
| 29 | `ContextManager.assess` | Heuristic (event/diff/token) | Signal context thật từ PTY (§11.3) — swap nội bộ | Thấp |
| 31–32 | `Timeline` / `ViewModelBuilder` | Projection cho TUI | Metrics · Conversation Graph · Web UI = thêm subscriber/projection trên event log (§10) | Thấp |

> Nguyên tắc chung của các seam này: chúng là *projection trên event log* hoặc *impl sau một port/`context` mở* → thêm mới = thêm subscriber/adapter/rule, **không sửa call-site lõi**.

---

## Chỗ KHÓ đổi — làm đúng ngay (🔒, freeze)

- **`enums` + `events` (10):** một khi `events.jsonl` đã ghi, đổi tên `EventType`/schema payload/quy tắc `seq` sẽ phá resume & replay của mọi session cũ. Event là **nguồn sự thật bất biến** → chốt kỹ format ngay lần đầu.
- **`state_machine` (11):** là "hiến pháp" workflow; thêm/bớt transition phải sửa bảng + test có kiểm soát (§12.3), không tùy tiện.
- **Số lượng & danh tính 3 port trong `ports.py` (12):** freeze cứng (§12.2). Không "tiện tay" tạo interface cho collaborator concrete.
- **Chiều phụ thuộc giữa lớp:** domain→core→infra, UI chỉ đọc ViewModel. Đảo chiều import là đổi kiến trúc, cấm trong MVP.

Đầu tư review kỹ nhất vào #10, #11, #12 — sai ở đây tốn nhất; các 🔧 còn lại có thể "đủ tốt" trước, tinh chỉnh sau mà không đau.


---

# Testing Strategy — thiết kế theo layer

> Không viết test/code — chỉ thiết kế: mỗi layer test *cái gì*, *kiểu gì*, *bằng double nào*, *không test gì*, và neo vào rủi ro R1–R12. Cấu trúc thư mục theo §2: `tests/unit/{domain,core,infra}` · `tests/integration` · `tests/fixtures`.

## 0. Nguyên tắc nền

| # | Nguyên tắc | Hệ quả cho test |
|---|---|---|
| N1 | **Event log là nguồn sự thật** | Ưu tiên assert trên *chuỗi event phát ra* + *object trả về*, không assert state nội bộ private. |
| N2 | **Deterministic tuyệt đối** (R2) | Không LLM thật, không network, không random, không wall-clock trong assertion. |
| N3 | **FakeAdapter là công dân hạng nhất** (§11.1) | Toàn bộ core/integration chạy offline qua Fake; Fake phải *trung thành* với format thật → ràng bằng contract suite (mục 2). |
| N4 | **Test pyramid** | Nhiều unit domain/core (nhanh, offline) → ít integration infra → tối thiểu snapshot UI → vài e2e fake. |
| N5 | **Static = một phần của test gate** | `ruff` + `mypy --strict` chạy cùng `pytest` sau mỗi task (đồng bộ §10 Review Strategy). |

**Clock seam (điều kiện tiên quyết cho N2):** model mang `created_at`/`timestamp: datetime`. Để deterministic, **inject một `now`-provider** vào các component đóng dấu thời gian (hoặc monkeypatch ở test). Đây là chi tiết impl (DI một callable), không đổi kiến trúc — nhưng phải quyết sớm vì nó chạm nhiều component.

---

## 1. Test doubles & fixtures (catalog dùng chung)

| Double | Dùng cho | Ghi chú |
|---|---|---|
| **FakeAdapter** (scripted `AgentChunk`) | Core + Integration | Kịch bản nạp từ `fixtures/`; deterministic. |
| **Fake ProcessRunner** (scripted `ProcessEvent`) | Test parse của base/Codex/Claude adapter | Cho phép test adapter **không** cần subprocess/agent thật. |
| **In-memory EventStore / StateRepository** | Core (Orchestrator, SessionService…) | Tránh đĩa; phải pass *cùng* contract suite với impl thật. |
| **`tmp_path` (đĩa thật)** | Infra persistence, WorkspaceManager, ArtifactManager | Test I/O + atomic thật, cô lập trong thư mục tạm. |
| **`fixtures/`** | mọi layer | Sample output agent (plan/review/impl, JSON + text nhiễu), `config.yaml`, `workflow.yaml`, `policy.yaml` mẫu. |
| **Injected `now`-provider** | mọi component đóng dấu thời gian | Thời gian cố định → event/artifact so sánh được. |

---

## 2. Contract suites (chống fake trôi khỏi real)

Một bộ test **tham số hóa** cho mỗi *port*, chạy lại trên **mọi** impl:

- `AgentAdapter` → chạy trên FakeAdapter **và** Codex/ClaudeAdapter (qua Fake ProcessRunner + fixtures). Đảm bảo Fake hành xử giống real (giải quyết trade-off "bảo trì fixtures song song" §11.1).
- `EventStore` → JsonlEventStore **và** in-memory fake (cùng nghiệm: append→read đúng seq, `last_seq`).
- `StateRepository` → FileStateRepository **và** in-memory fake.

Cộng: `require()` — Claude không `REVIEW`, Codex không `IMPLEMENT` (R7).

---

## 3. Domain layer → **Unit test thuần** (`tests/unit/domain`)

| Target | Test cái gì | Kiểu |
|---|---|---|
| `state_machine` 🔒 | **Ma trận đầy đủ**: mọi cặp hợp lệ (§6 + §7B.3 + §7C.4) pass; cặp bất hợp lệ (vd `IDLE→DONE`, `DONE→*`) raise `IllegalTransition`; `is_terminal`. Guard được truyền *từ ngoài* → chỉ test bảng, không test guard ở đây. | Unit, exhaustive |
| `models` | Round-trip `model_validate(model_dump())` từng model; default khớp §5 (vd `PolicyConfig` deny nguy hiểm); ràng buộc `Literal`/enum. | Unit |
| `events` | `Event` frozen (sửa → raise); payload key đúng theo `EventType`; JSON-serializable. | Unit |
| `enums` | Giá trị string ổn định (đổi = phá event cũ). | Unit |
| `errors` | Cây kế thừa + field mang theo (`IllegalTransition.src/dst`, `PolicyDenied.reason`). | Unit |

**Không test:** I/O, async, thời gian. **Coverage mục tiêu:** ~100% `state_machine`/`enums`/`events` (rẻ nhất, giá trị cao nhất — đây là lớp 🔒 freeze).

---

## 4. Core layer → **Unit test + Fake** (`tests/unit/core`)

Đây là trọng tâm. Assert trên **event phát ra** + object trả về (N1). Mọi I/O qua fake/`tmp_path`.

| Target | Kịch bản chính | Neo rủi ro |
|---|---|---|
| **Orchestrator** (crown jewel) | Happy path Goal→Plan→Implement→Checks(pass)→Review(approved)→**DONE**; checks fail → retry đúng `max_check_retries` → `WAITING_FOR_USER`; `CHANGES_REQUESTED` lặp tới `max_review_iterations` → `WAITING_FOR_USER`; **không vòng lặp vô hạn**; `SPEC_CHANGE_REQUIRED` → `WAITING_FOR_USER`, **không apply diff**; `POLICY_DENIED` → không thực thi action; instruction drain đúng ranh giới bước; **persist-before-act** (event ghi trước hành động). | R4, R7, §7B, §7C, R5 |
| **WorkflowEngine** | `validate` bắt lỗi *khi load* (capability↔agent, step lạ, thứ tự vô lý); cursor `advance/skip/retry/pause/resume`; resume từ `WorkflowState`. | — |
| **DecisionLog** | `propose/accept/reject/supersede`; `as_prompt_context` render read-only rules; `is_frozen(topic)`. | §7B |
| **PolicyEngine** | `check` từng `PolicyAction` theo cờ; **fail-safe deny khi không rõ**; `guard` raise `PolicyDenied`. | §7C |
| **ReviewLoop** | Đếm iteration/retry; ngưỡng → continue/escalate (policy thuần, unit rẻ). | R4 |
| **ContextManager** | `assess` heuristic theo ngưỡng (event/diff/token); `checkpoint`→`Handoff`; `rotate`→window mới + seed handoff; **`verify` phát hiện snapshot lệch event log**; `resume`. | R8, R5 |
| **PromptManager** | Parse header YAML; `render` điền biến đúng; `version_of`; cache theo version; đổi wording không đụng `.py`. | R11 |
| **ArtifactManager** | Tên `<kind>.v<major>.<iter>`; `latest`/`list`; round-trip qua `tmp_path`. | R12 |
| **WorkspaceManager** | Layout path đúng §2; `git_is_dirty`/`git_diff` trên repo tmp; atomic temp. | R12 |
| **Timeline** | `rebuild(events)` → node đúng thứ tự (projection deterministic); không tự chạy gì. | — |
| **EventBus** | Pub/sub giao đúng nhiều subscriber, đúng thứ tự. | — |
| **SessionService** | `create`/`load` round-trip (resume ở Phase 8). | — |
| **ConfigLoader** | Round-trip; default; key sai → lỗi rõ. | — |

**Không test ở đây:** subprocess thật, agent thật, render TUI.

---

## 5. Infra layer → **Integration + parsing-với-fixture** (`tests/unit/infra` + `tests/integration`)

| Target | Test cái gì | Kiểu | Neo |
|---|---|---|---|
| **AsyncProcessRunner** | `echo`/`sleep`/`exit≠0`; **timeout kill**; **cancel không zombie**; đọc stdout/stderr song song **không deadlock**; feed `stdin`. Dùng lệnh vô hại (echo/python -c/sleep). | Integration (subprocess thật, `pytest-asyncio`) | R3 |
| **base/Codex/Claude adapter** | Parse fixtures output thật (JSON mode) → `AgentChunk`/`Plan`/`Review`; **output nhiễu/sai format → error chunk rõ ràng, không treo**; feed qua **Fake ProcessRunner** (deterministic, không cần binary). | Unit (fixture-driven) + contract suite | R1 |
| **JsonlEventStore** | append→read đúng seq; `last_seq`; append-only. | Integration (`tmp_path`) + contract | R5 |
| **FileStateRepository** | save→load bằng nhau; **mô phỏng crash giữa temp-write và rename → file cũ nguyên vẹn**; `list_sessions`. | Integration (`tmp_path`) + contract | R5 |

**Ranh giới quan trọng:** gọi **binary Codex/Claude thật KHÔNG chạy trong CI** (phi-tất-định, cần cài đặt) → chỉ **manual smoke** (Phase 10). CI test infra dùng fixtures + Fake ProcessRunner.

---

## 6. Presentation layer → **Snapshot + Smoke** (`tests/unit` / `tests/integration`)

| Target | Test cái gì | Kiểu |
|---|---|---|
| **ViewModelBuilder** | Fold chuỗi event → assert từng field ViewModel (phase/agent/progress/issues/checks/context/iteration/timeline). **Test được thuần, không cần Textual** — giá trị cao, rẻ. | Unit |
| **TUI app / widgets** | Drive input (goal/approve/continue/abort/inject) → assert state render + message gửi về Orchestrator; regression layout. | Snapshot / Pilot headless |
| **CLI** | `--version`; `init` (tmp → scaffold đủ §2); `resume <id>` gọi đúng đường. | Smoke (Typer `CliRunner`) |

**Không test:** business logic trong UI (đã test ở core — R9 nói UI chỉ render). UI test chỉ kiểm *render + routing input*.

> **Quyết định công cụ cần chốt:** snapshot TUI cần thêm dev-dep `pytest-textual-snapshot` (**ngoài** danh sách dev-dep đã freeze: pytest/pytest-asyncio/ruff/mypy). Phương án không thêm dep: dùng **Textual Pilot** (đã có trong `textual`) để assert headless. Đề xuất: Pilot cho hành vi + snapshot (nếu chấp nhận thêm dep) cho layout.

---

## 7. Integration layer → **End-to-end với Fake** (`tests/integration`, chạy trong CI)

- **Full run:** `init` project tmp → submit goal → FakeAdapter scripted → chạy tới `DONE`; assert state cuối + **event log** + artifact đã ghi + `Timeline.rebuild` dựng lại được.
- **Resume:** chạy dở → mô phỏng kill → `resume` từ event log → **đúng state** (R5); `verify` khớp.
- **Escalation:** checks-exhausted và review-exhausted → `WAITING_FOR_USER` (R4).
- **Guardrail:** action bị `POLICY_DENIED` → dừng đúng, không side-effect (§7C).

Đây là "integration test (fake) trong CI" của Phase 11 — cổng xanh trước khi coi MVP xong.

---

## 8. Risk → Test coverage (truy vết)

| Rủi ro | Test bảo chứng |
|---|---|
| R1 parse vỡ | §5 parsing-fixture + malformed→error |
| R2 phi-tất-định | N2 + FakeAdapter + clock inject (toàn bộ) |
| R3 subprocess treo | §5 runner timeout/cancel/song-song |
| R4 vòng lặp vô hạn | §4 Orchestrator bounded-iteration + §7 escalation |
| R5 crash/state hỏng | §5 atomic write + §7 resume/verify |
| R6 sửa nhầm file | §6 CLI edge "git dirty warning" (Phase 11) |
| R7 vi phạm capability | §2 contract `require()` + §4 Orchestrator boundary |
| R8 ước lượng context thô | §4 ContextManager `assess` theo ngưỡng |
| R9 TUI phức tạp | Orchestrator test headless (không dep UI) |
| R11 prompt trôi | §4 PromptManager assert `prompt_version` ghi vào event/artifact |
| R12 FS race | §4 mọi I/O qua WS + atomic write test |

---

## 9. Coverage & gate (tổng)

| Layer | Kiểu chủ đạo | Coverage kỳ vọng |
|---|---|---|
| Domain | Unit thuần | **~100%** (state_machine/events/enums freeze) |
| Ports | Contract + conformance | 100% nhánh `require()` |
| Core | Unit + Fake | **~90%** (Orchestrator + governance kỹ nhất) |
| Infra | Integration + fixture | Cao cho parse/persistence; runner phủ timeout/cancel |
| Presentation | Snapshot/Pilot + Smoke | ViewModelBuilder cao; TUI/CLI mức smoke |
| Integration | E2E Fake trong CI | Phủ happy + escalation + resume |

**Gate mỗi task:** `ruff` + `mypy --strict` + `pytest` (unit liên quan) xanh. **Gate mỗi phase:** thêm integration fake + đối chiếu Exit Criteria của phase.


---

# Code Review Strategy

> **Nguyên tắc gốc (dogfood):** quy trình build agent-loop *tái sử dụng chính triết lý của sản phẩm* — Orchestrator điều phối, Codex chỉ review, Claude chỉ implement. Vòng review khi phát triển = phóng chiếu của state machine sản phẩm: `IMPLEMENT → CHECKS → REVIEW → (fix|done)`. Ba vai **không vượt quyền** — enforce bằng capability, không phải lời hứa.

## 1. Hai tầng review gate

| Gate | Khi nào | Nội dung | Ai | Tính chất |
|---|---|---|---|---|
| **Task gate — Checks** | Sau mỗi task, trước khi review | `ruff` · `mypy --strict` · `pytest` (unit liên quan) · đối chiếu **Acceptance Criteria** của task | Automated (Orchestrator chạy) + Claude self-check | Deterministic, exit-code |
| **Task gate — Review** | Sau khi Checks xanh | Codex đọc `git diff` → verdict `APPROVED` / `CHANGES_REQUESTED` + comment `file:line` | **Codex** | Định tính |
| **Phase gate** | Sau mỗi phase | Full test suite CI · **Architecture Check** · Manual Smoke (nếu có runtime surface) · **Exit Criteria** của phase | Codex review + Orchestrator gom · user smoke | Tổng hợp |

**Vòng lặp task (bounded):** `Claude implement → Checks → Codex review → [CHANGES_REQUESTED → Claude fix ↺] → APPROVED → DONE`. Lặp tối đa `max_review_iterations` → nếu chưa xong: escalate **user** (không tự nới). Đúng như R4 của sản phẩm.

---

## 2. Codex chịu trách nhiệm — *Reviewer / Planner / Splitter* `{plan, split, review}`

| Làm | Không làm |
|---|---|
| **Plan**: cụ thể hóa task trong ranh giới DESIGN (không đổi kiến trúc) | ❌ Sửa/viết code |
| **Split**: chia phase → task 15–30′ độc lập, có Acceptance + Dependency | ❌ Đổi Goal/Spec/Decision |
| **Review** diff mỗi task theo checklist dưới | ❌ Tự accept quyết định (chỉ user accept) |
| **Refactor suggestion**: *đề xuất*, kèm lý do | ❌ Tự apply refactor |
| Verdict `APPROVED`/`CHANGES_REQUESTED` + comment actionable | ❌ Implement thay Claude |

**Checklist review của Codex (bắt buộc mỗi diff):**
1. **Architecture Check (freeze §12.3):** không thêm component/port mới; không đảo chiều import (domain↛core↛infra); domain **không** I/O/async; mọi FS core qua WorkspaceManager; UI chỉ đọc ViewModel; `EventType`/schema event **không** đổi tùy tiện; capability boundary còn nguyên.
2. **Correctness:** khớp Acceptance Criteria; edge case; error rõ ràng (không nuốt lặng).
3. **Test adequacy:** có unit test phủ Acceptance; deterministic; dùng Fake/`tmp_path`, không gọi agent/network thật.
4. **Simplicity (§11.2):** không gold-plating, không abstraction non (chỉ tạo Protocol khi ≥2 impl); YAGNI; đặt tên/nhất quán style xung quanh.

> Nếu Codex tin DESIGN sai *về bản chất* → **raise `SPEC_CHANGE_REQUIRED`** cho user (§12.5), **không** tự refactor kiến trúc.

---

## 3. Claude chịu trách nhiệm — *Implementer / Test Writer* `{implement, test}`

| Làm | Không làm |
|---|---|
| **Implement** task theo Acceptance + chữ ký DESIGN | ❌ Đổi Goal/Spec/**Decision đã freeze** |
| **Unit test** cho task (TDD RED→GREEN nếu phù hợp) | ❌ Review code mình như phán quyết cuối |
| **Bug fix** từ comment review / check fail | ❌ Thêm component/port/đổi kiến trúc |
| **Self-check** Task gate (ruff/mypy/pytest) *trước* khi giao review | ❌ Vượt scope task (không "tiện tay" làm task khác) |
| Phản hồi `CHANGES_REQUESTED`: sửa, hoặc **dispute có lý lẽ** (roadmap `dispute.md`) | ❌ Chạm ngoài `Files` khai báo của task |

> Nếu Claude thấy phải đổi thứ đã khóa (Decision/Spec) → **raise `SPEC_CHANGE_REQUIRED`**, dừng, chờ user. Không tự sửa (§7B).

---

## 4. Orchestrator chịu trách nhiệm — *điều phối thuần, headless*

| Làm | Không làm |
|---|---|
| **Scheduling**: chọn task kế theo Dependency Graph/`workflow.yaml`; giao đúng agent theo capability; song song hóa chỗ an toàn | ❌ **Review code** |
| **State**: giữ trạng thái, transition hợp lệ, persist event trước khi hành động | ❌ **Quyết định kỹ thuật** |
| **Workflow**: chạy vòng plan→implement→checks→review→fix | ❌ Sửa/đánh giá chất lượng code |
| **Checks**: chạy gate deterministic giữa implement và review | ❌ Accept/đổi Decision |
| **Resume / Context / Timeline**: phục hồi từ event log; checkpoint/rotate/handoff; ghi mỗi bước replayable | — |
| **Policy gate**: `check()` trước mọi side-effect; deny → `WAITING_FOR_USER` | — |
| **Enforce boundary**: từ chối nếu ai đó giao Claude `REVIEW` hoặc Codex `IMPLEMENT` (`require()`) | — |

Orchestrator là **trọng tài vô tri về kỹ thuật**: nó biết *chạy bước nào, giao ai, ghi gì* — không biết *code đúng hay sai* (đó là Codex) và không *sinh code* (đó là Claude).

---

## 5. Enforcement & escalation (chống vượt quyền)

| Tình huống | Cơ chế | Kết quả |
|---|---|---|
| Giao sai vai (Claude review / Codex implement) | `require(agent, cap)` | Raise `DomainError`, chặn ngay |
| Agent muốn đổi Decision/Spec đã khóa | token `SPEC_CHANGE_REQUIRED` → domain error | `WAITING_FOR_USER`, **không** apply; chỉ user accept/reject |
| Action có side-effect chưa được phép | `PolicyEngine.check` | `POLICY_DENIED` → `WAITING_FOR_USER` |
| Review lặp quá `max_review_iterations` | ReviewLoop | Escalate user, không tự nới |
| Claude bất đồng với review | `dispute.md` (roadmap) — phản biện có lý lẽ | Codex/user phân xử; spec vẫn do user chốt |

---

## 6. Definition of Done

### ✅ Task DONE
- [ ] Đạt **toàn bộ Acceptance Criteria** của task.
- [ ] Unit test tương ứng đã viết & **xanh**; deterministic (Fake/`tmp_path`).
- [ ] `ruff` + `mypy --strict` + `pytest` (liên quan) **xanh**.
- [ ] Chỉ chạm các `Files` khai báo; **không** vi phạm Architecture Check.
- [ ] **Codex review = `APPROVED`** (comment đã giải quyết).
- [ ] Commit đúng convention; trạng thái tracker → `DONE`.

### ✅ Phase DONE
- [ ] **Mọi task** trong phase = DONE.
- [ ] Full test suite **xanh trong CI** (unit + integration fake).
- [ ] Đạt **Exit Criteria** của phase.
- [ ] **Architecture Check** toàn phase pass (không drift khỏi §12).
- [ ] **Manual smoke** pass với phase có runtime surface (CLI/TUI/runner).
- [ ] Deliverables của phase hiện diện đầy đủ.

### ✅ MVP DONE
- [ ] **11/11 phase** DONE.
- [ ] **E2E integration (fake)** xanh trong CI — happy + escalation + resume.
- [ ] **Manual smoke với agent thật** chạy tới `DONE` trong project mẫu (Phase 10).
- [ ] Onboarding từ **README** chạy được ngay; `init`/`resume` hoạt động.
- [ ] **10 quyết định freeze §12.2** được tôn trọng; không thêm component/port.
- [ ] Mọi rủi ro **R1–R12** có test chặn tương ứng.
- [ ] Cảnh báo git-dirty; lỗi thân thiện khi config thiếu / agent chưa cài.
