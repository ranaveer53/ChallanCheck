"""SQLAlchemy 2.0 database models and helpers for ChallanCheck.

Supports SQLite locally and Postgres in production (Render) using the same schema.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Engine,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from app.schemas.models import (
    ChallanFingerprint,
    ExtractedChallan,
    LineMatch,
    LLMCallRecord,
    POLine,
    PurchaseOrder,
    ReconciliationResult,
)
from app.services.pii import mask_pii_text


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class PurchaseOrderRow(Base):
    """Cached/seeded Purchase Order (syncs with Google Sheets 'PO Tracker' in Phase 6)."""

    __tablename__ = "purchase_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    po_number: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    vendor: Mapped[str] = mapped_column(String(200), nullable=False)
    po_date: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="OPEN", nullable=False)
    lines_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    def to_schema(self) -> PurchaseOrder:
        raw_lines = json.loads(self.lines_json)
        return PurchaseOrder(
            po_number=self.po_number,
            vendor=self.vendor,
            po_date=self.po_date,
            status=self.status,
            lines=[POLine.model_validate(item) for item in raw_lines],
        )


class ChallanSubmission(Base):
    """One uploaded Delivery Challan / GRN through extraction, review, and decision."""

    __tablename__ = "challan_submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    status: Mapped[str] = mapped_column(String(32), default="NEEDS_REVIEW", index=True, nullable=False)

    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)

    po_number: Mapped[Optional[str]] = mapped_column(String(80), index=True, nullable=True)
    vendor: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    challan_no: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)

    extracted_json: Mapped[str] = mapped_column(Text, nullable=False)
    matches_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    reconciliation_json: Mapped[str] = mapped_column(Text, nullable=False)

    used_manual_fallback: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    human_edited: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    edit_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    reviewed_by: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Phase 6 Google Sheets & Gmail Drafts sync state (idempotency tracking)
    vendor_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    sheets_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    sheets_sync_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    gmail_draft_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    gmail_draft_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    prompt_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    def get_extracted(self) -> ExtractedChallan:
        return ExtractedChallan.model_validate_json(self.extracted_json)

    def get_matches(self) -> list[LineMatch]:
        raw = json.loads(self.matches_json or "[]")
        return [LineMatch.model_validate(item) for item in raw]

    def get_reconciliation(self) -> ReconciliationResult:
        return ReconciliationResult.model_validate_json(self.reconciliation_json)


class LLMCallLog(Base):
    """Observability log row for every Gemini extraction/matching call."""

    __tablename__ = "llm_call_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    submission_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("challan_submissions.id", ondelete="SET NULL"), index=True, nullable=True
    )
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    json_validation_errors: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cached: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AuditEvent(Base):
    """Human and system actions recorded for traceability (PII-masked)."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    submission_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("challan_submissions.id", ondelete="SET NULL"), index=True, nullable=True
    )
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


def normalize_database_url(url: str) -> str:
    """Normalize Render-style ``postgres://`` URLs for SQLAlchemy 2.0."""
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


def create_db_engine(database_url: str) -> Engine:
    normalized = normalize_database_url(database_url)
    connect_args = {"check_same_thread": False} if normalized.startswith("sqlite") else {}
    return create_engine(normalized, connect_args=connect_args, future=True)


def init_db(engine: Engine) -> None:
    Base.metadata.create_all(bind=engine)
    _ensure_phase6_columns(engine)


