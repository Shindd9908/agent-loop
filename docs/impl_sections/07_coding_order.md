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
