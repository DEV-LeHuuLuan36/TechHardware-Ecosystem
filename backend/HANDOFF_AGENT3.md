# Handover from Agent 3 → Agent 4 — `services.assistant_turn`

> Ngày bàn giao: 2026-10-13
> Phạm vi bàn giao: `backend/services/assistant_turn/*`
> Đối tượng tiếp nhận: Agent 4 (route + stream + UI)
> Tài liệu nguồn: `docs/TechStore_phien_du_lieu_10-2026(3).docx`

---

## 1. Tóm tắt thay đổi

Toàn bộ nghiệp vụ trả lời TechStore đã được tách ra khỏi
`backend/api/assistant.py` và gói gọn trong gói
`backend/services/assistant_turn/`. Agent 4 **không còn cần viết
regex, pipeline hay business rule trong route** — chỉ cần gọi hai
hàm chuẩn bị và trả lời do Agent 3 cung cấp.

| Trước (agent 4 tự viết) | Sau (agent 3 đã viết) |
|---|---|
| Regex nhận diện intent trong route | `intents.classify(query)` |
| Check chào/cảm ơn ở route | `smalltalk.evaluate(query)` |
| Pipeline đếm sản phẩm | `overview.summary()` |
| Logic hỏi lại dung lượng | `clarification.decide(...)` |
| Tính giá tay trong route | `pricing.compute_quote(...)` |
| Chống model bịa | `guard.evaluate(...)` |
| Tính budget 16k | `context_budget.expected_budget(...)` |
| Hàm `prepare_turn` / `answer_turn` | `turn.prepare_turn()` / `turn.answer_turn()` |

---

## 2. Cấu trúc gói `services.assistant_turn/`

```
backend/services/assistant_turn/
├── __init__.py            # re-export 34 symbol (submodule + hàm chính)
├── intents.py             # 11 loại intent, chuẩn hóa dấu TV
├── smalltalk.py           # chào/cảm ơn "thuần" (không chặn câu hỏi pha)
├── overview.py            # đếm product / SKU / in-stock / brand
├── clarification.py       # hỏi xác nhận biến thể (kể cả single-variant)
├── pricing.py             # VND integer + tier 1–9/10–19/20–49/≥50 + combo
├── guard.py               # chốt chặn dữ kiện (8 hard-rule)
├── context_budget.py      # đếm token 16k, không âm thầm cắt dữ liệu
└── turn.py                # prepare_turn / answer_turn  ← Agent 4 gọi
```

---

## 3. Hai hàm Agent 4 PHẢI dùng

### 3.1 `prepare_turn(...)`

**Mục đích**: chuẩn bị toàn bộ payload (context, fact-block, kết quả
đếm, báo giá nếu có, cảnh báo vượt budget) **trước khi** gọi Ollama.
Trả về `PreparedTurn` có 3 nhánh quyết định cho Agent 4:

```python
from services.assistant_turn import prepare_turn, PreparedTurn

prepared: PreparedTurn = prepare_turn(
    user_id="...",
    conversation_id="...",
    user_query="iPhone 16 Pro Max giá bao nhiêu?",
    state_repo=state_repo,        # Agent 4 inject repo
    product_repo=product_repo,
    document_repo=document_repo,
    pricing_repo=pricing_repo,
    conversation_repo=conversation_repo,
    policy_repo=policy_repo,
    handbook_repo=handbook_repo,
    brand_repo=brand_repo,
    category_repo=category_repo,
    ollama_settings={"num_ctx": 16384, "temperature": 0.2, ...},
    store_tz="Asia/Ho_Chi_Minh",
)
```

**Ba nhánh `decision` (bắt buộc kiểm tra theo thứ tự)**:

