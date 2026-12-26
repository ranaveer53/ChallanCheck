"""Thin Gemini API wrapper using the official ``google-genai`` SDK.

Features:
- Loads model name and token prices from ``Settings`` (never hard-coded).
- Paces outgoing requests to respect free-tier RPM limits.
- Retries transient ``429`` / ``5xx`` errors with exponential backoff.
- Returns structured response text + usage metadata (tokens, latency, estimated cost).
- Supports a pluggable Protocol so offline unit tests can mock calls cleanly.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol

from app.config import PROMPTS_DIR, Settings
from app.services.pii import mask_pii_text


@dataclass(frozen=True)
class GeminiResponse:
    """Normalized response returned by ``GeminiClient.generate_json``."""

    text: str
    model: str
    latency_ms: float
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float


class LLMGenerator(Protocol):
    """Protocol implemented by ``GeminiClient`` and offline test fakes."""

    @property
    def model_name(self) -> str: ...

    def generate_json(
        self,
        prompt: str,
        *,
        image_bytes: Optional[bytes] = None,
        mime_type: Optional[str] = None,
    ) -> GeminiResponse: ...


def load_prompt(prompt_version: str, name: str, prompts_dir: Path = PROMPTS_DIR) -> str:
    """Load a versioned prompt file such as ``prompts/v1/extract.txt``."""
    path = prompts_dir / prompt_version / name
    if not path.exists():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    return path.read_text(encoding="utf-8")


def strip_markdown_json_fences(raw_text: str) -> str:
    """Remove accidental ```json ... ``` fences before strict JSON parsing."""
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _is_retryable_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "429",
            "resource_exhausted",
            "rate limit",
            "quota",
            "500",
            "502",
            "503",
            "504",
            "unavailable",
            "deadline",
            "timeout",
            "disconnected",
            "connection",
            "remoteprotocol",
            "reset by peer",
        )
    )


class GeminiClient:
    """Production client wrapping ``google.genai.Client``."""

    def __init__(self, settings: Settings) -> None:
        settings.require_gemini_ready()
        from google import genai  # Lazy import so offline tests stay fast & isolated

        self._settings = settings
        self._client = genai.Client(api_key=settings.gemini_api_key)
        self._last_call_monotonic: float = 0.0

    @property
    def model_name(self) -> str:
        return self._settings.gemini_model

    def _pace_request(self) -> None:
        min_gap = self._settings.gemini_min_seconds_between_calls
        if min_gap <= 0 or self._last_call_monotonic == 0.0:
            return
        elapsed = time.monotonic() - self._last_call_monotonic
        if elapsed < min_gap:
            time.sleep(min_gap - elapsed)

    def generate_json(
        self,
        prompt: str,
        *,
        image_bytes: Optional[bytes] = None,
        mime_type: Optional[str] = None,
    ) -> GeminiResponse:
        from google.genai import types

        contents: list[object] = [prompt]
        if image_bytes is not None:
            contents.append(
                types.Part.from_bytes(
                    data=image_bytes,
                    mime_type=mime_type or "image/png",
                )
            )

        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.0,
        )

        max_attempts = max(1, self._settings.gemini_max_retries + 1)
        last_exc: Optional[Exception] = None

        for attempt in range(max_attempts):
            self._pace_request()
            started = time.perf_counter()
            try:
                response = self._client.models.generate_content(
                    model=self._settings.gemini_model,
                    contents=contents,
                    config=config,
                )
                latency_ms = (time.perf_counter() - started) * 1000.0
                self._last_call_monotonic = time.monotonic()

                usage = getattr(response, "usage_metadata", None)
                input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
                output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
                cost = self._settings.estimate_cost_usd(input_tokens, output_tokens)

                text = getattr(response, "text", None) or ""
                if not text.strip():
                    raise ValueError("Gemini returned an empty response body.")

                return GeminiResponse(
                    text=text,
                    model=self._settings.gemini_model,
                    latency_ms=round(latency_ms, 2),
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    estimated_cost_usd=cost,
                )
            except Exception as exc:
                self._last_call_monotonic = time.monotonic()
                last_exc = exc
                if attempt + 1 >= max_attempts or not _is_retryable_error(exc):
                    raise RuntimeError(
                        f"Gemini API call failed ({mask_pii_text(str(exc))})"
                    ) from exc
                backoff = min(60.0, 2.0 ** (attempt + 1))
                # Give 429 rate limits a slightly longer pause so the minute window resets.
                if "429" in str(exc) or "resource_exhausted" in str(exc).lower():
                    backoff = max(backoff, 15.0)
                time.sleep(backoff)

        raise RuntimeError(f"Gemini API call failed: {mask_pii_text(str(last_exc))}")


def parse_json_payload(raw_text: str) -> object:
    """Strip fences and parse JSON strictly."""
    return json.loads(strip_markdown_json_fences(raw_text))
