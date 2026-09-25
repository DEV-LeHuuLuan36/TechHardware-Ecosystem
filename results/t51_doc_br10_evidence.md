# T5.1 BR-10 — ca TÀI LIỆU, response body thật

## Bước 1 — POL-SI-BAC trên `tech_hardware_db`

`db.discount_policies.findOne({_id:"POL-SI-BAC"},{tiers:1})`:

```json
{
  "_id": "POL-SI-BAC",
  "tiers": [
    {"min_qty": 1,  "max_qty": 9,   "percent": 0.0},
    {"min_qty": 10, "max_qty": 19,  "percent": 5.0},
    {"min_qty": 20, "max_qty": 49,  "percent": 9.0},
    {"min_qty": 50, "max_qty": null,"percent": 13.0}
  ]
}
```

Bậc 20–49 = **9.0%**, khớp T2.1b và kịch bản demo.

## Bước 2 — ca TÀI LIỆU BR-10, response body thật

DB state ngay trước khi gọi API:

```
D v3: status=Superseded, version_id=6ab6685f9d17f15111d3ccb2
D v4: status=Approved,   version_id=6ab6685f9d17f15111d3ccb6
```

### `GET /api/v1/messages/6ab6685f9d17f15111d3ccb4/trace`

HTTP 200:

```json
{
  "message_id": "6ab6685f9d17f15111d3ccb4",
  "conversation_id": null,
  "user_id": "test-user-t51",
  "username": "sales_a",
  "query": "Chinh sach bao hanh iPhone?",
  "content": "Bao hanh 12 thang chinh hang.",
  "outcome": "OK",
  "context_build_id": "6ab6685f9d17f15111d3ccb5",
  "snapshot_version": 901,
  "snapshot_built_at": "2026-09-25T12:26:07",
  "included_doc_versions": [
    {
      "doc_id": "6ab6685f9d17f15111d3ccb1",
      "version_id": "6ab6685f9d17f15111d3ccb2",
      "version_no": 3,
      "title": "Chinh sach bao hanh T51",
      "token_count": 8,
      "status": "Approved"
    }
  ],
  "included_policy_versions": [],
  "product_data_hash": null,
  "mode": "FULL_CONTEXT",
  "token_budget": 13884,
  "tokens_used": 300,
  "build_latency_ms": 30,
  "llm_latency_ms": 100,
  "prompt_tokens": 300,
  "completion_tokens": 20,
  "citations": [
    {
      "source_type": "document",
      "source_id": "6ab6685f9d17f15111d3ccb1",
      "version_no": 3,
      "title": "Chinh sach bao hanh T51",
      "snippet": "Bao hanh 12 thang chinh hang.",
      "token_count": 8
    }
  ]
}
```

- `included_doc_versions[0].version_no = 3` (snapshot)
- DB live: v3 đã Superseded, v4 đã Approved → truy vết vẫn trả v3
- `status="Approved"` ở response là trạng thái lúc snapshot, không phải trạng thái hiện tại (đúng thiết kế BR-10)

### `GET /api/v1/assistant/messages/6ab6685f9d17f15111d3ccb4/citations`

HTTP 200:

```json
{
  "message_id": "6ab6685f9d17f15111d3ccb4",
  "citations": [
    {
      "source_type": "document",
      "source_id": "6ab6685f9d17f15111d3ccb1",
      "version_no": 3,
      "snippet_ref": "0",
      "excerpt": "Bao hanh 12 thang chinh hang.",
      "segment_count": null,
      "title": "Chinh sach bao hanh T51",
      "approved_at": "2026-09-25T12:26:07",
      "source_label": "Chinh sach bao hanh T51 � v3"
    }
  ]
}
```

- `version_no = 3`
- `excerpt = "Bao hanh 12 thang chinh hang."` ← nội dung v3, KHÔNG phải v4 (`"24 thang"` không xuất hiện)

## Kết luận

BR-10 thỏa mãn: message cũ (đã build context từ D v3) vẫn truy vết về D v3, dù v4 đã được duyệt và v3 đã thành Superseded.
