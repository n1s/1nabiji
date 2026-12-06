from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv
from pydantic import BaseModel

AGENT_DIR = Path(__file__).resolve().parent
ROOT_DIR = next(
    (p for p in AGENT_DIR.parents if (p / ".env").exists()),
    AGENT_DIR.parents[1] if len(AGENT_DIR.parents) > 1 else AGENT_DIR.parent,
)
load_dotenv(ROOT_DIR / ".env", override=False)


def resolve_llm_profile(
    profile: str | None = None,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> dict[str, str]:
    """1-line model router resolver: 'cloud' | 'gemini' | 'openai' | 'local_qwen3'."""
    prof = (profile or os.getenv("LLM_PROFILE", "cloud")).strip().lower()
    env_key = os.getenv("OPENAI_API_KEY", "").strip()
    env_base = os.getenv("OPENAI_BASE_URL", "").strip()
    env_model = (
        os.getenv("AGENT_LLM_MODEL", "").strip()
        or os.getenv("GUARD_LLM_MODEL", "").strip()
    )
    env_vision = os.getenv("AGENT_VISION_MODEL", "").strip()
    env_stt = os.getenv("AGENT_STT_MODEL", "").strip()

    r_key = (api_key if api_key is not None else env_key).strip()
    r_base = (base_url if base_url is not None else env_base).strip()
    r_model = (model if model is not None else env_model).strip()
    r_vision = (model if model is not None else env_vision).strip()

    if prof == "local_qwen3":
        r_base = (
            base_url.strip()
            if base_url
            else os.getenv("LOCAL_QWEN_BASE_URL", "http://127.0.0.1:11434/v1").strip()
        )
        r_model = (
            model.strip()
            if model
            else os.getenv("LOCAL_QWEN_MODEL", "qwen3:27b").strip()
        )
        r_vision = (
            model.strip()
            if model
            else os.getenv("LOCAL_QWEN_VISION_MODEL", r_model).strip()
        )
        if not r_key:
            r_key = "ollama-local"
    elif prof == "gemini":
        if not base_url:
            r_base = "https://generativelanguage.googleapis.com/v1beta/openai/"
        if not r_model:
            r_model = "gemini-2.5-flash"
    elif prof == "openai":
        r_base = r_base or "https://api.openai.com/v1"
        if not r_model:
            r_model = "gpt-4o-mini"
    else:
        if r_key.startswith("gsk_") and not r_base:
            r_base = "https://api.groq.com/openai/v1"
        if not r_model:
            r_model = (
                "qwen/qwen3.8-27b"
                if ("groq.com" in r_base or r_key.startswith("gsk_"))
                else "gpt-4o-mini"
            )

    if not r_vision:
        r_vision = r_model
    if not env_stt:
        env_stt = (
            "whisper-large-v3"
            if ("groq.com" in r_base or r_key.startswith("gsk_"))
            else "whisper-1"
        )

    return {
        "llm_profile": prof,
        "openai_api_key": r_key,
        "openai_base_url": r_base,
        "llm_model": r_model,
        "vision_model": r_vision,
        "stt_model": env_stt,
    }


_resolved = resolve_llm_profile()


class AgentSettings(BaseModel):
    host: str = os.getenv("AGENT_HOST", "0.0.0.0")
    port: int = int(os.getenv("AGENT_PORT", "8006"))

    merchant_base_url: str = os.getenv(
        "MERCHANT_BASE_URL", "http://127.0.0.1:8003"
    ).rstrip("/")
    policy_base_url: str = os.getenv(
        "POLICY_BASE_URL", os.getenv("GUARD_BASE_URL", "http://127.0.0.1:8004")
    ).rstrip("/")

    llm_profile: str = _resolved["llm_profile"]
    openai_api_key: str = _resolved["openai_api_key"]
    openai_base_url: str = _resolved["openai_base_url"]
    llm_model: str = _resolved["llm_model"]
    vision_model: str = _resolved["vision_model"]
    stt_model: str = _resolved["stt_model"]
    llm_timeout_sec: float = float(os.getenv("AGENT_LLM_TIMEOUT_SEC", "15.0"))

    # Clef Flash decision provider (optional): a typed yes/no pre-filter for the
    # quarantine node. The chat model still runs — it produces the `fact_summary`
    # free text the planner reads, which a decision model cannot emit.
    clef_api_key: str = os.getenv("CLEF_API_KEY", "").strip()
    clef_base_url: str = os.getenv("CLEF_BASE_URL", "").strip()
    clef_enabled: bool = os.getenv("AGENT_CLEF_ENABLED", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "",
    )
    # Mirrors the guard's threshold so both layers agree on what counts as a hit.
    clef_injection_threshold: float = float(os.getenv("CLEF_INJECTION_THRESHOLD", "0.5"))
    db_path: Path = Path(
        os.getenv("AGENT_DB_PATH", str(AGENT_DIR / "agent_history.db"))
    )


settings = AgentSettings()
