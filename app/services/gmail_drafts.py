"""Gmail Drafts service for vendor discrepancy emails (Drafts ONLY).

Safety rule (AGENTS.md section 3 & section 5):
- This module ONLY creates drafts via ``users.drafts.create``.
- Outgoing email dispatch is strictly forbidden anywhere in ChallanCheck and
  verified by an automated test in ``tests/test_google_integrations.py``.
- Idempotency: if ``submission.gmail_draft_id`` is already set, returns it
  without calling Gmail again so retries never create duplicate drafts.
"""

from __future__ import annotations

import base64
from decimal import Decimal
from email.mime.text import MIMEText
from typing import Any, Callable, Optional

from app.config import Settings
from app.db import ChallanSubmission
from app.schemas.models import ReconciliationResult
from app.services.google_auth import GoogleIntegrationError, build_gmail_service, call_with_retry


def _fmt_num(val: Optional[Decimal]) -> str:
    if val is None:
        return "N/A"
    return format(val.normalize(), "f")


def build_dispute_email_content(
    submission: ChallanSubmission,
    recon: ReconciliationResult,
) -> tuple[str, str]:
    """Build factual plain-text subject and body for a vendor discrepancy draft."""
    po_label = submission.po_number or "Unknown PO"
    dc_label = submission.challan_no or f"Submission #{submission.id}"
    vendor_label = submission.vendor or "Team"

    subject = f"Delivery Discrepancy — PO {po_label} / Challan {dc_label}"

    lines: list[str] = [
        f"Hello {vendor_label},",
        "",
        f"We reviewed Delivery Challan {dc_label} against Purchase Order {po_label} and noted the following discrepancies requiring clarification before payment clearance:",
        "",
    ]

    if recon.document_flags:
        flags_str = ", ".join(f.value for f in recon.document_flags)
        lines.append(f"- Document flags: {flags_str}")
        for reason in recon.document_reasons:
            lines.append(f"  * {reason}")
        lines.append("")

    flagged_diffs = [
        d for d in recon.line_diffs
        if d.needs_review or any(f.value != "MATCH" for f in d.flags)
    ]
    if flagged_diffs:
        lines.append("Line-item discrepancies:")
        for d in flagged_diffs:
            name = d.po_item_name or d.challan_item_name or "Unnamed item"
            flags_str = ", ".join(f.value for f in d.flags if f.value != "MATCH") or "REVIEW"
            ordered = _fmt_num(d.remaining_before_qty if d.remaining_before_qty is not None else d.ordered_qty)
            received = _fmt_num(d.received_qty if d.received_qty is not None else d.received_raw_qty)
            unit = d.unit or d.received_raw_unit or ""
            lines.append(
                f"- {name} [{flags_str}]: Expected {ordered} {unit}, Received {received} {unit}".rstrip()
            )
            for reason in d.reasons:
                lines.append(f"  * {reason}")
    else:
        lines.append("Please review the attached challan note below.")

    if submission.review_note:
        lines.extend(["", f"Storekeeper note: {submission.review_note}"])

    lines.extend(
        [
            "",
            "Please share a revised Delivery Challan, credit note, or replacement dispatch schedule.",
            "",
            "Regards,",
            "Stores / Purchase Desk",
        ]
    )
    return subject, "\n".join(lines)


def create_dispute_draft(
    submission: ChallanSubmission,
    recon: ReconciliationResult,
    settings: Settings,
    *,
    gmail_service: Any = None,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = __import__("time").sleep,
) -> str:
    """Create a Gmail draft (idempotent) and return the Gmail ``draft_id``."""
    # Idempotency guard: never create a second draft on retry or double-click.
    if submission.gmail_draft_id:
        return submission.gmail_draft_id

    service = gmail_service or build_gmail_service(settings)
    subject, body = build_dispute_email_content(submission, recon)

    message = MIMEText(body, _charset="utf-8")
    message["Subject"] = subject
    if submission.vendor_email and submission.vendor_email.strip():
        message["To"] = submission.vendor_email.strip()

    raw_b64 = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")

    result = call_with_retry(
        lambda: service.users()
        .drafts()
        .create(userId="me", body={"message": {"raw": raw_b64}})
        .execute(),
        max_retries=max_retries,
        sleep_fn=sleep_fn,
    )
    draft_id = str(result.get("id", "")).strip()
    if not draft_id:
        raise GoogleIntegrationError("Gmail Drafts API returned no draft id.")
    return draft_id
