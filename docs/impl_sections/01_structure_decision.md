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
