"""DOCX session model and persistence service (mục 3, 4, 5).

A "session" is one upload of a catalogue DOCX. The session goes
through a lifecycle: ``PendingApproval`` -> ``Approved`` (becomes
``Current``) or ``Rejected``. While pending, the staging payload
sits on the session row; nothing else in the DB is touched. When
the session is approved the data is applied atomically.

Invariants (mục 4 of the master doc):

- at most one ``Current`` session and one ``PendingApproval`` session
  in the system at any time;
- applying a session is idempotent — re-applying the same payload
  must not duplicate rows;
- the previous Current session becomes ``Superseded`` (not deleted);
- every stage transition is recorded in ``audit_logs``.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from zoneinfo import ZoneInfo
from bson import ObjectId
from core.database import get_database

from .reader import (
    CatalogueData,
    ComboRow,
    DiscountTier,
    GuideRow,
    OtherDocRow,
    PolicyRow,
    ProductRow,
    VariantRow,
)

logger = logging.getLogger(__name__)

STATUS_PENDING = "PendingApproval"
STATUS_APPROVED = "Approved"
STATUS_CURRENT = "Current"
STATUS_SUPERSEDED = "Superseded"
STATUS_REJECTED = "Rejected"
STATUS_FAILED = "Failed"

ALL_STATUSES = (
    STATUS_PENDING,
    STATUS_APPROVED,
    STATUS_CURRENT,
    STATUS_SUPERSEDED,
    STATUS_REJECTED,
    STATUS_FAILED,
)


def _utcnow() -> datetime:
    return datetime.utcnow()


def _hcm_now() -> datetime:
    """Current time in Asia/Ho_Chi_Minh timezone."""
    return datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))


def _generate_version_code(session_no: int, *, created_at: datetime) -> str:
    """Generate stable PB-YYYYMMDD-HHmmss-NNNN code.

    Uses the record's ``created_at`` timestamp (already stored in UTC
    on the document) converted to Asia/Ho_Chi_Minh for display.
    This code is stable across reloads, approvals, rejections and
    exports — it never changes after creation.
    """
    hcm = created_at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
    date_str = hcm.strftime("%Y%m%d")
    time_str = hcm.strftime("%H%M%S")
    return f"PB-{date_str}-{time_str}-{session_no:04d}"


def _oid(value: Any) -> Optional[ObjectId]:
    if value is None:
        return None
    if isinstance(value, ObjectId):
        return value
    try:
        return ObjectId(str(value))
    except Exception:
        return None


class SessionRepository:
    """Thin wrapper around the ``docx_sessions`` collection."""

    def __init__(self) -> None:
        self.collection_name = "docx_sessions"

    @property
    def collection(self):
        return get_database()[self.collection_name]

    async def get_by_id(self, session_id: str) -> Optional[Dict[str, Any]]:
        oid = _oid(session_id)
        if oid is None:
            return None
        doc = await self.collection.find_one({"_id": oid})
        if doc is None:
            return None
        doc["id"] = str(doc["_id"])
        return doc

    async def list_all(self, *, limit: int = 100) -> List[Dict[str, Any]]:
        cursor = (
            self.collection.find({})
            .sort("created_at", -1)
            .limit(limit)
        )
        out: List[Dict[str, Any]] = []
        async for d in cursor:
            d["id"] = str(d["_id"])
            out.append(d)
        return out

    async def find_current(self) -> Optional[Dict[str, Any]]:
        doc = await self.collection.find_one({"status": STATUS_CURRENT})
        if doc is None:
            return None
        doc["id"] = str(doc["_id"])
        return doc

    async def find_pending(self) -> Optional[Dict[str, Any]]:
        doc = await self.collection.find_one({"status": STATUS_PENDING})
        if doc is None:
            return None
        doc["id"] = str(doc["_id"])
        return doc

    async def create(self, data: Dict[str, Any]) -> Dict[str, Any]:
        if "_id" not in data:
            data["_id"] = ObjectId()
        data["created_at"] = data.get("created_at") or _utcnow()
        await self.collection.insert_one(data)
        return await self.get_by_id(str(data["_id"]))

    async def update(self, session_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        oid = _oid(session_id)
        if oid is None:
            return None
        await self.collection.update_one({"_id": oid}, {"$set": fields})
        return await self.get_by_id(session_id)

    async def next_session_no(self) -> int:
        cursor = self.collection.find({}, projection={"session_no": 1})
        max_no = 0
        async for d in cursor:
            try:
                max_no = max(max_no, int(d.get("session_no") or 0))
            except (TypeError, ValueError):
                continue
        return max_no + 1


session_repo = SessionRepository()


class SessionError(Exception):
    """Raised for business-rule violations. Carries a code+message."""

    def __init__(self, code: str, message: str, *, http_status: int = 400, detail: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.detail = detail


def _safe_str(value: Any, *, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _count_summary(data: CatalogueData) -> Dict[str, int]:
    return {
        "products": sum(len(p.variants) for p in data.products),
        "product_groups": len(data.products),
        "guides": len(data.guides),
        "policies": len([p for p in data.policies if not p.is_discount]),
        "discount_tiers": len(data.discount_tiers),
        "combos": len(data.combos),
        "others": len(data.others),
        "images": len(data.images),
    }


def _data_to_dict(data: CatalogueData) -> Dict[str, Any]:
    def _variant(v: VariantRow) -> Dict[str, Any]:
        return {
            "sku": v.sku,
            "product_name": v.product_name,
            "brand": v.brand,
            "category": v.category,
            "list_price": float(v.list_price or 0.0),
            "product_code": v.product_code,
            "series": v.series,
            "storage": v.storage,
            "color": v.color,
            "region": v.region,
            "promo_price": (
                float(v.promo_price) if v.promo_price is not None else None
            ),
            "promo_from": _iso(v.promo_from),
            "promo_to": _iso(v.promo_to),
            "stock": v.stock,
            "sale_status": v.sale_status,
            "warranty_months": v.warranty_months,
            "screen": v.screen,
            "chip": v.chip,
            "ram": v.ram,
            "camera_rear": v.camera_rear,
            "battery": v.battery,
            "fast_charging": v.fast_charging,
            "os": v.os,
            "extra_attrs": dict(v.extra_attrs or {}),
        }

    def _product(p: ProductRow) -> Dict[str, Any]:
        return {
            "product_code": p.product_code,
            "variants": [_variant(v) for v in p.variants],
            "series": p.series,
            "category": p.category,
            "brand": p.brand,
            "warranty_months": p.warranty_months,
            "extra_attrs": dict(p.extra_attrs or {}),
        }

    def _guide(g: GuideRow) -> Dict[str, Any]:
        return {"title": g.title, "scope": g.scope,
                "sections": dict(g.sections or {})}

    def _policy(p: PolicyRow) -> Dict[str, Any]:
        return {
            "title": p.title,
            "scope": p.scope,
            "content": p.content,
            "is_discount": bool(p.is_discount),
            "discount_min_qty": p.discount_min_qty,
            "discount_max_qty": p.discount_max_qty,
            "discount_percent": p.discount_percent,
        }

    def _tier(t: DiscountTier) -> Dict[str, Any]:
        return {
            "min_qty": int(t.min_qty),
            "max_qty": t.max_qty,
            "percent": float(t.percent),
        }

    def _combo(c: ComboRow) -> Dict[str, Any]:
        return {
            "main": c.main,
            "accessory": c.accessory,
            "percent": float(c.percent),
            "effective_from": _iso(c.effective_from),
            "effective_to": _iso(c.effective_to),
        }

    def _other(o: OtherDocRow) -> Dict[str, Any]:
        return {"title": o.title, "content": o.content}

    return {
        "session_name": data.session_name,
        "session_date": _iso(data.session_date),
        "session_author": data.session_author,
        "session_notes": data.session_notes,
        "products": [_product(p) for p in data.products],
        "guides": [_guide(g) for g in data.guides],
        "policies": [_policy(p) for p in data.policies],
        "discount_tiers": [_tier(t) for t in data.discount_tiers],
        "combos": [_combo(c) for c in data.combos],
        "others": [_other(o) for o in data.others],
        "has_discount_section": bool(data.has_discount_section),
        "has_combo_section": bool(data.has_combo_section),
        "images": [
            {
                "sku": img.sku,
                "extension": img.extension,
                "mime_type": img.mime_type,
                "raw_alt": img.raw_alt,
                "source_index": img.source_index,
            }
            for img in data.images
        ],
    }


def _iso(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str):
        return value
    return str(value)


def _dict_to_data(payload: Dict[str, Any]) -> CatalogueData:
    def _v(d: Dict[str, Any]) -> VariantRow:
        return VariantRow(
            sku=d.get("sku", "") or "",
            product_name=d.get("product_name", "") or "",
            brand=d.get("brand", "") or "",
            category=d.get("category", "") or "",
            list_price=float(d.get("list_price") or 0.0),
            product_code=d.get("product_code"),
            series=d.get("series"),
            storage=d.get("storage"),
            color=d.get("color"),
            region=d.get("region"),
            promo_price=(float(d["promo_price"]) if d.get("promo_price") is not None else None),
            promo_from=_parse_dt(d.get("promo_from")),
            promo_to=_parse_dt(d.get("promo_to")),
            stock=d.get("stock"),
            sale_status=d.get("sale_status"),
            warranty_months=d.get("warranty_months"),
            screen=d.get("screen"),
            chip=d.get("chip"),
            ram=d.get("ram"),
            camera_rear=d.get("camera_rear"),
            battery=d.get("battery"),
            fast_charging=d.get("fast_charging"),
            os=d.get("os"),
            extra_attrs=dict(d.get("extra_attrs") or {}),
        )

    def _p(d: Dict[str, Any]) -> ProductRow:
        return ProductRow(
            product_code=d.get("product_code", "") or "",
            variants=[_v(v) for v in (d.get("variants") or [])],
            series=d.get("series"),
            category=d.get("category"),
            brand=d.get("brand"),
            warranty_months=d.get("warranty_months"),
            extra_attrs=dict(d.get("extra_attrs") or {}),
        )

    def _g(d: Dict[str, Any]) -> GuideRow:
        return GuideRow(
            title=d.get("title", "") or "",
            scope=d.get("scope", "Chung") or "Chung",
            sections=dict(d.get("sections") or {}),
        )

    def _pol(d: Dict[str, Any]) -> PolicyRow:
        return PolicyRow(
            title=d.get("title", "") or "",
            scope=d.get("scope", "Toàn hệ thống") or "Toàn hệ thống",
            content=d.get("content", "") or "",
            is_discount=bool(d.get("is_discount")),
            discount_min_qty=d.get("discount_min_qty"),
            discount_max_qty=d.get("discount_max_qty"),
            discount_percent=d.get("discount_percent"),
        )

    def _t(d: Dict[str, Any]) -> DiscountTier:
        return DiscountTier(
            min_qty=int(d.get("min_qty") or 0),
            max_qty=d.get("max_qty"),
            percent=float(d.get("percent") or 0.0),
        )

    def _c(d: Dict[str, Any]) -> ComboRow:
        return ComboRow(
            main=d.get("main", "") or "",
            accessory=d.get("accessory", "") or "",
            percent=float(d.get("percent") or 0.0),
            effective_from=_parse_dt(d.get("effective_from")),
            effective_to=_parse_dt(d.get("effective_to")),
        )

    def _o(d: Dict[str, Any]) -> OtherDocRow:
        return OtherDocRow(title=d.get("title", "") or "", content=d.get("content", "") or "")

    return CatalogueData(
        session_name=payload.get("session_name"),
        session_date=_parse_dt(payload.get("session_date")),
        session_author=payload.get("session_author"),
        session_notes=payload.get("session_notes"),
        products=[_p(p) for p in (payload.get("products") or [])],
        guides=[_g(g) for g in (payload.get("guides") or [])],
        policies=[_pol(p) for p in (payload.get("policies") or [])],
        discount_tiers=[_t(t) for t in (payload.get("discount_tiers") or [])],
        combos=[_c(c) for c in (payload.get("combos") or [])],
        others=[_o(o) for o in (payload.get("others") or [])],
        images=[],
        has_discount_section=bool(payload.get("has_discount_section")),
        has_combo_section=bool(payload.get("has_combo_section")),
    )


def _parse_dt(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except Exception:
            return None
    return None


def _diff_to_dict(report: Any) -> Dict[str, Any]:
    """Serialise a :class:`DiffReport` for the API.

    The added/removed counts are the real diff numbers (what the
    approval changes) — not the absolute row counts of the incoming
    session, which the ``counts`` field already carries.
    """
    return {
        "product_count_delta": int(getattr(report, "product_count_delta", 0) or 0),
        "products_added": int(getattr(report, "products_added_count", 0) or 0),
        "products_removed": int(getattr(report, "products_removed_count", 0) or 0),
        "guides_count_delta": int(getattr(report, "guides_count_delta", 0) or 0),
        "guides_added": int(getattr(report, "guides_added_count", 0) or 0),
        "guides_removed": int(getattr(report, "guides_removed_count", 0) or 0),
        "policies_count_delta": int(getattr(report, "policies_count_delta", 0) or 0),
        "policies_added": int(getattr(report, "policies_added_count", 0) or 0),
        "policies_removed": int(getattr(report, "policies_removed_count", 0) or 0),
        "discount_tier_count_delta": int(getattr(report, "discount_tier_count_delta", 0) or 0),
        "discount_tiers_added_count": int(getattr(report, "discount_tiers_added_count", 0) or 0),
        "discount_tiers_removed_count": int(getattr(report, "discount_tiers_removed_count", 0) or 0),
        "combos_count_delta": int(getattr(report, "combos_count_delta", 0) or 0),
        "combos_added_count": int(getattr(report, "combos_added_count", 0) or 0),
        "combos_removed_count": int(getattr(report, "combos_removed_count", 0) or 0),
        "products_changed": [
            {
                "product_code": d.product_code,
                "added_skus": [v.sku for v in d.added],
                "removed_skus": [v.sku for v in d.removed],
                "changed": [
                    {
                        "sku": c.after.sku,
                        "fields": list(c.changed_fields),
                    }
                    for c in d.changed
                ],
            }
            for d in (report.products or [])
            if d.added or d.removed or d.changed
        ],
        "guides_added_titles": [g.title for g in (report.guides.added or [])],
        "guides_removed_titles": [g.title for g in (report.guides.removed or [])],
        "policies_added_titles": [p.title for p in (report.policies.added or [])],
        "policies_removed_titles": [p.title for p in (report.policies.removed or [])],
        "discount_tiers_added": [
            {"min_qty": t.min_qty, "max_qty": t.max_qty, "percent": t.percent}
            for t in (report.discount_tiers.added or [])
        ],
        "discount_tiers_removed": [
            {"min_qty": t.min_qty, "max_qty": t.max_qty, "percent": t.percent}
            for t in (report.discount_tiers.removed or [])
        ],
        "combos_added": [
            {"main": c.main, "accessory": c.accessory, "percent": c.percent}
            for c in (report.combos.added or [])
        ],
        "combos_removed": [
            {"main": c.main, "accessory": c.accessory, "percent": c.percent}
            for c in (report.combos.removed or [])
        ],
    }


class DocxSessionService:
    """Encapsulates the session lifecycle (mục 4)."""

    def __init__(self) -> None:
        self.repo = session_repo

    async def create_pending(
        self,
        *,
        data: CatalogueData,
        filename: str,
        file_path: str,
        file_size: int,
        sha256: str,
        session_name: Optional[str],
        actor: Dict[str, Any],
        errors: Optional[List[Dict[str, str]]] = None,
        warnings: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Create a ``PendingApproval`` session. Fails if another pending
        session already exists (mục 4 invariant)."""
        existing_pending = await self.repo.find_pending()
        if existing_pending is not None:
            raise SessionError(
                code="PENDING_SESSION_EXISTS",
                message=(
                    "Đang có phiên chờ duyệt khác. Vui lòng duyệt hoặc từ chối "
                    "phiên hiện tại trước khi tải lên phiên mới."
                ),
                http_status=409,
                detail={"pending_session_id": existing_pending.get("id")},
            )

        session_no = await self.repo.next_session_no()
        payload = _session_payload(
            data,
            filename=filename,
            file_path=file_path,
            file_size=file_size,
            sha256=sha256,
            session_name=session_name or f"Phiên #{session_no}",
            uploaded_by=_safe_str(actor.get("username")),
            uploaded_by_role=_safe_str(actor.get("role")),
        )
        payload["session_no"] = int(session_no)
        # The reviewer reads these to judge the upload; keeping them on
        # the session avoids re-parsing the DOCX on every queue load.
        payload["errors"] = list(errors or [])
        payload["warnings"] = list(warnings or [])
        code = _generate_version_code(session_no, created_at=payload.get("uploaded_at") or _utcnow())
        payload["code"] = code
        created = await self.repo.create(payload)
        await _audit(
            actor=actor,
            action="docx_session.create_pending",
            target_type="docx_session",
            target_id=str(created["id"]),
            details={"session_no": session_no, "filename": filename},
        )
        return created

    async def get(self, session_id: str) -> Optional[Dict[str, Any]]:
        return await self.repo.get_by_id(session_id)

    async def list_sessions(self) -> List[Dict[str, Any]]:
        return await self.repo.list_all()

    async def get_current(self) -> Optional[Dict[str, Any]]:
        return await self.repo.find_current()

    async def get_pending(self) -> Optional[Dict[str, Any]]:
        return await self.repo.find_pending()

    async def get_diff_vs_current(self, data: CatalogueData) -> Dict[str, Any]:
        """Compute a quick diff between the incoming session and the
        current DB snapshot for the FE preview."""
        from .diff import CatalogueDiff
        from .from_db import CatalogueFromDB

        current_data = await CatalogueFromDB().load()
        report = CatalogueDiff().compute(before=current_data, after=data)
        return _diff_to_dict(report)

    async def get_session_diff(self, session_id: str) -> Dict[str, Any]:
        """Diff a stored session against the live catalogue.

        The reviewer needs to see what approving the session would
        change. The stored payload is replayed through the same diff
        engine the preview uses, so the numbers match.
        """
        from .diff import CatalogueDiff
        from .from_db import CatalogueFromDB

        session = await self.repo.get_by_id(session_id)
        if session is None:
            raise SessionError(
                code="SESSION_NOT_FOUND",
                message="Phiên không tồn tại / Session not found",
                http_status=404,
            )
        current_data = await CatalogueFromDB().load()
        session_data = _dict_to_data(session.get("data") or {})
        report = CatalogueDiff().compute(before=current_data, after=session_data)
        return _diff_to_dict(report)

    async def approve(
        self,
        *,
        session_id: str,
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Apply the pending session and mark it Current."""
        session = await self.repo.get_by_id(session_id)
        if session is None:
            raise SessionError(
                code="SESSION_NOT_FOUND",
                message="Phiên không tồn tại / Session not found",
                http_status=404,
            )
        if session.get("status") != STATUS_PENDING:
            raise SessionError(
                code="SESSION_NOT_PENDING",
                message=(
                    f"Phiên đang ở trạng thái {session.get('status')!r}, "
                    "không thể duyệt. / Session is not pending approval."
                ),
                http_status=409,
            )
        uploaded_by = session.get("uploaded_by")
        actor_username = _safe_str(actor.get("username"))
        if uploaded_by and uploaded_by == actor_username:
            raise SessionError(
                code="SELF_APPROVAL_BLOCKED",
                message=(
                    "Bạn không thể duyệt phiên do chính mình tải lên. "
                    "/ You cannot approve your own session."
                ),
                http_status=403,
            )

        data = _dict_to_data(session.get("data") or {})

        applied = await _apply_session(data, session=session, actor=actor)

        prev = await self.repo.find_current()
        if prev is not None and str(prev.get("_id")) != str(session.get("_id")):
            await self.repo.update(str(prev["_id"]), {
                "status": STATUS_SUPERSEDED,
                "superseded_at": _utcnow(),
            })
            await _supersede_session_data(
                str(prev["_id"]),
                new_data_counts=applied.get("counts", {}),
            )

        await self.repo.update(session_id, {
            "status": STATUS_CURRENT,
            "approved_by": actor_username,
            "approved_by_role": _safe_str(actor.get("role")),
            "approved_at": _utcnow(),
            "applied_at": _utcnow(),
            "applied_counts": applied.get("counts", {}),
        })

        try:
            from .apply import purge_unreferenced_product_images
            await purge_unreferenced_product_images()
        except Exception as exc:
            logger.warning("approve: image cleanup failed: %s", exc)

        from services.knowledge_builder import knowledge_builder
        snapshot: Optional[Dict[str, Any]] = None
        try:
            snapshot = await knowledge_builder.rebuild()
        except Exception as exc:
            logger.warning("approve: knowledge rebuild failed: %s", exc)
            snapshot = None
        if snapshot is not None:
            await self.repo.update(session_id, {
                "snapshot_version": int(snapshot.get("snapshot_version") or 0),
            })
        await _audit(
            actor=actor,
            action="docx_session.approve",
            target_type="docx_session",
            target_id=session_id,
            details={
                "session_no": session.get("session_no"),
                "status_before": STATUS_PENDING,
                "status_after": STATUS_CURRENT,
                "superseded_session_id": (
                    str(prev.get("_id")) if prev is not None else None
                ),
                "applied_counts": applied.get("counts", {}),
                "snapshot_version": (
                    int(snapshot.get("snapshot_version"))
                    if snapshot is not None else None
                ),
            },
        )
        return await self.repo.get_by_id(session_id)

    async def reject(
        self,
        *,
        session_id: str,
        reason: str,
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        session = await self.repo.get_by_id(session_id)
        if session is None:
            raise SessionError(
                code="SESSION_NOT_FOUND",
                message="Phiên không tồn tại / Session not found",
                http_status=404,
            )
        if session.get("status") != STATUS_PENDING:
            raise SessionError(
                code="SESSION_NOT_PENDING",
                message=(
                    f"Phiên đang ở trạng thái {session.get('status')!r}, "
                    "không thể từ chối. / Session is not pending approval."
                ),
                http_status=409,
            )
        reason = (reason or "").strip()
        if not reason:
            raise SessionError(
                code="REASON_REQUIRED",
                message="Lý do từ chối là bắt buộc / Rejection reason is required",
                http_status=400,
            )
        await self.repo.update(session_id, {
            "status": STATUS_REJECTED,
            "rejected_by": _safe_str(actor.get("username")),
            "rejected_by_role": _safe_str(actor.get("role")),
            "rejected_at": _utcnow(),
            "rejection_reason": reason,
        })
        await _audit(
            actor=actor,
            action="docx_session.reject",
            target_type="docx_session",
            target_id=session_id,
            details={
                "reason": reason,
                "status_before": STATUS_PENDING,
                "status_after": STATUS_REJECTED,
                "session_no": session.get("session_no"),
            },
        )
        return await self.repo.get_by_id(session_id)

    async def resubmit(
        self,
        *,
        session_id: str,
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Move a rejected session back to ``PendingApproval``.

        Only the uploader may resubmit, and only after the reviewer
        recorded a reason. The payload itself is untouched — the
        uploader corrects the DOCX and uploads a fresh session when the
        content must change.
        """
        session = await self.repo.get_by_id(session_id)
        if session is None:
            raise SessionError(
                code="SESSION_NOT_FOUND",
                message="Phiên không tồn tại / Session not found",
                http_status=404,
            )
        if session.get("status") != STATUS_REJECTED:
            raise SessionError(
                code="SESSION_NOT_REJECTED",
                message=(
                    f"Phiên đang ở trạng thái {session.get('status')!r}, "
                    "không thể gửi lại. / Session is not rejected."
                ),
                http_status=409,
            )
        uploader = _safe_str(session.get("uploaded_by"))
        if uploader and uploader != _safe_str(actor.get("username")):
            raise SessionError(
                code="SESSION_NOT_OWNER",
                message=(
                    "Chỉ người nạp phiên mới gửi lại được. / "
                    "Only the uploader may resubmit this session."
                ),
                http_status=403,
            )
        await self.repo.update(session_id, {
            "status": STATUS_PENDING,
            "resubmitted_by": _safe_str(actor.get("username")),
            "resubmitted_at": _utcnow(),
        })
        await _audit(
            actor=actor,
            action="docx_session.resubmit",
            target_type="docx_session",
            target_id=session_id,
            details={
                "status_before": STATUS_REJECTED,
                "status_after": STATUS_PENDING,
                "previous_rejection_reason": session.get("rejection_reason"),
                "session_no": session.get("session_no"),
            },
        )
        return await self.repo.get_by_id(session_id)


async def _load_session_images(
    data: CatalogueData, session: Dict[str, Any]
) -> List[Any]:
    """Return the image assignments that still carry their bytes.

    The session row only stores image METADATA (sku, extension, mime
    type) — the binary payload is never written to MongoDB. Approval
    therefore re-reads the original DOCX from ``file_path`` to obtain
    the bytes and to bind each picture to its SKU. When the source
    file is gone the metadata-only list is returned so the rest of the
    apply still succeeds.
    """
    from pathlib import Path

    file_path = session.get("file_path")
    if not file_path or not Path(file_path).exists():
        logger.warning(
            "_load_session_images: source DOCX %r unavailable; "
            "applying without image bytes",
            file_path,
        )
        return list(data.images or [])

    try:
        from .reader import ReaderDocCatalogue

        result = ReaderDocCatalogue().read(file_path)
    except Exception as exc:
        logger.warning("_load_session_images: re-read failed: %s", exc)
        return list(data.images or [])

    images = [img for img in (result.data.images or []) if img.image_bytes]
    if not images:
        return list(data.images or [])

    # Keep the SKU list of the applied payload authoritative: an image
    # whose SKU is absent from the catalogue cannot be bound anyway.
    known = {v.sku for p in data.products for v in p.variants}
    bound = [img for img in images if img.sku and img.sku in known]
    return bound or images


async def _apply_session(
    data: CatalogueData,
    *,
    session: Dict[str, Any],
    actor: Dict[str, Any],
) -> Dict[str, Any]:
    """Write the new session data to the live collections.

    All side effects are idempotent: re-running the apply path on
    the same ``session_id`` must not double-insert products,
    price lists, knowledge, etc.
    """
    from .apply import (
        apply_combos,
        apply_discount_policy,
        apply_knowledge,
        apply_price_lists,
        apply_products,
    )

    counts: Dict[str, Any] = {}
    session_id = str(session.get("id"))
    uploaded_by = str(session.get("uploaded_by") or "")
    approved_by = str(actor.get("username") or "docx_session")

    images = await _load_session_images(data, session)

    product_result = await apply_products(
        data.products,
        session_id=session_id,
        images=images,
        uploaded_by=uploaded_by,
        approved_by=approved_by,
    )
    counts["products_upserted"] = product_result.get("upserted", 0)
    counts["variants_upserted"] = product_result.get("variants", 0)
    counts["images_persisted"] = product_result.get("images_persisted", 0)

    pl_result = await apply_price_lists(
        data.products, session_id=session_id,
        uploaded_by=uploaded_by, approved_by=approved_by,
    )
    counts["price_lists_written"] = pl_result.get("written", 0)

    dp_result = await apply_discount_policy(
        data.discount_tiers, session_id=session_id,
        uploaded_by=uploaded_by, approved_by=approved_by,
    )
    counts["discount_policy_id"] = dp_result.get("policy_id")
    counts["tiers_written"] = dp_result.get("tiers", 0)

    combo_result = await apply_combos(
        data.combos, session_id=session_id,
        uploaded_by=uploaded_by, approved_by=approved_by,
    )
    counts["combos_written"] = combo_result.get("written", 0)

    kn_result = await apply_knowledge(
        data.guides,
        [p for p in data.policies if not p.is_discount],
        data.others,
        session_id=session_id,
        uploaded_by=uploaded_by,
        approved_by=approved_by,
    )
    counts["knowledge_written"] = kn_result.get("written", 0)

    # Whether the file DECLARED the quantity-discount / combo section at
    # all. A declared-but-empty table means the operator has not confirmed
    # such a policy, so the previous session's tiers must not survive.
    counts["discount_section_declared"] = 1 if data.has_discount_section else 0
    counts["combo_section_declared"] = 1 if data.has_combo_section else 0

    return {"counts": counts}


async def _supersede_session_data(
    session_id: str,
    *,
    new_data_counts: Optional[Dict[str, Any]] = None,
) -> None:
    """Mark every row that belongs to ``session_id`` as Superseded.

    Covers document_versions, discount_policies, discount_tiers,
    price_lists and combo_rules. We never DELETE — the rows stay in
    place so the diff screen ("sẽ hết hiệu lực" list) and any audit
    queries still see them. Only their effective state changes.

    When ``new_data_counts`` is provided we only supersede a section
    if the new session actually carries replacement data for it.
    A catalogue-only follow-up session (no tiers / combos / price
    lists) must NOT null out the still-effective discount policy —
    doing so would silently drop every quote to 0% (mục 0).

    A section the new session DECLARES but leaves empty is different:
    the file says the operator has not confirmed such a policy, so the
    previous session's tiers must not survive into the new catalogue.
    """
    counts = new_data_counts or {}
    tiers_in_new = int(counts.get("tiers_written") or 0)
    combos_in_new = int(counts.get("combos_written") or 0)
    price_lists_in_new = int(counts.get("price_lists_written") or 0)
    knowledge_in_new = int(counts.get("knowledge_written") or 0)
    products_in_new = int(counts.get("products_upserted") or 0)
    discount_declared = bool(counts.get("discount_section_declared"))
    combo_declared = bool(counts.get("combo_section_declared"))
    try:
        db = get_database()
        now = _utcnow()
        if knowledge_in_new > 0:
            await db["document_versions"].update_many(
                {"docx_session_id": session_id, "status": "Approved"},
                {"$set": {"status": "Superseded", "superseded_at": now}},
            )
        if tiers_in_new > 0 or (discount_declared and tiers_in_new == 0):
            await db["discount_policies"].update_many(
                {"session_id": session_id, "status": "Approved"},
                {"$set": {"status": "Superseded", "superseded_at": now}},
            )
            await db["discount_tiers"].update_many(
                {"session_id": session_id},
                {"$set": {"superseded_at": now}},
            )
        if products_in_new > 0 and (combos_in_new == 0 or combo_declared):
            await db["combo_rules"].update_many(
                {"session_id": session_id, "status": "Approved"},
                {"$set": {"status": "Superseded", "superseded_at": now}},
            )
        elif combos_in_new > 0:
            await db["combo_rules"].update_many(
                {"session_id": session_id, "status": "Approved"},
                {"$set": {"status": "Superseded", "superseded_at": now}},
            )
        if products_in_new > 0 and price_lists_in_new == 0:
            await db["price_lists"].update_many(
                {"session_id": session_id, "status": "Approved"},
                {
                    "$set": {
                        "status": "Superseded",
                        "superseded_at": now,
                        "effective_to": now,
                    },
                },
            )
        elif price_lists_in_new > 0:
            await db["price_lists"].update_many(
                {"session_id": session_id, "status": "Approved"},
                {
                    "$set": {
                        "status": "Superseded",
                        "superseded_at": now,
                        "effective_to": now,
                    },
                },
            )
    except Exception as exc:
        logger.warning("_supersede_session_data: %s", exc)


async def _supersede_knowledge_for_session(session_id: str) -> None:
    """Legacy single-collection hook — superseded by
    :func:`_supersede_session_data` which covers all five
    collections. Kept for any external caller that imports the old
    name.
    """
    try:
        db = get_database()
        await db["document_versions"].update_many(
            {"docx_session_id": session_id, "status": "Approved"},
            {"$set": {"status": "Superseded", "superseded_at": _utcnow()}},
        )
    except Exception as exc:
        logger.warning("_supersede_knowledge_for_session: %s", exc)


def _session_payload(
    data: CatalogueData,
    *,
    filename: str,
    file_path: str,
    file_size: int,
    sha256: str,
    session_name: Optional[str],
    uploaded_by: str,
    uploaded_by_role: str,
) -> Dict[str, Any]:
    return {
        "filename": filename,
        "file_path": file_path,
        "file_size": int(file_size),
        "sha256": sha256,
        "session_name": session_name,
        "status": STATUS_PENDING,
        "counts": _count_summary(data),
        "data": _data_to_dict(data),
        "uploaded_by": uploaded_by,
        "uploaded_by_role": uploaded_by_role,
        "uploaded_at": _utcnow(),
    }


async def _audit(
    *,
    actor: Dict[str, Any],
    action: str,
    target_type: str,
    target_id: str,
    details: Dict[str, Any],
) -> None:
    try:
        db = get_database()
        await db["audit_logs"].insert_one({
            "actor_username": _safe_str(actor.get("username")),
            "actor_role": _safe_str(actor.get("role")),
            "action": action,
            "target_type": target_type,
            "target_id": target_id,
            "details": details,
            "created_at": _utcnow(),
        })
    except Exception as exc:
        logger.warning("audit write failed: %s", exc)


docx_session_service = DocxSessionService()
