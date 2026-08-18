# agent-loop — Tài liệu Thiết kế MVP

> Local-first AI Agent Orchestrator. Điều phối workflow giữa **Codex** (Planner / Task Splitter / Reviewer) và **Claude** (Implementer / Test Writer). Chạy hoàn toàn local, single-user, không cloud/auth/db-server.
>
> **Nguyên tắc bất biến:** Orchestrator *điều phối*, không bao giờ tự review code hay tự ra quyết định kỹ thuật. Codex *chỉ review*, không sửa code. Claude *chỉ implement*, không đổi Goal/Spec.

Trạng thái tài liệu: **FROZEN (Architecture Freeze v1.0) — bắt đầu triển khai theo roadmap, không refactor kiến trúc.**

> **Revision #1 tóm tắt:** (1) Giảm over-engineering — gộp `ports/` (8 file) về `ports.py` chỉ còn 3 seam thật sự cần mock; đổi tên `application/`→`core/`, `infrastructure/`→`infra/`; (2) thêm **PromptManager** (prompt ra file, có version); (3) thêm **ArtifactManager** (artifact có version/timestamp/iteration/metadata); (4) đổi ContextSupervisor → **ContextManager** (checkpoint/rotate/handoff/resume/verify); (5) thêm **AgentSession**; (6) thêm **Timeline** (replay); (7) thêm **HumanInstructionQueue**; (8) thêm **ViewModel** cho UI; (9) thêm **WorkspaceManager**; (10) Roadmap MVP đổi sang hướng feature (mục 8). Bổ sung **mục 11 — Architecture Decisions**.
>
> **Revision #2 tóm tắt (freeze):** (1) thêm **Workflow Engine** — quy trình là *dữ liệu* (`workflow` trong config), Orchestrator chỉ là runtime; (2) thêm **Decision Log + Spec Freeze** — quyết định đã accept là bất biến, agent muốn đổi phải raise `SPEC_CHANGE_REQUIRED` cho user; (3) thêm **Policy Engine** — gate allow/deny mỗi action trước khi thực thi (kiến trúc mở, MVP chỉ cờ boolean). Bổ sung **mục 12 (Workflow Engine)**, **13 (Decision Log & Spec Freeze)**, **14 (Policy Engine)**, và **Architecture Freeze** cuối tài liệu.

---

## 0. Bối cảnh & Ràng buộc thiết kế

| Ràng buộc | Quyết định | Lý do |
|---|---|---|
| Local-first, single-user | Không server, không DB engine; state = file trên đĩa (`.agent-loop/`) | Giảm tối đa hạ tầng; portable; dễ backup/inspect bằng mắt |
| Python 3.11+ | `asyncio` làm xương sống concurrency | Cần chạy nhiều subprocess song song + stream output không block UI |
| Không LangGraph/AutoGen | State machine tự viết | Kiểm soát tuyệt đối transition; tránh magic; dễ test & resume |
| Agent là CLI ngoài | Giao tiếp qua `subprocess` | Codex/Claude đã là CLI; ta chỉ orchestrate, không nhúng model |
| Extensible (PTY, /compact sau này) | Mọi I/O agent đi qua **port** `ProcessRunner`/`AgentAdapter` | Thêm PTY runner = thêm 1 adapter, không đụng core |
| Testability | Clean Architecture + Dependency Inversion | Core logic test được với fake adapter, không cần agent thật |

Kiến trúc tổng: **Clean Architecture "gọn" — 3 lớp** (`domain` → `core` → `infra`; `presentation` ở ngoài). Dependency luôn hướng vào trong. Điểm khác vòng draft: **bỏ package `ports/` riêng biệt** (8 file interface là ceremony thừa cho tool cá nhân). Chỉ giữ *port* (Protocol) cho **3 seam thật sự cần thay thế/mock**: `AgentAdapter`, `ProcessRunner`, và nhóm persistence (`EventStore`/`StateRepository`). Các collaborator còn lại (PromptManager, ArtifactManager, WorkspaceManager, ContextManager, Timeline...) là **concrete class trong `core/`** — chúng không có implementation thứ hai nào ở MVP, nên tạo interface cho chúng chỉ làm chậm tiến độ mà không tăng testability (đã test được bằng `tmp_path`/fake filesystem). Nguyên tắc: *abstraction chỉ ở nơi có ≥2 implementation hoặc cần cô lập I/O phi-tất-định*.

---

## 1. High-level Architecture

### 1.1 Components & Responsibilities

Chú thích lớp: **D**=domain, **C**=core (use-case + collaborator concrete), **I**=infra (implement port), **P**=presentation.

| Component | Lớp | Trách nhiệm | KHÔNG làm |
|---|---|---|---|
| **Domain Models** | D | Entity thuần: Session, Event, Review, CheckResult, ContextStatus, Plan, Task, Artifact, AgentSession, TimelineNode, Instruction, **WorkflowDef/WorkflowStep/StepStatus, Decision, Action/PolicyDecision** | Không I/O, không async, không biết về file/subprocess |
| **StateMachine** | D | Định nghĩa state + transition hợp lệ + guard | Không thực thi hành động; chỉ trả lời "transition này có hợp lệ không" |
| **Orchestrator** | C | Runtime điều phối: hỏi WorkflowEngine bước kế → gate qua PolicyEngine → gọi agent/checks → emit event → transition; drain HumanInstructionQueue vào prompt kế tiếp | Không *định nghĩa* quy trình (việc của WorkflowEngine), không review code, không quyết định kỹ thuật |
| **WorkflowEngine** | C | Nguồn *định nghĩa quy trình* (data-driven từ config): load/validate workflow, cấp bước kế tiếp, resume/skip/retry/pause/continue theo con trỏ bước | Không tự gọi agent/subprocess (việc của Orchestrator); không đánh giá kết quả bước |
| **DecisionLog** | C | Lưu các quyết định đã accept (bất biến); tra cứu để bơm vào prompt agent; phát hiện yêu cầu đổi spec → raise `SPEC_CHANGE_REQUIRED` | Không tự accept/sửa decision (chỉ user accept); không đánh giá kỹ thuật |
| **PolicyEngine** | C | Gate mỗi `Action` trước khi thực thi → `Allow`/`Deny`; MVP đọc cờ boolean từ `policy` config | Không thực thi action; không chứa logic workflow |
| **ReviewLoop** | C | Policy vòng review↔fix: đếm iteration, quyết định tiếp tục / dừng / escalate | Không đánh giá chất lượng code (đó là việc của Codex) |
| **ContextManager** | C | checkpoint · rotate session · handoff · resume · **verify session state**. Đánh giá cần checkpoint/rotate qua heuristic | Không tự gọi `/compact` (MVP); không sửa nội dung agent |
| **PromptManager** | C | Load template prompt từ `prompts/*.md` (versioned), render biến, trả prompt cuối cho từng role | Không hardcode prompt trong Python; không quyết định *khi nào* gọi agent |
| **ArtifactManager** | C | CRUD artifact có version/timestamp/iteration/metadata (Goal, Spec, Plan, Review, ImplReport, Handoff, TestReport, Diff) | Không tự suy diễn nội dung; chỉ lưu/nạp/liệt kê |
| **WorkspaceManager** | C | Cổng *duy nhất* ra filesystem: git, temp, patch, logs, artifacts, session folders | Không chứa business logic workflow |
| **Timeline** | C | Ghi mỗi bước workflow thành node replayable (prompt/output/diff/test/review/context/duration/agent); dựng từ event log | Không tự chạy agent; là projection của event |
| **HumanInstructionQueue** | C | Hàng đợi instruction user inject; Orchestrator quyết định thời điểm merge | Không gửi thẳng tới agent |
| **AgentSessionRegistry** | C | Quản lý `AgentSession` cho từng agent (context usage, compact/restart count, role, phase, health) | Không spawn process (việc của runner) |
| **SessionService** | C | Tạo / load / resume session, orchestrate persistence | — |
| **EventBus** | C | Pub/sub asyncio: Orchestrator publish; ViewModel + EventStore subscribe | — |
| **ConfigLoader** | C | Load `config.yaml` + defaults (concrete, dùng WorkspaceManager để đọc) | — |
| **AgentAdapter (port)** | C→I | *Port* Protocol; impl: CodexAdapter, ClaudeAdapter, FakeAdapter | — |
| **ProcessRunner (port)** | C→I | *Port* Protocol; impl: AsyncProcessRunner (sau: PtyProcessRunner) | — |
| **EventStore / StateRepository (port)** | C→I | *Port* Protocol persistence; impl: JsonlEventStore, FileStateRepository | — |
| **CodexAdapter / ClaudeAdapter / FakeAdapter** | I | Dựng lệnh CLI theo role, invoke qua ProcessRunner, parse output → AgentChunk | Không giữ state workflow |
| **AsyncProcessRunner** | I | Spawn subprocess, stream stdout/stderr, timeout, cancel | Không biết agent nào |
| **JsonlEventStore / FileStateRepository** | I | Append-only event log; snapshot state atomic | — |
| **ShellCheckRunner** | I | Chạy các lệnh check deterministic (lint/test/typecheck) | Không phán xét ngoài exit-code/pattern |
| **ViewModel** | P | Projection *đọc-sẵn* cho UI (phase/agent/progress/plan/issues/checks/context/iteration/timeline); build từ event | Không chứa business logic |
| **TUI (Textual)** | P | Render **ViewModel** (không subscribe event trực tiếp); nhận input user | Không business logic; render thuần |
| **CLI (Typer)** | P | Entry point: `agent-loop`, `init`, `resume`, `--version` | — |

### 1.2 Dependency Graph

