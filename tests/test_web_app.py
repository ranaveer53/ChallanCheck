"""Offline TestClient tests for the Phase 5 FastAPI web app, security, DB, and /metrics."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import Settings
from app.db import AuditEvent, ChallanSubmission, LLMCallLog, PurchaseOrderRow, upsert_po
from app.main import create_app
from app.schemas.models import POLine, PurchaseOrder
from app.security import hash_password, safe_resolve_upload, verify_password
from app.seed_demo import seed_demo_pos
from app.services.gemini_client import GeminiResponse

# Valid minimal 1x1 PNG bytes.
VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)

TEST_PASSWORD = "correct-horse-battery-staple"


class FakeGeminiClient:
    """Deterministic fake implementing ``LLMGenerator`` with zero network calls."""

    def __init__(self, extract_payload: dict, match_payload: dict, model: str = "fake-gemini") -> None:
        self._extract_payload = extract_payload
        self._match_payload = match_payload
        self._model = model
        self.calls = 0

    @property
    def model_name(self) -> str:
        return self._model

    def generate_json(self, prompt: str, *, image_bytes=None, mime_type=None) -> GeminiResponse:
        self.calls += 1
        payload = self._extract_payload if image_bytes is not None else self._match_payload
        return GeminiResponse(
            text=json.dumps(payload),
            model=self._model,
            latency_ms=120.5,
            input_tokens=500,
            output_tokens=100,
            estimated_cost_usd=0.00075,
        )


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match, "Expected CSRF hidden input in HTML form"
    return match.group(1)


def _make_settings(tmp_path: Path, *, app_env: str = "development", max_upload_mb: int = 1) -> Settings:
    return Settings(
        app_env=app_env,
        gemini_api_key="test-key-not-real",
        gemini_model="fake-gemini",
        gemini_input_price_per_1m_usd=0.75,
        gemini_output_price_per_1m_usd=3.75,
        gemini_min_seconds_between_calls=0.0,
        gemini_max_retries=0,
        secret_key="s" * 40,
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        upload_dir=tmp_path / "uploads",
        max_upload_mb=max_upload_mb,
        demo_username="storekeeper",
        demo_password_hash=hash_password(TEST_PASSWORD),
        prompt_version="v1",
    )


def _sample_po() -> PurchaseOrder:
    return PurchaseOrder(
        po_number="PO-2026-1001",
        vendor="Apex Fasteners Pvt Ltd",
        lines=[
            POLine(
                line_id="L1",
                item_name="SS Hex Bolt M10x40 SS304",
                ordered_qty=Decimal("50"),
                unit="pcs",
            )
        ],
    )


def _setup_client(tmp_path: Path, *, app_env: str = "development", max_upload_mb: int = 1):
    cfg = _make_settings(tmp_path, app_env=app_env, max_upload_mb=max_upload_mb)
    fake_llm = FakeGeminiClient(
        extract_payload={
            "vendor": "Apex Fasteners Pvt Ltd",
            "challan_no": "DC-9001",
            "challan_date": "2026-12-27",
            "po_ref": "PO-2026-1001",
            "handwritten_notes": None,
            "line_items": [
                {
                    "line_index": 0,
                    "name": "M10x40 Hex Bolt SS304",
                    "qty": "50",
                    "unit": "pcs",
                    "notes": None,
                    "extraction_confidence": 0.96,
                }
            ],
            "unreadable_fields": [],
            "extraction_confidence": 0.96,
        },
        match_payload={
            "matches": [
                {
                    "challan_line_index": 0,
                    "po_line_id": "L1",
                    "match_confidence": 0.95,
                    "reason": "Exact size and SS304 grade match.",
                    "size_grade_mismatch": False,
                }
            ]
        },
    )
    app = create_app(settings=cfg, llm_client_factory=lambda _cfg: fake_llm)
    with app.state.session_factory() as db:
        upsert_po(db, _sample_po())
        db.commit()
    client = TestClient(app)
    return app, client, fake_llm


def _login(client: TestClient) -> str:
    resp = client.post(
        "/login",
        data={"username": "storekeeper", "password": TEST_PASSWORD},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    dash = client.get("/")
    assert dash.status_code == 200
    return _extract_csrf(dash.text)


def test_password_hash_and_path_traversal_guard(tmp_path: Path) -> None:
    hashed = hash_password("my-secret-pw")
    assert hashed.startswith("scrypt$")
    assert verify_password("my-secret-pw", hashed) is True
    assert verify_password("wrong-pw", hashed) is False
    assert verify_password("my-secret-pw", "not-a-hash") is False

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    resolved = safe_resolve_upload(upload_dir, "../../etc/passwd")
    assert resolved.parent == upload_dir.resolve()
    assert resolved.name == "passwd"


def test_production_refuses_placeholder_secret(tmp_path: Path) -> None:
    bad_cfg = Settings(
        app_env="production",
        gemini_api_key="x",
        gemini_model="fake",
        gemini_input_price_per_1m_usd=0.0,
        gemini_output_price_per_1m_usd=0.0,
        gemini_min_seconds_between_calls=0.0,
        gemini_max_retries=0,
        secret_key="replace-with-a-long-random-string",
        database_url=f"sqlite:///{(tmp_path / 'prod.db').as_posix()}",
        upload_dir=tmp_path / "uploads",
        demo_password_hash="",
    )
    with pytest.raises(ValueError, match="SECRET_KEY"):
        create_app(settings=bad_cfg)


def test_unauthenticated_routes_blocked_and_cookie_flags(tmp_path: Path) -> None:
    _app, client, _llm = _setup_client(tmp_path)

    for path in ("/", "/upload", "/metrics", "/submissions/1"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/login"

    file_resp = client.get("/files/1")
    assert file_resp.status_code == 401
    assert file_resp.headers["x-content-type-options"] == "nosniff"
    assert file_resp.headers["x-frame-options"] == "SAMEORIGIN"

    bad_login = client.post("/login", data={"username": "storekeeper", "password": "wrong"})
    assert bad_login.status_code == 401

    ok_login = client.post(
        "/login",
        data={"username": "storekeeper", "password": TEST_PASSWORD},
        follow_redirects=False,
    )
    assert ok_login.status_code == 303
    set_cookie = ok_login.headers["set-cookie"].lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    # Production mode must add Secure flag to session cookie.
    _prod_app, prod_client, _prod_llm = _setup_client(tmp_path / "prod", app_env="production")
    prod_login = prod_client.post(
        "/login",
        data={"username": "storekeeper", "password": TEST_PASSWORD},
        follow_redirects=False,
    )
    assert "secure" in prod_login.headers["set-cookie"].lower()


def test_csrf_and_upload_validation(tmp_path: Path) -> None:
    _app, client, llm = _setup_client(tmp_path, max_upload_mb=1)
    csrf = _login(client)

    # Missing CSRF token -> 403
    no_csrf = client.post(
        "/upload",
        data={"csrf_token": "wrong-token"},
        files={"challan_file": ("dc.png", VALID_PNG_BYTES, "image/png")},
    )
    assert no_csrf.status_code == 403

    # Unsupported extension -> 400
    bad_ext = client.post(
        "/upload",
        data={"csrf_token": csrf},
        files={"challan_file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert bad_ext.status_code == 400

    # Fake PNG (HTML bytes disguised as .png) -> 400
    fake_png = client.post(
        "/upload",
        data={"csrf_token": csrf},
        files={"challan_file": ("evil.png", b"<html><script>alert(1)</script></html>", "image/png")},
    )
    assert fake_png.status_code == 400

    # Mismatched MIME -> 400
    bad_mime = client.post(
        "/upload",
        data={"csrf_token": csrf},
        files={"challan_file": ("dc.png", VALID_PNG_BYTES, "image/jpeg")},
    )
    assert bad_mime.status_code == 400

    # Oversized file (> 1 MB) -> 400
    oversized = VALID_PNG_BYTES + (b"0" * (1024 * 1024 + 10))
    too_big = client.post(
        "/upload",
        data={"csrf_token": csrf},
        files={"challan_file": ("big.png", oversized, "image/png")},
    )
    assert too_big.status_code == 400

    assert llm.calls == 0


def test_upload_review_edit_reconcile_approve_duplicate_and_metrics(tmp_path: Path) -> None:
    app, client, llm = _setup_client(tmp_path)
    csrf = _login(client)

    # 1. Valid upload -> extract + match + reconcile -> READY (NEVER auto-approved!)
    up = client.post(
        "/upload",
        data={"csrf_token": csrf},
        files={"challan_file": ("dc_9001.png", VALID_PNG_BYTES, "image/png")},
        follow_redirects=False,
    )
    assert up.status_code == 303
    assert up.headers["location"].startswith("/submissions/1")

    review_html = client.get("/submissions/1")
    assert review_html.status_code == 200
    assert "READY" in review_html.text
    assert "APPROVED" not in review_html.text.split("Human Decision")[0]

    # Authenticated file preview returns exact bytes.
    img_resp = client.get("/files/1")
    assert img_resp.status_code == 200
    assert img_resp.content == VALID_PNG_BYTES
    assert img_resp.headers["content-type"] == "image/png"

    # Two LLM calls logged (extract + match).
    with app.state.session_factory() as db:
        logs = db.scalars(select(LLMCallLog)).all()
        assert len(logs) == 2
        assert {log.stage for log in logs} == {"extract", "match"}
        sub = db.get(ChallanSubmission, 1)
        assert sub is not None and sub.status == "READY"
        assert sub.human_edited is False

    # 2. Duplicate re-upload is detected and flagged NEEDS_REVIEW.
    dup_up = client.post(
        "/upload",
        data={"csrf_token": csrf},
        files={"challan_file": ("dc_9001_again.png", VALID_PNG_BYTES, "image/png")},
        follow_redirects=False,
    )
    assert dup_up.status_code == 303
    dup_page = client.get("/submissions/2")
    assert "DUPLICATE_CHALLAN" in dup_page.text
    assert "NEEDS_REVIEW" in dup_page.text

    # Blind approval of duplicate without acknowledgement is blocked.
    blocked_dup = client.post(
        "/submissions/2/approve",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert "error=" in blocked_dup.headers["location"]

    # Mark duplicate as disputed.
    dispute = client.post(
        "/submissions/2/dispute",
        data={"csrf_token": csrf, "review_note": "Duplicate invoice/challan sent twice."},
        follow_redirects=False,
    )
    assert dispute.status_code == 303
    with app.state.session_factory() as db:
        sub2 = db.get(ChallanSubmission, 2)
        assert sub2 is not None and sub2.status == "DISPUTED"

    # 3. Edit submission #1 -> qty 50 -> 40 -> re-runs reconciler with ZERO LLM calls!
    calls_before_edit = llm.calls
    edit_resp = client.post(
        "/submissions/1/reconcile",
        data={
            "csrf_token": csrf,
            "vendor": "Apex Fasteners Pvt Ltd",
            "challan_no": "DC-9001",
            "challan_date": "2026-12-27",
            "po_ref": "PO-2026-1001",
            "po_number": "PO-2026-1001",
            "handwritten_notes": "10 pcs missing at gate",
            "line_orig_index": ["0"],
            "line_name": ["M10x40 Hex Bolt SS304"],
            "line_po_line_id": ["L1"],
            "line_qty": ["40"],
            "line_unit": ["pcs"],
            "line_notes": [""],
        },
        follow_redirects=False,
    )
    assert edit_resp.status_code == 303
    assert llm.calls == calls_before_edit  # Pure Python reconciler, zero LLM calls!

    edited_page = client.get("/submissions/1")
    assert "SHORT_QTY" in edited_page.text
    assert "HUMAN_EDITED" in edited_page.text

    # Open flags block blind approval without acknowledgement checkbox.
    blocked_approve = client.post(
        "/submissions/1/approve",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert "error=" in blocked_approve.headers["location"]

    # Approve with explicit acknowledgement -> updates PO already_received_qty to 40.
    ok_approve = client.post(
        "/submissions/1/approve",
        data={"csrf_token": csrf, "acknowledge_warnings": "yes", "review_note": "Short approved; balance pending"},
        follow_redirects=False,
    )
    assert ok_approve.status_code == 303
    assert "msg=" in ok_approve.headers["location"]

    with app.state.session_factory() as db:
        sub1 = db.get(ChallanSubmission, 1)
        assert sub1 is not None and sub1.status == "APPROVED"
        assert sub1.human_edited is True and sub1.edit_count == 1
        po_row = db.scalar(select(PurchaseOrderRow).where(PurchaseOrderRow.po_number == "PO-2026-1001"))
        assert po_row is not None
        assert po_row.to_schema().lines[0].already_received_qty == Decimal("40")
        assert po_row.status == "PARTIAL"
        audit_count = db.scalar(select(func.count(AuditEvent.id)))
        assert (audit_count or 0) >= 4

    # Re-approving an already APPROVED GRN is refused (no double-counting).
    double_approve = client.post(
        "/submissions/1/approve",
        data={"csrf_token": csrf, "acknowledge_warnings": "yes"},
        follow_redirects=False,
    )
    assert "error=" in double_approve.headers["location"]
    with app.state.session_factory() as db:
        po_row = db.scalar(select(PurchaseOrderRow).where(PurchaseOrderRow.po_number == "PO-2026-1001"))
        assert po_row is not None
        assert po_row.to_schema().lines[0].already_received_qty == Decimal("40")

    # 4. /metrics page reflects real DB counts (1 edited / 2 total = 50.0%).
    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert "50.0%" in metrics.text
    assert "fake-gemini" in metrics.text
    assert "1 / 2 edited" in metrics.text


def test_seed_demo_pos_is_idempotent(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'seed.db').as_posix()}"
    first = seed_demo_pos(db_url, limit=5)
    second = seed_demo_pos(db_url, limit=5)
    assert first == 5
    assert second == 5
    from app.db import create_db_engine, make_session_factory

    with make_session_factory(create_db_engine(db_url))() as db:
        count = db.scalar(select(func.count(PurchaseOrderRow.id)))
        assert count == 5
