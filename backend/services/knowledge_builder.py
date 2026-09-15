"""T2.2 — KnowledgeSnapshot builder (UC-C01).

Single responsibility: turn the live state of the database
(DocumentVersion with status=Approved + currently in effect, plus
approved pricing policies) into one immutable ``KnowledgeSnapshot``
row whose ``snapshot_version`` increments only when the included set
or product hash actually changed.

Why this is its own module
--------------------------
- The Knowledge layer is the contract between document lifecycle
  (T1.2) and the Context Assembly Algorithm (T3.1). Keeping the
  builder narrow prevents it from drifting toward "AI prompt logic".
- Token counting goes through ``LlamaTokenizer`` so the snapshot
  uses the SAME ground truth the model reports at inference time.
  BR-11 and the NFR token budget are downstream concerns, but they
  depend on this number being trustworthy.

Public entry points
-------------------
- ``rebuild()``               — scan, hash, count, insert one row.
- ``get_latest_snapshot()``   — convenience for the API layer.

Idempotency
-----------
A rebuild that observes no change versus the previous snapshot
returns the previous row without inserting a new one. This is what
makes BR-12 ("snapshot_version tăng") meaningful: a bump means a
real change, not just a call to ``rebuild()``.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from repositories.documents import document_version_repo
from repositories.policies import discount_policy_repo
from repositories.knowledge_snapshots import knowledge_snapshot_repo
from core.tokenizer import LlamaTokenizer
from core.database import get_database

logger = logging.getLogger(__name__)


# Statuses that count as "currently in effect" for BR-03. Approved
# is the steady state; Superseded versions are no longer authoritative.
_IN_EFFECT_STATUSES = ("Approved",)


def _now() -> datetime:
    return datetime.utcnow()


async def _approved_in_effect(now: datetime) -> List[Dict[str, Any]]:
    """Return DocumentVersion rows where status is Approved and the
    effective window covers ``now``.

    BR-03: chỉ DocumentVersion ở trạng thái Approved và trong hiệu lực
    mới được đưa vào ngữ cảnh. The window fields are optional — if
    neither is set the version is treated as evergreen.
    """
    cursor = document_version_repo.collection.find(
        {"status": {"$in": list(_IN_EFFECT_STATUSES)}}
    )
    out: List[Dict[str, Any]] = []
    async for v in cursor:
        eff_from = v.get("effective_from")
        eff_to = v.get("effective_to")
        if eff_from is not None and eff_from > now:
            continue
        if eff_to is not None and eff_to <= now:
            continue
        # Replace ObjectId with str so the snapshot is JSON-serialisable.
        v["_id"] = str(v["_id"])
        v.setdefault("id", str(v["_id"]))
        out.append(v)
    return out


async def _active_policies(now: datetime) -> List[Dict[str, Any]]:
    """Approved discount policies whose effective window covers ``now``.

    Kept intentionally narrow — T2.2 records the *fact* that a policy
    was active at snapshot time, but the actual price computation stays
    inside the Rule Engine (BR-09, BR-10). Uses the repo's get_active
    helper so the BR-03 window filter lives in exactly one place.
    """
    try:
        active = await discount_policy_repo.get_active(as_of=now)
    except Exception as exc:
        logger.warning("KnowledgeBuilder: could not list policies (%s)", exc)
        return []
    return active or []


async def _compute_product_hash() -> str:
    """Stable SHA-256 over the products snapshot.

    Includes the fields that influence AI copilot answers:
    - Root: id, name, slug, status, brand
    - variants[]: variant_sku, price, stock_qty
    T2.1b: removed price/original_price from root (now inside variants).
    Including variants in the hash ensures a snapshot bump when a variant
    price or stock changes — LLM must see fresh data after variant edits.
    """
    db = get_database()
    rows: List[Dict[str, Any]] = []
    try:
        cursor = db["products"].find(
            {},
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
            # T2.1b schema: price lives in variants[].price.
            # Include the first variant's price as a signal for queries that
            # don't specify a variant (e.g. "iPhone 18 Pro price").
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


def _count_tokens_for_text(text: str) -> int:
    """Count tokens for one document text.

    Goes through ``LlamaTokenizer`` so the number matches what the
    Ollama runtime would report at inference time. If the daemon is
    unreachable (e.g. CI without Ollama), fall back to a coarse
    character-based estimate and log a warning — never silently
    return zero, because that would corrupt the B_eff accounting.
    """
    if not text:
        return 0
    try:
        return int(LlamaTokenizer.count(text))
    except Exception as exc:
        logger.warning(
            "KnowledgeBuilder: LlamaTokenizer unavailable (%s); "
            "falling back to len/4 heuristic for this version.",
            exc,
        )
        return max(len(text) // 4, 1)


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

        versions = await _approved_in_effect(now)
        # Stable ordering so the same input always produces the same
        # ``included_doc_versions`` list (and thus the same hash).
        versions.sort(
            key=lambda v: (
                str(v.get("document_id") or ""),
                int(v.get("version_no") or 0),
            )
        )

        included_doc_versions: List[Dict[str, Any]] = []
        total_tokens = 0
        for v in versions:
            text = v.get("content_text") or ""
            tokens = _count_tokens_for_text(text)
            total_tokens += int(tokens)
            included_doc_versions.append({
                "doc_id": str(v.get("document_id") or ""),
                "version_id": str(v.get("id") or v.get("_id") or ""),
                "version_no": int(v.get("version_no") or 0),
                "title": str(v.get("title") or ""),
                "token_count": int(tokens),
            })

        active_policies = await _active_policies(now)
        included_policy_versions: List[Dict[str, Any]] = []
        for p in active_policies:
            included_policy_versions.append({
                "policy_id": str(p.get("id") or p.get("_id") or ""),
                "version_no": int(p.get("version_no") or 1),
            })

        product_hash = await _compute_product_hash()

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
