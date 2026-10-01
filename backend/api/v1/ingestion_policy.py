"""HTTP routes for bulk policy imports (price lists and discount policies).

Spec: docs/MASTER_CONTEXT_admin_portal_v2.md §5.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from datetime import datetime
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from core.rbac import Role, require_role
from repositories.policies import price_list_repo, discount_policy_repo
from services.ingestion import policy_importer
from services.policy_service import policy_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ingestion/policy", tags=["ingestion-policy"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class PolicyPreviewRow(BaseModel):
    title: str | None = None
    product_id: str | None = None
    category_id: str | None = None
    list_price: float | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    tiers: list[dict[str, Any]] | None = None
    notes: str | None = None
    product_ids: list[str] | None = None
    category_ids: list[str] | None = None


class PolicyPreviewResponse(BaseModel):
    kind: str
    filename: str
    file_size_bytes: int
    sha256: str
    row_count: int = 0
    preview_rows: list[dict[str, Any]] = Field(default_factory=list)
    row_errors: list[dict[str, str]] = Field(default_factory=list)
    detected_columns: list[str] = Field(default_factory=list)
    # opaque token echoed by /commit
    file_path: str | None = None


class PolicyImportRow(BaseModel):
    title: str
    product_id: str | None = None
    product_ids: list[str] | None = None
    category_ids: list[str] | None = None
    list_price: float | None = None
    effective_from: str
    effective_to: str | None = None
    tiers: list[dict[str, Any]] | None = None
    notes: str | None = None


class PolicyImportRequest(BaseModel):
    kind: str = Field(..., description='"price_list" | "discount_policy"')
    rows: list[PolicyImportRow]


class PolicyImportResponse(BaseModel):
    created: int = 0
    ids: list[str] = Field(default_factory=list)
    detail: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

ALLOWED_PRODUCT_EXT = {".xlsx", ".xls", ".csv"}
ALLOWED_PDF_EXT = {".pdf"}
ALLOWED_DOCX_EXT = {".docx"}


def _ext(name: str) -> str:
    return os.path.splitext(name or "")[1].lower()


def _save_tmp(upload: UploadFile) -> str:
    base = tempfile.gettempdir()
    target_dir = os.path.join(base, "policy_import")
    os.makedirs(target_dir, exist_ok=True)
    safe_name = upload.filename or "upload.bin"
    target = os.path.join(target_dir, f"{int(datetime.utcnow().timestamp())}_{safe_name}")
    with open(target, "wb") as out:
        while True:
            chunk = upload.file.read(64 * 1024)
            if not chunk:
                break
            out.write(chunk)
    return target


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(64 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/template")
async def download_policy_template(
    kind: str = Query(..., description='"price_list" or "discount_policy"'),
    format: str = Query("xlsx", description='"xlsx" or "docx"'),
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SALES_MANAGER, Role.SYSTEM_ADMIN)),
) -> Response:
    """Serve a downloadable template (Excel or Word) for the chosen kind.

    The template ships with 2 example rows so the FE test (and any
    human operator) can round-trip: download → fill in → upload → 0
    errors. Same auth model as the rest of the admin routes: SALES
    cannot reach this — they only have GET on /price-lists and
    /discount-policies for read-only browsing.
    """
    if kind not in {"price_list", "discount_policy"}:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "INVALID_KIND",
                "message": "kind must be 'price_list' or 'discount_policy'",
            },
        )
    fmt = (format or "xlsx").lower()
    if fmt == "xlsx":
        if kind == "price_list":
            data = policy_importer.build_price_list_template_excel()
        else:
            data = policy_importer.build_discount_template_excel()
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ext = "xlsx"
    elif fmt == "docx":
        if kind == "price_list":
            data = policy_importer.build_price_list_template_docx()
        else:
            data = policy_importer.build_discount_template_docx()
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ext = "docx"
    else:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "INVALID_FORMAT",
                "message": "format must be 'xlsx' or 'docx'",
            },
        )
    filename = f"{kind}_template.{ext}"
    return Response(
        content=data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/preview", response_model=PolicyPreviewResponse)
async def preview_policy_file(
    kind: str = Form(...),
    file: UploadFile = File(...),
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
) -> PolicyPreviewResponse:
    if kind not in {"price_list", "discount_policy"}:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "INVALID_KIND",
                "message": "kind must be 'price_list' or 'discount_policy'",
            },
        )

    safe_name = file.filename or "upload.bin"
    ext = _ext(safe_name)

    if ext in ALLOWED_PRODUCT_EXT:
        saved = _save_tmp(file)
        try:
            parsed = policy_importer.parse_policy_file(saved, kind=kind)
        except policy_importer.PolicyParseError as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "error_code": "PARSE_FAILED",
                    "message": str(exc),
                },
            ) from exc
    elif ext in ALLOWED_DOCX_EXT:
        saved = _save_tmp(file)
        try:
            parsed = policy_importer.parse_policy_word_rows(saved, kind=kind)
        except policy_importer.PolicyParseError as exc:
            raise HTTPException(
                status_code=400,
                detail={"error_code": "PARSE_FAILED", "message": str(exc)},
            ) from exc
    elif ext in ALLOWED_PDF_EXT:
        saved = _save_tmp(file)
        try:
            parsed = policy_importer.parse_policy_pdf_rows(saved, kind=kind)
        except policy_importer.PolicyParseError as exc:
            raise HTTPException(
                status_code=400,
                detail={"error_code": "PARSE_FAILED", "message": str(exc)},
            ) from exc
    else:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "INVALID_EXTENSION",
                "message": f"{safe_name}: must be .xlsx/.csv/.docx/.pdf",
            },
        )

    file.file.close()

    preview_rows: list[dict[str, Any]] = []
    for r in parsed.rows:
        if hasattr(r, "model_dump"):
            preview_rows.append(r.model_dump())
        elif hasattr(r, "__dict__"):
            preview_rows.append(vars(r))
        else:
            preview_rows.append(dict(r))

    return PolicyPreviewResponse(
        kind=parsed.kind,
        filename=safe_name,
        file_size_bytes=os.path.getsize(saved),
        sha256=_sha256(saved),
        row_count=parsed.row_count,
        preview_rows=preview_rows,
        row_errors=[e.to_dict() for e in parsed.row_errors],
        detected_columns=parsed.detected_columns,
        file_path=saved,
    )


@router.post(
    "/commit",
    response_model=PolicyImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def commit_policy_import(
    payload: PolicyImportRequest,
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
) -> PolicyImportResponse:
    if payload.kind not in {"price_list", "discount_policy"}:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "INVALID_KIND",
                "message": "kind must be 'price_list' or 'discount_policy'",
            },
        )
    if not payload.rows:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "EMPTY_IMPORT", "message": "no rows to import"},
        )

    created_ids: list[str] = []
    detail: list[dict[str, Any]] = []

    def _norm_dt(value: Any) -> str:
        """Render a date/datetime to a canonical yyyy-mm-dd string for hashing."""
        if value is None:
            return ""
        if isinstance(value, datetime):
            return value.date().isoformat()
        return str(value)

    for row in payload.rows:
        try:
            if payload.kind == "price_list":
                if not row.product_id or row.list_price is None:
                    detail.append({
                        "row_title": row.title,
                        "ok": False,
                        "reason": "missing required: product_id / list_price",
                    })
                    continue
                eff_from = _parse_iso(row.effective_from)
                eff_to = _parse_iso(row.effective_to) if row.effective_to else None

                # Idempotency: a row is considered a duplicate when an
                # existing price_list already has the same
                # (title, product_id, list_price, effective_from). The
                # ingest path is documented to NEVER overwrite an
                # Approved record; if a matching Approved record exists
                # the new row must remain a Draft (handled by the
                # service).
                pl_filter = {
                    "title": row.title,
                    "product_id": row.product_id,
                    "list_price": float(row.list_price),
                    "effective_from": eff_from,
                }
                existing_pl = await price_list_repo.get_one(pl_filter)
                if existing_pl:
                    detail.append({
                        "row_title": row.title,
                        "ok": True,
                        "id": str(existing_pl.get("id")),
                        "duplicate": True,
                    })
                    continue

                created = await policy_service.create_price_list(
                    title=row.title,
                    product_id=row.product_id,
                    list_price=float(row.list_price),
                    effective_from=eff_from,
                    effective_to=eff_to,
                    notes=row.notes,
                    actor=actor,
                )
                created_ids.append(str(created.get("_id") or created.get("id")))
                detail.append({"row_title": row.title, "ok": True, "id": created_ids[-1]})
            else:
                if not row.tiers:
                    detail.append({
                        "row_title": row.title,
                        "ok": False,
                        "reason": "missing required: tiers",
                    })
                    continue
                eff_from = _parse_iso(row.effective_from)
                eff_to = _parse_iso(row.effective_to) if row.effective_to else None

                # Idempotency for discount policies: dedup on the
                # fingerprint of (title, product_ids, category_ids,
                # tier-set, effective_from). The tier-set is
                # canonicalised to a stable string before being
                # hashed, so two rows with identical tiers (in any
                # order) collapse to the same fingerprint.
                tier_canon = "|".join(
                    sorted(
                        f"{int(t['min_qty'])}-"
                        f"{(int(t['max_qty']) if t.get('max_qty') is not None else '')}:"
                        f"{float(t['percent'])}"
                        for t in row.tiers
                    )
                )
                fp_src = "|".join([
                    row.title,
                    ",".join(sorted(row.product_ids or [])),
                    ",".join(sorted(row.category_ids or [])),
                    tier_canon,
                    _norm_dt(eff_from),
                ])
                fp = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()
                existing_dp = await discount_policy_repo.get_one({
                    "title": row.title,
                    "product_ids": sorted(row.product_ids or []),
                    "category_ids": sorted(row.category_ids or []),
                    "effective_from": eff_from,
                    "tiers_fingerprint": fp,
                })
                if existing_dp:
                    detail.append({
                        "row_title": row.title,
                        "ok": True,
                        "id": str(existing_dp.get("id")),
                        "duplicate": True,
                    })
                    continue

                tiers_payload = [{
                    "min_qty": int(t["min_qty"]),
                    "max_qty": (int(t["max_qty"]) if t.get("max_qty") is not None else None),
                    "percent": float(t["percent"]),
                } for t in row.tiers]
                created = await policy_service.create_discount_policy(
                    title=row.title,
                    product_ids=row.product_ids or [],
                    category_ids=row.category_ids or [],
                    tiers=tiers_payload,
                    effective_from=eff_from,
                    effective_to=eff_to,
                    actor=actor,
                )
                # Stamp the fingerprint so future re-imports match.
                await discount_policy_repo.update(
                    str(created.get("_id") or created.get("id")),
                    {"tiers_fingerprint": fp},
                )
                created_ids.append(str(created.get("_id") or created.get("id")))
                detail.append({"row_title": row.title, "ok": True, "id": created_ids[-1]})
        except Exception as exc:
            detail.append({
                "row_title": row.title,
                "ok": False,
                "reason": str(exc),
            })

    return PolicyImportResponse(
        created=sum(1 for d in detail if d.get("ok") and not d.get("duplicate")),
        ids=created_ids,
        detail=detail,
    )


def _parse_iso(value: str):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        # tolerate dd/mm/yyyy
        for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "INVALID_DATE",
                "message": f"unrecognised date format: {value!r}",
            },
        )