"""Verified identity for the sales assistant.

Single source for name/creator answers so greeting branches never invent them.
"""
from __future__ import annotations

ASSISTANT_NAME = "Trợ lý bán hàng Tech Store"
ASSISTANT_ROLE = "trợ lý bán hàng của Tech Store"
ASSISTANT_CREATOR = "đội ngũ Tech Store"

# Capabilities are stated once here so the greeting / capability answers
# never drift from the catalogue the assistant can actually query.
ASSISTANT_CAPABILITIES: tuple[str, ...] = (
    "tra cứu sản phẩm theo hãng, dòng máy, mẫu và phụ kiện",
    "báo giá theo dung lượng, màu và số lượng, kèm chiết khấu và tồn kho",
    "tra cứu tồn kho, chính sách bảo hành và điều kiện đổi trả",
    "so sánh các phương án theo giá và thông số",
)


def capability_answer() -> str:
    """Describe what the assistant can do, from the configured list."""
    items = "; ".join(ASSISTANT_CAPABILITIES)
    return (
        f"Mình là {ASSISTANT_NAME} — {ASSISTANT_ROLE}. "
        f"Mình hỗ trợ: {items}. "
        "Anh/chị cần hỏi sản phẩm, giá, tồn kho hay bảo hành ạ?"
    )
