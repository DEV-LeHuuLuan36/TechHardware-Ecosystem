


from __future__ import annotations

import hashlib
import io
import logging
import os
import re
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# Maximum single-file size (16 MB) — generous for high-quality product
# shots but tight enough to keep the disk honest.
MAX_IMAGE_BYTES = 16 * 1024 * 1024

# File signatures for the formats we accept. Each entry is (magic
# bytes, allowed extension, MIME type). Order matters for diagnostics
# only.
_MAGIC_TABLE: list[tuple[bytes, str, str]] = [
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"GIF87a", "gif", "image/gif"),
    (b"GIF89a", "gif", "image/gif"),
    (b"RIFF", "webp", "image/webp"),  # check 'WEBP' specifically below
    (b"BM", "bmp", "image/bmp"),
]


@dataclass
class ImageMeta:
    """Saved-image descriptor. ``path`` is what's stored in MongoDB."""

    path: str
    sha256: str
    size_bytes: int
    mime_type: str
    extension: str
    sku: str
    thumbnail_path: Optional[str] = None


# Disallow SKU values that would let the path escape uploads/. SKU
# becomes part of the file path, so anything outside ``[A-Za-z0-9_.-]``
# is rejected at the API boundary regardless.
_SKU_SAFE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class ImageValidationError(ValueError):
    pass


def _detect_format(head: bytes) -> tuple[str, str]:
    """Return ``(extension, mime_type)`` for the magic-number header.

    Raises :class:`ImageValidationError` if no signature matches.
    """
    for magic, ext, mime in _MAGIC_TABLE:
        if head.startswith(magic):
            # RIFF/WEBP: "RIFF....WEBP"
            if ext == "webp" and not head[8:12] == b"WEBP":
                continue
            return ext, mime
    raise ImageValidationError(
        "Unsupported image format. Allowed: PNG, JPEG, GIF, WebP, BMP."
    )


def _make_thumbnail(path: str, ext: str) -> Optional[str]:
    """Generate a 256×256 thumbnail next to ``path``. Returns None if
    Pillow is unavailable or the source is unreadable."""
    try:
        from PIL import Image  # type: ignore
    except Exception:
        return None
    try:
        with Image.open(path) as im:
            im.thumbnail((256, 256))
            thumb_path = path.rsplit(".", 1)[0] + "_thumb." + ext
            im.save(thumb_path)
            return thumb_path
    except Exception as exc:  # pragma: no cover - degrade gracefully
        logger.warning("image_handler: thumbnail failed for %s (%s)", path, exc)
        return None


def save_image(
    *,
    file_path: str,
    content_type: Optional[str],
    sku: str,
    upload_root: Optional[str] = None,
) -> ImageMeta:
    """Validate an uploaded file and store it under the products tree."""

    if not _SKU_SAFE_RE.match(sku):
        raise ImageValidationError(
            f"sku {sku!r} contains characters not allowed in file paths"
        )

    if not os.path.exists(file_path):
        raise ImageValidationError("Uploaded image not found on disk")

    size = os.path.getsize(file_path)
    if size <= 0:
        raise ImageValidationError("Uploaded image is empty")
    if size > MAX_IMAGE_BYTES:
        raise ImageValidationError(
            f"Image exceeds {MAX_IMAGE_BYTES} bytes ({size} bytes)"
        )

    with open(file_path, "rb") as f:
        # Read header + complete file separately so we can hash without
        # burning an unbounded amount of memory if a malicious upload
        # lands a 2-GB zero-byte header on disk.
        head = f.read(16)
        f.seek(0, os.SEEK_END)
        size = f.tell()
        if size > MAX_IMAGE_BYTES:
            raise ImageValidationError(
                f"Image exceeds {MAX_IMAGE_BYTES} bytes ({size} bytes)"
            )
        f.seek(0)
        full = f.read(size)
    sha = hashlib.sha256(full).hexdigest()

    ext, mime = _detect_format(head)

    if content_type and content_type.lower() not in {
        "image/jpeg", "image/jpg", "image/png", "image/gif",
        "image/webp", "image/bmp",
    }:
        raise ImageValidationError(
            f"Unsupported content_type {content_type!r}"
        )

    if upload_root is None:
        from core.config import settings  # lazy import
        upload_root = settings.UPLOAD_DIR

    target_dir = os.path.join(upload_root, "products", sku)
    os.makedirs(target_dir, exist_ok=True)
    target_path = os.path.join(target_dir, f"{sha[:16]}.{ext}")

    # Idempotency: if the exact byte content already exists under the
                                                                      
                                 
    if os.path.exists(target_path):
        rel = os.path.relpath(target_path, upload_root)
        return ImageMeta(
            path=rel,
            sha256=sha,
            size_bytes=size,
            mime_type=mime,
            extension=ext,
            sku=sku,
            thumbnail_path=None,  # we don't recompute on idempotent hit
        )

    with open(target_path, "wb") as out:
        out.write(full)

    thumb = _make_thumbnail(target_path, ext)
    rel = os.path.relpath(target_path, upload_root)
    thumb_rel = (
        os.path.relpath(thumb, upload_root) if thumb else None
    )
    return ImageMeta(
        path=rel,
        sha256=sha,
        size_bytes=size,
        mime_type=mime,
        extension=ext,
        sku=sku,
        thumbnail_path=thumb_rel,
    )
