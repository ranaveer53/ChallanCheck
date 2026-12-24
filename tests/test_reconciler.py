"""Unit tests for the deterministic GRN/Challan vs. PO reconciler (written first — TDD)."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas.models import (
    ChallanFingerprint,
    ExtractedChallan,
    ExtractedChallanLine,
    LineMatch,
    POLine,
    PurchaseOrder,
    ReconciliationFlag,
)
from app.services.reconciler import (
    convert_quantity,
    detect_damage_remark,
    extract_damaged_qty,
    has_size_or_grade_mismatch,
    is_duplicate_challan,
    reconcile_challan,
)


def _sample_po() -> PurchaseOrder:
    return PurchaseOrder(
        po_number="PO-1042",
        vendor="Sri Balaji Fasteners",
        lines=[
            POLine(
                line_id="L1",
                item_name="SS304 Hex Bolt M10x40",
                ordered_qty=Decimal("100"),
                unit="pcs",
            ),
            POLine(
                line_id="L2",
                item_name="Industrial Cutting Coolant",
                ordered_qty=Decimal("20"),
                unit="L",
            ),
        ],
    )


def test_clean_exact_match() -> None:
    po = _sample_po()
    challan = ExtractedChallan(
        vendor="Sri Balaji Fasteners",
        challan_no="DC-441",
        po_ref="PO-1042",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="Hex Bolt M10x40 SS304",
                qty=Decimal("100"),
                unit="nos",
                extraction_confidence=0.95,
            ),
            ExtractedChallanLine(
                line_index=1,
                name="Cutting Coolant",
                qty=Decimal("20"),
                unit="litres",
                extraction_confidence=0.92,
            ),
        ],
    )
    matches = [
        LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.94),
        LineMatch(challan_line_index=1, po_line_id="L2", match_confidence=0.93),
    ]

    result = reconcile_challan(challan, po, matches)

    assert not result.overall_needs_review
    assert not result.document_flags
    assert len(result.line_diffs) == 2
    for diff in result.line_diffs:
        assert diff.flags == [ReconciliationFlag.MATCH]
        assert diff.delta_qty == Decimal("0")
        assert not diff.needs_review


def test_decimal_precision_no_float_error() -> None:
    po = PurchaseOrder(
        po_number="PO-200",
        vendor="Chem Supply",
        lines=[
            POLine(
                line_id="L1",
                item_name="Solvent A",
                ordered_qty=Decimal("0.3"),
                unit="kg",
            )
        ],
    )
    challan = ExtractedChallan(
        vendor="Chem Supply",
        challan_no="DC-1",
        po_ref="PO-200",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="Solvent A",
                qty=Decimal("0.1"),
                unit="kg",
                extraction_confidence=0.95,
            ),
            ExtractedChallanLine(
                line_index=1,
                name="Solvent A",
                qty=Decimal("0.2"),
                unit="kg",
                extraction_confidence=0.95,
            ),
        ],
    )
    matches = [
        LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95),
        LineMatch(challan_line_index=1, po_line_id="L1", match_confidence=0.95),
    ]

    result = reconcile_challan(challan, po, matches)

    assert len(result.line_diffs) == 1
    assert result.line_diffs[0].received_qty == Decimal("0.3")
    assert result.line_diffs[0].delta_qty == Decimal("0")
    assert result.line_diffs[0].flags == [ReconciliationFlag.MATCH]


def test_short_qty_and_damaged_flags_together() -> None:
    po = _sample_po()
    challan = ExtractedChallan(
        vendor="Sri Balaji Fasteners",
        challan_no="DC-442",
        po_ref="PO-1042",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="SS304 Hex Bolt M10x40",
                qty=Decimal("100"),
                unit="pcs",
                extraction_confidence=0.95,
            ),
            ExtractedChallanLine(
                line_index=1,
                name="Industrial Cutting Coolant",
                qty=Decimal("18"),
                unit="L",
                notes="2L leaked in transit",
                extraction_confidence=0.90,
            ),
        ],
    )
    matches = [
        LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95),
        LineMatch(challan_line_index=1, po_line_id="L2", match_confidence=0.95),
    ]

    result = reconcile_challan(challan, po, matches)

    coolant = next(d for d in result.line_diffs if d.po_line_id == "L2")
    assert ReconciliationFlag.SHORT_QTY in coolant.flags
    assert ReconciliationFlag.DAMAGED in coolant.flags
    assert coolant.delta_qty == Decimal("-2")
    assert coolant.needs_review
    assert result.overall_needs_review


def test_excess_qty_flagged() -> None:
    po = PurchaseOrder(
        po_number="PO-300",
        vendor="V1",
        lines=[POLine(line_id="L1", item_name="Bearing 6204", ordered_qty=Decimal("10"), unit="pcs")],
    )
    challan = ExtractedChallan(
        vendor="V1",
        challan_no="DC-300",
        po_ref="PO-300",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="Bearing 6204",
                qty=Decimal("12"),
                unit="pcs",
                extraction_confidence=0.95,
            )
        ],
    )
    matches = [LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95)]

    result = reconcile_challan(challan, po, matches)
    assert result.line_diffs[0].flags == [ReconciliationFlag.EXCESS_QTY]
    assert result.line_diffs[0].delta_qty == Decimal("2")
    assert result.overall_needs_review


def test_safe_unit_conversions_and_po_table() -> None:
    assert convert_quantity(Decimal("5"), "dozen", "pcs", {}) == Decimal("60")
    assert convert_quantity(Decimal("2500"), "g", "kg", {}) == Decimal("2.5")
    assert convert_quantity(Decimal("2"), "L", "ml", {}) == Decimal("2000")
    assert convert_quantity(Decimal("4"), "bag_25kg", "kg", {"bag_25kg": Decimal("25")}) == Decimal("100")


def test_unknown_box_size_never_guessed() -> None:
    po = PurchaseOrder(
        po_number="PO-400",
        vendor="Sri Balaji Fasteners",
        lines=[
            POLine(
                line_id="L1",
                item_name="Mounting Bracket",
                ordered_qty=Decimal("100"),
                unit="pcs",
            )
        ],
    )
    challan = ExtractedChallan(
        vendor="Sri Balaji Fasteners",
        challan_no="DC-400",
        po_ref="PO-400",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="Mounting Bracket",
                qty=Decimal("4"),
                unit="boxes",
                pack_size_hint=Decimal("25"),  # Hint not in PO data -> must NOT be assumed
                extraction_confidence=0.95,
            )
        ],
    )
    matches = [LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95)]

    result = reconcile_challan(challan, po, matches)
    diff = result.line_diffs[0]
    assert ReconciliationFlag.UNIT_UNKNOWN in diff.flags
    assert diff.received_qty is None
    assert diff.delta_qty is None
    assert diff.needs_review
    assert result.overall_needs_review


def test_size_and_grade_mismatch_detected_even_at_high_confidence() -> None:
    assert has_size_or_grade_mismatch("Bolt M10x50 SS304", "SS304 Hex Bolt M10x40")
    assert has_size_or_grade_mismatch("Bolt M10x40 SS316", "SS304 Hex Bolt M10x40")
    assert not has_size_or_grade_mismatch("Bolt M10 x 40 SS 304", "SS304 Hex Bolt M10x40")

    po = PurchaseOrder(
        po_number="PO-500",
        vendor="Sri Balaji Fasteners",
        lines=[
            POLine(
                line_id="L1",
                item_name="SS304 Hex Bolt M10x40",
                ordered_qty=Decimal("100"),
                unit="pcs",
            )
        ],
    )
    challan = ExtractedChallan(
        vendor="Sri Balaji Fasteners",
        challan_no="DC-500",
        po_ref="PO-500",
        extraction_confidence=0.98,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="Hex Bolt M10x50 SS316",
                qty=Decimal("100"),
                unit="pcs",
                extraction_confidence=0.98,
            )
        ],
    )
    # Even if LLM falsely gives 0.99 confidence, deterministic guard must catch it!
    matches = [LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.99)]

    result = reconcile_challan(challan, po, matches)
    assert ReconciliationFlag.SIZE_GRADE_MISMATCH in result.line_diffs[0].flags
    assert result.line_diffs[0].needs_review
    assert result.overall_needs_review


def test_invalid_po_line_id_rejected() -> None:
    po = _sample_po()
    challan = ExtractedChallan(
        vendor="Sri Balaji Fasteners",
        challan_no="DC-600",
        po_ref="PO-1042",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="SS304 Hex Bolt M10x40",
                qty=Decimal("100"),
                unit="pcs",
                extraction_confidence=0.95,
            )
        ],
    )
    matches = [LineMatch(challan_line_index=0, po_line_id="L999", match_confidence=0.95)]

    result = reconcile_challan(challan, po, matches)
    invalid_diff = next(d for d in result.line_diffs if d.challan_line_index == 0)
    assert ReconciliationFlag.INVALID_PO_LINE_ID in invalid_diff.flags
    assert ReconciliationFlag.UNORDERED_ITEM in invalid_diff.flags
    assert invalid_diff.needs_review
    assert result.overall_needs_review


def test_partial_shipment_uses_cumulative_approved_qty() -> None:
    # Lot 1 already approved: 60 pcs out of 100. Lot 2 brings 40 pcs -> exact completion (MATCH).
    po = PurchaseOrder(
        po_number="PO-700",
        vendor="V1",
        lines=[
            POLine(
                line_id="L1",
                item_name="Bracket",
                ordered_qty=Decimal("100"),
                unit="pcs",
                already_received_qty=Decimal("60"),
            )
        ],
    )
    challan_lot2 = ExtractedChallan(
        vendor="V1",
        challan_no="DC-702",
        po_ref="PO-700",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="Bracket",
                qty=Decimal("40"),
                unit="pcs",
                extraction_confidence=0.95,
            )
        ],
    )
    matches = [LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95)]

    result = reconcile_challan(challan_lot2, po, matches)
    diff = result.line_diffs[0]
    assert diff.remaining_before_qty == Decimal("40")
    assert diff.delta_qty == Decimal("0")
    assert diff.flags == [ReconciliationFlag.MATCH]
    assert not result.overall_needs_review


def test_partial_shipment_first_lot_still_flagged_short_with_partial_hint() -> None:
    po = PurchaseOrder(
        po_number="PO-701",
        vendor="V1",
        lines=[POLine(line_id="L1", item_name="Bracket", ordered_qty=Decimal("100"), unit="pcs")],
    )
    challan_lot1 = ExtractedChallan(
        vendor="V1",
        challan_no="DC-701",
        po_ref="PO-701",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="Bracket",
                qty=Decimal("60"),
                unit="pcs",
                notes="Partial lot 1, balance next week",
                extraction_confidence=0.95,
            )
        ],
    )
    matches = [LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95)]

    result = reconcile_challan(challan_lot1, po, matches)
    diff = result.line_diffs[0]
    assert ReconciliationFlag.SHORT_QTY in diff.flags
    assert ReconciliationFlag.PARTIAL_SHIPMENT in diff.flags
    assert diff.delta_qty == Decimal("-40")
    assert result.overall_needs_review


def test_unordered_and_missing_items() -> None:
    po = _sample_po()
    challan = ExtractedChallan(
        vendor="Sri Balaji Fasteners",
        challan_no="DC-800",
        po_ref="PO-1042",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="SS304 Hex Bolt M10x40",
                qty=Decimal("100"),
                unit="pcs",
                extraction_confidence=0.95,
            ),
            ExtractedChallanLine(
                line_index=1,
                name="M8 Flat Washer",
                qty=Decimal("50"),
                unit="pcs",
                extraction_confidence=0.95,
            ),
        ],
    )
    matches = [
        LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95),
        LineMatch(challan_line_index=1, po_line_id=None, match_confidence=0.90),
    ]

    result = reconcile_challan(challan, po, matches)
    missing = next(d for d in result.line_diffs if d.po_line_id == "L2")
    unordered = next(d for d in result.line_diffs if d.challan_line_index == 1)
    assert missing.flags == [ReconciliationFlag.MISSING_ITEM]
    assert missing.delta_qty == Decimal("-20")
    assert ReconciliationFlag.UNORDERED_ITEM in unordered.flags
    assert result.overall_needs_review


def test_missing_or_unknown_po_requires_manual_selection() -> None:
    challan_no_po = ExtractedChallan(vendor="V1", challan_no="DC-900", po_ref=None)
    res_missing = reconcile_challan(challan_no_po, None, [])
    assert res_missing.needs_po_selection
    assert ReconciliationFlag.PO_MISSING in res_missing.document_flags
    assert res_missing.overall_needs_review

    challan_bad_po = ExtractedChallan(vendor="V1", challan_no="DC-901", po_ref="PO-9999")
    res_unknown = reconcile_challan(challan_bad_po, None, [])
    assert res_unknown.needs_po_selection
    assert ReconciliationFlag.PO_UNKNOWN in res_unknown.document_flags
    assert res_unknown.overall_needs_review


def test_duplicate_detection_vendor_and_challan_no_and_file_hash() -> None:
    existing = [
        ChallanFingerprint(vendor="Sri Balaji Fasteners", challan_no="DC-041", file_hash="abc123")
    ]
    # Same vendor + challan_no with different spacing/case -> duplicate
    assert is_duplicate_challan("sri balaji  fasteners", "dc 041", None, existing)
    # Different vendor with same challan_no -> NOT duplicate
    assert not is_duplicate_challan("Apex Steels", "DC-041", None, existing)
    # Exact same uploaded file hash -> duplicate
    assert is_duplicate_challan("Apex Steels", "DC-999", "abc123", existing)

    po = _sample_po()
    challan = ExtractedChallan(vendor="sri balaji fasteners", challan_no="dc 041", po_ref="PO-1042")
    result = reconcile_challan(challan, po, [], existing_challans=existing)
    assert result.is_duplicate
    assert ReconciliationFlag.DUPLICATE_CHALLAN in result.document_flags
    assert result.overall_needs_review


def test_low_confidence_and_unreadable_fields_flagged() -> None:
    po = PurchaseOrder(
        po_number="PO-950",
        vendor="V1",
        lines=[POLine(line_id="L1", item_name="Bearing 6204", ordered_qty=Decimal("10"), unit="pcs")],
    )
    challan = ExtractedChallan(
        vendor="V1",
        challan_no="DC-950",
        po_ref="PO-950",
        extraction_confidence=0.90,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="Bearing 6204",
                qty=None,  # Unreadable quantity -> must never be guessed
                unit="pcs",
                extraction_confidence=0.72,  # Below 0.85 threshold
            )
        ],
    )
    matches = [LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.80)]

    result = reconcile_challan(challan, po, matches)
    diff = result.line_diffs[0]
    assert ReconciliationFlag.UNREADABLE_FIELD in diff.flags
    assert ReconciliationFlag.LOW_CONFIDENCE in diff.flags
    assert diff.needs_review
    assert result.overall_needs_review


def test_damage_remark_detection() -> None:
    assert detect_damage_remark("2L leaked in transit")
    assert detect_damage_remark("3 broken pieces")
    assert detect_damage_remark("1 box damaged")
    assert not detect_damage_remark("Delivered at gate 2")


def test_schema_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        POLine(
            line_id="L1",
            item_name="Bolt",
            ordered_qty=Decimal("10"),
            unit="pcs",
            unexpected_field="nope",  # type: ignore[call-arg]
        )


def test_two_challan_lines_same_po_line_summed_with_unit_conversion() -> None:
    po = PurchaseOrder(
        po_number="PO-1010",
        vendor="V1",
        lines=[POLine(line_id="L1", item_name="Bearing 6204", ordered_qty=Decimal("40"), unit="pcs")],
    )
    challan = ExtractedChallan(
        vendor="V1",
        challan_no="DC-1010",
        po_ref="PO-1010",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0, name="Bearing 6204", qty=Decimal("2"), unit="dozen", extraction_confidence=0.95
            ),
            ExtractedChallanLine(
                line_index=1, name="Bearing 6204", qty=Decimal("16"), unit="pcs", extraction_confidence=0.95
            ),
        ],
    )
    matches = [
        LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95),
        LineMatch(challan_line_index=1, po_line_id="L1", match_confidence=0.95),
    ]

    result = reconcile_challan(challan, po, matches)
    diff = result.line_diffs[0]
    assert diff.received_qty == Decimal("40")
    assert diff.delta_qty == Decimal("0")
    assert diff.flags == [ReconciliationFlag.MATCH]
    assert not result.overall_needs_review


def test_second_partial_shipment_exceeds_po_quantity() -> None:
    po = PurchaseOrder(
        po_number="PO-1011",
        vendor="V1",
        lines=[
            POLine(
                line_id="L1",
                item_name="Bracket",
                ordered_qty=Decimal("100"),
                unit="pcs",
                already_received_qty=Decimal("60"),
            )
        ],
    )
    challan_lot2 = ExtractedChallan(
        vendor="V1",
        challan_no="DC-1011-B",
        po_ref="PO-1011",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0, name="Bracket", qty=Decimal("50"), unit="pcs", extraction_confidence=0.95
            )
        ],
    )
    matches = [LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95)]

    result = reconcile_challan(challan_lot2, po, matches)
    diff = result.line_diffs[0]
    assert diff.remaining_before_qty == Decimal("40")
    assert diff.received_qty == Decimal("50")
    assert diff.delta_qty == Decimal("10")
    assert diff.flags == [ReconciliationFlag.EXCESS_QTY]
    assert diff.needs_review
    assert result.overall_needs_review


def test_zero_quantity_flagged_short_and_negative_quantity_rejected() -> None:
    po = PurchaseOrder(
        po_number="PO-1012",
        vendor="V1",
        lines=[POLine(line_id="L1", item_name="Bearing 6204", ordered_qty=Decimal("10"), unit="pcs")],
    )
    challan_zero = ExtractedChallan(
        vendor="V1",
        challan_no="DC-1012",
        po_ref="PO-1012",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0, name="Bearing 6204", qty=Decimal("0"), unit="pcs", extraction_confidence=0.95
            )
        ],
    )
    matches = [LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95)]

    result = reconcile_challan(challan_zero, po, matches)
    diff = result.line_diffs[0]
    assert diff.received_qty == Decimal("0")
    assert diff.delta_qty == Decimal("-10")
    assert diff.flags == [ReconciliationFlag.SHORT_QTY]
    assert diff.needs_review
    assert result.overall_needs_review

    with pytest.raises(ValidationError):
        ExtractedChallanLine(line_index=0, name="Bearing 6204", qty=Decimal("-5"), unit="pcs")


def test_damaged_qty_larger_than_received_qty_flagged() -> None:
    assert extract_damaged_qty("8 damaged", "pcs") == Decimal("8")
    assert extract_damaged_qty("2L leaked in transit", "L") == Decimal("2")
    assert extract_damaged_qty("damaged: 6", "pcs") == Decimal("6")
    # Incompatible unit in remark (box vs pcs) must not produce a fake comparison.
    assert extract_damaged_qty("1 box damaged", "pcs") is None

    po = PurchaseOrder(
        po_number="PO-1013",
        vendor="V1",
        lines=[POLine(line_id="L1", item_name="Bracket", ordered_qty=Decimal("10"), unit="pcs")],
    )
    challan = ExtractedChallan(
        vendor="V1",
        challan_no="DC-1013",
        po_ref="PO-1013",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="Bracket",
                qty=Decimal("5"),
                unit="pcs",
                notes="8 damaged in transit",
                extraction_confidence=0.95,
            )
        ],
    )
    matches = [LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95)]

    result = reconcile_challan(challan, po, matches)
    diff = result.line_diffs[0]
    assert ReconciliationFlag.DAMAGED in diff.flags
    assert ReconciliationFlag.DAMAGED_EXCEEDS_RECEIVED in diff.flags
    assert ReconciliationFlag.SHORT_QTY in diff.flags
    assert diff.delta_qty == Decimal("-5")
    assert diff.needs_review
    assert result.overall_needs_review

    # Sanity check: damaged qty <= received qty must NOT trigger DAMAGED_EXCEEDS_RECEIVED.
    challan_ok = ExtractedChallan(
        vendor="V1",
        challan_no="DC-1014",
        po_ref="PO-1013",
        extraction_confidence=0.95,
        line_items=[
            ExtractedChallanLine(
                line_index=0,
                name="Bracket",
                qty=Decimal("10"),
                unit="pcs",
                notes="2 damaged",
                extraction_confidence=0.95,
            )
        ],
    )
    result_ok = reconcile_challan(challan_ok, po, matches)
    assert ReconciliationFlag.DAMAGED in result_ok.line_diffs[0].flags
    assert ReconciliationFlag.DAMAGED_EXCEEDS_RECEIVED not in result_ok.line_diffs[0].flags
