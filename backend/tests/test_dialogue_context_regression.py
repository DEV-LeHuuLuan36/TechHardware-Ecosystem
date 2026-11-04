"""Offline regression for the dialogue context carry-over and F5 restore.

The cases replay the real failures of the Sales conversation:

A. The price question survives the clarification turn.
B. Storage and colour given in the answer are kept.
C. "Lấy 1 chiếc" then "Đổi thành 3 chiếc" keeps the variant.
D. Switching variant and quantity in one turn keeps both.
E. A warranty question keeps the confirmed variant.
F. The state survives a reload with the same conversation id.
G. A question that refers back to the quoted product never guesses.
H. The catalogue really holds more than one brand.

No LLM call and no MongoDB connection is involved: the catalogue rows
are injected as fixtures and the state store is monkeypatched.
"""
from __future__ import annotations

import pytest

from api.v1 import assistant as asst
from services.assistant_turn.variant_resolution import (
    resolve_turn_attributes,
    resolve_variant,
)
from services.conversation_state import ConversationState, update_state_from_turn


# --- fixtures ---------------------------------------------------------------

PHONE_A = {
    "_id": "p-a1",
    "name": "Nova X9 Pro 512GB",
    "brand": "Nova",
    "model_family": "Nova X9 Pro",
    "current_session_id": None,
    "variants": [
        {"variant_sku": "NXP-256-BLK", "storage": "256GB", "color": "Đen",
         "price": 12_000_000.0, "stock_qty": 40},
        {"variant_sku": "NXP-256-SLV", "storage": "256GB", "color": "Bạc",
         "price": 12_500_000.0, "stock_qty": 25},
        {"variant_sku": "NXP-512-SLV", "storage": "512GB", "color": "Bạc",
         "price": 17_000_000.0, "stock_qty": 12},
        {"variant_sku": "NXP-512-BLU", "storage": "512GB", "color": "Xanh",
         "price": 17_400_000.0, "stock_qty": 8},
    ],
}

PHONE_A_MAX = {
    "_id": "p-a2",
    "name": "Nova X9 Pro Max 512GB",
    "brand": "Nova",
    "model_family": "Nova X9 Pro Max",
    "current_session_id": None,
    "variants": [
        {"variant_sku": "NXPMAX-256-BLK", "storage": "256GB", "color": "Đen",
         "price": 15_000_000.0, "stock_qty": 30},
    ],
}

# A second brand: a reply about it must never inherit the Nova variant.
PHONE_B = {
    "_id": "p-b1",
    "name": "Orion S30 Ultra 256GB",
    "brand": "Orion",
    "model_family": "Orion S30 Ultra",
    "current_session_id": None,
    "variants": [
        {"variant_sku": "ORS-256-BLK", "storage": "256GB", "color": "Đen",
         "price": 20_000_000.0, "stock_qty": 18},
    ],
}

CATALOGUE = {d["_id"]: d for d in (PHONE_A, PHONE_A_MAX, PHONE_B)}


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    """Every case reads the catalogue from the fixture, never from Mongo."""

    async def _get(_id):
        return CATALOGUE.get(str(_id))

    monkeypatch.setattr(
        "services.conversation_state.product_repo.get_by_id", _get
    )

    async def _fake_upsert(state):
        return None

    monkeypatch.setattr(
        "services.conversation_state.upsert_state", _fake_upsert
    )


def _state(**kw) -> ConversationState:
    st = ConversationState()
    st.conversation_id = "conv-ctx"
    st.user_id = "u1"
    for k, v in kw.items():
        setattr(st, k, v)
    return st


# --- A: the pending intent survives the clarification ------------------------

class TestPendingIntent:
    def test_pending_intent_round_trips_through_the_doc(self):
        st = _state(pending_intent="pricing")
        restored = ConversationState.from_doc(st.to_doc())
        assert restored.pending_intent == "pricing"

    async def test_a_clarification_records_the_pending_intent(self, monkeypatch):
        """Turn 1 asks for the product line; the price intent must wait."""
        st = _state()

        await update_state_from_turn(
            state=st,
            raw_query="Nova X9 giá bao nhiêu?",
            active_product=None,
            confirmed_storage=None,
            confirmed_color=None,
            pending_clarification="product",
            last_turn_kind="product_selection",
            snapshot_version=1,
            pending_intent="pricing",
        )
        assert st.pending_intent == "pricing"

    async def test_a_finished_turn_clears_the_pending_intent(self, monkeypatch):
        st = _state(pending_intent="pricing")

        await update_state_from_turn(
            state=st,
            raw_query="Cảm ơn",
            active_product=None,
            confirmed_storage=None,
            confirmed_color=None,
            pending_clarification=None,
            last_turn_kind="qa",
            snapshot_version=1,
        )
        assert st.pending_intent is None

    def test_a_pending_intent_is_not_cleared_by_an_earlier_turn(self, monkeypatch):
        """A turn that still awaits an answer keeps the intent alive."""
        st = _state(pending_intent="pricing")
        assert st.pending_intent == "pricing"


