from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv
from pydantic import BaseModel

AGENT_DIR = Path(__file__).resolve().parent
ROOT_DIR = AGENT_DIR.parent
load_dotenv(ROOT_DIR / ".env", override=False)

_api_key = os.getenv("OPENAI_API_KEY", "").strip()
_base_url = os.getenv("OPENAI_BASE_URL", "").strip()
_model = os.getenv("AGENT_LLM_MODEL", "").strip() or os.getenv("GUARD_LLM_MODEL", "").strip()
_vision_model = os.getenv("AGENT_VISION_MODEL", "").strip() or _model
_stt_model = os.getenv("AGENT_STT_MODEL", "").strip()

if _api_key.startswith("gsk_") and not _base_url:
    _base_url = "https://api.groq.com/openai/v1"
if not _model:
    _model = (
        "qwen/qwen3.8-27b"
        if ("groq.com" in _base_url or _api_key.startswith("gsk_"))
        else "gpt-4o-mini"
    )
if not _vision_model:
    _vision_model = _model
if not _stt_model:
    _stt_model = (
        "whisper-large-v3-turbo"
        if ("groq.com" in _base_url or _api_key.startswith("gsk_"))
        else "whisper-1"
    )


class AgentSettings(BaseModel):
    host: str = os.getenv("AGENT_HOST", "0.0.0.0")
    port: int = int(os.getenv("AGENT_PORT", "8006"))

    merchant_base_url: str = os.getenv(
        "MERCHANT_BASE_URL", "http://127.0.0.1:8003"
    ).rstrip("/")
    policy_base_url: str = os.getenv(
        "POLICY_BASE_URL", os.getenv("GUARD_BASE_URL", "http://127.0.0.1:8004")
    ).rstrip("/")

    openai_api_key: str = _api_key
    openai_base_url: str = _base_url
    llm_model: str = _model
    vision_model: str = _vision_model
    stt_model: str = _stt_model
    llm_timeout_sec: float = float(os.getenv("AGENT_LLM_TIMEOUT_SEC", "15.0"))


settings = AgentSettings()
