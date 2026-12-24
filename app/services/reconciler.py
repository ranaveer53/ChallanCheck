"""Deterministic Delivery Challan / GRN vs. Purchase Order reconciler.

Pure Python — NO LLM calls anywhere in this module.
All quantity arithmetic uses ``Decimal`` to avoid floating-point errors.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Iterable, Optional

from app.schemas.models import (
    ChallanFingerprint,
    ExtractedChallan,
    ExtractedChallanLine,
    LineDiff,
    LineMatch,
    POLine,
    PurchaseOrder,
    ReconciliationFlag,
    ReconciliationResult,
)

CONFIDENCE_THRESHOLD = 0.85

# Canonical unit aliases so "nos", "pieces", and "pcs" compare cleanly.
UNIT_ALIASES: dict[str, str] = {
    "pc": "pcs",
    "pcs": "pcs",
    "piece": "pcs",
    "pieces": "pcs",
    "no": "pcs",
    "nos": "pcs",
    "number": "pcs",
    "numbers": "pcs",
    "ea": "pcs",
    "each": "pcs",
    "doz": "dozen",
    "dozen": "dozen",
    "dozens": "dozen",
    "dz": "dozen",
    "kg": "kg",
    "kgs": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "g": "g",
    "gm": "g",
    "gms": "g",
    "gram": "g",
    "grams": "g",
    "l": "l",
    "ltr": "l",
    "ltrs": "l",
    "liter": "l",
    "liters": "l",
    "litre": "l",
    "litres": "l",
    "ml": "ml",
    "m": "m",
    "mtr": "m",
    "meter": "m",
    "meters": "m",
    "metre": "m",
    "metres": "m",
    "cm": "cm",
    "mm": "mm",
    "box": "box",
    "boxes": "box",
    "bag": "bag",
    "bags": "bag",
    "set": "set",
    "sets": "set",
    "pack": "pack",
    "packs": "pack",
    "roll": "roll",
    "rolls": "roll",
    "can": "can",
    "cans": "can",
}

# Fixed, universally safe conversion factors: (from_unit, to_unit) -> multiplier.
# Packaging units like "box" or "bag" are deliberately NOT here — they must come
# explicitly from PO data, never guessed.
SAFE_CONVERSIONS: dict[tuple[str, str], Decimal] = {
    ("dozen", "pcs"): Decimal("12"),
    ("pcs", "dozen"): Decimal("1") / Decimal("12"),
    ("g", "kg"): Decimal("0.001"),
    ("kg", "g"): Decimal("1000"),
    ("ml", "l"): Decimal("0.001"),
    ("l", "ml"): Decimal("1000"),
    ("mm", "m"): Decimal("0.001"),
    ("m", "mm"): Decimal("1000"),
    ("cm", "m"): Decimal("0.01"),
    ("m", "cm"): Decimal("100"),
    ("mm", "cm"): Decimal("0.1"),
    ("cm", "mm"): Decimal("10"),
}

_DAMAGE_PATTERN = re.compile(
    r"\b(damag\w*|broken|leak\w*|crack\w*|bent|defec\w*|reject\w*|torn|crush\w*|rust\w*|wet|spoil\w*)\b",
    re.IGNORECASE,
)

# Extracts numeric damaged quantities with optional unit, e.g. "8 damaged",
# "2L leaked", "3 pcs broken", or "damaged: 8".
_DAMAGED_QTY_BEFORE_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(pcs?|nos?|kg|kgs|g|gm|gms|l|ltr|ltrs|litres?|liters?|ml|m|mtr|cm|mm|box(?:es)?|bags?)?\s*"
    r"(?:damag\w*|broken|leak\w*|crack\w*|bent|defec\w*|reject\w*|torn|crush\w*)\b",
    re.IGNORECASE,
)
_DAMAGED_QTY_AFTER_RE = re.compile(
    r"\b(?:damag\w*|broken|leak\w*|crack\w*|bent|defec\w*|reject\w*|torn|crush\w*)\s*[:=-]?\s*"
    r"(\d+(?:\.\d+)?)\s*(pcs?|nos?|kg|kgs|g|gm|gms|l|ltr|ltrs|litres?|liters?|ml|m|mtr|cm|mm|box(?:es)?|bags?)?\b",
    re.IGNORECASE,
)

_PARTIAL_PATTERN = re.compile(
    r"\b(partial|lot\s*\d+|part\s*\d+|balance\s+pending|remaining|next\s+week|installment)\b",
    re.IGNORECASE,
)

# Captures metric fastener/dimension tokens such as M10x40, M10 x 40, M8x1.25x30.
_METRIC_SIZE_PATTERN = re.compile(
    r"\bm(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?(?:\s*[x×]\s*\d+(?:\.\d+)?)?)",
    re.IGNORECASE,
)

# Captures stainless/steel/material grades such as SS304, SS 316, SS316L, EN8, A2-70.
_GRADE_PATTERN = re.compile(
    r"\b(ss\s*304l?|ss\s*316l?|ss\s*202|ss\s*410|en\s*8|en\s*24|a2[-\s]?70|a4[-\s]?80|ms|gi)\b",
    re.IGNORECASE,
)


def normalize_key(value: Optional[str]) -> str:
    """Normalize vendor/challan strings for consistent duplicate matching."""
    if not value:
        return ""
    # Lowercase and remove non-alphanumeric separators so "DC-041" == "dc 041".
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def normalize_unit(unit: Optional[str]) -> str:
    """Normalize common unit spellings (e.g. 'litres' -> 'l', 'nos' -> 'pcs')."""
    if not unit:
        return ""
    cleaned = re.sub(r"\s+", "_", unit.strip().lower())
    return UNIT_ALIASES.get(cleaned, cleaned)


def detect_damage_remark(*texts: Optional[str]) -> bool:
    """Return True if any remark mentions damage, leakage, breakage, or defects."""
    combined = " ".join(t for t in texts if t)
    if not combined:
        return False
    return bool(_DAMAGE_PATTERN.search(combined))


def extract_damaged_qty(
    text: Optional[str], line_unit: Optional[str] = None
) -> Optional[Decimal]:
    """Sum numeric damaged quantities mentioned in a remark when units are compatible.

    Returns ``None`` if no numeric damaged quantity is found or if the remark unit
    cannot be safely compared against ``line_unit``.
    """
    if not text:
        return None

    total = Decimal("0")
    found = False
    target_unit = normalize_unit(line_unit)
    matched_spans: list[tuple[int, int]] = []

    for pattern in (_DAMAGED_QTY_BEFORE_RE, _DAMAGED_QTY_AFTER_RE):
        for match in pattern.finditer(text):
            span = match.span()
            if any(not (span[1] <= s[0] or span[0] >= s[1]) for s in matched_spans):
                continue
            raw_qty = Decimal(match.group(1))
            raw_unit = match.group(2)
            if raw_unit and target_unit:
                converted = convert_quantity(raw_qty, raw_unit, target_unit, {})
                if converted is None:
                    return None
                raw_qty = converted
            total += raw_qty
            matched_spans.append(span)
            found = True

    return total if found else None


def _detect_partial_remark(*texts: Optional[str]) -> bool:
    combined = " ".join(t for t in texts if t)
    if not combined:
        return False
    return bool(_PARTIAL_PATTERN.search(combined))


def extract_size_tokens(text: Optional[str]) -> set[str]:
    """Extract normalized metric size tokens like 'm10x40' from an item name."""
    if not text:
        return set()
    tokens: set[str] = set()
    for match in _METRIC_SIZE_PATTERN.finditer(text):
        diameter = match.group(1)
        rest = re.sub(r"\s*[x×]\s*", "x", match.group(2))
        tokens.add(f"m{diameter}x{rest}")
    return tokens


def extract_grade_tokens(text: Optional[str]) -> set[str]:
    """Extract normalized material grade tokens like 'ss304' or 'ss316'."""
    if not text:
        return set()
    tokens: set[str] = set()
    for match in _GRADE_PATTERN.finditer(text):
        normalized = re.sub(r"[\s-]+", "", match.group(1).lower())
        tokens.add(normalized)
    return tokens


def has_size_or_grade_mismatch(challan_name: Optional[str], po_name: Optional[str]) -> bool:
    """Return True if both sides declare a size or grade that do not agree."""
    c_sizes = extract_size_tokens(challan_name)
    p_sizes = extract_size_tokens(po_name)
    if c_sizes and p_sizes and c_sizes != p_sizes:
        return True

    c_grades = extract_grade_tokens(challan_name)
    p_grades = extract_grade_tokens(po_name)
    if c_grades and p_grades and c_grades != p_grades:
        return True

    return False


def convert_quantity(
    qty: Decimal,
    from_unit: Optional[str],
    to_unit: str,
    po_unit_conversions: dict[str, Decimal],
) -> Optional[Decimal]:
    """Convert ``qty`` into ``to_unit`` using only explicit PO factors or safe constants.

    Returns ``None`` if no verified conversion factor exists. Never guesses pack sizes.
    """
    src = normalize_unit(from_unit)
    dst = normalize_unit(to_unit)

    if not src or not dst:
        return None
    if src == dst:
        return qty

    # First check explicit conversion factors defined on the PO line.
    normalized_po_map = {
        normalize_unit(k): Decimal(str(v)) for k, v in po_unit_conversions.items()
    }
    if src in normalized_po_map:
        return qty * normalized_po_map[src]

    # Next check universally fixed conversions (dozen, g/kg, ml/l, mm/cm/m).
    factor = SAFE_CONVERSIONS.get((src, dst))
    if factor is not None:
        return qty * factor

    return None


def is_duplicate_challan(
    vendor: Optional[str],
    challan_no: Optional[str],
    file_hash: Optional[str],
    existing_challans: Iterable[ChallanFingerprint],
) -> bool:
    """Detect duplicates by uploaded file hash OR normalized (vendor, challan_no)."""
    v_key = normalize_key(vendor)
    c_key = normalize_key(challan_no)

    for prev in existing_challans:
        if file_hash and prev.file_hash and file_hash == prev.file_hash:
            return True
        if v_key and c_key:
            if v_key == normalize_key(prev.vendor) and c_key == normalize_key(prev.challan_no):
                return True
    return False


def _add_unique_flag(flags: list[ReconciliationFlag], flag: ReconciliationFlag) -> None:
    if flag not in flags:
        flags.append(flag)


def reconcile_challan(
    challan: ExtractedChallan,
    po: Optional[PurchaseOrder],
    matches: list[LineMatch],
    existing_challans: Optional[Iterable[ChallanFingerprint]] = None,
    file_hash: Optional[str] = None,
    confidence_threshold: float = CONFIDENCE_THRESHOLD,
) -> ReconciliationResult:
    """Deterministically reconcile an extracted Delivery Challan against a PO."""
    doc_flags: list[ReconciliationFlag] = []
    doc_reasons: list[str] = []

    is_dup = False
    if existing_challans is not None and is_duplicate_challan(
        challan.vendor, challan.challan_no, file_hash, existing_challans
    ):
        is_dup = True
        _add_unique_flag(doc_flags, ReconciliationFlag.DUPLICATE_CHALLAN)
        doc_reasons.append(
            "Duplicate challan detected (matching file hash or normalized vendor + challan_no)."
        )

    if challan.unreadable_fields:
        _add_unique_flag(doc_flags, ReconciliationFlag.UNREADABLE_FIELD)
        doc_reasons.append(
            f"Unreadable document fields: {', '.join(challan.unreadable_fields)}."
        )

    if challan.extraction_confidence < confidence_threshold:
        _add_unique_flag(doc_flags, ReconciliationFlag.LOW_CONFIDENCE)
        doc_reasons.append(
            f"Document extraction confidence {challan.extraction_confidence:.2f} "
            f"is below {confidence_threshold:.2f}."
        )

    # Missing or unknown PO: pause and ask the storekeeper to pick the right PO.
    if po is None:
        if not challan.po_ref or not challan.po_ref.strip():
            _add_unique_flag(doc_flags, ReconciliationFlag.PO_MISSING)
            doc_reasons.append("No PO reference found on challan; please select a PO.")
        else:
            _add_unique_flag(doc_flags, ReconciliationFlag.PO_UNKNOWN)
            doc_reasons.append(
                f"PO reference '{challan.po_ref}' was not found; please select the right PO."
            )
        return ReconciliationResult(
            po_number=None,
            vendor=challan.vendor,
            challan_no=challan.challan_no,
            document_flags=doc_flags,
            document_reasons=doc_reasons,
            needs_po_selection=True,
            is_duplicate=is_dup,
            overall_needs_review=True,
            line_diffs=[],
        )

    po_lines_by_id: dict[str, POLine] = {line.line_id: line for line in po.lines}
    matches_by_idx: dict[int, LineMatch] = {m.challan_line_index: m for m in matches}

    # Group challan lines mapped to valid PO lines; keep invalid/unordered lines separate.
    grouped_for_po: dict[str, list[tuple[ExtractedChallanLine, LineMatch]]] = {
        line.line_id: [] for line in po.lines
    }
    line_diffs: list[LineDiff] = []

    for c_line in challan.line_items:
        match = matches_by_idx.get(c_line.line_index)

        if match is None or match.po_line_id is None:
            flags = [ReconciliationFlag.UNORDERED_ITEM]
            reasons = ["Challan item did not match any line on this PO."]
            if c_line.name is None or c_line.qty is None or c_line.unit is None:
                _add_unique_flag(flags, ReconciliationFlag.UNREADABLE_FIELD)
                reasons.append("One or more fields (name/qty/unit) are unreadable.")
            if detect_damage_remark(c_line.notes):
                _add_unique_flag(flags, ReconciliationFlag.DAMAGED)
                reasons.append(f"Damage remark detected: {c_line.notes}")
                damaged_qty = extract_damaged_qty(c_line.notes, c_line.unit)
                if damaged_qty is not None and c_line.qty is not None and damaged_qty > c_line.qty:
                    _add_unique_flag(flags, ReconciliationFlag.DAMAGED_EXCEEDS_RECEIVED)
                    reasons.append(
                        f"Reported damaged qty ({damaged_qty}) exceeds received qty ({c_line.qty}); verify counts."
                    )
            if c_line.extraction_confidence < confidence_threshold:
                _add_unique_flag(flags, ReconciliationFlag.LOW_CONFIDENCE)
                reasons.append(
                    f"Extraction confidence {c_line.extraction_confidence:.2f} < {confidence_threshold:.2f}."
                )
            line_diffs.append(
                LineDiff(
                    challan_line_index=c_line.line_index,
                    challan_item_name=c_line.name,
                    received_raw_qty=c_line.qty,
                    received_raw_unit=c_line.unit,
                    unit=c_line.unit,
                    match_confidence=match.match_confidence if match else None,
                    extraction_confidence=c_line.extraction_confidence,
                    notes=c_line.notes,
                    reasons=reasons,
                    flags=flags,
                    needs_review=True,
                )
            )
            continue

        # Safety guard: reject any po_line_id invented by the matcher that is not in the PO.
        if match.po_line_id not in po_lines_by_id:
            flags = [ReconciliationFlag.INVALID_PO_LINE_ID, ReconciliationFlag.UNORDERED_ITEM]
            reasons = [
                f"Matcher returned non-existent PO line_id '{match.po_line_id}'; rejected."
            ]
            line_diffs.append(
                LineDiff(
                    challan_line_index=c_line.line_index,
                    challan_item_name=c_line.name,
                    received_raw_qty=c_line.qty,
                    received_raw_unit=c_line.unit,
                    unit=c_line.unit,
                    match_confidence=match.match_confidence,
                    extraction_confidence=c_line.extraction_confidence,
                    notes=c_line.notes,
                    reasons=reasons,
                    flags=flags,
                    needs_review=True,
                )
            )
            continue

        grouped_for_po[match.po_line_id].append((c_line, match))

    # Reconcile every PO line deterministically.
    for po_line in po.lines:
        remaining_before = po_line.ordered_qty - po_line.already_received_qty
        paired = grouped_for_po[po_line.line_id]

        if not paired:
            # No challan line matched this PO line.
            flags = (
                [ReconciliationFlag.MISSING_ITEM]
                if remaining_before > 0
                else [ReconciliationFlag.MATCH]
            )
            reasons = (
                [f"Expected {remaining_before} {po_line.unit}, not found on challan."]
                if remaining_before > 0
                else ["Already fully received in earlier approved challans."]
            )
            line_diffs.append(
                LineDiff(
                    po_line_id=po_line.line_id,
                    po_item_name=po_line.item_name,
                    ordered_qty=po_line.ordered_qty,
                    already_received_qty=po_line.already_received_qty,
                    remaining_before_qty=remaining_before,
                    received_qty=Decimal("0"),
                    unit=po_line.unit,
                    delta_qty=Decimal("0") - remaining_before if remaining_before > 0 else Decimal("0"),
                    flags=flags,
                    reasons=reasons,
                    needs_review=remaining_before > 0,
                )
            )
            continue

        flags: list[ReconciliationFlag] = []
        reasons: list[str] = []
        total_received = Decimal("0")
        unit_unknown = False
        unreadable_qty = False

        # Combine metadata cleanly across matched challan lines (1 line in the common case).
        first_c_line, _ = paired[0]
        combined_names = " | ".join(cl.name or "<unreadable>" for cl, _ in paired)
        combined_notes = " | ".join(cl.notes for cl, _ in paired if cl.notes) or None
        min_ext_conf = min(cl.extraction_confidence for cl, _ in paired)
        min_match_conf = min(m.match_confidence for _, m in paired)

        for c_line, match in paired:
            # Never trust LLM confidence alone: run deterministic size/grade check too.
            if match.size_grade_mismatch or has_size_or_grade_mismatch(
                c_line.name, po_line.item_name
            ):
                _add_unique_flag(flags, ReconciliationFlag.SIZE_GRADE_MISMATCH)
                reasons.append(
                    f"Size/grade mismatch between challan '{c_line.name}' and PO '{po_line.item_name}'."
                )

            if c_line.name is None or c_line.qty is None or c_line.unit is None:
                unreadable_qty = True
                _add_unique_flag(flags, ReconciliationFlag.UNREADABLE_FIELD)
                reasons.append("Unreadable line field (name, qty, or unit is null).")
            else:
                converted = convert_quantity(
                    c_line.qty, c_line.unit, po_line.unit, po_line.unit_conversions
                )
                if converted is None:
                    unit_unknown = True
                    _add_unique_flag(flags, ReconciliationFlag.UNIT_UNKNOWN)
                    reasons.append(
                        f"Cannot convert '{c_line.unit}' to PO unit '{po_line.unit}' without an explicit factor."
                    )
                else:
                    total_received += converted

            if detect_damage_remark(c_line.notes):
                _add_unique_flag(flags, ReconciliationFlag.DAMAGED)
                reasons.append(f"Damage remark detected: {c_line.notes}")
                damaged_qty = extract_damaged_qty(c_line.notes, c_line.unit)
                if damaged_qty is not None and c_line.qty is not None and damaged_qty > c_line.qty:
                    _add_unique_flag(flags, ReconciliationFlag.DAMAGED_EXCEEDS_RECEIVED)
                    reasons.append(
                        f"Reported damaged qty ({damaged_qty}) exceeds received qty ({c_line.qty}); verify counts."
                    )

            if (
                c_line.extraction_confidence < confidence_threshold
                or match.match_confidence < confidence_threshold
            ):
                _add_unique_flag(flags, ReconciliationFlag.LOW_CONFIDENCE)
                reasons.append(
                    f"Confidence below {confidence_threshold:.2f} "
                    f"(extract={c_line.extraction_confidence:.2f}, match={match.match_confidence:.2f})."
                )

        received_qty: Optional[Decimal]
        delta_qty: Optional[Decimal]

        if unit_unknown or unreadable_qty:
            received_qty = None
            delta_qty = None
        else:
            received_qty = total_received
            delta_qty = received_qty - remaining_before

            if delta_qty < 0:
                _add_unique_flag(flags, ReconciliationFlag.SHORT_QTY)
                reasons.append(
                    f"Short delivery: received {received_qty} {po_line.unit} vs remaining {remaining_before} {po_line.unit}."
                )
                if _detect_partial_remark(combined_notes, challan.handwritten_notes):
                    _add_unique_flag(flags, ReconciliationFlag.PARTIAL_SHIPMENT)
                    reasons.append("Remark indicates a partial shipment; confirm balance pending.")
            elif delta_qty > 0:
                _add_unique_flag(flags, ReconciliationFlag.EXCESS_QTY)
                reasons.append(
                    f"Excess delivery: received {received_qty} {po_line.unit} vs remaining {remaining_before} {po_line.unit}."
                )

        if not flags:
            flags.append(ReconciliationFlag.MATCH)
            reasons.append("Exact quantity, unit, and specification match.")

        needs_review = any(f != ReconciliationFlag.MATCH for f in flags)

        line_diffs.append(
            LineDiff(
                po_line_id=po_line.line_id,
                po_item_name=po_line.item_name,
                challan_line_index=first_c_line.line_index if len(paired) == 1 else None,
                challan_item_name=combined_names,
                ordered_qty=po_line.ordered_qty,
                already_received_qty=po_line.already_received_qty,
                remaining_before_qty=remaining_before,
                received_raw_qty=first_c_line.qty if len(paired) == 1 else None,
                received_raw_unit=first_c_line.unit if len(paired) == 1 else None,
                received_qty=received_qty,
                unit=po_line.unit,
                delta_qty=delta_qty,
                match_confidence=min_match_conf,
                extraction_confidence=min_ext_conf,
                notes=combined_notes,
                reasons=reasons,
                flags=flags,
                needs_review=needs_review,
            )
        )

    overall_needs_review = bool(doc_flags) or any(d.needs_review for d in line_diffs)

    return ReconciliationResult(
        po_number=po.po_number,
        vendor=challan.vendor,
        challan_no=challan.challan_no,
        document_flags=doc_flags,
        document_reasons=doc_reasons,
        needs_po_selection=False,
        is_duplicate=is_dup,
        overall_needs_review=overall_needs_review,
        line_diffs=line_diffs,
    )
