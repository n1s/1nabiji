from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv
from pydantic import BaseModel

GUARD_DIR = Path(__file__).resolve().parent
ROOT_DIR = next(
    (p for p in GUARD_DIR.parents if (p / ".env").exists()),
    GUARD_DIR.parents[1] if len(GUARD_DIR.parents) > 1 else GUARD_DIR.parent,
)
load_dotenv(ROOT_DIR / ".env", override=False)

_api_key = os.getenv("OPENAI_API_KEY", "").strip()
_base_url = os.getenv("OPENAI_BASE_URL", "").strip()
_model = os.getenv("GUARD_LLM_MODEL", "").strip()

if _api_key.startswith("gsk_") and not _base_url:
    _base_url = "https://api.groq.com/openai/v1"
if not _model:
    _model = "qwen/qwen3.8-27b" if ("groq.com" in _base_url or _api_key.startswith("gsk_")) else "gpt-4o-mini"


class GuardSettings(BaseModel):
    host: str = os.getenv("GUARD_HOST", "0.0.0.0")
    port: int = int(os.getenv("GUARD_PORT", "8004"))

    merchant_base_url: str = os.getenv(
        "MERCHANT_BASE_URL", "http://127.0.0.1:8003"
    ).rstrip("/")
    db_path: Path = Path(
        os.getenv("GUARD_DB_PATH", str(GUARD_DIR / "audit_guard.db"))
    )
    keys_dir: Path = Path(
        os.getenv("GUARD_KEYS_DIR", str(GUARD_DIR / "keys"))
    )

    # NBG GEL/USD FX feed with 5-minute (300s) TTL + safe offline fallback
    nbg_fx_url: str = os.getenv(
        "NBG_FX_URL",
        "https://nbg.gov.ge/gw/api/ct/monetarypolicy/currencies/en/json/?currencies=USD",
    )
    fx_quote_ttl_sec: int = int(os.getenv("FX_QUOTE_TTL_SEC", "300"))
    fx_fallback_gel_per_usd: float = float(
        os.getenv("FX_FALLBACK_GEL_PER_USD", "2.5902")
    )

    # OpenAI-compatible Guard LLM settings (Groq Qwen3.8 / OpenAI / OpenRouter / vLLM)
    openai_api_key: str = _api_key
    openai_base_url: str = _base_url
    guard_llm_model: str = _model
    guard_llm_timeout_sec: float = float(os.getenv("GUARD_LLM_TIMEOUT_SEC", "8.0"))

    # Clef Flash decision provider (optional). When configured it answers the
    # guard's single typed question ("is there an injection?") instead of
    # spending chat-model tokens on JSON we would have to re-validate. The chat
    # rail stays untouched for anything that needs free text.
    clef_api_key: str = os.getenv("CLEF_API_KEY", "").strip()
    clef_base_url: str = os.getenv("CLEF_BASE_URL", "").strip()
    clef_enabled: bool = os.getenv("GUARD_CLEF_ENABLED", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "",
    )
    # Below this P(injection) Clef is ignored and the floor alone decides; above
    # it Clef may ADD a flag. Clef never clears a deterministic catch.
    clef_injection_threshold: float = float(os.getenv("CLEF_INJECTION_THRESHOLD", "0.5"))

    # Token TTLs
    payment_token_ttl_sec: int = int(os.getenv("PAYMENT_TOKEN_TTL_SEC", "300"))
    refund_token_ttl_sec: int = int(os.getenv("REFUND_TOKEN_TTL_SEC", "600"))


settings = GuardSettings()
