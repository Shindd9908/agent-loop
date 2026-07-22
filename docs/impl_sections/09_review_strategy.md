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
