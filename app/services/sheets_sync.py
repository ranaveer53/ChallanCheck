"""Google Sheets sync service ('PO Tracker', 'GRN Log', 'Exceptions').

Uses direct Google Sheets API v4 calls with exponential backoff retries and
idempotency keys so retries or repeated clicks never create duplicate rows.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Optional

from sqlalchemy.orm import Session

from app.config import Settings
from app.db import ChallanSubmission, upsert_po
from app.schemas.models import POLine, PurchaseOrder, ReconciliationResult
from app.services.google_auth import GoogleIntegrationError, build_sheets_service, call_with_retry
from app.services.pii import mask_pii_text

GRN_LOG_HEADERS = [
    "idem_key",
    "synced_at_utc",
    "submission_id",
    "po_number",
    "vendor",
    "challan_no",
    "status",
    "reviewed_by",
    "human_edited",
    "flags",
    "review_note",
]

EXCEPTIONS_HEADERS = [
    "idem_key",
    "synced_at_utc",
    "submission_id",
    "po_number",
    "vendor",
    "challan_no",
    "po_line_id",
    "item_name",
    "ordered_qty",
    "received_qty",
    "delta_qty",
    "flags",
    "reasons",
    "status",
    "gmail_draft_id",
    "review_note",
]


@dataclass(frozen=True)
class SheetWriteResult:
    grn_rows_appended: int
    exception_rows_appended: int
    skipped_duplicates: int


def _norm_header(name: str) -> str:
    return name.strip().lower().replace(" ", "_").replace("-", "_")


def _parse_decimal(raw: str, default: Optional[Decimal] = None, label: str = "qty") -> Decimal:
    text = (raw or "").strip()
    if not text:
        if default is not None:
            return default
        raise GoogleIntegrationError(f"PO Tracker is missing required numeric value for '{label}'.")
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise GoogleIntegrationError(f"Invalid number '{text}' in PO Tracker column '{label}'.") from exc


def parse_po_tracker_rows(rows: list[list[Any]]) -> list[PurchaseOrder]:
    """Convert raw 2D Google Sheet rows from 'PO Tracker' into ``PurchaseOrder`` models."""
    if not rows:
        return []

    headers = [_norm_header(str(cell)) for cell in rows[0]]
    col_idx = {name: i for i, name in enumerate(headers)}
    required = ("po_number", "vendor", "line_id", "item_name", "ordered_qty", "unit")
    missing = [name for name in required if name not in col_idx]
    if missing:
        raise GoogleIntegrationError(
            f"PO Tracker tab is missing required column(s): {', '.join(missing)}."
        )

    def cell(row: list[Any], name: str) -> str:
        idx = col_idx.get(name)
        if idx is None or idx >= len(row):
            return ""
        return str(row[idx]).strip()

    grouped: dict[str, dict[str, Any]] = {}
    for row_num, row in enumerate(rows[1:], start=2):
        po_number = cell(row, "po_number")
        if not po_number:
            continue  # Skip blank rows.

        vendor = cell(row, "vendor")
        line_id = cell(row, "line_id")
        item_name = cell(row, "item_name")
        unit = cell(row, "unit")
        if not (vendor and line_id and item_name and unit):
            raise GoogleIntegrationError(
                f"PO Tracker row {row_num} is missing vendor, line_id, item_name, or unit."
            )

        ordered_qty = _parse_decimal(cell(row, "ordered_qty"), label="ordered_qty")
        already_received = _parse_decimal(
            cell(row, "already_received_qty"), default=Decimal("0"), label="already_received_qty"
        )
        raw_conv = cell(row, "unit_conversions")
        unit_conversions: dict[str, Decimal] = {}
        if raw_conv:
            try:
                parsed = json.loads(raw_conv)
                if not isinstance(parsed, dict):
                    raise ValueError("must be a JSON object")
                unit_conversions = {str(k): Decimal(str(v)) for k, v in parsed.items()}
            except (json.JSONDecodeError, InvalidOperation, ValueError) as exc:
                raise GoogleIntegrationError(
                    f"PO Tracker row {row_num} has invalid unit_conversions JSON: {raw_conv}"
                ) from exc

        po_entry = grouped.setdefault(
            po_number,
            {
                "po_number": po_number,
                "vendor": vendor,
                "po_date": cell(row, "po_date") or None,
                "status": cell(row, "status") or "OPEN",
                "lines": [],
            },
        )
        po_entry["lines"].append(
            POLine(
                line_id=line_id,
                item_name=item_name,
                sku=cell(row, "sku") or None,
                ordered_qty=ordered_qty,
                unit=unit,
                already_received_qty=already_received,
                unit_conversions=unit_conversions,
            )
        )

    return [PurchaseOrder.model_validate(entry) for entry in grouped.values()]


def _quote_tab(tab_name: str) -> str:
    escaped = tab_name.replace("'", "''")
    return f"'{escaped}'"


def _ensure_headers_and_existing_keys(
    service: Any,
    spreadsheet_id: str,
    tab_name: str,
    headers: list[str],
    *,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = __import__("time").sleep,
) -> set[str]:
    """Ensure row 1 contains headers and return all existing idempotency keys in column A."""
    col_a_range = f"{_quote_tab(tab_name)}!A:A"
    resp = call_with_retry(
        lambda: service.spreadsheets()
        .values()
        .get(spreadsheetId=spreadsheet_id, range=col_a_range)
        .execute(),
        max_retries=max_retries,
        sleep_fn=sleep_fn,
    )
    existing_col = resp.get("values", [])
    if not existing_col:
        header_range = f"{_quote_tab(tab_name)}!A1"
        call_with_retry(
            lambda: service.spreadsheets()
            .values()
            .update(
                spreadsheetId=spreadsheet_id,
                range=header_range,
                valueInputOption="RAW",
                body={"values": [headers]},
            )
            .execute(),
            max_retries=max_retries,
            sleep_fn=sleep_fn,
        )
        return set()

    return {str(row[0]).strip() for row in existing_col[1:] if row and str(row[0]).strip()}


def _append_rows_idempotent(
    service: Any,
    spreadsheet_id: str,
    tab_name: str,
    headers: list[str],
    rows: list[list[Any]],
    *,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = __import__("time").sleep,
) -> tuple[int, int]:
    """Append only rows whose column-A idempotency key is not yet present."""
    if not rows:
        return 0, 0

    existing_keys = _ensure_headers_and_existing_keys(
        service, spreadsheet_id, tab_name, headers, max_retries=max_retries, sleep_fn=sleep_fn
    )
    new_rows = [r for r in rows if str(r[0]).strip() not in existing_keys]
    skipped = len(rows) - len(new_rows)
    if not new_rows:
        return 0, skipped

    append_range = f"{_quote_tab(tab_name)}!A1"
    call_with_retry(
        lambda: service.spreadsheets()
        .values()
        .append(
            spreadsheetId=spreadsheet_id,
            range=append_range,
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": new_rows},
        )
        .execute(),
        max_retries=max_retries,
        sleep_fn=sleep_fn,
    )
    return len(new_rows), skipped


def sync_purchase_orders_from_sheet(
    db: Session,
    settings: Settings,
    *,
    sheets_service: Any = None,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = __import__("time").sleep,
) -> int:
    """Pull rows from 'PO Tracker' and upsert them into the local/production DB."""
    if not settings.google_sheets_spreadsheet_id:
        raise GoogleIntegrationError(
            "GOOGLE_SHEETS_SPREADSHEET_ID is not configured in .env."
        )
    service = sheets_service or build_sheets_service(settings)
    read_range = f"{_quote_tab(settings.google_sheet_po_tab)}!A:Z"
    resp = call_with_retry(
        lambda: service.spreadsheets()
        .values()
        .get(spreadsheetId=settings.google_sheets_spreadsheet_id, range=read_range)
        .execute(),
        max_retries=max_retries,
        sleep_fn=sleep_fn,
    )
    pos = parse_po_tracker_rows(resp.get("values", []))
    for po in pos:
        upsert_po(db, po)
    db.commit()
    return len(pos)


def _fmt_num(val: Optional[Decimal]) -> str:
    if val is None:
        return ""
    return format(val.normalize(), "f")


def build_grn_log_row(submission: ChallanSubmission, recon: ReconciliationResult) -> list[str]:
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    all_flags = sorted(
        {f.value for f in recon.document_flags}
        | {f.value for d in recon.line_diffs for f in d.flags if f.value != "MATCH"}
    )
    return [
        f"SUB-{submission.id}-GRN",
        now_iso,
        str(submission.id),
        submission.po_number or "",
        mask_pii_text(submission.vendor or ""),
        submission.challan_no or "",
        submission.status,
        submission.reviewed_by or "",
        "YES" if submission.human_edited else "NO",
        ", ".join(all_flags) if all_flags else "MATCH",
        mask_pii_text(submission.review_note or ""),
    ]


def build_exception_rows(submission: ChallanSubmission, recon: ReconciliationResult) -> list[list[str]]:
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows: list[list[str]] = []

    if recon.document_flags:
        rows.append(
            [
                f"SUB-{submission.id}-DOC-EX",
                now_iso,
                str(submission.id),
                submission.po_number or "",
                mask_pii_text(submission.vendor or ""),
                submission.challan_no or "",
                "",
                "DOCUMENT",
                "",
                "",
                "",
                ", ".join(f.value for f in recon.document_flags),
                mask_pii_text("; ".join(recon.document_reasons)),
                submission.status,
                submission.gmail_draft_id or "",
                mask_pii_text(submission.review_note or ""),
            ]
        )

    for idx, diff in enumerate(recon.line_diffs):
        non_match_flags = [f.value for f in diff.flags if f.value != "MATCH"]
        if not non_match_flags and not diff.needs_review:
            continue
        line_key = diff.po_line_id or f"LIDX{diff.challan_line_index if diff.challan_line_index is not None else idx}"
        rows.append(
            [
                f"SUB-{submission.id}-{line_key}-{idx}",
                now_iso,
                str(submission.id),
                submission.po_number or "",
                mask_pii_text(submission.vendor or ""),
                submission.challan_no or "",
                diff.po_line_id or "",
                mask_pii_text(diff.po_item_name or diff.challan_item_name or ""),
                _fmt_num(diff.ordered_qty),
                _fmt_num(diff.received_qty if diff.received_qty is not None else diff.received_raw_qty),
                _fmt_num(diff.delta_qty),
                ", ".join(non_match_flags),
                mask_pii_text("; ".join(diff.reasons)),
                submission.status,
                submission.gmail_draft_id or "",
                mask_pii_text(submission.review_note or ""),
            ]
        )

    return rows


def sync_submission_to_sheets(
    submission: ChallanSubmission,
    recon: ReconciliationResult,
    settings: Settings,
    *,
    include_grn_log: bool = True,
    sheets_service: Any = None,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = __import__("time").sleep,
) -> SheetWriteResult:
    """Idempotently write approved GRN / exception rows to Google Sheets."""
    if not settings.google_sheets_spreadsheet_id:
        raise GoogleIntegrationError(
            "GOOGLE_SHEETS_SPREADSHEET_ID is not configured in .env."
        )
    service = sheets_service or build_sheets_service(settings)

    grn_appended = 0
    ex_appended = 0
    skipped = 0

    if include_grn_log:
        grn_appended, s1 = _append_rows_idempotent(
            service,
            settings.google_sheets_spreadsheet_id,
            settings.google_sheet_grn_tab,
            GRN_LOG_HEADERS,
            [build_grn_log_row(submission, recon)],
            max_retries=max_retries,
            sleep_fn=sleep_fn,
        )
        skipped += s1

    exception_rows = build_exception_rows(submission, recon)
    if exception_rows:
        ex_appended, s2 = _append_rows_idempotent(
            service,
            settings.google_sheets_spreadsheet_id,
            settings.google_sheet_exceptions_tab,
            EXCEPTIONS_HEADERS,
            exception_rows,
            max_retries=max_retries,
            sleep_fn=sleep_fn,
        )
        skipped += s2

    return SheetWriteResult(
        grn_rows_appended=grn_appended,
        exception_rows_appended=ex_appended,
        skipped_duplicates=skipped,
    )
