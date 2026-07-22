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
