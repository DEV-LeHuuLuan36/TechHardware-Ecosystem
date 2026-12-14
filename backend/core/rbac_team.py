"""Team-scope resolution for conversation and message visibility.

The platform has no team entity; the only real relation between people
is ``users.manager_username`` — the direct manager of a Sales account.
A Sales Manager therefore sees their own conversations plus the ones
belonging to the accounts that report to them.

System Admin keeps the global view (operations role).
Product Admin gets no access to Sales conversations at all.

The relation is optional: an account with no ``manager_username``
belongs to no team, and a Sales Manager with no direct reports sees
only their own data.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from core.rbac import Role, has_role


def _uname(user: Dict[str, Any]) -> str:
    return str((user or {}).get("username") or "")


async def team_usernames(manager: Dict[str, Any]) -> List[str]:
    """Usernames of the accounts that report to ``manager``.

    Returns an empty list when the relation is not configured.
    """
    if not manager or not has_role(manager, Role.SALES_MANAGER):
        return []
    name = _uname(manager)
    if not name:
        return []
    try:
        from core.database import get_database

        db = get_database()
        if db is None:
            return []
        cursor = db["users"].find(
            {"manager_username": name},
            {"username": 1},
        )
        out: List[str] = []
        async for row in cursor:
            uname = str(row.get("username") or "")
            if uname:
                out.append(uname)
        return out
    except Exception:
        return []


async def visible_user_ids(user: Dict[str, Any]) -> Optional[Set[str]]:
    """User ids whose conversations the actor may read.

    ``None`` means "no restriction" (System Admin). Otherwise the set
    holds the actor's own id plus the ids of their direct reports.
    """
    if not user:
        return set()
    if has_role(user, Role.SYSTEM_ADMIN):
        return None

    own = str(user.get("id") or user.get("_id") or "")
    ids: Set[str] = {own} if own else set()

    if has_role(user, Role.SALES_MANAGER):
        reports = await team_usernames(user)
        if reports:
            try:
                from core.database import get_database

                db = get_database()
                if db is not None:
                    cursor = db["users"].find(
                        {"username": {"$in": reports}},
                        {"_id": 1},
                    )
                    async for row in cursor:
                        rid = str(row.get("_id") or "")
                        if rid:
                            ids.add(rid)
            except Exception:
                pass
    return ids


async def visible_usernames(user: Dict[str, Any]) -> Optional[Set[str]]:
    """Usernames whose conversations the actor may read.

    ``None`` means "no restriction" (System Admin).
    """
    if not user:
        return set()
    if has_role(user, Role.SYSTEM_ADMIN):
        return None

    own = _uname(user)
    names: Set[str] = {own} if own else set()

    if has_role(user, Role.SALES_MANAGER):
        for report in await team_usernames(user):
            names.add(report)
    return names


def conversation_scope_filter(user: Dict[str, Any]) -> Dict[str, Any]:
    """Mongo filter restricting a message/conversation query.

    An empty dict means "no restriction". The filter matches on
    ``user_id`` (the owner id) and falls back to ``username`` for rows
    written before the owner id was stored.
    """
    if not user:
        return {"__never__": True}
    if has_role(user, Role.SYSTEM_ADMIN):
        return {}

    own_id = str(user.get("id") or user.get("_id") or "")
    own_name = _uname(user)
    clauses: List[Dict[str, Any]] = []
    if own_id:
        clauses.append({"user_id": own_id})
    if own_name:
        clauses.append({"username": own_name})
    if not clauses:
        return {"__never__": True}
    return {"$or": clauses}


async def can_access_message(message: Dict[str, Any], user: Dict[str, Any]) -> bool:
    """Whether ``user`` may act on this stored message.

    Same scope as the history list: System Admin sees everything, a
    Sales Manager sees their team, a Sales account sees only its own
    messages, and Product Admin has no access to Sales conversations.
    """
    if not message or not user:
        return False
    if has_role(user, Role.SYSTEM_ADMIN):
        return True

    owner_id = str(message.get("user_id") or "")
    owner_name = str(message.get("username") or "")
    visible = await visible_user_ids(user)
    if visible is None:
        return True
    if owner_id and owner_id in visible:
        return True
    if not owner_id and owner_name and owner_name in (await visible_usernames(user) or set()):
        return True
    return False