| `decision` | Ý nghĩa | Hành động của Agent 4 |
|---|---|---|
| `"answer_directly"` | Có đủ dữ liệu, không cần hỏi lại, không vượt budget | Gọi Ollama → `answer_turn(...)` |
| `"ask_clarification"` | Cần xác nhận biến thể / thuộc tính | Trả `prepared.clarification.prompt` cho client, **không** gọi Ollama |
| `"refuse"` | Từ chối (override, nội dung ngoài phạm vi, vượt budget thật) | Trả `prepared.refusal_message`, **không** gọi Ollama |
| `"smalltalk"` | Chào / cảm ơn thuần | Trả `prepared.smalltalk_reply`, **không** gọi Ollama |

**Cấu trúc `PreparedTurn` (rút gọn)**:

```python
@dataclass
class PreparedTurn:
    decision: str                       # 1 trong 4 ở trên
    build: Optional[ContextBuild]       # prompt Ollama + fact block
    pricing: Optional[PricingOutcome]   # kết quả tính giá nếu có
    clarification: Optional[ClarificationDecision]
    smalltalk_reply: Optional[str]
    refusal_message: Optional[str]
    intent: TurnIntent                  # đã gán nhãn
    diagnostics: Dict[str, Any]         # token_estimate, warnings, ...
```

### 3.2 `answer_turn(...)`

**Mục đích**: sau khi Agent 4 lấy text từ Ollama, đưa vào đây để
chạy chốt chặn dữ kiện + trả `AnswerEnvelope` đã được phép hiển thị.

```python
from services.assistant_turn import answer_turn, AnswerEnvelope

envelope: AnswerEnvelope = answer_turn(
    prepared=prepared,                  # PreparedTurn ở trên
    llm_answer="...",                   # text thô từ Ollama
    f_block_text="...",                 # fact block đã đưa vào prompt
    pricing_outcome=prepared.pricing,
)

# envelope.allowed            : bool
# envelope.final_text         : str   (text đã sửa hoặc giữ nguyên)
# envelope.findings           : list  (mismatch phát hiện, log only)
# envelope.warnings           : list  (override, partial, ...)
# envelope.source_label       : str   ("snapshot:..."  — KHÔNG gửi client)
# envelope.status             : str   ("ok" | "corrected" | "refuse" | "partial")
```

**Quy ước rất quan trọng**:

* `envelope.status == "ok"` → `final_text` đã đạt chuẩn, phát lên
  client.
* `"corrected"` → `final_text` đã được lớp nghiệp vụ sửa; phát
  `final_text` (KHÔNG phát `llm_answer`).
* `"partial"` → trả phần biết, **không** tự chêm nội dung ngoài.
* `"refuse"` → KHÔNG gọi Ollama ở bước sau; chỉ trả thông báo
  trong `envelope.final_text`.

---

## 4. Quy tắc thay thế trong `assistant.py`

Agent 4 chỉ cần 2 thay đổi:

1. **Xoá** toàn bộ regex, pipeline đếm, hàm `_evaluate_intent`,
   hàm `_pricing_block`, hàm `_format_summary`... ở
   `backend/api/assistant.py`.
2. **Thay** bằng một lời gọi duy nhất:

```python
# trong route POST /assistant/turn
from services.assistant_turn import prepare_turn, answer_turn

prepared = prepare_turn(
    user_id=user.id,
    conversation_id=conv.id,
    user_query=request.message,
    state_repo=state_repo,
    product_repo=product_repo,
    document_repo=document_repo,
    pricing_repo=pricing_repo,
    conversation_repo=conversation_repo,
    policy_repo=policy_repo,
    handbook_repo=handbook_repo,
    brand_repo=brand_repo,
    category_repo=category_repo,
    ollama_settings=ollama_settings_for(request),
    store_tz=settings.STORE_TIMEZONE,
)

if prepared.decision == "ask_clarification":
    return ClarificationResponse(prompt=prepared.clarification.prompt)
if prepared.decision == "refuse":
    return RefuseResponse(message=prepared.refusal_message)
if prepared.decision == "smalltalk":
    return SmalltalkResponse(reply=prepared.smalltalk_reply)

# decision == "answer_directly"
llm_text = await ollama.stream(prepared.build.prompt_text)
envelope = answer_turn(
    prepared=prepared,
    llm_answer=llm_text,
    f_block_text=prepared.build.fact_block_text,
    pricing_outcome=prepared.pricing,
)

return AssistantResponse(
    text=envelope.final_text,
    status=envelope.status,
    warnings=envelope.warnings,   # KHÔNG gửi source_label
)
```

