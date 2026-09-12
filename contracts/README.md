# IPKSA — Data Contracts (frozen)

Thư mục này chứa các **hợp đồng dữ liệu bất biến** mà mọi thành phần trong hệ thống
(Ngăn xếp: React/TS frontend, Python FastAPI backend, MongoDB, Jupyter notebook thực nghiệm)
phải tuân thủ khi trao đổi thông tin về tri thức và câu trả lời của trợ lý.

## Tại sao cần thư mục riêng

Hai file JSON Schema ở đây là **Source of Truth** cho hình dạng dữ liệu. Lý do:

1. **Liên ngôn ngữ.** Backend dùng Python/Pydantic, frontend dùng TS, notebook thực
   nghiệm dùng Python. JSON Schema là định dạng duy nhất có validator cho cả ba
   (`jsonschema` cho Python, `ajv` cho TS).
2. **Tách hợp đồng khỏi implementation.** Pydantic model ở backend có thể đổi tên
   trường, có alias, có default; nhưng hợp đồng với frontend và notebook thì không.
3. **Subagent `llm-contract-verifier` kiểm tra được.** Nó sinh 20 truy vấn ngẫu
   nhiên, gọi `/api/assistant/ask`, rồi đối chiếu response với
   `assistant_ask_response.schema.json`. Lệch là fail.

## Hai hợp đồng

### `knowledge_snapshot.schema.json`

Chứa **hai definition** trong cùng file:

- `KnowledgeSnapshot` — ảnh chụp toàn bộ kho tri thức đã được phê duyệt tại một
  thời điểm. Tương ứng với collection `knowledge_snapshots` trong MongoDB
  (`PHAN_TICH_THIET_KE_v2.md` §6.2).
- `ContextBuild` — bản ghi cho biết chính xác khối ngữ cảnh nào đã được lắp ráp
  cho một câu trả lời cụ thể. Tương ứng với collection `context_builds`.

**Ràng buộc tuyệt đối được encode trong schema:**

| Trường | Ràng buộc | Nguồn |
| --- | --- | --- |
| `KnowledgeSnapshot.included_doc_versions` | chỉ chứa `DocumentVersion` trạng thái `Approved` và đang hiệu lực | BR-03 |
| `KnowledgeSnapshot.included_policy_versions` | chỉ chứa `DiscountPolicy` đang hiệu lực | BR-06 |
| `KnowledgeSnapshot.total_tokens` | đo bằng tokenizer Llama-3.1 | T0.1a |
| `ContextBuild.tokens_used` | `≤ 13884` (NFR-05 tuyệt đối) | NFR-05, BR-11 |
| `ContextBuild.segments[].version_no` | không null với `source_type ∈ {document, policy}` | BR-10 |
| `ContextBuild.segments` (DOS_RAG) | `original_order_index` phải tăng dần sau sắp xếp lại | §7.3.1 |

### `assistant_ask_response.schema.json`

Response bắt buộc của `POST /api/assistant/ask`. Frontend CitationPanel và History
đọc trực tiếp từ JSON này (sau khi backend serialize xong).

**7 trường bắt buộc** (theo `TASKLIST.md` T0.2):
`answer`, `citations[]`, `context_build_id`, `outcome`, `latency_ms`, `mode`, `snapshot_version`.

**4 giá trị `outcome`:**

| Outcome | Ý nghĩa | Khi nào xảy ra |
| --- | --- | --- |
| `OK` | Trả lời sạch, có căn cứ | Luồng chính §5.3 |
| `NO_DATA` | Không có dữ liệu đã duyệt, **không gọi LLM** | BR-08 (luồng thay thế 3a) |
| `FALLBACK` | LLM không khả dụng, trả Rule Engine only | NFR-12 (luồng ngoại lệ 6a) |
| `CORRECTED` | Post-Validator thay số do LLM bịa | BR-07, §7.4 |

## Quy tắc sửa schema

**CẢNH BÁO:** hai file JSON Schema này là **hợp đồng bất biến** cho đến hết vòng
đời khoá luận. Mọi thay đổi phải:

1. Thông báo trong issue tracker, có phản hồi đồng ý từ **cả 3 thành viên** trong
   `PHAN_TICH_THIET_KE_v2.md` §13.
2. Cập nhật **đồng thời** tất cả consumer (backend Python, frontend TS, notebook).
3. Cập nhật `contracts/examples/*.json` để chạy lại được validator.
4. Ghi rõ lý do trong commit message.

Lý do giữ bất biến: T0.2 phải xong trước T0.1a (đếm token thật), và sau T3.1
mọi test của `llm-contract-verifier` đều tham chiếu schema này. Sửa giữa chừng
là phá hợp đồng, làm vô hiệu các bài đo Tuần 10.

## Cách dùng nhanh

### Python (backend)

```python
import json
from jsonschema import validate, ValidationError
from pathlib import Path

schema = json.loads(Path("contracts/assistant_ask_response.schema.json").read_text())

# Khi viết response từ /api/assistant/ask:
response = {
    "answer": "...",
    "citations": [...],
    # ...
}
validate(instance=response, schema=schema)  # raise nếu lệch
```

### TypeScript (frontend)

```ts
import Ajv from "ajv";
import schema from "../../../contracts/assistant_ask_response.schema.json";

const ajv = new Ajv({ allErrors: true, strict: true });
const validate = ajv.compile(schema);
if (!validate(response)) {
  console.error(validate.errors);
}
```

### Notebook thực nghiệm

```python
# experiments/TN-01.ipynb
import json
from jsonschema import validate
schema = json.loads(open("contracts/assistant_ask_response.schema.json").read())
for resp in collected_responses:
    validate(resp, schema)  # mỗi response phải pass
```

## Kiểm chứng

```bash
# Từ thư mục gốc repo
python scripts/validate_contracts.py
```

Script chạy 4 nhóm test: schema parse, example hợp lệ, example âm (ví dụ
`tokens_used=15000` phải fail), response thiếu trường bắt buộc phải fail.

## Lịch sử thay đổi

| Ngày | Người | Thay đổi |
| --- | --- | --- |
| 2026-09-13 | agent | Khởi tạo hai schema + 5 file example + validator. T0.2. |