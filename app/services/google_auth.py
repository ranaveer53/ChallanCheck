"""Google OAuth 2.0 helper and retry utility for Sheets + Gmail Drafts.

Smallest permissions that work (AGENTS.md section 5):
- ``https://www.googleapis.com/auth/spreadsheets``
    Read 'PO Tracker' and append/update 'GRN Log' and 'Exceptions'.
- ``https://www.googleapis.com/auth/gmail.compose``
    Narrowest scope allowing ``users.drafts.create``. Google does not offer a
    drafts-only scope, so drafts-only behavior is enforced strictly in code
    and verified by automated tests.

OAuth Testing-Mode Warning:
While the consent screen stays in Testing mode, refresh tokens expire every
7 days and only listed Test users (up to 100) can authorize.

CLI login helper:
    python -m app.services.google_auth --login
"""

from __future__ import annotations

import argparse
import json
import time
from typing import Callable, Optional, TypeVar

from app.config import Settings, load_settings
from app.services.pii import mask_pii_text

GOOGLE_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/gmail.compose",
)

T = TypeVar("T")


class GoogleIntegrationError(RuntimeError):
    """Raised when Google API auth or requests fail with a safe user message."""


def _is_retryable_google_error(exc: Exception) -> bool:
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status in {429, 500, 502, 503, 504}:
        return True
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "429",
            "500",
            "502",
            "503",
            "504",
            "quota",
            "rate limit",
            "backend error",
            "unavailable",
            "timeout",
            "timed out",
            "connection reset",
            "temporarily",
        )
    )


def call_with_retry(
    fn: Callable[[], T],
    *,
    max_retries: int = 3,
    base_delay_seconds: float = 1.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> T:
    """Run a Google API call with exponential backoff on transient failures."""
    attempts = max(1, max_retries + 1)
    last_exc: Optional[Exception] = None
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if attempt + 1 >= attempts or not _is_retryable_google_error(exc):
                raise GoogleIntegrationError(
                    f"Google API call failed: {mask_pii_text(str(exc))[:300]}"
                ) from exc
            delay = min(16.0, base_delay_seconds * (2 ** attempt))
            sleep_fn(delay)
    raise GoogleIntegrationError(
        f"Google API call failed after retries: {mask_pii_text(str(last_exc))[:300]}"
    )


def load_google_credentials(settings: Settings):
    """Load and auto-refresh OAuth credentials from env JSON or local token file."""
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    creds = None
    if settings.google_token_json.strip():
        try:
            info = json.loads(settings.google_token_json)
        except json.JSONDecodeError as exc:
            raise GoogleIntegrationError(
                "GOOGLE_TOKEN_JSON is not valid JSON."
            ) from exc
        creds = Credentials.from_authorized_user_info(info, list(GOOGLE_SCOPES))
    elif settings.google_token_file.exists():
        creds = Credentials.from_authorized_user_file(
            str(settings.google_token_file), list(GOOGLE_SCOPES)
        )
    else:
        raise GoogleIntegrationError(
            "Google OAuth token not found. Run `python -m app.services.google_auth --login` "
            "after placing credentials.json in the project root."
        )

    if not creds.valid:
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError as exc:
                raise GoogleIntegrationError(
                    "Google OAuth token expired or was revoked (Testing-mode tokens expire every 7 days). "
                    "Re-run `python -m app.services.google_auth --login`."
                ) from exc
            # Persist refreshed token locally when file-based auth is in use.
            if not settings.google_token_json.strip():
                settings.google_token_file.write_text(creds.to_json(), encoding="utf-8")
        else:
            raise GoogleIntegrationError(
                "Google OAuth credentials are invalid. Re-run `python -m app.services.google_auth --login`."
            )

    return creds


def build_sheets_service(settings: Settings):
    from googleapiclient.discovery import build

    creds = load_google_credentials(settings)
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def build_gmail_service(settings: Settings):
    from googleapiclient.discovery import build

    creds = load_google_credentials(settings)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def interactive_login(settings: Settings) -> None:
    """Run local browser OAuth 2.0 Installed App flow and save ``token.json``."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not settings.google_client_secrets_file.exists():
        raise GoogleIntegrationError(
            f"Client secrets file not found: {settings.google_client_secrets_file}. "
            "Download a Desktop App OAuth client from Google Cloud Console and save it as credentials.json."
        )

    flow = InstalledAppFlow.from_client_secrets_file(
        str(settings.google_client_secrets_file), list(GOOGLE_SCOPES)
    )
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    settings.google_token_file.write_text(creds.to_json(), encoding="utf-8")
    print(f"Saved OAuth token to {settings.google_token_file} (gitignored).")
    print("Note: while in Google Cloud OAuth Testing mode, refresh tokens expire after 7 days.")


def _cli(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ChallanCheck Google OAuth helper.")
    parser.add_argument(
        "--login",
        action="store_true",
        help="Authorize Google Sheets + Gmail Drafts access and save token.json locally.",
    )
    args = parser.parse_args(argv)
    if args.login:
        interactive_login(load_settings())
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
