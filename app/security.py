"""Security helpers for authentication, sessions, CSRF, and upload validation.

Pure Python stdlib (no extra crypto dependencies):
- Salted ``scrypt`` password hashing with constant-time verification.
- HMAC-SHA256 signed session cookie carrying username, expiry, and CSRF token.
- Upload validation checking extension, MIME type, magic bytes, and size limit.
- CLI helper: ``python -m app.security --hash``
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import secrets
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from uuid import uuid4

SESSION_COOKIE_NAME = "challancheck_session"
SESSION_MAX_AGE_SECONDS = 8 * 60 * 60  # 8 hours

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32

ALLOWED_UPLOAD_TYPES: dict[str, tuple[str, ...]] = {
    ".png": ("image/png",),
    ".jpg": ("image/jpeg",),
    ".jpeg": ("image/jpeg",),
    ".pdf": ("application/pdf",),
}


@dataclass(frozen=True)
class SessionData:
    username: str
    csrf_token: str
    expires_at: int


@dataclass(frozen=True)
class ValidatedUpload:
    original_filename: str
    extension: str
    mime_type: str
    file_hash: str
    size_bytes: int


def hash_password(password: str) -> str:
    """Hash ``password`` with a random 16-byte salt using ``hashlib.scrypt``."""
    if not password:
        raise ValueError("Password cannot be empty.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    digest_b64 = base64.urlsafe_b64encode(digest).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${digest_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify ``password`` against a ``scrypt$...`` hash in constant time."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = base64.urlsafe_b64decode(parts[4].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[5].encode("ascii"))
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def _sign(payload_b64: str, secret_key: str) -> str:
    sig = hmac.new(
        secret_key.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return _b64encode(sig)


def create_session_token(
    username: str,
    secret_key: str,
    max_age_seconds: int = SESSION_MAX_AGE_SECONDS,
) -> tuple[str, SessionData]:
    """Create a signed session cookie value and return ``(token, SessionData)``."""
    expires_at = int(time.time()) + max_age_seconds
    csrf_token = secrets.token_urlsafe(24)
    payload = {"u": username, "c": csrf_token, "exp": expires_at}
    payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    payload_b64 = _b64encode(payload_bytes)
    sig_b64 = _sign(payload_b64, secret_key)
    token = f"{payload_b64}.{sig_b64}"
    return token, SessionData(username=username, csrf_token=csrf_token, expires_at=expires_at)


def verify_session_token(token: Optional[str], secret_key: str) -> Optional[SessionData]:
    """Verify signature and expiry of a session cookie value."""
    if not token or not secret_key or "." not in token:
        return None
    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    expected_sig = _sign(payload_b64, secret_key)
    if not hmac.compare_digest(sig_b64, expected_sig):
        return None
    try:
        payload = json.loads(_b64decode(payload_b64).decode("utf-8"))
        username = str(payload["u"])
        csrf_token = str(payload["c"])
        expires_at = int(payload["exp"])
    except (ValueError, KeyError, TypeError):
        return None
    if not username or not csrf_token or expires_at <= int(time.time()):
        return None
    return SessionData(username=username, csrf_token=csrf_token, expires_at=expires_at)


def verify_csrf_token(expected: str, submitted: Optional[str]) -> bool:
    if not expected or not submitted:
        return False
    return hmac.compare_digest(expected, submitted)


def _matches_magic_bytes(extension: str, data: bytes) -> bool:
    if extension == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if extension in {".jpg", ".jpeg"}:
        return data.startswith(b"\xff\xd8\xff")
    if extension == ".pdf":
        return data.startswith(b"%PDF-")
    return False


def validate_upload_file(
    filename: str,
    declared_content_type: Optional[str],
    data: bytes,
    max_bytes: int,
) -> ValidatedUpload:
    """Validate uploaded challan file type, magic bytes, and size limit."""
    safe_name = Path(filename or "").name.strip()
    if not safe_name:
        raise ValueError("Please choose a file to upload.")

    ext = Path(safe_name).suffix.lower()
    allowed_mimes = ALLOWED_UPLOAD_TYPES.get(ext)
    if not allowed_mimes:
        raise ValueError("Unsupported file type. Allowed formats: PNG, JPG, JPEG, PDF.")

    if not data:
        raise ValueError("Uploaded file is empty.")
    if len(data) > max_bytes:
        limit_mb = max_bytes / (1024 * 1024)
        raise ValueError(f"File exceeds the maximum allowed size ({limit_mb:.0f} MB).")

    mime = (declared_content_type or "").split(";", 1)[0].strip().lower()
    if mime and mime not in allowed_mimes:
        raise ValueError(
            f"File content type '{mime}' does not match extension '{ext}'."
        )

    if not _matches_magic_bytes(ext, data):
        raise ValueError(
            f"File contents do not match a valid {ext.lstrip('.').upper()} file."
        )

    return ValidatedUpload(
        original_filename=safe_name[:255],
        extension=ext,
        mime_type=allowed_mimes[0],
        file_hash=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
    )


def generate_storage_name(extension: str) -> str:
    """Return a random UUID-based filename so user input never touches disk paths."""
    return f"{uuid4().hex}{extension.lower()}"


def safe_resolve_upload(upload_dir: Path, stored_filename: str) -> Path:
    """Resolve ``stored_filename`` strictly inside ``upload_dir``."""
    base = upload_dir.resolve()
    target = (base / Path(stored_filename).name).resolve()
    if target.parent != base:
        raise ValueError("Invalid stored file path.")
    return target


def _cli(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ChallanCheck security utilities.")
    parser.add_argument(
        "--hash",
        action="store_true",
        help="Interactively hash a password with salted scrypt for DEMO_PASSWORD_HASH.",
    )
    parser.add_argument(
        "--stdin",
        action="store_true",
        help="With --hash, read the password from stdin instead of an interactive prompt.",
    )
    args = parser.parse_args(argv)
    if args.hash:
        if args.stdin:
            password = sys.stdin.readline().rstrip("\r\n")
        else:
            password = getpass.getpass("Enter password to hash: ")
            confirm = getpass.getpass("Confirm password: ")
            if password != confirm:
                print("Passwords do not match.", file=sys.stderr)
                return 1
        print(hash_password(password))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
