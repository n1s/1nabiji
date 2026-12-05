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
import os
from collections.abc import AsyncIterator
from typing import Any

from app.voice.providers import (
    GEORGIAN_TTS_MODELS,
    EdgeTTSProvider,
    VoiceError,
    prepare_speech_text,
    provider_matrix,
    select_stt_provider,
    select_tts_provider,
)

logger = logging.getLogger(__name__)

_BCP47 = {"ka": "ka-GE", "ru": "ru-RU", "en": "en-US"}


def _tts_explicitly_disabled(preferred: str) -> bool:
    pref = (preferred or "").strip().lower()
    if pref in ("none", "off"):
        return True
    if pref in ("", "auto"):
        return os.getenv("VOICE_TTS_PROVIDER", "auto").strip().lower() in ("none", "off")
    return False


async def _prime_stream(raw_iter: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """Pull the first non-empty audio chunk before committing HTTP 200.

    Raises VoiceError if the provider fails before emitting audio so we can
    transparently fall back to Edge Neural TTS instead of sending a 0-byte MP3.
    """
    first_chunk = b""
    try:
        async for chunk in raw_iter:
            if chunk:
                first_chunk = chunk
                break
    except BaseException:
        if hasattr(raw_iter, "aclose"):
            try:
                await raw_iter.aclose()  # type: ignore[attr-defined]
            except Exception:
                pass
        raise

    if not first_chunk:
        if hasattr(raw_iter, "aclose"):
            try:
                await raw_iter.aclose()  # type: ignore[attr-defined]
            except Exception:
                pass
        raise VoiceError("empty_tts_stream")

    async def _chained() -> AsyncIterator[bytes]:
        try:
            yield first_chunk
            async for chunk in raw_iter:
                if chunk:
                    yield chunk
        finally:
            if hasattr(raw_iter, "aclose"):
                try:
                    await raw_iter.aclose()  # type: ignore[attr-defined]
                except Exception:
                    pass

    return _chained()


class VoiceGatewayService:
    """STT/TTS facade. Stateless per call; providers are constructed on demand
    so env changes (and tests) take effect without a restart."""

    def health(self) -> dict[str, Any]:
        stt = select_stt_provider()
        tts = select_tts_provider()
        edge = EdgeTTSProvider()
        return {
            "ok": True,
            "stt_provider": getattr(stt, "name", None),
            "tts_provider": getattr(tts, "name", None),
            "tts_fallback_provider": edge.name if edge.configured else None,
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

    def _tts_candidates(self, provider: str = "auto") -> list[Any]:
        if _tts_explicitly_disabled(provider):
            return []
        req = (provider or "").strip().lower()
        edge = EdgeTTSProvider()
        if req == "edge_tts":
            return [edge] if edge.configured else []
        candidates: list[Any] = []
        chosen = select_tts_provider(provider)
        if chosen is not None:
            candidates.append(chosen)
        if edge.configured:
            candidates.append(edge)
        return candidates

    async def synthesize(
        self,
        *,
        text: str,
        language: str = "ka",
        voice_id: str | None = None,
        provider: str = "auto",
    ) -> dict[str, Any]:
        """Buffered TTS (base64). Uses ElevenLabs when active, falls back to Edge
        Neural TTS (ka-GE-EkaNeural), and finally browser Web Speech if offline."""
        spoken = prepare_speech_text(text, language)
        for cand in self._tts_candidates(provider):
            try:
                payload = await cand.tts_base64(text=spoken, language=language)
                return {"ok": True, **payload}
            except VoiceError as exc:
                logger.warning("voice TTS candidate %s failed (%s); trying fallback", cand.name, exc)
                continue

        return {
            "ok": True,
            "provider": "browser_webspeech_fallback",
            "language": language,
            "lang_bcp47": _BCP47.get(language, "en-US"),
            "text": spoken,
            "audio_base64": None,
            "mime_type": None,
        }

    async def tts_stream(
        self, *, text: str, language: str = "ka", provider: str = "auto"
    ) -> AsyncIterator[bytes] | None:
        """Streaming TTS for progressive playback. Falls back from ElevenLabs to
        Edge Neural TTS (ka-GE-EkaNeural); returns None only if offline/disabled."""
        spoken = prepare_speech_text(text, language)
        for cand in self._tts_candidates(provider):
            try:
                return await _prime_stream(cand.tts_stream(text=spoken, language=language))
            except VoiceError as exc:
                logger.warning("voice TTS stream %s failed (%s); trying fallback", cand.name, exc)
                continue
        return None

    async def mint_stt_token(self, provider: str = "auto") -> dict[str, Any]:
        """Single-use token for browser-side realtime STT."""
        chosen = select_stt_provider(provider)
        if chosen is None:
            raise VoiceError("no_stt_provider_configured")
        return await chosen.mint_stt_token()


voice_service = VoiceGatewayService()
