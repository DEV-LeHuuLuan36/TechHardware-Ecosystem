"""
validate_contracts.py
=====================

Frozen validator for the IPKSA data contracts (TASKLIST T0.2).

Goals
-----
1. Make sure the two JSON Schema files parse and are well-formed Draft 2020-12.
2. Make sure every committed example validates against its schema.
3. Make sure the absolute contracts are actually enforced:
   - ``tokens_used <= 13884`` (NFR-05, BR-11)
   - ``answer``, ``citations``, ``context_build_id``, ``outcome``,
     ``latency_ms``, ``mode``, ``snapshot_version`` are all required on
     assistant responses.
4. Run a few negative cases that MUST fail to prove the schemas are strict.

Usage
-----
::

    python scripts/validate_contracts.py

Exit code is 0 on full success, 1 on any failure.  No external services
are required: this script is intentionally pure-Python and offline so it
can run inside CI without MongoDB / Ollama.

The script is deliberately short and explicit.  No pytest fixtures, no
parametrize magic — the whole point of T0.2 is that a human can read
the validator and trust it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

try:
    import jsonschema
    from jsonschema import Draft202012Validator
except ImportError as exc:  # pragma: no cover - guard for fresh venvs
    print(
        "[FATAL] jsonschema is not installed.\n"
        "        Add 'jsonschema>=4.23.0' to backend/requirements.txt "
        "and re-run after 'pip install -r backend/requirements.txt'.",
        file=sys.stderr,
    )
    raise SystemExit(2) from exc


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
CONTRACTS_DIR = REPO_ROOT / "contracts"
EXAMPLES_DIR = CONTRACTS_DIR / "examples"

SCHEMA_SNAPSHOT = CONTRACTS_DIR / "knowledge_snapshot.schema.json"
SCHEMA_RESPONSE = CONTRACTS_DIR / "assistant_ask_response.schema.json"


# ---------------------------------------------------------------------------
# Tiny test runner
# ---------------------------------------------------------------------------

_RESULTS: list[tuple[str, bool, str]] = []


def _record(name: str, ok: bool, detail: str = "") -> None:
    _RESULTS.append((name, ok, detail))
    marker = "PASS" if ok else "FAIL"
    line = f"[{marker}] {name}"
    if detail:
        line += f"  -- {detail}"
    print(line)


def _expect_valid(name: str, schema: dict, instance: dict) -> None:
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(instance), key=lambda e: e.path)
    if errors:
        msg = "; ".join(f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in errors)
        _record(name, False, msg)
    else:
        _record(name, True)


def _expect_invalid(name: str, schema: dict, instance: dict) -> None:
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(instance), key=lambda e: e.path)
    if errors:
        _record(name, True, f"correctly rejected ({len(errors)} error(s))")
    else:
        _record(name, False, "instance was accepted but should have been rejected")


# ---------------------------------------------------------------------------
# Step 1: schemas parse and are valid Draft 2020-12 metaschemas
# ---------------------------------------------------------------------------


def step1_schemas_parse() -> None:
    print("\n--- Step 1: schema files parse ---")
    for path in (SCHEMA_SNAPSHOT, SCHEMA_RESPONSE):
        try:
            schema = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            _record(f"parse {path.name}", False, str(exc))
            continue
        try:
            Draft202012Validator.check_schema(schema)
        except (jsonschema.SchemaError, KeyError, ValueError, TypeError) as exc:
            # jsonschema raises SchemaError for semantic problems and may
            # raise KeyError/ValueError/TypeError for structural problems
            # in user-supplied schemas. Anything else is a real bug.
            _record(f"metaschema {path.name}", False, str(exc))
            continue
        _record(f"parse {path.name}", True)


# ---------------------------------------------------------------------------
# Step 2: examples validate
# ---------------------------------------------------------------------------


def step2_examples_validate() -> None:
    print("\n--- Step 2: example files validate ---")
    snapshot_schema = json.loads(SCHEMA_SNAPSHOT.read_text(encoding="utf-8"))
    response_schema = json.loads(SCHEMA_RESPONSE.read_text(encoding="utf-8"))

    # knowledge_snapshot.example.json validates against KnowledgeSnapshot definition
    snapshot_example = json.loads(
        (EXAMPLES_DIR / "knowledge_snapshot.example.json").read_text(encoding="utf-8")
    )
    _expect_valid(
        "knowledge_snapshot.example.json against KnowledgeSnapshot",
        snapshot_schema["definitions"]["KnowledgeSnapshot"],
        snapshot_example,
    )

    # context_build.example.json validates against ContextBuild definition
    context_build_example = json.loads(
        (EXAMPLES_DIR / "context_build.example.json").read_text(encoding="utf-8")
    )
    _expect_valid(
        "context_build.example.json against ContextBuild",
        snapshot_schema["definitions"]["ContextBuild"],
        context_build_example,
    )

    # assistant_ask_response examples validate against the full response schema
    for name in (
        "assistant_ask_response.ok.example.json",
        "assistant_ask_response.no_data.example.json",
        "assistant_ask_response.corrected.example.json",
        "assistant_ask_response.fallback.example.json",
    ):
        instance = json.loads((EXAMPLES_DIR / name).read_text(encoding="utf-8"))
        _expect_valid(f"{name} against assistant_ask_response", response_schema, instance)


# ---------------------------------------------------------------------------
# Step 3: negative cases prove the absolute contracts are enforced
# ---------------------------------------------------------------------------


def step3_absolute_contracts_enforced() -> None:
    print("\n--- Step 3: absolute contracts are enforced ---")
    snapshot_schema = json.loads(SCHEMA_SNAPSHOT.read_text(encoding="utf-8"))
    response_schema = json.loads(SCHEMA_RESPONSE.read_text(encoding="utf-8"))

    # NFR-05 / BR-11: tokens_used > 13884 MUST be rejected
    bad_build = json.loads(
        (EXAMPLES_DIR / "context_build.example.json").read_text(encoding="utf-8")
    )
    bad_build["tokens_used"] = 15000
    _expect_invalid(
        "tokens_used=15000 rejected (NFR-05)",
        snapshot_schema["definitions"]["ContextBuild"],
        bad_build,
    )

    # tokens_used = 13884 is the exact ceiling -- must be accepted
    edge_build = json.loads(
        (EXAMPLES_DIR / "context_build.example.json").read_text(encoding="utf-8")
    )
    edge_build["tokens_used"] = 13884
    _expect_valid(
        "tokens_used=13884 accepted (boundary)",
        snapshot_schema["definitions"]["ContextBuild"],
        edge_build,
    )

    # BR-10: a document segment with version_no=null must be rejected
    bad_segments = json.loads(
        (EXAMPLES_DIR / "context_build.example.json").read_text(encoding="utf-8")
    )
    bad_segments["segments"][0]["version_no"] = None  # source_type is 'document'
    _expect_invalid(
        "document segment version_no=null rejected (BR-10)",
        snapshot_schema["definitions"]["ContextBuild"],
        bad_segments,
    )

    # Required-field test on assistant response: drop 'outcome'
    bad_response = json.loads(
        (EXAMPLES_DIR / "assistant_ask_response.ok.example.json").read_text(encoding="utf-8")
    )
    bad_response.pop("outcome")
    _expect_invalid(
        "response without 'outcome' rejected",
        response_schema,
        bad_response,
    )

    # additionalProperties=false: a stray field on the response must be rejected
    bad_additional = json.loads(
        (EXAMPLES_DIR / "assistant_ask_response.ok.example.json").read_text(encoding="utf-8")
    )
    bad_additional["rogue_field"] = "should not be here"
    _expect_invalid(
        "response with rogue field rejected (additionalProperties=false)",
        response_schema,
        bad_additional,
    )


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


def main() -> int:
    step1_schemas_parse()
    step2_examples_validate()
    step3_absolute_contracts_enforced()

    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    failed = sum(1 for _, ok, _ in _RESULTS if not ok)
    total = len(_RESULTS)
    print(f"\nSummary: {passed}/{total} passed, {failed} failed.")

    # Exit 0 only on full success.  Any FAIL is a broken contract.
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())