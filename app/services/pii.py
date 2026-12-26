"""PII masking helpers run before writing any text or payload to logs.

Masks phone numbers, email addresses, bank account numbers, IFSC codes, and GSTIN-like
identifiers so vendor personal/payment details never end up in logs or traces.
"""

from __future__ import annotations

import re
from typing import Any

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# IFSC codes: 4 letters + '0' + 6 alphanumeric characters (e.g. DEMO0000001).
_IFSC_RE = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b", re.IGNORECASE)

# Explicit bank account labels followed by 8–18 digits (optionally spaced/dashed).
_BANK_ACCT_LABELED_RE = re.compile(
    r"(\b(?:a/c|acct|account|bank\s*a/c)(?:\s*no\.?)?\s*[:#-]?\s*)(\d[\d\s-]{6,18}\d)",
    re.IGNORECASE,
)

# Standalone Indian / international phone numbers (with optional +91 and separators).
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?\d{1,3}[-\s]?)?(?:\d{5}[-\s]\d{5}|\d{3}[-\s]\d{3}[-\s]\d{4}|\d{10})(?!\w)"
)

# Standalone long bank account numbers (11–18 consecutive digits).
_LONG_DIGITS_RE = re.compile(r"\b\d{11,18}\b")

# Indian GSTIN format (15 alphanumeric chars).
_GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b", re.IGNORECASE)


def mask_pii_text(text: str) -> str:
    """Return ``text`` with emails, phones, bank details, IFSC, and GSTINs redacted."""
    if not text:
        return text
    masked = _EMAIL_RE.sub("[MASKED_EMAIL]", text)
    masked = _IFSC_RE.sub("[MASKED_IFSC]", masked)
    masked = _GSTIN_RE.sub("[MASKED_GSTIN]", masked)
    masked = _BANK_ACCT_LABELED_RE.sub(r"\1[MASKED_ACCOUNT]", masked)
    masked = _PHONE_RE.sub("[MASKED_PHONE]", masked)
    masked = _LONG_DIGITS_RE.sub("[MASKED_ACCOUNT]", masked)
    return masked


def mask_pii_value(value: Any) -> Any:
    """Recursively mask PII strings inside dicts, lists, and tuples."""
    if isinstance(value, str):
        return mask_pii_text(value)
    if isinstance(value, list):
        return [mask_pii_value(v) for v in value]
    if isinstance(value, tuple):
        return tuple(mask_pii_value(v) for v in value)
    if isinstance(value, dict):
        return {k: mask_pii_value(v) for k, v in value.items()}
    return value
