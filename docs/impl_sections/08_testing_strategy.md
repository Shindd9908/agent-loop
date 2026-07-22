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