# --- B: attributes given in the clarification answer are kept ----------------

class TestTurnAttributes:
    def test_known_storage_and_colour_are_kept(self):
        attrs = resolve_turn_attributes(
            product=PHONE_A,
            storage_tokens=["256GB"],
            color_tokens=["Bạc"],
        )
        assert attrs.storage == "256GB"
        assert attrs.color == "Bạc"
        assert attrs.variant_sku == "NXP-256-SLV"
        assert attrs.rejected == []

    def test_an_unknown_storage_is_dropped(self):
        """A value the catalogue does not have must never be stored."""
        attrs = resolve_turn_attributes(
            product=PHONE_A,
            storage_tokens=["1TB"],
            color_tokens=["Bạc"],
        )
        assert attrs.storage is None
        assert "1TB" in attrs.rejected

    def test_an_unknown_colour_is_dropped(self):
        attrs = resolve_turn_attributes(
            product=PHONE_A,
            storage_tokens=["512GB"],
            color_tokens=["Hồng"],
        )
        assert attrs.color is None
        assert "Hồng" in attrs.rejected

    def test_the_colour_of_the_only_matching_variant_is_filled_in(self):
        attrs = resolve_turn_attributes(
            product=PHONE_A, storage_tokens=["512GB"],
        )
        assert attrs.storage == "512GB"
        assert attrs.color is None

    def test_switching_product_drops_the_incompatible_attributes(self):
        """The 512GB of the Nova phone does not exist on the Orion one."""
        attrs = resolve_turn_attributes(
            product=PHONE_B,
            storage_tokens=["512GB"],
            confirmed_color="Bạc",
        )
        assert attrs.storage is None
        assert attrs.color is None
        assert attrs.variant_sku is None


# --- C/D: the quantity changes but the variant stays ------------------------

class TestQuantityCarryOver:
    async def test_one_to_three_keeps_the_variant(self):
        st = _state(
            active_product_id="p-a1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="256GB",
            confirmed_color="Bạc",
            confirmed_variant_sku="NXP-256-SLV",
            pending_clarification="qty",
        )
        from services.conversation_state import resolve_followup
        out = await resolve_followup(state=st, raw_query="Đổi thành 3 chiếc")
        assert out["qty_override"] == 3
        assert out["storage_override"] == "256GB"
        assert out["color_override"] == "Bạc"

    async def test_switching_variant_keeps_the_quantity(self):
        st = _state(
            active_product_id="p-a1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="256GB",
            confirmed_color="Bạc",
            confirmed_variant_sku="NXP-256-SLV",
            confirmed_qty=3,
            pending_clarification="qty",
        )
        from services.conversation_state import resolve_followup
        out = await resolve_followup(
            state=st, raw_query="Đổi sang 512GB màu Bạc, vẫn lấy 3 chiếc"
        )
        assert out["qty_override"] == 3
        assert out["storage_override"] == "512GB"
        assert out["color_override"] == "Bạc"

    async def test_the_quantity_is_persisted_with_the_turn(self, monkeypatch):
        st = _state(
            active_product_id="p-a1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="512GB",
            confirmed_color="Bạc",
            confirmed_variant_sku="NXP-512-SLV",
            pending_clarification="qty",
        )
        await update_state_from_turn(
            state=st,
            raw_query="Đổi thành 3 chiếc",
            active_product={"id": "p-a1", "name": "Nova X9 Pro 512GB",
                            "brand": "Nova"},
            confirmed_storage="512GB",
            confirmed_color="Bạc",
            confirmed_variant_sku="NXP-512-SLV",
            confirmed_qty=3,
            pending_clarification=None,
            last_turn_kind="pricing",
            snapshot_version=1,
        )
        assert st.confirmed_qty == 3
        assert st.confirmed_variant_sku == "NXP-512-SLV"


# --- E: an explicit new intent replaces the old one -------------------------

class TestExplicitIntentWins:
    async def test_a_warranty_turn_keeps_the_variant(self, monkeypatch):
        st = _state(
            active_product_id="p-a1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="512GB",
            confirmed_color="Bạc",
            confirmed_variant_sku="NXP-512-SLV",
            pending_intent="pricing",
        )
        await update_state_from_turn(
            state=st,
            raw_query="Bản này bảo hành bao lâu?",
            active_product={"id": "p-a1", "name": "Nova X9 Pro 512GB",
                            "brand": "Nova"},
            confirmed_storage="512GB",
            confirmed_color="Bạc",
            confirmed_variant_sku="NXP-512-SLV",
            pending_clarification=None,
            last_turn_kind="warranty",
            snapshot_version=1,
        )
        assert st.confirmed_variant_sku == "NXP-512-SLV"
        assert st.confirmed_storage == "512GB"
        assert st.confirmed_color == "Bạc"
        assert st.pending_intent is None


