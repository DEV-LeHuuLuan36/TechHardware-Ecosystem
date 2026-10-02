"""DOCX catalogue template reader and exporter (mục 1, mục 2, mục 7).

Public surface:

Reader / exporter / diff
- ``ReaderDocCatalogue.read(file_path)`` -> CatalogueData
- ``ExporterDocCatalogue.write(data, file_path)`` -> bytes (caller writes)
- ``CatalogueDiff.compute(reader_data, current_db_data)`` -> diff report

DB adapters (read-only)
- ``CatalogueFromDB.load()`` -> CatalogueData snapshot of the live DB
- ``from_db._load_active_discount_policies()`` -> raw list of approved
  discount policy rows within their effective window
- ``from_db._load_active_price_lists()`` -> {variant_sku: latest_price_list}

Session lifecycle (mục 3, 4, 5)
- ``docx_session_service`` -> DocxSessionService
- ``session_repo`` -> thin wrapper around the ``docx_sessions`` collection
- ``STATUS_PENDING`` / ``STATUS_CURRENT`` / ``STATUS_SUPERSEDED`` /
  ``STATUS_REJECTED`` constants

The apply step is intentionally kept in
``services.docx_versions.apply`` (separate module) so the lifecycle
service can be loaded independently of the side-effecting writes.
"""

from .apply import (
    apply_combos,
    apply_discount_policy,
    apply_knowledge,
    apply_price_lists,
    apply_products,
)
from .diff import CatalogueDiff, DiffReport
from .exporter import ExporterDocCatalogue
from .reader import (
    CatalogueData,
    ComboRow,
    DiscountTier,
    GuideRow,
    ImageAssignment,
    OtherDocRow,
    PolicyRow,
    ProductRow,
    ReaderDocCatalogue,
    ReaderResult,
    RowError,
    VariantRow,
)
from .service import (
    STATUS_APPROVED,
    STATUS_CURRENT,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_REJECTED,
    STATUS_SUPERSEDED,
    DocxSessionService,
    SessionError,
    docx_session_service,
    session_repo,
)

__all__ = [
    # reader / exporter / diff
    "CatalogueData",
    "CatalogueDiff",
    "ComboRow",
    "DiffReport",
    "DiscountTier",
    "ExporterDocCatalogue",
    "GuideRow",
    "ImageAssignment",
    "OtherDocRow",
    "PolicyRow",
    "ProductRow",
    "ReaderDocCatalogue",
    "ReaderResult",
    "RowError",
    "VariantRow",
    # apply
    "apply_combos",
    "apply_discount_policy",
    "apply_knowledge",
    "apply_price_lists",
    "apply_products",
    # sessions
    "STATUS_APPROVED",
    "STATUS_CURRENT",
    "STATUS_FAILED",
    "STATUS_PENDING",
    "STATUS_REJECTED",
    "STATUS_SUPERSEDED",
    "DocxSessionService",
    "SessionError",
    "docx_session_service",
    "session_repo",
]
