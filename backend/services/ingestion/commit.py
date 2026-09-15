"""Ingestion persistence layer (T1.2b).

Responsibilities
----------------
- Turn a preview-approved batch into real rows. For ``kind=products``,
  upsert by ``sku`` (idempotent) and append/update variants by
  ``variant_sku``.
- For ``kind=document_pdf | document_docx`` write a single
  ``DocumentVersion`` in ``Draft`` status, going through the existing
  ``DocumentLifecycleService`` so the BR-02/BR-09 guarantees of T1.2
  are preserved.
- Optionally fast-track the lifecycle to ``Approved`` for SYSTEM_ADMIN
  callers who pass ``decision="approve"``. This is the ONLY case where
  ingestion bypasses the approval queue, and it is gated by RBAC.

Nothing here writes to disk beyond the file the API layer received as
upload; the commit step is purely a DB transaction.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from core.rbac import Role
from repositories.categories import category_repo
from repositories.products import product_repo
from schemas.ingestion import (
    IngestionCommitRequest,
    IngestionCommitResponse,
)

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.utcnow()


class IngestionCommitError(Exception):
    """Raised on commit-time validation failures the operator must fix
    (e.g. unknown category_slug). Caught by the router and turned into
    HTTP 422."""


async def commit_products(
    payload: IngestionCommitRequest, *, actor: Dict[str, Any]
) -> IngestionCommitResponse:
    """Persist a product preview batch. Idempotent on ``sku`` + ``variant_sku``."""
    if payload.kind != "products":
        raise IngestionCommitError(
            f"commit_products called with kind={payload.kind!r}"
        )

    # --- 1. Validate every category_slug exists (commit-time only). -------
    slug_to_id: Dict[str, str] = {}
    detail: List[Dict[str, Any]] = []
    skipped = 0
    updated = 0

    # Pre-resolve all referenced categories in one round trip each.
    for row in payload.products:
        if row.category_slug not in slug_to_id:
            cat = await category_repo.get_by_slug(row.category_slug)
            if not cat:
                detail.append({
                    "sku": row.sku,
                    "status": "skipped",
                    "reason": f"unknown category_slug {row.category_slug!r}",
                })
                skipped += 1
                continue
            slug_to_id[row.category_slug] = cat["id"]

    # Group rows by sku for idempotent merging.
    by_sku: Dict[str, List[Any]] = {}
    for row in payload.products:
        if row.sku not in {d["sku"] for d in detail if d.get("status") == "skipped"}:
            by_sku.setdefault(row.sku, []).append(row)

    for sku, rows in by_sku.items():
        first = rows[0]
        category_id = slug_to_id.get(first.category_slug)
        if not category_id:
            detail.append({
                "sku": sku, "status": "skipped",
                "reason": "category resolution failed",
            })
            skipped += 1
            continue

        # Variants list (deduplicated by variant_sku)
        variants_by_key: Dict[str, Dict[str, Any]] = {}
        warranty: Optional[Dict[str, Any]] = None
        accessory_fits: List[str] = []
        for r in rows:
            if r.variant_sku:
                variants_by_key[r.variant_sku] = {
                    "variant_sku": r.variant_sku,
                    "storage": None, "color": None, "region": None,
                    "price": r.price or 0.0,
                    "stock_qty": r.stock_qty or 0,
                }
            if r.warranty_months:
                warranty = {
                    "months": r.warranty_months,
                    "type": r.warranty_type or "ChinhHang",
                    "conditions_doc_id": None,
                }
            if r.accessory_fits:
                accessory_fits = list(
                    dict.fromkeys(accessory_fits + r.accessory_fits)
                )

        product = {
            "name": first.name,
            "slug": first.sku.lower(),
            "category_id": category_id,
            "brand": first.brand,
            "sku": first.sku,
            "model_family": first.model_family,
            "status": first.status or "Active",
            "variants": list(variants_by_key.values()),
            "accessory_fits": accessory_fits,
            "specs": [],
            "short_desc": first.short_desc,
            "description": first.description,
            "images": [],
            "thumbnail": None,
            "warranty": warranty,
            "is_featured": False,
            "updated_at": _now(),
        }

        existing = await product_repo.collection.find_one({"sku": sku})
        if existing:
            await product_repo.collection.update_one(
                {"_id": existing["_id"]}, {"$set": product}
            )
            detail.append({"sku": sku, "status": "updated"})
            updated += 1
        else:
            product["created_at"] = _now()
            await product_repo.collection.insert_one(product)
            detail.append({"sku": sku, "status": "created"})

    return IngestionCommitResponse(
        updated_products=updated,
        skipped_products=skipped,
        detail=detail,
    )


async def commit_document(
    payload: IngestionCommitRequest,
    *,
    actor: Dict[str, Any],
    content_text: str,
    token_count: int,
    file_path: Optional[str],
    file_size: int,
) -> IngestionCommitResponse:
    """Persist a document preview through DocumentLifecycleService.

    Returns a populated ``IngestionCommitResponse``. The lifecycle
    service handles lifecycle state machine (Draft → ... → Approved);
    if ``payload.decision == 'approve'`` and the actor is SYSTEM_ADMIN,
    we promote the Draft straight to Approved *through* the same
    lifecycle service used by the manual UI flow — never bypassing
    it.
    """
    from services.document_lifecycle import document_lifecycle_service

    create = (
        await document_lifecycle_service.create_document_with_first_version(
            title=payload.title or payload.filename,
            file_type=(
                "pdf" if payload.kind == "document_pdf" else "docx"
            ),
            group_id=None,
            content_text=content_text,
            file_path=file_path,
            file_size=file_size,
            actor=actor,
        )
    )
    document = create["document"]
    version = create["version"]
    version_id = version["id"]
    document_id = document["id"]

    detail = [{
        "document_id": document_id,
        "version_id": version_id,
        "status": "Draft",
        "version_no": version["version_no"],
        "token_count": version["token_count"],
    }]

    if payload.decision == "approve":
        if actor.get("role") != Role.SYSTEM_ADMIN.value:
            raise IngestionCommitError(
                "Only SYSTEM_ADMIN may decide='approve' during ingestion"
            )
        # submit → approve (lifecycle stays uniform)
        await document_lifecycle_service.submit_for_approval(
            document_id=document_id,
            version_id=version_id,
            actor=actor,
        )
        updated = await document_lifecycle_service.approve_or_reject(
            document_id=document_id,
            version_id=version_id,
            decision="approve",
            note=None,
            actor=actor,
        )
        detail[0]["status"] = updated["status"]

    return IngestionCommitResponse(
        created_documents=1,
        created_versions=1,
        version_ids=[version_id],
        doc_ids=[document_id],
        detail=detail,
    )
