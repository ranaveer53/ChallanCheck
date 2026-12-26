"""Step 1 — Vision LLM Extractor with strict Pydantic validation and retry fallback.

Rules (AGENTS.md section 3):
- Validates output strictly with ``ExtractedChallan``.
- On invalid JSON / schema errors, retries up to 2 times feeding back the validation error.
- If still invalid after retries, falls back to a flagged manual-review ``ExtractedChallan``.
- Masks PII from any error message written to ``LLMCallRecord``.
"""

from __future__ import annotations

import json
import mimetypes
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from app.schemas.models import ExtractedChallan, LLMCallRecord
from app.services.gemini_client import LLMGenerator, load_prompt, parse_json_payload
from app.services.pii import mask_pii_text

MAX_VALIDATION_RETRIES = 2


@dataclass(frozen=True)
class ExtractionOutput:
    """Structured result plus observability records for one extraction call."""

    challan: ExtractedChallan
    calls: list[LLMCallRecord]
    used_manual_fallback: bool = False


def guess_mime_type(file_path: Path) -> str:
    """Return an image/PDF MIME type for Gemini ``Part.from_bytes``."""
    mime, _ = mimetypes.guess_type(str(file_path))
    if mime:
        return mime
    suffix = file_path.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if suffix == ".pdf":
        return "application/pdf"
    return "image/png"


def extract_challan(
    image_bytes: bytes,
    mime_type: str,
    client: LLMGenerator,
    prompt_version: str = "v1",
    max_validation_retries: int = MAX_VALIDATION_RETRIES,
) -> ExtractionOutput:
    """Extract a ``ExtractedChallan`` from image/PDF bytes with validation retries."""
    base_prompt = load_prompt(prompt_version, "extract.txt")
    calls: list[LLMCallRecord] = []
    prompt = base_prompt

    for attempt in range(max_validation_retries + 1):
        try:
            resp = client.generate_json(
                prompt,
                image_bytes=image_bytes,
                mime_type=mime_type,
            )
        except Exception as exc:
            safe_err = mask_pii_text(str(exc))
            calls.append(
                LLMCallRecord(
                    stage="extract",
                    prompt_version=prompt_version,
                    model=client.model_name,
                    latency_ms=0.0,
                    json_validation_errors=0,
                    error_message=safe_err,
                )
            )
            break

        try:
            payload = parse_json_payload(resp.text)
            challan = ExtractedChallan.model_validate(payload)
            if (
                challan.vendor is None
                and challan.challan_no is None
                and challan.po_ref is None
                and not challan.line_items
                and not challan.unreadable_fields
            ):
                raise ValueError("Empty extraction payload: no header fields or line items returned.")
            calls.append(
                LLMCallRecord(
                    stage="extract",
                    prompt_version=prompt_version,
                    model=resp.model,
                    latency_ms=resp.latency_ms,
                    input_tokens=resp.input_tokens,
                    output_tokens=resp.output_tokens,
                    estimated_cost_usd=resp.estimated_cost_usd,
                    json_validation_errors=0,
                )
            )
            return ExtractionOutput(challan=challan, calls=calls, used_manual_fallback=False)
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            safe_err = mask_pii_text(str(exc))
            calls.append(
                LLMCallRecord(
                    stage="extract",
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
                f"{base_prompt}\n\n"
                "PREVIOUS OUTPUT FAILED STRICT JSON/SCHEMA VALIDATION.\n"
                f"Error details: {safe_err[:600]}\n"
                "Fix the JSON structure and return ONLY valid JSON matching the schema."
            )

    # Safe fallback: never invent values; route straight to manual review.
    fallback = ExtractedChallan(
        vendor=None,
        challan_no=None,
        challan_date=None,
        po_ref=None,
        handwritten_notes=None,
        line_items=[],
        unreadable_fields=["extraction_failed_manual_review_required"],
        extraction_confidence=0.0,
    )
    return ExtractionOutput(challan=fallback, calls=calls, used_manual_fallback=True)