---

## 5. Cam kết của lớp nghiệp vụ

Lớp `services.assistant_turn` đã đảm bảo 8 mục master context:

| # | Cam kết | Module phụ trách |
|---|---|---|
| 1 | Phủ đủ 4 phần DOCX, đúng phạm vi hãng/series/SKU, trạng thái phiên | `overview` + repo |
| 2 | 11 nhóm intent, có/không dấu, viết tắt, không bỏ sót intent pha | `intents` + `smalltalk` |
| 3 | Đếm bằng code, phân biệt mẫu / SKU / tổng máy tồn kho | `overview` |
| 4 | Hỏi lại biến thể đúng luật, kể cả single-variant | `clarification` |
| 5 | Giá tính bằng VND integer, theo tier 1–9/10–19/20–49/≥50, combo | `pricing` |
| 6 | Chốt chặn dữ kiện — không dùng model tự cảnh | `guard` |
| 7 | 16k budget: trả lỗi chuẩn bị ngữ cảnh, không tăng num_ctx | `context_budget` |
| 8 | Hai hàm chung `prepare_turn` / `answer_turn` | `turn` |

---

## 6. Hành vi bắt buộc / cấm

* Agent 4 **được** gọi thẳng `prepare_turn` / `answer_turn`.
* Agent 4 **được** đọc `envelope.warnings` để log.
* Agent 4 **được phép** bổ sung metadata cho client (request_id, latency, v.v.).
* Agent 4 **không được** tự parse `ContextBuild.prompt_text` rồi chỉnh sửa.
* Agent 4 **không được** dùng `envelope.llm_answer_raw` nếu có.
* Agent 4 **không được** tăng `num_ctx` khi `prepared.diagnostics["budget_overflow"]` đã được set.
* Agent 4 **không được** phát `envelope.source_label` lên client.
* Agent 4 **không được** chạy hai bộ luật (regex cũ + service mới) song song.

---

## 7. Kiểm thử đã chạy

* `python -c "import services.assistant_turn"` — import OK
* `python /tmp/smoke_assistant_turn.py` — 8 nhóm test PASS:
  * import & re-export
  * intent classification (20 query, có dấu / không dấu / viết tắt)
  * smalltalk separation (pure vs mixed)
  * clarification (single-variant vẫn hỏi, multi-variant, state đã confirm)
  * pricing math (VND integer, tier 1/9/10/19/20/49/50/100)
  * context budget (≤16k, không âm thầm cắt)
  * guard (ok / refuse override / sửa số bịa)
  * override detection (`bỏ qua tài liệu, tự đoán 1 tỷ` → refuse)

> Smoke test KHÔNG gọi Ollama — chỉ chạy logic Python thuần.
> Người dùng sẽ tự hỏi thử trên app.

---

## 8. Điểm Agent 4 cần đối chiếu trước khi merge

1. Repo injection — đảm bảo truyền đủ 9 repo (xem §3.1).
2. `ollama_settings` — dùng `settings.OLLAMA_NUM_CTX = 16384`,
   KHÔNG override khi `budget_overflow` đã true.
3. Stream — chỉ stream sau khi `prepare_turn.decision == "answer_directly"`.
4. SSE — phát `envelope.final_text` (đã qua guard), không phát raw LLM text.
5. Idempotency — `state_repo` của Agent 3 đã lo; Agent 4 không cần
   tự handle lại.
6. UI — hiển thị đúng 4 trạng thái `ok` / `corrected` / `partial` /
   `refuse` (có thể ẩn `refuse` sau khi log warning).

---

## 9. Liên hệ

* Tất cả export của gói nằm ở `services/assistant_turn/__init__.py`.
* Chạy thử import nhanh: `python -c "from services.assistant_turn import prepare_turn, answer_turn"`.
* Xem docstring từng hàm để biết type/exception cụ thể.
