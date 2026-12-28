"""FastAPI web application for ChallanCheck (Phase 5).

Single-codebase monolith: FastAPI + Jinja2 + SQLAlchemy + local authenticated uploads.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, load_settings
from app.db import (
    AuditEvent,
    ChallanSubmission,
    LLMCallLog,
    PurchaseOrderRow,
    apply_approved_quantities_to_po,
    create_db_engine,
    get_existing_fingerprints,
    init_db,
    log_audit,
    make_session_factory,
    record_llm_calls,
    utcnow,
)
from app.schemas.models import (
    ExtractedChallan,
    ExtractedChallanLine,
    LineMatch,
    PurchaseOrder,
    ReconciliationResult,
)
from app.security import (
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    SessionData,
    create_session_token,
    generate_storage_name,
    safe_resolve_upload,
    validate_upload_file,
    verify_csrf_token,
    verify_password,
    verify_session_token,
)
from app.services.extractor import extract_challan
from app.services.gemini_client import GeminiClient, LLMGenerator
from app.services.gmail_drafts import create_dispute_draft
from app.services.google_auth import GoogleIntegrationError
from app.services.matcher import match_challan_lines
from app.services.pii import mask_pii_text
from app.services.reconciler import reconcile_challan
from app.services.sheets_sync import sync_purchase_orders_from_sheet, sync_submission_to_sheets

APP_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = APP_DIR / "templates"
STATIC_DIR = APP_DIR / "static"


def _parse_optional_decimal(raw: str, field_label: str) -> Optional[Decimal]:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid number for {field_label}: '{text}'.") from exc
    if value < 0:
        raise ValueError(f"{field_label} cannot be negative.")
    return value


def _parse_optional_date(raw: str) -> Optional[date]:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"Invalid date format '{text}' (expected YYYY-MM-DD).") from exc


def _parse_optional_str(raw: str) -> Optional[str]:
    text = (raw or "").strip()
    return text or None


def _lookup_po_row(session: Session, po_ref: Optional[str]) -> Optional[PurchaseOrderRow]:
    if not po_ref or not po_ref.strip():
        return None
    needle = po_ref.strip().lower()
    rows = session.scalars(select(PurchaseOrderRow)).all()
    for row in rows:
        if row.po_number.strip().lower() == needle:
            return row
    return None


def _submission_status_from_reconciliation(
    recon: ReconciliationResult,
    used_manual_fallback: bool = False,
) -> str:
    if used_manual_fallback or recon.overall_needs_review or recon.needs_po_selection:
        return "NEEDS_REVIEW"
    return "READY"


def _get_session_data(request: Request, settings: Settings) -> Optional[SessionData]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    return verify_session_token(token, settings.secret_key)


def _require_csrf(session_data: SessionData, submitted_token: Optional[str]) -> None:
    if not verify_csrf_token(session_data.csrf_token, submitted_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing CSRF token. Refresh the page and try again.",
        )


def _format_decimal(value: Optional[Decimal]) -> str:
    if value is None:
        return ""
    normalized = value.normalize()
    text = format(normalized, "f")
    return text if text != "-0" else "0"


def _redirect_with_message(url: str, msg: Optional[str] = None, error: Optional[str] = None) -> RedirectResponse:
    params: list[str] = []
    if msg:
        params.append(f"msg={quote(msg)}")
    if error:
        params.append(f"error={quote(error)}")
    full_url = f"{url}?{'&'.join(params)}" if params else url
    return RedirectResponse(url=full_url, status_code=status.HTTP_303_SEE_OTHER)


def create_app(
    settings: Optional[Settings] = None,
    llm_client_factory: Optional[Callable[[Settings], LLMGenerator]] = None,
    sheets_service_factory: Optional[Callable[[Settings], object]] = None,
    gmail_service_factory: Optional[Callable[[Settings], object]] = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or load_settings()
    cfg.require_auth_ready()
    cfg.upload_dir.mkdir(parents=True, exist_ok=True)

    engine = create_db_engine(cfg.database_url)
    init_db(engine)
    session_factory: sessionmaker[Session] = make_session_factory(engine)
    client_factory: Callable[[Settings], LLMGenerator] = llm_client_factory or GeminiClient

    def _sheets_configured() -> bool:
        return sheets_service_factory is not None or cfg.google_sheets_configured

    def _gmail_configured() -> bool:
        return gmail_service_factory is not None or cfg.google_gmail_configured

    def _build_sheets():
        return sheets_service_factory(cfg) if sheets_service_factory is not None else None

    def _build_gmail():
        return gmail_service_factory(cfg) if gmail_service_factory is not None else None

    app = FastAPI(title="ChallanCheck", docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.engine = engine
    app.state.session_factory = session_factory

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters["fmt_dec"] = _format_decimal

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    def get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    def render(
        request: Request,
        name: str,
        context: dict[str, object],
        status_code: int = 200,
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name=name,
            context=context,
            status_code=status_code,
        )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request, msg: Optional[str] = None, error: Optional[str] = None):
        if _get_session_data(request, cfg) is not None:
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        return render(
            request,
            "login.html",
            {
                "session": None,
                "msg": msg,
                "error": error,
                "auth_configured": bool(cfg.demo_password_hash),
                "username_hint": cfg.demo_username if not cfg.is_production else "",
            },
        )

    @app.post("/login")
    def login_submit(
        request: Request,
        username: str = Form(""),
        password: str = Form(""),
        db: Session = Depends(get_db),
    ):
        clean_user = username.strip()
        if not cfg.demo_password_hash:
            return render(
                request,
                "login.html",
                {
                    "session": None,
                    "auth_configured": False,
                    "username_hint": cfg.demo_username if not cfg.is_production else "",
                    "error": "DEMO_PASSWORD_HASH is not configured. Run `python -m app.security --hash` and add it to .env.",
                },
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        user_ok = clean_user == cfg.demo_username
        pass_ok = verify_password(password, cfg.demo_password_hash)
        if not (user_ok and pass_ok):
            log_audit(db, actor=clean_user or "anonymous", action="LOGIN_FAIL", details="Invalid credentials")
            db.commit()
            return render(
                request,
                "login.html",
                {
                    "session": None,
                    "auth_configured": True,
                    "username_hint": cfg.demo_username if not cfg.is_production else "",
                    "error": "Invalid username or password.",
                },
                status_code=status.HTTP_401_UNAUTHORIZED,
            )

        token, _ = create_session_token(cfg.demo_username, cfg.secret_key, SESSION_MAX_AGE_SECONDS)
        log_audit(db, actor=cfg.demo_username, action="LOGIN_OK", details="Signed in")
        db.commit()

        response = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=cfg.is_production,
            path="/",
        )
        return response

    @app.post("/logout")
    def logout_submit(request: Request, csrf_token: str = Form(""), db: Session = Depends(get_db)):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        _require_csrf(session_data, csrf_token)
        log_audit(db, actor=session_data.username, action="LOGOUT", details="Signed out")
        db.commit()
        response = RedirectResponse(url="/login?msg=Signed+out.", status_code=status.HTTP_303_SEE_OTHER)
        response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
        return response

    @app.get("/", response_class=HTMLResponse)
    def dashboard(
        request: Request,
        msg: Optional[str] = None,
        error: Optional[str] = None,
        db: Session = Depends(get_db),
    ):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

        submissions = db.scalars(
            select(ChallanSubmission).order_by(ChallanSubmission.created_at.desc(), ChallanSubmission.id.desc())
        ).all()
        po_rows = db.scalars(select(PurchaseOrderRow).order_by(PurchaseOrderRow.po_number.asc())).all()

        counts = {"NEEDS_REVIEW": 0, "READY": 0, "APPROVED": 0, "DISPUTED": 0}
        items: list[dict[str, object]] = []
        for sub in submissions:
            counts[sub.status] = counts.get(sub.status, 0) + 1
            recon = sub.get_reconciliation()
            items.append(
                {
                    "row": sub,
                    "flags": [f.value for f in recon.document_flags],
                    "line_flags": sorted(
                        {f.value for d in recon.line_diffs for f in d.flags if f.value != "MATCH"}
                    ),
                }
            )

        return render(
            request,
            "dashboard.html",
            {
                "session": session_data,
                "items": items,
                "counts": counts,
                "po_count": len(po_rows),
                "pos": po_rows,
                "msg": msg,
                "error": error,
                "active_model": cfg.gemini_model,
                "sheets_configured": _sheets_configured(),
                "po_tab_name": cfg.google_sheet_po_tab,
            },
        )

    @app.post("/pos/sync")
    def sync_pos_route(
        request: Request,
        csrf_token: str = Form(""),
        db: Session = Depends(get_db),
    ):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        _require_csrf(session_data, csrf_token)

        if not _sheets_configured():
            return _redirect_with_message(
                "/",
                error=(
                    "Google Sheets is not connected yet. Set GOOGLE_SHEETS_SPREADSHEET_ID in .env "
                    "and run `python -m app.services.google_auth --login`."
                ),
            )
        try:
            count = sync_purchase_orders_from_sheet(db, cfg, sheets_service=_build_sheets())
            log_audit(
                db,
                actor=session_data.username,
                action="SYNC_POS",
                details=f"Synced {count} PO(s) from '{cfg.google_sheet_po_tab}'",
            )
            db.commit()
            return _redirect_with_message("/", msg=f"Synced {count} Purchase Order(s) from '{cfg.google_sheet_po_tab}'.")
        except (GoogleIntegrationError, ValueError) as exc:
            log_audit(
                db,
                actor=session_data.username,
                action="SYNC_POS_FAIL",
                details=mask_pii_text(str(exc)),
            )
            db.commit()
            return _redirect_with_message("/", error=str(exc))

    @app.get("/upload", response_class=HTMLResponse)
    def upload_page(
        request: Request,
        msg: Optional[str] = None,
        error: Optional[str] = None,
        db: Session = Depends(get_db),
    ):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        po_rows = db.scalars(select(PurchaseOrderRow).order_by(PurchaseOrderRow.po_number.asc())).all()
        return render(
            request,
            "upload.html",
            {
                "session": session_data,
                "pos": po_rows,
                "max_upload_mb": cfg.max_upload_mb,
                "prompt_version": cfg.prompt_version,
                "active_model": cfg.gemini_model,
                "msg": msg,
                "error": error,
            },
        )

    @app.post("/upload")
    async def upload_submit(
        request: Request,
        csrf_token: str = Form(""),
        po_number_override: str = Form(""),
        challan_file: UploadFile = File(...),
        db: Session = Depends(get_db),
    ):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        _require_csrf(session_data, csrf_token)

        po_rows = db.scalars(select(PurchaseOrderRow).order_by(PurchaseOrderRow.po_number.asc())).all()
        raw_bytes = await challan_file.read(cfg.max_upload_bytes + 1)
        try:
            validated = validate_upload_file(
                filename=challan_file.filename or "",
                declared_content_type=challan_file.content_type,
                data=raw_bytes,
                max_bytes=cfg.max_upload_bytes,
            )
        except ValueError as exc:
            return render(
                request,
                "upload.html",
                {
                    "session": session_data,
                    "pos": po_rows,
                    "max_upload_mb": cfg.max_upload_mb,
                    "prompt_version": cfg.prompt_version,
                    "active_model": cfg.gemini_model,
                    "error": str(exc),
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        stored_name = generate_storage_name(validated.extension)
        target_path = safe_resolve_upload(cfg.upload_dir, stored_name)
        target_path.write_bytes(raw_bytes)

        # Initialize LLM client safely so missing key / client error sends cleanly to manual review.
        all_calls = []
        used_fallback = False
        match_fallback = False
        rejected_ids: list[str] = []
        matches: list[LineMatch] = []

        try:
            client = client_factory(cfg)
            extract_out = extract_challan(
                image_bytes=raw_bytes,
                mime_type=validated.mime_type,
                client=client,
                prompt_version=cfg.prompt_version,
            )
            challan = extract_out.challan
            all_calls.extend(extract_out.calls)
            used_fallback = extract_out.used_manual_fallback
        except Exception as exc:
            client = None
            used_fallback = True
            safe_err = mask_pii_text(str(exc))
            challan = ExtractedChallan(
                unreadable_fields=[f"extraction_unavailable: {safe_err[:120]}"],
                extraction_confidence=0.0,
            )

        override_clean = po_number_override.strip()
        po_row = _lookup_po_row(db, override_clean) if override_clean else _lookup_po_row(db, challan.po_ref)
        po_schema: Optional[PurchaseOrder] = po_row.to_schema() if po_row else None

        if po_schema is not None and not used_fallback and challan.line_items and client is not None:
            try:
                match_out = match_challan_lines(
                    challan=challan,
                    po=po_schema,
                    client=client,
                    prompt_version=cfg.prompt_version,
                )
                matches = match_out.matches
                all_calls.extend(match_out.calls)
                rejected_ids = match_out.rejected_line_ids
                match_fallback = match_out.used_manual_fallback
            except Exception:
                match_fallback = True
                matches = [
                    LineMatch(
                        challan_line_index=line.line_index,
                        po_line_id=None,
                        match_confidence=0.0,
                        reason="Matcher unavailable; flagged for manual review.",
                    )
                    for line in challan.line_items
                ]

        existing_fps = get_existing_fingerprints(db)
        recon = reconcile_challan(
            challan=challan,
            po=po_schema,
            matches=matches,
            existing_challans=existing_fps,
            file_hash=validated.file_hash,
            confidence_threshold=cfg.confidence_threshold,
        )
        if rejected_ids:
            recon = recon.model_copy(
                update={
                    "overall_needs_review": True,
                    "document_reasons": list(recon.document_reasons)
                    + [f"Rejected hallucinated PO line_id(s): {', '.join(rejected_ids)}."],
                }
            )

        initial_status = _submission_status_from_reconciliation(
            recon, used_manual_fallback=(used_fallback or match_fallback)
        )

        submission = ChallanSubmission(
            status=initial_status,
            original_filename=validated.original_filename,
            stored_filename=stored_name,
            mime_type=validated.mime_type,
            file_size_bytes=validated.size_bytes,
            file_hash=validated.file_hash,
            po_number=po_row.po_number if po_row else None,
            vendor=mask_pii_text(challan.vendor) if challan.vendor else None,
            challan_no=challan.challan_no,
            extracted_json=challan.model_dump_json(),
            matches_json=json.dumps([m.model_dump(mode="json") for m in matches]),
            reconciliation_json=recon.model_dump_json(),
            used_manual_fallback=(used_fallback or match_fallback),
            prompt_version=cfg.prompt_version,
        )
        db.add(submission)
        db.flush()

        record_llm_calls(db, submission.id, all_calls)
        log_audit(
            db,
            actor=session_data.username,
            action="UPLOAD_EXTRACT",
            details=(
                f"file={validated.original_filename}, status={initial_status}, "
                f"po={po_row.po_number if po_row else 'NONE'}, fallback={used_fallback or match_fallback}"
            ),
            submission_id=submission.id,
        )
        db.commit()

        return _redirect_with_message(
            f"/submissions/{submission.id}",
            msg="Challan uploaded and processed. Review every flagged item before approving.",
        )

    @app.get("/files/{submission_id}")
    def serve_submission_file(submission_id: int, request: Request, db: Session = Depends(get_db)):
        if _get_session_data(request, cfg) is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")

        submission = db.get(ChallanSubmission, submission_id)
        if submission is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")

        file_path = safe_resolve_upload(cfg.upload_dir, submission.stored_filename)
        if not file_path.exists():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file missing.")

        return FileResponse(
            path=str(file_path),
            media_type=submission.mime_type,
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.get("/submissions/{submission_id}", response_class=HTMLResponse)
    def review_page(
        submission_id: int,
        request: Request,
        msg: Optional[str] = None,
        error: Optional[str] = None,
        db: Session = Depends(get_db),
    ):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

        submission = db.get(ChallanSubmission, submission_id)
        if submission is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

        challan = submission.get_extracted()
        matches = submission.get_matches()
        matches_by_idx = {m.challan_line_index: m for m in matches}
        recon = submission.get_reconciliation()
        po_rows = db.scalars(select(PurchaseOrderRow).order_by(PurchaseOrderRow.po_number.asc())).all()
        selected_po_row = _lookup_po_row(db, submission.po_number)
        selected_po = selected_po_row.to_schema() if selected_po_row else None

        llm_calls = db.scalars(
            select(LLMCallLog)
            .where(LLMCallLog.submission_id == submission.id)
            .order_by(LLMCallLog.id.asc())
        ).all()
        audit_events = db.scalars(
            select(AuditEvent)
            .where(AuditEvent.submission_id == submission.id)
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        ).all()

        return render(
            request,
            "review.html",
            {
                "session": session_data,
                "submission": submission,
                "challan": challan,
                "matches_by_idx": matches_by_idx,
                "recon": recon,
                "pos": po_rows,
                "selected_po": selected_po,
                "llm_calls": llm_calls,
                "audit_events": audit_events,
                "msg": msg,
                "error": error,
            },
        )

    @app.post("/submissions/{submission_id}/reconcile")
    async def reconcile_edit(
        submission_id: int,
        request: Request,
        db: Session = Depends(get_db),
    ):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

        form = await request.form()
        _require_csrf(session_data, str(form.get("csrf_token", "")))

        submission = db.get(ChallanSubmission, submission_id)
        if submission is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")
        if submission.status == "APPROVED":
            return _redirect_with_message(
                f"/submissions/{submission.id}",
                error="Approved GRNs are locked and cannot be edited.",
            )

        prev_challan = submission.get_extracted()
        prev_matches = {m.challan_line_index: m for m in submission.get_matches()}

        selected_po_number = str(form.get("po_number", "")).strip()
        po_row = _lookup_po_row(db, selected_po_number) if selected_po_number else None
        po_schema = po_row.to_schema() if po_row else None
        valid_po_line_ids = {ln.line_id for ln in po_schema.lines} if po_schema else set()

        try:
            challan_date = _parse_optional_date(str(form.get("challan_date", "")))
            names = form.getlist("line_name")
            qtys = form.getlist("line_qty")
            units = form.getlist("line_unit")
            notes_list = form.getlist("line_notes")
            po_line_ids = form.getlist("line_po_line_id")
            orig_indices = form.getlist("line_orig_index")

            new_lines: list[ExtractedChallanLine] = []
            new_matches: list[LineMatch] = []

            for i in range(len(names)):
                name_val = _parse_optional_str(str(names[i]))
                qty_val = _parse_optional_decimal(str(qtys[i]) if i < len(qtys) else "", f"line {i + 1} qty")
                unit_val = _parse_optional_str(str(units[i]) if i < len(units) else "")
                notes_val = _parse_optional_str(str(notes_list[i]) if i < len(notes_list) else "")
                mapped_id = _parse_optional_str(str(po_line_ids[i]) if i < len(po_line_ids) else "")

                # Ignore a completely blank extra row added by mistake.
                if name_val is None and qty_val is None and unit_val is None and notes_val is None:
                    continue

                raw_orig_idx = str(orig_indices[i]).strip() if i < len(orig_indices) else ""
                prev_line_conf = 1.0
                prev_match: Optional[LineMatch] = None
                if raw_orig_idx.isdigit():
                    old_idx = int(raw_orig_idx)
                    prev_match = prev_matches.get(old_idx)
                    for old_line in prev_challan.line_items:
                        if old_line.line_index == old_idx:
                            prev_line_conf = old_line.extraction_confidence
                            break

                new_idx = len(new_lines)
                new_lines.append(
                    ExtractedChallanLine(
                        line_index=new_idx,
                        name=name_val,
                        qty=qty_val,
                        unit=unit_val,
                        notes=notes_val,
                        extraction_confidence=1.0 if prev_match is None else max(prev_line_conf, 0.9),
                    )
                )

                if mapped_id and mapped_id in valid_po_line_ids:
                    new_matches.append(
                        LineMatch(
                            challan_line_index=new_idx,
                            po_line_id=mapped_id,
                            match_confidence=1.0,
                            reason="Confirmed/mapped by human reviewer.",
                            size_grade_mismatch=False,
                        )
                    )
                elif prev_match is not None and (mapped_id == prev_match.po_line_id):
                    # Preserve prior match metadata if reviewer did not change it.
                    new_matches.append(prev_match.model_copy(update={"challan_line_index": new_idx}))
                else:
                    new_matches.append(
                        LineMatch(
                            challan_line_index=new_idx,
                            po_line_id=None,
                            match_confidence=1.0 if mapped_id is None else 0.0,
                            reason=(
                                "Marked unordered by human reviewer."
                                if mapped_id is None
                                else f"Selected PO line_id '{mapped_id}' does not belong to PO."
                            ),
                        )
                    )
        except ValueError as exc:
            return _redirect_with_message(f"/submissions/{submission.id}", error=str(exc))

        updated_vendor = _parse_optional_str(str(form.get("vendor", "")))
        updated_challan_no = _parse_optional_str(str(form.get("challan_no", "")))
        updated_po_ref = _parse_optional_str(str(form.get("po_ref", ""))) or (
            po_row.po_number if po_row else None
        )
        updated_notes = _parse_optional_str(str(form.get("handwritten_notes", "")))

        updated_challan = ExtractedChallan(
            vendor=updated_vendor,
            challan_no=updated_challan_no,
            challan_date=challan_date,
            po_ref=updated_po_ref,
            handwritten_notes=updated_notes,
            line_items=new_lines,
            unreadable_fields=[],
            extraction_confidence=max(prev_challan.extraction_confidence, 0.9),
        )

        existing_fps = get_existing_fingerprints(
            db,
            exclude_submission_id=submission.id,
            before_submission_id=submission.id,
        )
        recon = reconcile_challan(
            challan=updated_challan,
            po=po_schema,
            matches=new_matches,
            existing_challans=existing_fps,
            file_hash=submission.file_hash,
            confidence_threshold=cfg.confidence_threshold,
        )

        submission.po_number = po_row.po_number if po_row else None
        submission.vendor = mask_pii_text(updated_vendor) if updated_vendor else None
        submission.challan_no = updated_challan_no
        submission.extracted_json = updated_challan.model_dump_json()
        submission.matches_json = json.dumps([m.model_dump(mode="json") for m in new_matches])
        submission.reconciliation_json = recon.model_dump_json()
        submission.human_edited = True
        submission.edit_count = (submission.edit_count or 0) + 1
        submission.used_manual_fallback = False
        submission.status = _submission_status_from_reconciliation(recon, used_manual_fallback=False)

        log_audit(
            db,
            actor=session_data.username,
            action="EDIT_RECONCILE",
            details=(
                f"edit #{submission.edit_count}, po={submission.po_number or 'NONE'}, "
                f"lines={len(new_lines)}, new_status={submission.status}"
            ),
            submission_id=submission.id,
        )
        db.commit()

        return _redirect_with_message(
            f"/submissions/{submission.id}",
            msg="Edits saved and reconciler re-run. Review updated flags before approving.",
        )

    @app.post("/submissions/{submission_id}/approve")
    def approve_submission(
        submission_id: int,
        request: Request,
        csrf_token: str = Form(""),
        review_note: str = Form(""),
        acknowledge_warnings: str = Form(""),
        db: Session = Depends(get_db),
    ):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        _require_csrf(session_data, csrf_token)

        submission = db.get(ChallanSubmission, submission_id)
        if submission is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")
        if submission.status == "APPROVED":
            return _redirect_with_message(
                f"/submissions/{submission.id}",
                error="This GRN is already approved.",
            )

        recon = submission.get_reconciliation()
        po_row = _lookup_po_row(db, submission.po_number)
        if po_row is None or recon.needs_po_selection:
            return _redirect_with_message(
                f"/submissions/{submission.id}",
                error="Select a Purchase Order and click 'Save Edits & Re-reconcile' before approving.",
            )

        if recon.is_duplicate and acknowledge_warnings != "yes":
            return _redirect_with_message(
                f"/submissions/{submission.id}",
                error="Duplicate challan flagged. Check the acknowledgement box only if you verified it is NOT a duplicate.",
            )

        if (recon.overall_needs_review or submission.used_manual_fallback) and acknowledge_warnings != "yes":
            return _redirect_with_message(
                f"/submissions/{submission.id}",
                error="Review flags remain open. Check the acknowledgement box to confirm you reviewed them before approving.",
            )

        if not recon.is_duplicate:
            apply_approved_quantities_to_po(db, po_row, recon)

        submission.status = "APPROVED"
        submission.reviewed_by = session_data.username
        submission.reviewed_at = utcnow()
        submission.review_note = mask_pii_text(review_note.strip()) or None

        log_audit(
            db,
            actor=session_data.username,
            action="APPROVE_GRN",
            details=(
                f"po={po_row.po_number}, duplicate_override={recon.is_duplicate}, "
                f"human_edited={submission.human_edited}"
            ),
            submission_id=submission.id,
        )
        db.commit()

        # Sync approved GRN to Google Sheets only after human click & DB commit.
        sheets_note = " (Google Sheets not configured yet — saved locally in DB.)"
        if _sheets_configured():
            try:
                res = sync_submission_to_sheets(
                    submission,
                    recon,
                    cfg,
                    include_grn_log=True,
                    sheets_service=_build_sheets(),
                )
                submission.sheets_synced_at = utcnow()
                submission.sheets_sync_error = None
                log_audit(
                    db,
                    actor=session_data.username,
                    action="SHEETS_SYNC_OK",
                    details=f"grn={res.grn_rows_appended}, exceptions={res.exception_rows_appended}, skipped={res.skipped_duplicates}",
                    submission_id=submission.id,
                )
                db.commit()
                sheets_note = (
                    f" Synced to Google Sheets (GRN: +{res.grn_rows_appended}, "
                    f"Exceptions: +{res.exception_rows_appended}, skipped dupes: {res.skipped_duplicates})."
                )
            except GoogleIntegrationError as exc:
                safe_err = mask_pii_text(str(exc))[:500]
                submission.sheets_sync_error = safe_err
                log_audit(
                    db,
                    actor=session_data.username,
                    action="SHEETS_SYNC_FAIL",
                    details=safe_err,
                    submission_id=submission.id,
                )
                db.commit()
                return _redirect_with_message(
                    f"/submissions/{submission.id}",
                    error=f"GRN approved locally, but Google Sheets sync failed (click Retry): {safe_err}",
                )

        return _redirect_with_message(
            f"/submissions/{submission.id}",
            msg=f"GRN approved and PO received quantities updated.{sheets_note}",
        )

    @app.post("/submissions/{submission_id}/dispute")
    def dispute_submission(
        submission_id: int,
        request: Request,
        csrf_token: str = Form(""),
        review_note: str = Form(""),
        vendor_email: str = Form(""),
        db: Session = Depends(get_db),
    ):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        _require_csrf(session_data, csrf_token)

        submission = db.get(ChallanSubmission, submission_id)
        if submission is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")
        if submission.status == "APPROVED":
            return _redirect_with_message(
                f"/submissions/{submission.id}",
                error="Cannot mark an already-approved GRN as disputed.",
            )

        submission.status = "DISPUTED"
        submission.reviewed_by = session_data.username
        submission.reviewed_at = utcnow()
        submission.review_note = mask_pii_text(review_note.strip()) or "Vendor discrepancy flagged for draft email."
        if vendor_email.strip():
            submission.vendor_email = vendor_email.strip()[:255]

        recon = submission.get_reconciliation()
        log_audit(
            db,
            actor=session_data.username,
            action="DISPUTE_DRAFT",
            details=submission.review_note[:200],
            submission_id=submission.id,
        )
        db.commit()

        notes: list[str] = ["Marked as Disputed."]
        errors: list[str] = []

        if _gmail_configured():
            try:
                draft_id = create_dispute_draft(
                    submission,
                    recon,
                    cfg,
                    gmail_service=_build_gmail(),
                )
                submission.gmail_draft_id = draft_id
                submission.gmail_draft_error = None
                log_audit(
                    db,
                    actor=session_data.username,
                    action="GMAIL_DRAFT_OK",
                    details=f"draft_id={draft_id} (draft only, never auto-sent)",
                    submission_id=submission.id,
                )
                db.commit()
                notes.append(f"Created Gmail draft {draft_id} (never auto-sent).")
            except GoogleIntegrationError as exc:
                safe_err = mask_pii_text(str(exc))[:500]
                submission.gmail_draft_error = safe_err
                db.commit()
                errors.append(f"Gmail draft failed: {safe_err}")
        else:
            notes.append("Gmail OAuth not configured yet — connect in Phase 6 setup to create drafts.")

        if _sheets_configured():
            try:
                res = sync_submission_to_sheets(
                    submission,
                    recon,
                    cfg,
                    include_grn_log=False,
                    sheets_service=_build_sheets(),
                )
                submission.sheets_synced_at = utcnow()
                submission.sheets_sync_error = None
                db.commit()
                notes.append(f"Exceptions synced (+{res.exception_rows_appended}, skipped dupes: {res.skipped_duplicates}).")
            except GoogleIntegrationError as exc:
                safe_err = mask_pii_text(str(exc))[:500]
                submission.sheets_sync_error = safe_err
                db.commit()
                errors.append(f"Sheets Exceptions sync failed: {safe_err}")

        if errors:
            return _redirect_with_message(
                f"/submissions/{submission.id}",
                error=" ".join(notes + errors),
            )
        return _redirect_with_message(
            f"/submissions/{submission.id}",
            msg=" ".join(notes),
        )

    @app.post("/submissions/{submission_id}/retry-sync")
    def retry_sync_submission(
        submission_id: int,
        request: Request,
        csrf_token: str = Form(""),
        db: Session = Depends(get_db),
    ):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
        _require_csrf(session_data, csrf_token)

        submission = db.get(ChallanSubmission, submission_id)
        if submission is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")
        if submission.status not in {"APPROVED", "DISPUTED"}:
            return _redirect_with_message(
                f"/submissions/{submission.id}",
                error="Only Approved or Disputed submissions can be synced externally.",
            )

        recon = submission.get_reconciliation()
        msgs: list[str] = []
        errs: list[str] = []

        if submission.status == "DISPUTED" and _gmail_configured():
            try:
                draft_id = create_dispute_draft(
                    submission,
                    recon,
                    cfg,
                    gmail_service=_build_gmail(),
                )
                submission.gmail_draft_id = draft_id
                submission.gmail_draft_error = None
                msgs.append(f"Gmail draft ready: {draft_id}.")
            except GoogleIntegrationError as exc:
                submission.gmail_draft_error = mask_pii_text(str(exc))[:500]
                errs.append(f"Gmail draft failed: {submission.gmail_draft_error}")

        if _sheets_configured():
            try:
                res = sync_submission_to_sheets(
                    submission,
                    recon,
                    cfg,
                    include_grn_log=(submission.status == "APPROVED"),
                    sheets_service=_build_sheets(),
                )
                submission.sheets_synced_at = utcnow()
                submission.sheets_sync_error = None
                msgs.append(
                    f"Sheets synced (GRN: +{res.grn_rows_appended}, "
                    f"Exceptions: +{res.exception_rows_appended}, skipped dupes: {res.skipped_duplicates})."
                )
            except GoogleIntegrationError as exc:
                submission.sheets_sync_error = mask_pii_text(str(exc))[:500]
                errs.append(f"Sheets sync failed: {submission.sheets_sync_error}")

        db.commit()
        if not msgs and not errs:
            return _redirect_with_message(
                f"/submissions/{submission.id}",
                error="Google Sheets / Gmail OAuth not configured yet.",
            )
        if errs:
            return _redirect_with_message(f"/submissions/{submission.id}", error=" ".join(msgs + errs))
        return _redirect_with_message(f"/submissions/{submission.id}", msg=" ".join(msgs))

    @app.get("/metrics", response_class=HTMLResponse)
    def metrics_page(request: Request, db: Session = Depends(get_db)):
        session_data = _get_session_data(request, cfg)
        if session_data is None:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

        total_subs = db.scalar(select(func.count(ChallanSubmission.id))) or 0
        edited_subs = (
            db.scalar(
                select(func.count(ChallanSubmission.id)).where(ChallanSubmission.human_edited.is_(True))
            )
            or 0
        )
        fallback_subs = (
            db.scalar(
                select(func.count(ChallanSubmission.id)).where(
                    ChallanSubmission.used_manual_fallback.is_(True)
                )
            )
            or 0
        )
        human_edit_rate = round((edited_subs / total_subs) * 100.0, 2) if total_subs else 0.0

        status_rows = db.execute(
            select(ChallanSubmission.status, func.count(ChallanSubmission.id)).group_by(
                ChallanSubmission.status
            )
        ).all()
        status_counts = {s: c for s, c in status_rows}

        llm_rows = db.scalars(select(LLMCallLog).order_by(LLMCallLog.id.desc())).all()
        total_calls = len(llm_rows)
        avg_latency_ms = (
            round(sum(r.latency_ms for r in llm_rows) / total_calls, 1) if total_calls else 0.0
        )
        total_in_tokens = sum(r.input_tokens for r in llm_rows)
        total_out_tokens = sum(r.output_tokens for r in llm_rows)
        total_cost_usd = round(sum(r.estimated_cost_usd for r in llm_rows), 6)
        avg_cost_per_sub = round(total_cost_usd / total_subs, 6) if total_subs else 0.0
        total_json_errors = sum(r.json_validation_errors for r in llm_rows)
        total_api_errors = sum(1 for r in llm_rows if r.error_message and r.json_validation_errors == 0)

        grouped: dict[tuple[str, str, str], dict[str, object]] = {}
        for row in llm_rows:
            key = (row.stage, row.prompt_version, row.model)
            bucket = grouped.setdefault(
                key,
                {
                    "stage": row.stage,
                    "prompt_version": row.prompt_version,
                    "model": row.model,
                    "calls": 0,
                    "latency_sum": 0.0,
                    "cost_sum": 0.0,
                    "json_errors": 0,
                },
            )
            bucket["calls"] = int(bucket["calls"]) + 1
            bucket["latency_sum"] = float(bucket["latency_sum"]) + row.latency_ms
            bucket["cost_sum"] = float(bucket["cost_sum"]) + row.estimated_cost_usd
            bucket["json_errors"] = int(bucket["json_errors"]) + row.json_validation_errors

        breakdown = [
            {
                "stage": b["stage"],
                "prompt_version": b["prompt_version"],
                "model": b["model"],
                "calls": b["calls"],
                "avg_latency_ms": round(float(b["latency_sum"]) / int(b["calls"]), 1),
                "total_cost_usd": round(float(b["cost_sum"]), 6),
                "json_errors": b["json_errors"],
            }
            for b in grouped.values()
        ]

        return render(
            request,
            "metrics.html",
            {
                "session": session_data,
                "total_subs": total_subs,
                "edited_subs": edited_subs,
                "fallback_subs": fallback_subs,
                "human_edit_rate": human_edit_rate,
                "status_counts": status_counts,
                "total_calls": total_calls,
                "avg_latency_ms": avg_latency_ms,
                "total_in_tokens": total_in_tokens,
                "total_out_tokens": total_out_tokens,
                "total_cost_usd": total_cost_usd,
                "avg_cost_per_sub": avg_cost_per_sub,
                "total_json_errors": total_json_errors,
                "total_api_errors": total_api_errors,
                "breakdown": breakdown,
                "recent_calls": llm_rows[:20],
            },
        )

    return app


app = create_app()
