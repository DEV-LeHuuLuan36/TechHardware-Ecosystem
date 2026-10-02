"""Verification script: read the 3 test-data docx files and report stats."""
import asyncio
import os
import sys
from pathlib import Path

BACKEND = Path(r"D:\DoAn\Python_3.12.10\TechHardware-Ecosystem\backend")
sys.path.insert(0, str(BACKEND))

from services.docx_versions import ReaderDocCatalogue  # noqa: E402
from services.docx_versions.from_db import CatalogueFromDB  # noqa: E402
from services.docx_versions.diff import CatalogueDiff  # noqa: E402

TEST_DATA = Path(r"D:\DoAn\test-data")
os.environ.setdefault("ENV", "test")
os.environ.setdefault("MONGO_URI", "mongodb://127.0.0.1:27017")
# Verification script ALWAYS reads `tech_hardware_db`, regardless of
# any MONGO_DB exported in the shell. The skill that ingests new
# session data needs a stable catalogue snapshot to diff from.
os.environ["MONGO_DB"] = "tech_hardware_db"
os.environ.setdefault("JWT_SECRET", "test-only-secret-12345678")


def read_stats(path: Path) -> dict:
    reader = ReaderDocCatalogue()
    result = reader.read(str(path))
    data = result.data
    total_variants = sum(len(p.variants) for p in data.products)
    assigned = sum(1 for img in data.images if img.sku is not None)
    unassigned = sum(1 for img in data.images if img.sku is None)
    return {
        "file": path.name,
        "products": len(data.products),
        "variants": total_variants,
        "images_assigned": assigned,
        "images_unassigned": unassigned,
        "handbooks": len(data.guides),
        "policies": len(data.policies),
        "discount_tiers": len(data.discount_tiers),
        "combos": len(data.combos),
        "other_docs": len(data.others),
        "errors": len(result.errors),
        "warnings": len(result.warnings),
    }


async def main():
    from core.database import connect_to_mongo, close_mongo_connection

    await connect_to_mongo()
    try:
        files = [
            TEST_DATA / "mau_trong.docx",
            TEST_DATA / "phien_hien_tai_dev.docx",
            TEST_DATA / "phien_moi_them_30_dien_thoai.docx",
        ]
        for f in files:
            if not f.exists():
                print(f"  MISSING: {f}")
                return
            s = read_stats(f)
            print(f"\n== {s['file']} ==")
            for k, v in s.items():
                if k != "file":
                    print(f"  {k:20s}: {v}")

        # Diff: phien_hien_tai_dev vs dev DB
        print("\n== DIFF: phien_hien_tai_dev.docx vs dev DB ==")
        reader = ReaderDocCatalogue()
        current = reader.read(str(TEST_DATA / "phien_hien_tai_dev.docx")).data
        db_data = await CatalogueFromDB().load()
        diff = CatalogueDiff().compute(before=db_data, after=current)
        print(f"  products  added={sum(len(p.added) for p in diff.products)} removed={sum(len(p.removed) for p in diff.products)} changed={sum(len(p.changed) for p in diff.products)}")
        print(f"  handbooks +{len(diff.guides.added)} -{len(diff.guides.removed)} ~{len(diff.guides.changed)}")
        print(f"  policies  +{len(diff.policies.added)} -{len(diff.policies.removed)} ~{len(diff.policies.changed)}")
        print(f"  tiers     +{len(diff.discount_tiers.added)} -{len(diff.discount_tiers.removed)} ~{len(diff.discount_tiers.changed)}")
        print(f"  combos    +{len(diff.combos.added)} -{len(diff.combos.removed)} ~{len(diff.combos.changed)}")
        print(f"  other_docs +{len(diff.others.added)} -{len(diff.others.removed)} ~{len(diff.others.changed)}")
        non_empty_products = [p for p in diff.products if p.added or p.removed or p.changed]
        if non_empty_products:
            print("  DETAILS:")
            for p in non_empty_products[:5]:
                for v in p.added:
                    print(f"    + {v.sku} {v.product_name}")
                for v in p.removed:
                    print(f"    - {v.sku} {v.product_name}")
                for c in p.changed:
                    print(f"    ~ {c.before.sku} fields: {[f for f in c.changed_fields]}")

        # Diff: phien_moi_them_30_dien_thoai vs dev DB
        print("\n== DIFF: phien_moi_them_30_dien_thoai.docx vs dev DB ==")
        new_doc = reader.read(str(TEST_DATA / "phien_moi_them_30_dien_thoai.docx")).data
        diff2 = CatalogueDiff().compute(before=db_data, after=new_doc)
        print(f"  products  added={sum(len(p.added) for p in diff2.products)} removed={sum(len(p.removed) for p in diff2.products)} changed={sum(len(p.changed) for p in diff2.products)}")
        print(f"  handbooks +{len(diff2.guides.added)} -{len(diff2.guides.removed)} ~{len(diff2.guides.changed)}")
        print(f"  policies  +{len(diff2.policies.added)} -{len(diff2.policies.removed)} ~{len(diff2.policies.changed)}")
        print(f"  tiers     +{len(diff2.discount_tiers.added)} -{len(diff2.discount_tiers.removed)} ~{len(diff2.discount_tiers.changed)}")
        print(f"  combos    +{len(diff2.combos.added)} -{len(diff2.combos.removed)} ~{len(diff2.combos.changed)}")
        print(f"  other_docs +{len(diff2.others.added)} -{len(diff2.others.removed)} ~{len(diff2.others.changed)}")
    finally:
        await close_mongo_connection()


if __name__ == "__main__":
    asyncio.run(main())