```mermaid
flowchart TD
    subgraph P[Presentation]
        CLI[CLI / Typer]
        TUI[TUI / Textual]
        VM[ViewModel]
    end
    subgraph C[core — use-case + collaborator concrete]
        ORCH[Orchestrator]
        RL[ReviewLoop]
        CTX[ContextManager]
        PM[PromptManager]
        AM[ArtifactManager]
        WS[WorkspaceManager]
        TL[Timeline]
        HIQ[HumanInstructionQueue]
        ASR[AgentSessionRegistry]
        SS[SessionService]
        BUS[EventBus]
        CFG[ConfigLoader]
        subgraph PORTS[ports.py — 3 seam]
            P_AG[AgentAdapter]
            P_PR[ProcessRunner]
            P_PERS[EventStore / StateRepository]
        end
    end
    subgraph D[Domain]
        MODELS[Models]
        SM[StateMachine]
    end
    subgraph I[infra — implement port]
        CODEX[CodexAdapter]
        CLAUDE[ClaudeAdapter]
        FAKE[FakeAdapter]
        RUNNER[AsyncProcessRunner]
        ESTORE[JsonlEventStore]
        SREPO[FileStateRepository]
        SHELL[ShellCheckRunner]
    end

    CLI --> SS
    CLI --> TUI
    TUI --> VM
    VM --> BUS
    ORCH --> SM
    ORCH --> RL
    ORCH --> CTX
    ORCH --> PM
    ORCH --> AM
    ORCH --> TL
    ORCH --> HIQ
    ORCH --> ASR
    ORCH --> BUS
    ORCH --> P_AG
    ORCH --> SHELL
    CTX --> WS
    CTX --> AM
    AM --> WS
    PM --> WS
    SS --> P_PERS
    SS --> WS
    CFG --> WS
    ORCH -.uses.-> MODELS
    RL --> MODELS
    P_AG -. impl .-> CODEX
    P_AG -. impl .-> CLAUDE
    P_AG -. impl .-> FAKE
    P_PR -. impl .-> RUNNER
    P_PERS -. impl .-> ESTORE
    P_PERS -. impl .-> SREPO
    CODEX --> P_PR
    CLAUDE --> P_PR
```

**Quy tắc chiều phụ thuộc:** Domain không phụ thuộc ai. `core` phụ thuộc Domain + 3 port (abstraction); các collaborator trong `core` là concrete và gọi lẫn nhau, nhưng mọi thao tác filesystem đều đi qua **WorkspaceManager**. `infra` *implement* 3 port. Presentation chỉ đọc **ViewModel** (build từ EventBus). Wiring (chọn implementation cụ thể cho port) chỉ xảy ra ở **composition root** (`container.py`).

---

## 2. Folder Structure

```text
agent_loop/
├── pyproject.toml                 # deps: typer, textual, pydantic, pyyaml, anyio; dev: pytest, pytest-asyncio, ruff, mypy
├── README.md
├── docs/
│   └── DESIGN.md                  # tài liệu này
├── prompts/                       # ← PROMPT ĐI RA FILE (versioned), không hardcode trong .py
│   ├── planner.md                 # mỗi file có header YAML: id, version, role, vars
│   ├── implement.md
│   ├── review.md
│   ├── fix.md
│   ├── resume.md
│   ├── handoff.md
│   ├── spec_change.md             # agent raise SPEC_CHANGE_REQUIRED → prompt hỏi user
│   ├── compact.md                 # (roadmap) chừa sẵn
│   └── dispute.md                 # (roadmap) Claude phản biện review
└── src/
    └── agent_loop/
        ├── __init__.py
        ├── __main__.py            # python -m agent_loop
        ├── cli.py                 # Typer app (entry point)
        ├── container.py           # composition root — wiring 3 port + concrete collaborators
        │
        ├── domain/                # LỚP TRONG CÙNG — thuần, không import lớp ngoài
        │   ├── enums.py           # State, AgentName, Capability, EventType, ReviewVerdict, HealthStatus, StepStatus, DecisionStatus, PolicyAction
        │   ├── models.py          # Session, Plan, Task, Review, CheckResult, ContextStatus, Handoff, Artifact, AgentSession, TimelineNode, Instruction, WorkflowDef, WorkflowStep, Decision, PolicyConfig, PolicyDecision
        │   ├── events.py          # Event + payload types (event sourcing)
        │   ├── state_machine.py   # TRANSITIONS, guard, is_terminal
        │   └── errors.py          # DomainError, IllegalTransition, MaxIterationsExceeded, SpecChangeRequired, PolicyDenied
        │
        ├── ports.py               # ← 3 PORT DUY NHẤT (1 file): AgentAdapter, ProcessRunner, EventStore/StateRepository
        │
        ├── core/                  # USE-CASE + COLLABORATOR (concrete) — phụ thuộc domain + ports
        │   ├── orchestrator.py    # runtime điều phối: thực thi 1 step do WorkflowEngine trả về
        │   ├── workflow_engine.py # ← load/validate/execute/resume workflow data-driven (workflow.yaml)
        │   ├── policy_engine.py   # ← gate action trước khi gọi agent: allow/deny theo policy
        │   ├── decision_log.py    # ← lưu Decision đã accept; enforce spec-freeze
        │   ├── review_loop.py     # policy review↔fix + max iterations
        │   ├── context_manager.py # checkpoint · rotate · handoff · resume · verify
        │   ├── prompt_manager.py  # load + render template từ prompts/*.md
        │   ├── artifact_manager.py# CRUD artifact (version/timestamp/iteration/metadata)
        │   ├── workspace.py       # WorkspaceManager — cổng DUY NHẤT ra filesystem (git/temp/patch/logs)
        │   ├── timeline.py        # Timeline — projection replayable từ event log
        │   ├── instruction_queue.py # HumanInstructionQueue
        │   ├── agent_session.py   # AgentSessionRegistry — trạng thái từng agent
        │   ├── session_service.py # create/load/resume
        │   ├── check_runner.py    # ShellCheckRunner (concrete; chỉ chạy lệnh shell → không cần port)
        │   ├── config.py          # AppConfig + ConfigLoader (concrete)
        │   └── event_bus.py       # asyncio pub/sub
        │
        ├── infra/                 # ADAPTERS — implement 3 port
        │   ├── async_runner.py    # AsyncProcessRunner (ProcessRunner)
        │   ├── agents/
        │   │   ├── base_cli_adapter.py   # logic chung: build cmd, stream, parse
        │   │   ├── codex_adapter.py
        │   │   ├── claude_adapter.py
        │   │   └── fake_adapter.py       # scripted adapter cho test/dev offline
        │   └── persistence/
        │       ├── jsonl_event_store.py  # EventStore
        │       └── file_state_repo.py    # StateRepository (atomic write)
        │
        └── presentation/
            └── tui/
                ├── app.py         # Textual App — render ViewModel
                ├── widgets.py     # StateBadge, TimelinePanel, ReviewPanel, ContextGauge, GoalInput
                └── view_model.py  # ViewModel + builder (event → read-model)

tests/
├── unit/
│   ├── domain/                    # state_machine, models
│   ├── core/                      # orchestrator (fake adapter), review_loop, managers
│   └── infra/                     # runner, event_store, adapters (parsing)
├── integration/                   # end-to-end với fake_adapter
└── fixtures/                      # sample agent outputs, config mẫu
```

> **Vì sao `ports.py` là 1 file, không phải package:** MVP chỉ có 3 seam cần abstraction. Gom vào 1 file ~60 dòng dễ đọc toàn cảnh hợp đồng hơn 8 file rải rác. Khi một port phình to (vd PtyProcessRunner cần API riêng) mới tách file — YAGNI cho tới lúc đó.

Runtime storage (per-project, tạo bởi `agent-loop init`) — quản lý **độc quyền** qua WorkspaceManager:

```text
<project>/.agent-loop/
├── config.yaml                    # checks, agent commands, limits, prompts version
├── workflow.yaml                  # ← ĐỊNH NGHĨA QUY TRÌNH (data-driven); WorkflowEngine load
├── policy.yaml                    # ← guardrail: allow/deny action cho agent
├── sessions/
│   └── <session-id>/
│       ├── session.json           # snapshot state (atomic write; gồm workflow cursor)
│       ├── events.jsonl           # append-only event log → nguồn sự thật để resume
│       ├── decisions.jsonl        # ← Decision Log (append-only): quyết định đã accept/freeze
│       ├── windows/<n>/           # mỗi session-window (sau rotate)
│       │   └── handoff.md
│       └── artifacts/             # ArtifactManager quản lý; đặt tên <kind>.v<n>.<iter>.<ext>
│           ├── spec.v1.0.md       # Spec đã freeze (tham chiếu bởi Decision)
│           ├── plan.v1.0.json
│           ├── review.v1.2.json   # iteration 2
│           ├── diff.v1.2.patch
│           └── impl_report.v1.2.md
└── logs/agent-loop.log
```

---

## 3. Module Responsibilities (chi tiết)

**Domain (thuần, không I/O)**
- **`domain/state_machine.py`** — Bảng `TRANSITIONS: dict[State, set[State]]` + `can_transition(src, dst)` và `assert_transition(...)`. Guard thuần logic (vd `iteration < max`) truyền vào từ ngoài; state machine không đọc file/thời gian. Đây là "hiến pháp" của workflow — mọi thay đổi luồng phải sửa ở đây, review kỹ.
- **`domain/events.py`** — Định nghĩa mọi `EventType` và payload (Pydantic). Event là **immutable, append-only**; là đơn vị để (a) build ViewModel, (b) persist, (c) resume, (d) dựng Timeline. Nguyên tắc event sourcing: state có thể tái dựng từ chuỗi event.
- **`domain/models.py`** — Toàn bộ entity. Thêm ở revision này: `Artifact`, `AgentSession`, `TimelineNode`, `Instruction` (xem mục 5).

**Core — orchestration**
- **`core/orchestrator.py`** — Trái tim. Vòng lặp: `while not terminal: action = decide(state); await execute(action); emit(events); state = transition(...)`. Trước mỗi lần gọi agent, **drain `HumanInstructionQueue`** và nhờ `PromptManager` chèn instruction vào prompt. Nó *điều phối* nhưng **không** đánh giá code. Enforce capability boundary (raise nếu ai đó cố cho Claude review).
- **`core/review_loop.py`** — Tách riêng policy: bao nhiêu vòng review tối đa, checks fail retry mấy lần, vượt ngưỡng thì `WAITING_FOR_USER` hay `FAILED`. Để orchestrator gọn và policy test độc lập.

