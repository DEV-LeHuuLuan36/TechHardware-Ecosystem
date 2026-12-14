"""Read-only repository for the ``combo_rules`` collection.

A combo rule binds a "main" product family / SKU to an accessory
category / SKU and grants the accessory a percent discount when
the rule's window is in effect and the main product is part of
the order.

Schema::

    {
        "main": "Apple" | "<sku>" | "<series>",
        "accessory": "<sku>" | "earphone" | "case" | ...,
        "percent": 10.0,
        "effective_from": datetime,
        "effective_to": datetime | None,
        "session_id": "<docx_session_id>",
        "status": "Approved" | "Superseded",
    }

The Rule Engine is the only writer; the Sales Portal calls
:meth:`get_active_rules_for_quote` at quote-compute time to apply
the combo discount on top of (but never stacked on top of) the
quantity-tier discount.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from repositories.base import BaseRepository


class ComboRuleRepository(BaseRepository):
    def __init__(self) -> None:
        super().__init__("combo_rules")

    async def list_active(
        self, *, as_of: Optional[datetime] = None
    ) -> List[Dict[str, Any]]:
        """Return every Approved combo rule within its effective window."""
        moment = as_of or datetime.utcnow()
        cursor = self.collection.find({
            "status": "Approved",
            "effective_from": {"$lte": moment},
            "$or": [
                {"effective_to": None},
                {"effective_to": {"$gt": moment}},
            ],
        })
        return [doc async for doc in cursor]


combo_rule_repo = ComboRuleRepository()
