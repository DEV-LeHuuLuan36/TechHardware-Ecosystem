"""T2.1 — Unit tests for ``services.rule_engine.power``."""
from __future__ import annotations

import os
import sys

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from services.rule_engine import power as re_power


def _cpu(tdp: int = 100) -> dict:
    return {"id": "c", "name": "CPU", "compatibility_tags": {"tdp_watts": tdp}}


def _gpu(tdp: int = 250) -> dict:
    return {"id": "g", "name": "GPU", "compatibility_tags": {"tdp_watts": tdp}}


def _psu(wattage: int = 750) -> dict:
    return {"id": "p", "name": "PSU", "compatibility_tags": {"wattage": wattage}}


# ---------------------------------------------------------------------------
# total_wattage
# ---------------------------------------------------------------------------

class TestTotalWattage:
    def test_empty_returns_base(self):
        assert re_power.total_wattage([]) == re_power.BASE_SYSTEM_WATTAGE

    def test_one_cpu(self):
        assert re_power.total_wattage([_cpu(100)]) == 80 + 100

    def test_cpu_plus_gpu(self):
        assert re_power.total_wattage([_cpu(120), _gpu(320)]) == 80 + 120 + 320

    def test_components_without_tdp_skipped(self):
        items = [
            {"id": "a", "name": "RAM"},  # no TDP at all
            {"id": "b", "name": "Case"},  # no TDP
        ]
        assert re_power.total_wattage(items) == 80

    def test_tdp_in_specifications_fallback(self):
        items = [
            {"id": "c", "name": "CPU", "specifications": {"tdp": 65}},
        ]
        assert re_power.total_wattage(items) == 80 + 65

    def test_tdp_with_W_suffix_parsed(self):
        items = [
            {"id": "c", "name": "CPU", "compatibility_tags": {"tdp_watts": "120W"}},
        ]
        assert re_power.total_wattage(items) == 80 + 120

    def test_garbage_tdp_falls_back_to_zero(self):
        items = [
            {"id": "c", "name": "CPU", "compatibility_tags": {"tdp_watts": "cooking"}},
        ]
        assert re_power.total_wattage(items) == 80


# ---------------------------------------------------------------------------
# recommended_psu
# ---------------------------------------------------------------------------

class TestRecommendedPsu:
    def test_zero_input_zero_output(self):
        assert re_power.recommended_psu(0) == 0

    def test_negative_input_zero_output(self):
        assert re_power.recommended_psu(-50) == 0

    def test_default_headroom_is_130(self):
        # 500W * 1.30 = 650W
        assert re_power.recommended_psu(500) == 650

    def test_custom_headroom(self):
        assert re_power.recommended_psu(400, headroom=1.5) == 600


# ---------------------------------------------------------------------------
# check_psu_capacity
# ---------------------------------------------------------------------------

class TestCheckPsuCapacity:
    def test_psu_above_recommended_returns_info(self):
        issue = re_power.check_psu_capacity(_psu(850), total=500, recommended=650)
        assert issue is not None
        assert issue.level == "info"
        assert "Excellent" in issue.message

    def test_psu_between_total_and_recommended_returns_warning(self):
        # total=500, rec=650, psu=600
        issue = re_power.check_psu_capacity(_psu(600), total=500, recommended=650)
        assert issue is not None
        assert issue.level == "warning"
        assert "Tight" in issue.message

    def test_psu_below_total_returns_error(self):
        # total=500, psu=400 — critical shortage
        issue = re_power.check_psu_capacity(_psu(400), total=500, recommended=650)
        assert issue is not None
        assert issue.level == "error"
        assert "Critical" in issue.message

    def test_no_psu_returns_none(self):
        assert re_power.check_psu_capacity(None, total=500, recommended=650) is None

    def test_psu_with_no_wattage_returns_none(self):
        # PSU exists but wattage cannot be parsed -> we silently skip.
        bad = {"id": "p", "name": "PSU", "compatibility_tags": {"wattage": "?"}}
        assert re_power.check_psu_capacity(bad, total=500, recommended=650) is None
