"""Diff between a freshly-read DOCX and the data the catalogue uses.

Used by the approval flow to show the operator "what will change if you
approve this session". The diff compares structural facts only — it
does NOT compare prose text inside guides / policies (those go through
the human review step instead).

Output shape::

    {
        "products": {
            "added":   [ProductRow, ...],
            "removed": [ProductRow, ...],
            "changed": [{"before": ..., "after": ..., "fields": [...]}, ...],
        },
        "guides":         {"added": [...], "removed": [...], "changed": [...]},
        "policies":       {...},
        "discount_tiers": {"added": [...], "removed": [...], "changed": [...]},
        "combos":         {"added": [...], "removed": [...], "changed": [...]},
        "others":         {"added": [...], "removed": [...]},
    }
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .reader import (
    CatalogueData,
    ComboRow,
    DiscountTier,
    PolicyRow,
    ProductRow,
    VariantRow,
)


@dataclass
class VariantDiff:
    before: VariantRow
    after: VariantRow
    changed_fields: list[str] = field(default_factory=list)


@dataclass
class ProductDiff:
    product_code: str
    added: list[VariantRow] = field(default_factory=list)
    removed: list[VariantRow] = field(default_factory=list)
    changed: list[VariantDiff] = field(default_factory=list)


@dataclass
class SectionDiff:
    added: list[Any] = field(default_factory=list)
    removed: list[Any] = field(default_factory=list)
    changed: list[Any] = field(default_factory=list)


@dataclass
class DiffReport:
    products: list[ProductDiff] = field(default_factory=list)
    guides: SectionDiff = field(default_factory=SectionDiff)
    policies: SectionDiff = field(default_factory=SectionDiff)
    discount_tiers: SectionDiff = field(default_factory=SectionDiff)
    combos: SectionDiff = field(default_factory=SectionDiff)
    others: SectionDiff = field(default_factory=SectionDiff)

    @property
    def product_count_delta(self) -> int:
        added = sum(len(p.added) for p in self.products)
        removed = sum(len(p.removed) for p in self.products)
        return added - removed

    @property
    def products_added_count(self) -> int:
        return sum(len(p.added) for p in self.products)

    @property
    def products_removed_count(self) -> int:
        return sum(len(p.removed) for p in self.products)

    @property
    def guides_count_delta(self) -> int:
        return len(self.guides.added) - len(self.guides.removed)

    @property
    def guides_added_count(self) -> int:
        return len(self.guides.added)

    @property
    def guides_removed_count(self) -> int:
        return len(self.guides.removed)

    @property
    def policies_count_delta(self) -> int:
        return len(self.policies.added) - len(self.policies.removed)

    @property
    def policies_added_count(self) -> int:
        return len(self.policies.added)

    @property
    def policies_removed_count(self) -> int:
        return len(self.policies.removed)

    @property
    def discount_tier_count_delta(self) -> int:
        return len(self.discount_tiers.added) - len(self.discount_tiers.removed)

    @property
    def discount_tiers_added_count(self) -> int:
        return len(self.discount_tiers.added)

    @property
    def discount_tiers_removed_count(self) -> int:
        return len(self.discount_tiers.removed)

    @property
    def combos_count_delta(self) -> int:
        return len(self.combos.added) - len(self.combos.removed)

    @property
    def combos_added_count(self) -> int:
        return len(self.combos.added)

    @property
    def combos_removed_count(self) -> int:
        return len(self.combos.removed)



_VARIANT_DIFF_FIELDS = (
    "list_price", "promo_price", "promo_from", "promo_to", "stock",
    "sale_status", "warranty_months", "storage", "color", "region",
    "series", "product_name",
)


class CatalogueDiff:
    """Compute a structured diff between two :class:`CatalogueData` snapshots."""

    def compute(
        self,
        *,
        before: CatalogueData,
        after: CatalogueData,
    ) -> DiffReport:
        report = DiffReport()
        report.products = self._diff_products(before, after)
        report.guides = self._diff_guides(before, after)
        report.policies = self._diff_policies(before, after)
        report.discount_tiers = self._diff_discount_tiers(before, after)
        report.combos = self._diff_combos(before, after)
        report.others = self._diff_others(before, after)
        return report

    def _diff_products(
        self, before: CatalogueData, after: CatalogueData
    ) -> list[ProductDiff]:
        """Compare variants by SKU, then roll up to the product group.

        Comparing by ``product_code`` is unreliable — when a DOCX
        ships products without a Mã sản phẩm column, the reader
        falls back to ``name::brand`` which collides across
        unrelated SKUs (causing false -N deltas in the catalogue).
        SKU is the canonical unique key on the variant side, so we
        diff there and then group the changes back under the
        variant's product_code for display.
        """
        before_by_sku: dict[str, tuple[str, VariantRow]] = {}
        for p in before.products:
            for v in p.variants:
                if v.sku:
                    before_by_sku[v.sku] = (p.product_code, v)
        after_by_sku: dict[str, tuple[str, VariantRow]] = {}
        for p in after.products:
            for v in p.variants:
                if v.sku:
                    after_by_sku[v.sku] = (p.product_code, v)

        out: dict[str, ProductDiff] = {}

        def _bucket(code: str) -> ProductDiff:
            return out.setdefault(code, ProductDiff(product_code=code))

        for sku in sorted(set(before_by_sku) | set(after_by_sku)):
            b = before_by_sku.get(sku)
            a = after_by_sku.get(sku)
            if b is None and a is not None:
                code, var = a
                _bucket(code).added.append(var)
            elif a is None and b is not None:
                code, var = b
                _bucket(code).removed.append(var)
            else:
                assert b is not None and a is not None
                b_code, b_var = b
                a_code, a_var = a
                changed = [
                    f for f in _VARIANT_DIFF_FIELDS if getattr(b_var, f) != getattr(a_var, f)
                ]
                if changed:
                    _bucket(a_code).changed.append(
                        VariantDiff(before=b_var, after=a_var, changed_fields=changed)
                    )

        return [d for d in out.values() if d.added or d.removed or d.changed]

    def _diff_guides(self, before: CatalogueData, after: CatalogueData) -> SectionDiff:
        return self._title_section_diff(before.guides, after.guides)

    def _diff_policies(self, before: CatalogueData, after: CatalogueData) -> SectionDiff:
        def _plain_policies(items: list[PolicyRow]) -> list[PolicyRow]:
            return [p for p in items if not p.is_discount]
        return self._title_section_diff(_plain_policies(before.policies), _plain_policies(after.policies))

    def _diff_others(self, before: CatalogueData, after: CatalogueData) -> SectionDiff:
        return self._title_section_diff(before.others, after.others)

    def _diff_discount_tiers(self, before: CatalogueData, after: CatalogueData) -> SectionDiff:
        def key(t: DiscountTier) -> tuple[int, int | None]:
            return (t.min_qty, t.max_qty)
        return self._keyed_section_diff(before.discount_tiers, after.discount_tiers, key=key)

    def _diff_combos(self, before: CatalogueData, after: CatalogueData) -> SectionDiff:
        def key(c: ComboRow) -> tuple[str, str]:
            return (c.main, c.accessory)
        return self._keyed_section_diff(before.combos, after.combos, key=key)

    def _title_section_diff(self, before: list[Any], after: list[Any]) -> SectionDiff:
        def key(x: Any) -> str:
            return getattr(x, "title", "") or ""
        return self._keyed_section_diff(before, after, key=key)

    def _keyed_section_diff(self, before: list[Any], after: list[Any], *, key) -> SectionDiff:
        before_k = {key(x): x for x in before}
        after_k = {key(x): x for x in after}
        diff = SectionDiff()
        for k in sorted(set(before_k) | set(after_k)):
            b = before_k.get(k)
            a = after_k.get(k)
            if b is None and a is not None:
                diff.added.append(a)
            elif a is None and b is not None:
                diff.removed.append(b)
            else:
                if b != a:
                    diff.changed.append({"before": b, "after": a})
        return diff