**Core — workflow & governance (thêm ở revision #2)**
- **`core/workflow_engine.py`** — `WorkflowEngine`: nguồn *định nghĩa quy trình* (data-driven từ `workflow.yaml`). Load + validate (step hợp lệ, không lặp vô hạn, capability khớp agent) → `WorkflowDef`. Điều khiển con trỏ step: `next()`, `skip()`, `retry()`, `pause()`, `continue_()`, `resume(cursor)`. **Không** tự gọi agent — chỉ trả về `WorkflowStep` kế tiếp cho Orchestrator thực thi. Đây là nơi *duy nhất* biết thứ tự bước; đổi quy trình = sửa YAML, không sửa code.
- **`core/decision_log.py`** — `DecisionLog`: append-only các `Decision` đã accept (spec-freeze). `accept()`, `list()`, `is_frozen(topic)`. Trước khi agent định đổi thứ đã freeze → orchestrator hỏi log; nếu trùng, chặn và buộc raise `SpecChangeRequired`. Persist qua WorkspaceManager (`decisions.jsonl`), cũng là event để audit.
- **`core/policy_engine.py`** — `PolicyEngine`: gate *thuần hàm* `check(action) -> PolicyDecision(allow/deny, reason)` theo `policy.yaml`. Orchestrator gọi **trước mỗi action** có tác dụng phụ (shell/git/delete/network). Deny → không gọi agent, emit `POLICY_DENIED`. Rule-set khai báo, dễ thêm loại permission sau (dangerous cmd, FS restriction, MCP...) mà không đổi call-site.

**Core — collaborator (concrete, không có impl thứ 2 ở MVP)**
- **`core/prompt_manager.py`** — Load template từ `prompts/*.md` (mỗi file có header version), render biến, trả prompt cuối theo role. Cache theo version. Là nơi *duy nhất* biết nội dung prompt; đổi wording không đụng orchestrator/adapter. Role boundary được diễn đạt bằng template + enforce bằng capability.
- **`core/artifact_manager.py`** — CRUD artifact có `version`/`timestamp`/`iteration`/`metadata`. Đặt tên `<kind>.v<major>.<iter>.<ext>`. Trả `Artifact` (con trỏ + metadata), ghi/đọc *qua WorkspaceManager* chứ không tự mở file. Orchestrator lấy/đặt artifact qua đây, không chạm path.
- **`core/workspace.py`** — `WorkspaceManager`: cổng **duy nhất** ra filesystem (session folders, temp, patch, logs, git wrapper). Mọi module khác muốn đụng đĩa phải đi qua đây → dễ test (inject `root=tmp_path`), dễ kiểm soát blast radius.
- **`core/timeline.py`** — `Timeline`: projection **replayable** từ event log. Mỗi `TimelineNode` gói prompt/output/diff/test/review/context-usage/duration/agent của một bước. Nguồn cho replay/debug/audit/resume. Chỉ đọc event, không tự chạy gì.
- **`core/instruction_queue.py`** — `HumanInstructionQueue`: FIFO các `Instruction` user inject giữa chừng. Orchestrator quyết định *khi nào* merge (ranh giới bước), không gửi thẳng tới agent → tránh phá prompt đang chạy.
- **`core/agent_session.py`** — `AgentSessionRegistry`: giữ `AgentSession` cho mỗi agent (context usage, compact/restart count, role, phase, last activity, health). Nền tảng cho rotate/health sau này; MVP chỉ đọc-ghi trạng thái.
- **`core/context_manager.py`** — `assess()` heuristic (event count, kích thước diff, token ước lượng) → `ContextStatus`. `checkpoint()` ghi mốc; `rotate()` tạo window mới + seed handoff; `resume()` phục hồi; `verify()` đối chiếu snapshot vs event log. MVP heuristic, chừa chỗ cho signal thật từ PTY.
- **`core/check_runner.py`** — `ShellCheckRunner`: chạy lệnh check deterministic → `CheckResult`. Concrete, không cần port (chỉ gọi subprocess đơn giản qua WorkspaceManager).
- **`core/config.py`** — `AppConfig` (Pydantic) + `ConfigLoader` đọc `config.yaml` + defaults.
- **`core/event_bus.py`** — Pub/sub asyncio. Orchestrator publish; EventStore + ViewModel builder subscribe.

**Infra (implement 3 port)**
- **`infra/agents/base_cli_adapter.py`** — DRY cho Codex/Claude: nhận `AgentRequest`, build `list[str]` command + env + cwd, gọi `ProcessRunner.spawn`, map dòng output → `AgentChunk`. Parsing brittle cô lập tại đây; ưu tiên JSON output mode.
- **`infra/agents/fake_adapter.py`** — Scripted responses từ fixtures. Chạy toàn bộ orchestrator/TUI offline, deterministic → nền tảng integration test + dev nhanh.
- **`infra/persistence/file_state_repo.py`** — Ghi snapshot *write-temp-then-rename* (atomic) để resume không gặp file hỏng.

**Presentation**
- **`presentation/tui/view_model.py`** — Builder biến chuỗi event → `ViewModel` (read-model). Là lớp đệm để UI không subscribe event thô.
- **`presentation/tui/app.py`** — Textual App render **ViewModel**; đẩy input user (goal/approve/continue/abort/inject-instruction) về orchestrator qua message. Zero business logic.

---

## 4. Core Interfaces

> Định nghĩa bằng `typing.Protocol` (structural, dễ mock/fake). Tất cả I/O là `async`.
>
> **Toàn bộ port nằm trong 1 file `ports.py`.** Chỉ 3 seam cần abstraction (có ≥2 impl hoặc cô lập I/O phi-tất-định): `ProcessRunner`, `AgentAdapter`, và cặp persistence `EventStore`/`StateRepository`. Các collaborator còn lại là concrete class trong `core/` (xem §4.2) — không tạo Protocol để tránh ceremony thừa.

### 4.1 — Ba port (file `ports.py`)

```python
# === PORT 1: ProcessRunner — cô lập subprocess (sau này thêm PtyProcessRunner) ===
class ProcessEvent(BaseModel):
    kind: Literal["stdout", "stderr", "exit"]
    line: str | None = None
    exit_code: int | None = None

class ProcessRunner(Protocol):
    async def spawn(
        self, cmd: list[str], *, cwd: Path, env: dict[str, str] | None = None,
        stdin: str | None = None, timeout_s: float | None = None,
    ) -> AsyncIterator[ProcessEvent]: ...

# === PORT 2: AgentAdapter — cô lập LLM CLI phi-tất-định (Codex/Claude/Fake) ===
class Capability(StrEnum):
    PLAN = "plan"; SPLIT = "split"; REVIEW = "review"
    IMPLEMENT = "implement"; TEST = "test"

class AgentRequest(BaseModel):
    role: Capability
    prompt: str
    working_dir: Path
    context_refs: list[str] = []      # đường dẫn artifact (plan/diff/handoff) kèm theo

class AgentChunk(BaseModel):
    kind: Literal["delta", "status", "result", "error"]
    text: str | None = None
    result: dict | None = None        # payload có cấu trúc (plan, review verdict...)

class AgentAdapter(Protocol):
    @property
    def name(self) -> AgentName: ...
    @property
    def capabilities(self) -> set[Capability]: ...          # Codex={PLAN,SPLIT,REVIEW}; Claude={IMPLEMENT,TEST}
    async def invoke(self, request: AgentRequest) -> AsyncIterator[AgentChunk]: ...

# === PORT 3: persistence — cô lập I/O đĩa, cho fake in-memory khi test ===
class EventStore(Protocol):
    async def append(self, event: Event) -> None: ...
    async def read(self, session_id: str) -> AsyncIterator[Event]: ...
    async def last_seq(self, session_id: str) -> int: ...

class StateRepository(Protocol):
    async def save(self, session: Session) -> None: ...     # atomic write
    async def load(self, session_id: str) -> Session | None: ...
    async def list_sessions(self) -> list[SessionSummary]: ...
```

**Capability enforcement** (thực thi Review Rules — đặt cạnh port vì là hợp đồng chung):
```python
def require(agent: AgentAdapter, cap: Capability) -> None:
    if cap not in agent.capabilities:
        raise DomainError(f"{agent.name} không có quyền {cap}")   # Claude không REVIEW; Codex không IMPLEMENT
```

### 4.2 — Chữ ký collaborator concrete (trong `core/`, KHÔNG phải Protocol)

Đây là API công khai của các module mới. Không cần interface vì mỗi cái chỉ có 1 impl; test bằng `tmp_path`/fake store.

```python
# core/prompt_manager.py
class PromptTemplate(BaseModel):
    id: str; version: str; role: Capability; body: str   # parse từ header YAML của prompts/*.md
class PromptManager:
    def render(self, template_id: str, **vars) -> str: ...        # nạp prompts/<id>.md + điền biến
    def version_of(self, template_id: str) -> str: ...            # ghi vào event/artifact để audit

# core/artifact_manager.py — mọi artifact có version/timestamp/iteration/metadata
class ArtifactManager:
    def save(self, kind: ArtifactKind, content: bytes | str, *, iteration: int, meta: dict) -> Artifact: ...
    def load(self, ref: str) -> Artifact: ...
    def latest(self, kind: ArtifactKind) -> Artifact | None: ...
    def list(self, kind: ArtifactKind | None = None) -> list[Artifact]: ...

# core/workspace.py — cổng DUY NHẤT ra filesystem
class WorkspaceManager:
    root: Path; session_dir: Path
    def git_diff(self) -> str: ...
    def git_is_dirty(self) -> bool: ...
    def checkpoint_commit(self, label: str) -> str: ...          # (roadmap) undo qua git
    def write_temp(self, name: str, data: str) -> Path: ...
    def artifacts_dir(self) -> Path: ...; def logs_path(self) -> Path: ...

# core/timeline.py — projection replayable
class Timeline:
    def append_from_event(self, e: Event) -> None: ...
    def nodes(self) -> list[TimelineNode]: ...
    @classmethod
    def rebuild(cls, events: Sequence[Event]) -> "Timeline": ...  # dựng lại từ event log

# core/instruction_queue.py
class HumanInstructionQueue:
    def enqueue(self, text: str) -> Instruction: ...
    def drain(self) -> list[Instruction]: ...                     # orchestrator gọi ở ranh giới bước

# core/agent_session.py
class AgentSessionRegistry:
    def get(self, agent: AgentName) -> AgentSession: ...
    def touch(self, agent: AgentName, **fields) -> None: ...       # cập nhật usage/phase/health

# core/context_manager.py
class ContextManager:
    def assess(self, session: Session) -> ContextStatus: ...      # heuristic (MVP)
    async def checkpoint(self, session: Session) -> Handoff: ...
    async def rotate(self, session: Session) -> Session: ...       # tạo window mới + seed handoff
    async def resume(self, session_id: str) -> Session: ...
    def verify(self, session: Session, events: Sequence[Event]) -> bool: ...  # snapshot khớp event log?

# core/workflow_engine.py — quy trình là DỮ LIỆU, không hard-code trong orchestrator
class WorkflowEngine:
    def load(self, path: Path) -> WorkflowDef: ...                # đọc workflow.yaml
    def validate(self, wf: WorkflowDef) -> None: ...              # step tồn tại, không vòng lặp lạ, capability khớp
    def current(self, state: WorkflowState) -> WorkflowStep | None: ...  # step đang chờ chạy
    def advance(self, state: WorkflowState) -> WorkflowState: ...  # sang step kế (sau khi step done)
    def skip(self, state: WorkflowState) -> WorkflowState: ...     # bỏ qua step hiện tại
    def retry(self, state: WorkflowState) -> WorkflowState: ...    # chạy lại step hiện tại
    def pause(self, state: WorkflowState) -> WorkflowState: ...    # đặt cờ paused
    def resume(self, state: WorkflowState) -> WorkflowState: ...   # bỏ cờ paused, tiếp tục
# Orchestrator KHÔNG biết thứ tự step; nó hỏi `current()` → thực thi → `advance()`.

# core/decision_log.py — Decision Log + Spec Freeze
class DecisionLog:
    def add(self, title: str, body: str, *, source: AgentName | None) -> Decision: ...  # accept 1 quyết định
    def all(self) -> list[Decision]: ...
    def frozen_text(self) -> str: ...                             # gộp các Decision ACCEPTED → chèn vào prompt
    def is_frozen(self, topic: str) -> bool: ...                  # topic đã bị khóa chưa
# Nếu agent muốn đổi điều đã freeze → adapter phát result{type:"spec_change_required"}
# → orchestrator raise SpecChangeRequired → WAITING_FOR_USER (không tự sửa).

# core/policy_engine.py — gate action TRƯỚC khi gọi agent/chạy lệnh
class PolicyEngine:
    def __init__(self, policy: PolicyConfig): ...
    def check(self, action: ActionRequest) -> PolicyDecision: ... # allow/deny + lý do
    def guard(self, action: ActionRequest) -> None: ...           # raise PolicyDenied nếu deny
# MVP: tra bảng cờ tĩnh (allow_git_commit...). Kiến trúc chừa chỗ cho rule động (dangerous cmd, FS/MCP/network).

# core/check_runner.py (concrete)
class ShellCheckRunner:
    async def run_all(self, checks: list[CheckSpec], *, cwd: Path) -> list[CheckResult]: ...

# core/config.py (concrete)
class ConfigLoader:
    def load(self, project_dir: Path) -> AppConfig: ...

# presentation/tui/view_model.py
class ViewModel(BaseModel):
    phase: State; running_agent: AgentName | None; progress: float
    plan: Plan | None                                             # P12-001
    review_issues: list[ReviewComment]; checks: list[CheckResult]
    context: ContextStatus | None; iteration: int; timeline: list[TimelineNode]
class ViewModelBuilder:
    def apply(self, e: Event) -> ViewModel: ...                   # UI chỉ render kết quả này
```

**Sửa đổi P12-001 — payload event nuôi read-model.** Bản gốc để mọi event ngoài
`STATE_CHANGED`/`POLICY_DENIED`/`SPEC_CHANGE_REQUIRED` mang `payload={}`, nên
`ViewModel.checks`/`review_issues` không có nguồn dữ liệu và TUI chỉ hiện được
dòng thời gian state — người dùng ở `WAITING_FOR_USER` không đọc được plan mà họ
đang được hỏi để duyệt. Ba event nay mang nội dung:

| Event | Payload | Field read-model |
|---|---|---|
| `PLAN_PRODUCED` | `{summary, tasks[]}` | `plan` |
| `CHECKS_RAN` | `{results[]}` (dump đầy đủ `CheckResult`) | `checks` |
| `REVIEW_PRODUCED` | `{verdict, iteration, comments[]}` | `review_issues`, `iteration` |

`progress` và `context` vẫn trung tính — chưa event nào mang chúng. Read-model
KHÔNG đọc Session/artifact/đĩa: chỉ fold payload. Payload sai hình dạng bị BỎ QUA
(giữ giá trị trước) thay vì raise, vì `EventBus` fail-fast sẽ ném lỗi UI ngược vào
vòng lặp Orchestrator; nhờ vậy event log ghi trước P12-001 (payload rỗng) vẫn fold
được.

---

## 5. Data Models

```python
# domain/enums.py
class State(StrEnum):
    IDLE="idle"; PLANNING="planning"; IMPLEMENTING="implementing"
    CHECKING="checking"; REVIEWING="reviewing"
    WAITING_FOR_USER="waiting_for_user"; DONE="done"; FAILED="failed"

class AgentName(StrEnum): CODEX="codex"; CLAUDE="claude"
class ReviewVerdict(StrEnum): APPROVED="approved"; CHANGES_REQUESTED="changes_requested"
class HealthStatus(StrEnum): OK="ok"; DEGRADED="degraded"; DEAD="dead"   # cho AgentSession
class ArtifactKind(StrEnum):
    GOAL="goal"; SPEC="spec"; PLAN="plan"; REVIEW="review"
    IMPL_REPORT="impl_report"; HANDOFF="handoff"; TEST_REPORT="test_report"; DIFF="diff"
    DECISION_LOG="decision_log"                                          # snapshot Decision Log
# ── enum mới (Revision #2) ──
class StepStatus(StrEnum):                                              # trạng thái 1 step trong WorkflowEngine
    PENDING="pending"; RUNNING="running"; DONE="done"
    FAILED="failed"; SKIPPED="skipped"; PAUSED="paused"
class DecisionStatus(StrEnum):                                          # vòng đời 1 Decision
    PROPOSED="proposed"; ACCEPTED="accepted"; SUPERSEDED="superseded"; REJECTED="rejected"
class PolicyAction(StrEnum):                                            # loại action Policy Engine gác
    GIT_COMMIT="git_commit"; GIT_PUSH="git_push"; DELETE="delete"
    NETWORK="network"; SHELL="shell"; WRITE_FILE="write_file"
class PolicyEffect(StrEnum): ALLOW="allow"; DENY="deny"
class EventType(StrEnum):
    GOAL_SUBMITTED="goal_submitted"; STATE_CHANGED="state_changed"
    PLAN_PRODUCED="plan_produced"; TASK_STARTED="task_started"
    IMPLEMENTATION_DONE="implementation_done"; CHECKS_RAN="checks_ran"
    REVIEW_PRODUCED="review_produced"; AGENT_OUTPUT="agent_output"
    USER_INPUT_REQUESTED="user_input_requested"; USER_RESPONDED="user_responded"
    ERROR="error"; CHECKPOINT="checkpoint"; SESSION_ROTATED="session_rotated"
    ARTIFACT_SAVED="artifact_saved"; INSTRUCTION_ENQUEUED="instruction_enqueued"
    INSTRUCTION_MERGED="instruction_merged"; AGENT_SESSION_UPDATED="agent_session_updated"
    # ── Revision #2 ──
    STEP_STARTED="step_started"; STEP_FINISHED="step_finished"          # WorkflowEngine
    STEP_SKIPPED="step_skipped"; STEP_RETRIED="step_retried"; WORKFLOW_PAUSED="workflow_paused"
    DECISION_PROPOSED="decision_proposed"; DECISION_ACCEPTED="decision_accepted"
    SPEC_CHANGE_REQUIRED="spec_change_required"                         # agent xin đổi Decision đã khóa
    POLICY_DENIED="policy_denied"                                       # Policy Engine chặn 1 action
```

```python
# domain/models.py
class Task(BaseModel):
    id: str; title: str; detail: str; done: bool = False

class Plan(BaseModel):
    summary: str; tasks: list[Task]; created_by: AgentName = AgentName.CODEX

class ReviewComment(BaseModel):
    file: str | None = None; line: int | None = None; body: str; severity: Literal["info","warn","block"]

class Review(BaseModel):
    id: str; iteration: int; reviewer: AgentName = AgentName.CODEX
    verdict: ReviewVerdict; comments: list[ReviewComment]; created_at: datetime

class CheckSpec(BaseModel):
    name: str; command: list[str]; required: bool = True

class CheckResult(BaseModel):
    name: str; command: list[str]; exit_code: int; passed: bool
    stdout_tail: str; stderr_tail: str; duration_s: float

class ContextStatus(BaseModel):
    agent: AgentName; estimated_tokens: int; event_count: int
    needs_checkpoint: bool; needs_rotate: bool; last_checkpoint_at: datetime | None

class Handoff(BaseModel):
    session_id: str; from_window: int; goal: str
    summary: str; open_tasks: list[Task]; last_review: Review | None; created_at: datetime

# ── model mới (Revision #1) ──
class Artifact(BaseModel):                       # do ArtifactManager quản lý
    ref: str                                     # <kind>.v<major>.<iter> (khóa tra cứu)
    kind: ArtifactKind; version: str; iteration: int
    path: Path; created_at: datetime
    produced_by: AgentName | None = None
    meta: dict = {}                              # prompt_version, token_usage, checksum...

class AgentSession(BaseModel):                   # trạng thái sống của 1 agent
    agent: AgentName; session_id: str
    started_at: datetime; last_activity_at: datetime
    current_role: Capability | None = None
    current_phase: State | None = None
    estimated_tokens: int = 0
    compact_count: int = 0; restart_count: int = 0
    health: HealthStatus = HealthStatus.OK

class TimelineNode(BaseModel):                   # 1 bước replayable của workflow
    seq: int; phase: State; agent: AgentName | None = None
    prompt_ref: str | None = None; output_ref: str | None = None
    diff_ref: str | None = None; review_ref: str | None = None
    checks: list[CheckResult] = []
    context_tokens: int | None = None
    duration_s: float | None = None
    started_at: datetime; ended_at: datetime | None = None

class Instruction(BaseModel):                    # user inject giữa chừng
    id: str; text: str; created_at: datetime
    consumed_at: datetime | None = None          # None = còn trong hàng đợi

# ── model mới (Revision #2) ──
class WorkflowStep(BaseModel):                   # 1 bước trong quy trình data-driven
    name: str                                    # "planner" | "implement" | "checks" | "review" | "fix"...
    agent: AgentName | None = None               # None = step nội bộ (vd checks) không gọi agent
    capability: Capability | None = None         # role yêu cầu; PolicyEngine + require() dùng để gác
    on_fail: Literal["retry","skip","pause","fail"] = "retry"
    max_retries: int = 2
    optional: bool = False                       # step optional có thể skip mà workflow vẫn DONE

class WorkflowDef(BaseModel):                    # nạp từ workflow.yaml — QUY TRÌNH LÀ DỮ LIỆU
    name: str; version: str
    steps: list[WorkflowStep]                    # thứ tự tuyến tính ở MVP (DAG là roadmap)
    # validate: tên step khớp step-handler đã đăng ký; capability khớp agent; không rỗng

class WorkflowState(BaseModel):                  # con trỏ tiến độ (nằm trong Session, resume được)
    workflow_version: str
    cursor: int = 0                              # index step hiện tại
    step_status: dict[str, StepStatus] = {}      # name → status
    step_retries: dict[str, int] = {}

class Decision(BaseModel):                       # 1 quyết định đã chốt — SPEC FREEZE
    id: int                                      # Decision #12, #13... (tăng đơn điệu)
    statement: str                               # "Navigation dùng ref.listen"
    status: DecisionStatus = DecisionStatus.ACCEPTED
    rationale: str | None = None
    created_at: datetime; decided_by: Literal["user"] = "user"   # chỉ user mới accept
    supersedes: int | None = None                # nếu thay quyết định cũ

class PolicyConfig(BaseModel):                   # nạp từ policy.yaml — mặc định an toàn
    allow_git_commit: bool = False
    allow_git_push: bool = False
    allow_delete: bool = False
    allow_network: bool = False
    allow_shell: bool = True
    allow_write_file: bool = True
    # mở rộng sau: dangerous_commands, path_allowlist, mcp_permissions, tool_permissions

class PolicyDecision(BaseModel):                 # kết quả PolicyEngine.check()
    action: PolicyAction; effect: PolicyEffect
    reason: str                                  # vì sao allow/deny (ghi vào event khi deny)

class Event(BaseModel):
    seq: int; session_id: str; type: EventType; timestamp: datetime
    agent: AgentName | None = None; payload: dict = {}

class Session(BaseModel):
    id: str; goal: str; project_dir: Path
    state: State = State.IDLE; window: int = 0
    plan: Plan | None = None
    reviews: list[Review] = []
    last_checks: list[CheckResult] = []
    artifacts: list[Artifact] = []               # con trỏ tới artifact (nội dung nằm trên đĩa)
    agent_sessions: dict[AgentName, AgentSession] = {}
    pending_instructions: list[Instruction] = [] # snapshot của HumanInstructionQueue
    workflow_state: WorkflowState                 # con trỏ tiến độ workflow (resume được)
    decisions: list[Decision] = []               # Decision Log — spec đã freeze
    policy_snapshot: dict = {}                    # PolicyConfig lúc chạy (audit)
    review_iteration: int = 0; check_retries: int = 0
    max_review_iterations: int = 3; max_check_retries: int = 2
    created_at: datetime; updated_at: datetime
    config_snapshot: dict = {}
```

Ghi chú: `session.json` là snapshot phái sinh để load nhanh; `events.jsonl` là **nguồn sự thật**. Resume = load snapshot → nếu `last_seq(events) > snapshot.seq` thì replay phần đuôi để đồng bộ. `Timeline` **không** lưu trong snapshot — nó là projection dựng lại từ event log (`Timeline.rebuild`), tránh trùng nguồn sự thật.

---

## 6. State Machine

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> PLANNING: submit_goal
    PLANNING --> WAITING_FOR_USER: plan_needs_approval
    PLANNING --> IMPLEMENTING: plan_auto_accepted
    PLANNING --> FAILED: planning_error
    WAITING_FOR_USER --> IMPLEMENTING: user_continue
    WAITING_FOR_USER --> FAILED: user_abort
    IMPLEMENTING --> CHECKING: implementation_done
    IMPLEMENTING --> FAILED: implement_error
    CHECKING --> REVIEWING: checks_passed
    CHECKING --> IMPLEMENTING: checks_failed_retry
    CHECKING --> WAITING_FOR_USER: checks_failed_exhausted
    REVIEWING --> DONE: review_approved
    REVIEWING --> IMPLEMENTING: changes_requested_retry
    REVIEWING --> WAITING_FOR_USER: changes_requested_exhausted
    DONE --> [*]
    FAILED --> [*]
```

Bảng transition + guard + hành động:

| Từ | Đến | Trigger | Guard | Hành động khi transition |
|---|---|---|---|---|
| IDLE | PLANNING | submit_goal | goal không rỗng | emit GOAL_SUBMITTED; gọi Codex(PLAN) |
| PLANNING | IMPLEMENTING | plan_ready | `config.auto_accept_plan` | lưu Plan; gọi Claude(IMPLEMENT) task đầu |
| PLANNING | WAITING_FOR_USER | plan_ready | `not auto_accept_plan` | emit USER_INPUT_REQUESTED(approve plan) |
| WAITING_FOR_USER | IMPLEMENTING | user_continue | user approve/continue | tiếp tục task |
| WAITING_FOR_USER | FAILED | user_abort | — | emit ERROR(aborted) |
| IMPLEMENTING | CHECKING | impl_done | tất cả task done | gọi CheckRunner.run_all |
| CHECKING | REVIEWING | checks_passed | mọi required check pass | gọi Codex(REVIEW, diff) |
| CHECKING | IMPLEMENTING | checks_failed | `check_retries < max` | `check_retries++`; gọi Claude(fix, kèm CheckResult) |
| CHECKING | WAITING_FOR_USER | checks_failed | `check_retries >= max` | escalate cho user |
| REVIEWING | DONE | approved | verdict==APPROVED | emit STATE_CHANGED(done) |
| REVIEWING | IMPLEMENTING | changes_requested | `review_iteration < max` | `review_iteration++`; gọi Claude(fix, kèm review comments) |
| REVIEWING | WAITING_FOR_USER | changes_requested | `review_iteration >= max` | escalate cho user |
| * (non-terminal) | FAILED | fatal_error | exception không phục hồi | emit ERROR; persist |

Bất biến: `assert_transition` raise `IllegalTransition` nếu cặp (src,dst) không có trong bảng → chống việc orchestrator "nhảy" state sai. DONE/FAILED là terminal. Mọi transition đều emit `STATE_CHANGED` + persist trước khi hành động (crash-safe resume).

---

## 7. Sequence Diagram

```mermaid
sequenceDiagram
    actor User
    participant TUI
    participant Orch as Orchestrator
    participant SM as StateMachine
    participant Codex
    participant Claude
    participant Checks as CheckRunner
    participant Bus as EventBus/EventStore

    User->>TUI: nhập Goal
    TUI->>Orch: submit_goal(goal)
    Orch->>Bus: GOAL_SUBMITTED
    Orch->>SM: assert(IDLE→PLANNING)
    Orch->>Codex: invoke(PLAN, goal)
    Codex-->>Orch: stream → Plan{tasks}
    Orch->>Bus: PLAN_PRODUCED
    Orch->>SM: assert(PLANNING→IMPLEMENTING)

    loop mỗi task
        Orch->>Claude: invoke(IMPLEMENT, task, plan)
        Claude-->>Orch: stream code changes
        Orch->>Bus: AGENT_OUTPUT / TASK done
    end
    Orch->>SM: assert(IMPLEMENTING→CHECKING)

    Orch->>Checks: run_all(checks, cwd)
    Checks-->>Orch: [CheckResult]
    Orch->>Bus: CHECKS_RAN

    alt có required check fail (retry còn)
        Orch->>SM: assert(CHECKING→IMPLEMENTING)
        Orch->>Claude: invoke(fix, CheckResult)
    else checks pass
        Orch->>SM: assert(CHECKING→REVIEWING)
        Orch->>Codex: invoke(REVIEW, diff, spec)
        Codex-->>Orch: Review{verdict, comments}
        Orch->>Bus: REVIEW_PRODUCED
        alt CHANGES_REQUESTED (iteration còn)
            Orch->>SM: assert(REVIEWING→IMPLEMENTING)
            Orch->>Claude: invoke(fix, review.comments)
            Note over Orch: quay lại CHECKING sau khi fix
        else APPROVED
            Orch->>SM: assert(REVIEWING→DONE)
            Orch->>Bus: STATE_CHANGED(DONE)
            Orch->>TUI: render Done
        end
    end
```

---

## 7A. Workflow Engine (data-driven)

> **Vấn đề:** ở các revision trước, thứ tự bước (plan→implement→checks→review→fix) bị *hard-code* trong Orchestrator. Muốn thêm `architect` hay `security_review` phải sửa code lõi. **Giải pháp:** tách quy trình thành **dữ liệu** (`workflow.yaml`); Orchestrator chỉ còn là *runtime* thực thi một step do Workflow Engine phát ra.

### 7A.1 — Ranh giới trách nhiệm (điểm mấu chốt của revision)

| | Workflow Engine | Orchestrator |
|---|---|---|
| Biết **thứ tự** các bước | ✅ (đọc `workflow.yaml`) | ❌ |
| Biết **cách chạy** 1 bước | ❌ | ✅ (gọi agent/checks, emit event, transition state) |
| Con trỏ bước hiện tại, skip/retry/pause | ✅ | ❌ |
| State machine (IDLE…DONE) | ❌ | ✅ |

Nói ngắn: **Workflow Engine = "chạy bước nào tiếp theo"; Orchestrator = "chạy bước đó ra sao"**. Hai trục vuông góc nhau — đổi quy trình không đụng runtime, đổi cách thực thi không đụng quy trình. State machine (mục 6) vẫn là *hiến pháp an toàn* cấp thấp; Workflow Engine là *kịch bản* cấp cao ánh xạ mỗi step vào một chuỗi transition hợp lệ.

### 7A.2 — Trách nhiệm

- **load**: đọc `workflow.yaml` → `WorkflowDef` (list step + config mỗi step: agent, capability, prompt template, retry policy, có cần user-approval không).
- **validate**: mỗi step phải map tới capability mà agent hiện có; phát hiện step lạ, thứ tự vô lý (vd `review` trước `implement`), tham chiếu prompt/agent không tồn tại → fail sớm khi khởi động, không phải giữa phiên.
- **execute step-by-step**: phát `WorkflowStep` kế tiếp cho Orchestrator; nhận kết quả (ok/failed/changes_requested) → quyết định con trỏ đi đâu.
- **resume**: từ `workflow_state` trong Session (đã persist qua event) → tính lại con trỏ, tiếp tục đúng step đang dở.
- **skip / retry / pause / continue**: thao tác điều khiển con trỏ, phát event tương ứng (`STEP_SKIPPED`/`STEP_RETRIED`/`WORKFLOW_PAUSED`).

**KHÔNG làm:** không tự gọi agent (đó là Orchestrator), không đọc/ghi file (qua Workspace/Artifact), không đánh giá code.

### 7A.3 — Module & Data model

`core/workflow_engine.py`:
```python
class StepStatus(StrEnum):
    PENDING="pending"; RUNNING="running"; DONE="done"
    FAILED="failed"; SKIPPED="skipped"; PAUSED="paused"

class WorkflowStep(BaseModel):
    name: str                                   # "planner", "implement", "review"...
    agent: AgentName                            # ai chạy step này
    capability: Capability                      # map tới require(); validate lúc load
    prompt_id: str                              # template trong prompts/
    required_approval: bool = False             # dừng ở WAITING_FOR_USER trước khi chạy
    max_retries: int = 0                        # retry riêng cho step (khác review loop)
    on_fail: Literal["retry","pause","fail","skip"] = "pause"

class WorkflowDef(BaseModel):
    name: str; version: str
    steps: list[WorkflowStep]
    def validate_against(self, agents: dict[AgentName, set[Capability]]) -> list[str]: ...  # trả list lỗi

class WorkflowState(BaseModel):                 # persist trong Session, resume từ đây
    workflow_name: str; workflow_version: str
    cursor: int = 0                             # index step hiện tại
    step_status: dict[str, StepStatus] = {}
    step_retries: dict[str, int] = {}
    paused: bool = False

class WorkflowEngine:
    def load(self, path: Path, agents: dict[AgentName, set[Capability]]) -> WorkflowDef: ...
    def current(self, state: WorkflowState, defn: WorkflowDef) -> WorkflowStep | None: ...
    def advance(self, state: WorkflowState, outcome: StepStatus) -> WorkflowState: ...  # tính con trỏ kế
    def skip(self, state: WorkflowState) -> WorkflowState: ...
    def retry(self, state: WorkflowState) -> WorkflowState: ...
    def pause(self, state: WorkflowState) -> WorkflowState: ...
    def resume(self, state: WorkflowState) -> WorkflowState: ...
```

`workflow.yaml` (ví dụ MVP — đặt trong `.agent-loop/`):
```yaml
workflow:
  name: default
  version: "1.0"
  steps:
    - {name: planner,   agent: codex,  capability: plan,      prompt_id: planner,   required_approval: true}
    - {name: implement, agent: claude, capability: implement, prompt_id: implement, on_fail: retry, max_retries: 2}
    - {name: checks,    agent: codex,  capability: review,    prompt_id: review,    on_fail: pause}   # checks là bước hệ thống; xem ghi chú
    - {name: review,    agent: codex,  capability: review,    prompt_id: review}
    - {name: fix,       agent: claude, capability: implement, prompt_id: fix,       on_fail: retry, max_retries: 3}
```
> Ghi chú: bước `checks` chạy `CheckRunner` (deterministic, không phải agent) — Workflow Engine cho phép step "hệ thống" (agent bỏ trống → Orchestrator gọi CheckRunner thay vì adapter). Mở rộng sau (`architect`, `security_review`, `release`) chỉ là thêm dòng vào đây + 1 file prompt, **không sửa Python**.

### 7A.4 — Sequence (Orchestrator ↔ Workflow Engine)

```mermaid
sequenceDiagram
    participant Orch as Orchestrator
    participant WE as WorkflowEngine
    participant PE as PolicyEngine
    participant Agent
    participant Bus as EventBus

    Orch->>WE: current(state, defn)
    WE-->>Orch: WorkflowStep{name, agent, capability, prompt_id}
    alt step.required_approval
        Orch->>Bus: USER_INPUT_REQUESTED(approve step)
    end
    Orch->>PE: check(action từ step)          %% xem 7C
    alt policy deny
        PE-->>Orch: DENY
        Orch->>Bus: POLICY_DENIED → WAITING_FOR_USER
    else allow
        Orch->>Agent: invoke(capability, prompt)
        Agent-->>Orch: result (ok/failed/changes_requested)
        Orch->>WE: advance(state, outcome)
        WE-->>Orch: WorkflowState{cursor kế tiếp}
        Orch->>Bus: STEP_DONE / STEP_RETRIED / STEP_SKIPPED
    end
```

---

## 7B. Decision Log + Spec Freeze

> **Mục tiêu:** biến các quyết định đã chốt thành **bất biến có hiệu lực chạy được**. Sau khi một Decision được user accept, cả Codex lẫn Claude **không được** thay đổi. Nếu agent thấy cần đổi → **không tự sửa**, phải raise `SPEC_CHANGE_REQUIRED` để user quyết.

### 7B.1 — Artifact & Data model

Decision Log là một artifact append-only (`decisions.jsonl`), quản lý qua ArtifactManager/Workspace:

```python
class DecisionStatus(StrEnum):
    PROPOSED="proposed"; ACCEPTED="accepted"; SUPERSEDED="superseded"; REJECTED="rejected"

class Decision(BaseModel):
    id: int                                     # #12, #13... (tăng dần, ổn định)
    title: str                                  # "Navigation dùng ref.listen"
    detail: str = ""
    status: DecisionStatus = DecisionStatus.PROPOSED
    created_at: datetime; decided_at: datetime | None = None
    proposed_by: AgentName | None = None        # agent đề xuất (nếu có)
    supersedes: int | None = None               # nếu thay Decision cũ
    source_event_seq: int | None = None         # truy vết về event sinh ra nó
```

`core/decision_log.py`:
```python
class DecisionLog:
    def propose(self, title: str, detail: str, by: AgentName | None) -> Decision: ...
    def accept(self, decision_id: int) -> Decision: ...          # chỉ user (qua Orchestrator) gọi
    def reject(self, decision_id: int) -> Decision: ...
    def supersede(self, old_id: int, new: Decision) -> Decision: ...
    def accepted(self) -> list[Decision]: ...                    # tập "đóng băng" hiện hành
    def as_prompt_context(self) -> str: ...                      # render vào prompt agent (read-only rules)
```

### 7B.2 — Cơ chế Spec Freeze (enforce thế nào)

Ba lớp phòng vệ, từ mềm tới cứng:

1. **Prompt (phòng ngừa):** `DecisionLog.as_prompt_context()` chèn danh sách Decision ACCEPTED vào *mọi* prompt implement/fix/review, kèm chỉ thị: *"Đây là quyết định đã khóa. Không thay đổi. Nếu bắt buộc phải đổi, kết thúc bằng token `SPEC_CHANGE_REQUIRED` + lý do, KHÔNG tự sửa."*
2. **Detect (phát hiện):** adapter/parse phát hiện token `SPEC_CHANGE_REQUIRED` trong output → map thành `SpecChangeRequired` (domain error, không phải crash).
3. **Gate (chặn cứng):** khi có `SpecChangeRequired`, Orchestrator **không** apply thay đổi, chuyển `WAITING_FOR_USER` và hỏi. User có thể: accept (tạo Decision mới `supersede` cái cũ → workflow tiếp) hoặc reject (Claude phải làm lại trong ràng buộc cũ).

### 7B.3 — State transition bổ sung

Thêm nhánh vào state machine (không phá cấu trúc cũ):

| Từ | Đến | Trigger | Guard | Hành động |
|---|---|---|---|---|
| IMPLEMENTING / REVIEWING | WAITING_FOR_USER | spec_change_required | agent raise `SPEC_CHANGE_REQUIRED` | emit `SPEC_CHANGE_REQUESTED`; **không** apply diff; hiển thị đề xuất cho user |
| WAITING_FOR_USER | IMPLEMENTING | spec_change_accepted | user accept | `DecisionLog.supersede/accept`; emit `DECISION_ACCEPTED`; quay lại step đang dở |
| WAITING_FOR_USER | IMPLEMENTING | spec_change_rejected | user reject | emit `DECISION_REJECTED`; Claude làm lại trong ràng buộc cũ |

### 7B.4 — Sequence

```mermaid
sequenceDiagram
    participant Claude
    participant Orch as Orchestrator
    participant DL as DecisionLog
    participant User
    participant Bus as EventBus

    Note over Orch: prompt đã kèm accepted decisions (read-only)
    Orch->>Claude: invoke(IMPLEMENT, prompt + decisions)
    Claude-->>Orch: output chứa SPEC_CHANGE_REQUIRED("đổi public API")
    Orch->>Bus: SPEC_CHANGE_REQUESTED (KHÔNG apply diff)
    Orch->>User: hỏi: chấp nhận đổi quyết định #13?
    alt User accept
        User-->>Orch: accept
        Orch->>DL: supersede(#13, new Decision)
        Orch->>Bus: DECISION_ACCEPTED
        Orch->>Claude: invoke(fix, prompt + decisions đã cập nhật)
    else User reject
        User-->>Orch: reject
        Orch->>Bus: DECISION_REJECTED
        Orch->>Claude: invoke(fix, "giữ nguyên #13")
    end
```

---

## 7C. Policy / Guardrail Engine

> **Không phải sandbox, MVP chưa làm security thật.** Đây là *điểm chặn kiến trúc*: mọi action trước khi thực thi phải qua Policy Engine để nhận Allow/Deny. MVP chỉ cần vài cờ boolean; giá trị là *có sẵn chỗ cắm* cho dangerous-command / filesystem / MCP / network permission sau này mà không sửa Orchestrator.

### 7C.1 — Vị trí trong luồng

```text
WorkflowEngine phát step
        ↓
Orchestrator dựng Action (agent invoke / shell / git / delete...)
        ↓
   ┌──────────────┐
   │ Policy Engine │  ← check(action, policy) → ALLOW | DENY(reason)
   └──────────────┘
        ↓ ALLOW                    ↓ DENY
   thực thi action          emit POLICY_DENIED → WAITING_FOR_USER
                            (không gọi agent, không chạy lệnh)
```

Điểm chặn đặt **một chỗ duy nhất** (trong Orchestrator, ngay trước khi thực thi bất kỳ side-effect nào) → không rải rác, dễ audit.

### 7C.2 — Data model & Module

```python
class PolicyAction(StrEnum):                     # loại action cần gác
    AGENT_INVOKE="agent_invoke"; SHELL="shell"; GIT_COMMIT="git_commit"
    GIT_PUSH="git_push"; DELETE="delete"; NETWORK="network"; WRITE_FILE="write_file"

class PolicyConfig(BaseModel):                   # đọc từ policy.yaml; mặc định an toàn (deny nguy hiểm)
    allow_git_commit: bool = False
    allow_git_push: bool = False
    allow_delete: bool = False
    allow_network: bool = False
    allow_shell: bool = True
    allow_write_file: bool = True
    # mở rộng sau: dangerous_commands: list[str], path_allowlist: list[str], mcp_permissions...

class PolicyDecision(BaseModel):
    action: PolicyAction; allowed: bool
    reason: str = ""                             # vì sao deny (hiển thị cho user)

class PolicyEngine:
    def __init__(self, config: PolicyConfig): ...
    def check(self, action: PolicyAction, *, context: dict | None = None) -> PolicyDecision: ...
```

`policy.yaml` (trong `.agent-loop/`):
```yaml
policy:
  allow_git_commit: false
  allow_git_push: false
  allow_delete: false
  allow_network: false
  allow_shell: true
  allow_write_file: true
```

### 7C.3 — Nguyên tắc thiết kế để "dễ mở rộng"

- **Enum + config tách rời logic:** thêm loại quyền = thêm `PolicyAction` + field trong `PolicyConfig`; `check()` mặc định *deny nếu không rõ* (fail-safe).
- **`context` mở:** `check(action, context={...})` nhận thêm dữ liệu (command string, path, host) để sau này thêm rule chi tiết (dangerous command, path allowlist) **không đổi chữ ký**.
- **Một điểm chặn:** Orchestrator luôn gọi `policy.check()` trước side-effect; thêm rule mới có hiệu lực toàn hệ thống ngay.
- **Deny = event, không phải exception nuốt lặng:** emit `POLICY_DENIED(action, reason)` → hiện trên TUI, vào Timeline, và chuyển `WAITING_FOR_USER` để user nới quyền hoặc bỏ qua.

### 7C.4 — State transition bổ sung

| Từ | Đến | Trigger | Guard | Hành động |
|---|---|---|---|---|
| * (trước side-effect) | WAITING_FOR_USER | policy_denied | `check()` trả DENY | emit `POLICY_DENIED(action, reason)`; **không** thực thi action |
| WAITING_FOR_USER | (state trước đó) | policy_overridden | user cho phép 1 lần / sửa policy | emit `POLICY_OVERRIDDEN`; thực thi lại action |

---

## 8. MVP Roadmap (hướng feature)

9 phase, mỗi phase là một lát cắt feature merge-được-độc-lập, luôn kèm test. Thứ tự tôn trọng chiều phụ thuộc: nền tảng (config/log) → I/O (runner/adapter) → lõi (state/session/workspace/artifact) → prompt → review loop → context → UI → agent thật → polish. Mỗi phase ~1–2h.

### Phase 1 — Project Skeleton · CLI · Config · Logging
- **Objective:** Bộ khung chạy được + nền tảng cross-cutting.
- **Deliverables:** `pyproject.toml` (deps + entry `agent-loop`), layout mục 2, `cli.py` (`--version`, `init`), `container.py` (composition root rỗng), `core/config.py` (`AppConfig` + `ConfigLoader` + defaults), logging ra `logs/agent-loop.log`. `agent-loop init` tạo `.agent-loop/` + `config.yaml` + copy `prompts/` mẫu.
- **Acceptance:** `agent-loop --version` in version; `init` tạo scaffold đầy đủ; load config round-trip; `ruff`/`mypy` pass.

### Phase 2 — Process Runner · Agent Adapter
- **Objective:** Lớp I/O ra agent, chạy offline được.
- **Deliverables:** `ports.py` (3 port), `infra/async_runner.py` (stream/timeout/cancel), `infra/agents/base_cli_adapter.py`, `codex_adapter`, `claude_adapter`, `fake_adapter`, capability set + `require()`.
- **Acceptance:** Runner test với `echo`/`sleep`/exit≠0, timeout kill, cancel không zombie; FakeAdapter phát chunk theo fixture; `require()` chặn Claude REVIEW / Codex IMPLEMENT.

### Phase 3 — State Machine · Session · Workspace · Artifacts
- **Objective:** Lõi domain + persistence + cổng filesystem.
- **Deliverables:** `domain/` (enums, models, events, state_machine, errors), `infra/persistence/` (JsonlEventStore, FileStateRepo atomic), `core/session_service.py`, `core/workspace.py` (WorkspaceManager: git/temp/logs/dirs), `core/artifact_manager.py` (version/timestamp/iteration/metadata).
- **Acceptance:** Phủ **mọi** transition hợp lệ + reject bất hợp lệ; append→read event đúng thứ tự; save→load session bằng nhau; snapshot atomic (cắt giữa chừng không hỏng); artifact lưu/nạp đúng version + iteration; mọi FS I/O đi qua WorkspaceManager.

### Phase 4 — Prompt Manager · Goal · Planning · Spec
- **Objective:** Prompt ra file + luồng Goal→Plan hoạt động.
- **Deliverables:** `prompts/*.md` (header YAML: id/version/role/vars), `core/prompt_manager.py` (render + version), luồng nhận Goal → Codex(PLAN) → parse Plan → lưu Spec/Plan artifact.
- **Acceptance:** Render prompt điền biến đúng; đổi wording không đụng `.py`; version prompt ghi vào event/artifact; Goal→Plan chạy với FakeAdapter ra Plan hợp lệ.

### Phase 5 — Review Loop · Checks
- **Objective:** Trọn vòng Implement→Checks→Review→Fix.
- **Deliverables:** `core/orchestrator.py`, `core/event_bus.py`, `core/check_runner.py` (ShellCheckRunner), `core/review_loop.py` (max iterations/retries), `core/instruction_queue.py` (drain ở ranh giới bước).
- **Acceptance:** Goal→Plan→Implement→Checks(pass)→Review(approved)→DONE với fake; checks fail → retry đúng số lần; CHANGES_REQUESTED lặp tới `max` rồi `WAITING_FOR_USER`; không vòng lặp vô hạn; instruction inject được merge đúng thời điểm; mọi event persist.

### Phase 6 — Context Manager · Rotate · Resume · Checkpoint
- **Objective:** Sống sót qua crash + xoay session.
- **Deliverables:** `core/context_manager.py` (assess/checkpoint/rotate/resume/verify), `core/agent_session.py` (AgentSessionRegistry), `SessionService.resume`, `agent-loop resume <id>`, `prompts/handoff.md` + `resume.md`.
- **Acceptance:** Rotate tạo window mới + seed handoff; kill giữa chừng rồi `resume` phục hồi đúng state từ event log; `verify()` phát hiện snapshot lệch event log; AgentSession theo dõi usage/health.

### Phase 7 — Textual UI · Timeline
- **Objective:** Giao diện + replay.
- **Deliverables:** `presentation/tui/view_model.py` (ViewModel + builder), `app.py`, `widgets.py` (StateBadge/TimelinePanel/ReviewPanel/ContextGauge/GoalInput), `core/timeline.py`.
- **Acceptance:** Nhập goal trong TUI; ViewModel cập nhật realtime (UI không subscribe event thô); prompt approve/continue/abort/inject ở `WAITING_FOR_USER`; Timeline replay đúng thứ tự từ event log.

### Phase 8 — Real Agents (Codex · Claude)
- **Objective:** Chạy với agent thật.
- **Deliverables:** Hoàn thiện parse output Codex/Claude (ưu tiên JSON mode), wire command qua `config.yaml`, contract test với fixtures output thật.
- **Acceptance:** Chạy `agent-loop` trong project mẫu ra DONE với agent thật (manual); parse resilient với output nhiễu; sai format → ERROR có thông báo rõ, không kẹt.

### Phase 9 — Polish
- **Objective:** Sẵn sàng dùng hằng ngày.
- **Deliverables:** README, end-to-end integration test (fake) trong CI, xử lý edge (working tree dirty, config thiếu, agent không cài), thông điệp lỗi thân thiện.
- **Acceptance:** Test suite xanh trong CI; cảnh báo khi git dirty; onboarding từ README chạy được ngay.

---

## 9. Technical Risks & Mitigation

| # | Rủi ro | Ảnh hưởng | Giảm thiểu |
|---|---|---|---|
| R1 | Output CLI agent không có cấu trúc / format đổi | Parse vỡ, workflow kẹt | Ưu tiên JSON output mode của agent; cô lập parse trong adapter; fallback text + schema-validate; contract test với fixtures |
| R2 | LLM phi-tất-định | Kết quả không lặp lại, khó test | Orchestrator giữ **deterministic**; coi output agent là *untrusted*, validate bằng Pydantic; FakeAdapter cho mọi test logic |
| R3 | Subprocess treo / deadlock stdout | UI đơ, hang | Async streaming + `timeout_s` + cancel; đọc stdout/stderr song song; backpressure qua async iterator |
| R4 | Vòng review/fix vô hạn | Tốn thời gian & token | `max_review_iterations`, `max_check_retries` → escalate `WAITING_FOR_USER`/`FAILED` (mục 6) |
| R5 | Crash giữa chừng → state hỏng | Mất tiến độ | Event append-only + snapshot atomic (temp+rename); resume replay từ event log |
| R6 | Agent sửa nhầm/nhiều file, khó undo | Mất code | Yêu cầu git repo sạch trước khi chạy; checkpoint = git snapshot (roadmap); MVP cảnh báo nếu working tree dirty |
| R7 | Vi phạm review rules (Claude review / Codex sửa) | Sai triết lý | Capability model + `require()` guard; prompt role-scoped; test khẳng định boundary |
| R8 | Ước lượng context/token thô | Rotate sai thời điểm | MVP heuristic (`ContextManager.assess`) + threshold config; kiến trúc chừa chỗ cắm signal thật (PTY) sau |
| R11 | Prompt trôi/không nhất quán giữa các phiên bản | Kết quả agent đổi khó truy vết | Prompt ra file có version (PromptManager); ghi `prompt_version` vào event/artifact để audit & reproduce |
| R12 | Artifact/filesystem ghi rải rác, race | Khó dọn, khó resume | Mọi I/O qua WorkspaceManager; ArtifactManager đặt tên có version/iteration; ghi atomic |
| R9 | Textual + asyncio + subprocess phức tạp | UI khó ổn định | Orchestrator headless, thuần event; TUI là subscriber; test orchestrator không cần TUI |
| R10 | Ước lượng thời gian milestone lạc quan | Trượt kế hoạch | Milestone nhỏ, độc lập, mỗi cái có acceptance rõ; FakeAdapter tách phụ thuộc agent thật |

---

## 10. Roadmap (sau MVP)

| Hạng mục | Mô tả | Đã chừa chỗ ở đâu |
|---|---|---|
| **Interactive PTY** | Chạy agent qua pseudo-terminal cho tương tác 2 chiều | Thêm `PtyProcessRunner` implement `ProcessRunner` — không đụng core |
| **Auto `/compact`** | Tự nén context khi gần đầy | `ContextManager.assess` đổi từ heuristic → signal thật (từ PTY); thêm action COMPACT + `compact.md` đã chừa |
| **Human Take Control** | User chen vào giữa phiên agent | `HumanInstructionQueue` + `WAITING_FOR_USER` + EventBus đã có; mở rộng input channel |
| **Conversation Graph** | Xem/branch lịch sử hội thoại | Event log đã là nguồn — build view/graph phía trên |
| **Metrics** | Token/time/iteration analytics | Cộng dồn từ event stream |
| **Multi-agent (>2)** | Nhiều Planner/Reviewer/Implementer | AgentAdapter + Capability đã tổng quát; đăng ký thêm adapter trong container |
| **Web UI** | Giao diện web thay/bổ sung TUI | Presentation tách biệt; thêm adapter web subscribe cùng EventBus |

---

## 11. Architecture Decisions

Mục này ghi lại *lý do* đằng sau thiết kế, *những gì cố tình KHÔNG làm* ở MVP, và *những gì trì hoãn*. Đọc mục này trước khi định "cải tiến" kiến trúc — nhiều thứ trông thiếu là do chủ đích.

### 11.1 — Vì sao chọn thiết kế hiện tại

| Quyết định | Lý do | Đánh đổi chấp nhận |
|---|---|---|
| **3 lớp (`domain`/`core`/`infra`) thay vì 5** | Tool cá nhân, 1 người đọc toàn bộ code. Tách `application` vs `ports` vs `presentation` rành mạch chỉ có giá trị khi nhiều team/nhiều impl. | Ranh giới core↔presentation ít cứng hơn; chấp nhận vì TUI vẫn chỉ đọc ViewModel. |
| **Chỉ 3 port (`AgentAdapter`, `ProcessRunner`, persistence)** | Đây là 3 seam thật sự có ≥2 impl hoặc gói I/O phi-tất-định (agent thật/fake, async/pty, jsonl/memory). Tạo interface cho phần còn lại là ceremony. | Đổi impl của collaborator concrete phải sửa call-site — nhưng điều đó gần như không xảy ra ở MVP. |
| **Event sourcing (`events.jsonl` = nguồn sự thật)** | Resume crash-safe, replay, audit, Timeline, Metrics đều free từ một event log. Snapshot chỉ để load nhanh. | Phải giữ event immutable + có `seq`; chi phí nhỏ so với lợi ích. |
| **FakeAdapter là công dân hạng nhất** | Toàn bộ orchestrator/TUI test được offline, deterministic — tách khỏi LLM phi-tất-định (R2). | Phải bảo trì fixtures song song với format agent thật. |
| **Prompt ra file `prompts/*.md` có version** | Prompt thay đổi nhiều & nhanh; tách khỏi code cho phép sửa wording không đụng logic, và ghi version vào event để audit "prompt nào tạo ra output nào". | Thêm một lần I/O + parse header; không đáng kể. |
| **WorkspaceManager là cổng FS duy nhất** | Mọi thao tác git/temp/patch/log gom một chỗ → dễ test (fake root), dễ thêm git-checkpoint sau, tránh path bừa bãi. | Một lớp gián tiếp mỏng; đổi lại kỷ luật FS. |
| **Orchestrator headless, TUI chỉ đọc ViewModel** | Test luồng không cần dựng UI (R9); sau này thêm Web UI chỉ là subscriber thứ hai. | Cần builder event→ViewModel; nhỏ. |
| **Capability model + `require()`** | Biến "Codex chỉ review / Claude chỉ implement" từ quy ước giấy thành ràng buộc *chạy được* + test được (R7). | — |

### 11.2 — Những gì cố tình KHÔNG làm ở MVP

- **Không có DI container/framework** — wiring thủ công trong `container.py`. Đủ cho ~15 module; framework DI là over-engineering.
- **Không abstraction cho CheckRunner/ConfigLoader/PromptManager/ArtifactManager** — chỉ 1 impl mỗi cái. Thêm Protocol khi (và chỉ khi) xuất hiện impl thứ hai.
- **Không chạy task song song** — thực thi tuần tự từng task (đề xuất Phụ lục B#5). Song song thêm race/ordering phức tạp mà chưa cần.
- **Không tự `/compact`, không PTY** — MVP dùng one-shot subprocess + heuristic context. Kiến trúc đã chừa `ProcessRunner` port + `compact.md` + `ContextManager.assess` để nâng cấp.
- **Không undo tự động** — MVP chỉ *cảnh báo* khi git dirty; git-checkpoint để undo là roadmap (R6).
- **Không network/DB/auth/multi-user** — ngoài phạm vi triết lý local-first.
- **Không tự sinh test coverage cho agent output phi cấu trúc** — dựa vào JSON mode + Pydantic validate + fixtures; không cố parse mọi định dạng text tự do.

### 11.3 — Những gì trì hoãn (và điều kiện kích hoạt)

| Trì hoãn | Kích hoạt lại khi | Đã chuẩn bị sẵn |
|---|---|---|
| PtyProcessRunner | Cần tương tác 2 chiều / auto-compact | `ProcessRunner` là port; thêm 1 impl |
| Auto `/compact` | Có signal context thật từ PTY | `ContextManager.assess` + action COMPACT + `compact.md` |
| Git checkpoint/undo | Agent bắt đầu sửa nhiều file rủi ro | `WorkspaceManager.checkpoint_commit` đã khai báo |
| Song song task | Plan có task độc lập & cần tốc độ | Orchestrator loop tách `execute(action)` — đổi thành `gather` |
| Multi-agent (>2) | Thêm Planner/Reviewer/Implementer | `AgentAdapter`+`Capability`+registry đã tổng quát |
| Web UI / Metrics / Conversation Graph | Sau khi luồng lõi ổn | Đều là subscriber/projection trên event log |

---

## Phụ lục A — Ví dụ `config.yaml`

```yaml
agents:
  codex:
    command: ["codex", "--json"]
    capabilities: [plan, split, review]
  claude:
    command: ["claude", "--print", "--output-format", "stream-json"]
    capabilities: [implement, test]

checks:
  - name: lint
    command: ["ruff", "check", "."]
    required: true
  - name: types
    command: ["mypy", "src"]
    required: true
  - name: tests
    command: ["pytest", "-q"]
    required: true

limits:
  max_review_iterations: 3
  check_timeout_s: 900
  max_check_retries: 2
  auto_accept_plan: false

context:
  rotate_after_events: 400
  checkpoint_after_events: 100

# Quy trình & guardrail tách file riêng (đều trong .agent-loop/):
#   workflow.yaml  → WorkflowEngine (thứ tự bước, data-driven — xem §7A)
#   policy.yaml    → PolicyEngine (allow/deny action — xem §7C)
#   decisions.jsonl→ DecisionLog (spec-freeze, append-only — xem §7B)
workflow_file: workflow.yaml
policy_file: policy.yaml
```

## Phụ lục B — Câu hỏi cần chốt trước khi code

1. Codex/Claude CLI thực tế: lệnh gọi + có `--json`/stream không? (quyết định độ khó R1)
2. "Diff" đưa cho Codex review lấy từ `git diff` hay agent tự report? (đề xuất: `git diff` — deterministic)
3. Checkpoint có dùng git (commit/stash tạm) làm cơ chế undo không? (đề xuất: có, giảm R6)
4. Ngưỡng rotate/context ban đầu (event count vs token ước lượng)?
5. MVP có cần chạy nhiều task song song hay tuần tự từng task? (đề xuất: tuần tự cho MVP)

---

## 12. Architecture Freeze

> **Kể từ mục này, kiến trúc được ĐÓNG BĂNG.** Toàn bộ quá trình coding chỉ *bám theo* tài liệu, không tiếp tục thay đổi kiến trúc. Mục đích: chấm dứt vòng lặp refactor-tài-liệu, chuyển sang thực thi.

### 12.1 — Phiên bản & ngày

| | |
|---|---|
| **Phiên bản kiến trúc** | `1.0-frozen` |
| **Ngày freeze** | 2026-07-22 |
| **Sau 2 vòng review** | Revision #1 (giảm over-engineering + 9 collaborator) · Revision #2 (Workflow Engine, Decision Log/Spec Freeze, Policy Engine) |
| **Trạng thái** | Sẵn sàng triển khai theo Roadmap mục 8 (Phase 1 → 9) |

### 12.2 — Các quyết định quan trọng (chốt cứng)

1. **3 lớp** `domain` → `core` → `infra` (+ `presentation`); dependency luôn hướng vào trong.
2. **Đúng 3 port** trong `ports.py`: `AgentAdapter`, `ProcessRunner`, `EventStore`/`StateRepository`. Không thêm port nào khác ở MVP.
3. **Event sourcing**: `events.jsonl` là nguồn sự thật duy nhất; `session.json` chỉ là snapshot phái sinh; Timeline/ViewModel/Metrics đều là projection.
4. **Workflow là dữ liệu** (`workflow.yaml`), không hard-code trong Orchestrator. WorkflowEngine quyết "bước nào", Orchestrator quyết "chạy ra sao".
5. **Spec Freeze qua DecisionLog**: Decision ACCEPTED là bất biến; agent muốn đổi phải raise `SPEC_CHANGE_REQUIRED` → user quyết, không tự sửa.
6. **Policy Engine là điểm chặn side-effect duy nhất**: mọi action qua `check()` trước khi thực thi; fail-safe (deny khi không rõ).
7. **Capability boundary chạy được**: Codex = {plan, split, review}; Claude = {implement, test}; enforce bằng `require()`.
8. **FakeAdapter hạng nhất**: toàn bộ luồng test offline deterministic, không phụ thuộc LLM thật.
9. **WorkspaceManager là cổng filesystem duy nhất**; ghi atomic (temp+rename).
10. **Orchestrator headless**; UI chỉ render ViewModel, không chứa business logic.

### 12.3 — KHÔNG thay đổi trong suốt MVP

- Số lớp và chiều phụ thuộc (không thêm lớp, không đảo chiều import).
- Số lượng và danh tính 3 port (không "tiện tay" tạo interface cho collaborator concrete).
- Vai trò bất biến: Orchestrator không review/không quyết kỹ thuật; Codex không sửa code; Claude không đổi Goal/Spec/Decision.
- Nguồn sự thật là event log (không thêm DB, không coi snapshot là chính).
- Không thêm component "lớn" mới (engine/manager/registry) ngoài những cái đã liệt kê ở §1.1.
- State machine mục 6 + nhánh bổ sung ở §7B.3/§7C.4 là tập transition hợp lệ đóng; thêm transition phải sửa bảng + test, coi như thay đổi có kiểm soát chứ không tùy tiện.

### 12.4 — CHỈ được triển khai sau MVP (đã chừa chỗ, không code bây giờ)

PtyProcessRunner · Auto `/compact` · Git checkpoint/undo · Song song task · Multi-agent (>2) · Web UI · Metrics · Conversation Graph · Dangerous-command / path-allowlist / MCP / network permission trong PolicyEngine. Điều kiện kích hoạt & chỗ chuẩn bị: xem §11.3 và mục 10.

### 12.5 — Quy trình đổi kiến trúc sau freeze (nếu bắt buộc)

Nếu trong lúc code phát hiện thiết kế sai *về bản chất* (không phải chi tiết impl): dừng lại, ghi một **Decision** mới vào tài liệu này (mục 11), nêu rõ lý do + ảnh hưởng, rồi mới sửa — thay vì âm thầm refactor. Chi tiết triển khai (đặt tên hàm, chia file nhỏ, thứ tự tham số...) **không** tính là đổi kiến trúc và được tự do quyết trong lúc code.

---

**HẾT — Kiến trúc `1.0-frozen`. Bắt đầu Phase 1 theo mục 8.**