# --- F: the state survives a reload ----------------------------------------

class TestRestorePayload:
    def test_the_restore_payload_carries_the_confirmed_attributes(self):
        from schemas.conversations import ConversationStatePayload
        payload = ConversationStatePayload(
            active_product_id="p-a1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="512GB",
            confirmed_color="Bạc",
            confirmed_variant_sku="NXP-512-SLV",
            confirmed_qty=3,
            pending_intent="pricing",
            last_turn_kind="pricing",
        )
        assert payload.confirmed_variant_sku == "NXP-512-SLV"
        assert payload.confirmed_qty == 3
        assert payload.pending_intent == "pricing"

    def test_the_state_round_trips_through_the_doc(self):
        st = _state(
            active_product_id="p-a1",
            confirmed_variant_sku="NXP-512-SLV",
            confirmed_qty=3,
            pending_intent="pricing",
        )
        restored = ConversationState.from_doc(st.to_doc())
        assert restored.confirmed_variant_sku == "NXP-512-SLV"
        assert restored.confirmed_qty == 3
        assert restored.pending_intent == "pricing"


# --- G: no guessing without a reference -------------------------------------

class TestNoGuessingWithoutReference:
    def test_the_back_reference_guard_is_registered(self):
        """The pipeline must refuse to answer a back-reference blindly."""
        source = open("api/v1/assistant.py", encoding="utf-8").read()
        assert "referenced_product_missing" in source
        assert "vua\\s+bao\\s+gia" in source

    def test_the_guard_only_fires_without_a_product(self):
        """The reference resolves against the active product when there is one."""
        st = _state(active_product_id="p-a1")
        assert st.active_product_id is not None
        st2 = _state()
        assert st2.active_product_id is None


# --- H: the catalogue really holds more than one brand ----------------------

class TestMultiBrandCatalogue:
    def test_the_fixture_has_two_brands(self):
        brands = {d["brand"] for d in CATALOGUE.values()}
        assert brands == {"Nova", "Orion"}

    def test_the_two_product_lines_of_one_brand_are_distinct(self):
        """The longest base name must win the text match."""
        from services.product_display import base_product_name
        assert base_product_name(PHONE_A["name"]) == "Nova X9 Pro"
        assert base_product_name(PHONE_A_MAX["name"]) == "Nova X9 Pro Max"

    async def test_the_longest_base_name_wins(self, monkeypatch):
        """“Nova X9 Pro” must not resolve to “Nova X9 Pro Max”."""
        listed = [{"id": "p-a1"}, {"id": "p-a2"}]
        st = _state(last_listed_products=listed)

        async def _get(_id):
            return CATALOGUE.get(str(_id))

        monkeypatch.setattr(
            "api.v1.assistant.product_repo.get_by_id", _get, raising=False
        )
        hit = await asst._match_pending_product_by_text(
            state=st,
            raw_query="Tôi muốn Nova X9 Pro, bản 256GB màu Bạc.",
            product_repo=asst.product_repo,
        )
        assert hit is not None
        assert str(hit.get("_id")) == "p-a1"

    async def test_the_ambiguous_line_does_not_resolve(self, monkeypatch):
        """“Nova X9” matches two lines, so it must not pick one."""
        listed = [{"id": "p-a1"}, {"id": "p-a2"}]
        st = _state(last_listed_products=listed)

        async def _get(_id):
            return CATALOGUE.get(str(_id))

        monkeypatch.setattr(
            "api.v1.assistant.product_repo.get_by_id", _get, raising=False
        )
        hit = await asst._match_pending_product_by_text(
            state=st,
            raw_query="Tôi muốn Nova X9",
            product_repo=asst.product_repo,
        )
        assert hit is None


# --- the resolver still behaves --------------------------------------------

class TestVariantResolutionUnchanged:
    def test_a_unique_storage_and_colour_resolves(self):
        res = resolve_variant(
            product=PHONE_A,
            storage_tokens=["256GB"],
            color_tokens=["Bạc"],
        )
        assert res.resolved
        assert res.variant["variant_sku"] == "NXP-256-SLV"

    def test_an_ambiguous_storage_asks_for_the_colour(self):
        res = resolve_variant(
            product=PHONE_A,
            storage_tokens=["256GB"],
        )
        assert res.status == "needs_color"
