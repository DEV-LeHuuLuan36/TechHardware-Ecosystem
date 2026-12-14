"""Natural-language clarification questions for the Sales assistant.

The Sales Web client no longer renders option boxes, so every
clarification the assistant asks must read like a normal Vietnamese
question. The candidate values always come from the catalogue rows the
resolver already loaded, never from a hardcoded product list.

The builders here are generic: they take the names / variant attributes
that the pipeline resolved and phrase them as a question.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

_MAX_NAMES = 6


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _join_names(names: Iterable[str]) -> str:
    kept = [n for n in (_clean(x) for x in names) if n]
    if not kept:
        return ""
    if len(kept) <= _MAX_NAMES:
        return ", ".join(kept)
    return ", ".join(kept[:_MAX_NAMES]) + f" và {len(kept) - _MAX_NAMES} dòng khác"


def product_line_question(names: Iterable[str], *, subject: str = "") -> str:
    """Ask which product line the user means, naming the real rows."""
    listed = _join_names(names)
    lead = f"Anh/chị đang muốn hỏi {subject} " if subject else "Anh/chị đang muốn hỏi dòng máy nào "
    if not listed:
        return (
            "Anh/chị cho em biết tên dòng máy cụ thể (ví dụ kèm dung lượng) "
            "để em tra đúng biến thể nhé."
        )
    return (
        f"{lead}ạ? Trong dữ liệu hiện tại em có: {listed}. "
        "Anh/chị chọn giúp em tên dòng máy nhé."
    )


def variant_question(
    *,
    field_name: str,
    product_name: str = "",
    candidates: Optional[list[dict[str, Any]]] = None,
) -> str:
    """Ask for the missing variant attribute, listing real values."""
    rows = list(candidates or [])
    storages: list[str] = []
    colors: list[str] = []
    for row in rows:
        storage = _clean(row.get("storage"))
        color = _clean(row.get("color"))
        if storage and storage != "—" and storage not in storages:
            storages.append(storage)
        if color and color != "—" and color not in colors:
            colors.append(color)

    who = f" của {product_name}" if product_name else ""
    if field_name == "storage":
        if not storages:
            # No storage dimension in the source rows: never ask about GB.
            return (
                "Anh/chị cho em biết thêm đặc điểm để em tra đúng "
                f"biến thể{who} nhé."
            )
        return (
            f"Anh/chị muốn hỏi bản dung lượng nào{who} ạ? "
            f"Hiện có: {', '.join(storages)}. Anh/chị cho em biết dung lượng nhé."
        )
    if field_name == "color":
        if not colors:
            return (
                f"Anh/chị cho em biết màu{who} cần hỏi "
                "để em tra đúng biến thể nhé."
            )
        return (
            f"Anh/chị muốn bản màu nào{who} ạ? "
            f"Hiện có: {', '.join(colors)}. Anh/chị cho em biết màu nhé."
        )
    pairs = [
        f"{_clean(r.get('storage')) or '—'} · {_clean(r.get('color')) or '—'}"
        for r in rows
    ]
    pairs = [p for p in pairs if p.strip(" ·")]
    if pairs:
        return (
            f"Anh/chị cho em biết thêm đặc điểm để chọn đúng phiên bản{who} ạ? "
            f"Hiện có: {', '.join(pairs[:_MAX_NAMES])}."
        )
    return (
        f"Anh/chị cho em biết thêm đặc điểm (dung lượng hoặc màu){who} "
        "để em chọn đúng biến thể nhé."
    )


def no_match_question(
    *,
    product_name: str = "",
    given: str = "",
    available: Iterable[str] = (),
) -> str:
    """Tell the user the requested attribute does not exist."""
    who = f" của {product_name}" if product_name else ""
    opts = _join_names(available)
    detail = f" Hiện có: {opts}." if opts else ""
    asked = f"“{given}”" if given else "thông tin vừa gửi"
    return (
        f"{asked} không khớp biến thể nào{who} trong dữ liệu hiện tại.{detail} "
        "Anh/chị cho em biết lựa chọn đúng giúp em nhé."
    )


def qty_request_text(*, product_name: str = "", variant_label: str = "") -> str:
    """Ask how many units the customer wants for a pinned variant."""
    who = f" {variant_label}" if variant_label else (
        f" {product_name}" if product_name else ""
    )
    return f"Anh/chị muốn báo giá bao nhiêu chiếc{who} ạ?"


__all__ = [
    "no_match_question",
    "product_line_question",
    "qty_request_text",
    "variant_question",
]