def _ensure_phase6_columns(engine: Engine) -> None:
    """Safely add Phase 6 sync columns to pre-existing SQLite/Postgres tables."""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    if "challan_submissions" not in inspector.get_table_names():
        return
    existing = {col["name"] for col in inspector.get_columns("challan_submissions")}
    additions = [
        ("vendor_email", "VARCHAR(255)"),
        ("sheets_synced_at", "DATETIME"),
        ("sheets_sync_error", "TEXT"),
        ("gmail_draft_id", "VARCHAR(128)"),
        ("gmail_draft_error", "TEXT"),
    ]
    with engine.begin() as conn:
        for col_name, col_type in additions:
            if col_name not in existing:
                sql_type = "TIMESTAMP WITH TIME ZONE" if (col_type == "DATETIME" and engine.dialect.name == "postgresql") else col_type
                conn.execute(text(f"ALTER TABLE challan_submissions ADD COLUMN {col_name} {sql_type}"))


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def upsert_po(session: Session, po: PurchaseOrder) -> PurchaseOrderRow:
    """Insert or update a Purchase Order row idempotently."""
    existing = session.scalar(select(PurchaseOrderRow).where(PurchaseOrderRow.po_number == po.po_number))
    lines_json = json.dumps([line.model_dump(mode="json") for line in po.lines])
    po_date_str = po.po_date.isoformat() if po.po_date else None
    if existing is None:
        row = PurchaseOrderRow(
            po_number=po.po_number,
            vendor=po.vendor,
            po_date=po_date_str,
            status=po.status,
            lines_json=lines_json,
        )
        session.add(row)
        session.flush()
        return row
    existing.vendor = po.vendor
    existing.po_date = po_date_str
    existing.status = po.status
    existing.lines_json = lines_json
    session.flush()
    return existing


def record_llm_calls(
    session: Session,
    submission_id: Optional[int],
    calls: list[LLMCallRecord],
) -> None:
    for rec in calls:
        session.add(
            LLMCallLog(
                submission_id=submission_id,
                stage=rec.stage,
                prompt_version=rec.prompt_version,
                model=rec.model,
                latency_ms=rec.latency_ms,
                input_tokens=rec.input_tokens,
                output_tokens=rec.output_tokens,
                estimated_cost_usd=rec.estimated_cost_usd,
                json_validation_errors=rec.json_validation_errors,
                error_message=mask_pii_text(rec.error_message) if rec.error_message else None,
                cached=rec.cached,
            )
        )


def log_audit(
    session: Session,
    actor: str,
    action: str,
    details: str = "",
    submission_id: Optional[int] = None,
) -> None:
    session.add(
        AuditEvent(
            submission_id=submission_id,
            actor=actor,
            action=action,
            details=mask_pii_text(details)[:1000],
        )
    )


def get_existing_fingerprints(
    session: Session,
    exclude_submission_id: Optional[int] = None,
    before_submission_id: Optional[int] = None,
) -> list[ChallanFingerprint]:
    """Return prior non-disputed (or already-approved) challan fingerprints.

    Excludes ``DISPUTED`` submissions so a rejected duplicate upload never
    poisons the original valid challan when it is edited and re-reconciled.
    """
    stmt = select(ChallanSubmission).where(ChallanSubmission.status != "DISPUTED")
    if exclude_submission_id is not None:
        stmt = stmt.where(ChallanSubmission.id != exclude_submission_id)
    if before_submission_id is not None:
        stmt = stmt.where(
            (ChallanSubmission.id < before_submission_id)
            | (ChallanSubmission.status == "APPROVED")
        )
    rows = session.scalars(stmt).all()
    return [
        ChallanFingerprint(
            vendor=row.vendor or "",
            challan_no=row.challan_no or "",
            file_hash=row.file_hash,
        )
        for row in rows
    ]


def apply_approved_quantities_to_po(
    session: Session,
    po_row: PurchaseOrderRow,
    reconciliation: ReconciliationResult,
) -> None:
    """Increment ``already_received_qty`` on PO lines when a human approves a GRN."""
    po = po_row.to_schema()
    received_by_line: dict[str, Decimal] = {}
    for diff in reconciliation.line_diffs:
        if diff.po_line_id and diff.received_qty is not None and diff.received_qty > 0:
            received_by_line[diff.po_line_id] = (
                received_by_line.get(diff.po_line_id, Decimal("0")) + diff.received_qty
            )

    if not received_by_line:
        return

    updated_lines: list[POLine] = []
    all_fulfilled = True
    for line in po.lines:
        added = received_by_line.get(line.line_id, Decimal("0"))
        new_received = line.already_received_qty + added
        if new_received < line.ordered_qty:
            all_fulfilled = False
        updated_lines.append(line.model_copy(update={"already_received_qty": new_received}))

    po_row.lines_json = json.dumps([line.model_dump(mode="json") for line in updated_lines])
    po_row.status = "CLOSED" if all_fulfilled else "PARTIAL"
    session.flush()
