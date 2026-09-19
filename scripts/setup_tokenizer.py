"""Download the Llama-3.1 BPE tokenizer.json to backend/assets/.

Why this script exists (T3.1b)
------------------------------
The Llama-3.1-8B-Instruct tokenizer is ~9 MB. Committing it bloats
the repo (each delta carries the full blob, even after deletion) and
inflates every clone. Instead, this script downloads it on demand
from a Hugging Face mirror and writes it to
``backend/assets/llama31_tokenizer.json``.

Usage
-----
    python scripts/setup_tokenizer.py            # download if missing
    python scripts/setup_tokenizer.py --force    # always re-download
    python scripts/setup_tokenizer.py --check    # exit 0 if present, 1 otherwise

Mirror choice
-------------
The unsloth mirror (``unsloth/llama-3.1-8b-instruct``) is used because:
  - the tokenizer.json there matches the GGUF runtime quantised by
    unsloth and shipped to Ollama as ``llama3.1:8b``;
  - it is permissively available (Apache-2.0 + Llama community licence);
  - other mirrors (meta-llama) require a Hugging Face access token,
    which we explicitly want to avoid for a single-file bootstrap.

The script uses no third-party dependency beyond the standard library
so it works on a fresh checkout without ``pip install``.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.error
import urllib.request
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent / "backend"
TARGET_PATH = BACKEND_ROOT / "assets" / "llama31_tokenizer.json"
TARGET_DIR = BACKEND_ROOT / "assets"

#: Hugging Face resolve URL for the unsloth Llama-3.1-8B-Instruct tokenizer.
MIRROR_URL = (
    "https://huggingface.co/unsloth/llama-3.1-8b-instruct/"
    "resolve/main/tokenizer.json"
)
#: Expected SHA-256 of the downloaded file. Pinned so a corrupted or
#: tampered mirror cannot silently poison local token counts.
#: Computed against the artefact at 17,209,920 bytes from the URL above.
EXPECTED_SHA256 = "6b9e4e7fb171f92fd137b777cc2714bf87d11576700a1dcd7a399e7bbe39537b"
# Size guard so a truncated HTTP response is rejected before we write
# the file to disk. The artefact ships at 17.2 MB; allow +/- 20% to
# accommodate mirror-side metadata drift.
MIN_SIZE_BYTES = 13_000_000
MAX_SIZE_BYTES = 21_000_000


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _ensure_dir() -> None:
    TARGET_DIR.mkdir(parents=True, exist_ok=True)


def _download() -> None:
    _ensure_dir()
    print(f"downloading {MIRROR_URL}")
    print(f"           -> {TARGET_PATH}")
    try:
        with urllib.request.urlopen(MIRROR_URL, timeout=60) as r:
            data = r.read()
    except urllib.error.URLError as exc:
        print(f"FAIL: network error: {exc.reason}", file=sys.stderr)
        print("Hint: check your internet connection or download manually from", file=sys.stderr)
        print(f"      {MIRROR_URL}", file=sys.stderr)
        sys.exit(2)

    size = len(data)
    if not (MIN_SIZE_BYTES <= size <= MAX_SIZE_BYTES):
        print(
            f"FAIL: downloaded size {size} bytes outside expected "
            f"window [{MIN_SIZE_BYTES}, {MAX_SIZE_BYTES}].",
            file=sys.stderr,
        )
        sys.exit(3)

    actual = hashlib.sha256(data).hexdigest()
    if actual != EXPECTED_SHA256:
        print(
            "FAIL: SHA-256 mismatch.",
            file=sys.stderr,
        )
        print(f"  expected: {EXPECTED_SHA256}", file=sys.stderr)
        print(f"  actual:   {actual}", file=sys.stderr)
        sys.exit(4)

    # Atomic write: write to .tmp then rename, so an interrupted download
    # never leaves a half-written tokenizer.json that passes the size
    # check on the next --check run.
    tmp = TARGET_PATH.with_suffix(".json.tmp")
    tmp.write_bytes(data)
    tmp.replace(TARGET_PATH)
    print(f"OK: wrote {size:,} bytes, sha256={actual}")


def _check() -> bool:
    if not TARGET_PATH.exists():
        print(f"MISSING: {TARGET_PATH}")
        return False
    print(f"PRESENT: {TARGET_PATH} ({TARGET_PATH.stat().st_size:,} bytes)")
    actual = _sha256(TARGET_PATH)
    if actual != EXPECTED_SHA256:
        print(f"WARN: sha256 mismatch (got {actual})")
        return False
    print(f"OK: sha256={actual}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1] if __doc__ else "")
    parser.add_argument("--force", action="store_true", help="Re-download even if present")
    parser.add_argument("--check", action="store_true", help="Exit 0 if present and valid, 1 otherwise")
    args = parser.parse_args()

    if args.check:
        return 0 if _check() else 1

    if TARGET_PATH.exists() and not args.force:
        print(f"already present: {TARGET_PATH}")
        return 0 if _check() else 5

    _download()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
