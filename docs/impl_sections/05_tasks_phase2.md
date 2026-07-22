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
