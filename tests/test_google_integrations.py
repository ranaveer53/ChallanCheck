"""Offline tests for Phase 6 Google Sheets & Gmail Drafts integrations."""

from __future__ import annotations

import ast
import base64
import json
import re
from decimal import Decimal
from email import message_from_bytes
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import ROOT_DIR, Settings
from app.db import ChallanSubmission, PurchaseOrderRow, create_db_engine, init_db, make_session_factory
from app.main import create_app
from app.schemas.models import (
    LineDiff,
    ReconciliationFlag,
    ReconciliationResult,
)
from app.security import hash_password
from app.services.gemini_client import GeminiResponse
from app.services.gmail_drafts import create_dispute_draft
from app.services.google_auth import GOOGLE_SCOPES, GoogleIntegrationError, call_with_retry
from app.services.sheets_sync import (
    parse_po_tracker_rows,
    sync_purchase_orders_from_sheet,
    sync_submission_to_sheets,
)

VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _FakeExec:
    def __init__(self, fn):
        self._fn = fn

    def execute(self):
        return self._fn()


class FakeSheetsValues:
    def __init__(self, sheets: dict[str, list[list[Any]]], fail_once_on: str | None = None) -> None:
        self.sheets = sheets
        self.fail_once_on = fail_once_on
        self._failed = False
        self.appended_calls = 0

    def _tab_from_range(self, range_str: str) -> str:
        tab = range_str.split("!", 1)[0]
        return tab.strip("'")

    def get(self, spreadsheetId: str, range: str):
        tab = self._tab_from_range(range)

        def run():
            rows = self.sheets.get(tab, [])
            if range.endswith("!A:A"):
                return {"values": [[r[0]] if r else [] for r in rows]}
            return {"values": rows}

        return _FakeExec(run)

    def update(self, spreadsheetId: str, range: str, valueInputOption: str, body: dict):
        tab = self._tab_from_range(range)

        def run():
            vals = body["values"]
            self.sheets.setdefault(tab, [])
            if not self.sheets[tab]:
                self.sheets[tab].extend(vals)
            else:
                self.sheets[tab][0] = vals[0]
            return {"updatedRows": len(vals)}

        return _FakeExec(run)

    def append(self, spreadsheetId: str, range: str, valueInputOption: str, insertDataOption: str, body: dict):
        tab = self._tab_from_range(range)

        def run():
            if self.fail_once_on == tab and not self._failed:
                self._failed = True
                raise RuntimeError("503 Service Unavailable")
            self.appended_calls += 1
            self.sheets.setdefault(tab, []).extend(body["values"])
            return {"updates": {"updatedRows": len(body["values"])}}

        return _FakeExec(run)


class FakeSheetsService:
    def __init__(self, initial: dict[str, list[list[Any]]] | None = None, fail_once_on: str | None = None) -> None:
        self.data = initial if initial is not None else {}
        self.values_api = FakeSheetsValues(self.data, fail_once_on=fail_once_on)

    def spreadsheets(self):
        return self

    def values(self):
        return self.values_api


class FakeGmailService:
    def __init__(self) -> None:
        self.created_bodies: list[dict[str, Any]] = []

    def users(self):
        return self

    def drafts(self):
        return self

    def create(self, userId: str, body: dict[str, Any]):
        def run():
            assert userId == "me"
            self.created_bodies.append(body)
            return {"id": f"draft-{len(self.created_bodies)}"}

        return _FakeExec(run)


class FakeLLM:
    def __init__(self, extract_payload: dict, match_payload: dict) -> None:
        self._extract = extract_payload
        self._match = match_payload

    @property
    def model_name(self) -> str:
        return "fake-model"

    def generate_json(self, prompt: str, *, image_bytes=None, mime_type=None) -> GeminiResponse:
        payload = self._extract if image_bytes is not None else self._match
        return GeminiResponse(
            text=json.dumps(payload),
            model="fake-model",
            latency_ms=50.0,
            input_tokens=100,
            output_tokens=50,
            estimated_cost_usd=0.0001,
        )


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="development",
        gemini_api_key="fake-key",
        gemini_model="fake-model",
        gemini_input_price_per_1m_usd=0.30,
        gemini_output_price_per_1m_usd=2.50,
        gemini_min_seconds_between_calls=0.0,
        gemini_max_retries=0,
        secret_key="x" * 40,
        database_url=f"sqlite:///{(tmp_path / 'p6.db').as_posix()}",
        upload_dir=tmp_path / "uploads",
        demo_username="storekeeper",
        demo_password_hash=hash_password("pw-for-test"),
        google_sheets_spreadsheet_id="sheet-id-test",
        google_sheet_po_tab="PO Tracker",
        google_sheet_grn_tab="GRN Log",
        google_sheet_exceptions_tab="Exceptions",
    )


