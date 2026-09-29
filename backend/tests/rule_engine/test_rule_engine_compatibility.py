"""T2.1b — Rule Engine compatibility checks for consumer electronics.

Covers the four new checks (accessory_fits, charger_wattage, band_size,
cable_type) plus the unchanged BR-05 discontinued check.
"""
from __future__ import annotations

import os
import sys

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest

from services.rule_engine.compatibility import (
    BLOCKER,
    check_accessory_fits,
    check_band_size,
    check_cable_type,
    check_charger_wattage,
    check_discontinued,
)


# Helpers ---------------------------------------------------------------------

def _accessory(name="Ốp iPhone 18 Pro", fits=None):
    return {
        "id": "A1",
        "name": name,
        "category_id": "accessory",
        "accessory_fits": fits if fits is not None else ["iPhone 18 Pro"],
    }


def _device(name="iPhone 18 Pro", family="iPhone 18 Pro"):
    return {
        "id": "D1",
        "name": name,
        "category_id": "phone",
        "model_family": family,
    }


# BR-05 — unchanged from T2.1 ------------------------------------------------

class TestDiscontinued:
    def test_active_passes(self):
        assert check_discontinued({"status": "Active"}) is None

    def test_discontinued_emits_blocker(self):
        issue = check_discontinued({"status": "Discontinued", "name": "X"})
        assert issue is not None
        assert issue.level == BLOCKER
        assert "ngừng kinh doanh" in issue.message

    def test_none_passes(self):
        assert check_discontinued(None) is None


# check_accessory_fits --------------------------------------------------------

class TestAccessoryFits:
    def test_fits_returns_info(self):
        issue = check_accessory_fits(_accessory(), _device())
        assert issue is not None
        assert issue.level == "info"
        assert "tương thích" in issue.message.lower() or "vừa" in issue.message.lower()

    def test_iphone18_pro_case_does_not_fit_iphone18(self):
        # Task's example: ốp vừa iPhone 18 Pro nhưng KHÔNG vừa iPhone 18
        issue = check_accessory_fits(
            _accessory(fits=["iPhone 18 Pro"]),
            _device(family="iPhone 18"),
        )
        assert issue is not None
        assert issue.level == "error"
        assert "Không tương thích" in issue.message

    def test_empty_accessory_fits_returns_none(self):
        issue = check_accessory_fits(_accessory(fits=[]), _device())
        assert issue is None

    def test_multi_family_match(self):
        issue = check_accessory_fits(
            _accessory(fits=["iPhone 18", "iPhone 18 Pro"]),
            _device(family="iPhone 18 Pro"),
        )
        assert issue is not None and issue.level == "info"

    def test_none_sides_return_none(self):
        assert check_accessory_fits(None, _device()) is None
        assert check_accessory_fits(_accessory(), None) is None
        assert check_accessory_fits(None, None) is None


# check_charger_wattage -------------------------------------------------------

class TestChargerWattage:
    def _charger(self, watts):
        return {
            "id": "C1",
            "name": "Củ sạc",
            "category_id": "charger",
            "specs": [{"key": "wattage", "value": f"{watts}W"}],
        }

    def _device(self, max_w):
        return {
            "id": "D1",
            "name": "Phone",
            "category_id": "phone",
            "specs": [{"key": "max_charging_wattage", "value": f"{max_w}W"}],
        }

    def test_charger_under_spec_returns_error(self):
        issue = check_charger_wattage(self._charger(20), self._device(45))
        assert issue is not None and issue.level == "error"
        assert "không đủ" in issue.message.lower()

    def test_charger_over_spec_2x_returns_warning(self):
        # Củ sạc 200W cho thiết bị chỉ nhận 45W → warning
        issue = check_charger_wattage(self._charger(200), self._device(45))
        assert issue is not None and issue.level == "warning"
        assert "vượt" in issue.message.lower()

    def test_charger_in_range_returns_info(self):
        issue = check_charger_wattage(self._charger(65), self._device(45))
        assert issue is not None and issue.level == "info"

    def test_missing_specs_return_none(self):
        # Both must have wattage specs for the check to apply.
        assert check_charger_wattage(
            self._charger(20), {"name": "Phone", "specs": []}
        ) is None
        assert check_charger_wattage(
            {"name": "C", "specs": []}, self._device(45)
        ) is None

    def test_none_sides_return_none(self):
        assert check_charger_wattage(None, self._device(45)) is None
        assert check_charger_wattage(self._charger(20), None) is None

    def test_unit_conversion_W(self):
        issue = check_charger_wattage(self._charger(20), self._device(45))
        assert issue is not None
        assert "20W" in issue.message
        assert "45W" in issue.message


# check_band_size -------------------------------------------------------------

class TestBandSize:
    def _band(self, mm):
        return {
            "id": "B1",
            "name": "Dây đồng hồ",
            "category_id": "band",
            "specs": [{"key": "band_size_mm", "value": str(mm)}],
        }

    def _watch(self, mm):
        return {
            "id": "W1",
            "name": "Watch",
            "category_id": "watch",
            "specs": [{"key": "case_size_mm", "value": str(mm)}],
        }

    def test_42mm_band_on_46mm_watch_returns_error(self):
        issue = check_band_size(self._band(42), self._watch(46))
        assert issue is not None and issue.level == "error"
        assert "42mm" in issue.message and "46mm" in issue.message

    def test_matching_size_returns_info(self):
        issue = check_band_size(self._band(42), self._watch(42))
        assert issue is not None and issue.level == "info"

    def test_missing_sizes_return_none(self):
        assert check_band_size(
            self._band(42), {"name": "Watch", "specs": []}
        ) is None

    def test_none_sides_return_none(self):
        assert check_band_size(None, self._watch(42)) is None
        assert check_band_size(self._band(42), None) is None


# check_cable_type ------------------------------------------------------------

class TestCableType:
    def _cable(self, connector):
        return {
            "id": "CB1",
            "name": "Cáp",
            "category_id": "cable",
            "specs": [{"key": "connector", "value": connector}],
        }

    def _device(self, port):
        return {
            "id": "D1",
            "name": "Phone",
            "category_id": "phone",
            "specs": [{"key": "port", "value": port}],
        }

    def test_matching_connectors_returns_info(self):
        issue = check_cable_type(self._cable("USB-C"), self._device("USB-C"))
        assert issue is not None and issue.level == "info"

    def test_mismatch_returns_error(self):
        issue = check_cable_type(self._cable("USB-C"), self._device("Lightning"))
        assert issue is not None and issue.level == "error"
        assert "USB-C" in issue.message and "Lightning" in issue.message

    def test_case_insensitive(self):
        issue = check_cable_type(self._cable("usb-c"), self._device("USB-C"))
        assert issue is not None and issue.level == "info"

    def test_magsafe_returns_info(self):
        issue = check_cable_type(self._cable("MagSafe"), self._device("MagSafe"))
        assert issue is not None and issue.level == "info"

    def test_missing_port_returns_none(self):
        assert check_cable_type(
            self._cable("USB-C"), {"name": "Phone", "specs": []}
        ) is None

    def test_none_sides_return_none(self):
        assert check_cable_type(None, self._device("USB-C")) is None
        assert check_cable_type(self._cable("USB-C"), None) is None
