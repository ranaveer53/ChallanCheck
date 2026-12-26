"""Application configuration loaded strictly from environment variables / ``.env``.

Design notes:
- Model names, API keys, and token prices are NEVER hard-coded in business logic.
- Calling ``load_settings()`` loads ``.env`` once (if present) without overriding
  already-exported environment variables (safe for CI and Render production).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
PROMPTS_DIR = ROOT_DIR / "prompts"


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

    def estimate_cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        """Compute estimated USD cost from configured per-1M token prices."""
        in_cost = (max(0, input_tokens) / 1_000_000.0) * self.gemini_input_price_per_1m_usd
        out_cost = (max(0, output_tokens) / 1_000_000.0) * self.gemini_output_price_per_1m_usd
        return round(in_cost + out_cost, 8)

    def require_gemini_ready(self) -> None:
        """Raise a clear error if live Gemini settings are missing."""
        missing: list[str] = []
        if not self.gemini_api_key or "your-" in self.gemini_api_key or "paste_" in self.gemini_api_key:
            missing.append("GEMINI_API_KEY")
        if not self.gemini_model or self.gemini_model.startswith("set-in-"):
            missing.append("GEMINI_MODEL")
        if missing:
            raise ValueError(
                f"Missing required environment setting(s): {', '.join(missing)}. "
                "Copy .env.example to .env and fill in real values locally."
            )


def load_settings(env_path: Path | None = None) -> Settings:
    """Load settings from ``.env`` (if it exists) and process environment variables."""
    target = env_path or (ROOT_DIR / ".env")
    if target.exists():
        load_dotenv(dotenv_path=target, override=False)

    return Settings(
        app_env=os.getenv("APP_ENV", "development").strip(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "").strip(),
        gemini_input_price_per_1m_usd=float(os.getenv("GEMINI_INPUT_PRICE_PER_1M_USD", "0.0")),
        gemini_output_price_per_1m_usd=float(os.getenv("GEMINI_OUTPUT_PRICE_PER_1M_USD", "0.0")),
        gemini_min_seconds_between_calls=float(
            os.getenv("GEMINI_MIN_SECONDS_BETWEEN_CALLS", "4.5")
        ),
        gemini_max_retries=int(os.getenv("GEMINI_MAX_RETRIES", "3")),
    )
