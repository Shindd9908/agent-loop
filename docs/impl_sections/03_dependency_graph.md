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
