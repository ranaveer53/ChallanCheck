"""Step 2 — Semantic Line-Item Matcher (LLM) with strict PO line_id validation.

Rules (AGENTS.md section 3):
- Maps each extracted challan line to a PO ``line_id`` or ``None`` ("no match").
- Validates output with ``LineMatchBatch`` (retries up to 2 times on bad JSON).
- Rejects any ``po_line_id`` that does not exist in the provided PO (turns it into
  ``po_line_id=None`` with ``match_confidence=0.0`` and a warning reason).
- Masks PII before attaching any error text to ``LLMCallRecord``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from pydantic import ValidationError

from app.schemas.models import (
    ExtractedChallan,
    LineMatch,
    LineMatchBatch,
    LLMCallRecord,
    PurchaseOrder,
)
from app.services.gemini_client import LLMGenerator, load_prompt, parse_json_payload
from app.services.pii import mask_pii_text

MAX_VALIDATION_RETRIES = 2


@dataclass(frozen=True)
class MatchOutput:
    """Validated PO line matches plus observability records."""

    matches: list[LineMatch]
    calls: list[LLMCallRecord]
    rejected_line_ids: list[str]
    used_manual_fallback: bool = False


def _sanitize_matches(
    raw_matches: list[LineMatch],
    po: PurchaseOrder,
    challan: ExtractedChallan,
) -> tuple[list[LineMatch], list[str]]:
    """Reject hallucinated PO line_ids and guarantee one entry per challan line."""
    valid_ids = {line.line_id for line in po.lines}
    rejected: list[str] = []
    by_idx: dict[int, LineMatch] = {}

    for match in raw_matches:
        if match.po_line_id is not None and match.po_line_id not in valid_ids:
            rejected.append(match.po_line_id)
            by_idx[match.challan_line_index] = LineMatch(
                challan_line_index=match.challan_line_index,
                po_line_id=None,
                match_confidence=0.0,
                reason=f"Rejected non-existent PO line_id '{match.po_line_id}'.",
                size_grade_mismatch=match.size_grade_mismatch,
            )
        else:
            by_idx[match.challan_line_index] = match

    ordered: list[LineMatch] = []
    for line in challan.line_items:
        ordered.append(
            by_idx.get(
                line.line_index,
                LineMatch(
                    challan_line_index=line.line_index,
                    po_line_id=None,
                    match_confidence=0.0,
                    reason="No match returned by model; flagged for manual review.",
                ),
            )
        )
    return ordered, rejected


def match_challan_lines(
    challan: ExtractedChallan,
    po: PurchaseOrder,
    client: LLMGenerator,
    prompt_version: str = "v1",
    max_validation_retries: int = MAX_VALIDATION_RETRIES,
) -> MatchOutput:
    """Match extracted challan lines to ``po.lines`` using Gemini."""
    if not challan.line_items:
        return MatchOutput(matches=[], calls=[], rejected_line_ids=[], used_manual_fallback=False)

    base_prompt = load_prompt(prompt_version, "match.txt")
    po_payload = [
        {
            "line_id": line.line_id,
            "item_name": line.item_name,
            "sku": line.sku,
            "ordered_qty": str(line.ordered_qty),
            "unit": line.unit,
        }
        for line in po.lines
    ]
    challan_payload = [
        {
            "challan_line_index": line.line_index,
            "name": line.name,
            "qty": str(line.qty) if line.qty is not None else None,
            "unit": line.unit,
            "notes": line.notes,
        }
        for line in challan.line_items
    ]

    full_prompt = (
        f"{base_prompt}\n\n"
        f"PO LINES (DATA):\n{json.dumps(po_payload, indent=2)}\n\n"
        f"EXTRACTED CHALLAN LINES (DATA):\n{json.dumps(challan_payload, indent=2)}"
    )

    calls: list[LLMCallRecord] = []
    prompt = full_prompt

    for attempt in range(max_validation_retries + 1):
        try:
            resp = client.generate_json(prompt)
        except Exception as exc:
            calls.append(
                LLMCallRecord(
                    stage="match",
                    prompt_version=prompt_version,
                    model=client.model_name,
                    latency_ms=0.0,
                    json_validation_errors=0,
                    error_message=mask_pii_text(str(exc)),
                )
            )
            break

        try:
            payload = parse_json_payload(resp.text)
            batch = LineMatchBatch.model_validate(payload)
            sanitized, rejected = _sanitize_matches(batch.matches, po, challan)
            calls.append(
                LLMCallRecord(
                    stage="match",
                    prompt_version=prompt_version,
                    model=resp.model,
                    latency_ms=resp.latency_ms,
                    input_tokens=resp.input_tokens,
                    output_tokens=resp.output_tokens,
                    estimated_cost_usd=resp.estimated_cost_usd,
                    json_validation_errors=0,
                )
            )
            return MatchOutput(
                matches=sanitized,
                calls=calls,
                rejected_line_ids=rejected,
                used_manual_fallback=False,
            )
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            safe_err = mask_pii_text(str(exc))
            calls.append(
                LLMCallRecord(
                    stage="match",
                    prompt_version=prompt_version,
                    model=resp.model,
                    latency_ms=resp.latency_ms,
                    input_tokens=resp.input_tokens,
                    output_tokens=resp.output_tokens,
                    estimated_cost_usd=resp.estimated_cost_usd,
                    json_validation_errors=1,
                    error_message=safe_err[:500],
                )
            )
            if attempt >= max_validation_retries:
                break
            prompt = (
                f"{full_prompt}\n\n"
                "PREVIOUS OUTPUT FAILED STRICT JSON/SCHEMA VALIDATION.\n"
                f"Error details: {safe_err[:600]}\n"
                "Return ONLY valid JSON matching {\"matches\": [...]}."
            )

    fallback_matches = [
        LineMatch(
            challan_line_index=line.line_index,
            po_line_id=None,
            match_confidence=0.0,
            reason="Matcher failed validation; flagged for manual review.",
        )
        for line in challan.line_items
    ]
    return MatchOutput(
        matches=fallback_matches,
        calls=calls,
        rejected_line_ids=[],
        used_manual_fallback=True,
    )
