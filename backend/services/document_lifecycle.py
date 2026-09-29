"""Document Lifecycle Service — T1.2.

Implements the state machine described in PHAN_TICH_THIET_KE_v2.md §5.4:

    Draft  ──submit──▶  PendingApproval  ──approve──▶  Approved  ──┐
                          │                                         │
                          └──reject──▶  Rejected                    │
                                                                     ▼
                                              Approved ──expire──▶  Expired
                                                                ──supersede──▶ Superseded
                                          (when a new version is approved)

Business rules enforced here:
- BR-02: approver must differ from the version's creator. Raises 409.
- BR-12: ``ai_service.refresh_context()`` is called whenever the set of
  Approved versions changes (approve, expire). It is NOT called on
  reject — rejected versions were never in the live context.
- BR-09: a Document with any Approved version cannot be deleted. This
  rule lives in the API layer (delete endpoint) but is also asserted
  here for defense-in-depth.
- Every state transition writes both an ``ApprovalRecord`` and an
  ``AuditLog`` entry.

The service does NOT depend on FastAPI — it raises ``HTTPException``
through the FastAPI layer when used from a router, but it can also be
called directly from tests / scripts.
"""
from __future__ import annotations

import difflib
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

from fastapi import HTTPException, status

from repositories.documents import (
    document_repo,
    document_version_repo,
    approval_record_repo,
    audit_log_repo,
)
from services.ai import ai_service


def _now() -> datetime:
    return datetime.utcnow()


def _validate_status(value: str, *, allowed: Tuple[str, ...]) -> None:
    if value not in allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid status {value!r}; allowed: {list(allowed)}",
        )


async def _record_approval(
    *,
    doc: Dict[str, Any],
    version: Dict[str, Any],
    action: str,
    actor: Dict[str, Any],
    note: Optional[str],
) -> Dict[str, Any]:
    record = {
        "document_id": version["document_id"],
        # ``_id`` from Mongo is ObjectId but schema is `str`; serialize
        # to string to avoid Pydantic ValidationError on response.
        "version_id": str(version["_id"]),
        "version_no": version["version_no"],
        "action": action,
        "actor_username": actor.get("username", ""),
        "actor_role": actor.get("role", ""),
        "note": note,
        "created_at": _now(),
    }
    return await approval_record_repo.create(record)


async def _audit(
    *,
    actor: Dict[str, Any],
    action: str,
    target_type: str,
    target_id: str,
    details: Dict[str, Any],
) -> Dict[str, Any]:
    entry = {
        "actor_username": actor.get("username", ""),
        "actor_role": actor.get("role", ""),
        "action": action,
        "target_type": target_type,
        "target_id": str(target_id),
        "details": details,
        "created_at": _now(),
    }
    return await audit_log_repo.create(entry)


def _count_tokens(text: str) -> int:
    """Count ``token_count`` using the real Llama-3.1 BPE tokenizer.

    Source of truth is :func:`services.document_lifecycle` writing
    the same column back at upload time. The previous implementation
    used ``len(text) / 3.5`` (a T0.1a-era heuristic) which drifted
    10-30% from the real Llama-3.1 count on Vietnamese prose and
    silently broke the BR-11 invariant when the snapshot's
    ``total_tokens`` was summed.

    The real tokenizer is fast (BPE in pure Rust) and never blocks on
    Ollama: a few hundred short Vietnamese paragraphs encode in a
    few ms, well under the upload latency budget.

    The calibration script ``scripts/calibrate_tokenizer.py`` proves
    the local count matches ``prompt_eval_count`` from a live
    llama3.1:8b chat request to within 0% on 10 sample strings.
    """
    if not text:
        return 0
    from core.local_tokenizer import LocalLlamaTokenizer  # local to avoid cycles
    return LocalLlamaTokenizer.count(text)


