"""Strict Pydantic v2 schemas for POs, Delivery Challans, matching, and reconciliation.

Design notes:
- Quantities use ``Decimal`` (never ``float``) to avoid rounding bugs like 0.1 + 0.2 != 0.3.
- Unreadable values from vision extraction must stay ``None`` and be flagged — never guessed.
- One reconciled line can carry multiple flags (for example, SHORT_QTY and DAMAGED together).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ReconciliationFlag(str, Enum):
    """Exact status/review flags produced by the deterministic reconciler."""

    # Core reconciliation outcomes (AGENTS.md section 3)
    MATCH = "MATCH"
    SHORT_QTY = "SHORT_QTY"
    EXCESS_QTY = "EXCESS_QTY"
    DAMAGED = "DAMAGED"
    UNORDERED_ITEM = "UNORDERED_ITEM"
    MISSING_ITEM = "MISSING_ITEM"

    # Guardrail / manual review flags
    UNIT_UNKNOWN = "UNIT_UNKNOWN"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    SIZE_GRADE_MISMATCH = "SIZE_GRADE_MISMATCH"
    UNREADABLE_FIELD = "UNREADABLE_FIELD"
    INVALID_PO_LINE_ID = "INVALID_PO_LINE_ID"
    PARTIAL_SHIPMENT = "PARTIAL_SHIPMENT"
    DAMAGED_EXCEEDS_RECEIVED = "DAMAGED_EXCEEDS_RECEIVED"

    # Document-level flags
    PO_MISSING = "PO_MISSING"
    PO_UNKNOWN = "PO_UNKNOWN"
    DUPLICATE_CHALLAN = "DUPLICATE_CHALLAN"


class POLine(BaseModel):
    """One ordered line item inside a Purchase Order."""

    model_config = ConfigDict(extra="forbid")

    line_id: str = Field(..., min_length=1)
    item_name: str = Field(..., min_length=1)
    sku: Optional[str] = None
    ordered_qty: Decimal = Field(..., gt=0)
    unit: str = Field(..., min_length=1)
    already_received_qty: Decimal = Field(default=Decimal("0"), ge=0)
    # Explicit unit conversion factors to this PO line's unit, e.g. {"bag_25kg": Decimal("25")}
    unit_conversions: dict[str, Decimal] = Field(default_factory=dict)


class PurchaseOrder(BaseModel):
    """A Purchase Order pulled from Google Sheets ('PO Tracker')."""

    model_config = ConfigDict(extra="forbid")

    po_number: str = Field(..., min_length=1)
    vendor: str = Field(..., min_length=1)
    po_date: Optional[date] = None
    status: str = Field(default="OPEN")
    lines: list[POLine] = Field(..., min_length=1)


class ExtractedChallanLine(BaseModel):
    """One line extracted from a Delivery Challan photo/PDF."""

    model_config = ConfigDict(extra="forbid")

    line_index: int = Field(..., ge=0)
    name: Optional[str] = None
    qty: Optional[Decimal] = Field(default=None, ge=0)
    unit: Optional[str] = None
    notes: Optional[str] = None
    pack_size_hint: Optional[Decimal] = Field(default=None, gt=0)
    extraction_confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class ExtractedChallan(BaseModel):
    """Structured Delivery Challan produced by the vision extractor (or manual entry)."""

    model_config = ConfigDict(extra="forbid")

    vendor: Optional[str] = None
    challan_no: Optional[str] = None
    challan_date: Optional[date] = None
    po_ref: Optional[str] = None
    handwritten_notes: Optional[str] = None
    line_items: list[ExtractedChallanLine] = Field(default_factory=list)
    unreadable_fields: list[str] = Field(default_factory=list)
    extraction_confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class LineMatch(BaseModel):
    """Semantic match mapping one extracted challan line to a PO line (or None)."""

    model_config = ConfigDict(extra="forbid")

    challan_line_index: int = Field(..., ge=0)
    po_line_id: Optional[str] = None  # None means "no match" (unordered)
    match_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = Field(default="")
    size_grade_mismatch: bool = False


class ChallanFingerprint(BaseModel):
    """Previously seen challan identity used for duplicate detection."""

    model_config = ConfigDict(extra="forbid")

    vendor: str
    challan_no: str
    file_hash: Optional[str] = None


class LineDiff(BaseModel):
    """Deterministic reconciliation output for a single PO or challan line."""

    model_config = ConfigDict(extra="forbid")

    po_line_id: Optional[str] = None
    po_item_name: Optional[str] = None
    challan_line_index: Optional[int] = None
    challan_item_name: Optional[str] = None

    ordered_qty: Optional[Decimal] = None
    already_received_qty: Optional[Decimal] = None
    remaining_before_qty: Optional[Decimal] = None
    received_raw_qty: Optional[Decimal] = None
    received_raw_unit: Optional[str] = None
    received_qty: Optional[Decimal] = None  # Converted into PO line unit
    unit: Optional[str] = None
    delta_qty: Optional[Decimal] = None  # received_qty - remaining_before_qty

    match_confidence: Optional[float] = None
    extraction_confidence: Optional[float] = None
    notes: Optional[str] = None
    reasons: list[str] = Field(default_factory=list)
    flags: list[ReconciliationFlag] = Field(default_factory=list)
    needs_review: bool = False


class ReconciliationResult(BaseModel):
    """Full deterministic reconciliation result for one Delivery Challan."""

    model_config = ConfigDict(extra="forbid")

    po_number: Optional[str] = None
    vendor: Optional[str] = None
    challan_no: Optional[str] = None
    document_flags: list[ReconciliationFlag] = Field(default_factory=list)
    document_reasons: list[str] = Field(default_factory=list)
    needs_po_selection: bool = False
    is_duplicate: bool = False
    overall_needs_review: bool = False
    line_diffs: list[LineDiff] = Field(default_factory=list)


class LineMatchBatch(BaseModel):
    """Wrapper schema for the semantic matcher LLM JSON response."""

    model_config = ConfigDict(extra="forbid")

    matches: list[LineMatch] = Field(default_factory=list)


class LLMCallRecord(BaseModel):
    """Observability record logged for every LLM call (Phase 4 evals & Phase 5 DB)."""

    model_config = ConfigDict(extra="forbid")

    stage: str = Field(..., min_length=1)  # "extract" or "match"
    prompt_version: str = Field(..., min_length=1)
    model: str = Field(..., min_length=1)
    latency_ms: float = Field(..., ge=0.0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    json_validation_errors: int = Field(default=0, ge=0)
    error_message: Optional[str] = None
    cached: bool = False
