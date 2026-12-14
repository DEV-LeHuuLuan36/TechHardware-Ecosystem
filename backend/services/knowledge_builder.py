


from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from repositories.documents import document_version_repo
from repositories.policies import discount_policy_repo
from repositories.knowledge_snapshots import knowledge_snapshot_repo
from core.database import get_database

logger = logging.getLogger(__name__)


                                                                  
_IN_EFFECT_STATUSES = ("Approved",)


def _now() -> datetime:
    return datetime.utcnow()



async def _current_session_id() -> Optional[str]:
    """Return the id of the active session, or ``None`` if no session
    has been approved yet (fallback path)."""
    try:
        db = get_database()
        doc = await db["docx_sessions"].find_one({"status": "Current"})
        if doc is None:
            return None
        return str(doc.get("_id"))
    except Exception as exc:
        logger.warning("KnowledgeBuilder: current session lookup failed (%s)", exc)
        return None


async def _approved_in_effect(
    now: datetime, *, current_session_id: Optional[str] = None
) -> List[Dict[str, Any]]:


    cursor = document_version_repo.collection.find(
        {
            "status": {"$in": list(_IN_EFFECT_STATUSES)},
            **(
                    {"docx_session_id": current_session_id}
                    if current_session_id is not None
                    else {}
                ),
        }
    )
    out: List[Dict[str, Any]] = []
    async for v in cursor:
        eff_from = v.get("effective_from")
        eff_to = v.get("effective_to")
        if eff_from is not None and eff_from > now:
            continue
        if eff_to is not None and eff_to <= now:
            continue
        v["_id"] = str(v["_id"])
        v.setdefault("id", str(v["_id"]))
        out.append(v)
    return out


async def _active_policies(now: datetime) -> List[Dict[str, Any]]:


    try:
        active = await discount_policy_repo.get_active(as_of=now)
    except Exception as exc:
        logger.warning("KnowledgeBuilder: could not list policies (%s)", exc)
        return []
    return active or []