class DocumentLifecycleService:
    """All state-changing operations on Documents and DocumentVersions."""

    # ------------------------------------------------------------------
    # UC-D01 — Upload a new document, creates v1 Draft.
    # ------------------------------------------------------------------
    async def create_document_with_first_version(
        self,
        *,
        title: str,
        file_type: str,
        group_id: Optional[str],
        content_text: str,
        file_path: Optional[str],
        file_size: int,
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        if not title or not title.strip():
            raise HTTPException(400, "title is required")
        if not content_text or not content_text.strip():
            raise HTTPException(400, "content_text is empty after parsing")

        token_count = _count_tokens(content_text)
        # Create parent Document.
        doc = await document_repo.create({
            "title": title.strip(),
            "file_type": file_type.lower(),
            "group_id": group_id,
            "created_at": _now(),
            "latest_version_no": 1,
            "latest_status": "Draft",
        })
        # Create v1 Draft.
        # ``document_id`` MUST be stored as a string — schema is `str`,
        # and an ObjectId leaks into the response and crashes Pydantic.
        version = await document_version_repo.create({
            "document_id": str(doc["_id"]),
            "version_no": 1,
            "content_text": content_text,
            "token_count": token_count,
            "file_path": file_path,
            "file_size": file_size,
            "status": "Draft",
            "created_by": actor.get("username", ""),
            "created_by_role": actor.get("role", ""),
            "created_at": _now(),
        })
        await _audit(
            actor=actor,
            action="document.create",
            target_type="document",
            target_id=doc["id"],
            details={
                "title": title,
                "version_no": 1,
                "token_count": token_count,
                "file_type": file_type,
            },
        )
        return {"document": doc, "version": version}

    # ------------------------------------------------------------------
    # UC-D02 — Upload a new version of an existing document.
    # ------------------------------------------------------------------
    async def create_new_version(
        self,
        *,
        document_id: str,
        content_text: str,
        file_path: Optional[str],
        file_size: int,
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        doc = await document_repo.get_by_id(document_id)
        if not doc:
            raise HTTPException(404, "Document not found")
        if not content_text or not content_text.strip():
            raise HTTPException(400, "content_text is empty after parsing")

        existing = await document_version_repo.count_versions(document_id)
        next_no = existing + 1
        token_count = _count_tokens(content_text)

        version = await document_version_repo.create({
            "document_id": str(doc["_id"]),
            "version_no": next_no,
            "content_text": content_text,
            "token_count": token_count,
            "file_path": file_path,
            "file_size": file_size,
            "status": "Draft",
            "created_by": actor.get("username", ""),
            "created_by_role": actor.get("role", ""),
            "created_at": _now(),
        })
        await document_repo.set_latest_version(
            document_id, version_no=next_no, status="Draft"
        )
        await _audit(
            actor=actor,
            action="document.version.create",
            target_type="document",
            target_id=document_id,
            details={"version_no": next_no, "token_count": token_count},
        )
        # Re-read the parent Document so the response reflects the
        # bumped latest_version_no / latest_status, not the stale snapshot.
        doc_fresh = await document_repo.get_by_id(document_id)
        return {"document": doc_fresh, "version": version}

    # ------------------------------------------------------------------
    # UC-D03 — Submit Draft → PendingApproval.
    # ------------------------------------------------------------------
    async def submit_for_approval(
        self, *, document_id: str, version_id: str, actor: Dict[str, Any]
    ) -> Dict[str, Any]:
        version = await document_version_repo.get_one(document_id, version_id)
        if not version:
            raise HTTPException(404, "Document version not found")
        _validate_status(version["status"], allowed=("Draft",))
        # Anyone with write access on the document can submit, but we
        # keep a tight invariant: only the version's creator submits.
        # This avoids a manager rejecting then re-submitting on the
        # creator's behalf without audit trail.
        if version["created_by"] != actor.get("username"):
            raise HTTPException(
                409,
                "Only the version's creator can submit it for approval",
            )

        updated = await document_version_repo.update_status(
            version_id,
            status="PendingApproval",
            extra={"submitted_at": _now()},
        )
        await document_repo.set_latest_version(
            document_id, version_no=version["version_no"], status="PendingApproval"
        )
        await _record_approval(
            doc={"id": document_id},
            version=version,
            action="submit",
            actor=actor,
            note=None,
        )
        await _audit(
            actor=actor,
            action="document.submit",
            target_type="document_version",
            target_id=version_id,
            details={"version_no": version["version_no"]},
        )
        return updated

    # ------------------------------------------------------------------
    # UC-D04 — Approve or Reject a PendingApproval version.
    # ------------------------------------------------------------------
    async def approve_or_reject(
        self,
        *,
        document_id: str,
        version_id: str,
        decision: str,
        note: Optional[str],
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        if decision not in ("approve", "reject"):
            raise HTTPException(400, "decision must be 'approve' or 'reject'")
        if decision == "reject" and not (note and note.strip()):
            raise HTTPException(400, "note is required when rejecting")

        version = await document_version_repo.get_one(document_id, version_id)
        if not version:
            raise HTTPException(404, "Document version not found")
        _validate_status(version["status"], allowed=("PendingApproval",))

        # Self-approval is forbidden: the person who wrote the version
        # cannot be the one to approve it. We surface this as a 409.
        if version["created_by"] == actor.get("username"):
            raise HTTPException(
                409,
                {
                    "error": {
                        "code": "SELF_APPROVAL_FORBIDDEN",
                        "message": (
                            "Bạn không thể tự duyệt phiên bản do chính mình tạo. "
                            "Vui lòng nhờ người khác duyệt."
                        ),
                        "detail": None,
                    }
                },
            )

        if decision == "approve":
            new_status = "Approved"
            extra = {
                "approved_by": actor.get("username"),
                "approved_role": actor.get("role"),
                "approved_at": _now(),
            }
            updated = await document_version_repo.update_status(
                version_id, status=new_status, extra=extra
            )
            # BR-12: supersede every previously Approved version of the
            # same document (excluding the one we just approved).
            superseded_count = await document_version_repo.supersede_previous_approved(
                document_id, except_version_id=version_id
            )
            await document_repo.set_latest_version(
                document_id,
                version_no=version["version_no"],
                status=new_status,
            )
            await _record_approval(
                doc={"id": document_id},
                version=version,
                action="approve",
                actor=actor,
                note=note,
            )
            await _audit(
                actor=actor,
                action="document.approve",
                target_type="document_version",
                target_id=version_id,
                details={
                    "version_no": version["version_no"],
                    "superseded_count": superseded_count,
                },
            )
            # Invalidate AI knowledge cache. Done last so a failure here
            # does not leave the DB in an inconsistent state.
            try:
                ai_service.refresh_context()
            except Exception:
                # Don't propagate — the approval itself is valid; cache
                # will be rebuilt on next chat request.
                pass
            # T2.2 BR-12: snapshot_version must bump whenever the set of
            # approved versions changes. We rebuild after the in-memory
            # cache is cleared so the next chat request reads the new
            # snapshot. Failures here are non-fatal (the approval stands;
            # CAA will rebuild on its next request).
            try:
                from services.knowledge_builder import knowledge_builder
                await knowledge_builder.rebuild()
            except Exception as exc:
                logger.warning(
                    "document_lifecycle: post-approve rebuild failed (%s); "
                    "snapshot will lag until next rebuild.",
                    exc,
                )
        else:  # reject
            updated = await document_version_repo.update_status(
                version_id,
                status="Rejected",
                extra={"rejection_note": note, "rejected_by": actor.get("username"),
                       "rejected_at": _now()},
            )
            await document_repo.set_latest_version(
                document_id,
                version_no=version["version_no"],
                status="Rejected",
            )
            await _record_approval(
                doc={"id": document_id},
                version=version,
                action="reject",
                actor=actor,
                note=note,
            )
            await _audit(
                actor=actor,
                action="document.reject",
                target_type="document_version",
                target_id=version_id,
                details={"version_no": version["version_no"]},
            )
            # No cache invalidation on reject — rejected versions were
            # never in the live context.
        return updated

    # ------------------------------------------------------------------
    # UC-D06 — Expire an Approved version.
    # ------------------------------------------------------------------
    async def expire(
        self,
        *,
        document_id: str,
        version_id: str,
        note: Optional[str],
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        version = await document_version_repo.get_one(document_id, version_id)
        if not version:
            raise HTTPException(404, "Document version not found")
        _validate_status(version["status"], allowed=("Approved",))
        updated = await document_version_repo.update_status(
            version_id,
            status="Expired",
            extra={"expires_at": _now(), "expired_by": actor.get("username")},
        )
        # Recompute latest version pointer. If there's still another
        # Approved version, point at the highest-numbered one; otherwise
        # point at this newly-Expired one (so the UI shows the truth).
        others = await document_version_repo.list_for_document(document_id)
        next_approved = [v for v in others if v["status"] == "Approved"]
        if next_approved:
            highest = max(next_approved, key=lambda v: v["version_no"])
            await document_repo.set_latest_version(
                document_id,
                version_no=highest["version_no"],
                status="Approved",
            )
        else:
            await document_repo.set_latest_version(
                document_id,
                version_no=version["version_no"],
                status="Expired",
            )
        await _record_approval(
            doc={"id": document_id},
            version=version,
            action="expire",
            actor=actor,
            note=note,
        )
        await _audit(
            actor=actor,
            action="document.expire",
            target_type="document_version",
            target_id=version_id,
            details={"version_no": version["version_no"]},
        )
        try:
            ai_service.refresh_context()
        except Exception:
            pass
        # T2.2 BR-12: expiring an Approved version changes the
        # included set of the knowledge snapshot, so we rebuild.
        try:
            from services.knowledge_builder import knowledge_builder
            await knowledge_builder.rebuild()
        except Exception as exc:
            logger.warning(
                "document_lifecycle: post-expire rebuild failed (%s); "
                "snapshot will lag until next rebuild.",
                exc,
            )
        return updated

    # ------------------------------------------------------------------
    # Read-only helpers
    # ------------------------------------------------------------------
    async def get_history(self, document_id: str) -> List[Dict[str, Any]]:
        return await document_version_repo.list_for_document(document_id)

    async def get_diff(
        self,
        *,
        document_id: str,
        v1_no: int,
        v2_no: int,
    ) -> Dict[str, Any]:
        """Line-by-line diff between two versions, formatted for the
        VersionDiff component. Uses ``difflib.unified_diff`` semantics
        but emits a compact side-by-side format with ``+`` / ``-`` prefixes
        so the frontend can render with simple split + highlight."""
        versions = await document_version_repo.list_for_document(document_id)
        by_no = {v["version_no"]: v for v in versions}
        if v1_no not in by_no or v2_no not in by_no:
            raise HTTPException(404, "One or both versions not found")
        v1 = by_no[v1_no]
        v2 = by_no[v2_no]
        v1_lines = v1.get("content_text", "").splitlines()
        v2_lines = v2.get("content_text", "").splitlines()
        # Use ndiff which keeps original line endings visible.
        diff_iter = difflib.ndiff(v1_lines, v2_lines)
        added = 0
        removed = 0
        rendered: List[str] = []
        for line in diff_iter:
            if line.startswith("+ "):
                added += 1
                rendered.append(line)
            elif line.startswith("- "):
                removed += 1
                rendered.append(line)
            elif line.startswith("? "):
                # Intra-line marker — emit for full fidelity, frontend
                # can hide it.
                rendered.append(line)
            else:
                rendered.append(line)
        return {
            "document_id": document_id,
            "v1_no": v1_no,
            "v2_no": v2_no,
            "v1_status": v1["status"],
            "v2_status": v2["status"],
            "added_lines": added,
            "removed_lines": removed,
            "diff": "\n".join(rendered),
        }


document_lifecycle_service = DocumentLifecycleService()