def test_no_gmail_send_calls_anywhere_in_app() -> None:
    """Critical safety test: ChallanCheck must NEVER contain any Gmail send call."""
    app_dir = ROOT_DIR / "app"
    forbidden_substrings = (
        "gmail.send",
        "messages().send",
        "drafts().send",
        "https://mail.google.com/",
        "gmail.modify",
    )
    for py_file in sorted(app_dir.rglob("*.py")):
        source = py_file.read_text(encoding="utf-8")
        for token in forbidden_substrings:
            assert token not in source, f"Forbidden token '{token}' found in {py_file}"

        tree = ast.parse(source, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr != "send", (
                    f"Forbidden .send() call found in {py_file}:{node.lineno}"
                )


def test_oauth_scopes_are_minimal() -> None:
    assert set(GOOGLE_SCOPES) == {
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/gmail.compose",
    }


def test_call_with_retry_handles_429_and_succeeds() -> None:
    attempts = {"count": 0}
    sleeps: list[float] = []

    def flaky():
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise RuntimeError("429 Quota exceeded")
        return "ok"

    assert call_with_retry(flaky, max_retries=3, base_delay_seconds=1.0, sleep_fn=sleeps.append) == "ok"
    assert attempts["count"] == 3
    assert sleeps == [1.0, 2.0]

    # Non-retryable 400 fails immediately with zero sleeps.
    bad_sleeps: list[float] = []
    with pytest.raises(GoogleIntegrationError):
        call_with_retry(lambda: (_ for _ in ()).throw(ValueError("400 Invalid range")), sleep_fn=bad_sleeps.append)
    assert bad_sleeps == []


def test_parse_and_sync_po_tracker(tmp_path: Path) -> None:
    raw_rows = [
        ["PO Number", "Vendor", "Line ID", "Item Name", "Ordered Qty", "Unit", "Unit Conversions"],
        ["PO-101", "Apex Fasteners", "L1", "SS Bolt M10x40 SS304", "100", "pcs", '{"box": 25}'],
        ["PO-101", "Apex Fasteners", "L2", "SS Nut M10 SS304", "100", "pcs", ""],
        ["", "", "", "", "", "", ""],  # blank row ignored
    ]
    pos = parse_po_tracker_rows(raw_rows)
    assert len(pos) == 1
    assert len(pos[0].lines) == 2
    assert pos[0].lines[0].unit_conversions["box"] == Decimal("25")

    with pytest.raises(GoogleIntegrationError, match="missing required column"):
        parse_po_tracker_rows([["po_number", "vendor"]])

    cfg = _make_settings(tmp_path)
    engine = create_db_engine(cfg.database_url)
    init_db(engine)
    fake_sheets = FakeSheetsService({"PO Tracker": raw_rows})
    with make_session_factory(engine)() as db:
        synced = sync_purchase_orders_from_sheet(db, cfg, sheets_service=fake_sheets)
        assert synced == 1
        po_row = db.scalar(select(PurchaseOrderRow).where(PurchaseOrderRow.po_number == "PO-101"))
        assert po_row is not None
        assert len(po_row.to_schema().lines) == 2


def test_sheets_sync_and_gmail_draft_are_idempotent(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    sub = ChallanSubmission(
        id=7,
        status="DISPUTED",
        original_filename="dc.png",
        stored_filename="uuid.png",
        mime_type="image/png",
        file_size_bytes=100,
        file_hash="abc123",
        po_number="PO-101",
        vendor="Apex Fasteners",
        vendor_email="billing@apex.example",
        challan_no="DC-777",
        extracted_json="{}",
        reconciliation_json="{}",
        review_note="5 pcs short at receiving gate",
        reviewed_by="storekeeper",
    )
    recon = ReconciliationResult(
        po_number="PO-101",
        vendor="Apex Fasteners",
        challan_no="DC-777",
        overall_needs_review=True,
        line_diffs=[
            LineDiff(
                po_line_id="L1",
                po_item_name="SS Bolt M10x40",
                ordered_qty=Decimal("50"),
                remaining_before_qty=Decimal("50"),
                received_qty=Decimal("45"),
                delta_qty=Decimal("-5"),
                unit="pcs",
                flags=[ReconciliationFlag.SHORT_QTY],
                reasons=["Short by 5 pcs."],
                needs_review=True,
            )
        ],
    )

    # Gmail draft idempotency
    fake_gmail = FakeGmailService()
    draft_id_1 = create_dispute_draft(sub, recon, cfg, gmail_service=fake_gmail)
    sub.gmail_draft_id = draft_id_1
    draft_id_2 = create_dispute_draft(sub, recon, cfg, gmail_service=fake_gmail)
    assert draft_id_1 == draft_id_2 == "draft-1"
    assert len(fake_gmail.created_bodies) == 1

    raw_bytes = base64.urlsafe_b64decode(fake_gmail.created_bodies[0]["message"]["raw"])
    parsed = message_from_bytes(raw_bytes)
    assert parsed["To"] == "billing@apex.example"
    assert "PO-101" in parsed["Subject"]
    assert "DC-777" in parsed["Subject"]
    body = parsed.get_payload(decode=True).decode("utf-8")
    assert "SHORT_QTY" in body
    assert "5 pcs short at receiving gate" in body

    # Sheets idempotency
    fake_sheets = FakeSheetsService()
    r1 = sync_submission_to_sheets(sub, recon, cfg, include_grn_log=True, sheets_service=fake_sheets)
    r2 = sync_submission_to_sheets(sub, recon, cfg, include_grn_log=True, sheets_service=fake_sheets)
    assert r1.grn_rows_appended == 1 and r1.exception_rows_appended == 1
    assert r2.grn_rows_appended == 0 and r2.exception_rows_appended == 0 and r2.skipped_duplicates == 2
    assert len(fake_sheets.data["GRN Log"]) == 2  # header + 1 row
    assert len(fake_sheets.data["Exceptions"]) == 2  # header + 1 row


def test_web_app_sync_pos_dispute_draft_and_retry(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    fake_sheets = FakeSheetsService(
        {
            "PO Tracker": [
                ["po_number", "vendor", "line_id", "item_name", "ordered_qty", "unit"],
                ["PO-2026-500", "Metro Steel", "L1", "MS Angle 50x50", "20", "pcs"],
            ]
        },
        fail_once_on="Exceptions",  # Simulate transient outage on first dispute sync.
    )
    fake_gmail = FakeGmailService()
    fake_llm = FakeLLM(
        extract_payload={
            "vendor": "Metro Steel",
            "challan_no": "DC-500",
            "po_ref": "PO-2026-500",
            "line_items": [
                {"line_index": 0, "name": "MS Angle 50x50", "qty": "15", "unit": "pcs", "extraction_confidence": 0.95}
            ],
            "extraction_confidence": 0.95,
        },
        match_payload={
            "matches": [
                {"challan_line_index": 0, "po_line_id": "L1", "match_confidence": 0.95, "reason": "Exact match"}
            ]
        },
    )

    app = create_app(
        settings=cfg,
        llm_client_factory=lambda _c: fake_llm,
        sheets_service_factory=lambda _c: fake_sheets,
        gmail_service_factory=lambda _c: fake_gmail,
    )
    client = TestClient(app)

    client.post("/login", data={"username": "storekeeper", "password": "pw-for-test"})
    dash = client.get("/")
    csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', dash.text).group(1)

    # 1. Sync POs from Google Sheets
    sync_resp = client.post("/pos/sync", data={"csrf_token": csrf}, follow_redirects=False)
    assert sync_resp.status_code == 303
    assert "Synced%201" in sync_resp.headers["location"]

    # 2. Upload short challan (15 vs 20 ordered)
    up = client.post(
        "/upload",
        data={"csrf_token": csrf},
        files={"challan_file": ("dc_500.png", VALID_PNG_BYTES, "image/png")},
        follow_redirects=False,
    )
    assert up.status_code == 303

    # 3. Draft Vendor Dispute -> Gmail draft created; Exceptions fails once transiently
    # (note: call_with_retry retries internally and succeeds without duplicating!)
    dispute = client.post(
        "/submissions/1/dispute",
        data={"csrf_token": csrf, "vendor_email": "orders@metro.example", "review_note": "5 pcs short"},
        follow_redirects=False,
    )
    assert dispute.status_code == 303
    assert "draft-1" in dispute.headers["location"]

    # 4. Retry sync is idempotent -> still 1 draft, still 1 exception row
    retry = client.post("/submissions/1/retry-sync", data={"csrf_token": csrf}, follow_redirects=False)
    assert retry.status_code == 303
    assert len(fake_gmail.created_bodies) == 1
    assert len(fake_sheets.data["Exceptions"]) == 2  # header + 1 row
    assert "skipped%20dupes%3A%201" in retry.headers["location"]

    with app.state.session_factory() as db:
        sub = db.get(ChallanSubmission, 1)
        assert sub is not None
        assert sub.gmail_draft_id == "draft-1"
        assert sub.sheets_synced_at is not None
