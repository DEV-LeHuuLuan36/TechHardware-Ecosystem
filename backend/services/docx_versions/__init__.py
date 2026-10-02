"""DOCX catalogue template reader and exporter (mục 1, mục 2, mục 7).

Public surface:
- ``ReaderDocCatalogue.read(file_path)`` -> CatalogueData
- ``ExporterDocCatalogue.write(data, file_path)`` -> bytes (caller writes)
- ``CatalogueDiff.compute(reader_data, current_db_data)`` -> diff report

Persistence is handled by the higher-level session module (next turn);
this module only owns parsing, exporting and diffing against the data
model that already lives in ``repositories.products`` /
``repositories.policies`` / ``repositories.knowledge``.
"""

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

__all__ = [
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
]