async def _compute_product_hash(current_session_id: Optional[str] = None) -> str:


    db = get_database()
    rows: List[Dict[str, Any]] = []
    try:
        query: Dict[str, Any] = {}
        if current_session_id is not None:
            query["current_session_id"] = current_session_id
        cursor = db["products"].find(
            query,
            projection={
                "_id": 1,
                "name": 1,
                "slug": 1,
                "status": 1,
                "brand": 1,
                "variants": 1,
            },
        )
        async for p in cursor:
            raw_variants = p.get("variants") or []
            first_price = None
            all_variant_prices = []
            all_variant_stocks = []
            for v in raw_variants:
                if isinstance(v, dict):
                    all_variant_prices.append(v.get("price"))
                    all_variant_stocks.append(v.get("stock_qty"))
                    if first_price is None:
                        first_price = v.get("price")
            rows.append(
                {
                    "_id": str(p.get("_id") or ""),
                    "name": p.get("name"),
                    "slug": p.get("slug"),
                    "status": p.get("status"),
                    "brand": p.get("brand"),
                    "first_variant_price": first_price,
                    "all_variant_prices": all_variant_prices,
                    "all_variant_stocks": all_variant_stocks,
                }
            )
    except Exception as exc:
        logger.warning("KnowledgeBuilder: product hash skipped (%s)", exc)
        return hashlib.sha256(b"<unavailable>").hexdigest()

    rows.sort(key=lambda r: str(r.get("_id") or ""))
    payload = json.dumps(rows, default=str, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _count_tokens_for_text(text: str, *, cached_token_count: int | None = None) -> int:
    """Return the real BPE token count for ``text``.

    The cached value is only trusted when it matches the measured
    count. Rows written by the old ``len(text) // 4`` heuristic
    under-report Vietnamese text by roughly 2.5x, which made the
    context budgeter pick FULL_CONTEXT for prompts that overflow
    the Ollama window. The measured value is always used.
    """
    if not text:
        return 0
    from core.local_tokenizer import LocalLlamaTokenizer
    measured = LocalLlamaTokenizer.count(text)
    if cached_token_count is not None and int(cached_token_count) == measured:
        return measured
    logger.warning(
        "KnowledgeBuilder: stale cached token_count for %d-char text "
        "(cached=%s, measured=%d); using the measured value.",
        len(text),
        cached_token_count,
        measured,
    )
    return measured


class KnowledgeBuilder:
    """Stateless facade. The actual snapshot row lives in the repo."""

    async def rebuild(self) -> Dict[str, Any]:
        """Scan approved versions, count tokens, hash products, insert one row.

        Idempotent: if the resulting (included_doc_versions,
        included_policy_versions, product_data_hash) is identical
        to the previous snapshot, the previous row is returned
        unchanged and ``snapshot_version`` is NOT incremented.
        """
        now = _now()
        current_session_id = await _current_session_id()

        versions = await _approved_in_effect(
            now, current_session_id=current_session_id
        )
        versions.sort(
            key=lambda v: (
                str(v.get("document_id") or ""),
                int(v.get("version_no") or 0),
            )
        )

        included_doc_versions: List[Dict[str, Any]] = []
        total_tokens = 0
        backfilled: List[str] = []
        for v in versions:
            text = v.get("content_text") or ""
            cached = v.get("token_count")
            tokens = _count_tokens_for_text(text, cached_token_count=cached)
                                                                   
            if cached is None or int(cached) != int(tokens):
                version_id = v.get("id") or v.get("_id")
                if version_id is not None:
                    try:
                        await document_version_repo.collection.update_one(
                            {"_id": version_id},
                            {"$set": {"token_count": int(tokens)}},
                        )
                        backfilled.append(str(version_id))
                    except Exception as exc:
                        logger.warning(
                            "KnowledgeBuilder: backfill token_count failed for %s: %s",
                            version_id, exc,
                        )
            total_tokens += int(tokens)
            included_doc_versions.append({
                "doc_id": str(v.get("document_id") or ""),
                "version_id": str(v.get("id") or v.get("_id") or ""),
                "version_no": int(v.get("version_no") or 0),
                "title": str(v.get("title") or ""),
                "token_count": int(tokens),
            })
        if backfilled:
            logger.info(
                "KnowledgeBuilder: backfilled token_count on %d legacy versions",
                len(backfilled),
            )

        active_policies = await _active_policies(now)
        included_policy_versions: List[Dict[str, Any]] = []
        for p in active_policies:
            if (
                current_session_id is not None
                and str(p.get("session_id") or "") != current_session_id
            ):
                continue
            included_policy_versions.append({
                "policy_id": str(p.get("id") or p.get("_id") or ""),
                "version_no": int(p.get("version_no") or 1),
            })

        product_hash = await _compute_product_hash(current_session_id=current_session_id)

        previous = await knowledge_snapshot_repo.get_latest()
        if previous is not None:
            if (
                previous.get("included_doc_versions") == included_doc_versions
                and previous.get("included_policy_versions") == included_policy_versions
                and previous.get("product_data_hash") == product_hash
            ):
                logger.info(
                    "KnowledgeBuilder: no change vs snapshot_version=%s; "
                    "not bumping version.",
                    previous.get("snapshot_version"),
                )
                return previous

        latest_version = previous.get("snapshot_version") if previous else 0
        new_version = int(latest_version) + 1

        snapshot: Dict[str, Any] = {
            "snapshot_version": new_version,
            "built_at": now,
            "included_doc_versions": included_doc_versions,
            "included_policy_versions": included_policy_versions,
            "product_data_hash": product_hash,
            "total_tokens": int(total_tokens),
            "docx_session_id": current_session_id,
        }
        created = await knowledge_snapshot_repo.create(snapshot)
        logger.info(
            "KnowledgeBuilder: snapshot_version=%s total_tokens=%d "
            "docs=%d policies=%d",
            new_version,
            total_tokens,
            len(included_doc_versions),
            len(included_policy_versions),
        )
        return created

    async def get_latest(self) -> Optional[Dict[str, Any]]:
        return await knowledge_snapshot_repo.get_latest()


knowledge_builder = KnowledgeBuilder()
