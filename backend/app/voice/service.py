"""Unified voice gateway over pluggable providers (see providers.py).

Keeps the dev branch's public surface (`transcribe`, `synthesize`, `health`) so
existing callers and tests keep working, and adds:

  * provider switching per request (`provider=` / `tts_provider=`)
  * env-level preference (`VOICE_STT_PROVIDER`, `VOICE_TTS_PROVIDER`)
  * `tts_stream()` for true HTTP streaming (our ElevenLabs driver)
  * `mint_stt_token()` for browser-side Scribe (single-use token)

Provider selection is in providers.select_stt_provider / select_tts_provider;
`auto` picks the first configured provider in preference order, so a machine
with only ELEVENLABS_API_KEY works, and one with both uses Groq for STT
(cheaper) and ElevenLabs for TTS (required for Georgian).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from app.voice.providers import (
    GEORGIAN_TTS_MODELS,
    VoiceError,
    provider_matrix,
    select_stt_provider,
    select_tts_provider,
)

logger = logging.getLogger(__name__)

_BCP47 = {"ka": "ka-GE", "ru": "ru-RU", "en": "en-US"}


class VoiceGatewayService:
    """STT/TTS facade. Stateless per call; providers are constructed on demand
    so env changes (and tests) take effect without a restart."""

    def health(self) -> dict[str, Any]:
        stt = select_stt_provider()
        tts = select_tts_provider()
        return {
            "ok": True,
            "stt_provider": getattr(stt, "name", None),
            "tts_provider": getattr(tts, "name", None),
            "providers": provider_matrix(),
            "georgian_tts_models": sorted(GEORGIAN_TTS_MODELS),
            "supported_languages": ["ka", "ru", "en"],
            "browser_fallback": True,
        }

    async def transcribe(
        self,
        *,
        audio_bytes: bytes,
        filename: str = "voice.webm",
        content_type: str = "audio/webm",
        language: str = "ka",
        provider: str = "auto",
    ) -> dict[str, Any]:
        chosen = select_stt_provider(provider)
        if chosen is None:
            raise VoiceError(
                "No STT provider configured (set OPENAI_API_KEY for Groq Whisper "
                "or ELEVENLABS_API_KEY for ElevenLabs)."
            )
        result = await chosen.stt_transcribe(
            audio=audio_bytes,
            filename=filename,
            content_type=content_type,
            language=language,
        )
        result.setdefault("used_stt", True)
        return result

    async def synthesize(
        self,
        *,
        text: str,
        language: str = "ka",
        voice_id: str | None = None,
        provider: str = "auto",
    ) -> dict[str, Any]:
        """Buffered TTS (base64). Falls back to browser Web Speech when no
        provider is configured, so /chat always has *some* voice."""
        chosen = select_tts_provider(provider)
        if chosen is None:
            return {
                "ok": True,
                "provider": "browser_webspeech_fallback",
                "language": language,
                "lang_bcp47": _BCP47.get(language, "en-US"),
                "text": text,
                "audio_base64": None,
                "mime_type": None,
            }
        payload = await chosen.tts_base64(text=text, language=language)
        return {"ok": True, **payload}

    async def tts_stream(
        self, *, text: str, language: str = "ka", provider: str = "auto"
    ) -> AsyncIterator[bytes] | None:
        """Streaming TTS for progressive playback. None = no provider (caller
        should fall back to browser speech)."""
        chosen = select_tts_provider(provider)
        if chosen is None:
            return None
        return chosen.tts_stream(text=text, language=language)

    async def mint_stt_token(self, provider: str = "auto") -> dict[str, Any]:
        """Single-use token for browser-side realtime STT."""
        chosen = select_stt_provider(provider)
        if chosen is None:
            raise VoiceError("no_stt_provider_configured")
        return await chosen.mint_stt_token()


voice_service = VoiceGatewayService()
