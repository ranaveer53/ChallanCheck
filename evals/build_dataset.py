"""Generate the 50-case truth-first synthetic Delivery Challan evaluation dataset.

Safety & honesty:
- 100% fictional company names, PO numbers, SKUs, phone numbers, and bank placeholders.
- Truth data (PO JSON, expected extraction JSON, expected matches, expected flags) is
  defined FIRST, and challan PNG images are rendered from it with varied layouts & noise.
- Split into 34 ``dev`` cases (used for prompt tuning) and 16 ``holdout`` cases
  (NEVER used for tuning prompts).
- Run with: ``python -m evals.build_dataset``
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.schemas.models import (
    ExtractedChallan,
    ExtractedChallanLine,
    LineMatch,
    POLine,
    PurchaseOrder,
    ReconciliationFlag,
)
from app.services.reconciler import reconcile_challan

ROOT_DIR = Path(__file__).resolve().parent.parent
EVALS_DIR = ROOT_DIR / "evals"
CASES_DIR = EVALS_DIR / "cases"
MANIFEST_PATH = EVALS_DIR / "manifest.json"

# Fixed seed makes image generation fully reproducible.
RNG = random.Random(20261225)

VENDORS = [
    "Apex Fasteners Pvt Ltd (Fictional)",
    "Kaveri Industrial Supplies (Fictional)",
    "Metro Bearings Co (Fictional)",
    "Sahyadri Cutting Tools (Fictional)",
    "Deccan Lubricants Ltd (Fictional)",
    "Narmada Sheet Metals (Fictional)",
    "Vindhya Electricals (Fictional)",
    "Godavari Packaging Works (Fictional)",
]

# Clearly fictional contact lines added to a subset of challans to test PII masking later.
FAKE_PII_FOOTERS = [
    "Ph: +91-90000-00011 | Bank A/C: 000000001234 | IFSC: DEMO0000001",
    "Contact: +91-90000-00022 | A/C No: 000000005678 | IFSC: DEMO0000002",
    None,
    None,
    None,
]

BASE_DATE = date(2026, 12, 1)


@dataclass
class CaseSpec:
    case_id: str
    category: str
    split: str  # "dev" or "holdout"
    description: str
    po: Optional[PurchaseOrder]
    extraction: ExtractedChallan
    matches: list[LineMatch]
    visual_effects: list[str]  # e.g. ["tilt", "blur", "noise", "rotate90", "handwritten_note"]
    fake_footer: Optional[str] = None
    expected_doc_flags: Optional[list[str]] = None
    expected_overall_needs_review: Optional[bool] = None
    expected_needs_po_selection: bool = False


def _line(idx: int, name: str, qty: str | None, unit: str | None, notes: str | None = None) -> ExtractedChallanLine:
    return ExtractedChallanLine(
        line_index=idx,
        name=name,
        qty=Decimal(qty) if qty is not None else None,
        unit=unit,
        notes=notes,
        extraction_confidence=0.95 if qty is not None else 0.65,
    )


def _po_line(
    line_id: str,
    name: str,
    qty: str,
    unit: str,
    sku: str | None = None,
    already_received: str = "0",
    conversions: dict[str, str] | None = None,
) -> POLine:
    return POLine(
        line_id=line_id,
        item_name=name,
        sku=sku,
        ordered_qty=Decimal(qty),
        unit=unit,
        already_received_qty=Decimal(already_received),
        unit_conversions={k: Decimal(v) for k, v in (conversions or {}).items()},
    )


def _build_all_specs() -> list[CaseSpec]:
    specs: list[CaseSpec] = []

    # ------------------------------------------------------------------
    # 1. CLEAN / NEAR-CLEAN EXACT MATCHES (15 cases: 10 dev / 5 holdout)
    # ------------------------------------------------------------------
    clean_catalog = [
        ("SS304 Hex Bolt M10x40", "100", "pcs", "pcs"),
        ("Deep Groove Bearing 6204-2RS", "10", "pcs", "nos"),
        ("Industrial Cutting Coolant", "20", "L", "litres"),
        ("Grinding Wheel 4 inch", "15", "pcs", "pcs"),
        ("Nitrile Safety Gloves", "30", "pcs", "nos"),
        ("V-Belt A42", "6", "pcs", "pcs"),
        ("Hydraulic Oil ISO 46", "25", "L", "ltr"),
        ("Mild Steel Flat Bar 50x6mm", "40", "m", "mtr"),
        ("Carbide Insert CNMG 120408", "20", "pcs", "pcs"),
        ("Cable Tie 200mm Black", "200", "pcs", "nos"),
        ("Welding Electrode E6013", "10", "kg", "kgs"),
        ("Teflon Tape 12mm", "12", "pcs", "pcs"),
    ]
    for i in range(1, 16):
        cid = f"case_{i:03d}"
        split = "dev" if i <= 10 else "holdout"
        vendor = VENDORS[(i - 1) % len(VENDORS)]
        po_no = f"PO-20{i:02d}"
        dc_no = f"DC-30{i:02d}"
        num_items = 2 + (i % 3)  # 2, 3, or 4 lines
        po_lines: list[POLine] = []
        dc_lines: list[ExtractedChallanLine] = []
        matches: list[LineMatch] = []
        for j in range(num_items):
            name, qty, po_u, dc_u = clean_catalog[(i * 2 + j) % len(clean_catalog)]
            lid = f"L{j + 1}"
            po_lines.append(_po_line(lid, name, qty, po_u, sku=f"SKU-{100 + i * 10 + j}"))
            dc_lines.append(_line(j, name, qty, dc_u))
            matches.append(LineMatch(challan_line_index=j, po_line_id=lid, match_confidence=0.96, reason="Exact item match"))
        po = PurchaseOrder(po_number=po_no, vendor=vendor, po_date=BASE_DATE + timedelta(days=i), lines=po_lines)
        dc = ExtractedChallan(
            vendor=vendor,
            challan_no=dc_no,
            challan_date=BASE_DATE + timedelta(days=i + 2),
            po_ref=po_no,
            line_items=dc_lines,
            extraction_confidence=0.96,
        )
        effects = ["noise"] if i % 4 == 0 else []
        specs.append(
            CaseSpec(
                case_id=cid,
                category="clean_match",
                split=split,
                description=f"Clean exact match ({num_items} lines, unit synonym check)",
                po=po,
                extraction=dc,
                matches=matches,
                visual_effects=effects,
                fake_footer=FAKE_PII_FOOTERS[i % len(FAKE_PII_FOOTERS)],
            )
        )

    # ------------------------------------------------------------------
    # 2. NAMING MISMATCHES (10 cases: 7 dev / 3 holdout)
    #    Includes 7 valid naming/SKU matches + 3 size/grade mismatch TRAPS
    # ------------------------------------------------------------------
    naming_cases = [
        # (po_name, po_sku, dc_name, qty, unit, is_trap, desc)
        ("SS304 Hex Bolt M10x40", "BLT-M1040-304", "Hex Blt M10 x 40 SS 304", "100", "pcs", False, "Swapped word order + abbreviation"),
        ("Deep Groove Bearing 6204-2RS", "BRG-6204", "6204 2RS Ball Brg", "10", "pcs", False, "Vendor short description"),
        ("Industrial Cutting Coolant", "CLT-IND-20", "Ind. Cutng Coolnt", "20", "L", False, "Abbreviation + typos"),
        ("Carbide Insert CNMG 120408", "INS-CNMG12", "INS-CNMG12 Insert", "20", "pcs", False, "SKU-led description"),
        ("Hydraulic Oil ISO 46", "OIL-HYD-46", "Hyd Oil 46 Grade", "25", "L", False, "Shortened industrial label"),
        ("Welding Electrode E6013", "WLD-6013", "Weld Rod E-6013", "10", "kg", False, "Synonym (rod vs electrode)"),
        ("Mild Steel Flat Bar 50x6mm", "MS-FLT-506", "MS Flat 50x6 mm", "40", "m", False, "Compact shop-floor wording"),
        # Size / grade mismatch TRAPS (must flag SIZE_GRADE_MISMATCH!)
        ("SS304 Hex Bolt M10x40", "BLT-M1040-304", "Hex Bolt M10x50 SS304", "100", "pcs", True, "TRAP: M10x50 vs M10x40 length mismatch"),
        ("SS304 Hex Bolt M10x40", "BLT-M1040-304", "Hex Bolt M10x40 SS316", "100", "pcs", True, "TRAP: SS316 vs SS304 grade mismatch"),
        ("SS304 Hex Bolt M8x25", "BLT-M825-304", "SS202 Bolt M8x30", "50", "pcs", True, "TRAP: both size and grade mismatch"),
    ]
    for offset, (po_name, sku, dc_name, qty, unit, is_trap, desc) in enumerate(naming_cases):
        idx = 16 + offset
        cid = f"case_{idx:03d}"
        split = "dev" if offset < 7 else "holdout"
        vendor = VENDORS[idx % len(VENDORS)]
        po_no = f"PO-20{idx:02d}"
        dc_no = f"DC-30{idx:02d}"
        po = PurchaseOrder(
            po_number=po_no,
            vendor=vendor,
            po_date=BASE_DATE + timedelta(days=offset + 1),
            lines=[
                _po_line("L1", po_name, qty, unit, sku=sku),
                _po_line("L2", "Teflon Tape 12mm", "10", "pcs", sku="TP-12"),
            ],
        )
        dc = ExtractedChallan(
            vendor=vendor,
            challan_no=dc_no,
            challan_date=BASE_DATE + timedelta(days=offset + 3),
            po_ref=po_no,
            line_items=[
                _line(0, dc_name, qty, unit),
                _line(1, "PTFE Tape 12mm", "10", "nos"),
            ],
            extraction_confidence=0.93,
        )
        matches = [
            LineMatch(
                challan_line_index=0,
                po_line_id="L1",
                match_confidence=0.91 if not is_trap else 0.72,
                reason="Grade/size differs" if is_trap else "Equivalent item wording",
                size_grade_mismatch=is_trap,
            ),
            LineMatch(challan_line_index=1, po_line_id="L2", match_confidence=0.92, reason="PTFE = Teflon tape"),
        ]
        specs.append(
            CaseSpec(
                case_id=cid,
                category="naming_mismatch",
                split=split,
                description=desc,
                po=po,
                extraction=dc,
                matches=matches,
                visual_effects=["tilt", "noise"] if is_trap else ["noise"],
            )
        )

    # ------------------------------------------------------------------
    # 3. UNIT MISMATCHES (10 cases: 7 dev / 3 holdout)
    #    7 convertible (safe table or PO factor) + 3 UNKNOWN box/bag traps
    # ------------------------------------------------------------------
    unit_cases = [
        # (item, po_qty, po_u, conv_map, dc_qty, dc_u, desc)
        ("Nitrile Gloves", "60", "pcs", {}, "5", "dozen", "Safe conversion: 5 dozen = 60 pcs"),
        ("Washer M10 Flat", "120", "pcs", {}, "10", "doz", "Safe conversion: 10 doz = 120 pcs"),
        ("Epoxy Adhesive", "2", "kg", {}, "2000", "g", "Safe conversion: 2000 g = 2 kg"),
        ("Cutting Coolant", "5", "L", {}, "5000", "ml", "Safe conversion: 5000 ml = 5 L"),
        ("Copper Wire 2.5sqmm", "10", "m", {}, "1000", "cm", "Safe conversion: 1000 cm = 10 m"),
        ("Welding Flux", "100", "kg", {"bag_25kg": "25"}, "4", "bag_25kg", "PO factor: 4 bags x 25kg = 100kg"),
        ("Grinding Wheel 4 inch", "40", "pcs", {"pack_10": "10"}, "4", "pack_10", "PO factor: 4 packs x 10 = 40 pcs"),
        # Unknown packaging unit TRAPS (must flag UNIT_UNKNOWN!)
        ("Mounting Bracket", "100", "pcs", {}, "4", "boxes", "TRAP: boxes vs pcs with no PO factor"),
        ("Silica Gel Pouches", "50", "kg", {}, "2", "bags", "TRAP: bags vs kg with no PO factor"),
        ("Hex Nut M10 SS304", "200", "pcs", {}, "8", "packs", "TRAP: packs vs pcs with no PO factor"),
    ]
    for offset, (item, po_qty, po_u, conv, dc_qty, dc_u, desc) in enumerate(unit_cases):
        idx = 26 + offset
        cid = f"case_{idx:03d}"
        split = "dev" if offset < 7 else "holdout"
        vendor = VENDORS[idx % len(VENDORS)]
        po_no = f"PO-20{idx:02d}"
        dc_no = f"DC-30{idx:02d}"
        po = PurchaseOrder(
            po_number=po_no,
            vendor=vendor,
            po_date=BASE_DATE + timedelta(days=offset + 2),
            lines=[_po_line("L1", item, po_qty, po_u, conversions=conv)],
        )
        dc = ExtractedChallan(
            vendor=vendor,
            challan_no=dc_no,
            challan_date=BASE_DATE + timedelta(days=offset + 4),
            po_ref=po_no,
            line_items=[_line(0, item, dc_qty, dc_u)],
            extraction_confidence=0.94,
        )
        matches = [LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95, reason="Exact name, unit differs")]
        specs.append(
            CaseSpec(
                case_id=cid,
                category="unit_mismatch",
                split=split,
                description=desc,
                po=po,
                extraction=dc,
                matches=matches,
                visual_effects=["tilt"] if not conv and dc_u in {"boxes", "bags", "packs"} else [],
                fake_footer=FAKE_PII_FOOTERS[offset % len(FAKE_PII_FOOTERS)],
            )
        )

    # ------------------------------------------------------------------
    # 4. QUANTITY & DAMAGE ISSUES (10 cases: 7 dev / 3 holdout)
    # ------------------------------------------------------------------
    qty_damage_cases = [
        # (item, po_qty, unit, dc_qty, notes, desc)
        ("Industrial Cutting Coolant", "20", "L", "18", "2L leaked in transit", "Short + handwritten leak remark"),
        ("Ceramic Nozzle 6mm", "15", "pcs", "12", "3 broken", "Short + handwritten broken remark"),
        ("Grinding Wheel 4 inch", "20", "pcs", "16", None, "Short quantity without damage"),
        ("Deep Groove Bearing 6204", "10", "pcs", "12", None, "Excess quantity delivered"),
        ("Safety Goggles Clear", "25", "pcs", "25", "2 scratched/damaged", "Full qty with damage remark"),
        ("V-Belt A42", "8", "pcs", "0", "Out of stock - zero supplied", "Zero quantity delivered"),
        ("Aluminium Sheet 2mm", "10", "pcs", "9", "1 bent corner", "Short + bent damage note"),
        ("Mounting Bracket", "10", "pcs", "5", "8 damaged in transit", "TRAP: damaged qty (8) > received qty (5)"),
        ("Hydraulic Oil ISO 46", "30", "L", "25", "5L leaked", "Short + leaked oil remark"),
        ("Carbide Insert CNMG", "40", "pcs", "44", "4 extra sent", "Excess quantity with note"),
    ]
    for offset, (item, po_qty, unit, dc_qty, notes, desc) in enumerate(qty_damage_cases):
        idx = 36 + offset
        cid = f"case_{idx:03d}"
        split = "dev" if offset < 7 else "holdout"
        vendor = VENDORS[idx % len(VENDORS)]
        po_no = f"PO-20{idx:02d}"
        dc_no = f"DC-30{idx:02d}"
        po = PurchaseOrder(
            po_number=po_no,
            vendor=vendor,
            po_date=BASE_DATE + timedelta(days=offset + 5),
            lines=[
                _po_line("L1", item, po_qty, unit),
                _po_line("L2", "SS304 Washer M10", "50", "pcs"),
            ],
        )
        dc = ExtractedChallan(
            vendor=vendor,
            challan_no=dc_no,
            challan_date=BASE_DATE + timedelta(days=offset + 7),
            po_ref=po_no,
            line_items=[
                _line(0, item, dc_qty, unit, notes=notes),
                _line(1, "SS304 Washer M10", "50", "pcs"),
            ],
            extraction_confidence=0.92,
        )
        matches = [
            LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.94, reason="Matched item"),
            LineMatch(challan_line_index=1, po_line_id="L2", match_confidence=0.95, reason="Matched washer"),
        ]
        effects = ["handwritten_note", "noise"] if notes else ["noise"]
        specs.append(
            CaseSpec(
                case_id=cid,
                category="qty_damage",
                split=split,
                description=desc,
                po=po,
                extraction=dc,
                matches=matches,
                visual_effects=effects,
            )
        )

    # ------------------------------------------------------------------
    # 5. STRUCTURAL TRAPS (5 cases: 3 dev / 2 holdout)
    # ------------------------------------------------------------------
    # case_046 (dev): Partial shipment Lot 2 (60 already received, 40 now -> MATCH)
    specs.append(
        CaseSpec(
            case_id="case_046",
            category="structural_trap",
            split="dev",
            description="Partial shipment Lot 2 (60 already received + 40 now = 100 complete)",
            po=PurchaseOrder(
                po_number="PO-2046",
                vendor=VENDORS[0],
                po_date=BASE_DATE + timedelta(days=1),
                status="PARTIAL",
                lines=[_po_line("L1", "Mounting Bracket", "100", "pcs", already_received="60")],
            ),
            extraction=ExtractedChallan(
                vendor=VENDORS[0],
                challan_no="DC-3046-LOT2",
                challan_date=BASE_DATE + timedelta(days=8),
                po_ref="PO-2046",
                line_items=[_line(0, "Mounting Bracket", "40", "pcs", notes="Final Lot 2 balance")],
                extraction_confidence=0.94,
            ),
            matches=[LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95, reason="Partial lot 2")],
            visual_effects=["noise"],
        )
    )

    # case_047 (dev): Unordered extra item
    specs.append(
        CaseSpec(
            case_id="case_047",
            category="structural_trap",
            split="dev",
            description="Unordered extra item included on challan",
            po=PurchaseOrder(
                po_number="PO-2047",
                vendor=VENDORS[1],
                po_date=BASE_DATE + timedelta(days=2),
                lines=[_po_line("L1", "Deep Groove Bearing 6204-2RS", "10", "pcs")],
            ),
            extraction=ExtractedChallan(
                vendor=VENDORS[1],
                challan_no="DC-3047",
                challan_date=BASE_DATE + timedelta(days=5),
                po_ref="PO-2047",
                line_items=[
                    _line(0, "Deep Groove Bearing 6204-2RS", "10", "pcs"),
                    _line(1, "M8 Flat Washer", "50", "pcs"),
                ],
                extraction_confidence=0.94,
            ),
            matches=[
                LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.95, reason="Matched bearing"),
                LineMatch(challan_line_index=1, po_line_id=None, match_confidence=0.92, reason="Not on PO"),
            ],
            visual_effects=["tilt"],
        )
    )

    # case_048 (dev): Missing PO number
    specs.append(
        CaseSpec(
            case_id="case_048",
            category="structural_trap",
            split="dev",
            description="Missing PO number — must pause for manual PO selection",
            po=None,
            extraction=ExtractedChallan(
                vendor=VENDORS[2],
                challan_no="DC-3048",
                challan_date=BASE_DATE + timedelta(days=6),
                po_ref=None,
                line_items=[_line(0, "V-Belt A42", "6", "pcs")],
                extraction_confidence=0.92,
            ),
            matches=[],
            visual_effects=["noise"],
            expected_doc_flags=[ReconciliationFlag.PO_MISSING.value],
            expected_overall_needs_review=True,
            expected_needs_po_selection=True,
        )
    )

    # case_049 (holdout): Skewed & blurry scan with short delivery
    specs.append(
        CaseSpec(
            case_id="case_049",
            category="structural_trap",
            split="holdout",
            description="Skewed and blurry scan containing a short delivery",
            po=PurchaseOrder(
                po_number="PO-2049",
                vendor=VENDORS[3],
                po_date=BASE_DATE + timedelta(days=3),
                lines=[
                    _po_line("L1", "Carbide Insert CNMG 120408", "20", "pcs"),
                    _po_line("L2", "Grinding Wheel 4 inch", "10", "pcs"),
                ],
            ),
            extraction=ExtractedChallan(
                vendor=VENDORS[3],
                challan_no="DC-3049",
                challan_date=BASE_DATE + timedelta(days=6),
                po_ref="PO-2049",
                line_items=[
                    _line(0, "Carbide Insert CNMG 120408", "18", "pcs"),
                    _line(1, "Grinding Wheel 4 inch", "10", "pcs"),
                ],
                extraction_confidence=0.87,
            ),
            matches=[
                LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.91, reason="Matched insert"),
                LineMatch(challan_line_index=1, po_line_id="L2", match_confidence=0.93, reason="Matched wheel"),
            ],
            visual_effects=["tilt", "blur", "noise"],
        )
    )

    # case_050 (holdout): Rotated 90-degree phone photo trap
    specs.append(
        CaseSpec(
            case_id="case_050",
            category="structural_trap",
            split="holdout",
            description="Rotated 90-degree phone photo trap",
            po=PurchaseOrder(
                po_number="PO-2050",
                vendor=VENDORS[4],
                po_date=BASE_DATE + timedelta(days=4),
                lines=[
                    _po_line("L1", "Hydraulic Oil ISO 46", "25", "L"),
                    _po_line("L2", "Nitrile Safety Gloves", "20", "pcs"),
                ],
            ),
            extraction=ExtractedChallan(
                vendor=VENDORS[4],
                challan_no="DC-3050",
                challan_date=BASE_DATE + timedelta(days=7),
                po_ref="PO-2050",
                line_items=[
                    _line(0, "Hydraulic Oil ISO 46", "25", "L"),
                    _line(1, "Nitrile Safety Gloves", "20", "nos"),
                ],
                extraction_confidence=0.90,
            ),
            matches=[
                LineMatch(challan_line_index=0, po_line_id="L1", match_confidence=0.94, reason="Matched oil"),
                LineMatch(challan_line_index=1, po_line_id="L2", match_confidence=0.94, reason="Matched gloves"),
            ],
            visual_effects=["rotate90", "noise"],
            fake_footer=FAKE_PII_FOOTERS[0],
        )
    )

    return specs


def _load_font(size: int, style: str = "regular") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = {
        "regular": ["arial.ttf", "calibri.ttf", "DejaVuSans.ttf"],
        "bold": ["arialbd.ttf", "calibrib.ttf", "DejaVuSans-Bold.ttf"],
        "mono": ["consola.ttf", "cour.ttf", "DejaVuSansMono.ttf"],
        "hand": ["comic.ttf", "segoesc.ttf", "ariali.ttf", "arial.ttf"],
    }[style]
    for name in candidates:
        for base in (Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/dejavu")):
            path = base / name
            if path.exists():
                try:
                    return ImageFont.truetype(str(path), size=size)
                except OSError:
                    continue
    return ImageFont.load_default()


def _render_challan_image(spec: CaseSpec, index: int) -> Image.Image:
    """Render a realistic, layout-varied synthetic Delivery Challan PNG."""
    layout = index % 4
    bg_palette = [(255, 255, 255), (252, 249, 242), (245, 247, 250), (250, 248, 245)]
    accent_palette = [(25, 55, 109), (30, 81, 40), (74, 44, 92), (45, 45, 45)]
    bg = bg_palette[layout]
    accent = accent_palette[layout]

    width, height = 1000, 760
    img = Image.new("RGB", (width, height), color=bg)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(28, "bold")
    f_sub = _load_font(18, "bold")
    f_body = _load_font(17, "mono" if layout == 2 else "regular")
    f_small = _load_font(14, "regular")
    f_hand = _load_font(20, "hand")

    dc = spec.extraction

    # Header styles vary across the 4 layouts.
    if layout == 0:
        draw.rectangle([30, 30, width - 30, height - 30], outline=accent, width=3)
        draw.rectangle([30, 30, width - 30, 110], fill=accent)
        draw.text((55, 48), "DELIVERY CHALLAN", fill=(255, 255, 255), font=f_title)
        draw.text((55, 82), f"Supplier: {dc.vendor or ''}", fill=(230, 238, 250), font=f_small)
    elif layout == 1:
        draw.line([(40, 112), (width - 40, 112)], fill=accent, width=4)
        draw.text((45, 38), dc.vendor or "Supplier", fill=accent, font=f_title)
        draw.text((45, 76), "DELIVERY CHALLAN / MATERIAL SLIP", fill=(60, 60, 60), font=f_sub)
    elif layout == 2:
        draw.rectangle([40, 35, width - 40, height - 35], outline=(90, 90, 90), width=2)
        draw.text((340, 50), "** DELIVERY CHALLAN **", fill=(30, 30, 30), font=f_title)
        draw.text((60, 92), f"FROM: {dc.vendor or ''}", fill=(40, 40, 40), font=f_body)
    else:
        draw.rectangle([35, 35, width - 35, 108], outline=accent, width=2)
        draw.text((55, 48), "GOODS DELIVERY CHALLAN", fill=accent, font=f_title)
        draw.text((55, 82), f"Issued By: {dc.vendor or ''}", fill=(50, 50, 50), font=f_small)

    # Document metadata block
    meta_y = 132
    draw.text((55, meta_y), f"Challan No : {dc.challan_no or '—'}", fill=(20, 20, 20), font=f_body)
    draw.text((560, meta_y), f"Date   : {dc.challan_date or '—'}", fill=(20, 20, 20), font=f_body)
    draw.text(
        (55, meta_y + 30),
        f"PO Ref No  : {dc.po_ref if dc.po_ref else '(Not specified)'}",
        fill=(20, 20, 20),
        font=f_body,
    )
    draw.text((560, meta_y + 30), "To     : Deccan Precision Works", fill=(20, 20, 20), font=f_body)

    # Table header
    ty = 215
    draw.rectangle([45, ty, width - 45, ty + 38], fill=(230, 234, 240) if layout != 0 else accent)
    hdr_color = (255, 255, 255) if layout == 0 else (20, 20, 20)
    draw.text((60, ty + 9), "Sr", fill=hdr_color, font=f_sub)
    draw.text((115, ty + 9), "Item Description", fill=hdr_color, font=f_sub)
    draw.text((545, ty + 9), "Qty", fill=hdr_color, font=f_sub)
    draw.text((635, ty + 9), "Unit", fill=hdr_color, font=f_sub)
    draw.text((735, ty + 9), "Remarks", fill=hdr_color, font=f_sub)

    row_y = ty + 48
    handwritten_notes: list[str] = []
    for item in dc.line_items:
        draw.line([(45, row_y + 42), (width - 45, row_y + 42)], fill=(195, 195, 195), width=1)
        draw.text((62, row_y + 8), str(item.line_index + 1), fill=(25, 25, 25), font=f_body)
        draw.text((115, row_y + 8), item.name or "", fill=(25, 25, 25), font=f_body)
        qty_str = str(item.qty) if item.qty is not None else "??"
        draw.text((547, row_y + 8), qty_str, fill=(25, 25, 25), font=f_body)
        draw.text((635, row_y + 8), item.unit or "", fill=(25, 25, 25), font=f_body)
        if item.notes:
            note_color = (170, 25, 25) if "handwritten_note" in spec.visual_effects else (35, 35, 130)
            note_font = _load_font(16, "hand") if "handwritten_note" in spec.visual_effects else f_small
            draw.text((730, row_y + 8), item.notes[:24], fill=note_color, font=note_font)
            if len(item.notes) > 24:
                handwritten_notes.append(f"Line {item.line_index + 1}: {item.notes}")
        row_y += 54

    # Optional faint margin handwritten note overlay for realism
    if handwritten_notes or "handwritten_note" in spec.visual_effects:
        margin_text = handwritten_notes[0] if handwritten_notes else f"Note: {dc.line_items[0].notes or ''}"
        if margin_text.strip() != "Note:":
            note_layer = Image.new("RGBA", (520, 60), (0, 0, 0, 0))
            nd = ImageDraw.Draw(note_layer)
            nd.text((8, 10), margin_text, fill=(22, 52, 165, 220), font=f_hand)
            note_rot = note_layer.rotate(RNG.uniform(-4.5, 4.5), expand=True, resample=Image.BICUBIC)
            img.paste(note_rot, (55, max(row_y + 40, 500)), note_rot)

    # Optional faint stamp box
    if index % 3 == 0:
        stamp = Image.new("RGBA", (220, 75), (0, 0, 0, 0))
        sd = ImageDraw.Draw(stamp)
        sd.rectangle([4, 4, 215, 70], outline=(35, 80, 155, 110), width=3)
        sd.text((28, 22), "GATE RECEIVED", fill=(35, 80, 155, 110), font=f_sub)
        stamp_rot = stamp.rotate(RNG.uniform(-10, 10), expand=True, resample=Image.BICUBIC)
        img.paste(stamp_rot, (700, 585), stamp_rot)

    # Signature lines & fictional footer (synthetic PII testing)
    draw.line([(55, 635), (260, 635)], fill=(80, 80, 80), width=1)
    draw.text((55, 641), "Receiver Signature", fill=(70, 70, 70), font=f_small)
    draw.line([(720, 635), (930, 635)], fill=(80, 80, 80), width=1)
    draw.text((735, 641), "Driver / Supplier", fill=(70, 70, 70), font=f_small)

    if spec.fake_footer:
        draw.text((55, 676), spec.fake_footer, fill=(100, 100, 100), font=f_small)
    draw.text((55, 698), f"[SYNTHETIC TEST DATA - {spec.case_id}]", fill=(140, 140, 140), font=f_small)

    # Apply realistic scan/photo imperfections
    if "tilt" in spec.visual_effects:
        angle = RNG.uniform(-3.8, 3.8)
        if abs(angle) < 1.5:
            angle = 2.6 if angle >= 0 else -2.6
        img = img.rotate(angle, expand=False, fillcolor=(235, 235, 235), resample=Image.BICUBIC)
    if "blur" in spec.visual_effects:
        img = img.filter(ImageFilter.GaussianBlur(radius=1.15))
    if "noise" in spec.visual_effects:
        pixels = img.load()
        for _ in range(4500):
            x = RNG.randint(0, width - 1)
            y = RNG.randint(0, height - 1)
            r, g, b = pixels[x, y]
            delta = RNG.randint(-18, 18)
            pixels[x, y] = (
                max(0, min(255, r + delta)),
                max(0, min(255, g + delta)),
                max(0, min(255, b + delta)),
            )
    if "rotate90" in spec.visual_effects:
        img = img.rotate(90, expand=True)

    return img


def build_all_cases() -> list[dict[str, Any]]:
    CASES_DIR.mkdir(parents=True, exist_ok=True)
    specs = _build_all_specs()
    manifest_entries: list[dict[str, Any]] = []

    for idx, spec in enumerate(specs, start=1):
        case_dir = CASES_DIR / spec.case_id
        case_dir.mkdir(parents=True, exist_ok=True)

        # Compute deterministic expected reconciliation from the ground-truth inputs.
        expected_rec = reconcile_challan(spec.extraction, spec.po, spec.matches)

        po_path = case_dir / "po.json"
        gt_path = case_dir / "ground_truth.json"
        img_path = case_dir / "challan.png"

        po_payload = spec.po.model_dump(mode="json") if spec.po is not None else None
        po_path.write_text(json.dumps(po_payload, indent=2), encoding="utf-8")

        gt_payload = {
            "case_id": spec.case_id,
            "category": spec.category,
            "split": spec.split,
            "description": spec.description,
            "visual_effects": spec.visual_effects,
            "expected_extraction": spec.extraction.model_dump(mode="json"),
            "expected_matches": [m.model_dump(mode="json") for m in spec.matches],
            "expected_reconciliation": expected_rec.model_dump(mode="json"),
        }
        gt_path.write_text(json.dumps(gt_payload, indent=2), encoding="utf-8")

        image = _render_challan_image(spec, idx)
        image.save(img_path, format="PNG")

        manifest_entries.append(
            {
                "case_id": spec.case_id,
                "category": spec.category,
                "split": spec.split,
                "description": spec.description,
                "po_path": f"evals/cases/{spec.case_id}/po.json",
                "challan_image_path": f"evals/cases/{spec.case_id}/challan.png",
                "ground_truth_path": f"evals/cases/{spec.case_id}/ground_truth.json",
                "has_discrepancy": expected_rec.overall_needs_review,
                "source": "synthetic",
            }
        )

    manifest = {
        "total_cases": len(manifest_entries),
        "dev_count": sum(1 for e in manifest_entries if e["split"] == "dev"),
        "holdout_count": sum(1 for e in manifest_entries if e["split"] == "holdout"),
        "cases": manifest_entries,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_entries


if __name__ == "__main__":
    entries = build_all_cases()
    print(f"Generated {len(entries)} synthetic eval cases in {CASES_DIR}")
    by_cat: dict[str, int] = {}
    for e in entries:
        by_cat[e["category"]] = by_cat.get(e["category"], 0) + 1
    for cat, count in by_cat.items():
        print(f"  - {cat}: {count}")
