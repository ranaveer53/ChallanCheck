"""Application configuration loaded strictly from environment variables / ``.env``.

Design notes:
- Model names, API keys, and token prices are NEVER hard-coded in business logic.
- Calling ``load_settings()`` loads ``.env`` once (if present) without overriding
  already-exported environment variables (safe for CI and Render production).
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
PROMPTS_DIR = ROOT_DIR / "prompts"

_PLACEHOLDER_MARKERS = ("replace-with-", "your-", "paste_")


def _is_placeholder(value: str) -> bool:
    if not value:
        return True
    lower = value.lower()
    return any(marker in lower for marker in _PLACEHOLDER_MARKERS)


@dataclass(frozen=True)
class Settings:
    """Runtime settings for ChallanCheck."""

    app_env: str
    gemini_api_key: str
    gemini_model: str
    gemini_input_price_per_1m_usd: float
    gemini_output_price_per_1m_usd: float
    gemini_min_seconds_between_calls: float
    gemini_max_retries: int
    confidence_threshold: float = 0.85

    # Phase 5 web app / DB / security settings
    secret_key: str = ""
    database_url: str = "sqlite:///./challancheck.db"
    upload_dir: Path = ROOT_DIR / "uploads"
    max_upload_mb: int = 10
    demo_username: str = "demo_storekeeper"
    demo_password_hash: str = ""
    prompt_version: str = "v1"

    # Phase 6 Google Sheets & Gmail OAuth 2.0 settings (direct SDKs, Drafts only)
    google_client_secrets_file: Path = ROOT_DIR / "credentials.json"
    google_token_file: Path = ROOT_DIR / "token.json"
    google_token_json: str = ""
    google_sheets_spreadsheet_id: str = ""
    google_sheet_po_tab: str = "PO Tracker"
    google_sheet_grn_tab: str = "GRN Log"
    google_sheet_exceptions_tab: str = "Exceptions"

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in {"prod", "production"}

    @property
    def google_sheets_configured(self) -> bool:
        has_token = bool(self.google_token_json.strip()) or self.google_token_file.exists()
        return has_token and not _is_placeholder(self.google_sheets_spreadsheet_id)

    @property
    def google_gmail_configured(self) -> bool:
        return bool(self.google_token_json.strip()) or self.google_token_file.exists()

    @property
    def max_upload_bytes(self) -> int:
        return max(1, self.max_upload_mb) * 1024 * 1024

    def estimate_cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        """Compute estimated USD cost from configured per-1M token prices."""
        in_cost = (max(0, input_tokens) / 1_000_000.0) * self.gemini_input_price_per_1m_usd
        out_cost = (max(0, output_tokens) / 1_000_000.0) * self.gemini_output_price_per_1m_usd
        return round(in_cost + out_cost, 8)

    def require_gemini_ready(self) -> None:
        """Raise a clear error if live Gemini settings are missing."""
        missing: list[str] = []
        if _is_placeholder(self.gemini_api_key):
            missing.append("GEMINI_API_KEY")
        if not self.gemini_model or self.gemini_model.startswith("set-in-"):
            missing.append("GEMINI_MODEL")
        if missing:
            raise ValueError(
                f"Missing required environment setting(s): {', '.join(missing)}. "
                "Copy .env.example to .env and fill in real values locally."
            )

    def require_auth_ready(self) -> None:
        """In production, refuse to start without a real SECRET_KEY and password hash."""
        if not self.is_production:
            return
        missing: list[str] = []
        if _is_placeholder(self.secret_key) or len(self.secret_key) < 32:
            missing.append("SECRET_KEY (min 32 chars)")
        if _is_placeholder(self.demo_password_hash):
            missing.append("DEMO_PASSWORD_HASH")
        if missing:
            raise ValueError(
                f"Missing required production auth setting(s): {', '.join(missing)}."
            )


def load_settings(env_path: Path | None = None) -> Settings:
    """Load settings from ``.env`` (if it exists) and process environment variables."""
    target = env_path or (ROOT_DIR / ".env")
    if target.exists():
        load_dotenv(dotenv_path=target, override=False)

    app_env = os.getenv("APP_ENV", "development").strip()
    is_prod = app_env.lower() in {"prod", "production"}
    raw_secret = os.getenv("SECRET_KEY", "").strip()
    if _is_placeholder(raw_secret) and not is_prod:
        # Never fall back to a static well-known string in dev.
        raw_secret = secrets.token_urlsafe(32)

    raw_upload_dir = os.getenv("UPLOAD_DIR", "./uploads").strip() or "./uploads"
    upload_path = Path(raw_upload_dir)
    if not upload_path.is_absolute():
        upload_path = (ROOT_DIR / upload_path).resolve()

    raw_password_hash = os.getenv("DEMO_PASSWORD_HASH", "").strip()
    if _is_placeholder(raw_password_hash):
        raw_password_hash = ""

    raw_client_secrets = os.getenv("GOOGLE_CLIENT_SECRETS_FILE", "credentials.json").strip() or "credentials.json"
    client_secrets_path = Path(raw_client_secrets)
    if not client_secrets_path.is_absolute():
        client_secrets_path = (ROOT_DIR / client_secrets_path).resolve()

    raw_token_file = os.getenv("GOOGLE_TOKEN_FILE", "token.json").strip() or "token.json"
    token_file_path = Path(raw_token_file)
    if not token_file_path.is_absolute():
        token_file_path = (ROOT_DIR / token_file_path).resolve()

    raw_spreadsheet_id = os.getenv("GOOGLE_SHEETS_SPREADSHEET_ID", "").strip()
    if _is_placeholder(raw_spreadsheet_id):
        raw_spreadsheet_id = ""

    return Settings(
        app_env=app_env,
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "").strip(),
        gemini_input_price_per_1m_usd=float(os.getenv("GEMINI_INPUT_PRICE_PER_1M_USD", "0.0")),
        gemini_output_price_per_1m_usd=float(os.getenv("GEMINI_OUTPUT_PRICE_PER_1M_USD", "0.0")),
        gemini_min_seconds_between_calls=float(
            os.getenv("GEMINI_MIN_SECONDS_BETWEEN_CALLS", "4.5")
        ),
        gemini_max_retries=int(os.getenv("GEMINI_MAX_RETRIES", "3")),
        secret_key=raw_secret,
        database_url=os.getenv("DATABASE_URL", "sqlite:///./challancheck.db").strip(),
        upload_dir=upload_path,
        max_upload_mb=int(os.getenv("MAX_UPLOAD_MB", "10")),
        demo_username=os.getenv("DEMO_USERNAME", "demo_storekeeper").strip() or "demo_storekeeper",
        demo_password_hash=raw_password_hash,
        prompt_version=os.getenv("PROMPT_VERSION", "v1").strip() or "v1",
        google_client_secrets_file=client_secrets_path,
        google_token_file=token_file_path,
        google_token_json=os.getenv("GOOGLE_TOKEN_JSON", "").strip(),
        google_sheets_spreadsheet_id=raw_spreadsheet_id,
        google_sheet_po_tab=os.getenv("GOOGLE_SHEET_PO_TAB", "PO Tracker").strip() or "PO Tracker",
        google_sheet_grn_tab=os.getenv("GOOGLE_SHEET_GRN_TAB", "GRN Log").strip() or "GRN Log",
        google_sheet_exceptions_tab=os.getenv("GOOGLE_SHEET_EXCEPTIONS_TAB", "Exceptions").strip() or "Exceptions",
    )
