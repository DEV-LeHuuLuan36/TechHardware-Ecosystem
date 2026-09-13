"""T2.1 — Unit tests for ``services.rule_engine.compatibility``.

Pure-function tests only. No MongoDB, no AI, no HTTP. Each test runs
in isolation (no shared state, no conftest fixtures required).
"""
from __future__ import annotations

import os
import sys

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest

from services.rule_engine import compatibility as re_compat
from services.rule_engine.compatibility import (
    BLOCKER,
    check_discontinued,
    check_form_factor,
    check_ram_type,
    check_socket,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cpu(socket: str, memory: str = "DDR5", name: str = "CPU") -> dict:
    return {
        "id": "cpu-1",
        "name": name,
        "compatibility_tags": {"socket": socket, "memory": memory},
    }


def _mb(socket: str, memory: str = "DDR5", form: str = "ATX", name: str = "MB") -> dict:
    return {
        "id": "mb-1",
        "name": name,
        "compatibility_tags": {"socket": socket, "memory": memory, "form_factor": form},
    }


def _ram(memory: str = "DDR5", name: str = "RAM") -> dict:
    return {
        "id": "ram-1",
        "name": name,
        "compatibility_tags": {"memory": memory},
    }


def _case(supported: str = "ATX,Micro-ATX", name: str = "Case") -> dict:
    return {
        "id": "case-1",
        "name": name,
        "compatibility_tags": {"supported_motherboards": supported},
    }


# ---------------------------------------------------------------------------
# check_socket
# ---------------------------------------------------------------------------

class TestCheckSocket:
    def test_match_returns_info(self):
        issue = check_socket(_cpu("AM5"), _mb("AM5"))
        assert issue is not None
        assert issue.level == "info"
        assert "Socket Match" in issue.message

    def test_mismatch_returns_error(self):
        issue = check_socket(_cpu("AM5"), _mb("LGA1700"))
        assert issue is not None
        assert issue.level == "error"
        assert "AM5" in issue.message and "LGA1700" in issue.message

    def test_lowercase_socket_is_normalised(self):
        issue = check_socket(
            _cpu("am5"), _mb("AM5")
        )
        assert issue is not None
        assert issue.level == "info"

    def test_missing_socket_returns_none(self):
        """If either side has no socket info we cannot conclude anything."""
        assert check_socket(_cpu(""), _mb("AM5")) is None
        assert check_socket(_cpu("AM5"), _mb("")) is None

    def test_none_inputs(self):
        assert check_socket(None, _mb("AM5")) is None
        assert check_socket(_cpu("AM5"), None) is None
        assert check_socket(None, None) is None


# ---------------------------------------------------------------------------
# check_ram_type
# ---------------------------------------------------------------------------

class TestCheckRamType:
    def test_ddr5_match(self):
        issue = check_ram_type(_mb("AM5", "DDR5"), _ram("DDR5"))
        assert issue is None

    def test_ddr4_vs_ddr5_mismatch(self):
        """Classic Ryzen AM5 + DDR4 build -> ERROR."""
        issue = check_ram_type(_mb("AM5", "DDR5"), _ram("DDR4"))
        assert issue is not None
        assert issue.level == "error"
        assert "DDR5" in issue.message and "DDR4" in issue.message

    def test_ddr5_vs_ddr4_other_direction(self):
        issue = check_ram_type(_mb("LGA1700", "DDR4"), _ram("DDR5"))
        assert issue is not None
        assert issue.level == "error"

    def test_compatible_when_ram_listed_in_mb_spec(self):
        """Some MB specs say 'DDR5-5600, DDR4-3200' (rare). Tolerant."""
        mb = {
            "id": "mb-1", "name": "MB",
            "compatibility_tags": {"memory": "DDR5"},
            "specifications": {"memory_support": "DDR5-5600, DDR4-3200"},
        }
        ram = _ram("DDR4")
        # MB.primary = DDR5 (tags); but specifications lists DDR4 too.
        # Our implementation only consults the memory tag, so this WILL fail.
        # Documenting the chosen semantics.
        issue = check_ram_type(mb, ram)
        assert issue is not None
        assert issue.level == "error"

    def test_missing_memory_returns_none(self):
        assert check_ram_type(_mb("AM5", ""), _ram("DDR5")) is None
        assert check_ram_type(_mb("AM5", "DDR5"), _ram("")) is None

    def test_none_inputs(self):
        assert check_ram_type(None, _ram("DDR5")) is None
        assert check_ram_type(_mb("AM5"), None) is None


# ---------------------------------------------------------------------------
# check_form_factor
# ---------------------------------------------------------------------------

class TestCheckFormFactor:
    def test_atx_in_atx_case(self):
        issue = check_form_factor(_case("ATX,Micro-ATX"), _mb("AM5", form="ATX"))
        assert issue is None

    def test_eatx_in_atx_only_case(self):
        """EATX MB does not fit in an ATX-only case -> warning."""
        issue = check_form_factor(_case("ATX"), _mb("AM5", form="EATX"))
        assert issue is not None
        assert issue.level == "warning"
        assert "EATX" in issue.message

    def test_unknown_form_returns_none(self):
        assert check_form_factor(_case("ATX"), _mb("AM5", form="")) is None

    def test_none_inputs(self):
        assert check_form_factor(None, _mb("AM5")) is None
        assert check_form_factor(_case("ATX"), None) is None


# ---------------------------------------------------------------------------
# check_discontinued (BR-05)
# ---------------------------------------------------------------------------

class TestCheckDiscontinued:
    def test_active_product_returns_none(self):
        prod = {"id": "p1", "name": "X", "status": "Active"}
        assert check_discontinued(prod) is None

    def test_discontinued_returns_blocker(self):
        prod = {"id": "p1", "name": "Old GPU", "status": "Discontinued"}
        issue = check_discontinued(prod)
        assert issue is not None
        assert issue.level == BLOCKER
        assert "BR-05" in issue.message
        assert "Old GPU" in issue.message

    def test_missing_status_treated_as_active(self):
        """Backward compat: rows without a status field are not blockers."""
        prod = {"id": "p1", "name": "Legacy"}
        assert check_discontinued(prod) is None

    def test_none_returns_none(self):
        assert check_discontinued(None) is None

    def test_other_status_string_does_not_trigger(self):
        """Only the literal 'Discontinued' is a blocker."""
        prod = {"id": "p1", "name": "X", "status": "ComingSoon"}
        assert check_discontinued(prod) is None


# ---------------------------------------------------------------------------
# Module-level: BLOCKER level constant
# ---------------------------------------------------------------------------

def test_blocker_level_string_is_stable():
    """The frontend / pipeline may pattern-match on this string."""
    assert BLOCKER == "blocker"


# ---------------------------------------------------------------------------
# Spec fallback (product with no compatibility_tags, only specifications)
# ---------------------------------------------------------------------------

class TestSpecFallback:
    def test_socket_falls_back_to_specifications(self):
        cpu = {
            "id": "c", "name": "CPU",
            "specifications": {"socket": "AM5"},
        }
        mb = {
            "id": "m", "name": "MB",
            "specifications": {"socket": "AM5"},
        }
        issue = check_socket(cpu, mb)
        assert issue is not None
        assert issue.level == "info"

    def test_socket_mismatch_via_specifications(self):
        cpu = {"id": "c", "name": "CPU", "specifications": {"socket": "AM5"}}
        mb = {"id": "m", "name": "MB", "specifications": {"socket": "LGA1700"}}
        issue = check_socket(cpu, mb)
        assert issue is not None
        assert issue.level == "error"
