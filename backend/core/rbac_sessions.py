"""Object-level access rules for DOCX catalogue sessions.

The role check answers "may this role perform this kind of action?".
These helpers answer "may this actor touch *this* session?" — a
question a role string alone cannot answer.

Scoping rules (RBAC matrix, docs/rbac/RBAC_PERMISSION_MATRIX.md):

- ``SYSTEM_ADMIN`` sees every session.
- ``SALES_MANAGER`` sees the sessions they uploaded plus the ``Current``
  one. Other people's drafts are invisible.
- ``PRODUCT_ADMIN`` sees the sessions waiting for review plus the
  ``Current`` one. Drafts and rejected sessions stay out of sight.

``SALES`` never reaches these endpoints; the role gate returns 403
before any scoping runs.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from core.rbac import Role, has_role


#: Statuses a reviewer may open: the queue entry plus what is live.
REVIEWER_STATUSES = ("PendingApproval", "Current")


def _username(user: Dict[str, Any]) -> str:
    return str((user or {}).get("username") or "")


def is_session_owner(session: Dict[str, Any], user: Dict[str, Any]) -> bool:
    """True when ``user`` uploaded ``session``."""
    if not session or not user:
        return False
    owner = str(session.get("uploaded_by") or "")
    return bool(owner) and owner == _username(user)


def can_view_session(session: Dict[str, Any], user: Dict[str, Any]) -> bool:
    """Return True when ``user`` may read ``session``."""
    if not session or not user:
        return False
    if has_role(user, Role.SYSTEM_ADMIN):
        return True
    if has_role(user, Role.SALES_MANAGER):
        return is_session_owner(session, user) or session.get("status") == "Current"
    if has_role(user, Role.PRODUCT_ADMIN):
        # A reviewer sees the queue plus what is live; a session they
        # uploaded themselves stays visible so they can track it.
        return (
            session.get("status") in REVIEWER_STATUSES
            or is_session_owner(session, user)
        )
    return False


def scope_sessions(
    sessions: List[Dict[str, Any]], user: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """Filter a session list down to what ``user`` may see."""
    return [s for s in sessions if can_view_session(s, user)]


def can_view_pending(
    pending: Optional[Dict[str, Any]], user: Dict[str, Any]
) -> bool:
    """Whether the actor may see the session currently awaiting review."""
    if not pending:
        return False
    return can_view_session(pending, user)


def can_decide_session(user: Dict[str, Any]) -> bool:
    """Only reviewers may approve or reject a session."""
    return has_role(user, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)


def can_submit_session(user: Dict[str, Any]) -> bool:
    """Only submitters may upload a session for review."""
    return has_role(
        user, Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )


def is_catalogue_managed(record: Dict[str, Any]) -> bool:
    """True when a catalogue row belongs to an approved DOCX session.

    Rows carrying a ``current_session_id`` were written by the apply
    step of an approved session. Editing them by hand would change the
    live catalogue without going through the review workflow, so the
    API refuses the write and points the operator at the next session.

    ``SYSTEM_ADMIN`` is exempt: the RBAC matrix grants that role full
    authority over the catalogue, so it must be able to correct a row
    without waiting for the next DOCX session.
    """
    if not record:
        return False
    return bool(record.get("current_session_id"))


def may_edit_catalogue_row(user: Dict[str, Any], record: Dict[str, Any]) -> bool:
    """Whether ``user`` may edit ``record`` in place.

    Only rows owned by an approved DOCX session are protected; every
    other row is freely editable by anyone with catalogue write access.
    """
    if has_role(user, Role.SYSTEM_ADMIN):
        return True
    return not is_catalogue_managed(record)
